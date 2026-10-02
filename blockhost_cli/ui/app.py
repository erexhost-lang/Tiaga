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

from .theme import TEXTUAL_CSS
from .widgets import (
    ApprovalSidebar,
    AssistantMessage,
    ChatInput,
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
        Binding("f1", "show_help", "Help"),
        Binding("f2", "show_settings", "Settings"),
        Binding("ctrl+b", "toggle_sidebar", "Sidebar"),
        Binding("escape", "dismiss_focus", "Dismiss"),
    ]

    def __init__(self, title: str, cwd: str, mode: str = "Default", **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._title = title
        self._cwd = cwd
        self._mode = mode
        self._current_assistant: AssistantMessage | None = None
        self._assistant_placeholder_active = False
        self._tool_blocks: dict[str, ToolCallBlock] = {}
        # Futures used for user input (slash commands / free text)
        self._pending_input: asyncio.Future[str] | None = None
        # status line + smart ctrl+c state
        self._last_response = ""
        self._stream_buffer = ""
        self._current_model = ""
        self._current_provider = ""
        self._last_ctrl_c = 0.0

    def on_mount(self) -> None:
        try:
            self.query_one("#chat-input", Input).focus()
        except Exception:
            pass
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
            yield Static(self._mode, id="header-mode", markup=False)
        with ScrollableContainer(id="messages-scroll"):
            pass   # messages are mounted here dynamically
        yield InputBar(id="input-bar")
        yield FooterBar(id="footer")
        yield CommandPalettePopup(id="command-palette")

    # ── internal mount helpers ─────────────────────────────────────────────────

    def _scroll(self) -> ScrollableContainer:
        return self.query_one("#messages-scroll", ScrollableContainer)

    async def _mount_widget(self, widget: Static) -> None:
        """Mount a new widget in the scroll area and scroll to bottom."""
        await self._scroll().mount(widget)
        self._scroll().scroll_end(animate=False)

    # ── public API (called from TUI bridge) ───────────────────────────────────

    async def start_assistant_block(self, placeholder: str | None = None) -> None:
        """Begin a new streaming assistant message block."""
        self._current_assistant = AssistantMessage()
        if placeholder:
            self._current_assistant.set_text(placeholder)
            self._assistant_placeholder_active = True
        else:
            self._assistant_placeholder_active = False
        await self._mount_widget(self._current_assistant)

    def stream_delta(self, delta: str) -> None:
        """Append a streaming token to the current assistant block."""
        if self._current_assistant is None:
            return
        if self._assistant_placeholder_active:
            self._current_assistant.set_text(delta)
            self._stream_buffer = delta
            self._assistant_placeholder_active = False
        else:
            self._current_assistant.append(delta)
            self._stream_buffer += delta
        self._scroll().scroll_end(animate=False)

    def end_assistant_block(self) -> None:
        if self._current_assistant is not None and self._assistant_placeholder_active:
            # If no real content arrived, remove the placeholder block.
            self._current_assistant.remove()
        if self._stream_buffer.strip():
            self._last_response = self._stream_buffer
        self._stream_buffer = ""
        self._assistant_placeholder_active = False
        self._current_assistant = None

    async def add_tool_start(
        self,
        call_id: str,
        tool_kind: str,
        name: str,
        arguments: dict[str, Any],
    ) -> None:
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

    async def add_plan(self, items: list[tuple[str, str]]) -> None:
        """Show (or replace the last) plan panel."""
        panel = PlanPanel(items=items)
        await self._mount_widget(panel)

    async def add_assistant_text(self, text: str) -> None:
        """Mount a non-streaming assistant message."""
        msg = AssistantMessage()
        msg.set_text(text)
        await self._mount_widget(msg)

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
        event.input.value = ""
        try:
            self.query_one("#command-palette", CommandPalettePopup).hide()
        except Exception:
            pass
        if text == "/model" and getattr(self.app, "_provider_callback", None):
            # Open the visual provider dialog instead of the text flow
            self.run_worker(self._run_provider_dialog(), name="provider-dialog", exclusive=False)
            return
        if self._pending_input and not self._pending_input.done():
            self._pending_input.set_result(text)

    def wait_for_input(self) -> asyncio.Future[str]:
        """Return a Future that resolves when the user presses Enter."""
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

    async def _run_provider_dialog(self) -> None:
        result = await self.app.request_provider(self._current_model)
        if not result:
            return
        callback = getattr(self.app, "_provider_callback", None)
        if callback:
            callback(
                api_key=result.get("api_key"),
                base_url=result.get("base_url"),
                model=result.get("model"),
            )
        from .app import detect_provider_label

        label = detect_provider_label(result.get("api_key"), result.get("base_url"))
        self.set_model_info(result.get("model") or self._current_model, label)
        await self.add_assistant_text(
            f"provider set: {result.get('model')} · {label or result.get('provider')}"
        )

    def action_open_provider(self) -> None:
        self.run_worker(self._run_provider_dialog(), name="provider-dialog", exclusive=False)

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
        pass  # TODO

    def action_toggle_sidebar(self) -> None:
        pass  # TODO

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
        Binding("up,k",        "move_up",     "Up",      show=False),
        Binding("down,j",      "move_down",   "Down",    show=False),
        Binding("enter,space", "confirm",     "Select",  show=False),
        Binding("r",           "reject",      "Reject",  show=False),
        Binding("a",           "allow",       "Allow",   show=False),
        Binding("A",           "always_allow","Always",  show=False),
        Binding("tab",         "focus_next",  "Focus",   show=False),
        Binding("escape",      "reject",      "Cancel",  show=False),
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
        s = Static(id="footer")
        s.update(
            "  [bold #89b4fa]↑↓[/] Cursor  "
            "[bold #89b4fa]aA[/] Allow once/always  "
            "[bold #89b4fa]r[/] Reject once  "
            "[bold #89b4fa]tab[/] Focus  "
            "[bold #89b4fa]jk[/] Navigation  "
            "[bold #89b4fa]f1[/] Help  "
            "[bold #89b4fa]^p[/] palette",
            markup=True,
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


# ─────────────────────────────────────────────────────────────────────────────
# BlockhostApp
# ─────────────────────────────────────────────────────────────────────────────

class BlockhostApp(App):
    """
    Root application.  Owns ChatScreen and can push ApprovalScreen on demand.
    """

    TITLE = "Toad"
    CSS = TEXTUAL_CSS

    def __init__(
        self,
        title: str,
        cwd: str,
        mode: str = "Default",
        mounted_event: threading.Event | None = None,
        **kwargs: Any,
    ) -> None:
        driver_class = kwargs.pop("driver_class", None)
        # Force the thread-safe driver only for worker-thread operation (the
        # TUI bridge passes a mounted_event). Direct usage (demo, tests,
        # headless) runs on the main thread with Textual's default driver.
        if driver_class is None and mounted_event is not None and LinuxDriver is not None:
            driver_class = ThreadSafeLinuxDriver
        super().__init__(driver_class=driver_class, **kwargs)
        self._chat_screen = ChatScreen(title=title, cwd=cwd, mode=mode)
        # NOTE: must not shadow Textual's internal `_mounted_event`
        # (a cached_property on MessagePump); use a distinct name.
        self._tiaga_mounted_event = mounted_event

        # Called (from the CLI thread) after the provider dialog confirms.
        self._provider_callback = None

    def on_mount(self) -> None:
        self.push_screen(self._chat_screen)
        if self._tiaga_mounted_event is not None:
            self._tiaga_mounted_event.set()

    def chat_set_model_info(self, model: str, provider: str) -> None:
        """Update the status row (must run on the app thread)."""
        self._chat_screen.set_model_info(model, provider)

    async def request_provider(self, current_model: str = ""):
        """Push the provider dialog and await its result dict (or None)."""
        future: asyncio.Future = asyncio.get_event_loop().create_future()
        dialog = ProviderDialog(current_model=current_model)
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
# Provider registry + selector dialog (OpenCode-style "Connect a provider")
# ─────────────────────────────────────────────────────────────────────────────

PROVIDER_PRESETS: list[dict[str, Any]] = [
    {
        "id": "nvidia",
        "label": "NVIDIA NIM  (GLM & open models)",
        "models": ["z-ai/glm-5.3-flash", "deepseek-ai/deepseek-r1", "meta/llama-3.3-70b-instruct"],
        "base_url": None,
        "needs_key": True,
        "key_hint": "nvapi-… key from build.nvidia.com",
    },
    {
        "id": "zhipu",
        "label": "Zhipu GLM  (open.bigmodel.cn)",
        "models": ["glm-4.6", "glm-4.5-air"],
        "base_url": None,
        "needs_key": True,
        "key_hint": "API key from open.bigmodel.cn",
    },
    {
        "id": "openai",
        "label": "OpenAI",
        "models": ["gpt-4o", "gpt-4o-mini"],
        "base_url": None,
        "needs_key": True,
        "key_hint": "sk-… key",
    },
    {
        "id": "anthropic",
        "label": "Anthropic",
        "models": ["claude-sonnet-4-5", "claude-haiku-4-5"],
        "base_url": None,
        "needs_key": True,
        "key_hint": "sk-ant-… key",
    },
    {
        "id": "groq",
        "label": "Groq  (fast open models)",
        "models": ["llama-3.3-70b-versatile", "openai/gpt-oss-120b"],
        "base_url": None,
        "needs_key": True,
        "key_hint": "gsk_… key from console.groq.com",
    },
    {
        "id": "ollama",
        "label": "Ollama  (local, no key)",
        "models": ["llama3.2", "qwen2.5-coder"],
        "base_url": "http://127.0.0.1:11434/v1",
        "needs_key": False,
        "key_hint": "",
    },
    {
        "id": "custom",
        "label": "Custom OpenAI-compatible endpoint",
        "models": [],
        "base_url": None,
        "needs_key": True,
        "key_hint": "any OpenAI-compatible server",
    },
]


def detect_provider_label(api_key: str | None, base_url: str | None) -> str:
    """Human label for the status line, mirroring get_chat_model's routing."""
    key = (api_key or "").strip()
    url = (base_url or "").lower()
    if key.startswith("nvapi-") or "nvidia.com" in url:
        return "nvidia"
    if "bigmodel.cn" in url or "zhipu" in url:
        return "zhipu"
    if "localhost" in url or "127.0.0.1" in url:
        return "ollama"
    if key.startswith("sk-ant-"):
        return "anthropic"
    if key.startswith("gsk_"):
        return "groq"
    if key.startswith("sk-"):
        return "openai"
    if url:
        return "custom"
    return ""


class ProviderDialog(Screen):
    """Searchable provider → model → API key flow, OpenCode-style."""

    BINDINGS = [
        Binding("escape", "dismiss_dialog", "Close", show=False),
    ]

    DEFAULT_CSS = """
    ProviderDialog {
        align: center middle;
        background: #1a1e2e 60%;
    }
    #provider-box {
        width: 72;
        max-height: 22;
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
        max-height: 12;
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

    def __init__(self, current_model: str = "", **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._current_model = current_model
        self._step = "provider"
        self._selected: dict[str, Any] | None = None
        self._model = ""
        self._api_key = ""
        self._base_url = ""
        self._result_future: asyncio.Future | None = None

    def compose(self) -> ComposeResult:
        with Vertical(id="provider-box"):
            yield Horizontal(
                Static("Connect a provider", id="provider-title"),
                Static("esc close", id="provider-esc"),
                id="provider-head",
            )
            yield Input(placeholder="Search", id="provider-search")
            yield OptionList(id="provider-list")
            yield Input(placeholder="", id="provider-input", password=False)
            yield Static("", id="provider-hint", markup=False)

    def on_mount(self) -> None:
        self._show_providers()
        self.query_one("#provider-input", Input).styles.display = "none"
        self.query_one("#provider-search", Input).focus()

    # ── steps ────────────────────────────────────────────────────────────────

    def _set_hint(self, text: str) -> None:
        try:
            self.query_one("#provider-hint", Static).update(text)
        except Exception:
            pass

    def _show_providers(self) -> None:
        self._step = "provider"
        self._set_hint("enter select · esc close")
        listing = self.query_one("#provider-list", OptionList)
        listing.clear_options()
        query = self.query_one("#provider-search", Input).value.strip().lower()
        for preset in PROVIDER_PRESETS:
            if query and query not in preset["label"].lower() and query not in preset["id"]:
                continue
            listing.add_option(Text(preset["label"], style="#cdd6f4"))
        self.query_one("#provider-search", Input).styles.display = "block"
        self.query_one("#provider-input", Input).styles.display = "none"
        listing.display = True
        if listing.option_count:
            listing.highlighted = 0

    def _show_models(self, preset: dict[str, Any]) -> None:
        self._step = "model"
        self._selected = preset
        self._set_hint(f"{preset['label']} · enter select · esc back")
        listing = self.query_one("#provider-list", OptionList)
        listing.clear_options()
        for model in preset["models"]:
            listing.add_option(Text(model, style="#cdd6f4"))
        listing.add_option(Text("✎  Type a custom model…", style="#89b4fa"))
        listing.display = True
        listing.highlighted = 0

    def _show_text_step(self, kind: str) -> None:
        self._step = kind
        listing = self.query_one("#provider-list", OptionList)
        listing.display = False
        entry = self.query_one("#provider-input", Input)
        entry.value = ""
        entry.password = kind == "key"
        if kind == "model":
            entry.placeholder = "Model name (e.g. glm-5.3-flash)"
            self._set_hint("enter confirm · esc back")
        elif kind == "key":
            entry.placeholder = "Paste API key (ctrl+v) — empty keeps current"
            self._set_hint(f"{self._selected.get('key_hint', '')} · enter confirm · esc back")
        else:
            entry.placeholder = "Base URL (OpenAI-compatible, e.g. http://host/v1)"
            self._set_hint("enter confirm · esc back")
        entry.styles.display = "block"
        entry.focus()

    def _confirm_key(self) -> None:
        entry = self.query_one("#provider-input", Input)
        self._api_key = entry.value.strip()
        preset = self._selected or {}
        if preset.get("id") == "custom" and not self._base_url:
            self._show_text_step("base_url")
            return
        self._finish()

    def _finish(self) -> None:
        model = self._model or self._current_model
        result = {
            "provider": (self._selected or {}).get("id", ""),
            "model": model,
            "api_key": self._api_key or None,
            "base_url": self._base_url or (self._selected or {}).get("base_url"),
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
                self._on_list_enter(listing)
        elif event.input.id == "provider-input":
            value = event.input.value.strip()
            if self._step == "model":
                self._model = value
                if (self._selected or {}).get("needs_key"):
                    self._show_text_step("key")
                else:
                    self._finish()
            elif self._step == "key":
                self._confirm_key()
            elif self._step == "base_url":
                self._base_url = value
                self._finish()

    def _on_list_enter(self, listing: OptionList) -> None:
        idx = listing.highlighted
        if idx is None:
            return
        if self._step == "provider":
            query = self.query_one("#provider-search", Input).value.strip().lower()
            visible = [
                p for p in PROVIDER_PRESETS
                if not query or query in p["label"].lower() or query in p["id"]
            ]
            if 0 <= idx < len(visible):
                preset = visible[idx]
                if preset["models"]:
                    self._show_models(preset)
                else:
                    self._selected = preset
                    self._show_text_step("model")
        elif self._step == "model":
            if idx < listing.option_count - 1:
                try:
                    self._model = str(listing.get_option_at_index(idx).prompt)
                except Exception:
                    self._model = ""
                if (self._selected or {}).get("needs_key"):
                    self._show_text_step("key")
                else:
                    self._finish()
            else:
                self._show_text_step("model")

    def on_option_list_option_selected(self, event: Any) -> None:
        if event.option_list.id == "provider-list":
            self._on_list_enter(event.option_list)
            event.stop()

    def action_dismiss_dialog(self) -> None:
        if self._step in ("model", "key", "base_url") and self._selected is not None:
            if self._step in ("key", "base_url") and self._model:
                # back from key/base_url entry to model list
                if (self._selected or {}).get("models"):
                    self._show_models(self._selected)
                else:
                    self._show_text_step("model")
            else:
                self._show_providers()
            return
        if self._result_future and not self._result_future.done():
            self._result_future.set_result(None)
        self.app.pop_screen()
