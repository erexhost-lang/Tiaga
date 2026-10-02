"""OpenAI Provider Implementation - handles OpenAI and OpenAI-compatible APIs"""

import json
from typing import Any, AsyncGenerator, Dict, List
from openai import AsyncOpenAI

from blockhost_cli.client.glm_compat import XMLStreamMask, extract_tool_calls_from_text, strip_leaked_blocks
from blockhost_cli.client.response import StreamEvent, StreamEventType, TextDelta, TokenUsage, ToolCall, ToolCallDelta, parse_tool_call_arguments
from blockhost_cli.client.providers.base import BaseLLMProvider, ProviderConfig

# Tool outputs above this size flood the context and push reasoning models
# past their output limit mid-answer.
_MAX_TOOL_OUTPUT_CHARS = 6000


class OpenAIProvider(BaseLLMProvider):
    """OpenAI and OpenAI-compatible API provider"""

    async def initialize(self) -> None:
        """Initialize OpenAI async client"""
        self.client = AsyncOpenAI(
            api_key=self.config.api_key,
            base_url=self.config.base_url,
        )

    async def close(self) -> None:
        """Close the OpenAI client"""
        if self.client:
            await self.client.close()
            self.client = None

    def build_tools(self, tools: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Convert tools to OpenAI format"""
        return [
            {
                "type": "function",
                "function": {
                    "name": tool["name"],
                    "description": tool.get("description", ""),
                    "parameters": tool.get("parameters", {"type": "object", "properties": {}}),
                },
            }
            for tool in tools
        ]

    def normalize_messages(self, messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Normalize messages to OpenAI format, sanitized for strict providers.

        Thinking models (GLM...) reject orphan tool results, and re-sending
        leaked <tool_call> XML in assistant history teaches the model to keep
        emitting XML instead of native tool calls — so both are cleaned here.
        """
        normalized: List[Dict[str, Any]] = []
        for message in messages:
            role = message.get("role", "user")
            content = message.get("content", "")

            if isinstance(content, (dict, list)):
                safe_content = json.dumps(content)
            elif content is None:
                safe_content = ""
            else:
                safe_content = str(content)

            if role == "assistant":
                safe_content = strip_leaked_blocks(safe_content)
                # Drop turns that carry nothing actionable (e.g. a reasoning
                # model that returned only thinking text).
                if not safe_content and not message.get("tool_calls"):
                    continue

            item: Dict[str, Any] = {
                "role": role,
                "content": safe_content,
            }

            if role == "assistant" and message.get("tool_calls"):
                tool_calls: List[Dict[str, Any]] = []
                for call in message.get("tool_calls", []):
                    function_obj = call.get("function", {})
                    args = function_obj.get("arguments", "")
                    if not isinstance(args, str):
                        args = json.dumps(args)

                    tool_calls.append(
                        {
                            "id": call.get("id", ""),
                            "type": "function",
                            "function": {
                                "name": function_obj.get("name", ""),
                                "arguments": args,
                            },
                        }
                    )
                item["tool_calls"] = tool_calls

            if role == "tool":
                if message.get("tool_call_id"):
                    item["tool_call_id"] = message["tool_call_id"]
                else:
                    continue  # orphan tool result — strict providers reject it
                if len(item["content"]) > _MAX_TOOL_OUTPUT_CHARS:
                    head = item["content"][:4000]
                    tail = item["content"][-1500:]
                    item["content"] = (
                        f"{head}\n\n...[output truncated, {len(item['content'])} chars total]...\n\n{tail}"
                    )

            normalized.append(item)

        # A tool message must directly follow an assistant turn with tool_calls.
        sanitized: List[Dict[str, Any]] = []
        for item in normalized:
            if item["role"] == "tool":
                prev = sanitized[-1] if sanitized else None
                if not (prev and prev["role"] == "assistant" and prev.get("tool_calls")):
                    continue
            sanitized.append(item)

        # Merge consecutive same-role messages so ChatML format is never broken.
        merged: List[Dict[str, Any]] = []
        for item in sanitized:
            if merged and merged[-1]["role"] == item["role"] and item["role"] in ("user", "system", "assistant"):
                prev = merged[-1]
                prev["content"] = (prev.get("content", "") + "\n\n" + item.get("content", "")).strip()
                if item.get("tool_calls"):
                    prev["tool_calls"] = (prev.get("tool_calls") or []) + item["tool_calls"]
            else:
                merged.append(item)
        return merged

    async def chat_completion(
        self,
        messages: List[Dict[str, Any]],
        tools: List[Dict[str, Any]] | None = None,
        stream: bool = True,
        tool_choice: str | None = None,
    ) -> AsyncGenerator[StreamEvent, None]:
        """Execute chat completion with OpenAI API"""
        if not self.client:
            await self.initialize()

        normalized_messages = self.normalize_messages(messages)
        kwargs = {
            "model": self.config.model_name,
            "messages": normalized_messages,
            "stream": stream,
        }

        if tools:
            kwargs["tools"] = self.build_tools(tools)
            kwargs["tool_choice"] = tool_choice or "auto"

        # Retry logic
        for attempt in range(3):
            try:
                if stream:
                    async for event in self._stream_response(kwargs):
                        yield event
                else:
                    event = await self._non_stream_response(kwargs)
                    yield event
                return
            except Exception as e:
                if attempt < 2:
                    import asyncio
                    wait_time = 2 ** attempt
                    await asyncio.sleep(wait_time)
                else:
                    yield StreamEvent(
                        type=StreamEventType.ERROR,
                        error=str(e),
                    )
                    return

    async def _stream_response(
        self, kwargs: Dict[str, Any]
    ) -> AsyncGenerator[StreamEvent, None]:
        """Handle streaming response from OpenAI"""
        response = await self.client.chat.completions.create(**kwargs)
        finish_reason: str | None = None
        usage: TokenUsage | None = None
        tool_calls: Dict[int, Dict[str, Any]] = {}
        # Swallows <think>/<tool_call> XML that reasoning models leak into
        # content, even when the markers split across token boundaries.
        mask = XMLStreamMask()

        async for chunk in response:
            if hasattr(chunk, "usage") and chunk.usage:
                usage = TokenUsage(
                    prompt_tokens=chunk.usage.prompt_tokens,
                    completion_tokens=chunk.usage.completion_tokens,
                    total_tokens=chunk.usage.total_tokens,
                    cached_tokens=getattr(chunk.usage, "cached_tokens", None),
                )

            if not chunk.choices:
                continue

            choice = chunk.choices[0]
            delta = choice.delta

            if choice.finish_reason:
                finish_reason = choice.finish_reason

            reasoning = getattr(delta, "reasoning_content", None) or getattr(delta, "reasoning", None)
            if reasoning:
                yield StreamEvent(
                    type=StreamEventType.REASONING_DELTA,
                    text_delta=TextDelta(content=reasoning),
                )

            if delta.content:
                visible = mask.feed(delta.content)
                if visible:
                    yield StreamEvent(
                        type=StreamEventType.TEXT_DELTA,
                        text_delta=TextDelta(content=visible),
                    )

            if delta.tool_calls:
                for tc in delta.tool_calls:
                    idx = tc.index

                    if idx not in tool_calls:
                        tool_calls[idx] = {
                            "id": tc.id or "",
                            "name": tc.function.name or "" if tc.function else "",
                            "arguments": "",
                        }
                        if tc.function and tc.function.name:
                            yield StreamEvent(
                                type=StreamEventType.TOOL_CALL_START,
                                tool_call_delta=ToolCallDelta(
                                    call_id=tool_calls[idx]["id"],
                                    name=tc.function.name,
                                ),
                            )

                    if tc.function and tc.function.arguments:
                        tool_calls[idx]["arguments"] += tc.function.arguments
                        yield StreamEvent(
                            type=StreamEventType.TOOL_CALL_DELTA,
                            tool_call_delta=ToolCallDelta(
                                call_id=tool_calls[idx]["id"],
                                name=tool_calls[idx]["name"],
                                arguments_delta=tc.function.arguments,
                            ),
                        )

        tail = mask.flush()
        if tail:
            yield StreamEvent(
                type=StreamEventType.TEXT_DELTA,
                text_delta=TextDelta(content=tail),
            )

        for idx, tc in tool_calls.items():
            # parse_tool_call_arguments degrades to {"raw_arguments": ...} on
            # truncated/malformed JSON instead of crashing the stream.
            yield StreamEvent(
                type=StreamEventType.TOOL_CALL_COMPLETE,
                tool_call=ToolCall(
                    call_id=tc["id"],
                    name=tc["name"],
                    arguments=parse_tool_call_arguments(tc["arguments"]),
                ),
            )

        yield StreamEvent(
            type=StreamEventType.MESSAGE_COMPLETE,
            finished_reason=finish_reason,
            usage=usage,
        )

    async def _non_stream_response(
        self, kwargs: Dict[str, Any]
    ) -> StreamEvent:
        """Handle non-streaming response from OpenAI"""
        response = await self.client.chat.completions.create(**kwargs)
        choice = response.choices[0]
        message = choice.message

        content = message.content or ""
        # Reasoning models can place the entire answer inside their thinking
        # block; recover <tool_call> XML from it so nothing is silently lost.
        reasoning = getattr(message, "reasoning_content", None) or getattr(message, "reasoning", None) or ""
        cleaned_content = strip_leaked_blocks(content)
        completed_tool_calls: List[ToolCall] = []
        for tc in message.tool_calls or []:
            args = tc.function.arguments if tc.function else ""
            completed_tool_calls.append(
                ToolCall(
                    call_id=tc.id,
                    name=tc.function.name if tc.function else None,
                    arguments=parse_tool_call_arguments(args),
                )
            )
        leaked, _, _ = extract_tool_calls_from_text(content)
        for leaked_call in leaked:
            completed_tool_calls.append(
                ToolCall(
                    call_id=f"leaked-{len(completed_tool_calls)}",
                    name=leaked_call["name"],
                    arguments=leaked_call["args"],
                )
            )

        usage = None

        if response.usage:
            usage = TokenUsage(
                prompt_tokens=response.usage.prompt_tokens,
                completion_tokens=response.usage.completion_tokens,
                total_tokens=response.usage.total_tokens,
                cached_tokens=getattr(response.usage, "cached_tokens", None),
            )

        return StreamEvent(
            type=StreamEventType.MESSAGE_COMPLETE,
            text_delta=TextDelta(cleaned_content) if cleaned_content else (TextDelta(content) if content else None),
            finished_reason=choice.finish_reason,
            tool_calls=completed_tool_calls,
            usage=usage,
        )

    def get_capabilities(self) -> Dict[str, Any]:
        """Get OpenAI provider capabilities"""
        return {
            "supports_streaming": True,
            "supports_tool_calls": True,
            "supports_vision": True,
            "supports_parallel_tools": True,
        }

    def validate_temperature(self, temperature: float) -> float:
        """Validate temperature for OpenAI (0.0 - 2.0)"""
        return max(0.0, min(2.0, temperature))
