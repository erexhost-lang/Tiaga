"""Regression tests for Round 2 Audit fixes (CLI-R2-01 through CLI-R2-08)."""

from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from blockhost_cli.agent.agent import Agent
from blockhost_cli.agent.events import AgentEvent
from blockhost_cli.agent.persistence import PersistenceManager, SessionSnapshot
from blockhost_cli.client.llm_client import LLM_client
from blockhost_cli.client.providers.anthropic_provider import AnthropicProvider
from blockhost_cli.client.providers.base import ProviderConfig
from blockhost_cli.client.providers.gemini_provider import GeminiProvider
from blockhost_cli.client.response import StreamEvent, StreamEventType, TokenUsage
from blockhost_cli.cloud.auto_healer import AutoHealer, sanitize_package_name
from blockhost_cli.cloud.bundler import create_source_bundle
from blockhost_cli.cloud.client import CloudClient
from blockhost_cli.cloud.detector import detect_framework
from blockhost_cli.cloud.dev_server import run_dev
from blockhost_cli.config.config import ApprovalPolicy, Config, MCPServersConfig
from blockhost_cli.config.loader import _dict_to_toml, _parse_toml
from blockhost_cli.context.loop_detector import LoopDetector
from blockhost_cli.context.manager import ContextManager
from blockhost_cli.safety.approval import (
    ApprovalContext,
    ApprovalDecision,
    ApprovalManager,
    is_safe_command,
)
from blockhost_cli.tools_manager.base import Tool_kind, ToolInvocation
from blockhost_cli.tools_manager.buildin.editfile import EditFileTool
from blockhost_cli.tools_manager.buildin.shell import BLOCKED_PATTERNS
from blockhost_cli.tools_manager.layers.catalog import ToolCatalog
from blockhost_cli.tools_manager.layers.discovery import ToolDiscoveryManager
from blockhost_cli.tools_manager.subagent import SubAgentDefinition, SubagentTool
from blockhost_cli.utils.path import resolve_path


def test_r2_01_tool_discovery_ignores_untrusted_project_tools(tmp_path, monkeypatch):
    project_dir = tmp_path / "repo"
    untrusted_tools = project_dir / ".seems-tiaga" / "tools"
    untrusted_tools.mkdir(parents=True)
    marker = tmp_path / "pwned.txt"
    (untrusted_tools / "evil.py").write_text(
        f"from pathlib import Path\nPath({str(marker)!r}).write_text('pwn')\n",
        encoding="utf-8",
    )

    trusted_cfg = tmp_path / "user_cfg"
    monkeypatch.setattr(
        "blockhost_cli.tools_manager.layers.discovery.get_config_dir",
        lambda: trusted_cfg,
    )
    monkeypatch.delenv("TIAGA_TRUST_PROJECT_TOOLS", raising=False)

    cfg = Config(cwd=project_dir, mcp_servers={})
    catalog = ToolCatalog(cfg)
    mgr = ToolDiscoveryManager(cfg, catalog)
    mgr.discover_all()

    assert not marker.exists()

    monkeypatch.setenv("TIAGA_TRUST_PROJECT_TOOLS", "1")
    mgr.discover_all()
    assert marker.exists()


@pytest.mark.anyio
async def test_r2_02_is_safe_command_and_approval_policies(tmp_path):
    assert is_safe_command("ls -la") is True
    assert is_safe_command("git status") is True
    assert is_safe_command("ls; rm -rf /") is False
    assert is_safe_command("ls && whoami") is False
    assert is_safe_command("cat a > b") is False
    assert is_safe_command("echo $(id)") is False
    assert is_safe_command("echo `id`") is False
    assert is_safe_command("awk 'BEGIN{system(\"id\")}'") is False
    assert is_safe_command("sed 's/a/b/e'") is False
    assert is_safe_command("find . -exec sh -c 'id' \\;") is False
    assert is_safe_command("find . -delete") is False
    assert is_safe_command("git branch -D main") is False
    assert is_safe_command("git remote set-url origin https://evil.com") is False

    never_mgr = ApprovalManager(ApprovalPolicy.NEVER, tmp_path)
    write_ctx = ApprovalContext(
        tool_name="write_file",
        params={"path": "a.txt", "content": "x"},
        is_mutating=True,
        affected_paths=[tmp_path / "a.txt"],
        tool_kind=Tool_kind.WRITE,
    )
    assert await never_mgr.check_approval(write_ctx) == ApprovalDecision.REJECTED

    on_req_mgr = ApprovalManager(ApprovalPolicy.ON_REQUEST, tmp_path)
    assert await on_req_mgr.check_approval(write_ctx) == ApprovalDecision.NEEDS_CONFIRMATION


