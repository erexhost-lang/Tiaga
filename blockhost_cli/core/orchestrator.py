from __future__ import annotations

import json
import logging
from typing import AsyncGenerator

from blockhost_cli.agent.events import AgentEvent
from blockhost_cli.client.response import StreamEventType, TokenUsage, ToolCall
from blockhost_cli.core.executor import Executor
from blockhost_cli.core.planner import Planner
from blockhost_cli.core.runtime import RuntimeState
from blockhost_cli.core.types import PlanStep

logger = logging.getLogger(__name__)


class Orchestrator:
    """Autonomous Dynamic ReAct Agent Orchestrator.
    
    Operates an iterative loop (Sense -> Think -> Tool Call -> Observe -> Iterate)
    allowing modern LLMs to think and write code continuously until the task is complete.
    """

    def __init__(self, runtime: RuntimeState, planner: Planner, max_turns: int = 25):
        self.runtime = runtime
        self.executor = Executor(runtime)
        self.planner = planner
        self.max_turns = max_turns

    def _normalize_plan(self, plan: list[PlanStep], tools: set[str]) -> list[PlanStep]:
        valid_tool_steps: list[PlanStep] = []
        llm_step: PlanStep | None = None

        for step in sorted(plan, key=lambda item: item.step):
            tool = (step.tool or "").strip()
            if tool == "llm":
                if llm_step is None:
                    llm_step = step
                continue
            if tool in tools:
                valid_tool_steps.append(step)

        if llm_step is None:
            llm_step = PlanStep(
                step=len(valid_tool_steps) + 1,
                task="Generate final answer for user",
                tool="llm",
                input={},
            )

        normalized: list[PlanStep] = []
        for index, step in enumerate(valid_tool_steps + [llm_step], start=1):
            normalized.append(
                PlanStep(
                    step=index,
                    task=step.task,
                    tool=step.tool,
                    input=step.input or {},
                )
            )
        return normalized

    async def run(self, message: str) -> AsyncGenerator[AgentEvent, None]:
        yield AgentEvent.agent_start(messages=message)

        self.runtime.context_manager.add_user_message(message)

        tool_schemas = self.runtime.tool_registry.get_schemas()
        turn_count = 0
        final_response = ""

        while turn_count < self.max_turns:
            turn_count += 1

            # 1. Manage context size and auto-compress if nearing limit
            if self.runtime.context_manager.need_compression():
                summary, usage = await self.runtime.chat_compactor.compress(self.runtime.context_manager)
                if summary:
                    self.runtime.context_manager.repplace_with_summary(summary=summary)
                    if usage:
                        self.runtime.context_manager.update_usage(usage)

            # 2. Get current full normalized conversation context
            messages = self.runtime.context_manager.get_messages()

            turn_text = ""
            turn_tool_calls: list[ToolCall] = []
            turn_usage: TokenUsage | None = None
            turn_error: str | None = None

            # 3. Stream model reasoning, content, and native tool calls
            async for event in self.runtime.client.chat_completion(
                message=messages,
                tools=tool_schemas if tool_schemas else None,
                stream=True,
            ):
                if event.type == StreamEventType.TEXT_DELTA and event.text_delta:
                    content = event.text_delta.content or ""
                    turn_text += content
                    yield AgentEvent.text_delta(content=content)

                elif event.type == StreamEventType.REASONING_DELTA and event.text_delta:
                    content = event.text_delta.content or ""
                    yield AgentEvent.thinking_delta(content=content)

                elif event.type == StreamEventType.TOOL_CALL_COMPLETE and event.tool_call:
                    turn_tool_calls.append(event.tool_call)

                elif event.type == StreamEventType.MESSAGE_COMPLETE:
                    turn_usage = event.usage
                    # Capture tool calls from non-streaming providers
                    if event.tool_calls and not turn_tool_calls:
                        turn_tool_calls.extend(event.tool_calls)

                elif event.type == StreamEventType.ERROR:
                    turn_error = event.error or "Unknown model error."

            if turn_error:
                final_response = turn_error
                yield AgentEvent.agent_error(error=turn_error)
                break

            if turn_usage:
                self.runtime.context_manager.latest_usage(turn_usage)
                self.runtime.context_manager.update_usage(turn_usage)

            # 4. If no tool calls were emitted, the agent has finished thinking and answered
            if not turn_tool_calls:
                self.runtime.context_manager.add_assistant_message(turn_text)
                final_response = turn_text
                yield AgentEvent.text_complete(turn_text)
                break

            # 5. Format assistant message with native tool calls
            formatted_tool_calls = [
                {
                    "id": tc.call_id or f"call_{idx}",
                    "type": "function",
                    "function": {
                        "name": tc.name,
                        "arguments": json.dumps(tc.arguments) if isinstance(tc.arguments, dict) else str(tc.arguments or "{}"),
                    },
                }
                for idx, tc in enumerate(turn_tool_calls)
            ]
            self.runtime.context_manager.add_assistant_message(turn_text, tool_calls=formatted_tool_calls)

            # 6. Execute all emitted tool calls and inject feedback into conversation history
            for tc in turn_tool_calls:
                call_id = tc.call_id or f"call_{tc.name}"
                args = tc.arguments if isinstance(tc.arguments, dict) else {}

                yield AgentEvent.tool_call_start(
                    call_id=call_id,
                    name=tc.name,
                    arguments=args,
                )

                executed = await self.executor.execute_tool_call(
                    call_id=call_id,
                    name=tc.name,
                    args=args,
                )

                yield AgentEvent.tool_call_complete(
                    executed.call_id,
                    executed.name,
                    executed.result,
                )

                self.runtime.context_manager.add_tool_message(
                    executed.call_id,
                    executed.result.to_model_output(),
                )

            self.runtime.context_manager.pruning_tool_outputs()

        if not final_response and turn_count >= self.max_turns:
            final_response = f"Agent reached maximum turn limit ({self.max_turns})."
        yield AgentEvent.agent_end(response=final_response)
