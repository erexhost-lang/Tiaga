"""Tests verifying Blockhost CLI OpenRouter credit models, BYOK custom models, and fallbacks."""

import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from blockhost_cli.cloud.config import AuthState
from blockhost_cli.config.config import BLOCKHOST_MODELS, Config, is_blockhost_model
from blockhost_cli.client.llm_client import LLM_client
from blockhost_cli.client.providers.base import ProviderConfig
from blockhost_cli.client.providers.capabilities import detect_provider
from blockhost_cli.client.providers.openai_provider import OpenAIProvider
from blockhost_cli.client.response import StreamEventType
from blockhost_cli.main import CLI


@pytest.mark.anyio
async def test_llm_client_auto_fetches_openrouter_key_with_real_auth_state():
    config = Config()
    config.api_key_value = "set_api_key"

    client = LLM_client(config)

    auth = AuthState(
        access_token="bh_jwt_real_access_token",
        email="dev@laptop.dev",
        name="Dev",
        api_url="http://127.0.0.1:8080",
    )

    mock_cloud_client = MagicMock()
    mock_cloud_client.get_openrouter_key.return_value = {
        "api_key": "sk-or-v1-cli-provisioned-key",
        "base_url": "https://openrouter.ai/api/v1",
    }

    with (
        patch("blockhost_cli.cloud.config.load_auth", return_value=auth),
        patch("blockhost_cli.cloud.client.CloudClient", return_value=mock_cloud_client),
        patch("blockhost_cli.client.llm_client.create_provider") as mock_create_provider,
    ):
        mock_provider = MagicMock()
        mock_provider.initialize = AsyncMock()
        mock_create_provider.return_value = mock_provider

        await client.initialize_provider()

        provider_config = mock_create_provider.call_args[0][0]
        assert provider_config.api_key == "sk-or-v1-cli-provisioned-key"
        assert provider_config.base_url == "https://openrouter.ai/api/v1"
        assert provider_config.model_name == "openrouter/free"
        assert client._using_blockhost_openrouter is True


def test_openrouter_models_always_route_to_openrouter_provider():
    """Slashed OpenRouter models (even claude/gemini) must use OpenAI-compatible openrouter provider."""
    for model_id, _ in BLOCKHOST_MODELS:
        assert detect_provider(model_id, "https://openrouter.ai/api/v1") == "openrouter"
    assert detect_provider("anthropic/claude-3.5-sonnet", "") == "openrouter"
    assert detect_provider("google/gemini-2.5-pro", "https://openrouter.ai/api/v1") == "openrouter"


def test_zero_conflict_between_blockhost_models_and_custom_byok(monkeypatch):
    """Configuring a custom BYOK model saves it under custom_model; switching to a
    Blockhost model uses Blockhost credits while preserving the user's custom model."""
    monkeypatch.setattr("blockhost_cli.main.update_config", lambda v: None)

    config = Config(mcp_servers={})
    cli = CLI(config, ui_mode="minimal")

    # 1. User configures a custom BYOK model via /settings
    cli._apply_provider_config(
        api_key="gsk_custom_user_key_12345",
        base_url="https://api.groq.com/openai/v1",
        model="llama-3.3-70b-versatile",
        provider="groq",
        model_source="custom",
    )
    assert cli.config.model_source == "custom"
    assert cli.config.is_using_blockhost_models() is False
    assert cli.config.model_name == "llama-3.3-70b-versatile"
    assert cli.config.custom_model.name == "llama-3.3-70b-versatile"
    assert cli.config.custom_model.api_key == "gsk_custom_user_key_12345"
    assert cli.config.custom_model.base_url == "https://api.groq.com/openai/v1"

    # 2. User switches to a Blockhost model — custom_model must remain intact!
    cli._apply_provider_config(
        model="anthropic/claude-3.5-sonnet",
        provider="blockhost",
        model_source="blockhost",
    )
    assert cli.config.model_source == "blockhost"
    assert cli.config.is_using_blockhost_models() is True
    assert cli.config.model_name == "anthropic/claude-3.5-sonnet"
    assert is_blockhost_model(cli.config.model_name) is True
    # Custom BYOK slot is still preserved under Your Models:
    assert cli.config.custom_model.name == "llama-3.3-70b-versatile"
    assert cli.config.custom_model.api_key == "gsk_custom_user_key_12345"
    assert cli.config.custom_model.base_url == "https://api.groq.com/openai/v1"