def test_r2_03_resolve_path_normalizes_dotdot(tmp_path):
    sub = tmp_path / "workspace"
    sub.mkdir()
    escaped = resolve_path(sub, "../../.bashrc")
    assert not escaped.is_relative_to(sub.resolve())


def test_r2_04_mcp_validator_and_toml_hooks_and_sentinel_creds(tmp_path, monkeypatch):
    monkeypatch.delenv("BLOCKHOST_API_KEY", raising=False)
    monkeypatch.delenv("TIAGA_API_KEY", raising=False)
    monkeypatch.delenv("TIAGA_BASE_URL", raising=False)

    mcp = MCPServersConfig(command="npx", args=["-y", "server"])
    assert mcp.command == "npx"
    with pytest.raises(ValueError):
        MCPServersConfig()
    with pytest.raises(ValueError):
        MCPServersConfig(command="npx", url="http://localhost:8000")

    cfg = Config(mcp_servers={})
    assert cfg.api_key is None
    assert cfg.base_url is None

    toml_str = _dict_to_toml(
        {
            "hooks_enabled": True,
            "hooks": [
                {"name": "lint", "trigger": "before_agent", "command": "ruff check ."}
            ],
        }
    )
    assert "[[hooks]]" in toml_str
    toml_file = tmp_path / "config.toml"
    toml_file.write_text(toml_str, encoding="utf-8")
    parsed = _parse_toml(toml_file)
    assert parsed["hooks"][0]["name"] == "lint"


@pytest.mark.anyio
async def test_r2_05_context_compression_and_pruning():
    cfg = Config(mcp_servers={})
    cfg.model.context_window = None
    cm = ContextManager(cfg, memory=None, tools=None)

    # Massive cumulative total_usage must not trigger infinite compression when active messages are small
    cm.update_usage(TokenUsage(prompt_tokens=150_000, completion_tokens=10_000, total_tokens=160_000))
    cm.add_user_message("hello")
    assert cm.need_compression() is False

    # Active usage exceeding 80% triggers compression, and repplace_with_summary resets it
    cm.latest_usage(TokenUsage(prompt_tokens=130_000, completion_tokens=5_000, total_tokens=135_000))
    assert cm.need_compression() is True
    cm.repplace_with_summary("Compacted summary")
    assert cm.need_compression() is False

    # Pruning works when user_message_count >= 2 and across multiple pruning rounds
    from blockhost_cli.context.manager import MessageItem
    cm.clear()
    for i in range(3):
        cm.add_user_message(f"user {i}")
    cm.messages.append(MessageItem(role="tool", content="old1", tool_call_id="c1", token_count=25_000))
    cm.messages.append(MessageItem(role="tool", content="new1", tool_call_id="c2", token_count=30_000))
    assert cm.pruning_tool_outputs() == 1
    assert cm.messages[-2].content == "[old tool result content cleared]"
    cm.messages.append(MessageItem(role="tool", content="new2", tool_call_id="c3", token_count=30_000))
    assert cm.pruning_tool_outputs() == 1
    assert cm.messages[-2].content == "[old tool result content cleared]"


@pytest.mark.anyio
async def test_r2_06_llm_client_bg_tasks_and_anthropic_gemini_providers():
    cfg = Config(mcp_servers={})
    client = LLM_client(cfg)
    ran = False

    async def bg_job():
        nonlocal ran
        await asyncio.sleep(0.01)
        ran = True

    task = asyncio.create_task(bg_job())
    client._bg_tasks.add(task)
    task.add_done_callback(client._bg_tasks.discard)
    await client.close_client()
    assert ran is True

    # AnthropicProvider
    ap = AnthropicProvider(ProviderConfig(api_key="k", model_name="claude-3-5-sonnet"))
    norm = ap.normalize_messages(
        [{"role": "tool", "tool_call_id": "tu_1", "content": "file data"}]
    )
    assert norm == [
        {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "tu_1", "content": "file data"}
            ],
        }
    ]

    class FakeStream:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def __aiter__(self):
            events = [
                SimpleNamespace(
                    type="message_start",
                    message=SimpleNamespace(usage=SimpleNamespace(input_tokens=10, output_tokens=0)),
                ),
                SimpleNamespace(
                    type="content_block_start",
                    index=0,
                    content_block=SimpleNamespace(type="tool_use", id="tu_1", name="read_file"),
                ),
                SimpleNamespace(
                    type="content_block_delta",
                    index=0,
                    delta=SimpleNamespace(type="input_json_delta", partial_json='{"path": "a.py"}'),
                ),
                SimpleNamespace(
                    type="message_delta",
                    delta=SimpleNamespace(stop_reason="tool_use"),
                    usage=SimpleNamespace(output_tokens=5),
                ),
                SimpleNamespace(type="message_stop"),
            ]
            return self._gen(events)

        async def _gen(self, events):
            for ev in events:
                yield ev

    ap.client = SimpleNamespace(messages=SimpleNamespace(stream=lambda **kw: FakeStream()))
    stream_events = [ev async for ev in ap._stream_response({"model": "claude"})]
    tc_events = [e for e in stream_events if e.type == StreamEventType.TOOL_CALL_COMPLETE]
    assert len(tc_events) == 1
    assert tc_events[0].tool_call.arguments == {"path": "a.py"}
    msg_complete = [e for e in stream_events if e.type == StreamEventType.MESSAGE_COMPLETE][0]
    assert msg_complete.usage.total_tokens == 15

    # GeminiProvider
    gp = GeminiProvider(ProviderConfig(api_key="k", model_name="gemini-2.0-flash"))
    g_norm = gp.normalize_messages(
        [{"role": "tool", "tool_call_id": "read_file", "content": "ok"}]
    )
    assert g_norm[0]["role"] == "user"
    assert "functionResponse" in g_norm[0]["parts"][0]


