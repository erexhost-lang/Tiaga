from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from blockhost_cli.config.config import Config
from blockhost_cli.context.compaction import ChatCompaction
from blockhost_cli.context.manager import ContextManager
from blockhost_cli.hooks.hook_system import HookSystem
from blockhost_cli.safety.approval import ApprovalManager
from blockhost_cli.tools_manager.registry import ToolRegistry
from blockhost_cli.tracing.trace import Trace

if TYPE_CHECKING:
    from blockhost_cli.client.llm_client import LLM_client


@dataclass(slots=True)
class RuntimeState:
    config: Config
    client: LLM_client
    context_manager: ContextManager
    tool_registry: ToolRegistry
    approval_manager: ApprovalManager
    hook_system: HookSystem
    trace_system: Trace
    chat_compactor: ChatCompaction
    project_graph_context: str | None = None
