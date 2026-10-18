"""
ui/widgets.py
-------------
Reusable Textual widgets that map 1-to-1 to the visual blocks in the
reference screenshots:

  • RainbowBorder      – the thin coloured gradient bar at the very top
  • ToolCallBlock      – collapsible "tool call" card (green outline)
  • AssistantMessage   – plain streaming text region
  • PlanPanel          – the "Plan" todo list panel
  • InputBar           – bottom input with hint labels
  • FooterBar          – key-binding strip at the bottom
  • DiffView           – right-hand diff panel (approval screen)
  • ApprovalSidebar    – left-hand Allow / Reject panel (approval screen)
"""

from __future__ import annotations

from typing import Any

from rich.console import Group
from rich.markdown import Heading, Markdown as RichMarkdown
from rich.markup import escape
from rich.syntax import Syntax
from rich.text import Text
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal
from textual.reactive import reactive
from textual.strip import Strip
from textual.widget import Widget
from textual.widgets import Input, OptionList, Static

from .theme import TOOL_KIND_COLOR

# Align h1 headings to the left margin like all other Markdown heading levels
Heading.LEVEL_ALIGN["h1"] = "left"


# ─────────────────────────────────────────────────────────────────────────────
# helpers
# ─────────────────────────────────────────────────────────────────────────────

def _esc(s: str | None) -> str:
    return escape(str(s or ""))


# ─────────────────────────────────────────────────────────────────────────────
# RainbowBorder
# ─────────────────────────────────────────────────────────────────────────────

