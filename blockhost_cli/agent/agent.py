from __future__ import annotations

from typing import Callable

from blockhost_cli.agent.events import AgentEventType
from blockhost_cli.agent.session import Session
from blockhost_cli.config.config import Config
from blockhost_cli.core.orchestrator import Orchestrator
from blockhost_cli.core.runtime import RuntimeState
from blockhost_cli.tools_manager.base import ToolConfirmation


class Agent:
    def __init__(
        self,
        config: Config,
        confirmation_callback: Callable[[ToolConfirmation], bool] | None = None,
        parent_client = None,
    ):
        self.config = config
        self._owns_client = parent_client is None
        self.confirmation_callback = confirmation_callback
        self.session: Session | None = Session(self.config, parent_client=parent_client)
        self.session.approval_manager.confirmation_callback = confirmation_callback
        self.orchestrator: Orchestrator | None = None

    async def run(self, message: str):
        if not self.session or not self.orchestrator:
            return
        self.session.trace_system.trace_before_agent(user_message=message)
        await self.session.hook_system.trigger_before_agent(message)

        final_response = ""
        async for event in self.orchestrator.run(message):
            if event.type == AgentEventType.TEXT_COMPLETE:
                final_response = event.data.get("content", "") or final_response
            elif event.type == AgentEventType.AGENT_END:
                final_response = event.data.get("response", "") or final_response
            yield event

        self.session.trace_system.trace_after_agent(message, final_response)
        await self.session.hook_system.trigger_after_agent(message, final_response)

    async def swap_session(self, new_session: Session) -> None:
        """Replace the live session mid-run and rebuild the orchestrator runtime.

        The orchestrator captured RuntimeState (including context_manager) in
        __aenter__; swapping self.session alone leaves it pointing at the old
        conversation, so restored history never reaches the model and new
        messages get written to the stale context. Rebuild both.
        """
        if self.session and self.session.client:
            if self._owns_client:
                await self.session.client.close_client()
            await self.session.mcp_manager.shutdown()
        self.session = new_session
        if self.confirmation_callback is not None:
            self.session.approval_manager.confirmation_callback = self.confirmation_callback
        if self.orchestrator is not None:
            runtime = RuntimeState(
                config=new_session.config,
                client=new_session.client,
                context_manager=new_session.context_manager,
                tool_registry=new_session.tool_registry,
                approval_manager=new_session.approval_manager,
                hook_system=new_session.hook_system,
                trace_system=new_session.trace_system,
                chat_compactor=new_session.chat_compactor,
                project_graph_context=new_session.project_graph_context,
            )
            self.orchestrator = Orchestrator(
                runtime=runtime,
                planner=new_session.planner,
                max_turns=self.config.max_turns,
            )

    async def __aenter__(self):
        await self.session.initialize()
        runtime = RuntimeState(
            config=self.session.config,
            client=self.session.client,
            context_manager=self.session.context_manager,
            tool_registry=self.session.tool_registry,
            approval_manager=self.session.approval_manager,
            hook_system=self.session.hook_system,
            trace_system=self.session.trace_system,
            chat_compactor=self.session.chat_compactor,
            project_graph_context=self.session.project_graph_context,
        )
        self.orchestrator = Orchestrator(
            runtime=runtime,
            planner=self.session.planner,
            max_turns=self.config.max_turns,
        )
        return self

    async def __aexit__(self, exc_type, exc, tb):
        if self.session and self.session.client:
            if self._owns_client:
                await self.session.client.close_client()
            await self.session.mcp_manager.shutdown()
            self.session.client = None
            self.session = None
