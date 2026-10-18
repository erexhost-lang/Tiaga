"""UI bridge tests: event→UI mapping works for both the Textual TUI and the
minimal fallback, without needing a real terminal."""

import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from blockhost_cli.agent.events import AgentEvent, AgentEventType  # noqa: E402
from blockhost_cli.main import CLI, _MinimalUICompat, _tool_kind_for  # noqa: E402


class RecordingUI:
    def __init__(self):
        self.calls = []

    def begin_streaming(self, loading_text=None):
        self.calls.append(("begin", loading_text))

    def stream_assistant_delta(self, content):
        self.calls.append(("delta", content))

    def end_assistance(self):
        self.calls.append(("end",))

    def render_tool_call_start(self, call_id, tool_kind, name, arguments):
        self.calls.append(("tool_start", call_id, tool_kind, name, arguments))

    def render_tool_call_end(self, call_id, tool_kind, name, success, error=None,
                             output=None, metadata=None, diff=None,
                             truncated=False, exit_code=None):
        self.calls.append(("tool_end", call_id, name, success, diff, exit_code))

    def post_plan(self, items):
        self.calls.append(("plan", items))

    def post_message(self, text):
        self.calls.append(("note", text))

    def prompt_user(self, prompt_text=""):
        return ""

    def handle_confirmation(self, confirmation):
        return True

    def shutdown(self):
        self.calls.append(("shutdown",))


def _bare_cli(monkeypatch, events):
    """A CLI instance with __init__ bypassed; agent + ui stubbed."""
    cli = CLI.__new__(CLI)
    cli.ui = RecordingUI()
    cli._tui_mode = True
    cli.persistence_manager = types.SimpleNamespace(save_session=lambda s: None)
    cli.agent = types.SimpleNamespace(
        session=types.SimpleNamespace(
            increment_turn=lambda: None,
            session_id="s-123",
            created="now",
            updated="now",
            turn_count=1,
            title="",
            project_id="",
            project_name="",
            context_manager=types.SimpleNamespace(
                get_messages=lambda: [], total_usage=None
            ),
        ),
        run=lambda message: _agen(events),
    )
    return cli


async def _agen(events):
    for e in events:
        yield e


@pytest.mark.anyio
async def test_process_message_forwards_rich_fields(monkeypatch):
    events = [
        AgentEvent.plan([{"step": 1, "task": "inspect files", "tool": "list_dir", "input": {}}]),
        AgentEvent.tool_call_start("call-1", "write_file", {"path": "a.py", "content": "x"}),
        AgentEvent.tool_call_complete(
            "call-1",
            "write_file",
            types.SimpleNamespace(
                success=True,
                error=None,
                output="wrote file",
                display_output=None,
                metadata={"path": "a.py"},
                diff=None,
                truncated=False,
                exit_code=None,
            ),
        ),
        AgentEvent.text_delta("hello "),
        AgentEvent.text_delta("world"),
        AgentEvent.text_complete("hello world"),
    ]
    cli = _bare_cli(monkeypatch, events)
    result = await cli._process_message("do a thing")

    assert result == "hello world"
    calls = cli.ui.calls
    assert ("plan", [("inspect files  [list_dir]", "pending")]) in calls
    assert ("tool_start", "call-1", "write", "write_file", {"path": "a.py", "content": "x"}) in calls
    assert ("tool_end", "call-1", "write_file", True, None, None) in calls
    assert any(c[0] == "begin" for c in calls)
    assert ("delta", "hello ") in calls and ("delta", "world") in calls
    assert ("end",) in calls


@pytest.mark.anyio
async def test_process_message_end_stream_on_error(monkeypatch):
    class ExplodingAgent:
        session = types.SimpleNamespace(increment_turn=lambda: None)

        async def run(self, message):
            raise RuntimeError("boom")
            yield  # pragma: no cover

    cli = CLI.__new__(CLI)
    cli.ui = RecordingUI()
    cli._tui_mode = True
    cli.agent = ExplodingAgent()

    result = await cli._process_message("x")
    assert result is None
    assert ("note", "agent crashed: boom") in cli.ui.calls
    assert ("end",) in cli.ui.calls  # finally always closes the stream block


def test_tool_kind_inference():
    assert _tool_kind_for("read_file") == "read"
    assert _tool_kind_for("edit") == "write"
    assert _tool_kind_for("shell") == "exec"
    assert _tool_kind_for("web_search") == "tool"


def test_minimal_compat_maps_rich_interface():
    inner_calls = []

    class InnerModern:
        def print_welcome(self, user_display=None):
            inner_calls.append(("welcome", user_display))

        def stream(self, content):
            inner_calls.append(("stream", content))

        def end_stream(self):
            inner_calls.append(("end_stream",))

        def render_tool_call_start(self, name, arguments):
            inner_calls.append(("tcs", name, arguments))

        def render_tool_call_end(self, name, success, error=None):
            inner_calls.append(("tce", name, success, error))

        def post_message(self, text):
            inner_calls.append(("note", text))

        def prompt_user(self):
            return "in"

        def handle_confirmation(self, confirmation):
            return True

        def shutdown(self):
            inner_calls.append(("shutdown",))

    ui = _MinimalUICompat(InnerModern())
    ui.begin_streaming()
    ui.stream_assistant_delta("x")
    ui.end_assistance()
    ui.render_tool_call_start("c1", "read", "read_file", {"path": "p"})
    ui.render_tool_call_end("c1", "read", "read_file", False, error="nope")
    ui.post_plan([("1", "t")])
    ui.post_message("note")
    assert ui.prompt_user() == "in"

    assert ("stream", "x") in inner_calls
    assert ("end_stream",) in inner_calls
    assert ("tcs", "read_file", {"path": "p"}) in inner_calls
    assert ("tce", "read_file", False, "nope") in inner_calls
    assert ("note", "note") in inner_calls


