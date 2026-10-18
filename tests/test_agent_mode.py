"""Agent mode (build/plan) switcher: safety gating, context directive, CLI
command, and Textual UI behaviour (transcript ordering + mode cycling)."""

import asyncio
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from blockhost_cli.config.config import AgentMode, ApprovalPolicy, Config  # noqa: E402
from blockhost_cli.context.manager import ContextManager  # noqa: E402
from blockhost_cli.context.prompts import get_plan_mode_directive  # noqa: E402
from blockhost_cli.main import CLI  # noqa: E402
from blockhost_cli.safety.approval import (  # noqa: E402
    ApprovalContext,
    ApprovalDecision,
    ApprovalManager,
)
from blockhost_cli.tools_manager.base import Tool_kind  # noqa: E402
from blockhost_cli.tools_manager.registry import create_default_registry  # noqa: E402


def _mutating_ctx(**overrides) -> ApprovalContext:
    defaults = dict(
        tool_name="shell",
        params={},
        is_mutating=True,
        affected_paths=[],
        command="npm install left-pad",
        is_dangerous=False,
        tool_kind=Tool_kind.SHELL,
    )
    defaults.update(overrides)
    return ApprovalContext(**defaults)


# ── ApprovalManager gating ─────────────────────────────────────────────────────

def test_default_mode_is_build(tmp_path):
    mgr = ApprovalManager(ApprovalPolicy.ON_REQUEST, tmp_path)
    assert mgr.mode == AgentMode.BUILD


def test_plan_mode_rejects_mutating_tools(tmp_path):
    mgr = ApprovalManager(ApprovalPolicy.ON_REQUEST, tmp_path, mode=AgentMode.PLAN)
    decision = asyncio.run(mgr.check_approval(_mutating_ctx()))
    assert decision == ApprovalDecision.REJECTED


def test_plan_mode_rejects_file_writes(tmp_path):
    outside = tmp_path / "evil.txt"
    mgr = ApprovalManager(ApprovalPolicy.AUTO, tmp_path, mode=AgentMode.PLAN)
    decision = asyncio.run(
        mgr.check_approval(
            _mutating_ctx(
                tool_name="write_file",
                command=None,
                affected_paths=[outside],
                tool_kind=Tool_kind.WRITE,
            )
        )
    )
    assert decision == ApprovalDecision.REJECTED


def test_plan_mode_allows_read_only_tools(tmp_path):
    mgr = ApprovalManager(ApprovalPolicy.ON_REQUEST, tmp_path, mode=AgentMode.PLAN)
    decision = asyncio.run(
        mgr.check_approval(
            _mutating_ctx(
                tool_name="grep",
                is_mutating=False,
                command=None,
                tool_kind=Tool_kind.READ,
            )
        )
    )
    assert decision == ApprovalDecision.APPROVED


def test_set_mode_switches_gating_live(tmp_path):
    mgr = ApprovalManager(ApprovalPolicy.AUTO, tmp_path)
    assert asyncio.run(mgr.check_approval(_mutating_ctx())) == ApprovalDecision.APPROVED
    mgr.set_mode(AgentMode.PLAN)
    assert asyncio.run(mgr.check_approval(_mutating_ctx())) == ApprovalDecision.REJECTED
    mgr.set_mode(AgentMode.BUILD)
    assert asyncio.run(mgr.check_approval(_mutating_ctx())) == ApprovalDecision.APPROVED


def test_build_mode_ignores_plan_gating(tmp_path):
    """YOLO + build still auto-approves dangerous commands as before."""
    mgr = ApprovalManager(ApprovalPolicy.YOLO, tmp_path)
    decision = asyncio.run(mgr.check_approval(_mutating_ctx(command="ls -la")))
    assert decision == ApprovalDecision.APPROVED


# ── Executor-level block (real registry + shell tool) ──────────────────────────

def _registry(tmp_path):
    config = Config(mcp_servers={})
    config.cwd = tmp_path
    return config, create_default_registry(config)


def test_plan_mode_blocks_shell_through_registry(tmp_path):
    config, registry = _registry(tmp_path)
    mgr = ApprovalManager(ApprovalPolicy.YOLO, tmp_path, mode=AgentMode.PLAN)
    result = asyncio.run(
        registry.invoke("shell", {"command": "echo blocked-by-plan"}, tmp_path, approval=mgr)
    )
    assert not result.success
    assert "plan mode" in (result.error or "")
    # nothing was executed
    assert result.output == ""


