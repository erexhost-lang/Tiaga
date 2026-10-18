from __future__ import annotations

import json
import re
from typing import Any

from blockhost_cli.client.glm_compat import extract_tool_calls_from_text, strip_leaked_blocks
from blockhost_cli.client.llm_client import LLM_client
from blockhost_cli.client.response import StreamEventType
from blockhost_cli.core.types import PlanStep
from pydantic import BaseModel, ValidationError

# The plan is requested through a native tool call with tool_choice="required"
# so thinking models (GLM...) cannot narrate a plan into their reasoning block
# and return nothing actionable.
_SUBMIT_PLAN_TOOL = {
    "name": "submit_plan",
    "description": "Submit the execution plan for the user's request.",
    "parameters": {
        "type": "object",
        "properties": {
            "steps": {
                "type": "array",
                "description": (
                    'Plan steps as [{"step": 1, "task": "...", "tool": "...", "input": {}}]. '
                    "Use an empty array [] when no tools are needed."
                ),
                "items": {
                    "type": "object",
                    "properties": {
                        "step": {"type": "integer"},
                        "task": {"type": "string"},
                        "tool": {"type": "string"},
                        "input": {"type": "object"},
                    },
                    "required": ["task", "tool"],
                },
            }
        },
        "required": ["steps"],
    },
}


