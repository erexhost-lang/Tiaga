"""Regression tests for GLM / thinking-model handling in the Tiaga harness.

Covers the failure modes seen in production on Trivia with GLM-5.3-flash
(NVIDIA NIM) that also apply to Tiaga's provider/planner stack:
  - tool calls leaked as <tool_call> XML in content
  - plans/arguments wrapped in markdown fences or truncated by token limits
  - reasoning models narrating instead of emitting native tool calls
  - orphan tool results and leaked XML being resent in history
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from blockhost_cli.client.glm_compat import (
    XMLStreamMask,
    clean_markdown_json,
    extract_tool_calls_from_text,
    strip_leaked_blocks,
)
from blockhost_cli.client.providers.openai_provider import OpenAIProvider
from blockhost_cli.client.response import (
    StreamEvent,
    StreamEventType,
    TextDelta,
    ToolCall,
    parse_tool_call_arguments,
)
from blockhost_cli.core.planner import Planner


# --- glm_compat ---------------------------------------------------------------

def test_clean_markdown_json_strips_fences():
    assert clean_markdown_json('```json\n[{"a": 1}]\n```') == '[{"a": 1}]'
    assert clean_markdown_json('plain [1,2] stays') == 'plain [1,2] stays'


def test_strip_leaked_blocks_removes_xml_and_think():
    text = 'Sure <tool_call>write_file<arg_key>f</arg_key><arg_value>a</arg_value></tool_call> ok'
    assert strip_leaked_blocks(text) == "Sure  ok"
    assert strip_leaked_blocks("<think>plan</think>Answer.") == "Answer."


def test_extract_all_three_xml_dialects():
    glm45 = '<tool_call>write_file\n{"file_path": "a.tsx", "content": "x"}</tool_call>'
    qwen = '<tool_call>{"name": "read_file", "arguments": {"file_path": "b"}}</tool_call>'
    legacy = "<tool_call>execute_sql<arg_key>sql</arg_key><arg_value>SELECT 1</arg_value></tool_call>"
    for sample in (glm45, qwen, legacy):
        calls, cleaned, truncated = extract_tool_calls_from_text(sample)
        assert truncated is False
        assert len(calls) == 1
        assert "<tool_call>" not in cleaned
    calls, _, _ = extract_tool_calls_from_text(glm45)
    assert calls[0]["name"] == "write_file" and calls[0]["args"]["file_path"] == "a.tsx"
    calls, _, _ = extract_tool_calls_from_text(qwen)
    assert calls[0]["name"] == "read_file"
    calls, _, _ = extract_tool_calls_from_text(legacy)
    assert calls[0]["args"]["sql"] == "SELECT 1"


def test_extract_truncated_reports_flag():
    calls, _, truncated = extract_tool_calls_from_text('<tool_call>write_file\n{"file_path": "a"')
    assert truncated is True and calls == []


def test_stream_mask_handles_split_markers():
    mask = XMLStreamMask()
    out = mask.feed("hello <tool")
    out += mask.feed("_call>write_file\\n{}</tool")
    out += mask.feed("_call>world")
    assert out == "hello world"
    assert mask.flush() == ""


def test_stream_mask_think_and_flush():
    mask = XMLStreamMask()
    assert mask.feed("a <think>hidden</think> b") == "a  b"
    mask2 = XMLStreamMask()
    assert mask2.feed("tail <too") == "tail "
    assert mask2.flush() == "<too"


# --- response parsing ---------------------------------------------------------

def test_parse_tool_call_arguments_never_crashes():
    assert parse_tool_call_arguments("") == {}
    assert parse_tool_call_arguments('{"file_path": "a"}') == {"file_path": "a"}
    assert parse_tool_call_arguments('```json\n{"a": 1}\n```') == {"a": 1}
    truncated = '{"file_path": "src/App.tsx", "content": "import React'
    out = parse_tool_call_arguments(truncated)
    assert out == {"raw_arguments": truncated}  # degraded, not raised


def test_stream_event_has_tool_calls_default():
    ev = StreamEvent(type=StreamEventType.MESSAGE_COMPLETE)
    assert ev.tool_calls == []


# --- OpenAIProvider.normalize_messages ----------------------------------------

def _provider() -> OpenAIProvider:
    return OpenAIProvider.__new__(OpenAIProvider)  # no network init needed


def test_normalize_drops_orphan_tool_results():
    msgs = [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "plain answer"},
        {"role": "tool", "tool_call_id": "x", "content": "orphan"},
        {"role": "user", "content": "go on"},
    ]
    out = _provider().normalize_messages(msgs)
    assert all(m["role"] != "tool" for m in out)


def test_normalize_strips_leaked_xml_from_history():
    msgs = [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": '<tool_call>write_file\\n{"f": 1}</tool_call>'},
        {"role": "assistant", "tool_calls": [{"id": "c1", "function": {"name": "write_file", "arguments": "{}"}}], "content": ""},
        {"role": "tool", "tool_call_id": "c1", "content": "ok"},
    ]
    out = _provider().normalize_messages(msgs)
    assert "<tool_call>" not in json.dumps(out)
    assert any(m.get("tool_calls") for m in out)


def test_normalize_drops_empty_assistant_and_merges_users():
    msgs = [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": ""},
        {"role": "user", "content": "still there?"},
    ]
    out = _provider().normalize_messages(msgs)
    assert len(out) == 1 and out[0]["role"] == "user"
    assert "hi" in out[0]["content"] and "still there?" in out[0]["content"]


def test_normalize_truncates_huge_tool_output():
    msgs = [
        {"role": "user", "content": "read it"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "function": {"name": "read_file", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": "x" * 150000},
    ]
    out = _provider().normalize_messages(msgs)
    assert len(out[-1]["content"]) < 110000
    assert "output truncated" in out[-1]["content"]


# --- Planner ------------------------------------------------------------------

class _StubLLM:
    """Minimal LLM_client stand-in returning canned StreamEvents."""

    def __init__(self, events):
        self._events = events
        self.calls: list[dict[str, Any]] = []

    async def chat_completion(self, message, tools=None, stream=False, tool_choice=None):
        self.calls.append({"tools": tools, "tool_choice": tool_choice})
        for ev in self._events:
            yield ev


def _run_planner(events) -> tuple[list, _StubLLM]:
    stub = _StubLLM(events)
    plan = asyncio.run(Planner(stub).create_plan("do the thing", ["read_file"]))
    return plan, stub


def test_planner_parses_native_submit_plan_tool_call():
    steps = [{"step": 1, "task": "read", "tool": "read_file", "input": {"file_path": "a"}}]
    events = [StreamEvent(
        type=StreamEventType.MESSAGE_COMPLETE,
        tool_calls=[ToolCall(call_id="t1", name="submit_plan", arguments={"steps": steps})],
    )]
    plan, stub = _run_planner(events)
    assert [p.tool for p in plan] == ["read_file"]
    assert stub.calls[0]["tool_choice"] == "required"
    assert stub.calls[0]["tools"][0]["name"] == "submit_plan"


def test_planner_falls_back_to_fenced_json_text():
    events = [StreamEvent(
        type=StreamEventType.MESSAGE_COMPLETE,
        text_delta=TextDelta('```json\n[{"step":1,"task":"t","tool":"read_file","input":{"file_path":"a"}}]\n```'),
    )]
    plan, _ = _run_planner(events)
    assert [p.tool for p in plan] == ["read_file"]


def test_planner_ignores_brackets_inside_think_blocks():
    text = "<think>maybe [1, 2] or {broken</think>Here: [{\"step\":1,\"task\":\"t\",\"tool\":\"read_file\",\"input\":{\"file_path\":\"a\"}}]"
    events = [StreamEvent(type=StreamEventType.MESSAGE_COMPLETE, text_delta=TextDelta(text))]
    plan, _ = _run_planner(events)
    assert [p.tool for p in plan] == ["read_file"]


def test_planner_recovers_leaked_submit_plan_xml():
    text = (
        '<tool_call>submit_plan\\n{"steps": [{"step": 1, "task": "t", "tool": "read_file", '
        '"input": {"file_path": "a"}}]}</tool_call>'
    )
    events = [StreamEvent(type=StreamEventType.MESSAGE_COMPLETE, text_delta=TextDelta(text))]
    plan, _ = _run_planner(events)
    assert [p.tool for p in plan] == ["read_file"]


def test_planner_empty_plan_is_legitimate():
    events = [StreamEvent(
        type=StreamEventType.MESSAGE_COMPLETE,
        tool_calls=[ToolCall(call_id="t1", name="submit_plan", arguments={"steps": []})],
    )]
    plan, _ = _run_planner(events)
    assert plan == []
