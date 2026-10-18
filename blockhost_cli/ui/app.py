"""
ui/app.py
---------
The Textual application with two screens:

  ChatScreen      – the main streaming chat view (reference image 1)
  ApprovalScreen  – the diff / approval view (reference image 2)

Public API that the rest of tiaga calls:
  BlockhostApp.run_sync()              – blocks until app exits
  app.post_assistant_delta(text)   – stream a token
  app.post_tool_start(...)         – show a running tool card
  app.post_tool_end(...)           – finalise the tool card
  app.post_plan(items)             – show/update the plan panel
  app.request_approval(...)        – push ApprovalScreen, await result
"""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from typing import Any
import signal
import time

from rich.syntax import Syntax
from rich.text import Text
from textual import events
from textual.app import App, ComposeResult, ScreenStackError
from textual.binding import Binding
from textual.containers import ScrollableContainer, Vertical, Horizontal
from textual.geometry import Size
from textual.screen import Screen
from textual.widgets import Input, OptionList, Static
from textual.widgets.option_list import Option

from .theme import TEXTUAL_CSS, RICH_THEME
from .widgets import (
    ApprovalSidebar,
    AssistantMessage,
    ChatInput,
    UserMessage,
    CommandPalettePopup,
    DiffView,
    FooterBar,
    InputBar,
    PlanPanel,
    RainbowBorder,
    StatusRow,
    ToolCallBlock,
    clipboard_copy,
    clipboard_paste,
)

try:
    from textual.drivers.linux_driver import LinuxDriver
except Exception:
    LinuxDriver = None  # type: ignore[assignment]


class ThreadSafeLinuxDriver(LinuxDriver if LinuxDriver is not None else object):  # type: ignore[misc]
    """Linux driver variant that skips signal registration for worker-thread use."""

    @staticmethod
    def _run_without_signal_registration(fn: Any) -> Any:
        if threading.current_thread() is threading.main_thread():
            return fn()

        original_signal = signal.signal

        def _safe_signal(_sig: Any, _handler: Any) -> Any:
            # Signal handlers are process-global and only legal from main thread.
            return signal.SIG_DFL

        signal.signal = _safe_signal  # type: ignore[assignment]
        try:
            return fn()
        finally:
            signal.signal = original_signal  # type: ignore[assignment]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        if LinuxDriver is None:
            raise RuntimeError("Linux Textual driver is unavailable")
        self._run_without_signal_registration(lambda: LinuxDriver.__init__(self, *args, **kwargs))
        self._resize_poll_stop = threading.Event()
        self._resize_poll_thread: threading.Thread | None = None
        self._last_polled_size: tuple[int, int] | None = None

    def _start_resize_poller(self) -> None:
        if self._resize_poll_thread and self._resize_poll_thread.is_alive():
            return
        self._resize_poll_stop.clear()

        def _poll() -> None:
            while not self._resize_poll_stop.is_set():
                try:
                    size = self._get_terminal_size()
                    if size != self._last_polled_size:
                        self._last_polled_size = size
                        width, height = size
                        event = events.Resize(Size(width, height), Size(width, height))
                        loop = getattr(self._app, "_loop", None)
                        if loop and not loop.is_closed():
                            asyncio.run_coroutine_threadsafe(
                                self._app._post_message(event),  # type: ignore[attr-defined]
                                loop=loop,
                            )
                except Exception:
                    pass
                time.sleep(0.2)

        self._resize_poll_thread = threading.Thread(
            target=_poll,
            daemon=True,
            name="textual-resize-poll",
        )
        self._resize_poll_thread.start()

    def start_application_mode(self) -> None:
        self._run_without_signal_registration(lambda: LinuxDriver.start_application_mode(self))
        # In worker-thread mode, SIGWINCH callbacks are unavailable.
        # Poll terminal size and synthesize resize events.
        if threading.current_thread() is not threading.main_thread():
            self._start_resize_poller()

    def disable_input(self) -> None:
        self._resize_poll_stop.set()
        if self._resize_poll_thread and self._resize_poll_thread.is_alive():
            self._resize_poll_thread.join(timeout=0.5)
        self._run_without_signal_registration(lambda: LinuxDriver.disable_input(self))


# ─────────────────────────────────────────────────────────────────────────────
# helpers
# ─────────────────────────────────────────────────────────────────────────────

def _guess_lang(path: str | None) -> str:
    if not path:
        return "text"
    return {
        ".py": "python", ".js": "javascript", ".ts": "typescript",
        ".jsx": "jsx", ".tsx": "tsx", ".json": "json", ".toml": "toml",
        ".yaml": "yaml", ".yml": "yaml", ".md": "markdown",
        ".sh": "bash", ".bash": "bash", ".rs": "rust", ".go": "go",
        ".css": "css", ".html": "html", ".xml": "xml", ".sql": "sql",
        ".c": "c", ".cpp": "cpp", ".java": "java",
    }.get(Path(path).suffix.lower(), "text")


def agent_mode_label(mode: str) -> str:
    """Header/status label for an agent mode value ("build" | "plan")."""
    return "⏸ plan mode" if mode == "plan" else "⌨ build mode"


# ─────────────────────────────────────────────────────────────────────────────
# ChatScreen
# ─────────────────────────────────────────────────────────────────────────────

