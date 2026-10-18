from dataclasses import dataclass
from enum import Enum
from pathlib import Path
import re
from typing import Any, Callable

from blockhost_cli.config.config import ApprovalPolicy, AgentMode
from blockhost_cli.tools_manager.base import Tool_kind, ToolConfirmation


class ApprovalDecision(str, Enum):
    APPROVED = "approved"
    REJECTED = "rejected"
    NEEDS_CONFIRMATION = "needs_confirmation"


@dataclass
class ApprovalContext:
    tool_name: str
    params: dict[str, Any]
    is_mutating: bool
    affected_paths: list[Path]
    command: str | None = None
    is_dangerous: bool = False
    tool_kind: Tool_kind | None = None


DANGEROUS_PATTERNS = [
    r"rm\s+(-rf?|--recursive)\s+[/~]",
    r"rm\s+-rf?\s+\*",
    r"rmdir\s+[/~]",
    r"dd\s+if=",
    r"mkfs",
    r"fdisk",
    r"parted",
    r"shutdown",
    r"reboot",
    r"halt",
    r"poweroff",
    r"init\s+[06]",
    r"chmod\s+(-R\s+)?777\s+[/~]",
    r"chown\s+-R\s+.*\s+[/~]",
    r"nc\s+-l",
    r"netcat\s+-l",
    r"curl\s+.*\|\s*(bash|sh)",
    r"wget\s+.*\|\s*(bash|sh)",
    r":\(\)\s*\{\s*:\|:&\s*\}\s*;",
]

SAFE_PATTERNS = [
    r"^(ls|dir|pwd|cd|echo|cat|head|tail|less|more|wc)(\s|$)",
    r"^(find|locate|which|whereis|file|stat)(\s|$)",
    r"^git\s+(status|log|diff|show|branch|remote|tag)(\s|$)",
    r"^(npm|yarn|pnpm)\s+(list|ls|outdated)(\s|$)",
    r"^pip\s+(list|show|freeze)(\s|$)",
    r"^cargo\s+(tree|search)(\s|$)",
    r"^(grep|cut|sort|uniq|tr|diff|comm)(\s|$)",
    r"^(date|cal|uptime|whoami|id|groups|hostname|uname)(\s|$)",
    r"^(env|printenv|set)$",
    r"^(ps|top|htop|pgrep)(\s|$)",
]

UNSAFE_SHELL_OPERATORS = (";", "&&", "||", "|", "&", "\n", "\r", "$(", "`", ">", "<")


def is_dangerous_command(command: str) -> bool:
    for pattern in DANGEROUS_PATTERNS:
        if re.search(pattern, command, re.IGNORECASE):
            return True
    return False


def is_safe_command(command: str) -> bool:
    if any(op in command for op in UNSAFE_SHELL_OPERATORS):
        return False

    stripped = command.strip()
    if not stripped:
        return False

    if re.match(r"^find(\s|$)", stripped, re.IGNORECASE):
        if re.search(r"(?:^|\s)(-exec|-execdir|-ok|-delete|-fprint\S*|-fls\S*)(?:\s|$)", stripped, re.IGNORECASE):
            return False

    if re.match(r"^git(\s|$)", stripped, re.IGNORECASE):
        if re.search(r"(?:^|\s)(-D|-d|--delete|set-url|add|remove|rm)(?:\s|$)", stripped):
            return False

    for pattern in SAFE_PATTERNS:
        if re.search(pattern, stripped, re.IGNORECASE):
            return True
    return False


