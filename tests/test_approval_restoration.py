"""Tests for tool approval callbacks, session resumption, and file write/edit permissions."""

import asyncio
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from blockhost_cli.agent.agent import Agent
from blockhost_cli.agent.persistence import SessionSnapshot
from blockhost_cli.agent.session import Session
from blockhost_cli.client.response import TokenUsage
from blockhost_cli.config.config import ApprovalPolicy, AgentMode, Config
from blockhost_cli.main import _restore_session_from_snapshot
from blockhost_cli.safety.approval import (
    ApprovalContext,
    ApprovalDecision,
    ApprovalManager,
)
from blockhost_cli.tools_manager.base import FileDiff, ToolConfirmation, ToolInvocation, Tool_kind
from blockhost_cli.tools_manager.buildin.editfile import EditFileTool
from blockhost_cli.tools_manager.buildin.writefile import WriteFileTool


@pytest.mark.anyio
async def test_swap_session_preserves_confirmation_callback(tmp_path):
    cfg = Config(cwd=tmp_path)
    callback = MagicMock(return_value=True)

    agent = Agent(cfg, confirmation_callback=callback)
    assert agent.session.approval_manager.confirmation_callback is callback

    # Simulate session restoration or swap
    new_sess = Session(config=cfg)
    await agent.swap_session(new_sess)

    assert agent.session.approval_manager.confirmation_callback is callback


@pytest.mark.anyio
async def test_restore_session_snapshot_preserves_confirmation_callback(tmp_path):
    cfg = Config(cwd=tmp_path)
    callback = MagicMock(return_value=True)

    agent = Agent(cfg, confirmation_callback=callback)
    snapshot = SessionSnapshot(
        session_id="test-session-id",
        created_at="2026-10-13T00:00:00",
        updated_at="2026-10-13T00:00:00",
        turn_count=1,
        messages=[],
        total_usage=TokenUsage(),
    )

    restored = await _restore_session_from_snapshot(agent, cfg, snapshot)
    assert restored.approval_manager.confirmation_callback is callback
    assert agent.session.approval_manager.confirmation_callback is callback


@pytest.mark.anyio
async def test_write_file_confirmation_not_marked_dangerous_inside_cwd(tmp_path):
    cfg = Config(cwd=tmp_path)
    tool = WriteFileTool(cfg)
    existing_file = tmp_path / "page.tsx"
    existing_file.write_text("initial content", encoding="utf-8")

    inv = ToolInvocation(
        params={"path": "page.tsx", "content": "updated content"},
        cwd=tmp_path,
    )
    conf = await tool.get_confirmation(inv)
    assert conf is not None
    assert conf.is_dangerous is False

    # Outside cwd should be marked dangerous
    outside_inv = ToolInvocation(
        params={"path": "/tmp/outside_test.txt", "content": "outside"},
        cwd=tmp_path,
    )
    outside_conf = await tool.get_confirmation(outside_inv)
    assert outside_conf is not None
    assert outside_conf.is_dangerous is True


@pytest.mark.anyio
async def test_auto_and_auto_edit_approve_workspace_files(tmp_path):
    cfg = Config(cwd=tmp_path)
    ctx = ApprovalContext(
        tool_name="edit",
        params={"path": "app/page.tsx", "old_string": "a", "new_string": "b"},
        is_mutating=True,
        affected_paths=[tmp_path / "app/page.tsx"],
        tool_kind=Tool_kind.WRITE,
    )

    auto_mgr = ApprovalManager(ApprovalPolicy.AUTO, tmp_path)
    assert await auto_mgr.check_approval(ctx) == ApprovalDecision.APPROVED

    auto_edit_mgr = ApprovalManager(ApprovalPolicy.AUTO_EDIT, tmp_path)
    assert await auto_edit_mgr.check_approval(ctx) == ApprovalDecision.APPROVED


@pytest.mark.anyio
async def test_always_allow_on_edit_latches_accept_edits_only(tmp_path):
    """'Always allow' on a FILE EDIT must not flip the global policy to AUTO
    (that would silently auto-approve shell commands too). It latches
    accept-edits: subsequent in-workspace writes are auto-approved, shell
    keeps prompting, outside-cwd writes still prompt."""
    mgr = ApprovalManager(ApprovalPolicy.ON_REQUEST, tmp_path)
    conf = ToolConfirmation(
        tool_name="write_file",
        params={"path": "test.txt", "content": "hi"},
        description="write test.txt",
    )

    # Callback returns "always_allow"
    mgr.confirmation_callback = lambda c: "always_allow"
    assert mgr.request_confirmation(conf) is True
    assert mgr.accept_edits is True
    assert mgr.policy == ApprovalPolicy.ON_REQUEST  # global policy untouched

    # Next in-workspace write is now auto-approved (no more re-prompting)
    next_ctx = ApprovalContext(
        tool_name="write_file",
        params={"path": "test2.txt", "content": "hi2"},
        is_mutating=True,
        affected_paths=[tmp_path / "test2.txt"],
        tool_kind=Tool_kind.WRITE,
    )
    assert await mgr.check_approval(next_ctx) == ApprovalDecision.APPROVED

    # Shell commands still require their own approval
    shell_ctx = ApprovalContext(
        tool_name="shell",
        params={"command": "npm install left-pad"},
        is_mutating=True,
        affected_paths=[],
        command="npm install left-pad",
        tool_kind=Tool_kind.SHELL,
    )
    assert await mgr.check_approval(shell_ctx) == ApprovalDecision.NEEDS_CONFIRMATION


