from __future__ import annotations

import json
from typing import Any

from blockhost_cli.client.response import StreamEvent
from blockhost_cli.core.runtime import RuntimeState
from blockhost_cli.core.types import PlanStep, ToolExecution
from blockhost_cli.tools_manager.base import ToolResult


class Executor:
    def __init__(self, runtime: RuntimeState):
        self.runtime = runtime

    async def stream_llm_for_step(self, step: PlanStep, user_message: str):
        # Check if any tools were executed in recent context for this turn
        has_tool_messages = any(
            getattr(m, "role", None) == "tool" or (isinstance(m, dict) and m.get("role") == "tool")
            for m in self.runtime.context_manager.messages[-5:]
        )

        if has_tool_messages:
            custom_prompt = (step.input or {}).get("prompt", "")
            if custom_prompt and "{{step" not in custom_prompt and "{{last_" not in custom_prompt:
                instruction = f"{custom_prompt}\n\nOriginal user request: {user_message}"
            else:
                instruction = (
                    f"Task: {step.task}\n"
                    f"Original user request: {user_message}\n\n"
                    "Synthesize the tool results above and provide the final user-facing response."
                )
            messages = self.runtime.context_manager.get_messages() + [
                {"role": "user", "content": instruction}
            ]
        else:
            # When no tools are invoked, user message is already in context_manager
            messages = self.runtime.context_manager.get_messages()

        async for event in self.runtime.client.chat_completion(
            message=messages,
            tools=None,
            stream=True,
        ):
            yield event

    async def execute_tool_step(self, step: PlanStep) -> ToolExecution:
        call_id = f"plan-{step.step}-{step.tool}"
        args: dict[str, Any] = step.input if isinstance(step.input, dict) else {}
        result = await self.runtime.tool_registry.invoke(
            step.tool,
            args,
            self.runtime.config.cwd,
            self.runtime.approval_manager,
            self.runtime.hook_system,
            self.runtime.trace_system,
            parent_client=self.runtime.client,
        )
        if not isinstance(result, ToolResult):
            result = ToolResult.error_result(
                f"tool {step.tool} returned invalid result type: {type(result).__name__}"
            )

        return ToolExecution(
            call_id=call_id,
            name=step.tool,
            args=args,
            result=result,
        )

    async def execute_tool_call(
        self,
        call_id: str,
        name: str,
        args: dict[str, Any],
    ) -> ToolExecution:
        result = await self.runtime.tool_registry.invoke(
            name,
            args,
            self.runtime.config.cwd,
            self.runtime.approval_manager,
            self.runtime.hook_system,
            self.runtime.trace_system,
            parent_client=self.runtime.client,
        )
        if not isinstance(result, ToolResult):
            result = ToolResult.error_result(
                f"tool {name} returned invalid result type: {type(result).__name__}"
            )

        return ToolExecution(
            call_id=call_id,
            name=name,
            args=args,
            result=result,
        )