def test_build_mode_runs_shell_through_registry(tmp_path):
    config, registry = _registry(tmp_path)
    mgr = ApprovalManager(ApprovalPolicy.YOLO, tmp_path)
    result = asyncio.run(
        registry.invoke("shell", {"command": "echo hello-build"}, tmp_path, approval=mgr)
    )
    assert result.success
    assert "hello-build" in result.output


# ── Context directive ──────────────────────────────────────────────────────────

def _ctx_manager(tmp_path, mode: AgentMode) -> ContextManager:
    config = Config(mcp_servers={})
    config.cwd = tmp_path
    config.agent_mode = mode
    return ContextManager(config, memory=None, tools=None)


def test_plan_mode_injects_directive(tmp_path):
    cm = _ctx_manager(tmp_path, AgentMode.PLAN)
    cm.add_user_message("refactor the parser")
    messages = cm.get_messages()
    directives = [
        m for m in messages if m["role"] == "system" and "Plan Mode" in m.get("content", "")
    ]
    assert directives
    assert "READ-ONLY" in directives[0]["content"]


def test_build_mode_has_no_plan_directive(tmp_path):
    cm = _ctx_manager(tmp_path, AgentMode.BUILD)
    cm.add_user_message("refactor the parser")
    messages = cm.get_messages()
    assert not [
        m for m in messages if m["role"] == "system" and "Plan Mode" in m.get("content", "")
    ]


def test_plan_directive_is_stable():
    text = get_plan_mode_directive()
    assert "shift+tab" in text
    assert "read_file" in text


# ── CLI /mode command ──────────────────────────────────────────────────────────

def _bare_cli(tmp_path) -> CLI:
    cli = CLI.__new__(CLI)
    cli.config = Config(mcp_servers={})
    cli.config.cwd = tmp_path
    cli._tui_mode = False
    notes: list[str] = []
    cli.ui = types.SimpleNamespace(
        post_message=notes.append,
        set_model_info=lambda *a, **k: None,
        set_mode_info=lambda *a, **k: None,
    )
    cli.agent = None
    cli.persistence_manager = types.SimpleNamespace(save_session=lambda s: None)
    return cli


def test_cli_mode_command_switches(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "blockhost_cli.main.update_config", lambda values, cwd=None: Path("/dev/null")
    )
    cli = _bare_cli(tmp_path)
    should_continue = asyncio.run(cli.handle_command("/mode plan"))
    assert should_continue
    assert cli.config.agent_mode == AgentMode.PLAN
    should_continue = asyncio.run(cli.handle_command("/mode build"))
    assert cli.config.agent_mode == AgentMode.BUILD


def test_cli_mode_command_rejects_unknown(tmp_path):
    cli = _bare_cli(tmp_path)
    asyncio.run(cli.handle_command("/mode turbo"))
    assert cli.config.agent_mode == AgentMode.BUILD


def test_cli_mode_command_no_args_is_informational(tmp_path):
    cli = _bare_cli(tmp_path)
    should_continue = asyncio.run(cli.handle_command("/mode"))
    assert should_continue
    assert cli.config.agent_mode == AgentMode.BUILD


def test_set_agent_mode_returns_canonical_value(tmp_path):
    cli = _bare_cli(tmp_path)
    assert cli._set_agent_mode("PLAN") == "plan"
    assert cli.config.agent_mode == AgentMode.PLAN
    assert cli._set_agent_mode("nope") == "plan"  # unchanged on invalid input


# ── Textual UI ─────────────────────────────────────────────────────────────────

def _run_ui(scenario):
    async def _runner():
        from blockhost_cli.ui.app import BlockhostApp

        app = BlockhostApp(title="test", cwd="/tmp")
        async with app.run_test() as pilot:
            await scenario(app, pilot)

    asyncio.run(_runner())


def test_text_streams_below_tool_cards_after_interruption():
    """The headline bug: post-tool-call text must render BELOW the tool cards."""

    async def scenario(app, pilot):
        chat = app.chat
        await chat.start_assistant_block("Thinking…")
        pre_block = chat._current_assistant
        chat.stream_delta("Checking the failing tests first. ")
        await chat.add_tool_start("c1", "exec", "shell", {"command": "pytest -x"})
        tool1 = chat._tool_blocks["c1"]
        chat.finish_tool("c1", True, [], None)

        # Text after tool calls must stream into a block mounted BELOW the tool card
        chat.stream_delta("Tests pass now — here is the summary.")
        post_block1 = chat._current_assistant

        children = list(chat._scroll().children)
        assert children.index(pre_block) < children.index(tool1) < children.index(post_block1)

        # A second tool call must push subsequent text below it as well
        await chat.add_tool_start("c2", "read", "read_file", {"path": "x.py"})
        tool2 = chat._tool_blocks["c2"]
        chat.stream_delta("Done.")
        post_block2 = chat._current_assistant
        children = list(chat._scroll().children)
        assert (
            children.index(pre_block)
            < children.index(tool1)
            < children.index(post_block1)
            < children.index(tool2)
            < children.index(post_block2)
        )

    _run_ui(scenario)


