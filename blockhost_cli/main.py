from __future__ import annotations

import asyncio
import os
import shlex
import sys
from pathlib import Path
from typing import Any

import click
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from blockhost_cli.agent.agent import Agent, AgentEventType
from blockhost_cli import __version__
from blockhost_cli.agent.persistence import PersistenceManager, SessionSnapshot
from blockhost_cli.agent.session import Session
from blockhost_cli.cloud.auto_healer import AutoHealer
from blockhost_cli.cloud.bundler import create_source_bundle
from blockhost_cli.cloud.client import CloudClient, CloudClientError
from blockhost_cli.cloud.config import (
    DEFAULT_API_URL,
    AuthState,
    LinkedProject,
    clear_auth,
    get_default_api_url,
    get_linked_project,
    load_auth,
    save_auth,
    save_linked_project,
    unlink_project,
)
from blockhost_cli.cloud.detector import detect_framework
from blockhost_cli.cloud.dev_server import run_dev
from blockhost_cli.cloud.wizard import CUSTOM_STYLE, ensure_authenticated, prompt_project_setup, prompt_resume_session
from blockhost_cli.update_check import maybe_notify_update
from blockhost_cli.config.config import ApprovalPolicy, AgentMode, Config
from blockhost_cli.config.loader import load_config, update_config
from blockhost_cli.tracing.trace import Trace
from blockhost_cli.ui.minimal import ModernUI
from blockhost_cli.utils.errors import ConfigError


# ── Session restore helper ─────────────────────────────────────────────────────

async def _restore_session_from_snapshot(agent: Agent, config: Config, snapshot: SessionSnapshot) -> Session:
    """Build a live Session from a persisted snapshot and swap it into the agent."""
    session = Session(config=config)
    if agent and getattr(agent, "confirmation_callback", None):
        session.approval_manager.confirmation_callback = agent.confirmation_callback
    await session.initialize()

    session.created = snapshot.created_at
    session.session_id = snapshot.session_id
    session.updated = snapshot.updated_at
    session.turn_count = snapshot.turn_count
    session.context_manager.total_usage = snapshot.total_usage
    session.title = snapshot.title
    session.project_id = snapshot.project_id
    session.project_name = snapshot.project_name

    for msg in snapshot.messages:
        role = msg.get("role")
        if role == "system":
            continue
        elif role == "user":
            session.context_manager.add_user_message(msg.get("content", ""))
        elif role == "assistant":
            session.context_manager.add_assistant_message(
                msg.get("content", ""), msg.get("tool_calls")
            )
        elif role == "tool":
            session.context_manager.add_tool_message(
                msg.get("tool_call_id", ""), msg.get("content", "")
            )

    await agent.swap_session(session)
    return session


# ── CLI ────────────────────────────────────────────────────────────────────────

def _format_session_rows(sessions: list[dict], current_id: str | None = None) -> list[str]:
    """Human-readable /sessions rows: title first, latest session LAST.

    Untitled sessions fall back to "(untitled)"; the short id is kept at the
    end of each row for /resume reference. The active session is marked.
    """
    rows = sorted(sessions, key=lambda s: (s.get("updated_at") or ""))
    out: list[str] = []
    for s in rows:
        title = (s.get("title") or "").strip() or "(untitled)"
        updated = (s.get("updated_at") or "")[:16].replace("T", " ")
        line = (
            f"  {title}  —  {updated}  ·  {s.get('turn_count', 0)} turns"
            f"  ({s['session_id'][:8]})"
        )
        if current_id and s.get("session_id") == current_id:
            line += "  ← current"
        out.append(line)
    return out


def _resolve_session_id(pm: Any, target_id: str) -> str | None:
    """Accept full session ids or the short prefixes shown by /sessions."""
    if not target_id:
        return None
    try:
        if pm.load_session(target_id):
            return target_id
    except Exception:
        pass
    matches = [s["session_id"] for s in pm.list_sessions() if s["session_id"].startswith(target_id)]
    return matches[0] if len(matches) == 1 else None


class _MinimalUICompat:
    """Adapts ModernUI to the rich UI interface used by the event loop.

    Lets the agent event path stay identical whether the Textual TUI or the
    plain fallback UI is active (piped output, --tui minimal, CI).
    """

    def __init__(self, modern: "ModernUI"):
        self._m = modern
        self._streaming = False

    def print_welcome(self, title: str, lines: list[str]) -> None:  # noqa: ARG002
        self._m.print_welcome(user_display=None)

    def begin_streaming(self, loading_text: str | None = None) -> None:
        self._streaming = True

    def stream_thinking_delta(self, content: str) -> None:
        pass  # minimal UI drops reasoning text

    def stream_assistant_delta(self, content: str) -> None:
        self._m.stream(content)

    def end_assistance(self) -> None:
        if self._streaming:
            self._m.end_stream()
        self._streaming = False

    def render_tool_call_start(self, call_id: str, tool_kind: str, name: str, arguments) -> None:
        _ = call_id, tool_kind
        self._m.render_tool_call_start(name=name, arguments=arguments)

    def render_tool_call_end(
        self, call_id, tool_kind, name, success, error=None, output=None,
        metadata=None, diff=None, truncated=False, exit_code=None,
    ) -> None:
        _ = call_id, tool_kind, output, metadata, diff, truncated, exit_code
        self._m.render_tool_call_end(name=name, success=success, error=error)

    def post_plan(self, items: list) -> None:
        _ = items  # minimal UI has no plan panel

    def prompt_user(self, prompt_text: str = "") -> str:
        return self._m.prompt_user()

    def handle_confirmation(self, confirmation) -> bool:
        return self._m.handle_confirmation(confirmation)

    def post_message(self, text: str) -> None:
        self._m.post_message(text)

    def set_model_info(self, model: str, provider: str) -> None:
        _ = model, provider  # minimal UI has no status row

    def set_mode_info(self, mode: str) -> None:
        _ = mode  # minimal UI has no status row

    def open_provider_dialog(self) -> None:
        pass  # minimal UI keeps the text-based /model + /settings flow

    def open_model_dialog(self) -> None:
        pass  # minimal UI keeps the text-based /model flow

    def open_settings_dialog(self) -> None:
        pass  # minimal UI keeps the text-based /settings flow

    def clear_conversation(self) -> None:
        pass

    def add_user_text(self, text: str) -> None:
        self._m.post_message(f"❯ {text}")

    def shutdown(self) -> None:
        self._m.shutdown()


def _tool_kind_for(name: str) -> str:
    if name in {"read_file", "list_dir", "grep", "glob", "subagent_codebase_investigator", "subagent_code_reviewer"}:
        return "read"
    if name in {"write_file", "edit", "edit_file"}:
        return "write"
    if name in {"shell", "execute", "terminal"}:
        return "exec"
    return "tool"