class Planner:
    def __init__(self, llm: LLM_client):
        self.llm = llm

    def _format_tool_schemas(self, tool_schemas: list[dict[str, Any]]) -> str:
        """Format tool schemas for the LLM prompt."""
        if not tool_schemas:
            return ""
        
        formatted = "\n\nTool Schemas:\n"
        for schema in tool_schemas:
            name = schema.get("name", "unknown")
            description = schema.get("description", "")
            parameters = schema.get("parameters", {})
            
            formatted += f"\n{name}:\n"
            if description:
                formatted += f"  Description: {description}\n"
            
            params_obj = parameters.get("parameters", {})
            required = parameters.get("required", [])
            props = parameters.get("properties", {})
            
            if props:
                formatted += "  Parameters:\n"
                for param_name, param_spec in props.items():
                    param_type = param_spec.get("type", "any")
                    param_desc = param_spec.get("description", "")
                    is_required = param_name in required
                    req_str = "required" if is_required else "optional"
                    formatted += f"    - {param_name} ({param_type}, {req_str})"
                    if param_desc:
                        formatted += f": {param_desc}"
                    formatted += "\n"
        
        return formatted

    def _build_prompt(
        self, 
        user_query: str, 
        available_tools: list[str],
        tool_schemas: list[dict[str, Any]] | None = None,
        validation_errors: list[str] | None = None,
        project_context: str | None = None,
        conversation_history: list[dict[str, str]] | None = None,
    ) -> str:
        tool_str = ", ".join(available_tools) if available_tools else "none"
        
        schemas_section = ""
        if tool_schemas:
            schemas_section = self._format_tool_schemas(tool_schemas)
        
        error_feedback = ""
        if validation_errors:
            error_feedback = "\nPrevious plan had validation errors. Please fix:\n"
            for error in validation_errors:
                error_feedback += f"  ❌ {error}\n"
            error_feedback += "\nAttempt again with corrected parameters.\n"

        project_section = ""
        if project_context:
            # Keep it as plain text so the JSON-only instruction remains unambiguous.
            project_section = f"\n\nProject context (dependency graph):\n{project_context.strip()}\n"

        history_section = ""
        if conversation_history:
            history_lines = []
            for item in conversation_history:
                role = "User" if item.get("role") == "user" else "Assistant"
                text = (item.get("content") or "").strip()
                if len(text) > 300:
                    text = text[:300] + "..."
                history_lines.append(f"{role}: {text}")
            if history_lines:
                history_section = "\n\nRecent conversation history:\n" + "\n".join(history_lines) + "\n"

        ui_blueprint_guidance = ""
        ui_keywords = ("dashboard", "landing", "pricing", "table", "component", "frontend", "ui", "screen", "login", "page")
        if any(k in user_query.lower() for k in ui_keywords):
            ui_blueprint_guidance = (
                "\n\nUI Blueprint Strategy:\n"
                "- When building UI screens, apply the Anti-Frankenstein standard: "
                "decompose into Layout Shell, verified component skeletons (using semantic CSS tokens: bg-card, border-border, text-foreground), "
                "and Main composition file.\n"
            )
        
        return f"""
You are a planning engine for an agent runtime.

Return ONLY JSON.

Allowed outputs:
1) []  (if no plan is needed or if required user parameters are missing)
2) [{{"step":1,"task":"...","tool":"...","input":{{}}}}]

Rules:
- Use only tools from: {tool_str}
- For each tool, provide ALL required parameters in input
- Check the tool schemas below for parameter names and types
- If a required parameter (such as a URL, query, or file path) is NOT provided by the user in the query or history, return [] so the assistant can ask the user for it
- Never invent placeholder arguments like '{{{{last_response}}}}' or fake URLs
- Keep 2 to 5 steps
- Keep each task short
- No explanations, no markdown{schemas_section}{error_feedback}{project_section}{history_section}{ui_blueprint_guidance}

User:
{user_query}
"""

    def _extract_json_candidate(self, raw_text: str) -> str:
        # Think blocks come first in reasoning-model output; their bracket
        # content must never be mistaken for the plan.
        text = strip_leaked_blocks(raw_text or "").strip()
        fenced = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", text, flags=re.IGNORECASE)
        if fenced:
            text = fenced.group(1).strip()
        if text.startswith("[") and text.endswith("]"):
            return text
        match = re.search(r"(\[[\s\S]*\])", text)
        if match:
            return match.group(1).strip()
        return text

    def _normalize_plan(self, payload: object) -> list[PlanStep]:
        if not isinstance(payload, list):
            return []
        normalized: list[PlanStep] = []
        for index, item in enumerate(payload, start=1):
            if not isinstance(item, dict):
                continue
            step_raw = item.get("step", index)
            try:
                step_num = int(step_raw)
            except Exception:
                step_num = index
            task = str(item.get("task", "")).strip() or f"Step {index}"
            tool = str(item.get("tool", "")).strip()
            step_input = item.get("input", {})
            if not isinstance(step_input, dict):
                step_input = {"value": step_input}
            if not tool:
                continue
            normalized.append(
                PlanStep(
                    step=step_num,
                    task=task,
                    tool=tool,
                    input=step_input,
                )
            )
        return sorted(normalized, key=lambda step: step.step)

    def validate_plan(
        self, 
        plan: list[PlanStep], 
        tool_schemas: dict[str, dict[str, Any]]
    ) -> list[str]:
        """
        Validate a plan against tool schemas.
        Returns list of validation errors (empty if valid).
        """
        errors = []
        for step in plan:
            tool_name = step.tool
            if tool_name == "llm":
                # LLM steps don't need parameter validation
                continue
            
            if tool_name not in tool_schemas:
                errors.append(f"Step {step.step}: Tool '{tool_name}' not available")
                continue
            
            schema = tool_schemas[tool_name]
            params = schema.get("parameters", {})
            required_fields = params.get("required", [])
            
            # Check required fields
            for required_field in required_fields:
                if required_field not in step.input:
                    errors.append(
                        f"Step {step.step} ({tool_name}): Missing required parameter '{required_field}'"
                    )
        
        return errors

    async def create_plan(
        self, 
        user_query: str, 
        available_tools: list[str],
        tool_schemas: list[dict[str, Any]] | None = None,
        max_retries: int = 2,
        project_context: str | None = None,
        conversation_history: list[dict[str, str]] | None = None,
    ) -> list[PlanStep]:
        """
        Create a plan with optional schema validation and retry logic.
        
        Args:
            user_query: The user's request
            available_tools: List of tool names
            tool_schemas: List of tool schema dicts (from registry.get_schemas())
            max_retries: Max number of retries if validation fails
            project_context: Optional context from dependency graph
            conversation_history: Optional recent dialogue turns for context
        
        Returns:
            List of PlanStep objects
        """
        # Build schema lookup dict for validation
        schemas_by_name = {}
        if tool_schemas:
            for schema in tool_schemas:
                name = schema.get("name")
                if name:
                    schemas_by_name[name] = schema
        
        validation_errors = None
        for attempt in range(max_retries + 1):
            prompt = self._build_prompt(
                user_query,
                available_tools,
                tool_schemas=tool_schemas,
                validation_errors=validation_errors,
                project_context=project_context,
                conversation_history=conversation_history,
            )
            raw_text = ""
            error = None
            submitted_steps: list[dict[str, Any]] | None = None

            # Primary path: force the plan through a native tool call so
            # thinking models cannot bury it in their reasoning block.
            async for event in self.llm.chat_completion(
                message=[{"role": "user", "content": prompt}],
                tools=[_SUBMIT_PLAN_TOOL],
                stream=False,
                tool_choice="required",
            ):
                if event.type == StreamEventType.MESSAGE_COMPLETE:
                    for tc in event.tool_calls or []:
                        if tc.name == "submit_plan":
                            steps = tc.arguments.get("steps") if isinstance(tc.arguments, dict) else None
                            if isinstance(steps, list):
                                submitted_steps = steps
                    if event.tool_calls:
                        # Tool-call path: text content is not the plan.
                        raw_text = ""
                    elif event.text_delta:
                        raw_text = event.text_delta.content or ""
                elif event.type == StreamEventType.ERROR:
                    error = event.error or "Planner failed."

            if error:
                return []

            # Fallback path: text/JSON extraction (providers without tool
            # support, or endpoints that rejected the forced tool call).
            if submitted_steps is None:
                # GLM sometimes leaks the plan as <tool_call> XML in content.
                leaked_calls, _, _ = extract_tool_calls_from_text(raw_text)
                for leaked in leaked_calls:
                    if leaked["name"] in ("submit_plan", "plan"):
                        steps = leaked["args"].get("steps")
                        if isinstance(steps, list):
                            submitted_steps = steps
                            break
            if submitted_steps is None:
                try:
                    data = json.loads(self._extract_json_candidate(raw_text))
                except Exception:
                    return []
                submitted_steps = data if isinstance(data, list) else []

            plan = self._normalize_plan(submitted_steps)

            # Validate plan if schemas provided
            if schemas_by_name:
                validation_errors = self.validate_plan(plan, schemas_by_name)
                if not validation_errors:
                    # Plan is valid, return it
                    return plan

                # If we have validation errors and retries left, try again
                if attempt < max_retries:
                    continue

            # Return plan (either no schemas provided or final attempt)
            return plan

        return []
