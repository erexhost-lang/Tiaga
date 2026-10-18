"""Tests for UI Blueprint planning and Design Snippet registry in Tiaga."""

import pytest
from unittest.mock import MagicMock
from blockhost_cli.design.snippets import get_design_snippet, list_available_categories, UI_SNIPPETS
from blockhost_cli.core.planner import Planner


def test_list_available_categories_in_tiaga():
    cats = list_available_categories()
    assert "metrics" in cats
    assert "table" in cats
    assert "pricing" in cats


def test_get_design_snippet_in_tiaga():
    snippet = get_design_snippet("metrics", "stats_4_card_trend")
    assert snippet is not None
    assert "bg-card" in snippet
    assert "border-border" in snippet
    assert "text-foreground" in snippet


def test_planner_injects_ui_blueprint_guidance_on_frontend_queries():
    mock_llm = MagicMock()
    planner = Planner(llm=mock_llm)
    
    # UI Query
    prompt_ui = planner._build_prompt(
        user_query="Build a dashboard with metrics and recent orders table",
        available_tools=["write_file", "read_file"],
    )
    assert "UI Blueprint Strategy" in prompt_ui
    assert "Anti-Frankenstein standard" in prompt_ui
    assert "bg-card" in prompt_ui

    # Non-UI Query
    prompt_non_ui = planner._build_prompt(
        user_query="Calculate the fibonacci sequence of 10",
        available_tools=["run_command"],
    )
    assert "UI Blueprint Strategy" not in prompt_non_ui