class ChatScreen(Screen):
    """Main streaming chat screen — reference image 1."""

    CSS = TEXTUAL_CSS

    BINDINGS = [
        Binding("ctrl+c", "smart_copy", "Copy", show=False),
        Binding("ctrl+q", "quit", "Quit", show=False),
        Binding("ctrl+m", "open_provider", "Model", show=False),
        Binding("ctrl+p", "focus_command", "Commands", show=False),
        Binding("shift+tab", "cycle_mode", "Mode", show=False),
        Binding("ctrl+t", "cycle_mode", "Toggle Mode", show=False),
        Binding("f3", "cycle_mode", "Mode", show=False),
        Binding("f1", "show_help", "Help"),
        Binding("f2", "show_settings", "Settings"),
        Binding("ctrl+b", "toggle_sidebar", "Sidebar"),
        Binding("escape", "dismiss_focus", "Dismiss"),
    ]

    def __init__(
        self,
        title: str,
        cwd: str,
        mode: str = "Default",
        model: str = "",
        provider: str = "",
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._title = title
        self._cwd = cwd
        self._mode = mode if mode in ("build", "plan") else "build"
        self._current_assistant: AssistantMessage | None = None
        self._assistant_placeholder_active = False
        # True once tool cards have been mounted below the active assistant
        # block: the next streamed text must open a NEW block so it renders
        # below the tool cards (chronological order) instead of appending to
        # the block above them.
        self._assistant_interrupted = False
        self._tool_blocks: dict[str, ToolCallBlock] = {}
        # Futures used for user input (slash commands / free text)
        self._pending_input: asyncio.Future[str] | None = None
        # status line + smart ctrl+c state
        self._last_response = ""
        self._stream_buffer = ""
        self._current_model = model or ""
        self._current_provider = provider or ""
        self._last_ctrl_c = 0.0
        self._busy_state: str = ""
        self._busy_start_time: float = 0.0
        self._busy_timer: Any = None
        self._busy_frame: int = 0

    def on_mount(self) -> None:
        try:
            self.console.push_theme(RICH_THEME)
        except Exception:
            pass
        try:
            self.query_one("#chat-input", Input).focus()
        except Exception:
            pass
        if self._current_model:
            self.set_model_info(self._current_model, self._current_provider)
        self._apply_responsive_layout(self.size.width)

    def on_resize(self, _event: Any) -> None:
        self._apply_responsive_layout(self.size.width)

    def _apply_responsive_layout(self, width: int) -> None:
        try:
            header_path = self.query_one("#header-path", Static)
            header_mode = self.query_one("#header-mode", Static)
            scroll = self.query_one("#messages-scroll", ScrollableContainer)
        except Exception:
            return

        if width < 80:
            header_path.styles.display = "none"
            header_mode.styles.display = "none"
            scroll.styles.padding = (0, 0)
        elif width < 110:
            header_path.styles.display = "none"
            header_mode.styles.display = "block"
            scroll.styles.padding = (0, 1)
        else:
            header_path.styles.display = "block"
            header_mode.styles.display = "block"
            scroll.styles.padding = (0, 2)

    # ── compose ───────────────────────────────────────────────────────────────

    def compose(self) -> ComposeResult:
        yield RainbowBorder(id="rainbow-border")
        with Static(id="header"):
            yield Static(f"🐸  {self._title}", id="header-title", markup=False)
            yield Static(f" {self._cwd}", id="header-path", markup=False)
            yield Static(agent_mode_label(self._mode), id="header-mode", markup=False)
        with ScrollableContainer(id="messages-scroll"):
            pass   # messages are mounted here dynamically
        yield InputBar(id="input-bar")
        yield FooterBar(id="footer")
        yield CommandPalettePopup(id="command-palette")

    # ── agent mode (build / plan) ──────────────────────────────────────────────

    def set_mode(self, mode: str) -> None:
        """Update the active agent mode shown in the header and status row."""
        if mode not in ("build", "plan"):
            mode = "build"
        self._mode = mode
        try:
            self.query_one("#header-mode", Static).update(agent_mode_label(mode))
        except Exception:
            pass
        try:
            self.query_one(StatusRow).set_mode_info(mode)
        except Exception:
            pass
        try:
            inp = self.query_one("#chat-input", ChatInput)
            if not self.is_busy():
                if mode == "plan":
                    inp.placeholder = 'Planning mode (read-only)…  "Design architecture or analyze code"'
                else:
                    inp.placeholder = 'Ask anything…  "Fix broken tests" or "Build feature"'
        except Exception:
            pass

    # ── busy state indicator ──────────────────────────────────────────────────

    SPINNER_FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")

    def set_busy(self, label: str = "Thinking") -> None:
        """Set active working state on bottom status row and input bar."""
        import time
        self._busy_state = label
        if not self._busy_start_time:
            self._busy_start_time = time.monotonic()
        self._update_busy_display()
        if self._busy_timer is None and self.is_mounted:
            try:
                self._busy_timer = self.set_interval(0.08, self._tick_busy)
            except Exception:
                pass

    def clear_busy(self) -> None:
        """Clear active working state and restore idle input placeholder."""
        self._busy_state = ""
        self._busy_start_time = 0.0
        if self._busy_timer is not None:
            try:
                self._busy_timer.stop()
            except Exception:
                pass
            self._busy_timer = None
        try:
            self.query_one(StatusRow).set_activity("")
        except Exception:
            pass
        try:
            cursor = self.query_one("#input-cursor", Static)
            cursor.update("❯")
            cursor.styles.color = "#45475a"
        except Exception:
            pass
        self._restore_input_placeholder()

    def _tick_busy(self) -> None:
        if not self._busy_state:
            return
        self._busy_frame = (self._busy_frame + 1) % len(self.SPINNER_FRAMES)
        self._update_busy_display()

    def _update_busy_display(self) -> None:
        import time
        if not self._busy_state:
            return
        elapsed = time.monotonic() - self._busy_start_time if self._busy_start_time else 0.0
        frame = self.SPINNER_FRAMES[self._busy_frame]
        activity_markup = f"[bold #89b4fa]{frame}[/] [bold #f9e2af]{self._busy_state}…[/] [dim]({elapsed:.1f}s)[/]"
        try:
            self.query_one(StatusRow).set_activity(activity_markup)
        except Exception:
            pass
        try:
            cursor = self.query_one("#input-cursor", Static)
            cursor.update(frame)
            cursor.styles.color = "#89b4fa"
        except Exception:
            pass
        try:
            inp = self.query_one("#chat-input", ChatInput)
            inp.placeholder = f"Working… ({self._busy_state}) · ctrl+c to interrupt"
        except Exception:
            pass

    def _restore_input_placeholder(self) -> None:
        try:
            inp = self.query_one("#chat-input", ChatInput)
            if self._mode == "plan":
                inp.placeholder = 'Planning mode (read-only)…  "Design architecture or analyze code"'
            else:
                inp.placeholder = 'Ask anything…  "Fix broken tests" or "Build feature"'
        except Exception:
            pass

    def is_busy(self) -> bool:
        return bool(self._busy_state)

    def on_click(self, event: events.Click) -> None:
        """Clicking the mode badge in the header or status bar toggles mode."""
        widget_id = getattr(event.widget, "id", None)
        if widget_id in ("header-mode", "status-mode"):
            self.action_cycle_mode()

    def action_cycle_mode(self) -> None:
        """shift+tab, ctrl+t, or click: toggle between build and plan modes."""
        callback = getattr(self.app, "_mode_callback", None)
        if callback is None:
            self.app.notify("Mode switching unavailable in this UI", title="Mode")
            return
        next_mode = "plan" if self._mode == "build" else "build"
        self.run_worker(self._apply_mode(next_mode), name="mode-switch", exclusive=False)

    async def _apply_mode(self, mode: str) -> None:
        """Ask the CLI to switch mode live, then reflect the new label and show notice."""
        try:
            applied = await asyncio.to_thread(self.app._mode_callback, mode)
        except Exception as exc:
            self.app.notify(f"mode switch failed: {exc}", title="Mode")
            return
        self.set_mode(applied)
        icon = "⏸" if applied == "plan" else "⌨"
        desc = "read-only research & planning" if applied == "plan" else "full tools & code edits active"
        self.app.notify(f"{icon} {applied.upper()} MODE: {desc}", title="Agent Mode", timeout=3.0)

    # ── internal mount helpers ─────────────────────────────────────────────────

    def _scroll(self) -> ScrollableContainer:
        return self.query_one("#messages-scroll", ScrollableContainer)

    async def _mount_widget(self, widget: Static) -> None:
        """Mount a new widget in the scroll area and scroll to bottom."""
        await self._scroll().mount(widget)
        self._scroll().scroll_end(animate=False)

    # ── public API (called from TUI bridge) ───────────────────────────────────

    async def start_assistant_block(self, placeholder: str | None = "Thinking…") -> None:
        """Begin a new streaming assistant message block."""
        self._current_assistant = AssistantMessage()
        self._assistant_interrupted = False
        lbl = (placeholder or "Thinking").rstrip(".…")
        self.set_busy(lbl or "Thinking")
        if placeholder:
            self._current_assistant.start_thinking(lbl or "Thinking")
            self._assistant_placeholder_active = True
        else:
            self._assistant_placeholder_active = False
        await self._mount_widget(self._current_assistant)

    def stream_thinking_delta(self, delta: str) -> None:
        """Stream reasoning / thinking tokens into the active assistant block."""
        self.set_busy("Reasoning")
        if self._current_assistant is not None and self._assistant_placeholder_active:
            self._current_assistant.append_thought(delta)

    def stream_delta(self, delta: str) -> None:
        """Append a streaming token to the current assistant block.

        If tool cards were mounted before this text, mounts a new AssistantMessage
        below the newest card, guaranteeing strict chronological ordering where text
        after tool calls always displays BELOW the tool cards.
        """
        self.set_busy("Responding")
        if self._current_assistant is None:
            self._current_assistant = AssistantMessage()
            self._assistant_placeholder_active = False
            self._assistant_interrupted = False
            self._current_assistant.set_text(delta)
            self._stream_buffer = delta
            self._scroll().mount(self._current_assistant)
            self._scroll().scroll_end(animate=False)
            return

        if self._assistant_placeholder_active:
            self._current_assistant.stop_thinking()
            self._current_assistant.set_text(delta)
            self._stream_buffer = delta
            self._assistant_placeholder_active = False
        else:
            self._current_assistant.append(delta)
            self._stream_buffer += delta
        self._scroll().scroll_end(animate=False)

    def end_assistant_block(self) -> None:
        self.clear_busy()
        if self._current_assistant is not None:
            self._current_assistant.stop_thinking()
            if self._assistant_placeholder_active:
                # If no real content arrived, remove the placeholder block.
                self._current_assistant.remove()
        if self._stream_buffer.strip():
            self._last_response = self._stream_buffer
        self._stream_buffer = ""
        self._assistant_placeholder_active = False
        self._assistant_interrupted = False
        self._current_assistant = None

    async def add_tool_start(
        self,
        call_id: str,
        tool_kind: str,
        name: str,
        arguments: dict[str, Any],
    ) -> None:
        # If an assistant block was active before this tool card:
        if self._current_assistant is not None:
            self._current_assistant.stop_thinking()
            if self._assistant_placeholder_active:
                # Placeholder with no real content yet: remove it cleanly
                await self._current_assistant.remove()
            # Finalize this assistant block so subsequent text streams
            # into a new AssistantMessage below the tool cards
            self._current_assistant = None
            self._assistant_placeholder_active = False
            self._assistant_interrupted = True

        existing = self._tool_blocks.get(call_id)
        if existing:
            existing.tool_kind = tool_kind
            existing.tool_name = name
            existing.update_arguments(arguments)
            self._scroll().scroll_end(animate=False)
            return

        block = ToolCallBlock(
            call_id=call_id,
            tool_kind=tool_kind,
            name=name,
            arguments=arguments,
            id=f"tool-{call_id}",
        )
        self._tool_blocks[call_id] = block
        self.set_busy(f"Running {name}")
        await self._mount_widget(block)

    def finish_tool(
        self,
        call_id: str,
        success: bool,
        renderables: list[Any],
        error: str | None = None,
    ) -> None:
        block = self._tool_blocks.get(call_id)
        if block:
            block.mark_done(success=success, output_renderables=renderables, error=error)
            self._scroll().scroll_end(animate=False)
        self.set_busy("Thinking")

    async def add_plan(self, items: list[tuple[str, str]]) -> None:
        """Show (or replace the last) plan panel."""
        if self._current_assistant is not None:
            if self._assistant_placeholder_active:
                await self._current_assistant.remove()
            self._current_assistant = None
            self._assistant_placeholder_active = False

        panel = PlanPanel(items=items)
        await self._mount_widget(panel)
        self._assistant_interrupted = True

    async def add_assistant_text(self, text: str) -> None:
        """Mount a non-streaming assistant message."""
        if self._current_assistant is not None:
            if self._assistant_placeholder_active:
                await self._current_assistant.remove()
            self._current_assistant = None
            self._assistant_placeholder_active = False

        msg = AssistantMessage()
        msg.set_text(text)
        await self._mount_widget(msg)

    async def add_user_text(self, text: str) -> None:
        """Mount a user prompt line (used when replaying a resumed session)."""
        await self._mount_widget(UserMessage(text))

    async def clear_messages(self) -> None:
        """Wipe the transcript (session switch) and reset stream state."""
        self.clear_busy()
        self._tool_blocks.clear()
        self._current_assistant = None
        self._assistant_placeholder_active = False
        self._assistant_interrupted = False
        self._stream_buffer = ""
        self._last_response = ""
        try:
            await self._scroll().remove_children()
        except Exception:
            pass

    # ── input handling ─────────────────────────────────────────────────────────

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id != "chat-input":
            return
        try:
            self.query_one("#command-palette", CommandPalettePopup).sync_with_input(event.value)
        except Exception:
            pass

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id != "chat-input":
            return
        text = event.value.strip()

        # If agent is currently executing and not waiting for input, prevent duplicate prompt!
        if self.is_busy() and not (self._pending_input and not self._pending_input.done()):
            self.app.notify(
                "Agent is currently working. Press Ctrl+C to interrupt or wait for response.",
                severity="warning",
                title="Agent Busy",
            )
            event.input.value = text
            return

        event.input.value = ""
        try:
            self.query_one("#command-palette", CommandPalettePopup).hide()
        except Exception:
            pass
        if text == "/model" and getattr(self.app, "_provider_callback", None):
            # /model switches between Blockhost Models (Credits) and Your Models (BYOK)
            self.run_worker(
                self._run_provider_dialog(mode="model"), name="provider-dialog", exclusive=False
            )
            return
        if text == "/settings" and getattr(self.app, "_provider_callback", None):
            # /settings opens the custom BYOK & settings dialog
            self.run_worker(
                self._run_provider_dialog(mode="settings"), name="provider-dialog", exclusive=False
            )
            return
        if text:
            self._scroll().mount(UserMessage(text))
            self._scroll().scroll_end(animate=False)
        if self._pending_input and not self._pending_input.done():
            self._pending_input.set_result(text)

    def wait_for_input(self) -> asyncio.Future[str]:
        """Return a Future that resolves when the user presses Enter."""
        self.clear_busy()
        loop = asyncio.get_event_loop()
        self._pending_input = loop.create_future()
        return self._pending_input

    # ── model / provider ──────────────────────────────────────────────────────

    def set_model_info(self, model: str, provider: str) -> None:
        """Update the OpenCode-style status row under the prompt."""
        self._current_model = model or ""
        self._current_provider = provider or ""
        try:
            self.query_one(StatusRow).set_model_info(self._current_model, self._current_provider)
        except Exception:
            pass

    async def _run_provider_dialog(self, mode: str = "provider") -> None:
        custom_info = getattr(self.app, "_cli_custom_model", None) or {}
        custom_models_info = getattr(self.app, "_cli_custom_models", None) or []
        result = await self.app.request_provider(
            self._current_model,
            current_provider=self._current_provider,
            has_key=bool(getattr(self.app, "_cli_has_key", False)),
            mode=mode,
            custom_model=custom_info,
            custom_models=custom_models_info,
        )
        try:
            self.query_one("#chat-input", Input).focus()
        except Exception:
            pass
        if not result:
            return
        callback = getattr(self.app, "_provider_callback", None)
        if callback:
            await asyncio.to_thread(
                callback,
                api_key=result.get("api_key"),
                base_url=result.get("base_url"),
                model=result.get("model"),
                provider=result.get("provider"),
                model_source=result.get("model_source"),
            )
            if result.get("model_source") != "blockhost" and result.get("model"):
                added_cm = {
                    "name": result.get("model"),
                    "api_key": result.get("api_key") or "",
                    "base_url": result.get("base_url") or "",
                }
                if not added_cm["api_key"]:
                    existing_cms = getattr(self.app, "_cli_custom_models", [])
                    matched = next(
                        (
                            m
                            for m in existing_cms
                            if m.get("name", "").strip().lower() == added_cm["name"].strip().lower()
                        ),
                        None,
                    )
                    if matched and matched.get("api_key"):
                        added_cm["api_key"] = matched["api_key"]
                    elif getattr(self.app, "_cli_custom_model", {}).get("api_key"):
                        added_cm["api_key"] = getattr(self.app, "_cli_custom_model", {})["api_key"]
                self.app._cli_custom_model = added_cm
                cms = [
                    m
                    for m in getattr(self.app, "_cli_custom_models", [])
                    if m.get("name", "").strip().lower() != added_cm["name"].strip().lower()
                ]
                cms.append(added_cm)
                self.app._cli_custom_models = cms
                if added_cm["api_key"]:
                    self.app._cli_has_key = True
        else:
            from .app import detect_provider_label

            label = (
                "blockhost credits"
                if result.get("model_source") == "blockhost" or result.get("provider") == "blockhost"
                else detect_provider_label(result.get("api_key"), result.get("base_url"))
            )
            self.set_model_info(result.get("model") or self._current_model, label)
            await self.add_assistant_text(
                f"active model: {result.get('model')} · {label or result.get('provider')}"
            )


    def action_open_provider(self) -> None:
        self.run_worker(
            self._run_provider_dialog(mode="model"), name="provider-dialog", exclusive=False
        )

    def action_focus_command(self) -> None:
        try:
            chat = self.query_one("#chat-input", ChatInput)
            if not chat.value.startswith("/"):
                chat.value = "/"
                chat.cursor_position = 1
            chat.focus()
        except Exception:
            pass

    def action_smart_copy(self) -> None:
        """ctrl+c: copy last response; press twice within 2s to quit."""
        import time as _time

        now = _time.monotonic()
        if now - self._last_ctrl_c <= 2.0:
            self.app.exit()
            return
        self._last_ctrl_c = now
        if clipboard_copy(self._last_response):
            self.app.notify("Last response copied — press ctrl+c again to quit")
        else:
            self.app.notify("No clipboard tool (xclip/wl-clipboard) — press ctrl+c again to quit")

    # ── actions ───────────────────────────────────────────────────────────────

    def action_quit(self) -> None:
        self.app.exit()

    def action_show_help(self) -> None:
        self.app.push_screen("help")

    def action_show_settings(self) -> None:
        if getattr(self.app, "_provider_callback", None):
            self.run_worker(
                self._run_provider_dialog(mode="settings"), name="provider-dialog", exclusive=False
            )
        else:
            self.app.notify("Use /settings or /model to configure models and API keys.", title="Settings")

    def action_toggle_sidebar(self) -> None:
        try:
            panel = self.query_one(PlanPanel)
            panel.display = not panel.display
        except Exception:
            self.app.notify("No active plan panel to toggle.", title="Plan")

    def action_dismiss_focus(self) -> None:
        self.query_one("#chat-input", Input).blur()


# ─────────────────────────────────────────────────────────────────────────────
# ApprovalScreen
# ─────────────────────────────────────────────────────────────────────────────

class ApprovalScreen(Screen):
    """
    Diff / approval screen — reference image 2.
    Returns one of: "always_allow" | "allow" | "reject"
    """

    CSS = TEXTUAL_CSS

    BINDINGS = [
        Binding("up,k",            "move_up",       "Up",      show=False),
        Binding("down,j",          "move_down",     "Down",    show=False),
        Binding("enter,space",     "confirm",       "Select",  show=False),
        Binding("a,y,Y",           "allow",         "Allow",   show=False),
        Binding("A,!",             "always_allow",  "Always",  show=False),
        Binding("1",               "always_allow",  "Always",  show=False),
        Binding("2",               "allow",         "Allow",   show=False),
        Binding("3,r,R,n,N",       "reject",        "Reject",  show=False),
        Binding("tab",             "focus_next",    "Focus",   show=False),
        Binding("escape",          "reject",        "Cancel",  show=False),
    ]

    def __init__(
        self,
        filename: str,
        content: str,
        added: int = 0,
        removed: int = 0,
        description: str = "",
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._filename    = filename
        self._content     = content
        self._added       = added
        self._removed     = removed
        self._description = description
        self._sidebar: ApprovalSidebar | None = None
        self._result_future: asyncio.Future[str] | None = None

    def compose(self) -> ComposeResult:
        yield RainbowBorder(id="rainbow-border")
        with Static(id="header"):
            yield Static("🐸  Toad — Approval Request", id="header-title", markup=False)
        with Horizontal(id="approval-screen"):
            yield ApprovalSidebar(
                filenames=[Path(self._filename).name],
                id="approval-sidebar",
            )
            yield DiffView(
                filename=self._filename,
                content=self._content,
                added=self._added,
                removed=self._removed,
                language=_guess_lang(self._filename),
                id="diff-view",
            )
        yield self._make_footer()

    def _make_footer(self) -> Static:
        s = Static(
            "  [bold #89b4fa]↑↓[/] Cursor  "
            "[bold #89b4fa]a/y[/] Allow  "
            "[bold #89b4fa]A[/] Always Allow  "
            "[bold #89b4fa]r/n[/] Reject  "
            "[bold #89b4fa]Enter[/] Confirm  "
            "[bold #89b4fa]Click[/] Select",
            id="footer",
        )
        s.styles.background = "#181825"
        s.styles.height = 1
        s.styles.padding = (0, 1)
        return s

    def on_mount(self) -> None:
        self._sidebar = self.query_one("#approval-sidebar", ApprovalSidebar)

    # ── actions ───────────────────────────────────────────────────────────────

    def action_move_up(self) -> None:
        if self._sidebar:
            self._sidebar.select_prev()

    def action_move_down(self) -> None:
        if self._sidebar:
            self._sidebar.select_next()

    def action_confirm(self) -> None:
        action = self._sidebar.selected_action if self._sidebar else "reject"
        self._resolve(action)

    def action_reject(self) -> None:
        self._resolve("reject")

    def action_allow(self) -> None:
        self._resolve("allow")

    def action_always_allow(self) -> None:
        self._resolve("always_allow")

    def _resolve(self, action: str) -> None:
        if self._result_future and not self._result_future.done():
            self._result_future.set_result(action)
        self.dismiss(action)

    def set_future(self, fut: asyncio.Future[str]) -> None:
        self._result_future = fut

    def on_unmount(self) -> None:
        if self._result_future and not self._result_future.done():
            self._result_future.set_result("reject")


class HelpScreen(Screen):
    """Help overlay screen with shortcuts and command reference."""

    BINDINGS = [
        Binding("escape,q,enter", "dismiss_help", "Close", show=True),
    ]

    def compose(self) -> ComposeResult:
        yield Vertical(
            Static("## BlockHost CLI Keyboard Shortcuts\n", classes="help-title"),
            Static(
                "• **Ctrl+M**: Switch Model (Blockhost Credits / Your Custom Models)\n"
                "• **F2**: Settings (Configure Custom API Key + Base URL + Model)\n"
                "• **Shift+Tab**: Toggle agent mode — ⌨ build (full tools) / ⏸ plan (read-only research)\n"
                "• **Ctrl+C**: Copy last response / Quit on second press\n"
                "• **Ctrl+L**: Clear screen\n"
                "• **Ctrl+P**: Command palette / Tool selector\n"
                "• **Esc**: Dismiss active focus / Cancel modal\n"
                "• **Tab**: Focus navigation\n"
                "• **/deploy**: Show deployment guide, status, or run `/deploy now`\n"
                "• **F1 / ?**: Toggle this help screen\n",
                classes="help-body",
            ),
            Static("\n*Press Esc or Enter to return to chat*", classes="help-footer"),
            id="help-dialog",
        )

    def action_dismiss_help(self) -> None:
        self.dismiss()


# ─────────────────────────────────────────────────────────────────────────────
# BlockhostApp
# ─────────────────────────────────────────────────────────────────────────────

class BlockhostApp(App):
    """
    Root application.  Owns ChatScreen and can push ApprovalScreen on demand.
    """

    TITLE = "BlockHost"
    CSS = TEXTUAL_CSS
    SCREENS = {"help": HelpScreen}

    def __init__(
        self,
        title: str,
        cwd: str,
        mode: str = "Default",
        model: str = "",
        provider: str = "",
        mounted_event: threading.Event | None = None,
        **kwargs: Any,
    ) -> None:
        driver_class = kwargs.pop("driver_class", None)
        if driver_class is None and mounted_event is not None and LinuxDriver is not None:
            driver_class = ThreadSafeLinuxDriver
        super().__init__(driver_class=driver_class, **kwargs)
        self._chat_screen = ChatScreen(title=title, cwd=cwd, mode=mode, model=model, provider=provider)
        self._tiaga_mounted_event = mounted_event
        self._provider_callback = None
        self._mode_callback = None
        self._cli_custom_model: dict[str, str] = {}
        self._cli_custom_models: list[dict[str, str]] = []

    def on_mount(self) -> None:
        self.push_screen(self._chat_screen)
        if self._tiaga_mounted_event is not None:
            self._tiaga_mounted_event.set()

    def chat_set_model_info(self, model: str, provider: str) -> None:
        """Update the status row (must run on the app thread)."""
        self._chat_screen.set_model_info(model, provider)

    def chat_set_mode_info(self, mode: str) -> None:
        """Update the agent mode display (must run on the app thread)."""
        self._chat_screen.set_mode(mode)

    async def request_session_picker(self, rows: list, current_id: str = ""):
        """Push the session picker and await the chosen session_id (or None)."""
        future: asyncio.Future = asyncio.get_event_loop().create_future()
        picker = SessionPickerScreen(rows=rows, current_id=current_id)
        picker._result_future = future
        self.push_screen(picker)
        return await future

    async def request_provider(
        self,
        current_model: str = "",
        current_provider: str = "",
        has_key: bool = False,
        mode: str = "provider",
        custom_model: dict[str, str] | None = None,
        custom_models: list[dict[str, str]] | None = None,
    ):
        """Push the provider/model dialog and await its result dict (or None)."""
        future: asyncio.Future = asyncio.get_event_loop().create_future()
        dialog = ProviderDialog(
            current_model=current_model,
            current_provider=current_provider,
            has_key=has_key,
            mode=mode,
            custom_model=custom_model or getattr(self, "_cli_custom_model", None) or {},
            custom_models=custom_models or getattr(self, "_cli_custom_models", None) or [],
        )
        dialog._result_future = future
        self.push_screen(dialog)
        return await future

    # ── bridge methods (called from sync TUI wrapper via call_from_thread) ────

    @property
    def chat(self) -> ChatScreen:
        return self._chat_screen

    async def request_approval(
        self,
        filename: str,
        content: str,
        added: int = 0,
        removed: int = 0,
        description: str = "",
    ) -> str:
        """
        Push the ApprovalScreen, block until the user picks an action,
        then return "always_allow" | "allow" | "reject".
        """
        loop  = asyncio.get_event_loop()
        fut: asyncio.Future[str] = loop.create_future()
        screen = ApprovalScreen(
            filename=filename,
            content=content,
            added=added,
            removed=removed,
            description=description,
        )
        screen.set_future(fut)
        self.push_screen(screen)
        result = await fut
        return result
    
    def exit(self):
        super().exit()


# ─────────────────────────────────────────────────────────────────────────────
# Provider registry + selector dialog (Blockhost Models + Your Models BYOK)
# ─────────────────────────────────────────────────────────────────────────────

from blockhost_cli.config.config import BLOCKHOST_MODELS  # noqa: E402

PROVIDER_PRESETS: list[dict[str, Any]] = [
    {
        "id": "blockhost",
        "label": "▲ Blockhost Models  (Platform Credits · No API Key Needed)",
        "base_url": "https://openrouter.ai/api/v1",
        "models": list(BLOCKHOST_MODELS),
        "needs_key": False,
        "key_hint": "Uses your Blockhost platform credit balance automatically",
        "key_prefix": "",
    },
    {
        "id": "openrouter",
        "label": "OpenRouter  (BYOK — Your OpenRouter Key)",
        "base_url": "https://openrouter.ai/api/v1",
        "models": list(BLOCKHOST_MODELS),
        "needs_key": True,
        "key_hint": "sk-or-v1-… key from openrouter.ai/keys",
        "key_prefix": "sk-or-",
    },
    {
        "id": "nvidia",
        "label": "NVIDIA NIM  (GLM & open models)",
        "base_url": "https://integrate.api.nvidia.com/v1",
        "models": [
            ("z-ai/glm-5.3-flash", "fast GLM flash reasoning"),
            ("nvidia/nemotron-4-340b-instruct", "NVIDIA flagship"),
            ("meta/llama-3.3-70b-instruct", "TensorRT-LLM tuned"),
            ("microsoft/phi-4", "small dense reasoning"),
        ],
        "needs_key": True,
        "key_hint": "nvapi-… key from build.nvidia.com",
        "key_prefix": "nvapi-",
    },
    {
        "id": "zhipu",
        "label": "Zhipu GLM  (open.bigmodel.cn)",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "models": [
            ("glm-5.3", "flagship: huge context, coding, long agent runs"),
            ("glm-5.3-flash", "ultra-affordable multimodal, high frequency"),
            ("glm-5.1", "dependable logical structure"),
            ("glm-4.7", "stable enterprise tier"),
            ("glm-4-flash", "free / near-zero cost tier"),
        ],
        "needs_key": True,
        "key_hint": "API key from open.bigmodel.cn",
        "key_prefix": "",
    },
    {
        "id": "openai",
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "models": [
            ("gpt-4o", "flagship multimodal & full-stack generation"),
            ("gpt-4o-mini", "fast & cost-efficient"),
            ("o3-mini", "step-by-step coding & reasoning"),
        ],
        "needs_key": True,
        "key_hint": "sk-… key from platform.openai.com",
        "key_prefix": "sk-",
    },
    {
        "id": "anthropic",
        "label": "Anthropic",
        "base_url": "https://api.anthropic.com/v1",
        "models": [
            ("claude-3-7-sonnet-latest", "extended thinking & complex refactors"),
            ("claude-3-5-sonnet-latest", "production workhorse for programming"),
            ("claude-3-5-haiku-latest", "low-latency speed tier"),
        ],
        "needs_key": True,
        "key_hint": "sk-ant-… key from console.anthropic.com",
        "key_prefix": "sk-ant-",
    },
    {
        "id": "groq",
        "label": "Groq  (fast open models)",
        "base_url": "https://api.groq.com/openai/v1",
        "models": [
            ("llama-3.3-70b-versatile", "reliable tool-calling workhorse"),
            ("deepseek-r1-distill-llama-70b", "instant deep reasoning"),
            ("llama-3.1-8b-instant", "sub-second lightweight responses"),
        ],
        "needs_key": True,
        "key_hint": "gsk_… key from console.groq.com",
        "key_prefix": "gsk_",
    },
    {
        "id": "ollama",
        "label": "Ollama  (local, no key)",
        "base_url": "http://localhost:11434/v1",
        "models": [
            ("deepseek-r1", "offline reasoning, 7b/14b/32b"),
            ("qwen2.5-coder", "offline coding, 7b/32b"),
            ("llama3.2", "light footprint, 1b/3b"),
            ("phi-4", "compact math reasoning, low VRAM"),
        ],
        "needs_key": False,
        "key_hint": "",
        "key_prefix": "",
    },
    {
        "id": "lmstudio",
        "label": "LM Studio  (local, no key)",
        "base_url": "http://localhost:1234/v1",
        "models": [],
        "needs_key": False,
        "key_hint": "",
        "key_prefix": "",
    },
    {
        "id": "vllm",
        "label": "vLLM / local NIM  (self-hosted)",
        "base_url": "http://localhost:8000/v1",
        "models": [],
        "needs_key": False,
        "key_hint": "",
        "key_prefix": "",
    },
    {
        "id": "custom",
        "label": "Custom Model (Add API Key + Base URL + Model Name)",
        "base_url": None,
        "models": [],
        "needs_key": False,
        "key_hint": "any OpenAI-compatible server",
        "key_prefix": "",
    },
]

# Common local endpoint defaults, offered when a custom base URL is entered.
CUSTOM_BASE_URL_HINTS = [
    ("OpenRouter", "https://openrouter.ai/api/v1"),
    ("OpenAI", "https://api.openai.com/v1"),
    ("LM Studio", "http://localhost:1234/v1"),
    ("Ollama", "http://localhost:11434/v1"),
]


def match_preset(base_url: str | None, api_key: str | None, model_source: str | None = None) -> dict[str, Any] | None:
    """Find the provider preset matching the current config, if any."""
    if model_source == "blockhost":
        return PROVIDER_PRESETS[0]
    url = (base_url or "").strip().rstrip("/").lower()
    key = (api_key or "").strip()
    if (not key or key == "set_api_key") and (not url or url == "set_base_url"):
        return PROVIDER_PRESETS[0]
    if url:
        for preset in PROVIDER_PRESETS[1:]:
            preset_url = (preset.get("base_url") or "").strip().rstrip("/").lower()
            if preset_url and preset_url == url:
                return preset
    if key and key != "set_api_key":
        for preset in PROVIDER_PRESETS[1:]:
            prefix = preset.get("key_prefix") or ""
            if prefix and key.startswith(prefix):
                return preset
    return None


def detect_provider_label(api_key: str | None, base_url: str | None, model_source: str | None = None) -> str:
    """Human label for the status line."""
    if model_source == "blockhost":
        return "blockhost credits"
    key = (api_key or "").strip()
    url = (base_url or "").lower()
    if key in ("", "set_api_key") and url in ("", "set_base_url"):
        return "blockhost credits"
    if key.startswith("sk-or-") or "openrouter.ai" in url:
        return "openrouter"
    if key.startswith("nvapi-") or "nvidia.com" in url:
        return "nvidia"
    if "bigmodel.cn" in url or "zhipu" in url:
        return "zhipu"
    if "api.openai.com" in url:
        return "openai"
    if "api.anthropic.com" in url:
        return "anthropic"
    if "api.groq.com" in url:
        return "groq"
    if ":11434" in url:
        return "ollama"
    if ":1234" in url:
        return "lmstudio"
    if ":8000" in url:
        return "vllm"
    if "localhost" in url or "127.0.0.1" in url:
        return "custom"
    if key.startswith("sk-ant-"):
        return "anthropic"
    if key.startswith("gsk_"):
        return "groq"
    if key.startswith("sk-"):
        return "openai"
    if url and url != "set_base_url":
        return "custom"
    return "blockhost credits"


class ProviderDialog(Screen):
    """Unified Model Selector & Settings Dialog:

    mode="model"    — Dual-section model selector showing:
                      1. ▲ Blockhost Models (Platform Credits)
                      2. ★ Your Models (BYOK Custom Model, if configured)
                      3. ⚙ Settings: Add / Edit Custom API Key + Base URL + Model
    mode="settings" — Settings menu to configure Custom API Key + Base URL + Model
                      or switch active mode between Blockhost Credits and Your Models.
    mode="provider" — Connect a provider preset or custom endpoint.
    """

    BINDINGS = [
        Binding("escape", "dismiss_dialog", "Close", show=False),
    ]

    DEFAULT_CSS = """
    ProviderDialog {
        align: center middle;
        background: #1a1e2e 60%;
    }
    #provider-box {
        width: 78;
        max-height: 26;
        background: #1e2030;
        border: round #3a3e4e;
        padding: 1 2;
    }
    #provider-title {
        height: 1;
        color: #cdd6f4;
        text-style: bold;
    }
    #provider-esc {
        color: #585b70;
    }
    #provider-search {
        height: 3;
        border: tall #2a2e3e;
        background: #16181f;
        margin: 1 0 0 0;
    }
    #provider-list {
        height: auto;
        max-height: 14;
        background: transparent;
        scrollbar-size: 1 1;
    }
    #provider-input {
        height: 3;
        border: tall #2a2e3e;
        background: #16181f;
        margin: 1 0 0 0;
    }
    #provider-hint {
        height: 1;
        color: #6c7086;
        margin-top: 1;
    }
    """

    def __init__(
        self,
        current_model: str = "",
        current_provider: str = "",
        has_key: bool = False,
        mode: str = "provider",
        custom_model: dict[str, str] | None = None,
        custom_models: list[dict[str, str]] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._current_model = current_model
        self._current_provider = current_provider
        self._has_key = has_key
        self._mode = mode
        self._custom_model = custom_model or {}
        cms: list[dict[str, str]] = [dict(m) for m in (custom_models or []) if m.get("name")]
        if self._custom_model.get("name") and not any(m.get("name") == self._custom_model.get("name") for m in cms):
            cms.insert(0, dict(self._custom_model))
        self._custom_models = cms
        self._step = "provider"
        self._selected: dict[str, Any] | None = None
        self._model = ""
        self._api_key = ""
        self._base_url = ""
        self._model_source = "auto"
        self._result_future: asyncio.Future | None = None

    def compose(self) -> ComposeResult:
        with Vertical(id="provider-box"):
            yield Horizontal(
                Static("Select Model", id="provider-title"),
                Static("esc close", id="provider-esc"),
                id="provider-head",
            )
            yield Input(placeholder="Search", id="provider-search")
            yield OptionList(id="provider-list")
            yield Input(placeholder="", id="provider-input", password=False)
            yield Static("", id="provider-hint", markup=False)

    def on_mount(self) -> None:
        if self._mode == "model":
            self._show_models_for_current()
        elif self._mode == "settings":
            self._show_settings_menu()
        else:
            self._show_providers()
        self.query_one("#provider-input", Input).styles.display = "none"
        self._focus_visible_entry()

    def _focus_visible_entry(self) -> None:
        try:
            listing = self.query_one("#provider-list", OptionList)
            if listing.display and listing.option_count:
                return
        except Exception:
            pass
        try:
            self.query_one("#provider-search", Input).focus()
        except Exception:
            pass

    # ── step renderers ───────────────────────────────────────────────────────

    def _set_title(self, text: str) -> None:
        try:
            self.query_one("#provider-title", Static).update(text)
        except Exception:
            pass

    def _set_hint(self, text: str) -> None:
        try:
            self.query_one("#provider-hint", Static).update(text)
        except Exception:
            pass

    def _show_settings_menu(self) -> None:
        """Settings screen: shows active mode, custom BYOK configuration, and quick actions."""
        self._step = "settings_menu"
        self._set_title("⚙  Settings — AI Models & BYOK Configuration")
        self._set_hint("↑/↓ select · enter confirm · esc close")
        self.query_one("#provider-search", Input).styles.display = "none"
        self.query_one("#provider-input", Input).styles.display = "none"

        listing = self.query_one("#provider-list", OptionList)
        listing.clear_options()

        if self._custom_models:
            listing.add_option(Option(Text("── Configured BYOK Models ──", style="bold #a6e3a1"), disabled=True))
            for cm in self._custom_models:
                c_name = cm.get("name") or ""
                c_url = cm.get("base_url") or ""
                c_key = cm.get("api_key") or ""
                masked_key = (c_key[:6] + "••••" + c_key[-3:]) if len(c_key) > 10 else ("••••" if c_key else "not set")
                is_active = (
                    self._current_model == c_name
                    and self._current_provider not in ("blockhost", "blockhost credits")
                )
                line = Text.assemble(
                    ("★ Use: ", "bold #a6e3a1"),
                    (c_name, "bold #cdd6f4"),
                    (f"  ({c_url or 'custom'} · key: {masked_key})", "#6c7086"),
                )
                if is_active:
                    line.append("  ← active", style="bold #a6e3a1")
                listing.add_option(Option(line, id=f"use_custom::{c_name}"))

        listing.add_option(
            Option(
                Text("✎ Add New Custom Model (API Key + Base URL + Model Name)…", style="bold #89b4fa"),
                id="__configure_custom__",
            )
        )
        listing.add_option(
            Option(
                Text("↔ Connect a Provider Preset (OpenRouter BYOK, OpenAI, Anthropic, Groq, Ollama)…", style="#89b4fa"),
                id="__provider__",
            )
        )
        listing.add_option(
            Option(
                Text("▲ Switch to Blockhost Models (Platform Credits)…", style="bold #cba6f7"),
                id="__blockhost_models__",
            )
        )
        listing.display = True
        listing.highlighted = 0
        listing.focus()

    def _show_providers(self) -> None:
        self._step = "provider"
        self._set_title("Connect a provider")
        self._set_hint("enter select · type to search · esc close")
        listing = self.query_one("#provider-list", OptionList)
        listing.clear_options()
        query = self.query_one("#provider-search", Input).value.strip().lower()
        for preset in PROVIDER_PRESETS:
            if query and query not in preset["label"].lower() and query not in preset["id"]:
                continue
            listing.add_option(Option(Text(preset["label"], style="#cdd6f4"), id=preset["id"]))
        self.query_one("#provider-search", Input).styles.display = "block"
        self.query_one("#provider-input", Input).styles.display = "none"
        listing.display = True
        if listing.option_count:
            listing.highlighted = 0

    def _preset_models(self, preset: dict[str, Any]) -> list[tuple[str, str]]:
        return [(name, hint) for name, hint in preset.get("models", [])]

    def _show_models(self, preset: dict[str, Any]) -> None:
        """Model picker for a specific preset (provider mode)."""
        self._step = "model"
        self._selected = preset
        self._set_title(f"Model · {preset['id']}")
        self._set_hint("enter select · esc back")
        listing = self.query_one("#provider-list", OptionList)
        listing.clear_options()
        for name, hint in self._preset_models(preset):
            listing.add_option(Option(
                Text.assemble((name, "bold #cdd6f4"), (f"  — {hint}" if hint else "", "#6c7086")),
                id=name,
            ))
        if preset["id"] != "blockhost":
            listing.add_option(Option(Text("✎  Type a custom model…", style="#89b4fa"), id="__custom__"))
        self.query_one("#provider-input", Input).styles.display = "none"
        listing.display = True
        listing.highlighted = 0

    def _show_models_for_current(self) -> None:
        """Dual-section model selector:
        - Your Models (BYOK) (when configured)
        - Blockhost Models (Platform Credits)
        - Settings / Custom Model configuration actions
        """
        self._step = "model"
        self._selected = None
        self._set_title("Select Model — Blockhost Credits & Your Models (BYOK)")
        self._set_hint("↑/↓ move · enter select · esc close")
        self.query_one("#provider-search", Input).styles.display = "none"
        self.query_one("#provider-input", Input).styles.display = "none"

        listing = self.query_one("#provider-list", OptionList)
        listing.clear_options()

        custom_name = (self._custom_model.get("name") or "").strip()
        custom_url = (self._custom_model.get("base_url") or "").strip()

        # 1. Your Models (BYOK) section: list ALL configured custom models
        if self._custom_models:
            for cm in self._custom_models:
                c_name = (cm.get("name") or "").strip()
                c_url = (cm.get("base_url") or "").strip()
                if not c_name:
                    continue
                is_active_custom = (
                    self._current_model == c_name
                    and self._current_provider not in ("blockhost", "blockhost credits")
                )
                line = Text.assemble(
                    ("★ [Your Models] ", "bold #a6e3a1"),
                    (c_name, "bold #cdd6f4"),
                    (f"  — Custom BYOK ({c_url or 'custom endpoint'})", "#6c7086"),
                )
                if is_active_custom:
                    line.append("  ← active", style="bold #a6e3a1")
                listing.add_option(Option(line, id=f"use_custom::{c_name}"))
        elif custom_name:
            is_active_custom = (
                self._current_model == custom_name
                and self._current_provider not in ("blockhost", "blockhost credits")
            )
            line = Text.assemble(
                ("★ [Your Models] ", "bold #a6e3a1"),
                (custom_name, "bold #cdd6f4"),
                (f"  — Custom BYOK ({custom_url or 'custom endpoint'})", "#6c7086"),
            )
            if is_active_custom:
                line.append("  ← active", style="bold #a6e3a1")
            listing.add_option(Option(line, id=f"use_custom::{custom_name}"))

        # 2. Blockhost Models (Platform Credits) section
        for name, hint in BLOCKHOST_MODELS:
            is_active_bh = (
                self._current_model == name
                and self._current_provider in ("", "blockhost", "blockhost credits", "openrouter")
            )
            line = Text.assemble(
                ("▲ [Blockhost] ", "bold #cba6f7"),
                (name, "bold #cdd6f4"),
                (f"  — {hint}", "#6c7086"),
            )
            if is_active_bh:
                line.append("  ← active", style="bold #cba6f7")
            listing.add_option(Option(line, id=f"blockhost::{name}"))

        # 3. Settings & Provider actions
        listing.add_option(
            Option(
                Text("⚙  Settings: Add / Edit Custom Model (API Key + Base URL + Model)…", style="bold #89b4fa"),
                id="__configure_custom__",
            )
        )
        listing.add_option(
            Option(
                Text("↔  Connect a Provider Preset (OpenAI, Anthropic, Groq, Ollama)…", style="#89b4fa"),
                id="__provider__",
            )
        )
        listing.display = True
        listing.highlighted = 0
        listing.focus()

    async def _refresh_ollama_models(self) -> None:
        """Replace the Ollama preset list with the models actually installed."""
        try:
            import httpx

            async with httpx.AsyncClient(timeout=2.0) as client:
                resp = await client.get("http://localhost:11434/api/tags")
            if resp.status_code != 200:
                return
            names = [m.get("name") for m in resp.json().get("models", []) if m.get("name")]
        except Exception:
            return
        if not names:
            return
        if self._step != "model" or (self._selected or {}).get("id") != "ollama":
            return
        listing = self.query_one("#provider-list", OptionList)
        listing.clear_options()
        for name in names:
            listing.add_option(Option(Text(name, style="bold #cdd6f4"), id=name))
        listing.add_option(Option(Text("✎  Type a custom model…", style="#89b4fa"), id="__custom__"))
        listing.highlighted = 0

    def _show_text_step(self, kind: str) -> None:
        self._step = kind
        self.query_one("#provider-search", Input).styles.display = "none"
        listing = self.query_one("#provider-list", OptionList)
        listing.display = False
        entry = self.query_one("#provider-input", Input)
        entry.value = ""
        entry.password = kind == "key"
        if kind == "model":
            self._set_title("Step 2/3 — Custom Model Name")
            entry.value = ""
            entry.placeholder = "Model name (e.g. gpt-4o, claude-3-5-sonnet, deepseek-chat)"
            self._set_hint("enter confirm · esc back")
        elif kind == "base_url":
            self._set_title("Step 1/3 — Custom Base URL")
            entry.value = self._custom_model.get("base_url") or "https://openrouter.ai/api/v1"
            entry.placeholder = "Base URL — e.g. https://api.openai.com/v1 or http://localhost:11434/v1"
            hints = "  ".join(f"{n}: {u}" for n, u in CUSTOM_BASE_URL_HINTS)
            self._set_hint(f"enter confirm · esc back · presets: {hints}")
        elif kind == "key_optional":
            self._set_title(f"Step 3/3 — API Key for {self._model or 'Custom Model'}")
            existing = next((m for m in self._custom_models if m.get("name") == self._model), None)
            entry.value = existing.get("api_key", "") if existing else ""
            entry.placeholder = "Paste API key (ctrl+v) — leave empty for keyless local endpoints"
            self._set_hint("enter confirm · esc back")
        else:  # key
            self._set_title("Enter API Key")
            entry.placeholder = "Paste API key (ctrl+v) — empty keeps current"
            self._set_hint(f"{(self._selected or {}).get('key_hint', '')} · enter confirm · esc back")
        entry.styles.display = "block"
        entry.focus()

    # ── flow transitions ─────────────────────────────────────────────────────

    def _after_model_selected(self) -> None:
        preset = self._selected or {}
        if preset.get("id") == "blockhost":
            self._model_source = "blockhost"
            self._finish()
            return
        if preset.get("id") == "custom":
            self._model_source = "custom"
            self._show_text_step("key_optional")
            return
        self._model_source = "custom"
        if preset.get("needs_key") and not (self._has_key and self._current_provider == preset["id"]):
            self._show_text_step("key")
            return
        self._finish()

    def _finish(self) -> None:
        preset = self._selected or {}
        model = self._model or self._current_model
        base_url = self._base_url or preset.get("base_url")
        result = {
            "provider": preset.get("id", "blockhost" if self._model_source == "blockhost" else "custom"),
            "model": model,
            "api_key": self._api_key or None,
            "base_url": base_url,
            "model_source": self._model_source,
        }
        if self._result_future and not self._result_future.done():
            self._result_future.set_result(result)
        self.app.pop_screen()

    # ── events ───────────────────────────────────────────────────────────────

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "provider-search" and self._step == "provider":
            self._show_providers()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "provider-search":
            listing = self.query_one("#provider-list", OptionList)
            if listing.display and listing.option_count:
                self._pick_highlighted(listing)
        elif event.input.id == "provider-input":
            value = event.input.value.strip()
            if self._step == "model":
                if not value:
                    return
                self._model = value
                self._after_model_selected()
            elif self._step == "key":
                self._api_key = value
                self._finish()
            elif self._step == "key_optional":
                existing = next((m for m in self._custom_models if m.get("name") == self._model), None)
                fallback_key = existing.get("api_key") if existing else (self._custom_model.get("api_key", ""))
                self._api_key = value or fallback_key
                self._finish()
            elif self._step == "base_url":
                self._base_url = value
                self._show_text_step("model")

    def _pick_highlighted(self, listing: OptionList) -> None:
        idx = listing.highlighted
        if idx is None:
            return
        try:
            opt = listing.get_option_at_index(idx)
        except Exception:
            return
        opt_id = getattr(opt, "id", None) or ""

        if opt_id == "__configure_custom__":
            custom_preset = next((p for p in PROVIDER_PRESETS if p["id"] == "custom"), PROVIDER_PRESETS[-1])
            self._selected = custom_preset
            self._model_source = "custom"
            self._show_text_step("base_url")
            return
        if opt_id == "__provider__":
            self._show_providers()
            return
        if opt_id == "__blockhost_models__":
            bh_preset = PROVIDER_PRESETS[0]
            self._selected = bh_preset
            self._model_source = "blockhost"
            self._show_models(bh_preset)
            return
        if opt_id.startswith("blockhost::"):
            bh_model = opt_id.split("blockhost::", 1)[1]
            self._selected = PROVIDER_PRESETS[0]
            self._model = bh_model
            self._model_source = "blockhost"
            self._finish()
            return
        if opt_id.startswith("use_custom::"):
            chosen_name = opt_id.split("use_custom::", 1)[1]
            chosen = next((m for m in self._custom_models if m.get("name") == chosen_name), None)
            if chosen:
                self._model = chosen.get("name") or chosen_name
                self._api_key = chosen.get("api_key") or ""
                self._base_url = chosen.get("base_url") or ""
            else:
                self._model = self._custom_model.get("name") or chosen_name
                self._api_key = self._custom_model.get("api_key") or ""
                self._base_url = self._custom_model.get("base_url") or ""
            self._model_source = "custom"
            self._selected = {"id": "custom", "base_url": self._base_url}
            self._finish()
            return

        if self._step == "provider":
            preset = next((p for p in PROVIDER_PRESETS if p["id"] == opt_id), None)
            if preset is None:
                return
            self._selected = preset
            self._base_url = ""
            if preset["id"] == "blockhost":
                self._model_source = "blockhost"
                self._show_models(preset)
            elif preset["models"]:
                self._model_source = "custom"
                self._show_models(preset)
                if preset["id"] == "ollama":
                    self.run_worker(self._refresh_ollama_models(), name="ollama-models", exclusive=False)
            else:
                self._model_source = "custom"
                if preset.get("base_url"):
                    entry = self.query_one("#provider-input", Input)
                    self._step = "base_url"
                    listing.display = False
                    entry.value = preset["base_url"]
                    entry.password = False
                    entry.placeholder = "Base URL — edit if needed"
                    self._set_hint("enter confirm · esc back")
                    entry.styles.display = "block"
                    entry.focus()
                else:
                    self._show_text_step("base_url")
        elif self._step == "model":
            if opt_id == "__custom__":
                self._show_text_step("model")
            elif opt_id:
                self._model = opt_id
                self._after_model_selected()

    def on_option_list_option_selected(self, event: Any) -> None:
        if event.option_list.id == "provider-list":
            self._pick_highlighted(event.option_list)
            event.stop()

    def action_dismiss_dialog(self) -> None:
        if self._step in ("model", "key", "key_optional", "base_url"):
            if self._step in ("key", "key_optional", "base_url") and self._model:
                if self._selected and self._selected.get("models"):
                    self._show_models(self._selected)
                else:
                    self._show_text_step("model")
                return
            if self._selected is not None and self._mode == "provider":
                self._show_providers()
                return
            if self._selected is not None and self._mode == "settings":
                self._show_settings_menu()
                return
        if self._result_future and not self._result_future.done():
            self._result_future.set_result(None)
        self.app.pop_screen()



class SessionPickerScreen(Screen):
    """In-TUI session picker with search: titles + metadata, Enter to resume.

    Rows are sorted oldest -> newest so the latest session is the bottom row
    (preselected). Type to filter by title or id.
    """

    BINDINGS = [
        Binding("escape", "cancel", "Cancel", show=False),
    ]

    DEFAULT_CSS = """
    SessionPickerScreen {
        align: center middle;
        background: #1a1e2e 60%;
    }
    #session-box {
        width: 78;
        max-height: 26;
        background: #1e2030;
        border: round #3a3e4e;
        padding: 1 2;
    }
    #session-title {
        height: 1;
        color: #cdd6f4;
        text-style: bold;
    }
    #session-esc {
        color: #585b70;
    }
    #session-search {
        height: 3;
        border: tall #2a2e3e;
        background: #16181f;
        margin: 1 0 0 0;
    }
    #session-list {
        height: auto;
        max-height: 14;
        background: transparent;
        scrollbar-size: 1 1;
    }
    #session-hint {
        height: 1;
        color: #6c7086;
        margin-top: 1;
    }
    """

    def __init__(self, rows: list[dict[str, Any]], current_id: str = "", **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._rows = sorted(rows, key=lambda r: (r.get("updated_at") or ""))
        self._current_id = current_id
        self._result_future: asyncio.Future | None = None

    def compose(self) -> ComposeResult:
        with Vertical(id="session-box"):
            yield Horizontal(
                Static("Resume a session", id="session-title"),
                Static("esc cancel", id="session-esc"),
                id="session-head",
            )
            yield Input(placeholder="Search sessions…", id="session-search")
            yield OptionList(id="session-list")
            yield Static("type to filter · ↑/↓ move · enter resume · esc cancel", id="session-hint", markup=False)

    def on_mount(self) -> None:
        self._populate()
        self.query_one("#session-search", Input).focus()

    def _populate(self) -> None:
        query = self.query_one("#session-search", Input).value.strip().lower()
        listing = self.query_one("#session-list", OptionList)
        listing.clear_options()
        for row in self._rows:
            title = (row.get("title") or "").strip() or "(untitled)"
            if query and query not in title.lower() and query not in row.get("session_id", "").lower():
                continue
            updated = (row.get("updated_at") or "")[:16].replace("T", " ")
            line = Text.assemble(
                (title, "bold #cdd6f4"),
                (f"  —  {updated}  ·  {row.get('turn_count', 0)} turns", "#6c7086"),
            )
            if self._current_id and row.get("session_id") == self._current_id:
                line.append("  ← current", style="#89b4fa bold")
            listing.add_option(Option(line, id=row["session_id"]))
        if listing.option_count:
            listing.highlighted = listing.option_count - 1  # latest at bottom, preselected

    def _visible_ids(self) -> list[str]:
        listing = self.query_one("#session-list", OptionList)
        return [o.id for o in listing.options if o.id]

    def _pick_highlighted(self) -> None:
        listing = self.query_one("#session-list", OptionList)
        idx = listing.highlighted
        if idx is None or not listing.option_count:
            return
        try:
            opt_id = listing.get_option_at_index(idx).id
        except Exception:
            return
        if opt_id and self._result_future and not self._result_future.done():
            self._result_future.set_result(opt_id)
        self.app.pop_screen()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "session-search":
            self._populate()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "session-search":
            self._pick_highlighted()

    def on_key(self, event: Any) -> None:
        listing = self.query_one("#session-list", OptionList)
        if event.key == "down" and listing.option_count:
            listing.action_cursor_down()
            event.prevent_default()
            event.stop()
        elif event.key == "up" and listing.option_count:
            listing.action_cursor_up()
            event.prevent_default()
            event.stop()

    def on_option_list_option_selected(self, event: Any) -> None:
        if event.option_list.id == "session-list":
            self._pick_highlighted()
            event.stop()

    def action_cancel(self) -> None:
        if self._result_future and not self._result_future.done():
            self._result_future.set_result(None)
        self.app.pop_screen()
