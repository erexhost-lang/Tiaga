import asyncio
from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest

from blockhost_cli.config.config import (
    ApprovalPolicy,
    Config,
    CustomModelConfig,
    DEFAULT_BLOCKHOST_MODEL,
    ModelConfig,
)
from blockhost_cli.config.loader import (
    _dict_to_toml,
    _format_toml_value,
    _parse_toml,
    _sanitize_toml_data,
    _update_config_at_path,
    load_config,
)
from blockhost_cli.client.llm_client import LLM_client


def test_dict_to_toml_pydantic_and_enums(tmp_path: Path):
    target_path = tmp_path / "config.toml"
    values = {
        "approval": ApprovalPolicy.AUTO,
        "model": ModelConfig(name="test-model", temperature=0.7),
        "custom_model": CustomModelConfig(name="custom-1", api_key="sk-1", base_url="https://api.test/v1"),
        "custom_models": [
            CustomModelConfig(name="custom-1", api_key="sk-1", base_url="https://api.test/v1"),
            CustomModelConfig(name="ollama-local", api_key="", base_url="http://localhost:11434/v1"),
        ],
        "cwd": tmp_path,
    }

    # Should serialize cleanly without raising ConfigError
    _update_config_at_path(target_path, values)
    assert target_path.exists()

    parsed = _parse_toml(target_path)
    assert parsed["approval"] == "auto"
    assert parsed["model"]["name"] == "test-model"
    assert parsed["custom_model"]["name"] == "custom-1"
    assert len(parsed["custom_models"]) == 2
    assert parsed["custom_models"][0]["name"] == "custom-1"
    assert parsed["custom_models"][1]["name"] == "ollama-local"


def test_custom_models_multiple_persistence(tmp_path: Path, monkeypatch):
    config_file = tmp_path / "config.toml"
    monkeypatch.setattr("blockhost_cli.config.loader.get_system_config_path", lambda: config_file)

    # 1. Start with initial custom model
    cm1 = CustomModelConfig(name="anthropic/claude-3.5-sonnet", api_key="sk-ant", base_url="https://api.anthropic.com/v1")
    _update_config_at_path(
        config_file,
        {
            "model": {"name": cm1.name},
            "model_source": "custom",
            "custom_model": cm1.model_dump(),
            "custom_models": [cm1.model_dump()],
        },
    )

    cfg = load_config(tmp_path, require_api=False)
    assert len(cfg.get_custom_models()) == 1
    assert cfg.get_custom_models()[0].name == cm1.name

    # 2. Add second custom model (keyless local Ollama)
    cm2 = CustomModelConfig(name="ollama/qwen2.5-coder", api_key="", base_url="http://localhost:11434/v1")
    cfg.upsert_custom_model(cm2)
    _update_config_at_path(
        config_file,
        {
            "model": {"name": cm2.name},
            "model_source": "custom",
            "custom_model": cm2.model_dump(),
            "custom_models": [m.model_dump() for m in cfg.get_custom_models()],
        },
    )

    # 3. Reload config as if CLI restarted
    cfg_reloaded = load_config(tmp_path, require_api=False)
    custom_names = [m.name for m in cfg_reloaded.get_custom_models()]
    assert "anthropic/claude-3.5-sonnet" in custom_names
    assert "ollama/qwen2.5-coder" in custom_names
    assert cfg_reloaded.model_name == "ollama/qwen2.5-coder"
    assert cfg_reloaded.model_source == "custom"
    assert not cfg_reloaded.is_using_blockhost_models()


def test_keyless_model_not_overwritten_by_openrouter(tmp_path: Path):
    async def _run():
        cfg = Config(
            model=ModelConfig(name="ollama/qwen2.5-coder"),
            custom_model=CustomModelConfig(name="ollama/qwen2.5-coder", api_key="", base_url="http://localhost:11434/v1"),
            custom_models=[
                CustomModelConfig(name="ollama/qwen2.5-coder", api_key="", base_url="http://localhost:11434/v1")
            ],
            model_source="custom",
            api_key=None,
            base_url="http://localhost:11434/v1",
            cwd=tmp_path,
        )

        # Mock authenticated user with platform OpenRouter key
        mock_auth = MagicMock()
        mock_auth.token = "user-token"
        mock_auth.api_url = "https://blockhost.api"

        with patch("blockhost_cli.cloud.config.load_auth", return_value=mock_auth), \
             patch("blockhost_cli.cloud.client.CloudClient.get_openrouter_key", return_value={"api_key": "sk-or-v1-auto", "base_url": "https://openrouter.ai/api/v1"}):

            client = LLM_client(cfg)
            await client.initialize_provider()

            # Custom model must NOT be overwritten with openrouter/free
            assert cfg.model_name == "ollama/qwen2.5-coder"
            assert not client._using_blockhost_openrouter
            assert client._provider_sig[0] == "ollama/qwen2.5-coder"

    asyncio.run(_run())


