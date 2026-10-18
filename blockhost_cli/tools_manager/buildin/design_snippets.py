"""Design snippet lookup tool for Blockhost CLI."""

from __future__ import annotations

from typing import Any
from pydantic import BaseModel, Field
from blockhost_cli.config.config import Config
from blockhost_cli.design.snippets import UI_SNIPPETS, get_design_snippet, list_available_categories
from blockhost_cli.tools_manager.base import Tool, Tool_kind, ToolInvocation, ToolResult


class LookupDesignSnippetParams(BaseModel):
    category: str = Field(
        ...,
        description="Component category (layout, hero, metrics, table, pricing, form)",
    )
    snippet_key: str = Field(
        ...,
        description="The specific snippet key (e.g., stats_4_card_trend, hero_saas_glow, pricing_3_tier_toggle)",
    )


class LookupDesignSnippetTool(Tool):
    """Tool to retrieve battle-tested shadcn/Magic UI component skeletons."""

    name = "lookup_design_snippet"
    description = (
        "Retrieve a verified, battle-tested modern UI component skeleton by category and snippet_key. "
        "Available categories: layout (sidebar_dashboard), hero (hero_saas_glow), metrics (stats_4_card_trend), "
        "table (data_table_search_filter), pricing (pricing_3_tier_toggle), form (auth_card). "
        "Use as a REFERENCE for composing UI — prefer the project's own shadcn/ui components when present."
    )
    tool_kind = Tool_kind.READ
    schema = LookupDesignSnippetParams

    def __init__(self, config: Config):
        super().__init__(config)

    async def execute(self, invocation: ToolInvocation) -> ToolResult:
        params = invocation.params
        category = str(params.get("category", "")).strip().lower()
        snippet_key = str(params.get("snippet_key", "")).strip().lower()

        snippet = get_design_snippet(category, snippet_key)
        if not snippet:
            available = {cat: list(keys) for cat, keys in ((c, UI_SNIPPETS[c]) for c in list_available_categories())}
            return ToolResult.error_result(
                f"Snippet '{category}/{snippet_key}' not found. Available snippets: {available}"
            )

        return ToolResult.success_result(
            f"Component Skeleton for `{category}/{snippet_key}`:\n\n```tsx\n{snippet}\n```"
        )