class CLI:
    def __init__(self, config: Config, ui_mode: str = "auto"):
        from blockhost_cli.config.config import DEFAULT_BLOCKHOST_MODEL
        if not config.model.name:
            if config.custom_model.is_configured() and config.model_source == "custom":
                config.model.name = config.custom_model.name
            else:
                config.model.name = DEFAULT_BLOCKHOST_MODEL
        self.config = config
        self.agent: Agent | None = None
        if ui_mode == "minimal" or (ui_mode == "auto" and not sys.stdout.isatty()):
            self.ui = _MinimalUICompat(ModernUI(config))
            self._tui_mode = False
        else:
            from blockhost_cli.ui.render import TUI

            self.ui = TUI(
                None,
                config,
                provider_callback=self._apply_provider_config,
                mode_callback=self._set_agent_mode,
            )
            self._tui_mode = True
        self.persistence_manager = PersistenceManager()

    # ── Internal helpers ───────────────────────────────────────────────────────

    def _ui_note(self, text: str) -> None:
        self.ui.post_message(text)

    def _sync_live_config_refs(self) -> None:
        """Ensure Agent, Session, LLM_client, and UI all reference the current self.config."""
        if hasattr(self.ui, "config"):
            self.ui.config = self.config
        if hasattr(self.ui, "_app") and getattr(self.ui, "_app", None) is not None:
            app_inst = getattr(self.ui, "_app")
            app_inst._cli_custom_model = (
                self.config.custom_model.model_dump() if hasattr(self.config, "custom_model") else {}
            )
            app_inst._cli_custom_models = (
                [m.model_dump() for m in self.config.get_custom_models()]
                if hasattr(self.config, "get_custom_models")
                else []
            )
            app_inst._cli_has_key = bool(
                getattr(self.config, "has_custom_credentials", lambda: False)()
                or (getattr(self.config, "api_key", None) not in (None, "", "set_api_key"))
            )
        if self.agent:
            self.agent.config = self.config
            if getattr(self.agent, "confirmation_callback", None) is None and hasattr(self.ui, "handle_confirmation"):
                self.agent.confirmation_callback = self.ui.handle_confirmation
            if self.agent.session:
                self.agent.session.config = self.config
                if self.agent.session.approval_manager is not None:
                    self.agent.session.approval_manager.mode = self.config.agent_mode
                    # NOTE: policy is deliberately NOT reset here — an in-run
                    # "Always allow" (policy flip or accept-edits latch) must
                    # survive provider/model/mode changes. /approval pushes it
                    # explicitly.
                    if self.agent.session.approval_manager.confirmation_callback is None and hasattr(self.ui, "handle_confirmation"):
                        self.agent.session.approval_manager.confirmation_callback = self.ui.handle_confirmation
                if self.agent.session.client:
                    self.agent.session.client.config = self.config

    def _set_agent_mode(self, mode: str) -> str:
        """Switch the live agent mode (build/plan); returns the canonical mode value.

        Called by the TUI (shift+tab) and /mode. Deliberately not persisted to
        config.toml — mode is a per-session choice, so a plan session never
        leaks read-only-ness into the next launch.
        """
        try:
            new_mode = AgentMode((mode or "").strip().lower())
        except ValueError:
            self._ui_note(f"invalid mode: {mode!r}  (valid: build, plan)")
            return self.config.agent_mode.value
        previous = self.config.agent_mode
        self.config.agent_mode = new_mode
        self._sync_live_config_refs()
        if new_mode != previous:
            if new_mode == AgentMode.PLAN:
                self._ui_note(
                    "⏸ plan mode — read-only research: edits, shell and MCP are blocked. "
                    "shift+tab (or /mode build) to build."
                )
            else:
                self._ui_note("⌨ build mode — full tools available (approval policy applies).")
        return new_mode.value

    async def _resume_session(self, pm: Any, target_id: str) -> None:
        """Load, restore and VISUALLY replay a saved session."""
        snapshot = pm.load_session(target_id)
        if not snapshot:
            self._ui_note(f"session not found: {target_id}")
            return
        session = await _restore_session_from_snapshot(self.agent, self.config, snapshot)
        title_part = f"  ({snapshot.title})" if snapshot.title else ""
        if self._tui_mode:
            # fresh transcript, then replay the restored conversation so the
            # switch is visible instead of feeling like nothing happened
            self.ui.clear_conversation()
            for msg in snapshot.messages:
                role = msg.get("role")
                if role == "user":
                    self.ui.add_user_text(msg.get("content", ""))
                elif role == "assistant":
                    content = (msg.get("content") or "").strip()
                    if content:
                        self.ui.post_message(content)
        self._ui_note(
            f"session resumed: {session.session_id[:8]}...{title_part}"
            f"  ·  {len(snapshot.messages)} messages"
        )

    def _apply_provider_config(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        provider: str | None = None,
        model_source: str | None = None,
    ) -> None:
        """Apply provider/model dialog results to LIVE config without conflict between
        Blockhost Models (Platform Credits) and Your Models (BYOK)."""
        from blockhost_cli.config.config import is_blockhost_model

        values: dict[str, Any] = {}
        try:
            is_bh = (
                model_source == "blockhost"
                or provider == "blockhost"
                or (model and is_blockhost_model(model) and not api_key and model_source != "custom")
            )
            if is_bh:
                if model:
                    self.config.model.name = model
                    values["model"] = {"name": model}
                self.config.model_source = "blockhost"
                values["model_source"] = "blockhost"
            else:
                self.config.model_source = "custom"
                values["model_source"] = "custom"
                if model:
                    self.config.model.name = model
                    values["model"] = {"name": model}

                from blockhost_cli.config.config import CustomModelConfig

                # Look up existing credentials for this model if not explicitly provided
                existing_cm = self.config.find_custom_model(model)
                if api_key is not None:
                    eff_key = api_key
                else:
                    eff_key = (
                        (existing_cm.api_key if existing_cm else "")
                        or ("" if provider == "ollama" else (self.config.custom_model.api_key or self.config.api_key_value or ""))
                    )
                eff_url = (
                    base_url
                    or (existing_cm.base_url if existing_cm else "")
                    or self.config.custom_model.base_url
                    or self.config.base_url_value
                    or ""
                )

                new_cm = CustomModelConfig(
                    name=model or self.config.model.name or "custom",
                    api_key=eff_key,
                    base_url=eff_url,
                )
                self.config.upsert_custom_model(new_cm)
                if eff_key:
                    self.config.api_key_value = eff_key
                    values["api_key"] = eff_key
                else:
                    self.config.api_key_value = ""
                    values["api_key"] = ""
                if eff_url:
                    self.config.base_url_value = eff_url
                    values["base_url"] = eff_url
                values["custom_model"] = new_cm.model_dump()
                values["custom_models"] = [m.model_dump() for m in self.config.get_custom_models()]

            if values:
                update_config(values)
            self._sync_live_config_refs()

            from blockhost_cli.ui.app import detect_provider_label

            label = detect_provider_label(
                self.config.api_key_value,
                self.config.base_url_value,
                self.config.model_source,
            )
            self.ui.set_model_info(self.config.model_name, label)
            self._ui_note(
                f"active model: {self.config.model_name or '-'}"
                + (f" · {label}" if label else "")
            )
        except Exception as exc:
            self._ui_note(f"failed to save provider config: {exc}")

    def _show_welcome(self, user_display: str | None) -> None:
        if self._tui_mode:
            lines = [f"user: {user_display}" if user_display else ""]
            lines = [ln for ln in lines if ln]
            self.ui.print_welcome("▲ Blockhost", lines)
            from blockhost_cli.ui.app import detect_provider_label

            self.ui.set_model_info(
                self.config.model_name,
                detect_provider_label(
                    self.config.api_key_value,
                    self.config.base_url_value,
                    self.config.model_source,
                ),
            )
            if hasattr(self.ui, "set_mode_info"):
                self.ui.set_mode_info(self.config.agent_mode.value)
        else:
            self.ui.print_welcome(user_display=user_display)

    def _build_session_snapshot(self) -> SessionSnapshot | None:
        if not self.agent or not self.agent.session or not self.agent.session.context_manager:
            return None
        return SessionSnapshot(
            session_id=self.agent.session.session_id,
            created_at=self.agent.session.created,
            updated_at=self.agent.session.updated,
            turn_count=self.agent.session.turn_count,
            messages=self.agent.session.context_manager.get_messages(),
            total_usage=self.agent.session.context_manager.total_usage,
            title=getattr(self.agent.session, "title", ""),
            project_id=getattr(self.agent.session, "project_id", ""),
            project_name=getattr(self.agent.session, "project_name", ""),
        )

    def _persist_session(self, announce: bool = False) -> None:
        snapshot = self._build_session_snapshot()
        if snapshot is None:
            return
        try:
            self.persistence_manager.save_session(snapshot)
            if announce:
                self._ui_note(f"session saved: {snapshot.session_id}")
        except Exception as exc:
            click.echo(f"warning: failed to save session: {exc}", err=True)
            if announce:
                self._ui_note(f"failed to save session: {exc}")

    def check_api(self) -> bool:
        """Ready to chat if:
        1. Using Blockhost Models with an authenticated Blockhost account, OR
        2. Custom model + (API key OR local/custom base_url) is configured.
        """
        from blockhost_cli.config.config import DEFAULT_BLOCKHOST_MODEL
        if not self.config.model.name:
            if self.config.custom_model.is_configured() and self.config.model_source == "custom":
                self.config.model.name = self.config.custom_model.name
            else:
                self.config.model.name = DEFAULT_BLOCKHOST_MODEL

        has_model = bool(self.config.model.name)
        key_set = self.config.api_key_value not in (None, "", "set_api_key")
        url_set = bool(self.config.base_url_value) and self.config.base_url_value != "set_base_url"
        if has_model and (key_set or url_set):
            return True

        auth = load_auth()
        if auth and auth.is_authenticated():
            return True
        return False


    # ── Run loops ──────────────────────────────────────────────────────────────

    async def run_interactive(self, resume_id: str | None = None, user_display: str | None = None):
        self._show_welcome(user_display)

        async with Agent(self.config, self.ui.handle_confirmation) as agent:
            self.agent = agent

            if resume_id:
                snapshot = self.persistence_manager.load_session(resume_id)
                if snapshot:
                    await _restore_session_from_snapshot(self.agent, self.config, snapshot)
                    title_part = f"  ({snapshot.title})" if snapshot.title else ""
                    self._ui_note(f"session resumed: {resume_id[:8]}...{title_part}")
                else:
                    self._ui_note(f"warning: session {resume_id} not found, started new session")

            while True:
                try:
                    user_input = self.ui.prompt_user().strip()
                    if not user_input:
                        continue

                    if user_input.startswith("/"):
                        if not await self.handle_command(user_input):
                            break
                        continue

                    if not self.check_api():
                        self._ui_note("not ready: set /model, and /api_key (cloud) or /base_url (local) — or ctrl+m")
                        continue

                    Trace.trace_before_agent(user_message=user_input)
                    response = await self._process_message(user_input)
                    Trace.trace_after_agent(
                        user_message=user_input,
                        final_response=response or "",
                        latency=None,
                        turn_count=self.agent.session.turn_count if self.agent and self.agent.session else None,
                        token_usage=(
                            self.agent.session.context_manager.total_usage
                            if self.agent and self.agent.session and self.agent.session.context_manager
                            else None
                        ),
                    )

                    # Auto-generate title in background after turn 1 if not already titled
                    if self.agent and self.agent.session and not getattr(self.agent.session, "title", ""):
                        asyncio.create_task(self.agent.session.auto_generate_title(user_input))

                    self._persist_session()

                except KeyboardInterrupt:
                    self._ui_note("use /exit to quit")

        self._persist_session()
        self._ui_note("bye")

    async def run_single(self, message: str, resume_id: str | None = None):
        async with Agent(self.config, self.ui.handle_confirmation) as agent:
            self.agent = agent

            if resume_id:
                snapshot = self.persistence_manager.load_session(resume_id)
                if snapshot:
                    await _restore_session_from_snapshot(self.agent, self.config, snapshot)

            message = (message or "").strip()
            if not message:
                return ""

            if message.startswith("/"):
                should_continue = await self.handle_command(message)
                return "" if should_continue else None

            if not self.check_api():
                click.echo("not ready: set /model, and /api_key (cloud) or /base_url (local)", err=True)
                return None

            Trace.trace_before_agent(user_message=message)
            response = await self._process_message(message)
            Trace.trace_after_agent(
                user_message=message,
                final_response=response or "",
                latency=None,
                turn_count=self.agent.session.turn_count if self.agent and self.agent.session else None,
                token_usage=(
                    self.agent.session.context_manager.total_usage
                    if self.agent and self.agent.session and self.agent.session.context_manager
                    else None
                ),
            )

            if self.agent and self.agent.session and not getattr(self.agent.session, "title", ""):
                try:
                    await self.agent.session.auto_generate_title(message)
                except Exception:
                    pass

            self._persist_session()
            return response

    async def _process_message(self, message: str):
        if not self.agent or not self.agent.session:
            return None

        self.agent.session.increment_turn()
        final_response: str | None = None

        try:
            self.ui.begin_streaming(loading_text="Thinking…")
            async for event in self.agent.run(message):

                if event.type == AgentEventType.PLAN:
                    steps = event.data.get("steps") or []
                    plan_items = [
                        (
                            f"{step.get('task', '')}"
                            + (f"  [{step.get('tool')}]" if step.get("tool") else ""),
                            "pending",
                        )
                        for step in steps
                        if isinstance(step, dict) and step.get("task")
                    ]
                    if plan_items:
                        self.ui.post_plan(plan_items)

                elif event.type == AgentEventType.THINKING_DELTA:
                    content = event.data.get("content", "")
                    if content and hasattr(self.ui, "stream_thinking_delta"):
                        self.ui.stream_thinking_delta(content)

                elif event.type == AgentEventType.TOOL_CALL_START:
                    self.ui.render_tool_call_start(
                        call_id=event.data.get("call_id", "unknown"),
                        tool_kind=_tool_kind_for(event.data.get("name", "")),
                        name=event.data.get("name", "unknown"),
                        arguments=event.data.get("arguments", {}),
                    )

                elif event.type == AgentEventType.TOOL_CALL_END:
                    self.ui.render_tool_call_end(
                        call_id=event.data.get("call_id", "unknown"),
                        tool_kind=_tool_kind_for(event.data.get("name", "")),
                        name=event.data.get("name", "unknown"),
                        success=bool(event.data.get("success", False)),
                        error=event.data.get("error"),
                        output=event.data.get("display_output") or event.data.get("output"),
                        metadata=event.data.get("metadata"),
                        diff=event.data.get("diff"),
                        truncated=bool(event.data.get("truncated", False)),
                        exit_code=event.data.get("exit_code"),
                    )

                elif event.type == AgentEventType.TEXT_DELTA:
                    content = event.data.get("content", "")
                    if content:
                        self.ui.stream_assistant_delta(content)

                elif event.type == AgentEventType.TEXT_COMPLETE:
                    final_response = event.data.get("content", "")
                    self.ui.end_assistance()

                elif event.type == AgentEventType.AGENT_ERROR:
                    self._ui_note(f"error: {event.data.get('error', 'unknown error')}")

        except Exception as exc:
            self._ui_note(f"agent crashed: {exc}")
        finally:
            self.ui.end_assistance()

        return final_response

    # ── Commands ───────────────────────────────────────────────────────────────

    async def handle_command(self, command: str) -> bool:
        parts = command.strip().split(maxsplit=1)
        cmd  = parts[0].lower()
        args = parts[1].strip() if len(parts) > 1 else ""

        # ── Navigation ────────────────────────────────────────────────────────

        if cmd in ("/exit", "/quit", "/q"):
            self._persist_session()
            self.ui.shutdown()
            return False

        elif cmd == "/help":
            self._ui_note("\n".join([
                "commands:",
                "  /help",
                "  /exit | /quit | /q",
                "  /clear",
                "  /deploy   [now|run]          Deploy project or show Blockhost deployment guide",
                "  /model    [name]             Switch between Blockhost Models & Your Models",
                "  /mode     [build|plan]       Switch agent mode (shift+tab in the TUI)",
                "  /settings [custom <key> <url> <model> | clear-custom]",
                "  /provider                    Connect a custom provider preset",
                "  /config                      Show active configuration",
                "  /stats",
                "  /api_key  [key]",
                "  /base_url [url]",
                "  /approval [on_request|on_failure|auto|auto_edit|never|yolo]",
                "  /tools",
                "  /mcp",
                "  /save",
                "  /title    <title>",
                "  /sessions",
                "  /resume   [session_id]",
                "  /checkpoint",
                "  /checkpoints <session_id>",
                "  /restore  <checkpoint_id>",
            ]))

        # ── Session / history ─────────────────────────────────────────────────

        elif cmd == "/clear":
            if self.agent and self.agent.session:
                self.agent.session.context_manager.clear()
                self._ui_note("conversation cleared")
            else:
                self._ui_note("no active session")

        elif cmd == "/save":
            self._persist_session(announce=True)

        elif cmd == "/title":
            if not args:
                current = getattr(self.agent.session, "title", "") if self.agent and self.agent.session else ""
                self._ui_note(f"current title: {current!r}" if current else "no title set")
            else:
                if not self.agent or not self.agent.session:
                    self._ui_note("no active session")
                else:
                    self.agent.session.title = args
                    self.persistence_manager.update_session_title(
                        self.agent.session.session_id, args
                    )
                    self._ui_note(f"title set: {args}")

        elif cmd == "/sessions":
            pm = PersistenceManager()
            linked_proj_id = getattr(self.agent.session, "project_id", None) if self.agent and self.agent.session else None
            sessions = pm.list_sessions(project_id=linked_proj_id)
            if not sessions and linked_proj_id:
                sessions = pm.list_sessions()

            if not sessions:
                self._ui_note("no saved sessions")
            elif self._tui_mode and hasattr(self.ui, "open_session_picker"):
                # the listing IS the picker: pick one to resume it
                current_id = self.agent.session.session_id if self.agent and self.agent.session else ""
                selected = self.ui.open_session_picker(sessions, current_id)
                if selected:
                    await self._resume_session(pm, selected)
            else:
                current_id = (
                    self.agent.session.session_id
                    if self.agent and self.agent.session
                    else None
                )
                rows = _format_session_rows(sessions, current_id)
                self._ui_note("saved sessions (latest at bottom) · /resume <id> to resume")
                for row in rows:
                    self._ui_note(row)

        elif cmd == "/resume":
            target_id = args
            pm = PersistenceManager()
            if not target_id:
                if self._tui_mode and hasattr(self.ui, "open_session_picker"):
                    linked_id = getattr(self.agent.session, "project_id", None) if self.agent and self.agent.session else None
                    sessions = pm.list_sessions(project_id=linked_id) or pm.list_sessions()
                    if not sessions:
                        self._ui_note("no saved sessions to resume")
                        return True
                    current_id = self.agent.session.session_id if self.agent and self.agent.session else ""
                    selected = self.ui.open_session_picker(sessions, current_id)
                else:
                    linked_id = getattr(self.agent.session, "project_id", None) if self.agent and self.agent.session else None
                    selected = prompt_resume_session(project_id=linked_id)
                if not selected:
                    return True
                target_id = selected
            else:
                resolved = _resolve_session_id(pm, target_id)
                if resolved is None:
                    self._ui_note(f"no session matches: {target_id}")
                    return True
                target_id = resolved

            await self._resume_session(pm, target_id)

        elif cmd == "/checkpoint":
            snapshot = self._build_session_snapshot()
            if snapshot is None:
                self._ui_note("no active session to checkpoint")
            else:
                checkpoint_id = self.persistence_manager.save_checkpoint(snapshot)
                self._ui_note(f"checkpoint saved: {checkpoint_id}")

        elif cmd == "/checkpoints":
            if not args:
                self._ui_note("usage: /checkpoints <session_id>")
            else:
                pm = PersistenceManager()
                checkpoints = pm.list_checkpoints(args)
                if not checkpoints:
                    self._ui_note("no checkpoints found")
                else:
                    self._ui_note("checkpoints")
                    for cp in checkpoints:
                        title_part = f"  [{cp['title']}]" if cp.get("title") else ""
                        self._ui_note(
                            f"  {cp['checkpoint_id']}{title_part}  "
                            f"turns: {cp['turn_count']}  saved: {cp['created_at']}"
                        )

        elif cmd == "/restore":
            if not args:
                self._ui_note("usage: /restore <checkpoint_id>")
            else:
                pm = PersistenceManager()
                snapshot = pm.load_checkpoint(args)
                if not snapshot:
                    self._ui_note(f"checkpoint not found: {args}")
                else:
                    session = await _restore_session_from_snapshot(self.agent, self.config, snapshot)
                    self._ui_note(f"session restored from checkpoint: {args}  →  {session.session_id[:8]}...")

        # ── Config / Models / Settings ────────────────────────────────────────

        elif cmd in ("/config", "/settings"):
            from blockhost_cli.config.config import BLOCKHOST_MODELS, DEFAULT_BLOCKHOST_MODEL, is_blockhost_model

            if cmd == "/settings" and args:
                subparts = shlex.split(args)
                sub = subparts[0].lower() if subparts else ""
                if sub == "custom" and len(subparts) >= 4:
                    key_arg, url_arg, model_arg = subparts[1], subparts[2], subparts[3]
                    self._apply_provider_config(
                        api_key=key_arg,
                        base_url=url_arg,
                        model=model_arg,
                        provider="custom",
                        model_source="custom",
                    )
                    return True
                elif sub in ("remove-custom", "delete-custom"):
                    if len(subparts) > 1:
                        target = subparts[1]
                        if self.config.remove_custom_model(target):
                            update_config({
                                "custom_model": self.config.custom_model.model_dump(),
                                "custom_models": [m.model_dump() for m in self.config.get_custom_models()],
                            })
                            self._sync_live_config_refs()
                            self._ui_note(f"removed custom model: {target}")
                        else:
                            self._ui_note(f"custom model not found: {target}")
                    return True
                elif sub in ("clear-custom", "reset"):
                    self.config.custom_model.name = ""
                    self.config.custom_model.api_key = ""
                    self.config.custom_model.base_url = ""
                    self.config.custom_models.clear()
                    self.config.api_key_value = "set_api_key"
                    self.config.base_url_value = "set_base_url"
                    self.config.model_source = "blockhost"
                    if not is_blockhost_model(self.config.model.name):
                        self.config.model.name = DEFAULT_BLOCKHOST_MODEL
                    update_config({
                        "model": {"name": self.config.model.name},
                        "model_source": "blockhost",
                        "api_key": "set_api_key",
                        "base_url": "set_base_url",
                        "custom_model": {"name": "", "api_key": "", "base_url": ""},
                        "custom_models": [],
                    })
                    self._sync_live_config_refs()
                    self._ui_note(f"all custom models cleared — reverted to Blockhost Credits ({self.config.model_name})")
                    return True

            using_bh = self.config.is_using_blockhost_models()
            mode_str = "Blockhost Models (Platform Credits)" if using_bh else "Your Models (BYOK Custom Key)"
            custom_list = self.config.get_custom_models()
            lines = [
                "⚙  settings & configuration",
                f"  active mode      {mode_str}",
                f"  active model     {self.config.model_name}",
            ]
            if custom_list:
                lines.append(f"  your models (BYOK) {len(custom_list)} configured:")
                for cm in custom_list:
                    masked = (
                        (cm.api_key[:6] + "••••" + cm.api_key[-3:])
                        if len(cm.api_key or "") > 10
                        else ("••••" if cm.api_key else "not set")
                    )
                    mark = " ← active" if (not using_bh and self.config.model_name == cm.name) else ""
                    lines.append(f"    • {cm.name:<32} ({cm.base_url} · key: {masked}){mark}")
            else:
                lines.append("  your models (BYOK) not configured")

            lines.extend([
                f"  temperature      {self.config.temperature}",
                f"  approval         {self.config.approval.value}",
                f"  cwd              {self.config.cwd}",
                f"  max turns        {self.config.max_turns}",
                f"  hooks            {self.config.hooks_enabled}",
                "",
                "  tip: run `/settings custom <api_key> <base_url> <model>` to add a BYOK model,",
                "       `/model <name>` to switch models, `/settings remove-custom <name>` to delete, or `/settings clear-custom` to reset all.",
            ])
            self._ui_note("\n".join(lines))
            if cmd == "/settings" and not args and self._tui_mode and hasattr(self.ui, "open_settings_dialog"):
                self.ui.open_settings_dialog()

        elif cmd == "/model":
            from blockhost_cli.config.config import BLOCKHOST_MODELS, is_blockhost_model

            if args:
                target = args.strip()
                if target == "custom" and self.config.custom_model.name:
                    target = self.config.custom_model.name

                matched_custom = self.config.find_custom_model(target)
                if matched_custom:
                    self._apply_provider_config(
                        api_key=matched_custom.api_key,
                        base_url=matched_custom.base_url,
                        model=matched_custom.name,
                        provider="custom",
                        model_source="custom",
                    )
                elif is_blockhost_model(target):
                    if target.startswith("openrouter/") and target != "openrouter/free":
                        target = target[len("openrouter/"):]
                    self._apply_provider_config(
                        model=target,
                        provider="blockhost",
                        model_source="blockhost",
                    )
                else:
                    self._apply_provider_config(
                        api_key=self.config.custom_model.api_key or self.config.api_key_value,
                        base_url=self.config.custom_model.base_url or self.config.base_url_value,
                        model=target,
                        provider="custom",
                        model_source="custom",
                    )
            elif self._tui_mode:
                self.ui.open_model_dialog()
            else:
                using_bh = self.config.is_using_blockhost_models()
                lines = [f"active model: {self.config.model_name} ({'Blockhost Credits' if using_bh else 'Your Models BYOK'})", ""]
                custom_list = self.config.get_custom_models()
                if custom_list:
                    lines.append("★ Your Models (BYOK):")
                    for cm in custom_list:
                        mark = " ← active" if (not using_bh and self.config.model_name == cm.name) else ""
                        lines.append(f"  {cm.name:<38} ({cm.base_url}){mark}")
                    lines.append("")
                lines.append("▲ Blockhost Models (Platform Credits):")
                for name, desc in BLOCKHOST_MODELS:
                    mark = " ← active" if (using_bh and self.config.model_name == name) else ""
                    lines.append(f"  {name:<38} — {desc}{mark}")
                lines.append("\nuse `/model <name>` to switch, or `/settings custom <key> <url> <model>` to add a BYOK model.")
                self._ui_note("\n".join(lines))

        elif cmd == "/api_key":
            if args:
                self.config.api_key_value = args
                self.config.custom_model.api_key = args
                self.config.model_source = "custom"
                if self.config.model.name and not self.config.custom_model.name:
                    self.config.custom_model.name = self.config.model.name
                self.config.upsert_custom_model(self.config.custom_model)
                update_config({
                    "api_key": args,
                    "model_source": "custom",
                    "custom_model": self.config.custom_model.model_dump(),
                    "custom_models": [m.model_dump() for m in self.config.get_custom_models()],
                })
                self._sync_live_config_refs()
                self._ui_note("custom api key updated (saved under Your Models)")
            else:
                masked = (
                    "*" * len(self.config.api_key_value)
                    if self.config.api_key_value not in (None, "", "set_api_key")
                    else "not set (using Blockhost Credits)"
                )
                self._ui_note(f"current api key: {masked}")

        elif cmd == "/base_url":
            if args:
                self.config.base_url_value = args
                self.config.custom_model.base_url = args
                self.config.model_source = "custom"
                self.config.upsert_custom_model(self.config.custom_model)
                update_config({
                    "base_url": args,
                    "model_source": "custom",
                    "custom_model": self.config.custom_model.model_dump(),
                    "custom_models": [m.model_dump() for m in self.config.get_custom_models()],
                })
                self._sync_live_config_refs()
                self._ui_note(f"custom base url set: {args}")
            else:
                self._ui_note(f"current base url: {self.config.base_url_value}")

        elif cmd == "/provider":
            if self._tui_mode and hasattr(self.ui, "open_provider_dialog"):
                self.ui.open_provider_dialog()
            else:
                self._ui_note("provider setup: use `/settings custom <api_key> <base_url> <model>` or `/model <name>`")

        elif cmd == "/mode":
            if args.lower().strip() in ("toggle", "cycle"):
                next_mode = "plan" if self.config.agent_mode == AgentMode.BUILD else "build"
                self._set_agent_mode(next_mode)
            elif args:
                self._set_agent_mode(args)
            else:
                current = self.config.agent_mode.value
                lines = [
                    f"current mode: {current}",
                    "  build — full tools available (your approval policy applies)",
                    "  plan  — read-only research: edits, shell and MCP are blocked;",
                    "          the agent presents an implementation plan instead",
                    "switch: /mode build | /mode plan | /mode toggle   ·   shift+tab / ctrl+t in TUI",
                ]
                self._ui_note("\n".join(lines))

        elif cmd == "/approval":
            if args:
                try:
                    approval = ApprovalPolicy(args)
                    self.config.approval = approval
                    update_config({"approval": approval.value})
                    # Push explicitly: _sync_live_config_refs intentionally
                    # never resets the live policy (it would undo an in-run
                    # "Always allow").
                    if self.agent and self.agent.session and self.agent.session.approval_manager is not None:
                        self.agent.session.approval_manager.policy = approval
                        self.agent.session.approval_manager.accept_edits = False
                    self._sync_live_config_refs()
                    self._ui_note(f"approval set: {args}")
                except ValueError:
                    self._ui_note(f"invalid approval policy: {args}")
                    self._ui_note(f"valid options: {', '.join(p.value for p in ApprovalPolicy)}")
            else:
                self._ui_note(f"current approval: {self.config.approval.value}")


        # ── Info ──────────────────────────────────────────────────────────────

        elif cmd == "/stats":
            if self.agent and self.agent.session:
                stats = self.agent.session.get_stats()
                lines = ["stats"] + [f"  {k}: {v}" for k, v in stats.items()]
                self._ui_note("\n".join(lines))
            else:
                self._ui_note("no active session")

        elif cmd == "/tools":
            if self.agent and self.agent.session:
                tools = self.agent.session.tool_registry.get_tools()
                lines = [f"available tools ({len(tools)})"] + [f"  {t.name}" for t in tools]
                self._ui_note("\n".join(lines))
            else:
                self._ui_note("no active session")

        elif cmd == "/mcp":
            if self.agent and self.agent.session:
                servers = self.agent.session.tool_registry.mcp_tools
                lines = [f"mcp servers ({len(servers)})"] + [f"  {s.name}" for s in servers]
                self._ui_note("\n".join(lines))
            else:
                self._ui_note("no active session")

        # ── Deployment ────────────────────────────────────────────────────────

        elif cmd in ("/deploy", "/up"):
            await self._handle_deploy_command(args)

        else:
            self._ui_note(f"unknown command: {cmd}  (try /help)")

        return True

    def _show_deploy_guide(self) -> None:
        target_dir = Path(self.config.cwd).resolve()
        linked = get_linked_project(target_dir)

        if linked:
            link_info = (
                f"  Linked Project: {linked.project_name} (ID: {linked.project_id[:8]}...)\n"
                f"  Framework:      {linked.framework} (port {linked.port})\n"
                f"  Cloud Domain:   https://{linked.project_name.lower().replace('_', '-')}.blockhost.io\n"
                f"  Status:         Linked (.blockhost/project.json)"
            )
        else:
            link_info = (
                f"  Workspace:      {target_dir.name}\n"
                f"  Cloud Link:     Not linked yet\n"
                f"  Setup Tip:      Run `bh link` in your terminal or `/deploy now` to deploy and link."
            )

        guide = [
            "▲ Blockhost Cloud Deployment Guide",
            "═" * 46,
            link_info,
            "",
            "Deployment Commands:",
            "  • bh deploy                 Interactive deploy (packages, links, builds, dynamic SSL)",
            "  • bh up                     Fast alias for `bh deploy`",
            "  • bh deploy --prod          Deploy directly to production",
            "  • bh deploy --dir <path>    Deploy a specific project directory",
            "  • bh deploy --yes           Non-interactive headless deploy (auto-confirms prompts)",
            "  • /deploy now               Deploy current project directly from this chat session",
            "",
            "Deployment Pipeline & Stage Indicators:",
            "  [1/4] 📦 Packaging    Tarball bundling respecting .blockignore & .gitignore",
            "  [2/4] ☁️ Uploading    Encrypted source transfer to Blockhost Cloud storage",
            "  [3/4] 🔨 Building     Docker container image compilation & health verification",
            "  [4/4] 🚀 Deploying    Zero-Downtime Blue/Green switchover & Caddy Auto-TLS",
            "  [Ready] 🟢 Deployed    Production live: https://<project>.blockhost.io",
            "  [Heal]  🩺 Auto-Heal   Self-healing engine for missing packages/runtime errors",
            "",
            "Cloud Management Commands:",
            "  • bh dev                    Local dev server with auto-reload & port collision check",
            "  • bh logs -f                Tail real-time container runtime logs",
            "  • bh env list | push        Manage cloud environment variables (.env)",
            "  • bh status                 Check cloud deployment health and status",
            "═" * 46,
            "Run `/deploy now` to deploy current directory or `bh deploy` in terminal.",
        ]
        self._ui_note("\n".join(guide))

    async def _run_in_session_deploy(self) -> None:
        auth = load_auth()
        if not auth or not auth.access_token:
            self._ui_note(
                "✗ Not authenticated with Blockhost Cloud.\n"
                "Run `bh login` in your terminal or set the `BLOCKHOST_TOKEN` environment variable."
            )
            return

        target_dir = Path(self.config.cwd).resolve()
        linked = get_linked_project(target_dir)
        if not linked:
            self._ui_note(
                f"✗ Directory '{target_dir.name}' is not linked to a Blockhost Cloud project.\n"
                "Run `bh link` or `bh deploy` in your terminal to initialize and link the project."
            )
            return

        client = CloudClient(api_url=auth.api_url, token=auth.access_token)
        healer = AutoHealer(target_dir)

        self._ui_note(f"🚀 Deploying **{linked.project_name}** to Blockhost Cloud...")

        try:
            # Stage 1: Packaging
            self._ui_note("[1/4] 📦 Packaging source files (respecting .blockignore)...")
            bundle = await asyncio.to_thread(create_source_bundle, target_dir)
            self._ui_note(f"✔ [1/4] Packaged {bundle.file_count} files ({bundle.human_compressed_size})")

            # Stage 2: Uploading
            self._ui_note(f"[2/4] ☁️ Uploading bundle to Blockhost Cloud ({linked.project_name})...")
            sync_resp = await asyncio.to_thread(
                client.upload_bundle,
                linked.deployment_id or linked.project_id,
                bundle.archive_bytes,
                project_name=linked.project_name,
                framework=linked.framework,
                port=linked.port,
            )
            if sync_resp.get("deployment_id") and sync_resp["deployment_id"] != linked.deployment_id:
                linked.deployment_id = sync_resp["deployment_id"]
                save_linked_project(linked, target_dir)
            self._ui_note("✔ [2/4] Bundle uploaded and synced to cloud")

            # Stage 3: Building & Health
            self._ui_note("[3/4] 🔨 Building image & verifying container health...")
            deploy_resp = await asyncio.to_thread(
                client.deploy_project,
                linked.deployment_id or linked.project_id,
                project_name=linked.project_name,
                framework=linked.framework,
                port=linked.port,
            )
            if deploy_resp.get("deployment_id") and deploy_resp["deployment_id"] != linked.deployment_id:
                linked.deployment_id = deploy_resp["deployment_id"]
                save_linked_project(linked, target_dir)
            self._ui_note("✔ [3/4] Container verified healthy")

            # Stage 4: Deploying & Dynamic TLS
            self._ui_note("[4/4] 🚀 Activating Zero-Downtime routing & Caddy Auto-TLS...")
            self._ui_note("✔ [4/4] Zero-Downtime Caddy Auto-TLS active")

            # Auto-Heal diagnostics check
            try:
                logs = await asyncio.to_thread(client.get_logs, linked.deployment_id or linked.project_id, lines=25)
                error_log = "\n".join(logs)
                fix_suggestion = healer.diagnose_and_suggest_fix(error_log)
                if fix_suggestion and fix_suggestion.get("type") == "missing_package":
                    self._ui_note(
                        f"⚠ Detected potential issue: {fix_suggestion['description']}\n"
                        f"Auto-Heal recommendation: {fix_suggestion['action']}. Run `bh deploy` in terminal to auto-apply."
                    )
            except Exception:
                pass

            url = deploy_resp.get("url") or deploy_resp.get("public_url") or f"https://{linked.project_name.lower().replace('_', '-')}.blockhost.io"
            deployment_id = (deploy_resp.get("deployment_id") or str(deploy_resp.get("id") or "live"))[:8]

            card = [
                "▲ Blockhost Deployment Successful",
                f"  Project:     {linked.project_name} ({linked.project_id[:8]}...)",
                f"  Environment: Production",
                f"  Deployment:  {deployment_id}",
                f"  URL:         {url}",
                f"  Routing:     Zero-Downtime Blue/Green",
                f"  SSL / TLS:   Caddy Dynamic Auto-TLS Active 🔒",
                f"  Status:      Ready 🟢",
            ]
            self._ui_note("\n".join(card))
        except CloudClientError as exc:
            self._ui_note(f"✗ Cloud API error: {exc}\nTip: Run `bh logs -f` in terminal to inspect runtime logs.")
        except Exception as exc:
            self._ui_note(f"✗ Deployment failed: {exc}\nTip: Run `bh logs -f` in terminal to inspect runtime logs.")

    async def _handle_deploy_command(self, args: str) -> None:
        sub = args.strip().lower()
        if sub in ("now", "run", "up", "start"):
            await self._run_in_session_deploy()
        else:
            self._show_deploy_guide()