def test_session_rows_title_first_latest_last():
    from blockhost_cli.main import _format_session_rows

    sessions = [
        {"session_id": "0147374c-aaaa", "title": "Fix broken tests", "updated_at": "2026-10-02T15:38:00", "turn_count": 2},
        {"session_id": "4ba510a4-bbbb", "title": "", "updated_at": "2026-10-02T15:34:00", "turn_count": 1},
        {"session_id": "6d9394f0-cccc", "title": "Explain capabilities", "updated_at": "2026-10-02T15:29:00", "turn_count": 0},
    ]
    rows = _format_session_rows(sessions, current_id="0147374c-aaaa")
    assert rows[0].startswith("  Explain capabilities")       # oldest first
    assert rows[1].startswith("  (untitled)")                  # no title -> fallback
    assert rows[2].startswith("  Fix broken tests")            # latest at bottom
    assert "← current" in rows[2]                              # active marked
    assert "(0147374c)" in rows[2]                             # short id kept
    # uuids no longer lead any row
    assert all(not r.strip().startswith(("0147", "4ba5", "6d93")) for r in rows)


def test_session_picker_search_filter():
    import asyncio

    from blockhost_cli.ui.app import BlockhostApp, SessionPickerScreen

    async def run():
        rows = [
            {"session_id": "a1", "title": "Fix broken tests", "updated_at": "2026-10-02T15:38:00", "turn_count": 2},
            {"session_id": "b2", "title": "Respond PONG", "updated_at": "2026-10-02T15:34:00", "turn_count": 1},
            {"session_id": "c3", "title": "Explain capabilities", "updated_at": "2026-10-02T15:29:00", "turn_count": 0},
        ]
        app = BlockhostApp(title="pick-test", cwd="/tmp")
        async with app.run_test(size=(100, 30)) as pilot:
            picker = SessionPickerScreen(rows=rows, current_id="a1")
            await app.push_screen(picker)
            await pilot.pause()
            # sorted ascending: latest last and preselected
            ids = [o.id for o in picker.query_one("#session-list").options]
            assert ids == ["c3", "b2", "a1"]
            assert picker.query_one("#session-list").highlighted == 2
            # search filters by title substring
            picker.query_one("#session-search").value = "pong"
            picker._populate()
            assert [o.id for o in picker.query_one("#session-list").options] == ["b2"]
            # and by id fragment
            picker.query_one("#session-search").value = "a1"
            picker._populate()
            assert [o.id for o in picker.query_one("#session-list").options] == ["a1"]

    asyncio.run(run())


def test_swap_session_rewires_orchestrator_context():
    """Restoring a session must reach the MODEL, not just agent.session."""
    import asyncio

    from blockhost_cli.agent.agent import Agent
    from blockhost_cli.agent.session import Session
    from blockhost_cli.config.config import Config

    async def run():
        config = Config(mcp_servers={})
        agent = Agent(config)
        await agent.session.initialize()
        await agent.__aenter__()
        old_cm = agent.orchestrator.runtime.context_manager
        old_cm.add_user_message("older conversation")

        new_session = Session(config=config)
        await new_session.initialize()
        new_session.context_manager.add_user_message("restored message one")
        new_session.context_manager.add_assistant_message("restored answer")
        await agent.swap_session(new_session)

        assert agent.session is new_session
        # the orchestrator's runtime now points at the NEW context manager
        assert agent.orchestrator.runtime.context_manager is new_session.context_manager
        assert agent.orchestrator.runtime.context_manager is not old_cm
        msgs = agent.orchestrator.runtime.context_manager.get_messages()
        assert any("restored message one" in str(m) for m in msgs)
        await agent.__aexit__(None, None, None)

    asyncio.run(run())


def test_chat_screen_busy_indicator_and_duplicate_input_guard():
    """Verify that busy state animates cursor & status row, updates placeholder,
    and protects against duplicate prompt submissions while the agent is busy."""
    import asyncio
    from blockhost_cli.ui.app import BlockhostApp
    from textual.widgets import Input

    async def run():
        app = BlockhostApp(title="busy-test", cwd="/tmp")
        async with app.run_test(size=(100, 30)) as pilot:
            chat = app._chat_screen
            await pilot.pause()

            # Initially idle
            assert not chat.is_busy()
            chat_input = chat.query_one("#chat-input", Input)
            cursor = chat.query_one("#input-cursor")
            assert str(cursor.render()) == "❯"

            # Set busy (Thinking)
            chat.set_busy("Thinking")
            assert chat.is_busy()
            await pilot.pause()

            # Check that cursor updated to spinner frame and placeholder shows working
            assert str(cursor.render()) in chat.SPINNER_FRAMES
            assert "Working… (Thinking)" in chat_input.placeholder

            # Submit input while busy without pending input -> should reject duplicate submission!
            chat_input.value = "run another command"
            chat.on_input_submitted(Input.Submitted(chat_input, "run another command"))
            await pilot.pause()

            # Value should NOT be cleared because it was rejected
            assert chat_input.value == "run another command"

            # Clear busy -> restores idle state
            chat.clear_busy()
            assert not chat.is_busy()
            assert str(cursor.render()) == "❯"
            assert "Ask anything…" in chat_input.placeholder

            # When waiting for input, submission is accepted and clears value
            fut = chat.wait_for_input()
            assert not chat.is_busy()
            chat_input.value = "my user prompt"
            chat.on_input_submitted(Input.Submitted(chat_input, "my user prompt"))
            assert fut.done()
            assert fut.result() == "my user prompt"
            assert chat_input.value == ""

    asyncio.run(run())

