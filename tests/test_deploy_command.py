"""Tests for /deploy slash command, guides, and deployment stage indicators."""

import asyncio
from pathlib import Path
import types
from unittest.mock import MagicMock, patch

import pytest

from blockhost_cli.cloud.bundler import BundleResult
from blockhost_cli.cloud.config import AuthState, LinkedProject, save_linked_project
from blockhost_cli.config.config import Config
from blockhost_cli.main import CLI


def _make_cli(tmp_path: Path) -> tuple[CLI, list[str]]:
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
    return cli, notes


def test_deploy_help_shows_in_help_command(tmp_path):
    cli, notes = _make_cli(tmp_path)
    res = asyncio.run(cli.handle_command("/help"))
    assert res is True
    output = "\n".join(notes)
    assert "/deploy" in output
    assert "Blockhost deployment guide" in output


def test_deploy_guide_unlinked(tmp_path):
    cli, notes = _make_cli(tmp_path)
    res = asyncio.run(cli.handle_command("/deploy"))
    assert res is True
    output = "\n".join(notes)

    # Check headers and commands
    assert "Blockhost Cloud Deployment Guide" in output
    assert "bh deploy" in output
    assert "bh up" in output
    assert "/deploy now" in output
    assert "Not linked yet" in output

    # Check stage indicators
    assert "[1/4] 📦 Packaging" in output
    assert "[2/4] ☁️ Uploading" in output
    assert "[3/4] 🔨 Building" in output
    assert "[4/4] 🚀 Deploying" in output
    assert "[Ready] 🟢 Deployed" in output
    assert "[Heal]  🩺 Auto-Heal" in output


def test_deploy_guide_linked(tmp_path):
    cli, notes = _make_cli(tmp_path)
    linked = LinkedProject(
        project_id="proj-12345678-abcd",
        project_name="my-awesome-app",
        framework="python",
        port=8080,
    )
    save_linked_project(linked, tmp_path)

    res = asyncio.run(cli.handle_command("/deploy guide"))
    assert res is True
    output = "\n".join(notes)

    assert "my-awesome-app" in output
    assert "proj-123" in output
    assert "https://my-awesome-app.blockhost.io" in output
    assert "Linked (.blockhost/project.json)" in output


def test_deploy_now_requires_auth(tmp_path, monkeypatch):
    cli, notes = _make_cli(tmp_path)
    monkeypatch.setattr("blockhost_cli.main.load_auth", lambda: None)

    asyncio.run(cli.handle_command("/deploy now"))
    output = "\n".join(notes)
    assert "Not authenticated with Blockhost Cloud" in output
    assert "bh login" in output


def test_deploy_now_requires_link(tmp_path, monkeypatch):
    cli, notes = _make_cli(tmp_path)
    auth = AuthState(access_token="test-token", email="user@example.com")
    monkeypatch.setattr("blockhost_cli.main.load_auth", lambda: auth)

    asyncio.run(cli.handle_command("/deploy now"))
    output = "\n".join(notes)
    assert "is not linked to a Blockhost Cloud project" in output
    assert "bh link" in output


