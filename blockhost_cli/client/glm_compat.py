"""GLM / thinking-model compatibility helpers.

Reasoning models (GLM-4.5+, GLM-5, Qwen, DeepSeek-R1...) frequently "work"
inside their thinking block: they draft tool invocations as XML text
(<tool_call>...</tool_call>) instead of emitting native API tool calls, wrap
JSON in markdown fences, or stream reasoning that must never reach the user.
Shared by the LLM providers and the planner.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)
_TOOL_CALL_BLOCK_RE = re.compile(r"<tool_call>(.*?)(</tool_call>|$)", re.DOTALL)
_ARG_KEY_VALUE_RE = re.compile(
    r"<arg_key>(.*?)</arg_key>\s*<arg_value>(.*?)</arg_value>", re.DOTALL
)
_FUNC_TAG_RE = re.compile(r"<function=([^>\s]+)\s*>(.*?)</function>", re.DOTALL)
_PARAM_TAG_RE = re.compile(r"<parameter=([^>\s]+)\s*>(.*?)</parameter>", re.DOTALL)



def clean_markdown_json(text: str) -> str:
    """Strips Markdown code block formatting (```json ... ```) from LLM output."""
    if not isinstance(text, str):
        return text
    cleaned = text.strip()
    fenced = re.search(r"```(?:json|JSON)?\s*\n?([\s\S]*?)\n?```", cleaned)
    if fenced:
        return fenced.group(1).strip()
    cleaned = re.sub(r"^```(?:json|JSON)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


def strip_leaked_blocks(text: str) -> str:
    """Removes <think> reasoning blocks and <tool_call> XML from message text.

    Used both to clean a live response before it reaches the user and to
    sanitize history before resending it to the model (resending leaked XML
    teaches the model to keep emitting XML instead of native tool calls).
    """
    if not isinstance(text, str) or not text:
        return text or ""
    cleaned = _THINK_BLOCK_RE.sub("", text)
    cleaned = _TOOL_CALL_BLOCK_RE.sub("", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def _parse_tool_call_body(body: str) -> Optional[Dict[str, Any]]:
    """Parses the inner body of one <tool_call> block.

    Supports the dialects GLM/Qwen deployments actually emit:
      1. GLM-4.5+/GLM-5: <tool_call>tool_name\\n{"arg": "value"}</tool_call>
      2. Qwen/Hermes:     <tool_call>{"name": ..., "arguments": {...}}</tool_call>
      3. GLM-4 legacy:    <tool_call>tool_name<arg_key>k</arg_key><arg_value>v</arg_value></tool_call>
    """
    body = body.strip()
    if not body:
        return None

    # Dialect 4: <function=name><parameter=k>v</parameter></function>
    fn_match = _FUNC_TAG_RE.search(body)
    if fn_match:
        fn_name = fn_match.group(1).strip()
        fn_body = fn_match.group(2)
        fn_args: Dict[str, Any] = {}
        for pm in _PARAM_TAG_RE.finditer(fn_body):
            fn_args[pm.group(1).strip()] = pm.group(2).strip()
        if fn_name:
            return {"name": fn_name, "args": fn_args}

    # Dialect 3: legacy <arg_key>/<arg_value> pairs
    if "<arg_key>" in body:

        args: Dict[str, Any] = {}
        for m in _ARG_KEY_VALUE_RE.finditer(body):
            args[m.group(1).strip()] = m.group(2).strip()
        name = body.split("<arg_key>")[0].strip()
        if name and args:
            return {"name": name, "args": args}
        return None

    # Dialect 2: pure JSON envelope
    if body.startswith("{"):
        try:
            payload = json.loads(clean_markdown_json(body))
        except Exception:
            return None
        if isinstance(payload, dict) and payload.get("name"):
            args = payload.get("arguments", payload.get("parameters", {}))
            if isinstance(args, str):
                try:
                    args = json.loads(clean_markdown_json(args))
                except Exception:
                    args = {}
            if not isinstance(args, dict):
                args = {}
            return {"name": str(payload["name"]), "args": args}
        return None

    # Dialect 1: bare tool name on the first line, JSON args after it.
    # The separator may be a real newline or a literal "\n" escape sequence.
    name, sep, json_part = body.partition("\n")
    if not sep:
        name, sep, json_part = body.partition("\\n")
    if not sep and "{" in body:
        brace = body.index("{")
        name, json_part = body[:brace], body[brace:]
        sep = "{"
    name = name.strip()
    json_part = json_part.strip()
    if not name:
        return None
    if not json_part:
        return {"name": name, "args": {}}
    try:
        args = json.loads(clean_markdown_json(json_part))
        return {"name": name, "args": args if isinstance(args, dict) else {}}
    except Exception:
        return None


def extract_tool_calls_from_text(
    text: str,
) -> Tuple[List[Dict[str, Any]], str, bool]:
    """Extracts tool calls a model leaked as <tool_call> XML text.

    Returns (tool_calls, cleaned_text, had_truncated_call). `cleaned_text` has
    all tool_call blocks removed so raw XML never reaches the user. The
    truncated flag is True when a block was cut off before </tool_call>
    (token-limit hit), which signals the caller to re-issue the request.
    """
    tool_calls: List[Dict[str, Any]] = []
    had_truncated = False

    def _collect(match: re.Match) -> str:
        nonlocal had_truncated
        body, closer = match.group(1), match.group(2)
        if not closer and body.strip():
            had_truncated = True
        parsed = _parse_tool_call_body(body)
        if parsed and parsed["name"]:
            tool_calls.append({"name": parsed["name"], "args": parsed["args"]})
        return ""

    cleaned = _TOOL_CALL_BLOCK_RE.sub(_collect, text) if isinstance(text, str) else ""
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return tool_calls, cleaned, had_truncated


class XMLStreamMask:
    """Suppresses leaked <tool_call>/<think> XML from streamed content deltas.

    Token chunks can split the markers across boundaries, so incoming text is
    buffered: everything before a marker is emitted, the marker and its block
    are swallowed, and a trailing partial marker is held back until the next
    chunk resolves it. flush() releases whatever is still held at stream end.
    """

    _STARTS = ("<tool_call>", "<think>")
    _ENDS = ("</tool_call>", "</think>")

    def __init__(self) -> None:
        self._buffer = ""
        self._suppressing = False

    def feed(self, text: str) -> str:
        self._buffer += text
        out: List[str] = []
        while True:
            if self._suppressing:
                idx, tag = self._find(self._ENDS)
                if idx is None:
                    keep = self._partial_tail(self._ENDS)
                    self._buffer = self._buffer[len(self._buffer) - keep:]
                    return "".join(out)
                self._buffer = self._buffer[idx + len(tag):]
                self._suppressing = False
                continue
            idx, tag = self._find(self._STARTS)
            if idx is None:
                keep = self._partial_tail(self._STARTS)
                emit_upto = len(self._buffer) - keep
                out.append(self._buffer[:emit_upto])
                self._buffer = self._buffer[emit_upto:]
                return "".join(out)
            out.append(self._buffer[:idx])
            self._buffer = self._buffer[idx + len(tag):]
            self._suppressing = True

    def flush(self) -> str:
        if self._suppressing:
            self._buffer = ""
            return ""
        out, self._buffer = self._buffer, ""
        return out

    def _find(self, tags) -> Tuple[Optional[int], Optional[str]]:
        best_idx: Optional[int] = None
        best_tag: Optional[str] = None
        for tag in tags:
            idx = self._buffer.find(tag)
            if idx != -1 and (best_idx is None or idx < best_idx):
                best_idx, best_tag = idx, tag
        return best_idx, best_tag

    def _partial_tail(self, tags) -> int:
        """Length of the buffer suffix that is a proper prefix of any tag."""
        longest = max(len(t) for t in tags) - 1
        for keep in range(min(longest, len(self._buffer)), 0, -1):
            suffix = self._buffer[-keep:]
            if any(t.startswith(suffix) for t in tags):
                return keep
        return 0