def test_placeholder_block_moves_below_tools_and_cleans_up():
    """'Thinking…' placeholder set up before tools is cleaned up when tools start,
    and post-tool text appears cleanly below the tool card."""

    async def scenario(app, pilot):
        chat = app.chat
        await chat.start_assistant_block("Thinking…")
        placeholder = chat._current_assistant
        await chat.add_tool_start("c1", "write", "write_file", {"path": "a.txt"})
        tool1 = chat._tool_blocks["c1"]

        # Placeholder with no real text was cleanly removed when tool started
        assert placeholder not in chat._scroll().children

        chat.stream_delta("Created a.txt.")
        post_block = chat._current_assistant
        children = list(chat._scroll().children)
        assert children.index(tool1) < children.index(post_block)

        # turn end cleans up current assistant reference
        chat.end_assistant_block()
        assert chat._current_assistant is None

    _run_ui(scenario)


def test_stream_after_tools_without_text_keeps_placeholder_cleanup():
    async def scenario(app, pilot):
        chat = app.chat
        await chat.start_assistant_block("Thinking…")
        block = chat._current_assistant
        await chat.add_tool_start("c1", "exec", "shell", {"command": "ls"})
        # turn ends with tool output only → placeholder removed, no stray block
        chat.end_assistant_block()
        await pilot.pause()
        assert chat._current_assistant is None
        assert block not in chat._scroll().children
        assert block.parent is None

    _run_ui(scenario)


def test_shift_tab_cycles_mode_via_callback():
    async def scenario(app, pilot):
        chat = app.chat
        assert chat._mode == "build"
        calls: list[str] = []
        app._mode_callback = lambda mode: (calls.append(mode), "plan")[1]

        chat.action_cycle_mode()
        for _ in range(100):
            if chat._mode == "plan":
                break
            await pilot.pause(0.02)
        assert chat._mode == "plan"
        assert calls == ["plan"]

        app._mode_callback = lambda mode: (calls.append(mode), "build")[1]
        chat.action_cycle_mode()
        for _ in range(100):
            if chat._mode == "build":
                break
            await pilot.pause(0.02)
        assert chat._mode == "build"
        assert calls == ["plan", "build"]

    _run_ui(scenario)


def test_mode_callback_without_cli_shows_notice():
    async def scenario(app, pilot):
        chat = app.chat
        app._mode_callback = None
        chat.action_cycle_mode()
        await pilot.pause(0.05)
        # mode unchanged when no CLI is wired (e.g. demo mode)
        assert chat._mode == "build"

    _run_ui(scenario)


def test_set_mode_updates_header_and_status():
    async def scenario(app, pilot):
        from textual.widgets import Static

        chat = app.chat
        chat.set_mode("plan")
        assert chat._mode == "plan"
        header = chat.query_one("#header-mode", Static)
        assert "plan" in str(header.content)
        status_mode = chat.query_one("#status-mode", Static)
        assert "plan" in str(status_mode.content)

        chat.set_mode("build")
        assert "build" in str(header.content)

        chat.set_mode("garbage")  # normalised to build
        assert chat._mode == "build"

    _run_ui(scenario)


def test_cli_mode_command_toggle(tmp_path):
    cli = _bare_cli(tmp_path)
    cli.config.agent_mode = AgentMode.BUILD
    import asyncio
    asyncio.run(cli.handle_command("/mode toggle"))
    assert cli.config.agent_mode == AgentMode.PLAN
    asyncio.run(cli.handle_command("/mode toggle"))
    assert cli.config.agent_mode == AgentMode.BUILD


def test_set_mode_updates_input_placeholder_and_click_handler():
    async def scenario(app, pilot):
        from textual.widgets import Static
        from blockhost_cli.ui.widgets import ChatInput
        from textual import events

        chat = app.chat
        chat.set_mode("plan")
        inp = chat.query_one("#chat-input", ChatInput)
        assert "Planning mode" in str(inp.placeholder)

        chat.set_mode("build")
        assert "Ask anything" in str(inp.placeholder)

        calls: list[str] = []
        app._mode_callback = lambda mode: (calls.append(mode), "plan")[1]
        header = chat.query_one("#header-mode", Static)
        chat.on_click(events.Click(header, 0, 0, 0, 0, False, False, False, 1))
        for _ in range(50):
            if chat._mode == "plan":
                break
            await pilot.pause(0.02)
        assert chat._mode == "plan"
        assert "plan" in calls

    _run_ui(scenario)


