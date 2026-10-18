from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from blockhost_cli.config.config import AgentMode
from blockhost_cli.hooks.hook_system import HookSystem
from blockhost_cli.safety.approval import ApprovalContext, ApprovalDecision, ApprovalManager
from blockhost_cli.tools_manager.base import ToolInvocation, ToolResult
from blockhost_cli.tools_manager.layers.catalog import ToolCatalog
from blockhost_cli.tracing.trace import Trace

logger = logging.getLogger(__name__)


def _rejection_message(approval: ApprovalManager | None) -> str:
    if approval is not None and getattr(approval, "mode", AgentMode.BUILD) == AgentMode.PLAN:
        return (
            "blocked: plan mode is read-only — present an implementation plan instead of "
            "executing changes. The user can switch to build mode (shift+tab or /mode build) "
            "to allow modifications."
        )
    return "Operation was rejected by safety policy"


class ToolExecutor:
    """Control layer for validation, approval, and execution."""

    async def invoke(
        self,
        name: str,
        params: dict[str, Any],
        cwd: Path,
        catalog: ToolCatalog,
        approval: ApprovalManager | None = None,
        hook_system: HookSystem | None = None,
        trace_system: Trace | None = None,
        parent_client: Any = None,
    ) -> ToolResult:
        tool = catalog.get(name)
        if tool is None:
            result = ToolResult.error_result(f"tool does not exists {name}")
            if hook_system:
                await hook_system.trigger_after_tool(name, params, result)
            return result

        validation_error = tool.validate_params(params)
        if validation_error:
            result = ToolResult.error_result(f"Invalid parameters {validation_error}")
            if hook_system:
                await hook_system.trigger_after_tool(name, params, result)
            return result

        

        invocation = ToolInvocation(params, cwd, parent_client=parent_client)

        if approval:
            confirmation = await tool.get_confirmation(invocation)
            if confirmation:
                context = ApprovalContext(
                    tool_name=name,
                    params=params,
                    is_mutating=tool.is_mutating(params),
                    affected_paths=confirmation.affected_paths,
                    command=confirmation.command,
                    is_dangerous=confirmation.is_dangerous,
                    tool_kind=getattr(tool, "tool_kind", None),
                )
                decision = await approval.check_approval(context=context)
                if decision == ApprovalDecision.REJECTED:
                    result = ToolResult.error_result(_rejection_message(approval))
                    if hook_system:
                        await hook_system.trigger_after_tool(name, params, result)
                    return result
                if decision == ApprovalDecision.NEEDS_CONFIRMATION:
                    approved = approval.request_confirmation(confirmation)
                    if not approved:
                        result = ToolResult.error_result(
                            f"user declined approval for {name} — do not retry the same "
                            "call; briefly explain the proposed change and ask how to proceed"
                        )
                        if hook_system:
                            await hook_system.trigger_after_tool(name, params, result)
                        return result
        if trace_system:
            trace_system.trace_before_tool(name, params)
        if hook_system:
            await hook_system.trigger_before_tool(name, params)
        try:
            result = await tool.execute(invocation)
            if trace_system:
                trace_system.trace_after_tool(name, params, result)
            if hook_system:
                await hook_system.trigger_after_tool(name, params, result)
            return result
        except Exception as exc:
            logger.exception("Tool %s raised %s", name, exc)
            result = ToolResult.error_result(f"internal error {str(exc)} for {name}")
            if trace_system:
                trace_system.trace_after_tool(name, params, result)
            if hook_system:
                await hook_system.trigger_after_tool(name, params, result)
            return result