def test_deploy_now_success_pipeline(tmp_path, monkeypatch):
    cli, notes = _make_cli(tmp_path)
    auth = AuthState(access_token="test-token", email="user@example.com", api_url="https://api.blockhost.io")
    monkeypatch.setattr("blockhost_cli.main.load_auth", lambda: auth)

    linked = LinkedProject(
        project_id="proj-9999-abcd",
        project_name="cloud-portal",
    )
    save_linked_project(linked, tmp_path)

    mock_bundle = BundleResult(
        archive_bytes=b"dummy-tar-bytes",
        file_count=12,
        uncompressed_size=1024,
        compressed_size=512,
        files=["main.py", "requirements.txt"],
    )
    monkeypatch.setattr("blockhost_cli.main.create_source_bundle", lambda d: mock_bundle)

    mock_client = MagicMock()
    mock_client.upload_bundle.return_value = {"status": "ok"}
    mock_client.deploy_project.return_value = {
        "url": "https://cloud-portal.blockhost.io",
        "deployment_id": "dep-live-123",
    }
    mock_client.get_logs.return_value = ["2026-10-15 [INFO] Server started on port 8000"]
    monkeypatch.setattr("blockhost_cli.main.CloudClient", lambda **kwargs: mock_client)

    asyncio.run(cli.handle_command("/deploy now"))

    mock_client.upload_bundle.assert_called_once_with(
        "proj-9999-abcd",
        b"dummy-tar-bytes",
        project_name="cloud-portal",
        framework="xania",
        port=8000,
    )
    mock_client.deploy_project.assert_called_once_with(
        "proj-9999-abcd",
        project_name="cloud-portal",
        framework="xania",
        port=8000,
    )

    output = "\n".join(notes)
    # Verify all stage indicators were posted in order
    assert "[1/4] 📦 Packaging source files" in output
    assert "✔ [1/4] Packaged 12 files" in output
    assert "[2/4] ☁️ Uploading bundle" in output
    assert "✔ [2/4] Bundle uploaded and synced" in output
    assert "[3/4] 🔨 Building image & verifying container health" in output
    assert "✔ [3/4] Container verified healthy" in output
    assert "[4/4] 🚀 Activating Zero-Downtime routing & Caddy Auto-TLS" in output
    assert "✔ [4/4] Zero-Downtime Caddy Auto-TLS active" in output

    # Verify final success card
    assert "Blockhost Deployment Successful" in output
    assert "https://cloud-portal.blockhost.io" in output
    assert "Ready 🟢" in output


def test_cli_deploy_cmd_runner(tmp_path, monkeypatch):
    from click.testing import CliRunner
    from blockhost_cli.main import main

    auth = AuthState(access_token="test-token", email="user@example.com", api_url="https://api.blockhost.io")
    monkeypatch.setattr("blockhost_cli.main.ensure_authenticated", lambda: auth)

    linked = LinkedProject(
        project_id="proj-cli-1234",
        project_name="portfolio-app",
    )
    save_linked_project(linked, tmp_path)

    mock_bundle = BundleResult(
        archive_bytes=b"dummy-tar-bytes",
        file_count=5,
        uncompressed_size=500,
        compressed_size=200,
        files=["package.json"],
    )
    monkeypatch.setattr("blockhost_cli.main.create_source_bundle", lambda d: mock_bundle)

    mock_client = MagicMock()
    mock_client.upload_bundle.return_value = {"status": "ok"}
    mock_client.deploy_project.return_value = {
        "url": "https://portfolio-app.blockhost.io",
        "deployment_id": "dep-live-999",
    }
    mock_client.get_logs.return_value = []
    monkeypatch.setattr("blockhost_cli.main.CloudClient", lambda **kwargs: mock_client)

    runner = CliRunner()
    # Invoke bh deploy without --cwd argument, simulating normal `bh deploy` from a linked directory
    with runner.isolated_filesystem(temp_dir=tmp_path):
        result = runner.invoke(main, ["deploy", "--yes"])
        assert result.exit_code == 0
        assert "Packaged 5 files" in result.output
        assert "Bundle synced to cloud" in result.output
        assert "Zero-Downtime Caddy Auto-TLS active" in result.output
        assert "https://portfolio-app.blockhost.io" in result.output
        assert "Ready 🟢" in result.output


def test_cloud_client_upload_bundle_fallback_to_apps(monkeypatch):
    import httpx
    from blockhost_cli.cloud.client import CloudClient

    client = CloudClient(api_url="http://mock-api.blockhost.io", token="dummy-token")

    def mock_post(self, url, *args, **kwargs):
        if "/api/projects/proj-1/sync" in str(url):
            # Server returns 404 for legacy project sync
            return httpx.Response(404, json={"detail": "Not Found"})
        elif "/api/apps/app-99/source" in str(url):
            # PaaS endpoint succeeds
            return httpx.Response(200, json={"status": "uploaded", "size_bytes": 100})
        return httpx.Response(404)

    def mock_get(self, url, *args, **kwargs):
        if str(url).endswith("/api/apps/proj-1"):
            return httpx.Response(404)
        if str(url).endswith("/api/apps"):
            return httpx.Response(200, json=[{"id": "app-99", "project_id": "proj-1", "name": "portfolio"}])
        return httpx.Response(404)

    monkeypatch.setattr(httpx.Client, "post", mock_post)
    monkeypatch.setattr(httpx.Client, "get", mock_get)

    res = client.upload_bundle("proj-1", b"tar-data", project_name="portfolio", framework="nextjs", port=3000)
    assert res["status"] == "uploaded"
    assert res["deployment_id"] == "app-99"