@pytest.mark.anyio
async def test_openai_provider_openrouter_402_and_tool_fallback():
    """Verify OpenAIProvider falls back to openrouter/free on 402 and strips tools on 404 tool error."""
    pconfig = ProviderConfig(
        api_key="sk-or-v1-test",
        base_url="https://openrouter.ai/api/v1",
        model_name="anthropic/claude-3.5-sonnet",
    )
    provider = OpenAIProvider(pconfig)
    provider.client = MagicMock()

    calls = []

    async def fake_create(**kwargs):
        calls.append(dict(kwargs))
        if len(calls) == 1:
            # First call on paid model raises 402
            raise Exception("Error code: 402 - {'error': {'message': 'Insufficient credits. This account never purchased credits.'}}")
        if len(calls) == 2:
            # Second call on openrouter/free raises 404 tool support error
            raise Exception("Error code: 404 - {'error': {'message': 'No endpoints found that support tool use'}}")
        # Third call succeeds without native tools and emits XML tool call
        mock_resp = MagicMock()
        mock_choice = MagicMock()
        mock_choice.finish_reason = "stop"
        mock_choice.message.content = (
            "Let me check.\n"
            "<tool_call><function=list_dir><parameter=path>.</parameter></function></tool_call>"
        )
        mock_choice.message.tool_calls = None
        mock_resp.choices = [mock_choice]
        mock_resp.usage = None
        return mock_resp

    provider.client.chat.completions.create = fake_create

    events = []
    async for ev in provider.chat_completion(
        messages=[{"role": "user", "content": "list files"}],
        tools=[{"name": "list_dir", "description": "List dir", "parameters": {"type": "object", "properties": {}}}],
        stream=False,
    ):
        events.append(ev)

    assert len(calls) == 3
    assert calls[0]["model"] == "anthropic/claude-3.5-sonnet"
    assert "tools" in calls[0]
    assert calls[1]["model"] == "openrouter/free"
    assert "tools" in calls[1]
    assert calls[2]["model"] == "openrouter/free"
    assert "tools" not in calls[2]

    assert len(events) == 1
    assert events[0].type == StreamEventType.MESSAGE_COMPLETE
    assert len(events[0].tool_calls) == 1
    assert events[0].tool_calls[0].name == "list_dir"
    assert events[0].tool_calls[0].arguments == {"path": "."}


def test_cloud_client_meter_prompt():
    from blockhost_cli.cloud.client import CloudClient, CloudClientError

    client = CloudClient(api_url="http://test.blockhost.io", token="bh_jwt_token")

    # Mock 200 response
    with patch("httpx.Client.post") as mock_post:
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {"charged_credits": 0, "mode": "byok"}
        mock_post.return_value = mock_resp

        res = client.meter_prompt(model="anthropic/claude-3.5-sonnet", is_byok=True)
        assert res["mode"] == "byok"
        assert res["charged_credits"] == 0

    # Mock 402 response
    with patch("httpx.Client.post") as mock_post:
        mock_resp = MagicMock()
        mock_resp.status_code = 402
        mock_resp.text = "Insufficient credits"
        mock_resp.json.return_value = {
            "detail": {"message": "AI credits exhausted. Top up $6 for 500 credits or switch to a local BYOK key in bh."}
        }
        mock_post.return_value = mock_resp

        with pytest.raises(CloudClientError) as exc_info:
            client.meter_prompt(model="anthropic/claude-3.5-sonnet", is_byok=False)
        assert exc_info.value.status_code == 402
        assert "500 credits" in str(exc_info.value)


@pytest.mark.anyio
async def test_llm_client_preflight_metering_402_yields_error_event():
    from blockhost_cli.cloud.client import CloudClientError

    config = Config()
    client = LLM_client(config)
    client._using_blockhost_openrouter = True
    client._provider = MagicMock()
    client._provider_sig = client._current_config_sig()
    mock_cloud = MagicMock()
    mock_cloud.meter_prompt.side_effect = CloudClientError(
        "AI credits exhausted. Top up $6 for 500 credits or switch to a local BYOK key in bh.",
        status_code=402,
    )
    client._cloud_client = mock_cloud

    events = []
    async for ev in client.chat_completion(message=[{"role": "user", "content": "hello"}]):
        events.append(ev)

    assert len(events) == 1
    assert events[0].type == StreamEventType.ERROR
    assert "AI credits exhausted" in events[0].error
    # Provider chat_completion must not be invoked when credits are exhausted
    client._provider.chat_completion.assert_not_called()

