from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
import json
from typing import Any

from blockhost_cli.client.glm_compat import clean_markdown_json


@dataclass
class TextDelta():
    content:str


class StreamEventType(str,Enum):
    TEXT_DELTA = "text_delta"
    MESSAGE_COMPLETE = 'message_complete'
    ERROR = 'error'

    TOOL_CALL_START = "tool_call_start"
    TOOL_CALL_DELTA='tool_call_delta'
    TOOL_CALL_COMPLETE = "tool_call_complete"
    # Thinking models (GLM, DeepSeek-R1, Qwen...) stream reasoning separately
    # from content. Consumers that don't care can ignore these events.
    REASONING_DELTA = "reasoning_delta"

@dataclass
class TokenUsage:
    prompt_tokens :int = 0
    completion_tokens:int = 0
    total_tokens:int = 0
    cached_tokens:int = 0 

    def __add__(self,other:TokenUsage):
        return TokenUsage(prompt_tokens = self.prompt_tokens + other.prompt_tokens,
                completion_tokens=self.completion_tokens+other.completion_tokens,
                total_tokens=self.total_tokens+other.total_tokens,
                cached_tokens=self.cached_tokens+other.cached_tokens if other.cached_tokens else 0 ,
                )
@dataclass 
class ToolCallDelta:
    call_id:str 
    name:str|None = None
    arguments_delta:str|None = ""
@dataclass
class ToolCall:
    call_id:str 
    name:str|None = None
    arguments:str|None = ""

@dataclass
class StreamEvent:
    type:StreamEventType
    text_delta:TextDelta|None = None
    error:str|None=None
    finished_reason:str|None = None
    tool_call_delta:ToolCall|None = None
    tool_call: ToolCall | None = None
    # All completed tool calls of a non-streaming completion (the streaming
    # path emits them one by one via TOOL_CALL_COMPLETE).
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage:TokenUsage|None = None

def parse_tool_call_arguments(args:str)->dict[str,Any]:
    """Parses tool-call arguments, tolerating markdown fences and truncation.

    Truncated or malformed JSON (output-token-limit cut-offs are common with
    thinking models) degrades to {"raw_arguments": ...} instead of raising —
    a crash here used to kill the whole stream.
    """
    if not args:
        return {}
    cleaned = clean_markdown_json(args) if isinstance(args, str) else args
    try:
        parsed = json.loads(cleaned)
        return parsed if isinstance(parsed, dict) else {"value": parsed}
    except json.JSONDecodeError:
        return {"raw_arguments": args}
@dataclass
class ToolResultMessage:
    tool_call_id :str
    content:str
    is_error:bool|None = None

    def to_open_ai_message(self)->dict[str,Any]:
        return {
            "role":"tool",
            "tool_call_id":self.tool_call_id,
            "content":self.content
        }