def test_cloud_client_deploy_project_fallback_to_apps(monkeypatch):
    import httpx
    from blockhost_cli.cloud.client import CloudClient

    client = CloudClient(api_url="http://mock-api.blockhost.io", token="dummy-token")

    def mock_post(self, url, *args, **kwargs):
        if "/api/projects/proj-1/deploy" in str(url):
            return httpx.Response(404, json={"detail": "Not Found"})
        elif "/api/apps/app-99/deploy" in str(url):
            return httpx.Response(200, json={"id": "app-99", "public_url": "http://127.0.0.1:32770", "state": "running"})
        return httpx.Response(404)

    def mock_get(self, url, *args, **kwargs):
        if str(url).endswith("/api/apps"):
            return httpx.Response(200, json=[{"id": "app-99", "project_id": "proj-1"}])
        return httpx.Response(404)

    monkeypatch.setattr(httpx.Client, "post", mock_post)
    monkeypatch.setattr(httpx.Client, "get", mock_get)

    res = client.deploy_project("proj-1", project_name="portfolio")
    assert res["id"] == "app-99"
    assert res["deployment_id"] == "app-99"
    assert res["public_url"] == "http://127.0.0.1:32770"


def test_cli_deploy_extra_args_now(tmp_path, monkeypatch):
    """Test that `bh deploy now` or extra arguments do not crash Click."""
    from click.testing import CliRunner
    from blockhost_cli.main import main

    auth = AuthState(access_token="test-token", email="user@example.com", api_url="https://api.blockhost.io")
    monkeypatch.setattr("blockhost_cli.main.ensure_authenticated", lambda: auth)

    linked = LinkedProject(project_id="proj-cli-1234", project_name="portfolio-app")
    save_linked_project(linked, tmp_path)

    mock_bundle = BundleResult(
        archive_bytes=b"dummy-tar-bytes",
        file_count=3,
        uncompressed_size=300,
        compressed_size=150,
        files=["package.json"],
    )
    monkeypatch.setattr("blockhost_cli.main.create_source_bundle", lambda d: mock_bundle)

    mock_client = MagicMock()
    mock_client.upload_bundle.return_value = {"status": "ok"}
    mock_client.deploy_project.return_value = {
        "url": "https://portfolio-app.blockhost.io",
        "deployment_id": "dep-live-999",
    }
    mock_client.get_logs.return_value = []
    monkeypatch.setattr("blockhost_cli.main.CloudClient", lambda **kwargs: mock_client)

    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        result = runner.invoke(main, ["deploy", "now", "--yes"])
        assert result.exit_code == 0
        assert "Packaged 3 files" in result.output
        assert "https://portfolio-app.blockhost.io" in result.output


def test_cli_push_env_alias(tmp_path, monkeypatch):
    """Test `bh push env` alias works equivalently to `bh env push`."""
    from click.testing import CliRunner
    from unittest.mock import MagicMock, patch
    from blockhost_cli.main import main

    auth = AuthState(access_token="test-token", email="user@example.com", api_url="https://api.blockhost.io")
    monkeypatch.setattr("blockhost_cli.main.ensure_authenticated", lambda: auth)

    linked = LinkedProject(project_id="proj-cli-1234", project_name="portfolio-app", deployment_id="dep-1234")
    save_linked_project(linked, tmp_path)

    runner = CliRunner()
    with runner.isolated_filesystem():
        save_linked_project(linked, Path.cwd())
        Path(".env").write_text("DATABASE_URL=postgresql://test:pass@localhost:5432/db\nAPI_KEY=secret123\n")
        with patch("blockhost_cli.main.CloudClient") as mock_client_cls:
            mock_client = MagicMock()
            mock_client.update_env_vars.return_value = {"status": "ok"}
            mock_client_cls.return_value = mock_client

            result = runner.invoke(main, ["push", "env", "--yes"])
            assert result.exit_code == 0
            assert "Uploaded 2 environment variables" in result.output
            mock_client.update_env_vars.assert_called_once_with(
                "dep-1234",
                {"DATABASE_URL": "postgresql://test:pass@localhost:5432/db", "API_KEY": "secret123"}
            )