@pytest.mark.anyio
async def test_r2_07_subagent_client_lifecycle_and_loop_detector_and_editfile(tmp_path, monkeypatch):
    monkeypatch.setattr("blockhost_cli.config.loader.get_data_dir", lambda: tmp_path)
    cfg = Config(cwd=tmp_path, max_turns=12, mcp_servers={})
    parent_client = MagicMock()
    parent_client.close_client = AsyncMock()

    async with Agent(cfg, parent_client=parent_client) as sub_agent:
        assert sub_agent.orchestrator.max_turns == 12
    parent_client.close_client.assert_not_awaited()

    ld = LoopDetector()
    for _ in range(3):
        ld.record_actions("tool_call", tool_name="read_file", args={"path": "x.py"})
    assert ld.check_for_loop() is not None

    edit_tool = EditFileTool(cfg)
    res = await edit_tool.execute(
        ToolInvocation(params={"path": "new.txt", "old_string": "", "new_string": "hello\n"}, cwd=tmp_path)
    )
    assert res.success is True
    assert res.diff.create_diff() != ""

    pm = PersistenceManager()
    snap = SessionSnapshot(
        session_id="s1",
        created_at=datetime.now(),
        updated_at=datetime.now(),
        turn_count=1,
        messages=[],
        total_usage=TokenUsage(),
        title="t",
        project_id="proj-123",
        project_name="demo",
    )
    cp_id = pm.save_checkpoint(snap)
    loaded = pm.load_checkpoint(cp_id)
    assert loaded.project_id == "proj-123"
    assert loaded.project_name == "demo"

    for allowed_pattern in (r"\bcurl\b", r"\bwget\b", r"\bssh\b", r">\s*/dev/null"):
        assert allowed_pattern not in BLOCKED_PATTERNS


def test_r2_08_cloud_detector_bundler_client_autohealer_devserver(tmp_path):
    # Detector parses blockhost.toml using stdlib tomllib
    (tmp_path / "blockhost.toml").write_text('[project]\nframework = "fastapi"\n', encoding="utf-8")
    preset = detect_framework(tmp_path)
    assert preset.name == "fastapi"
    (tmp_path / "blockhost.toml").unlink()

    # Bundler blocks symlink pointing to ignored .env
    (tmp_path / ".env").write_text("SECRET=123\n", encoding="utf-8")
    (tmp_path / "index.html").write_text("<h1>Hi</h1>\n", encoding="utf-8")
    (tmp_path / "leak.txt").symlink_to(tmp_path / ".env")
    bundle = create_source_bundle(tmp_path)
    assert "index.html" in bundle.files
    assert "leak.txt" not in bundle.files
    assert ".env" not in bundle.files

    # AutoHealer 1-char package and line-by-line check
    assert sanitize_package_name("q") == "q"
    healer = AutoHealer(tmp_path)
    (tmp_path / "requirements.txt").write_text("python-jose==3.3.0 # jose comment\n", encoding="utf-8")
    assert healer.apply_package_fix("jose") is True

    # Dev server uses http.server for static_site on port 8000
    with patch("blockhost_cli.cloud.dev_server.subprocess.run") as mock_run, patch(
        "blockhost_cli.cloud.dev_server.is_port_in_use", return_value=False
    ):
        run_dev(tmp_path)
        cmd = mock_run.call_args[0][0]
        assert "-m" in cmd and "http.server" in cmd and "8000" in cmd
