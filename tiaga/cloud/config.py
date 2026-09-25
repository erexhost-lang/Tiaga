from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

AUTH_DIR = Path.home() / ".config" / "seems-tiaga"
AUTH_FILE = AUTH_DIR / "auth.json"
PROJECT_CONFIG_DIR = ".blockhost"
PROJECT_CONFIG_FILE = "project.json"
LEGACY_CONFIG_DIR = ".tiaga"


@dataclass
class AuthState:
    access_token: str
    email: str
    name: str = ""
    api_url: str = "http://127.0.0.1:8000"

    def is_authenticated(self) -> bool:
        return bool(self.access_token and self.access_token.strip())


@dataclass
class LinkedProject:
    project_id: str
    project_name: str
    framework: str = "xania"
    entrypoint: str = "main:app"
    port: int = 8000
    api_url: str = "http://127.0.0.1:8000"
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "projectId": self.project_id,
            "projectName": self.project_name,
            "framework": self.framework,
            "entrypoint": self.entrypoint,
            "port": self.port,
            "apiUrl": self.api_url,
            "createdAt": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LinkedProject:
        return cls(
            project_id=data.get("projectId") or data.get("project_id", ""),
            project_name=data.get("projectName") or data.get("project_name", ""),
            framework=data.get("framework", "xania"),
            entrypoint=data.get("entrypoint", "main:app"),
            port=int(data.get("port", 8000)),
            api_url=data.get("apiUrl") or data.get("api_url", "http://127.0.0.1:8000"),
            created_at=data.get("createdAt") or data.get("created_at", ""),
        )


def load_auth() -> AuthState | None:
    env_token = os.getenv("TRIVIA_TOKEN") or os.getenv("BLOCKHOST_TOKEN")
    api_url = os.getenv("BLOCKHOST_API_URL") or os.getenv("TRIVIA_API_URL") or "http://127.0.0.1:8000"

    if env_token:
        return AuthState(access_token=env_token, email="env-user", name="Environment User", api_url=api_url)

    if not AUTH_FILE.exists():
        return None

    try:
        data = json.loads(AUTH_FILE.read_text(encoding="utf-8"))
        token = data.get("access_token")
        if not token:
            return None
        return AuthState(
            access_token=token,
            email=data.get("email", ""),
            name=data.get("name", ""),
            api_url=data.get("api_url") or api_url,
        )
    except Exception:
        return None


def save_auth(token: str, email: str, name: str = "", api_url: str = "http://127.0.0.1:8000") -> None:
    AUTH_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "access_token": token,
        "email": email,
        "name": name,
        "api_url": api_url,
    }
    AUTH_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    os.chmod(AUTH_FILE, 0o600)


def clear_auth() -> bool:
    if AUTH_FILE.exists():
        try:
            AUTH_FILE.unlink()
            return True
        except Exception:
            return False
    return False


def get_linked_project(cwd: Path | str | None = None) -> LinkedProject | None:
    target_dir = Path(cwd).resolve() if cwd else Path.cwd().resolve()

    cur = target_dir
    while True:
        # 1. Primary: .blockhost/project.json
        p = cur / PROJECT_CONFIG_DIR / PROJECT_CONFIG_FILE
        if p.exists():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                return LinkedProject.from_dict(data)
            except Exception:
                pass

        # 2. Legacy: .tiaga/project.json
        p_legacy = cur / LEGACY_CONFIG_DIR / PROJECT_CONFIG_FILE
        if p_legacy.exists():
            try:
                data = json.loads(p_legacy.read_text(encoding="utf-8"))
                return LinkedProject.from_dict(data)
            except Exception:
                pass

        if cur.parent == cur:
            break
        cur = cur.parent

    return None


def save_linked_project(project: LinkedProject, cwd: Path | None = None) -> Path:
    target_dir = (cwd or Path.cwd()).resolve()
    conf_dir = target_dir / PROJECT_CONFIG_DIR
    conf_dir.mkdir(parents=True, exist_ok=True)

    config_path = conf_dir / PROJECT_CONFIG_FILE
    config_path.write_text(json.dumps(project.to_dict(), indent=2), encoding="utf-8")
    return config_path


def unlink_project(cwd: Path | None = None) -> bool:
    target_dir = (cwd or Path.cwd()).resolve()
    removed = False

    p = target_dir / PROJECT_CONFIG_DIR / PROJECT_CONFIG_FILE
    if p.exists():
        p.unlink()
        removed = True

    p_legacy = target_dir / LEGACY_CONFIG_DIR / PROJECT_CONFIG_FILE
    if p_legacy.exists():
        p_legacy.unlink()
        removed = True

    return removed
