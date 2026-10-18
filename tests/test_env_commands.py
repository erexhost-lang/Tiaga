"""Tests for bh env pull and bh env push CLI commands."""

from unittest.mock import MagicMock, patch
from click.testing import CliRunner
from pathlib import Path

from blockhost_cli.main import main


def test_env_pull_downloads_and_writes_file(tmp_path: Path):
    runner = CliRunner()
    mock_env = {"DATABASE_URL": "postgres://localhost:5432/db", "SECRET_KEY": "supersecret"}
    
    with patch("blockhost_cli.main.ensure_authenticated") as mock_auth, \
         patch("blockhost_cli.main.CloudClient") as mock_client_cls:
        
        mock_client = MagicMock()
        mock_client.get_env_vars.return_value = mock_env
        mock_client_cls.return_value = mock_client
        
        res = runner.invoke(main, ["env", "pull", "--project", "test-proj-123", "--yes", "--cwd", str(tmp_path)])
        assert res.exit_code == 0
        assert "Saved 2 environment variables" in res.output
        
        env_file = tmp_path / ".env"
        assert env_file.exists()
        content = env_file.read_text(encoding="utf-8")
        assert 'DATABASE_URL="postgres://localhost:5432/db"' in content
        assert 'SECRET_KEY="supersecret"' in content


def test_env_push_parses_and_uploads(tmp_path: Path):
    runner = CliRunner()
    env_file = tmp_path / ".env"
    env_file.write_text("API_KEY=xyz123\n# comment\nPORT=8000\n", encoding="utf-8")
    
    with patch("blockhost_cli.main.ensure_authenticated") as mock_auth, \
         patch("blockhost_cli.main.CloudClient") as mock_client_cls:
        
        mock_client = MagicMock()
        mock_client.update_env_vars.return_value = {"status": "ok"}
        mock_client_cls.return_value = mock_client
        
        res = runner.invoke(main, ["env", "push", "--project", "test-proj-123", "--yes", "--cwd", str(tmp_path)])
        assert res.exit_code == 0
        assert "Uploaded 2 environment variables" in res.output
        mock_client.update_env_vars.assert_called_once_with("test-proj-123", {"API_KEY": "xyz123", "PORT": "8000"})
