import asyncio
import io
import sys
from pathlib import Path
from unittest.mock import patch
import pytest

from textual import events
from textual.app import App
from blockhost_cli.config.config import Config
from blockhost_cli.ui.app import BlockhostApp
from blockhost_cli.ui.minimal import ModernUI
from blockhost_cli.ui.widgets import ChatInput, InputBar, UserMessage


def test_chat_input_multiline_paste():
    """Verify that pasting multiline text does not truncate to the first line."""
    class TestApp(App):
        def compose(self):
            yield ChatInput(id="chat-input")

    async def _run():
        app = TestApp()
        async with app.run_test() as pilot:
            inp = app.query_one(ChatInput)
            multiline_text = (
                "def solve_problem():\n"
                "    items = [1, 2, 3]\n"
                "    total = sum(items)\n"
                "    return total"
            )
            # Simulate terminal bracketed paste event
            inp.post_message(events.Paste(multiline_text))
            await pilot.pause()

            assert inp.value == multiline_text
            assert inp.get_content_height(None, None, 80) == 4

    asyncio.run(_run())


def test_chat_input_very_big_paragraph_paste():
    """Verify that pasting a very big paragraph preserves all content."""
    class TestApp(App):
        def compose(self):
            yield ChatInput(id="chat-input")

    async def _run():
        app = TestApp()
        async with app.run_test() as pilot:
            inp = app.query_one(ChatInput)
            big_paragraph = "Here is a detailed explanation of the system architecture. " * 300  # ~17,700 chars
            inp.post_message(events.Paste(big_paragraph))
            await pilot.pause()

            assert inp.value == big_paragraph
            assert len(inp.value) == len(big_paragraph)

    asyncio.run(_run())


def test_chat_input_shift_enter_and_vertical_navigation():
    """Verify Shift+Enter inserts newlines and Up/Down arrows navigate lines."""
    class TestApp(App):
        def compose(self):
            yield ChatInput(id="chat-input")

    async def _run():
        app = TestApp()
        async with app.run_test() as pilot:
            inp = app.query_one(ChatInput)
            inp.value = "line1\nline2\nline3"
            inp.cursor_position = len(inp.value)  # at end of line3
            await pilot.pause()

            # Press Up arrow -> should move cursor to line2
            await pilot.press("up")
            await pilot.pause()
            line_idx, col = inp._offset_to_line_col(inp.cursor_position)
            assert line_idx == 1

            # Press Up arrow -> should move cursor to line1
            await pilot.press("up")
            await pilot.pause()
            line_idx, col = inp._offset_to_line_col(inp.cursor_position)
            assert line_idx == 0

            # Press Down arrow -> should move cursor back to line2
            await pilot.press("down")
            await pilot.pause()
            line_idx, col = inp._offset_to_line_col(inp.cursor_position)
            assert line_idx == 1

            # Test shift+enter inserts newline
            inp.value = "first"
            inp.cursor_position = 5
            await pilot.press("shift+enter")
            await pilot.pause()
            assert inp.value == "first\n"

    asyncio.run(_run())


def test_blockhost_app_multiline_submission():
    """Verify that submitting multiline text in BlockhostApp resolves wait_for_input with full text."""
    async def _run():
        app = BlockhostApp(title="Test", cwd="/test")
        async with app.run_test() as pilot:
            chat = app.chat
            fut = chat.wait_for_input()
            inp = chat.query_one("#chat-input", ChatInput)

            multiline_prompt = "Traceback:\n  File foo.py, line 10\nValueError: invalid input"
            inp.post_message(events.Paste(multiline_prompt))
            await pilot.pause()

            # Press enter to submit
            await pilot.press("enter")
            await pilot.pause()

            assert fut.done()
            assert fut.result() == multiline_prompt

    asyncio.run(_run())


def test_minimal_ui_multiline_bracketed_paste(tmp_path: Path):
    """Verify ModernUI.prompt_user captures bracketed paste blocks in minimal CLI mode."""
    cfg = Config(cwd=tmp_path)
    ui = ModernUI(cfg)

    pasted_snippet = "\x1b[200~def add(a, b):\n    return a + b\x1b[201~"
    mock_stdin = io.StringIO(pasted_snippet)

    with patch("sys.stdin", mock_stdin), patch("sys.stdin.isatty", return_value=True):
        res = ui.prompt_user()
        assert res == "def add(a, b):\n    return a + b"


def test_user_message_multiline_indent():
    """Verify UserMessage formats multiline prompts cleanly."""
    class TestApp(App):
        def compose(self):
            yield UserMessage("line 1\nline 2\nline 3", id="msg")

    async def _run():
        app = TestApp()
        async with app.run_test() as pilot:
            msg = app.query_one("#msg", UserMessage)
            rendered = str(msg.render())
            assert "❯ line 1" in rendered
            assert "  line 2" in rendered
            assert "  line 3" in rendered

    asyncio.run(_run())