class RainbowBorder(Static):
    """
    The thin gradient bar at the very top of the screen (like Claude Code).
    Rendered as a Rich markup string of coloured block characters.
    """

    DEFAULT_CSS = """
    RainbowBorder {
        height: 1;
        padding: 0 0;
    }
    """

    _STOPS = [
        "#ff6b6b", "#ff8e53", "#ffd166", "#06d6a0",
        "#118ab2", "#7c3aed", "#c026d3",
    ]

    def on_mount(self) -> None:
        self._render_bar()

    def on_resize(self, _event: Any) -> None:
        self._render_bar()

    def _render_bar(self) -> None:
        w = self.size.width or 80
        stops = self._STOPS
        segment = max(1, w // len(stops))
        parts: list[str] = []
        for i, colour in enumerate(stops):
            count = segment if i < len(stops) - 1 else w - segment * (len(stops) - 1)
            parts.append(f"[on {colour}]{' ' * count}[/]")
        self.update("".join(parts))


# ─────────────────────────────────────────────────────────────────────────────
# ToolCallBlock
# ─────────────────────────────────────────────────────────────────────────────

class ToolCallBlock(Static):
    """
    A single tool-call card.  Can be in three states:
      running  – yellow/dim border, "running" subtitle
      success  – green border, ✓ checkmark
      error    – red border, ✗ mark
    """

    DEFAULT_CSS = """
    ToolCallBlock {
        margin: 0 0 0 1;
        border-left: heavy #3a4a3a;
        background: transparent;
        padding: 0 0 0 1;
    }
    """

    def __init__(
        self,
        call_id: str,
        tool_kind: str,
        name: str,
        arguments: dict[str, Any],
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.call_id = call_id
        self.tool_kind = tool_kind
        self.tool_name = name
        self.arguments = arguments
        self._state: str = "running"   # "running" | "success" | "error"
        self._output_lines: list[Any] = []  # Rich renderables
        self._error: str | None = None

    # ── public API ────────────────────────────────────────────────────────────

    def mark_done(
        self,
        success: bool,
        output_renderables: list[Any],
        error: str | None = None,
    ) -> None:
        self._state = "success" if success else "error"
        self._output_lines = output_renderables
        self._error = error
        self._update_border()
        self._refresh_content()

    def update_arguments(self, arguments: dict[str, Any]) -> None:
        self.arguments = arguments
        self._refresh_content()

    # ── internal ──────────────────────────────────────────────────────────────

    def on_mount(self) -> None:
        self._refresh_content()

    def _update_border(self) -> None:
        colour = {
            "running": "#3a6a4a",
            "success": "#2a9a5a",
            "error":   "#9a3a3a",
        }[self._state]
        self.styles.border_left = ("heavy", colour)

    def _header_text(self) -> Text:
        colour = TOOL_KIND_COLOR.get(self.tool_kind, "#a6e3a1")
        icon = {"running": "⬤", "success": "✓", "error": "✗"}[self._state]
        icon_style = {
            "running": "#f9e2af",
            "success": "#a6e3a1",
            "error":   "#f38ba8",
        }[self._state]
        t = Text()
        t.append(f"{icon} ", style=icon_style)
        t.append(self.tool_name, style=f"{colour} bold")
        t.append(f"  #{self.call_id[:8]}", style="#6c7086")
        return t

    def _args_text(self) -> Text:
        t = Text()
        for k, v in self.arguments.items():
            if isinstance(v, str) and k in {"content", "old_string", "new_string"}:
                lines = len(v.splitlines())
                size  = len(v.encode())
                v = f"{lines} lines · {size} bytes"
            val_str = str(v) if not isinstance(v, (dict, list)) else repr(v)
            t.append(f"  {k} ", style="#6c7086")
            t.append(val_str[:120], style="#cdd6f4")
            t.append("\n")
        return t

    def _subtitle_text(self) -> Text:
        label = {"running": "running", "success": "done", "error": "failed"}[self._state]
        style = {
            "running": "#6c7086",
            "success": "#a6e3a1",
            "error":   "#f38ba8",
        }[self._state]
        return Text(label, style=style, justify="right")

    def _refresh_content(self) -> None:
        parts: list[Any] = [
            self._header_text(),
        ]
        if self.arguments:
            parts.append(self._args_text())
        parts.extend(self._output_lines)
        parts.append(self._subtitle_text())
        self.update(Group(*parts))


# ─────────────────────────────────────────────────────────────────────────────
# AssistantMessage
# ─────────────────────────────────────────────────────────────────────────────

class AssistantMessage(Static):
    """
    Plain assistant prose. Supports incremental append for streaming,
    live Braille spinner animation while thinking/working, and live reasoning text preview.
    """

    DEFAULT_CSS = """
    AssistantMessage {
        color: #cdd6f4;
        padding: 0 0 1 0;
    }
    """

    SPINNER_FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._buffer = ""
        self._is_thinking = False
        self._thinking_label = "Thinking"
        self._thought_text = ""
        self._frame_idx = 0
        self._start_time = 0.0
        self._timer = None

    def start_thinking(self, label: str = "Thinking") -> None:
        import time
        self._is_thinking = True
        self._thinking_label = label
        self._thought_text = ""
        self._start_time = time.monotonic()
        self._frame_idx = 0
        self._render_thinking()
        if self.is_mounted and self._timer is None:
            try:
                self._timer = self.set_interval(0.08, self._tick_spinner)
            except Exception:
                pass

    def stop_thinking(self) -> None:
        self._is_thinking = False
        if self._timer is not None:
            try:
                self._timer.stop()
            except Exception:
                pass
            self._timer = None

    def append_thought(self, delta: str) -> None:
        self._thought_text += delta
        if self._is_thinking:
            self._render_thinking()

    def _tick_spinner(self) -> None:
        if not self._is_thinking:
            return
        self._frame_idx = (self._frame_idx + 1) % len(self.SPINNER_FRAMES)
        self._render_thinking()

    def _render_thinking(self) -> None:
        import time
        elapsed = time.monotonic() - self._start_time if self._start_time else 0.0
        frame = self.SPINNER_FRAMES[self._frame_idx]
        elapsed_str = f"{elapsed:.1f}s"

        parts = [
            Text.assemble(
                (f"{frame} ", "bold #89b4fa"),
                (f"{self._thinking_label}… ", "bold #cdd6f4"),
                (f"({elapsed_str})", "#6c7086"),
            )
        ]
        if self._thought_text.strip():
            lines = [l.strip() for l in self._thought_text.splitlines() if l.strip()]
            if lines:
                last_line = lines[-1][-65:]
                parts.append(Text(f"\n  › {last_line}", style="italic #7f849c"))
        self.update(Group(*parts) if len(parts) > 1 else parts[0])

    def on_mount(self) -> None:
        if self._is_thinking and self._timer is None:
            try:
                self._timer = self.set_interval(0.08, self._tick_spinner)
            except Exception:
                pass

    def on_unmount(self) -> None:
        self.stop_thinking()

    @property
    def text(self) -> str:
        return self._buffer

    def append(self, delta: str) -> None:
        self.stop_thinking()
        self._buffer += delta
        self._refresh_markdown()

    def set_text(self, text: str) -> None:
        self.stop_thinking()
        self._buffer = text
        self._refresh_markdown()

    def _refresh_markdown(self) -> None:
        if not self._buffer:
            self.update("")
            return
        try:
            self.update(AssistantMarkdown(self._buffer, code_theme="monokai"))
        except Exception:
            self.update(self._buffer)


class AssistantMarkdown(RichMarkdown):
    """Rich Markdown renderable whose str() returns the underlying markup text."""

    def __str__(self) -> str:
        return self.markup


# ─────────────────────────────────────────────────────────────────────────────
# PlanPanel
# ─────────────────────────────────────────────────────────────────────────────

class PlanPanel(Static):
    """
    Compact inline plan list (no border box): a small "Plan" header and one
    line per step with → active  ○ pending  ✓ done  markers, like modern
    coding CLIs. Items are (text, status) tuples; unknown statuses render
    as pending.
    """

    DEFAULT_CSS = """
    PlanPanel {
        margin: 0 0 1 1;
        padding: 0 0;
    }
    """

    # Each item: (text, status)  status ∈ {"pending","active","done"}
    items: reactive[list[tuple[str, str]]] = reactive(list, recompose=True)

    def __init__(self, items: list[tuple[str, str]], **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._items = items

    def on_mount(self) -> None:
        self._render_plan()

    def set_items(self, items: list[tuple[str, str]]) -> None:
        self._items = items
        self._render_plan()

    def _render_plan(self) -> None:
        t = Text()
        t.append("Plan", style="#89b4fa bold")
        icons = {"active": "→ ", "pending": "○ ", "done": "✓ "}
        styles = {
            "active":  "#89b4fa bold",
            "pending": "#a6adc8",
            "done":    "#585b70",
        }
        for text, status in self._items:
            t.append("\n")
            icon = icons.get(status, icons["pending"])
            style = styles.get(status, styles["pending"])
            t.append(f"{icon}{text}", style=style)
        self.update(t)


# ─────────────────────────────────────────────────────────────────────────────
# InputBar
# ─────────────────────────────────────────────────────────────────────────────

class InputBar(Widget):
    """
    Bottom input row — cursor, text field, hint badges.
    """

    DEFAULT_CSS = """
    InputBar {
        height: auto;
        min-height: 4;
        max-height: 14;
        border: tall #2a2e3e;
        background: #1e2030;
        padding: 0 1;
        layout: vertical;
    }
    #input-row {
        height: auto;
        min-height: 1;
        max-height: 8;
        layout: horizontal;
        align: left top;
    }
    #input-cursor {
        color: #89b4fa;
        padding: 0 1 0 0;
        width: auto;
        align: left top;
    }
    InputBar Static {
        color: #45475a;
        padding: 0 1;
        width: auto;
    }
    InputBar Input {
        background: transparent;
        border: none;
        padding: 0 1;
        color: #cdd6f4;
        width: 1fr;
        height: auto;
        min-height: 1;
        max-height: 7;
    }
    InputBar Input:focus {
        border: none;
        background: transparent;
    }
    """

    def compose(self) -> ComposeResult:
        with Horizontal(id="input-row"):
            yield Static("❯", id="input-cursor")
            yield ChatInput(
                placeholder='Ask anything…  "Fix broken tests"',
                id="chat-input",
            )
            yield Static("[bold #f38ba8]![/] shell", id="hint-shell", markup=True)
            yield Static("[bold #cba6f7]/[/] commands", id="hint-cmds", markup=True)
            yield Static("[bold #89b4fa]@[/] files", id="hint-files", markup=True)
        yield StatusRow(id="status-row")

    def get_input_widget(self) -> Input:
        return self.query_one("#chat-input", ChatInput)

    def on_mount(self) -> None:
        self._apply_responsive_hints(self.size.width)

    def on_resize(self, _event: Any) -> None:
        self._apply_responsive_hints(self.size.width)

    def _apply_responsive_hints(self, width: int) -> None:
        hints = [
            self.query_one("#hint-shell", Static),
            self.query_one("#hint-cmds", Static),
            self.query_one("#hint-files", Static),
        ]
        if width < 70:
            for hint in hints:
                hint.styles.display = "none"
        elif width < 90:
            hints[0].styles.display = "none"
            hints[1].styles.display = "none"
            hints[2].styles.display = "block"
        elif width < 110:
            hints[0].styles.display = "none"
            hints[1].styles.display = "block"
            hints[2].styles.display = "block"
        else:
            for hint in hints:
                hint.styles.display = "block"


# ─────────────────────────────────────────────────────────────────────────────
# FooterBar
# ─────────────────────────────────────────────────────────────────────────────

class FooterBar(Static):
    """
    One-line keybinding strip at the very bottom.
    """

    DEFAULT_CSS = """
    FooterBar {
        height: 1;
        background: #181825;
        padding: 0 1;
        color: #6c7086;
    }
    """

    _BINDINGS: list[tuple[str, str]] = [
        ("/", "commands"),
        ("⇧⇥", "mode"),
        ("^m", "provider"),
        ("^v", "paste"),
        ("^c", "copy"),
        ("⏎", "Send"),
        ("esc", "Dismiss"),
        ("^b", "Sidebar"),
        ("f1", "Help"),
        ("f2", "Settings"),
    ]

    def on_mount(self) -> None:
        self._render_for_width(self.size.width)

    def on_resize(self, _event: Any) -> None:
        self._render_for_width(self.size.width)

    def _render_for_width(self, width: int) -> None:
        parts: list[str] = []
        current_len = 0
        for key, label in self._BINDINGS:
            chunk = f"[bold #89b4fa]{escape(key)}[/] [#6c7086]{escape(label)}[/]"
            plain_len = len(f"{key} {label}") + 2
            if current_len + plain_len > max(10, width - 6):
                break
            parts.append(chunk)
            current_len += plain_len
        self.update("  " + "  ".join(parts))


# ─────────────────────────────────────────────────────────────────────────────
# ApprovalSidebar
# ─────────────────────────────────────────────────────────────────────────────

class ApprovalSidebar(Static):
    """
    Left panel on the diff/approval screen.
    Shows:  ❯ A  Always Allow  /  a Allow  /  r Reject
    and a file list below.
    """

    DEFAULT_CSS = """
    ApprovalSidebar {
        width: 20;
        border-right: tall #2a2e3e;
        background: #1a1e2e;
        padding: 1 1;
    }
    """

    def __init__(self, filenames: list[str], **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._filenames = filenames
        self._selected = 0   # 0=AlwaysAllow, 1=Allow, 2=Reject

    def on_mount(self) -> None:
        self._refresh_sidebar()

    def _refresh_sidebar(self) -> None:
        t = Text()
        options = [
            ("A", "Always Allow"),
            ("a", "Allow"),
            ("r", "Reject"),
        ]
        for i, (key, label) in enumerate(options):
            if i == self._selected:
                t.append(f" ❯ ", style="#cba6f7 bold")
                t.append(f"{key}  ", style="#cba6f7 bold")
                t.append(f"{label}\n", style="#cba6f7 bold")
            else:
                t.append(f"   {key}  ", style="#585b70")
                t.append(f"{label}\n", style="#6c7086")
        t.append("\n")
        for fname in self._filenames:
            t.append(f"  📄 {fname}\n", style="#6c7086")
        self.update(t)

    def select_next(self) -> None:
        self._selected = (self._selected + 1) % 3
        self._refresh_sidebar()

    def select_prev(self) -> None:
        self._selected = (self._selected - 1) % 3
        self._refresh_sidebar()

    def on_click(self, event: events.Click) -> None:
        row = event.y - self.styles.padding.top
        if 0 <= row < 3:
            self._selected = row
            self._refresh_sidebar()
            action = self.selected_action
            if self.screen and hasattr(self.screen, "_resolve"):
                self.screen._resolve(action)

    @property
    def selected_action(self) -> str:
        return ["always_allow", "allow", "reject"][self._selected]


# ─────────────────────────────────────────────────────────────────────────────
# DiffView
# ─────────────────────────────────────────────────────────────────────────────

class DiffView(Static):
    """
    Right-hand panel — shows a syntax-highlighted diff with line numbers.
    """

    DEFAULT_CSS = """
    DiffView {
        width: 1fr;
        overflow: auto auto;
        padding: 0 0;
    }
    """

    def __init__(
        self,
        filename: str,
        content: str,
        added: int = 0,
        removed: int = 0,
        language: str = "html",
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._filename = filename
        self._content  = content
        self._added    = added
        self._removed  = removed
        self._language = language

    def on_mount(self) -> None:
        self._refresh_diff()

    def _refresh_diff(self) -> None:
        header = Text()
        header.append(f"  {self._filename}", style="#cdd6f4")
        header.append("  (", style="#6c7086")
        header.append(f"+{self._added}", style="#a6e3a1 bold")
        header.append(", ", style="#6c7086")
        header.append(f"-{self._removed}", style="#f38ba8 bold")
        header.append(")", style="#6c7086")
        header.append("\n\n")

        syntax = Syntax(
            self._content,
            self._language,
            theme="monokai",
            line_numbers=True,
            word_wrap=False,
        )
        self.update(Group(header, syntax))


# ─────────────────────────────────────────────────────────────────────────────
# Clipboard helpers (ctrl+v / ctrl+c without terminal-specific tricks)
# ─────────────────────────────────────────────────────────────────────────────

def clipboard_copy(text: str) -> bool:
    """Copy to the system clipboard; returns True on success."""
    import shutil
    import subprocess

    candidates = [
        (["wl-copy"], text.encode()),
        (["xclip", "-selection", "clipboard"], text.encode()),
        (["xsel", "--clipboard", "--input"], text.encode()),
        (["pbcopy"], text.encode()),
    ]
    for cmd, data in candidates:
        if shutil.which(cmd[0]):
            try:
                proc = subprocess.run(cmd, input=data, capture_output=True, timeout=2)
                if proc.returncode == 0:
                    return True
            except Exception:
                continue
    return False


def clipboard_paste() -> str | None:
    """Read from the system clipboard; None when unavailable."""
    import shutil
    import subprocess

    candidates = [
        ["wl-paste", "--no-newline"],
        ["xclip", "-selection", "clipboard", "-o"],
        ["xsel", "--clipboard", "--output"],
        ["pbpaste"],
    ]
    for cmd in candidates:
        if shutil.which(cmd[0]):
            try:
                proc = subprocess.run(cmd, capture_output=True, timeout=2)
                if proc.returncode == 0:
                    return proc.stdout.decode("utf-8", errors="replace")
            except Exception:
                continue
    return None


# ─────────────────────────────────────────────────────────────────────────────
# Slash-command registry (mirrors CLI.handle_command)
# ─────────────────────────────────────────────────────────────────────────────

SLASH_COMMANDS: list[tuple[str, str]] = [
    ("/mode", "Toggle or view agent mode: ⌨ build or ⏸ plan (shift+tab / ctrl+t)"),
    ("/mode build", "Switch to Build mode: full tool execution and code editing"),
    ("/mode plan", "Switch to Plan mode: read-only architecture research and planning"),
    ("/model", "Switch between Blockhost Models (Credits) and Your Models (BYOK)"),
    ("/deploy", "Show deployment guide, indicators & status (run /deploy now)"),
    ("/deploy now", "Deploy current project to Blockhost Cloud PaaS immediately"),
    ("/settings", "View all settings or configure Custom API Key + Base URL + Model"),
    ("/provider", "Connect a custom provider (endpoint + API key + model)"),
    ("/help", "Show available commands"),
    ("/approval", "Change approval mode (on_request / always / never)"),
    ("/config", "Show current configuration"),
    ("/stats", "Session statistics"),
    ("/tools", "List available tools"),
    ("/mcp", "MCP server status"),
    ("/save", "Save current session"),
    ("/sessions", "List saved sessions"),
    ("/resume", "Resume a saved session"),
    ("/checkpoint", "Create a checkpoint"),
    ("/checkpoints", "List available checkpoints"),
    ("/restore", "Restore a checkpoint"),
    ("/title", "Set session title"),
    ("/clear", "Clear conversation history"),
    ("/api_key", "Set custom provider API key"),
    ("/base_url", "Set custom OpenAI-compatible endpoint"),
    ("/exit", "Exit the app"),
]


# ─────────────────────────────────────────────────────────────────────────────
# ChatInput — Input with multiline paste, paragraph support, palette navigation
# ─────────────────────────────────────────────────────────────────────────────

class ChatInput(Input):
    """Input that supports multiline paste, large paragraphs, palette navigation,
    manual newlines (shift+enter / alt+enter / ctrl+j), and multiline cursor navigation."""

    DEFAULT_CSS = """
    ChatInput {
        height: auto;
        min-height: 1;
        max-height: 7;
        background: transparent;
        border: none;
        padding: 0 1;
        color: #cdd6f4;
        width: 1fr;
    }
    """

    BINDINGS = [
        Binding("ctrl+v", "paste_clipboard", "Paste", show=False),
        Binding("shift+enter", "insert_newline", "New line", show=False),
        Binding("alt+enter", "insert_newline", "New line", show=False),
        Binding("ctrl+j", "insert_newline", "New line", show=False),
    ]

    def get_content_height(self, container: Any, viewport: Any, width: int) -> int:
        if not self.value or "\n" not in self.value:
            return 1
        lines = self.value.split("\n")
        return min(max(len(lines), 1), 6)

    def _offset_to_line_col(self, offset: int) -> tuple[int, int]:
        lines = self.value.split("\n")
        cur = 0
        for l_idx, line in enumerate(lines):
            line_len = len(line)
            if cur + line_len >= offset or l_idx == len(lines) - 1:
                return (l_idx, max(0, offset - cur))
            cur += line_len + 1
        return (0, 0)

    def _line_col_to_offset(self, line_idx: int, col: int) -> int:
        lines = self.value.split("\n")
        line_idx = max(0, min(len(lines) - 1, line_idx))
        col = max(0, min(len(lines[line_idx]), col))
        return sum(len(lines[i]) + 1 for i in range(line_idx)) + col

    def _move_cursor_vertical(self, delta: int) -> bool:
        if "\n" not in self.value:
            return False
        line_idx, col = self._offset_to_line_col(self.cursor_position)
        target_line = line_idx + delta
        lines = self.value.split("\n")
        if 0 <= target_line < len(lines):
            new_col = min(col, len(lines[target_line]))
            self.cursor_position = self._line_col_to_offset(target_line, new_col)
            return True
        return False

    def render_line(self, y: int) -> Strip:
        if not self.value or "\n" not in self.value:
            return super().render_line(y)

        lines = self.value.split("\n")
        max_visible = min(len(lines), 6)
        if y >= max_visible:
            return Strip.blank(self.size.width, self.rich_style)

        cursor_line, cursor_col = self._offset_to_line_col(self.cursor_position)
        line_offset = 0
        if len(lines) > 6:
            line_offset = max(0, min(cursor_line - 2, len(lines) - 6))

        target_idx = line_offset + y
        target_line = lines[target_idx] if target_idx < len(lines) else ""

        console = self.app.console
        console_options = self.app.console_options
        max_content_width = self.scrollable_content_region.width

        line_text = Text(target_line, style="color(252)", no_wrap=True, overflow="ellipsis")
        if self.has_focus and self._cursor_visible and cursor_line == target_idx:
            cursor_style = self.get_component_rich_style("input--cursor")
            if cursor_col >= len(line_text):
                line_text.append(" ")
            line_text.stylize(cursor_style, cursor_col, cursor_col + 1)

        segments = list(console.render(line_text, console_options.update_width(max_content_width + 1)))
        strip = Strip(segments)
        strip = strip.crop(0, max_content_width + 1)
        strip = strip.extend_cell_length(max_content_width + 1)
        return strip.apply_style(self.rich_style)

    def on_paste(self, event: events.Paste) -> None:
        event.prevent_default()
        event.stop()
        if event.text:
            self._insert_pasted_text(event.text)

    def action_insert_newline(self) -> None:
        self.insert_text_at_cursor("\n")

    def action_paste_clipboard(self) -> None:
        text = clipboard_paste()
        if not text:
            try:
                text = getattr(self.app, "clipboard", None)
            except Exception:
                text = None
        if not text:
            try:
                import pyperclip
                text = pyperclip.paste()
            except Exception:
                pass
        if text:
            self._insert_pasted_text(text)

    def _insert_pasted_text(self, text: str) -> None:
        if not text:
            return
        cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
        self.insert_text_at_cursor(cleaned)
        line_count = cleaned.count("\n") + 1
        char_count = len(cleaned)
        if line_count > 1 or char_count > 300:
            if hasattr(self.app, "notify"):
                self.app.notify(
                    f"Pasted {line_count} lines ({char_count:,} chars). Enter to send · Shift+Enter newline",
                    title="Multiline Paste",
                    severity="information",
                    timeout=3.5,
                )

    def _watch_value(self, value: str) -> None:
        super()._watch_value(value)
        try:
            status_row = self.app.screen.query_one(StatusRow)
            hints_node = status_row.query_one("#status-hints", Static)
            if "\n" in value or len(value) > 200:
                l_cnt = value.count("\n") + 1
                c_cnt = len(value)
                hints_node.update(f"📋 {l_cnt} lines · {c_cnt:,} chars   ⏎ send   ⇧⏎ newline")
                hints_node.styles.color = "#a6e3a1"
            else:
                hints_node.update("⇧tab mode   / commands   ctrl+m provider   ctrl+v paste   ctrl+c copy")
                hints_node.styles.color = "#585b70"
        except Exception:
            pass

    def on_key(self, event: Any) -> None:
        if event.key in ("shift+tab", "ctrl+t", "f3"):
            event.prevent_default()
            event.stop()
            if hasattr(self.app.screen, "action_cycle_mode"):
                self.app.screen.action_cycle_mode()
            return

        if event.key in ("shift+enter", "alt+enter", "ctrl+j"):
            event.prevent_default()
            event.stop()
            self.action_insert_newline()
            return

        try:
            palette = self.app.screen.query_one("#command-palette", CommandPalettePopup)
        except Exception:
            palette = None

        if palette and palette.display:
            if event.key == "down":
                palette.action_cursor_down()
                event.prevent_default()
                event.stop()
                return
            elif event.key == "up":
                palette.action_cursor_up()
                event.prevent_default()
                event.stop()
                return
            elif event.key in ("enter", "tab"):
                selected = palette.current_command()
                if selected is not None:
                    palette.hide()
                    stripped = self.value.strip()
                    if stripped == selected or stripped.startswith(selected + " "):
                        # Command already complete — Enter runs it.
                        event.stop()
                        self.run_worker(self.action_submit(), name="chat-submit", exclusive=False)
                        return
                    self.value = selected + " "
                    self.cursor_position = len(self.value)
                event.prevent_default()
                event.stop()
                return
            elif event.key == "escape":
                palette.hide()
                event.prevent_default()
                event.stop()
                return
        else:
            if "\n" in self.value:
                if event.key == "up":
                    if self._move_cursor_vertical(-1):
                        event.prevent_default()
                        event.stop()
                        return
                elif event.key == "down":
                    if self._move_cursor_vertical(1):
                        event.prevent_default()
                        event.stop()
                        return


# ─────────────────────────────────────────────────────────────────────────────
# CommandPalettePopup — OpenCode-style "/" command list above the input
# ─────────────────────────────────────────────────────────────────────────────

class CommandPalettePopup(OptionList):
    """Floating command list shown when the input starts with '/'."""

    DEFAULT_CSS = """
    CommandPalettePopup {
        layer: overlay;
        dock: bottom;
        offset-y: -6;
        margin: 0 1 0 1;
        height: auto;
        max-height: 12;
        display: none;
        background: #1e2030;
        border: round #3a3e4e;
        scrollbar-size: 1 1;
    }
    CommandPalettePopup > .command--name {
        color: #cdd6f4;
    }
    """

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._all = list(SLASH_COMMANDS)

    def on_option_list_option_selected(self, event: Any) -> None:
        opt = event.option
        name = str(opt.prompt).split("  ", 1)[0].strip() if hasattr(opt, "prompt") else ""
        self.hide()
        try:
            chat = self.app.screen.query_one("#chat-input", ChatInput)
            chat.value = name + " "
            chat.cursor_position = len(chat.value)
            chat.focus()
        except Exception:
            pass
        event.stop()

    def sync_with_input(self, value: str) -> None:
        """Show/filter the palette for the current input value."""
        if not value.startswith("/"):
            self.hide()
            return
        query = value[1:].split(" ", 1)[0].lower()
        matches = [
            (name, desc)
            for name, desc in self._all
            if query in name[1:].lower()
        ]
        if not matches:
            self.hide()
            return
        self.clear_options()
        for name, desc in matches:
            self.add_option(Text.assemble((name, "bold #cdd6f4"), ("  " + desc, "#6c7086")))
        self.display = True
        if self.highlighted is None:
            self.highlighted = 0

    def current_command(self) -> str | None:
        idx = self.highlighted
        if idx is None:
            return None
        try:
            opt = self.get_option_at_index(idx)
        except Exception:
            return None
        prompt = getattr(opt, "prompt", "")
        return str(prompt).split("  ", 1)[0].strip()

    def hide(self) -> None:
        self.display = False

    def show(self) -> None:
        self.display = True


# ─────────────────────────────────────────────────────────────────────────────
# StatusRow — model/provider line under the prompt (OpenCode-style)
# ─────────────────────────────────────────────────────────────────────────────

class StatusRow(Static):
    DEFAULT_CSS = """
    StatusRow {
        height: 1;
        layout: horizontal;
        align: left middle;
        color: #6c7086;
    }
    #status-mode {
        width: auto;
        color: #a6e3a1;
    }
    #status-model {
        color: #89b4fa;
        width: auto;
        padding: 0 1 0 0;
    }
    #status-activity {
        color: #f9e2af;
        width: 1fr;
    }
    #status-hints {
        color: #585b70;
        width: auto;
    }
    """

    def compose(self) -> ComposeResult:
        yield Static("", id="status-mode", markup=False)
        yield Static("", id="status-model", markup=False)
        yield Static("", id="status-activity", markup=True)
        yield Static(
            "⇧tab mode   / commands   ctrl+m provider   ctrl+v paste   ctrl+c copy",
            id="status-hints",
            markup=False,
        )

    def set_activity(self, markup: str = "") -> None:
        try:
            self.query_one("#status-activity", Static).update(markup)
        except Exception:
            pass

    def set_model_info(self, model: str, provider: str) -> None:
        try:
            self.query_one("#status-model", Static).update(
                f"{model or 'no model'}" + (f" · {provider}" if provider else "")
            )
        except Exception:
            pass

    def set_mode_info(self, mode: str) -> None:
        try:
            node = self.query_one("#status-mode", Static)
            if mode == "plan":
                node.update("⏸ plan · ")
                node.styles.color = "#f9e2af"
            else:
                node.update("⌨ build · ")
                node.styles.color = "#a6e3a1"
        except Exception:
            pass


class UserMessage(Static):
    """A user's prompt rendered in the transcript (distinct from assistant prose)."""

    DEFAULT_CSS = """
    UserMessage {
        color: #89b4fa;
        padding: 0 0 1 1;
    }
    """

    def __init__(self, text: str, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._text = text

    def on_mount(self) -> None:
        lines = self._text.split("\n")
        if len(lines) <= 1:
            self.update(Text.assemble(("❯ ", "#585b70 bold"), (self._text, "")))
        else:
            t = Text()
            t.append("❯ ", style="#585b70 bold")
            t.append(lines[0] + "\n", style="#89b4fa")
            for line in lines[1:-1]:
                t.append("  " + line + "\n", style="#89b4fa")
            t.append("  " + lines[-1], style="#89b4fa")
            self.update(t)
