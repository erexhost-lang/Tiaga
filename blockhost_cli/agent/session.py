from datetime import datetime
import json
from typing import Any
import uuid

from blockhost_cli.client.llm_client import LLM_client
from blockhost_cli.config.config import Config 
from blockhost_cli.config.loader import get_data_dir
from blockhost_cli.core.planner import Planner
from blockhost_cli.context.compaction import ChatCompaction
from blockhost_cli.context.manager import ContextManager
from blockhost_cli.hooks.hook_system import HookSystem
from blockhost_cli.safety.approval import ApprovalManager
from blockhost_cli.tools_manager.discovery import ToolDiscoveryManger
from blockhost_cli.tools_manager.mcp.mcp_manager import MCPManager
from blockhost_cli.tools_manager.registry import create_default_registry
from blockhost_cli.tracing.trace import Trace

#session



class Session:
    def __init__(self,config:Config, parent_client:LLM_client|None = None):
        self.config = config
        # Reuse parent's LLM client if available (for subagents) to avoid connection issues
        self.client = parent_client if parent_client else LLM_client(config)
        self.tool_registry = create_default_registry(config)
        self.tool_discovery_manager = ToolDiscoveryManger(self.config,self.tool_registry)
        self.mcp_manager = MCPManager(self.config)
        self.context_manager:ContextManager|None = None
        self.hook_system = HookSystem(self.config)
        self.trace_system = Trace()
        self.planner = Planner(self.client)
        self.approval_manager = ApprovalManager(
            self.config.approval, self.config.cwd, mode=self.config.agent_mode
        )
        self.session_id = str(uuid.uuid4())
        self.chat_compactor = ChatCompaction(self.client)
        self.created = datetime.now()
        self.updated = datetime.now()
        self._turn_count = 0
        self.project_graph_context: str | None = None
        self.title: str = ""
        self.project_id: str = ""
        self.project_name: str = ""

    @property
    def turn_count(self):
        return self._turn_count

    @turn_count.setter
    def turn_count(self, value):
        self._turn_count = value

    async def initialize(self) -> None:
        await self.mcp_manager.initialize()
        self.mcp_manager.register_tools(self.tool_registry)
        self.tool_discovery_manager.discover_all()

        from blockhost_cli.cloud.config import get_linked_project
        linked = get_linked_project(self.config.cwd)
        if linked:
            self.project_id = linked.project_id
            self.project_name = linked.project_name

        self.context_manager = ContextManager(self.config, memory=self._load_memory(), tools=self.tool_registry.get_tools())

    async def auto_generate_title(self, user_message: str) -> str:
        prompt = (
            "Summarize the following user request into a concise 3 to 6 word title. "
            "Do not use punctuation, quotes, or markdown. Output only the title.\n\n"
            f"User request:\n{user_message}"
        )
        try:
            from blockhost_cli.client.response import StreamEventType
            title_text = ""
            async for ev in self.client.chat_completion(
                message=[{"role": "user", "content": prompt}],
                tools=None,
                stream=False,
            ):
                if ev.type == StreamEventType.MESSAGE_COMPLETE and ev.text_delta:
                    title_text = (ev.text_delta.content or "").strip()

            clean_title = title_text.strip().strip('"').strip("'").strip()
            if clean_title and len(clean_title) <= 80:
                self.title = clean_title
                from blockhost_cli.agent.persistence import PersistenceManager
                PersistenceManager().update_session_title(self.session_id, clean_title)
                return clean_title
        except Exception:
            pass
        return self.title

    

    def _load_memory(self)->dict:
        data_dir = get_data_dir()
        data_dir.mkdir(parents=True,exist_ok=True)

        memory_path =  data_dir/"user_memory.json"

        if not memory_path.exists():
            return None
        
        try:
            content = memory_path.read_text(encoding="utf-8")
            data =  json.loads(content)
            entries = data.get("entries")

            if not entries:
                return None
            lines = ["user preferences and notes: "]
            for key,value in entries.items():
                lines.append(f"{key}: {value}")
            return '\n'.join(lines)
                
        except Exception as e :
            return None


    def increment_turn(self)->int:
        self._turn_count +=1
        self.updated = datetime.now()

        return self._turn_count
    
    def get_stats(self)->dict[str,Any]:
        return {
            "session_id":self.session_id,
            "created_at":self.created.isoformat(),
            "turn_count":self._turn_count,
            "messages":self.context_manager.len_msg,
            "total_usage":self.context_manager.total_usage,
            "tools_count":len(self.tool_registry.get_tools()),
            "mcp_servers":len(self.tool_registry.mcp_tools)
        }
    

    