def test_custom_model_collision_with_blockhost_default(tmp_path: Path):
    from blockhost_cli.main import CLI

    cfg = Config(
        model=ModelConfig(name="openrouter/free"),
        custom_model=CustomModelConfig(name="openai/gpt-4o", api_key="sk-my-own-key", base_url="https://api.openai.com/v1"),
        custom_models=[
            CustomModelConfig(name="openai/gpt-4o", api_key="sk-my-own-key", base_url="https://api.openai.com/v1")
        ],
        model_source="auto",
        cwd=tmp_path,
    )

    cli = CLI(cfg, ui_mode="minimal")

    with patch.object(cli, "_apply_provider_config") as mock_apply:
        asyncio.run(cli.handle_command("/model openai/gpt-4o"))
        mock_apply.assert_called_once_with(
            api_key="sk-my-own-key",
            base_url="https://api.openai.com/v1",
            model="openai/gpt-4o",
            provider="custom",
            model_source="custom",
        )


def test_sync_live_config_refs_updates_tui_app_state(tmp_path: Path):
    from blockhost_cli.main import CLI

    cfg = Config(
        model=ModelConfig(name="custom-model"),
        custom_model=CustomModelConfig(name="custom-model", api_key="sk-key", base_url="https://api.test"),
        custom_models=[
            CustomModelConfig(name="custom-model", api_key="sk-key", base_url="https://api.test")
        ],
        model_source="custom",
        cwd=tmp_path,
    )

    cli = CLI(cfg, ui_mode="minimal")
    mock_app = MagicMock()
    cli.ui._app = mock_app

    cli._sync_live_config_refs()

    assert mock_app._cli_custom_model["name"] == "custom-model"
    assert len(mock_app._cli_custom_models) == 1
    assert mock_app._cli_custom_models[0]["name"] == "custom-model"
    assert mock_app._cli_has_key is True


def test_offline_ensure_authenticated_returns_cached_auth():
    from blockhost_cli.cloud.client import CloudClientError
    from blockhost_cli.cloud.config import AuthState
    from blockhost_cli.cloud.wizard import ensure_authenticated

    cached_auth = AuthState(
        access_token="test-access-token",
        refresh_token="test-refresh-token",
        email="test@user.dev",
        name="Test User",
        api_url="http://127.0.0.1:8080",
    )

    with patch("blockhost_cli.cloud.wizard.load_auth", return_value=cached_auth), \
         patch("blockhost_cli.cloud.client.CloudClient.get_me", side_effect=CloudClientError(status_code=None, message="Connection refused")):
        auth = ensure_authenticated()
        assert auth is not None
        assert auth.email == "test@user.dev"


def test_empty_model_name_restores_from_custom_model_on_restart(tmp_path: Path, monkeypatch):
    from blockhost_cli.main import CLI

    config_file = tmp_path / "config.toml"
    monkeypatch.setattr("blockhost_cli.config.loader.get_system_config_path", lambda: config_file)

    # config.toml with custom_model but no [model] table
    _update_config_at_path(
        config_file,
        {
            "model_source": "custom",
            "custom_model": {
                "name": "deepseek-coder",
                "api_key": "sk-deepseek",
                "base_url": "https://api.deepseek.com/v1",
            },
            "custom_models": [
                {
                    "name": "deepseek-coder",
                    "api_key": "sk-deepseek",
                    "base_url": "https://api.deepseek.com/v1",
                }
            ],
        },
    )

    cfg = load_config(tmp_path, require_api=False)
    assert cfg.model_name == "deepseek-coder"
    assert cfg.model_source == "custom"

    cli = CLI(cfg, ui_mode="minimal")
    assert cli.config.model_name == "deepseek-coder"


def test_add_model_and_restart_flow(tmp_path: Path, monkeypatch):
    """Exact user scenario: user adds model via provider/model selection,
    restarts CLI, and the model must not disappear or revert to openrouter/free."""
    from blockhost_cli.main import CLI

    config_file = tmp_path / "config.toml"
    monkeypatch.setattr("blockhost_cli.config.loader.get_system_config_path", lambda: config_file)

    # Initial boot: default openrouter/free
    initial_cfg = Config(cwd=tmp_path)
    cli = CLI(initial_cfg, ui_mode="minimal")

    # User adds a custom model (e.g. gpt-4o with BYOK)
    cli._apply_provider_config(
        api_key="sk-openai-12345",
        base_url="https://api.openai.com/v1",
        model="gpt-4o",
        provider="custom",
        model_source="custom",
    )

    assert cli.config.model_name == "gpt-4o"
    assert cli.config.model_source == "custom"
    assert len(cli.config.get_custom_models()) == 1

    # Restart CLI: load config from disk
    restarted_cfg = load_config(tmp_path, require_api=False)
    assert restarted_cfg.model_name == "gpt-4o"
    assert restarted_cfg.model_source == "custom"
    assert len(restarted_cfg.get_custom_models()) == 1
    assert restarted_cfg.get_custom_models()[0].name == "gpt-4o"
    assert restarted_cfg.get_custom_models()[0].api_key == "sk-openai-12345"

    restarted_cli = CLI(restarted_cfg, ui_mode="minimal")
    assert restarted_cli.config.model_name == "gpt-4o"
    assert not restarted_cli.config.is_using_blockhost_models()