@pytest.mark.anyio
async def test_accept_edits_latch_still_prompts_outside_cwd(tmp_path):
    mgr = ApprovalManager(ApprovalPolicy.ON_REQUEST, tmp_path)
    mgr.confirmation_callback = lambda c: "always_allow"
    mgr.request_confirmation(
        ToolConfirmation(
            tool_name="write_file",
            params={"path": "a.txt", "content": "x"},
            description="write a.txt",
        )
    )
    outside_ctx = ApprovalContext(
        tool_name="write_file",
        params={"path": "/tmp/outside.txt", "content": "x"},
        is_mutating=True,
        affected_paths=[Path("/tmp/outside.txt")],
        tool_kind=Tool_kind.WRITE,
    )
    assert await mgr.check_approval(outside_ctx) == ApprovalDecision.NEEDS_CONFIRMATION


@pytest.mark.anyio
async def test_always_allow_on_shell_keeps_policy_flip(tmp_path):
    """Legacy behaviour for shell confirmations: always-allow relaxes the
    whole policy (no per-command allowlist UI exists)."""
    mgr = ApprovalManager(ApprovalPolicy.ON_REQUEST, tmp_path)
    mgr.confirmation_callback = lambda c: "always_allow"
    conf = ToolConfirmation(
        tool_name="shell",
        params={"command": "npm install left-pad"},
        description="Execute npm install left-pad",
        command="npm install left-pad",
    )
    assert mgr.request_confirmation(conf) is True
    assert mgr.policy == ApprovalPolicy.AUTO


@pytest.mark.anyio
async def test_always_allow_edit_sequence_allows_subsequent_edits(tmp_path):
    """End-to-end flow:
    1. First edit raises NEEDS_CONFIRMATION
    2. User picks 'always_allow'
    3. Second edit (modifying an existing file inside cwd) is automatically APPROVED
    4. Third write (writing a new file inside cwd) is automatically APPROVED
    5. Shell command still asks for confirmation (NEEDS_CONFIRMATION)
    """
    existing_file = tmp_path / "app.py"
    existing_file.write_text("def hello(): pass\n", encoding="utf-8")

    mgr = ApprovalManager(ApprovalPolicy.ON_REQUEST, tmp_path)
    prompt_count = 0

    def mock_callback(conf: ToolConfirmation):
        nonlocal prompt_count
        prompt_count += 1
        return "always_allow"

    mgr.confirmation_callback = mock_callback

    # First edit:
    edit_ctx_1 = ApprovalContext(
        tool_name="edit",
        params={"path": "app.py", "old_string": "pass", "new_string": "return 42"},
        is_mutating=True,
        affected_paths=[existing_file],
        tool_kind=Tool_kind.WRITE,
    )
    decision1 = await mgr.check_approval(edit_ctx_1)
    assert decision1 == ApprovalDecision.NEEDS_CONFIRMATION

    conf1 = ToolConfirmation(
        tool_name="edit",
        params={"path": "app.py"},
        description="edit app.py",
        affected_paths=[existing_file],
    )
    approved1 = mgr.request_confirmation(conf1)
    assert approved1 is True
    assert prompt_count == 1
    assert mgr.accept_edits is True

    # Second edit (modifying another existing file in cwd):
    file2 = tmp_path / "util.py"
    file2.write_text("x = 1\n", encoding="utf-8")
    edit_ctx_2 = ApprovalContext(
        tool_name="edit",
        params={"path": "util.py", "old_string": "1", "new_string": "2"},
        is_mutating=True,
        affected_paths=[file2],
        tool_kind=Tool_kind.WRITE,
    )
    decision2 = await mgr.check_approval(edit_ctx_2)
    assert decision2 == ApprovalDecision.APPROVED  # Auto-approved! No callback called!
    assert prompt_count == 1

    # Third write (creating or updating file in cwd):
    file3 = tmp_path / "new_file.txt"
    write_ctx_3 = ApprovalContext(
        tool_name="write_file",
        params={"path": "new_file.txt", "content": "hello world"},
        is_mutating=True,
        affected_paths=[file3],
        tool_kind=Tool_kind.WRITE,
    )
    decision3 = await mgr.check_approval(write_ctx_3)
    assert decision3 == ApprovalDecision.APPROVED
    assert prompt_count == 1

    # Shell command must still prompt (npm install is not in safe command list):
    shell_ctx = ApprovalContext(
        tool_name="shell",
        params={"command": "npm install left-pad"},
        is_mutating=True,
        affected_paths=[],
        command="npm install left-pad",
        tool_kind=Tool_kind.SHELL,
    )
    assert await mgr.check_approval(shell_ctx) == ApprovalDecision.NEEDS_CONFIRMATION


@pytest.mark.anyio
async def test_edit_file_tool_inside_and_outside_cwd(tmp_path):
    cfg = Config(cwd=tmp_path)
    tool = EditFileTool(cfg)

    file_inside = tmp_path / "inside.txt"
    file_inside.write_text("hello", encoding="utf-8")

    inv_inside = ToolInvocation(
        params={"path": "inside.txt", "old_string": "hello", "new_string": "world"},
        cwd=tmp_path,
    )
    conf_inside = await tool.get_confirmation(inv_inside)
    assert conf_inside is not None
    assert conf_inside.is_dangerous is False

    inv_outside = ToolInvocation(
        params={"path": "/tmp/outside_secret.txt", "old_string": "a", "new_string": "b"},
        cwd=tmp_path,
    )
    conf_outside = await tool.get_confirmation(inv_outside)
    assert conf_outside is not None
    assert conf_outside.is_dangerous is True