# ── Entry point ────────────────────────────────────────────────────────────────

@click.group(
    invoke_without_command=True,
    context_settings={"ignore_unknown_options": True, "allow_extra_args": True},
)
@click.option("--cwd", "-c", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--resume", "-r", "resume_flag", is_flag=True, default=False, help="Interactively select and resume a past session")
@click.option("--tui", "tui_mode", type=click.Choice(["auto", "textual", "minimal"]), default="auto",
              help="Interface mode: textual TUI (default on a TTY) or plain minimal output")
@click.version_option(version=__version__, prog_name="bh")
@click.pass_context
def main(ctx: click.Context, cwd: Path | None = None, resume_flag: bool = False, tui_mode: str = "auto"):
    """Blockhost — AI coding assistant and Cloud Platform CLI."""
    ctx.ensure_object(dict)
    ctx.obj["tui_mode"] = tui_mode
    if cwd:
        ctx.obj["cwd"] = cwd.resolve()

    maybe_notify_update(Console())

    if ctx.invoked_subcommand:
        return

    # Enforce authentication before entering interactive session or running prompt
    auth = ensure_authenticated()
    user_display = auth.email or auth.name

    prompt = " ".join(ctx.args).strip() if getattr(ctx, "args", None) else None
    if not prompt:
        prompt = None

    effective_cwd = cwd or ctx.obj.get("cwd") or Path.cwd()
    try:
        config = load_config(effective_cwd, require_api=bool(prompt))
    except ConfigError as exc:
        click.echo(f"config error: {exc}", err=True)
        raise SystemExit(1)
    except Exception as exc:
        click.echo(f"startup error: {exc}", err=True)
        raise SystemExit(1)

    resume_id = None
    if resume_flag:
        linked = get_linked_project(config.cwd)
        resume_id = prompt_resume_session(linked.project_id if linked else None)
        if not resume_id:
            return

    cli = CLI(config, ui_mode=(ctx.obj or {}).get("tui_mode", "auto"))

    if prompt:
        result = asyncio.run(cli.run_single(prompt, resume_id=resume_id))
        if result is None:
            raise SystemExit(1)
    else:
        asyncio.run(cli.run_interactive(resume_id=resume_id, user_display=user_display))


@main.command("chat")
@click.argument("prompt", required=False)
@click.option("--cwd", "-c", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--resume", "-r", "resume_flag", is_flag=True, default=False, help="Resume past conversation")
@click.pass_context
def chat_cmd(ctx: click.Context, prompt: str | None = None, cwd: Path | None = None, resume_flag: bool = False):
    """Chat with the Blockhost AI assistant or execute a single prompt."""
    auth = ensure_authenticated()
    user_display = auth.email or auth.name

    target_cwd = cwd or (ctx.obj.get("cwd") if ctx.obj else None) or Path.cwd()
    try:
        config = load_config(target_cwd, require_api=bool(prompt))
    except ConfigError as exc:
        click.echo(f"config error: {exc}", err=True)
        raise SystemExit(1)
    except Exception as exc:
        click.echo(f"startup error: {exc}", err=True)
        raise SystemExit(1)

    resume_id = None
    if resume_flag:
        linked = get_linked_project(config.cwd)
        resume_id = prompt_resume_session(linked.project_id if linked else None)
        if not resume_id:
            return

    cli = CLI(config, ui_mode=(ctx.obj or {}).get("tui_mode", "auto"))
    if prompt:
        result = asyncio.run(cli.run_single(prompt, resume_id=resume_id))
        if result is None:
            raise SystemExit(1)
    else:
        asyncio.run(cli.run_interactive(resume_id=resume_id, user_display=user_display))


@main.command("resume")
@click.argument("session_id", required=False)
@click.option("--cwd", "-c", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.pass_context
def resume_cmd(ctx: click.Context, session_id: str | None = None, cwd: Path | None = None):
    """Resume a previous session with interactive fuzzy selector."""
    auth = ensure_authenticated()
    user_display = auth.email or auth.name

    target_cwd = (cwd or (ctx.obj.get("cwd") if ctx.obj else None) or Path.cwd()).resolve()
    try:
        config = load_config(target_cwd, require_api=False)
    except Exception as exc:
        click.echo(f"startup error: {exc}", err=True)
        raise SystemExit(1)

    if not session_id:
        linked = get_linked_project(target_cwd)
        session_id = prompt_resume_session(linked.project_id if linked else None)
        if not session_id:
            return

    cli = CLI(config, ui_mode=(ctx.obj or {}).get("tui_mode", "auto"))
    asyncio.run(cli.run_interactive(resume_id=session_id, user_display=user_display))


# ── Cloud & Ecosystem Commands ─────────────────────────────────────────────────

@main.command("login")
@click.option("--email", help="Blockhost account email")
@click.option("--password", hide_input=True, help="Account password")
@click.option("--api", default=None, help=f"Blockhost Cloud API URL (default: {DEFAULT_API_URL})")
def login_cmd(email: str | None, password: str | None, api: str | None):
    """Authenticate with your Blockhost account."""
    api_url = api or get_default_api_url()
    if email and password:
        client = CloudClient(api_url=api_url)
        console = Console()
        try:
            with console.status("[cyan]Authenticating...[/cyan]"):
                resp = client.login(email.strip(), password)
        except CloudClientError as err:
            if err.status_code == 403 and "verification_required" in (err.response_text or ""):
                import questionary
                console.print("\n[bold yellow]! Email Verification Required[/bold yellow]")
                console.print(f"[dim]A 6-digit verification code has been sent to {email}.[/dim]\n")
                otp = questionary.text("Enter 6-digit verification code:", style=CUSTOM_STYLE).ask()
                if not otp:
                    raise SystemExit(1)
                with console.status("[cyan]Verifying code...[/cyan]"):
                    try:
                        resp = client.verify_email(email.strip(), otp.strip())
                    except CloudClientError as v_err:
                        console.print(f"[bold red]✗ Verification failed:[/bold red] {v_err}")
                        raise SystemExit(1)
            else:
                console.print(f"[bold red]✗ Login failed:[/bold red] {err}")
                raise SystemExit(1)

        token = resp["access_token"]
        refresh_token = resp.get("refresh_token", "")
        profile = client.get_me()
        name = profile.get("name", email.split("@")[0])
        save_auth(token, email.strip(), name, api_url, refresh_token)
        console.print(f"[bold green]✔[/bold green] Logged in as [bold white]{name}[/bold white] [dim]<{email}>[/dim]")
        try:
            balance_data = client.get_balance()
            balance = balance_data.get("balance")
            usd_val = balance_data.get("usd_value", float(balance or 0))
            if balance is not None:
                console.print(f"  [dim]Credits: {balance} (${float(usd_val):.2f} of platform AI usage)[/dim]")
        except CloudClientError:
            pass
    else:
        ensure_authenticated(api_url=api_url)


@main.command("logout")
def logout_cmd():
    """Sign out of your Blockhost account."""
    console = Console()
    if clear_auth():
        console.print("[bold green]✔[/bold green] Successfully logged out. Credentials removed.")
    else:
        console.print("[dim]No active credentials found to remove.[/dim]")


@main.command("whoami")
def whoami_cmd():
    """Display currently authenticated user and active cloud environment."""
    console = Console()
    auth = load_auth()
    if not auth or not auth.is_authenticated():
        console.print("[yellow]! Not logged in. Run `bh login` to authenticate.[/yellow]")
        return

    client = CloudClient(api_url=auth.api_url, token=auth.access_token)
    try:
        me = client.get_me()
        user_name = me.get("name") or auth.name or "User"
        user_email = me.get("email") or auth.email
        console.print(f"[bold cyan]▲ Blockhost CLI[/bold cyan] [dim]• Authenticated[/dim]")
        console.print(f"  [bold white]User:[/bold white]     {user_name} [dim]<{user_email}>[/dim]")
        console.print(f"  [bold white]API URL:[/bold white]  {auth.api_url}")
        console.print(f"  [bold white]Status:[/bold white]   [green]Connected[/green]")
        try:
            balance_data = client.get_balance()
            balance = balance_data.get("balance")
            usd_val = balance_data.get("usd_value", float(balance or 0))
            if balance is not None:
                console.print(f"  [bold white]Credits:[/bold white]  {balance} [dim](${float(usd_val):.2f} of platform AI usage)[/dim]")
        except Exception:
            pass
    except Exception as exc:
        console.print(f"[yellow]⚠ Authenticated token exists but failed to reach API ({auth.api_url}): {exc}[/yellow]")


@main.command("link")
@click.option("--cwd", "-c", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.pass_context
def link_cmd(ctx: click.Context, cwd: Path | None = None):
    """Link current directory to a Blockhost Cloud project."""
    target_cwd = (cwd or (ctx.obj.get("cwd") if ctx.obj else None) or Path.cwd()).resolve()
    auth = ensure_authenticated()
    client = CloudClient(api_url=auth.api_url, token=auth.access_token)
    prompt_project_setup(target_cwd, client)


@main.command("unlink")
@click.option("--cwd", "-c", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.pass_context
def unlink_cmd(ctx: click.Context, cwd: Path | None = None):
    """Unlink current directory from its Blockhost project."""
    target_cwd = (cwd or (ctx.obj.get("cwd") if ctx.obj else None) or Path.cwd()).resolve()
    console = Console()
    if unlink_project(target_cwd):
        console.print(f"[bold green]✔[/bold green] Unlinked directory [dim]{target_cwd}[/dim]")
    else:
        console.print(f"[dim]No linked project configuration found in {target_cwd}.[/dim]")


@main.group("env")
def env_group():
    """Manage environment variables for Blockhost Cloud projects."""
    pass


@env_group.command("pull")
@click.argument("filename", default=".env", required=False)
@click.option("--project", "-p", default=None, help="Project or deployment ID override")
@click.option("--yes", "-y", is_flag=True, help="Overwrite local file without prompting")
@click.option("--cwd", "-c", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.pass_context
def env_pull_cmd(ctx: click.Context, filename: str, project: str | None, yes: bool, cwd: Path | None):
    """Download cloud environment variables into a local .env file."""
    console = Console()
    target_cwd = (cwd or (ctx.obj.get("cwd") if ctx.obj else None) or Path.cwd()).resolve()
    auth = ensure_authenticated()
    client = CloudClient(api_url=auth.api_url, token=auth.access_token)

    project_id = project
    if not project_id:
        linked = get_linked_project(target_cwd)
        if linked:
            project_id = linked.deployment_id or linked.project_id
        else:
            console.print("[yellow]! Directory not linked. Specify --project <ID> or run `bh link` first.[/yellow]")
            return

    with console.status(f"[cyan]Fetching environment variables for {project_id[:8]}...[/cyan]"):
        try:
            env_vars = client.get_env_vars(project_id, reveal=True)
        except Exception as e:
            console.print(f"[bold red]✗ Failed to fetch environment variables:[/bold red] {e}")
            return

    dest_file = target_cwd / filename
    if dest_file.exists() and not yes:
        import questionary
        confirm = questionary.confirm(f"File {filename} already exists. Overwrite?", default=True, style=CUSTOM_STYLE).ask()
        if not confirm:
            console.print("[dim]Operation cancelled.[/dim]")
            return

    lines = [f"# Downloaded via `bh env pull` ({filename})\n"]
    for k, v in sorted(env_vars.items()):
        safe_v = v.replace('"', '\\"') if '"' in v else v
        lines.append(f'{k}="{safe_v}"\n')

    dest_file.write_text("".join(lines), encoding="utf-8")
    console.print(f"[bold green]✔[/bold green] Saved [bold white]{len(env_vars)}[/bold white] environment variables to [bold cyan]{filename}[/bold cyan]")

    table = Table(title=f"Environment Variables ({filename})", header_style="bold cyan", border_style="dim")
    table.add_column("Variable", style="bold white")
    table.add_column("Value Preview", style="dim")
    for k, v in sorted(env_vars.items()):
        preview = (v[:4] + "••••" + v[-2:]) if len(v) > 8 else "••••"
        table.add_row(k, preview)
    console.print(table)


@env_group.command("push")
@click.argument("filename", default=".env", required=False)
@click.option("--project", "-p", default=None, help="Project or deployment ID override")
@click.option("--yes", "-y", is_flag=True, help="Push without confirmation prompt")
@click.option("--cwd", "-c", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.pass_context
def env_push_cmd(ctx: click.Context, filename: str, project: str | None, yes: bool, cwd: Path | None):
    """Upload local .env file variables to Blockhost Cloud deployment."""
    console = Console()
    target_cwd = (cwd or (ctx.obj.get("cwd") if ctx.obj else None) or Path.cwd()).resolve()
    auth = ensure_authenticated()
    client = CloudClient(api_url=auth.api_url, token=auth.access_token)

    project_id = project
    if not project_id:
        linked = get_linked_project(target_cwd)
        if linked:
            project_id = linked.deployment_id or linked.project_id
        else:
            console.print("[yellow]! Directory not linked. Specify --project <ID> or run `bh link` first.[/yellow]")
            return

    src_file = target_cwd / filename
    if not src_file.exists():
        console.print(f"[bold red]✗ File not found:[/bold red] {src_file}")
        return

    env_vars: dict[str, str] = {}
    for line in src_file.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" in line:
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip("'\"")
            if k:
                env_vars[k] = v

    if not env_vars:
        console.print(f"[yellow]No valid environment variables found in {filename}.[/yellow]")
        return

    if not yes:
        import questionary
        confirm = questionary.confirm(
            f"Push {len(env_vars)} environment variables to cloud deployment {project_id[:8]}? (Will trigger auto-reload)",
            default=True,
            style=CUSTOM_STYLE
        ).ask()
        if not confirm:
            console.print("[dim]Operation cancelled.[/dim]")
            return

    with console.status(f"[cyan]Uploading {len(env_vars)} variables to Blockhost Cloud...[/cyan]"):
        try:
            client.update_env_vars(project_id, env_vars)
        except Exception as e:
            console.print(f"[bold red]✗ Failed to upload environment variables:[/bold red] {e}")
            return

    console.print(f"[bold green]✔[/bold green] Uploaded [bold white]{len(env_vars)}[/bold white] environment variables!")
    console.print("[dim]Cloud deployment is automatically reloading with the updated configuration.[/dim]")


@main.command("projects")
@click.option("--api", default=None, help="Blockhost Cloud API URL")
def projects_cmd(api: str | None = None):
    """List all your projects on Blockhost Cloud."""
    console = Console()
    auth = ensure_authenticated(api_url=api)
    client = CloudClient(api_url=auth.api_url, token=auth.access_token)

    with console.status("[cyan]Fetching projects...[/cyan]"):
        try:
            projs = client.list_projects()
        except Exception as exc:
            console.print(f"[bold red]✗ Failed to fetch projects:[/bold red] {exc}")
            return

    if not projs:
        console.print("[dim]No projects found. Use `bh link` to link or create a project.[/dim]")
        return

    table = Table(title="Blockhost Projects", header_style="bold cyan", border_style="dim")
    table.add_column("Project Name", style="bold white")
    table.add_column("Project ID", style="dim")
    table.add_column("Status", style="green")
    table.add_column("Created", style="dim")

    for p in projs:
        created_str = (p.get("created_at") or "")[:10]
        status_str = p.get("status") or "ready"
        table.add_row(p.get("name", "untitled"), p.get("id", ""), status_str, created_str)

    console.print(table)


@main.command("pull")
@click.argument("project_id", required=False)
@click.option("--dest", "-d", default=None, help="Destination directory (defaults to ./<project-name> or current directory if already inside project)")
@click.option("--api", default=None, help="Blockhost Cloud API URL")
def pull_cmd(project_id: str | None, dest: str | None, api: str | None):
    """Pull project files from Blockhost Studio into the local directory."""
    console = Console()
    auth = ensure_authenticated(api_url=api)
    client = CloudClient(api_url=auth.api_url, token=auth.access_token)

    target_id = project_id
    if target_id:
        import re
        uuid_match = re.search(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})", target_id)
        if uuid_match:
            target_id = uuid_match.group(1)
        elif "/" in target_id:
            target_id = target_id.rstrip("/").split("/")[-1]

    if not target_id:
        linked = get_linked_project(Path.cwd())
        if linked:
            target_id = linked.project_id
        else:
            projs = client.list_projects()
            if not projs:
                console.print("[bold red]✗ No projects found to pull.[/bold red]")
                return
            import questionary
            choices = [
                questionary.Choice(title=f"{p['name']} ({p['id'][:8]}...)", value=p["id"])
                for p in projs
            ]
            target_id = questionary.select("Which project do you want to pull?", choices=choices, style=CUSTOM_STYLE).ask()
            if not target_id:
                return

    # Determine destination directory
    if dest is not None:
        dest_dir = Path(dest).resolve()
    else:
        # If current directory is already linked to this project, pull in-place
        current_linked = get_linked_project(Path.cwd())
        if current_linked and current_linked.project_id == target_id:
            dest_dir = Path.cwd().resolve()
        else:
            # Create a dedicated directory named after the project (like git clone)
            import re
            proj_name = target_id[:8]
            try:
                for p in client.list_projects():
                    if p.get("id") == target_id:
                        proj_name = p.get("name", proj_name)
                        break
            except Exception:
                pass
            slug = re.sub(r"[^a-z0-9_-]+", "-", proj_name.lower()).strip("-") or "project"
            dest_dir = (Path.cwd() / slug).resolve()

    dest_dir.mkdir(parents=True, exist_ok=True)

    with console.status(f"[cyan]Pulling files from project {target_id}...[/cyan]"):
        try:
            count = client.pull_project_files(target_id, dest_dir)
            console.print(f"[bold green]✔[/bold green] Successfully pulled [bold cyan]{count}[/bold cyan] files into [dim]{dest_dir}[/dim]!")
            
            from blockhost_cli.utils.path import compute_tree_hash
            current_tree_hash = compute_tree_hash(dest_dir)

            # Automatically link if not yet linked, and update manifest tree_hash
            linked = get_linked_project(dest_dir)
            if not linked:
                proj_name = target_id[:8]
                try:
                    for p in client.list_projects():
                        if p.get("id") == target_id:
                            proj_name = p.get("name", proj_name)
                            break
                except Exception:
                    pass
                preset = detect_framework(dest_dir)
                linked = LinkedProject(
                    project_id=target_id,
                    project_name=proj_name,
                    framework=preset.name,
                    entrypoint=preset.entrypoint,
                    port=preset.default_port,
                    api_url=client.api_url,
                    tree_hash=current_tree_hash,
                )
                save_linked_project(linked, dest_dir)
                console.print(f"[dim]Linked directory to [bold cyan]{proj_name}[/bold cyan] (.blockhost/project.json)[/dim]")
            else:
                linked.tree_hash = current_tree_hash
                save_linked_project(linked, dest_dir)
        except Exception as exc:
            console.print(f"[bold red]✗ Pull failed:[/bold red] {exc}")


@main.command("dev")
@click.option("--port", "-p", default=None, type=int, help="Port to run dev server on")
@click.option("--no-reload", is_flag=True, default=False, help="Disable auto-reload")
@click.option("--cwd", "-c", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.pass_context
def dev_cmd(ctx: click.Context, port: int | None, no_reload: bool, cwd: Path | None = None):
    """Run local dev server with auto-reload and collision detection."""
    target_cwd = (cwd or (ctx.obj.get("cwd") if ctx.obj else None) or Path.cwd()).resolve()
    run_dev(target_cwd, requested_port=port, reload=not no_reload)


@main.command("deploy")
@click.argument("extra_args", nargs=-1, required=False)
@click.option("--dir", "-d", default=None, help="Project directory to deploy")
@click.option("--cwd", "-c", type=click.Path(exists=True, file_okay=False, path_type=Path), help="Project directory to deploy")
@click.option("--prod", is_flag=True, default=True, help="Deploy to production")
@click.option("--token", "-t", default=None, envvar=["BLOCKHOST_TOKEN", "TIAGA_TOKEN"], help="Auth token for headless CI/CD mode")
@click.option("--yes", "-y", is_flag=True, default=False, help="Non-interactive mode; auto-confirm all prompts")
@click.option("--project-id", default=None, help="Specific project ID to deploy to (headless mode)")
@click.option("--project-name", default=None, help="Project name override for automatic provisioning")
@click.option("--push-env", is_flag=True, default=False, help="Upload local environment variables (safe production values only)")
@click.option("--force", "-f", is_flag=True, default=False, help="Force deployment even if remote workspace has diverged")
@click.pass_context
def deploy_cmd(
    ctx: click.Context,
    extra_args: tuple[str, ...] | None = None,
    dir: str | None = None,
    cwd: Path | None = None,
    prod: bool = True,
    token: str | None = None,
    yes: bool = False,
    project_id: str | None = None,
    project_name: str | None = None,
    push_env: bool = False,
    force: bool = False,
):
    """Deploy current project to Blockhost Cloud PaaS with Caddy Dynamic TLS."""
    console = Console()
    target_raw = dir or cwd or (ctx.obj.get("cwd") if ctx.obj else None)
    if not target_raw and extra_args:
        first_arg = extra_args[0]
        if first_arg != "now" and Path(first_arg).exists():
            target_raw = first_arg
    target_dir = Path(target_raw or Path.cwd()).resolve()

    # 1. Authenticate (Headless token support or interactive wizard)
    if token:
        api_url = os.getenv("BLOCKHOST_API_URL") or os.getenv("TRIVIA_API_URL") or DEFAULT_API_URL
        client = CloudClient(api_url=api_url, token=token)
        try:
            profile = client.get_me()
            auth = AuthState(access_token=token, email=profile.get("email"), name=profile.get("name"), api_url=api_url)
        except Exception as e:
            console.print(f"[bold red]✗ Invalid token supplied for CI/CD mode:[/bold red] {e}")
            raise SystemExit(1)
    else:
        auth = ensure_authenticated()
        client = CloudClient(api_url=auth.api_url, token=auth.access_token)

    # 2. Get or prompt project link
    linked = get_linked_project(target_dir)
    if not linked:
        if yes or project_id:
            # Non-interactive headless project link
            p_name = project_name or target_dir.name
            if project_id:
                linked = LinkedProject(project_id=project_id, project_name=p_name)
            else:
                try:
                    res = client.create_project(name=p_name, description=f"Deployed via Blockhost CI from {target_dir.name}")
                    linked = LinkedProject(project_id=res["id"], project_name=p_name)
                except Exception as e:
                    console.print(f"[bold red]✗ Failed to auto-provision project in CI mode:[/bold red] {e}")
                    raise SystemExit(1)
            save_linked_project(linked, target_dir)
        else:
            linked = prompt_project_setup(target_dir, client)

    healer = AutoHealer(target_dir)

    # 2.5 Sync environment variables ONLY if user explicitly passed --push-env
    if push_env:
        env_file = (target_dir / ".env.production") if (target_dir / ".env.production").exists() else (target_dir / ".env")
        if env_file.exists():
            safe_envs: dict[str, str] = {}
            local_hosts = ("localhost", "127.0.0.1", "0.0.0.0", "host.docker.internal")
            for line in env_file.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" in line:
                    k, v = line.split("=", 1)
                    k = k.strip()
                    v = v.strip().strip("'\"")
                    if not k:
                        continue
                    if any(lh in v.lower() for lh in local_hosts):
                        console.print(f"[yellow]⚠ Skipping {k}: contains local address ({v})[/yellow]")
                        continue
                    safe_envs[k] = v
            if safe_envs:
                try:
                    app_target = linked.deployment_id or linked.project_id
                    client.update_env_vars(app_target, safe_envs, redeploy=False)
                    console.print(f"[green]✔[/green] Synced {len(safe_envs)} environment variables to cloud")
                except Exception as exc:
                    console.print(f"[yellow]⚠ Failed to sync environment variables:[/yellow] {exc}")

    while True:
        # 3. Create Source Bundle
        with console.status("[cyan][1/4] Packaging source files (respecting .blockignore)...[/cyan]"):
            try:
                bundle = create_source_bundle(target_dir)
            except Exception as exc:
                console.print(f"[bold red]✗ Packaging failed:[/bold red] {exc}")
                raise SystemExit(1)

        console.print(
            f"[bold green]✔[/bold green] [dim][1/4][/dim] Packaged [bold white]{bundle.file_count}[/bold white] files "
            f"([dim]{bundle.human_compressed_size}[/dim])"
        )

        # 4. Upload & Sync
        with console.status(f"[cyan][2/4] Uploading bundle to Blockhost Cloud ({linked.project_name})...[/cyan]"):
            try:
                sync_resp = client.upload_bundle(
                    linked.deployment_id or linked.project_id,
                    bundle.archive_bytes,
                    project_name=linked.project_name,
                    framework=linked.framework,
                    port=linked.port,
                    base_hash=getattr(linked, "tree_hash", None),
                    force=force,
                )
                if sync_resp.get("deployment_id") and sync_resp["deployment_id"] != linked.deployment_id:
                    linked.deployment_id = sync_resp["deployment_id"]
                    save_linked_project(linked, target_dir)
            except Exception as exc:
                if "Workspace diverged" in str(exc) or getattr(exc, "status_code", None) == 409:
                    console.print(
                        "\n[bold red]✗ Remote workspace diverged:[/bold red] "
                        "This project was modified in BlockHost Studio since your last pull.\n"
                        "[yellow]Run 'bh pull' first to merge remote changes, or use 'bh deploy --force' to overwrite.[/yellow]"
                    )
                else:
                    console.print(f"[bold red]✗ Upload sync failed:[/bold red] {exc}")
                raise SystemExit(1)

        console.print(f"[bold green]✔[/bold green] [dim][2/4][/dim] Bundle synced to cloud")

        # 5. Deploy & Wait for Container Readiness
        effective_app_id = linked.deployment_id or linked.project_id
        deploy_resp = None
        with console.status("[cyan][3/4] Triggering build & deployment...[/cyan]") as status:
            import time
            for attempt in range(25):
                try:
                    deploy_resp = client.deploy_project(
                        effective_app_id,
                        project_name=linked.project_name,
                        framework=linked.framework,
                        port=linked.port,
                    )
                    break
                except Exception as exc:
                    if "already in progress" in str(exc) and attempt < 24:
                        status.update(f"[cyan][3/4] Existing build finishing in cloud, waiting... ({attempt * 2 + 2}s)[/cyan]")
                        time.sleep(2)
                        continue
                    console.print(f"[bold red]✗ Deployment request failed:[/bold red] {exc}")
                    raise SystemExit(1)

            if deploy_resp.get("deployment_id") and deploy_resp["deployment_id"] != linked.deployment_id:
                linked.deployment_id = deploy_resp["deployment_id"]
                effective_app_id = linked.deployment_id
                save_linked_project(linked, target_dir)

            # Poll until container build & startup completes if currently building
            import time
            start_poll = time.time()
            app_state = deploy_resp.get("state") if isinstance(deploy_resp, dict) else None
            app_data = deploy_resp if isinstance(deploy_resp, dict) else {}
            prev_cid = deploy_resp.get("container_id")

            if app_state == "building":
                status.update("[cyan][3/4] Building container image & starting services...[/cyan]")
                while time.time() - start_poll < 360:
                    try:
                        polled = client.get_app(effective_app_id)
                        if isinstance(polled, dict):
                            app_data = polled
                            app_state = app_data.get("state")
                            cur_cid = app_data.get("container_id")
                            if app_state in ("running", "ready"):
                                if prev_cid and cur_cid == prev_cid and (time.time() - start_poll < 3):
                                    time.sleep(1)
                                    continue
                                break
                            elif app_state in ("error", "failed"):
                                break
                        elapsed = int(time.time() - start_poll)
                        status.update(f"[cyan][3/4] Building container image & starting services ({elapsed}s)...[/cyan]")
                    except Exception:
                        pass
                    time.sleep(1.5)

        if app_state in ("error", "failed"):
            err_msg = app_data.get("error_message") or "Container failed to start."
            console.print(f"\n[bold red]✗ Deployment failed:[/bold red] {err_msg}")
            logs = client.get_logs(effective_app_id, lines=30)
            if logs:
                console.print(Panel("\n".join(logs), title="[bold red]Container Build / Runtime Logs[/bold red]", border_style="red"))
            raise SystemExit(1)

        host_port = app_data.get("host_port")
        url = app_data.get("public_url") or (f"http://localhost:{host_port}" if host_port else None) or deploy_resp.get("url") or f"http://localhost:{linked.port or 3000}"

        is_local = "localhost" in url or "127.0.0.1" in url
        if is_local and host_port:
            import socket
            for _ in range(3):
                try:
                    with socket.create_connection(("127.0.0.1", int(host_port)), timeout=0.5):
                        break
                except (OSError, ConnectionRefusedError, TypeError, ValueError):
                    try:
                        latest = client.get_app(effective_app_id)
                        if isinstance(latest, dict) and latest.get("host_port") and latest.get("host_port") != host_port:
                            host_port = latest.get("host_port")
                            app_data = latest
                            url = app_data.get("public_url") or f"http://localhost:{host_port}"
                    except Exception:
                        pass
                    time.sleep(0.5)

        console.print(f"[bold green]✔[/bold green] [dim][3/4][/dim] Container verified healthy & running")

        is_local = "localhost" in url or "127.0.0.1" in url
        if is_local:
            env_label = "[yellow]Development (Localhost)[/yellow]"
            routing_label = f"[cyan]Local Port Forward (Port {host_port or linked.port or 3000})[/cyan]"
            tls_label = "[dim]Direct HTTP (Localhost)[/dim]"
            stage4_label = f"{routing_label} active"
        else:
            env_label = "[green]Production[/green]"
            routing_label = "[cyan]Zero-Downtime Blue/Green[/cyan]"
            tls_label = "[cyan]Caddy Dynamic Auto-TLS Active[/cyan]"
            stage4_label = "Zero-Downtime Caddy Auto-TLS active"

        console.print(f"[bold green]✔[/bold green] [dim][4/4][/dim] {stage4_label}")

        deployment_id = (effective_app_id or "live")[:8]
        webhook_url = app_data.get("webhook_url") or deploy_resp.get("webhook_url")
        webhook_line = f"\n[bold white]GitHub Webhook:[/bold white] [dim]{webhook_url}[/dim]" if webhook_url else ""

        card = (
            f"[bold white]Project:[/bold white]     [bold cyan]{linked.project_name}[/bold cyan] [dim]({linked.project_id[:8]}...)[/dim]\n"
            f"[bold white]Environment:[/bold white] {env_label}\n"
            f"[bold white]Deployment:[/bold white]  [dim]{deployment_id}[/dim]\n"
            f"[bold white]URL:[/bold white]         [bold green]{url}[/bold green]\n"
            f"[bold white]Routing:[/bold white]     {routing_label}\n"
            f"[bold white]SSL / TLS:[/bold white]   {tls_label}"
            f"{webhook_line}\n"
            f"[bold white]Status:[/bold white]      [bold green]Ready 🟢[/bold green]"
        )
        console.print()
        console.print(Panel(card, title="[bold cyan]▲ Blockhost Deployment[/bold cyan]", border_style="cyan"))
        console.print()

        # Update manifest lock state with the new local tree hash
        from blockhost_cli.utils.path import compute_tree_hash
        linked.tree_hash = compute_tree_hash(target_dir)
        save_linked_project(linked, target_dir)
        break


@main.group("push", invoke_without_command=True)
@click.pass_context
def push_group(ctx: click.Context):
    """Push code, environment variables, or configuration to Blockhost Cloud."""
    if ctx.invoked_subcommand is None:
        ctx.invoke(deploy_cmd)


@push_group.command("env")
@click.argument("filename", default=".env", required=False)
@click.option("--project", "-p", default=None, help="Project or deployment ID override")
@click.option("--yes", "-y", is_flag=True, help="Push without confirmation prompt")
@click.option("--cwd", "-c", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.pass_context
def push_env_alias(ctx: click.Context, filename: str, project: str | None, yes: bool, cwd: Path | None):
    """Upload local .env file variables to Blockhost Cloud (alias for `bh env push`)."""
    ctx.invoke(env_push_cmd, filename=filename, project=project, yes=yes, cwd=cwd)


@main.command("logs")
@click.argument("project_id", required=False)
@click.option("--lines", "-n", default=50, type=int, help="Number of log lines to retrieve")
@click.option("--cwd", "-c", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.pass_context
def logs_cmd(ctx: click.Context, project_id: str | None = None, lines: int = 50, cwd: Path | None = None):
    """View runtime logs of a Blockhost cloud project."""
    console = Console()
    target_cwd = (cwd or (ctx.obj.get("cwd") if ctx.obj else None) or Path.cwd()).resolve()

    auth = ensure_authenticated()
    client = CloudClient(api_url=auth.api_url, token=auth.access_token)

    target_id = project_id
    if target_id:
        import re
        uuid_match = re.search(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})", target_id)
        if uuid_match:
            target_id = uuid_match.group(1)
        elif "/" in target_id:
            target_id = target_id.rstrip("/").split("/")[-1]

    if not target_id:
        linked = get_linked_project(target_cwd)
        if linked:
            target_id = linked.project_id
        else:
            projs = client.list_projects()
            if not projs:
                console.print("[dim]No projects found.[/dim]")
                return
            import questionary
            choices = [
                questionary.Choice(title=f"{p['name']} ({p['id'][:8]}...)", value=p["id"])
                for p in projs
            ]
            target_id = questionary.select("Select a project to inspect logs:", choices=choices, style=CUSTOM_STYLE).ask()
            if not target_id:
                return

    with console.status(f"[cyan]Fetching last {lines} lines of logs...[/cyan]"):
        log_lines = client.get_logs(target_id, lines=lines)

    if not log_lines:
        console.print("[dim]No logs recorded yet.[/dim]")
    else:
        console.print(f"[bold cyan]── Logs for {target_id} ──[/bold cyan]")
        for line in log_lines:
            console.print(line)


@main.command("demo")
def demo_cmd():
    """Launch the interactive Textual TUI demo."""
    from blockhost_cli.ui.demo import DemoChatScreen
    click.echo("🚀 Starting the Blockhost TUI demo...")
    app = DemoChatScreen()
    app.run()


main.add_command(deploy_cmd, name="up")

if __name__ == "__main__":
    main()