def test_thinking_indicator_animates_and_streams_thoughts():
    """Verify live working/thinking spinner and reasoning delta stream."""
    async def scenario(app, pilot):
        chat = app.chat
        await chat.start_assistant_block("Thinking…")
        msg = chat._current_assistant
        assert msg is not None
        assert msg._is_thinking is True
        assert "Thinking" in str(msg.content)

        # Stream reasoning / thinking delta into the preview
        chat.stream_thinking_delta("parsing dependencies...")
        assert "parsing dependencies..." in msg._thought_text

        # Incoming response token stops thinking and transitions to response
        chat.stream_delta("Here is the plan.")
        assert msg._is_thinking is False
        assert "Here is the plan." in str(msg.content)
        assert msg._timer is None

    _run_ui(scenario)


def test_openai_provider_preserves_large_tool_outputs_for_llm():
    """Verify tool output is NOT truncated at 6k chars for the LLM; 50k chars preserved."""
    from blockhost_cli.client.providers.openai_provider import OpenAIProvider

    provider = OpenAIProvider.__new__(OpenAIProvider)
    # A realistic 50,000 char tool output (e.g. ~1,000 lines of code or test logs)
    content_50k = "def calculate_balance():\n    return 42\n" * 1250
    assert len(content_50k) > 40000

    msgs = [
        {"role": "user", "content": "analyze code"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "function": {"name": "read_file", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": content_50k},
    ]
    out = provider.normalize_messages(msgs)
    assert len(out) == 3
    # LLM receives the full 50k characters intact without truncation!
    assert out[-1]["content"] == content_50k
    assert "output truncated" not in out[-1]["content"]


def test_subagent_codebase_investigator_allowed_in_plan_mode(tmp_path):
    """Verify research subagents (codebase_investigator, code_reviewer) are allowed in plan mode."""
    cfg = Config()
    registry = create_default_registry(cfg)
    investigator = registry.get("subagent_codebase_investigator")
    reviewer = registry.get("subagent_code_reviewer")

    assert investigator is not None
    assert reviewer is not None

    # Both subagents are read-only: is_mutating MUST be False
    assert not investigator.is_mutating({})
    assert not reviewer.is_mutating({})

    # Approval manager in PLAN mode MUST approve them without blocking
    mgr = ApprovalManager(ApprovalPolicy.ON_REQUEST, tmp_path, mode=AgentMode.PLAN)
    ctx = ApprovalContext(
        tool_name="subagent_codebase_investigator",
        params={"goal": "evaluate cleanliness of codebase"},
        is_mutating=investigator.is_mutating({}),
        affected_paths=[],
        command=None,
        is_dangerous=False,
        tool_kind=investigator.tool_kind,
    )
    decision = asyncio.run(mgr.check_approval(ctx))
    assert decision == ApprovalDecision.APPROVED


def test_multiple_custom_models_preserved():
    """Verify adding another custom model preserves the previous ones."""
    from blockhost_cli.config.config import Config, CustomModelConfig

    cfg = Config()
    assert len(cfg.get_custom_models()) == 0

    # Add first custom model
    m1 = CustomModelConfig(name="openai/gpt-4o", api_key="sk-key1", base_url="https://api.openai.com/v1")
    cfg.upsert_custom_model(m1)
    models = cfg.get_custom_models()
    assert len(models) == 1
    assert models[0].name == "openai/gpt-4o"

    # Add second custom model (must NOT remove the first one!)
    m2 = CustomModelConfig(name="anthropic/claude-3.5-sonnet", api_key="sk-ant-key2", base_url="https://api.anthropic.com/v1")
    cfg.upsert_custom_model(m2)
    models = cfg.get_custom_models()
    assert len(models) == 2
    assert {m.name for m in models} == {"openai/gpt-4o", "anthropic/claude-3.5-sonnet"}

    # Find custom models
    found1 = cfg.find_custom_model("openai/gpt-4o")
    found2 = cfg.find_custom_model("anthropic/claude-3.5-sonnet")
    assert found1 is not None and found1.api_key == "sk-key1"
    assert found2 is not None and found2.api_key == "sk-ant-key2"

    # Add a third custom model
    m3 = CustomModelConfig(name="qwen/qwen-2.5-coder", api_key="", base_url="http://localhost:11434/v1")
    cfg.upsert_custom_model(m3)
    models = cfg.get_custom_models()
    assert len(models) == 3

    # Remove one custom model
    assert cfg.remove_custom_model("openai/gpt-4o")
    models_remaining = cfg.get_custom_models()
    assert len(models_remaining) == 2
    assert {m.name for m in models_remaining} == {"anthropic/claude-3.5-sonnet", "qwen/qwen-2.5-coder"}


def test_cli_slash_settings_custom_preserves_multiple():
    """Verify CLI /settings custom command preserves multiple models."""
    import asyncio
    from blockhost_cli.config.config import Config
    from blockhost_cli.main import CLI

    async def run():
        cli = CLI.__new__(CLI)
        cli.config = Config()
        cli._tui_mode = False
        notes = []
        cli._ui_note = lambda msg: notes.append(msg)
        cli._sync_live_config_refs = lambda: None

        # Add model 1
        await cli.handle_command("/settings custom sk-1 https://api.openai.com/v1 gpt-4o")
        assert len(cli.config.get_custom_models()) == 1

        # Add model 2 (must NOT remove model 1!)
        await cli.handle_command("/settings custom sk-2 https://api.anthropic.com/v1 claude-3-5-sonnet")
        custom_models = cli.config.get_custom_models()
        assert len(custom_models) == 2
        assert {m.name for m in custom_models} == {"gpt-4o", "claude-3-5-sonnet"}

        # Switch to model 1 via /model
        await cli.handle_command("/model gpt-4o")
        assert cli.config.model.name == "gpt-4o"
        assert cli.config.api_key_value == "sk-1"

        # Switch to model 2 via /model
        await cli.handle_command("/model claude-3-5-sonnet")
        assert cli.config.model.name == "claude-3-5-sonnet"
        assert cli.config.api_key_value == "sk-2"

        # Delete model 1
        await cli.handle_command("/settings remove-custom gpt-4o")
        remaining = cli.config.get_custom_models()
        assert len(remaining) == 1
        assert remaining[0].name == "claude-3-5-sonnet"

    asyncio.run(run())


def test_assistant_message_renders_markdown():
    """Verify AssistantMessage renders Markdown elements, lists, bold text, and code blocks."""
    from blockhost_cli.ui.widgets import AssistantMessage, AssistantMarkdown

    msg = AssistantMessage()
    markdown_text = """### 🛠️ Suggested Improvements
1. **Add a `README.md`**: Document what this repository does.
* **Input Validation**: Check that port is between 1024 and 65535.
**Verdict**: Looks good!

```python
def add(a: int, b: int) -> int:
    return a + b
```
"""
    msg.set_text(markdown_text)
    assert isinstance(msg.content, AssistantMarkdown)
    assert str(msg.content) == markdown_text
    assert msg.text == markdown_text

    # Test incremental token streaming
    streaming_msg = AssistantMessage()
    streaming_msg.append("## Title\n")
    assert isinstance(streaming_msg.content, AssistantMarkdown)
    streaming_msg.append("* Item 1\n")
    streaming_msg.append("* Item 2\n")
    assert "Item 2" in str(streaming_msg.content)
    assert streaming_msg.text == "## Title\n* Item 1\n* Item 2\n"


def test_approval_screen_mount_and_resolve():
    """Verify ApprovalScreen composes cleanly without TypeError and resolves approval actions."""
    import asyncio
    from blockhost_cli.ui.app import BlockhostApp

    async def run():
        app = BlockhostApp(title="Test", cwd=".")
        async with app.run_test() as pilot:
            task = asyncio.create_task(
                app.request_approval("foo.py", "+ print(42)", 1, 0, "add print")
            )
            await pilot.pause()
            screen = app.screen
            assert screen.__class__.__name__ == "ApprovalScreen"
            screen.action_allow()
            res = await task
            assert res == "allow"

    asyncio.run(run())


def test_always_allow_policy_transition():
    """Verify that picking always_allow switches ApprovalManager policy to AUTO."""
    from pathlib import Path
    from blockhost_cli.config.config import ApprovalPolicy
    from blockhost_cli.safety.approval import ApprovalManager
    from blockhost_cli.tools_manager.base import ToolConfirmation

    am = ApprovalManager(policy=ApprovalPolicy.ON_REQUEST, cwd=Path("."))
    am.confirmation_callback = lambda conf: "always_allow"

    conf = ToolConfirmation(
        tool_name="shell",
        params={"command": "npm install"},
        description="run npm install",
    )
    result = am.request_confirmation(conf)
    assert result is True
    assert am.policy == ApprovalPolicy.AUTO