class ApprovalManager:
    def __init__(
        self,
        policy: ApprovalPolicy,
        cwd: Path,
        confirmation_callback: Callable[[ToolConfirmation], bool] | None = None,
        mode: AgentMode = AgentMode.BUILD,
    ) -> None:
        self.policy = policy
        self.cwd = cwd
        self.mode = mode
        self.confirmation_callback = confirmation_callback
        # Latched by "Always allow" on a file edit/write confirmation: for the
        # rest of the run, in-workspace writes no longer re-prompt (an agent
        # fixing a bug makes many edits), while shell and outside-cwd paths
        # keep their own approval behaviour. Scoped alternative to flipping
        # the whole policy to AUTO, which silently auto-approved shell too.
        self.accept_edits: bool = False

    def set_mode(self, mode: AgentMode) -> None:
        """Switch the interactive agent mode (build/plan) live, mid-session."""
        self.mode = mode

    def _assert_command_safety(self, command: str):
        if self.policy == ApprovalPolicy.YOLO:
            return ApprovalDecision.APPROVED
        if is_dangerous_command(command):
            return ApprovalDecision.REJECTED
        if self.policy == ApprovalPolicy.NEVER:
            if is_safe_command(command):
                return ApprovalDecision.APPROVED
            return ApprovalDecision.REJECTED
        if self.policy in {ApprovalPolicy.AUTO, ApprovalPolicy.ON_FAILURE}:
            return ApprovalDecision.APPROVED
        if self.policy == ApprovalPolicy.AUTO_EDIT:
            if is_safe_command(command):
                return ApprovalDecision.APPROVED
            return ApprovalDecision.NEEDS_CONFIRMATION
        if is_safe_command(command):
            return ApprovalDecision.APPROVED
        return ApprovalDecision.NEEDS_CONFIRMATION

    async def check_approval(self, context: ApprovalContext) -> ApprovalDecision:
        # Plan mode is read-only research: every mutating tool is blocked
        # outright, regardless of the configured approval policy. Read-only
        # tools (read_file, grep, glob, list_dir, …) still pass through.
        if self.mode == AgentMode.PLAN and context.is_mutating:
            return ApprovalDecision.REJECTED

        if not context.is_mutating and not context.is_dangerous:
            return ApprovalDecision.APPROVED

        if self.policy == ApprovalPolicy.NEVER:
            if (
                context.command
                and not context.is_dangerous
                and not is_dangerous_command(context.command)
                and is_safe_command(context.command)
                and context.tool_kind not in (Tool_kind.WRITE, Tool_kind.MEMORY, Tool_kind.MCP)
            ):
                return ApprovalDecision.APPROVED
            return ApprovalDecision.REJECTED

        if context.command:
            if context.is_dangerous and self.policy != ApprovalPolicy.YOLO:
                if is_dangerous_command(context.command):
                    return ApprovalDecision.REJECTED
                return ApprovalDecision.NEEDS_CONFIRMATION
            decision = self._assert_command_safety(command=context.command)
            # Return the command-safety verdict directly. NEEDS_CONFIRMATION
            # must reach the caller's confirmation prompt — falling through
            # here let the path check below auto-approve unsafe commands.
            return decision

        cwd_resolved = self.cwd.resolve()
        affected_paths = list(context.affected_paths)
        if not affected_paths and context.params and "path" in context.params:
            try:
                affected_paths = [Path(context.params["path"])]
            except Exception:
                pass
        paths = [p.resolve() for p in affected_paths]
        all_paths_inside = bool(paths) and all(p.is_relative_to(cwd_resolved) for p in paths)
        for path in affected_paths:
            path_decision = ApprovalDecision.NEEDS_CONFIRMATION
            if path.resolve().is_relative_to(cwd_resolved):
                path_decision = ApprovalDecision.APPROVED
            else:
                if self.policy == ApprovalPolicy.YOLO:
                    continue
                return path_decision

        # Accept-edits latch (set via "Always allow" on an earlier edit):
        # in-workspace file writes/edits no longer re-prompt.
        if (
            self.accept_edits
            and all_paths_inside
            and (
                context.tool_kind in (Tool_kind.WRITE, "write")
                or context.tool_name in ("write_file", "edit", "edit_file", "writefile", "editfile")
            )
            and not context.command
            and not context.is_dangerous
        ):
            return ApprovalDecision.APPROVED

        if context.is_dangerous:
            if self.policy == ApprovalPolicy.YOLO:
                return ApprovalDecision.APPROVED
            return ApprovalDecision.NEEDS_CONFIRMATION

        if self.policy in (ApprovalPolicy.AUTO, ApprovalPolicy.AUTO_EDIT, ApprovalPolicy.YOLO):
            return ApprovalDecision.APPROVED

        if self.policy == ApprovalPolicy.ON_REQUEST and (
            context.is_dangerous
            or context.tool_kind in (Tool_kind.WRITE, Tool_kind.SHELL, "write", "shell")
            or context.tool_name in ("write_file", "edit", "shell")
            or bool(context.affected_paths)
        ):
            return ApprovalDecision.NEEDS_CONFIRMATION

        return ApprovalDecision.APPROVED

    def request_confirmation(self, confirmation: ToolConfirmation) -> bool:
        if self.confirmation_callback:
            decision = self.confirmation_callback(confirmation)
            if decision == "always_allow" or getattr(confirmation, "always_allowed", False):
                cmd = confirmation.command or (
                    confirmation.params.get("command") if getattr(confirmation, "params", None) else None
                )
                if cmd or getattr(confirmation, "tool_name", "") == "shell" or getattr(confirmation, "is_dangerous", False):
                    # Shell / dangerous approvals keep the legacy behaviour of
                    # relaxing the whole policy — there is no per-command
                    # allowlist UI to scope them to.
                    self.policy = ApprovalPolicy.AUTO
                else:
                    # File edits: latch accept-edits only. Flipping the global
                    # policy here would silently auto-approve shell commands too.
                    self.accept_edits = True
                return True
            if decision in (True, "allow"):
                return True
            return False
        # No UI callback wired: deny instead of silently approving. A headless
        # or mis-wired run must not auto-confirm destructive actions.
        return False
