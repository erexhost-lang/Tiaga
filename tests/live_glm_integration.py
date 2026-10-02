"""Live integration test: Tiaga's real provider + planner against NVIDIA GLM.

Not a GUI test — drives the exact production code path (LLM_client ->
provider_factory -> OpenAIProvider -> Planner) against the real
z-ai/glm-5.3-flash endpoint on NVIDIA NIM.

Run:  TIAGA_API_KEY=<key> .venv/bin/python tests/live_glm_integration.py
"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from blockhost_cli.config.config import Config
from blockhost_cli.client.llm_client import LLM_client
from blockhost_cli.client.response import StreamEventType
from blockhost_cli.core.planner import Planner

API_KEY = os.environ["TIAGA_API_KEY"]
results: list[tuple[str, str, str]] = []


def record(name: str, ok: bool, detail: str) -> None:
    results.append((name, "PASS" if ok else "FAIL", detail))


def make_config() -> Config:
    cfg = Config(mcp_servers={})
    cfg.model_name = "z-ai/glm-5.3-flash"
    cfg.base_url = "https://integrate.api.nvidia.com/v1"
    cfg.api_key = API_KEY
    return cfg


async def test_provider_nonstream_forced_tool_call():
    """Provider must surface a native submit_plan tool call (required mode)."""
    cfg = make_config()
    client = LLM_client(cfg)
    events = []
    async for ev in client.chat_completion(
        message=[{"role": "user", "content": (
            "Plan: read the file notes.txt then summarize it. "
            "Submit the plan with the submit_plan tool."
        )}],
        tools=[{
            "name": "submit_plan",
            "description": "Submit the execution plan.",
            "parameters": {
                "type": "object",
                "properties": {
                    "steps": {
                        "type": "array",
                        "items": {"type": "object", "properties": {
                            "step": {"type": "integer"},
                            "task": {"type": "string"},
                            "tool": {"type": "string"},
                            "input": {"type": "object"},
                        }},
                    }
                },
                "required": ["steps"],
            },
        }],
        stream=False,
        tool_choice="required",
    ):
        events.append(ev)
    await client.close_client()

    completed = [e for e in events if e.type == StreamEventType.MESSAGE_COMPLETE]
    errs = [e for e in events if e.type == StreamEventType.ERROR]
    tool_names = [tc.name for e in completed for tc in (e.tool_calls or [])]
    ok = bool(completed) and not errs and "submit_plan" in tool_names
    record(
        "provider non-stream + tool_choice=required",
        ok,
        f"events={len(events)} tool_calls={tool_names} errors={[e.error for e in errs][:1]}",
    )


async def test_provider_streaming_reasoning_and_content():
    """Streaming path: reasoning deltas and/or text flow, no crash, clean XML."""
    cfg = make_config()
    client = LLM_client(cfg)
    counts: dict[str, int] = {}
    text = ""
    async for ev in client.chat_completion(
        message=[{"role": "user", "content": "Reply with exactly one short sentence about the sea."}],
        stream=True,
    ):
        counts[ev.type.value] = counts.get(ev.type.value, 0) + 1
        if ev.type == StreamEventType.TEXT_DELTA and ev.text_delta:
            text += ev.text_delta.content
        if ev.type == StreamEventType.ERROR:
            record("provider streaming", False, f"error: {ev.error}")
            await client.close_client()
            return
    await client.close_client()
    ok = counts.get("message_complete", 0) >= 1 and bool(text.strip())
    record(
        "provider streaming (reasoning/text/complete)",
        ok,
        f"counts={counts} text_head={text.strip()[:60]!r} xml_leak={'<tool_call>' in text or '<think>' in text}",
    )


async def test_planner_end_to_end_real_model():
    """Full Planner path: GLM must return a validated plan via submit_plan."""
    cfg = make_config()
    client = LLM_client(cfg)
    planner = Planner(client)
    schemas = [{
        "name": "read_file",
        "description": "Reads a file from disk.",
        "parameters": {
            "type": "object",
            "properties": {"file_path": {"type": "string", "description": "path"}},
            "required": ["file_path"],
        },
    }]
    plan = await planner.create_plan(
        "Read the file README.md and then summarize what this project does.",
        available_tools=["read_file"],
        tool_schemas=schemas,
    )
    await client.close_client()
    tools_used = [s.tool for s in plan]
    ok = bool(plan) and all(t in ("read_file",) for t in tools_used)
    inputs_valid = all("file_path" in s.input for s in plan if s.tool == "read_file")
    record(
        "planner end-to-end (real GLM)",
        ok and inputs_valid,
        f"plan={[(s.step, s.tool, s.input) for s in plan]}",
    )


async def main():
    await test_provider_nonstream_forced_tool_call()
    await test_provider_streaming_reasoning_and_content()
    await test_planner_end_to_end_real_model()
    print()
    for name, status, detail in results:
        print(f"[{status}] {name}\n       {detail}")
    failed = [r for r in results if r[1] == "FAIL"]
    print(f"\n{len(results) - len(failed)}/{len(results)} live checks passed")
    sys.exit(1 if failed else 0)


asyncio.run(main())
