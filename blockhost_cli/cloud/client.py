from __future__ import annotations

import io
import os
from pathlib import Path
from typing import Any
import httpx

from blockhost_cli import __version__
from blockhost_cli.cloud.config import get_default_api_url


class CloudClientError(Exception):
    def __init__(self, message: str, status_code: int | None = None, response_text: str | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.response_text = response_text


class CloudClient:
    def __init__(self, api_url: str | None = None, token: str | None = None, timeout: float = 15.0):
        url = api_url or os.getenv("BLOCKHOST_API_URL") or get_default_api_url()
        self.api_url = url.rstrip("/")
        self.token = token
        self.timeout = timeout

    def _get_headers(self) -> dict[str, str]:
        headers = {"User-Agent": f"BlockhostCLI/{__version__}"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def login(self, email: str, password: str) -> dict[str, Any]:
        url = f"{self.api_url}/api/auth/login"
        try:
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.post(url, json={"email": email, "password": password})
                if resp.status_code == 200:
                    data = resp.json()
                    self.token = data.get("access_token")
                    return data
                raise CloudClientError(
                    f"Authentication failed: {resp.text}",
                    status_code=resp.status_code,
                    response_text=resp.text,
                )
        except httpx.RequestError as exc:
            raise CloudClientError(f"Connection error reaching {self.api_url}: {exc}")

    def verify_email(self, email: str, otp: str) -> dict[str, Any]:
        url = f"{self.api_url}/api/auth/verify-email"
        try:
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.post(url, json={"email": email, "otp": otp})
                if resp.status_code == 200:
                    data = resp.json()
                    self.token = data.get("access_token")
                    return data
                raise CloudClientError(
                    f"Verification failed: {resp.text}",
                    status_code=resp.status_code,
                    response_text=resp.text,
                )
        except httpx.RequestError as exc:
            raise CloudClientError(f"Connection error reaching {self.api_url}: {exc}")

    def resend_verification(self, email: str) -> dict[str, Any]:
        url = f"{self.api_url}/api/auth/resend-verification"
        try:
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.post(url, json={"email": email})
                if resp.status_code == 200:
                    return resp.json()
                raise CloudClientError(
                    f"Failed to resend verification: {resp.text}",
                    status_code=resp.status_code,
                    response_text=resp.text,
                )
        except httpx.RequestError as exc:
            raise CloudClientError(f"Connection error reaching {self.api_url}: {exc}")

    def get_balance(self) -> dict[str, Any]:
        """Fetch the platform wallet balance (100 credits = $1.00 USD)."""
        url = f"{self.api_url}/api/credits/balance"
        try:
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.get(url, headers=self._get_headers())
                if resp.status_code == 200:
                    return resp.json()
                raise CloudClientError(
                    f"Failed to fetch balance: {resp.text}",
                    status_code=resp.status_code,
                    response_text=resp.text,
                )
        except httpx.RequestError as exc:
            raise CloudClientError(f"Connection error reaching {self.api_url}: {exc}")

    def refresh(self, refresh_token: str) -> dict[str, Any]:
        """Exchange a refresh token for a new access token.

        The server rotates refresh tokens: the response's refresh_token must
        replace the stored one, and the presented token cannot be reused.
        """
        url = f"{self.api_url}/api/auth/refresh"
        try:
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.post(url, json={"refresh_token": refresh_token})
                if resp.status_code == 200:
                    data = resp.json()
                    self.token = data.get("access_token")
                    return data
                raise CloudClientError(
                    f"Token refresh failed: {resp.text}",
                    status_code=resp.status_code,
                    response_text=resp.text,
                )
        except httpx.RequestError as exc:
            raise CloudClientError(f"Connection error reaching {self.api_url}: {exc}")

    def get_me(self) -> dict[str, Any]:
        url = f"{self.api_url}/api/auth/me"
        try:
            with httpx.Client(timeout=self.timeout, headers=self._get_headers()) as client:
                resp = client.get(url)
                if resp.status_code == 200:
                    data = resp.json()
                    # Normalize Blockhost (`nickname`) and Trivia (`name`) profiles.
                    if not data.get("name") and data.get("nickname"):
                        data["name"] = data["nickname"]
                    if not data.get("nickname") and data.get("name"):
                        data["nickname"] = data["name"]
                    return data
                raise CloudClientError(
                    f"Failed to fetch user profile: {resp.text}",
                    status_code=resp.status_code,
                )
        except httpx.RequestError as exc:
            raise CloudClientError(f"Connection error reaching {self.api_url}: {exc}")

    def list_projects(self) -> list[dict[str, Any]]:
        url = f"{self.api_url}/api/projects"
        try:
            with httpx.Client(timeout=self.timeout, follow_redirects=True, headers=self._get_headers()) as client:
                resp = client.get(url)
                if resp.status_code == 200:
                    return resp.json()
                raise CloudClientError(
                    f"Failed to fetch projects: {resp.text}",
                    status_code=resp.status_code,
                )
        except httpx.RequestError as exc:
            raise CloudClientError(f"Connection error reaching {self.api_url}: {exc}")

    def create_project(self, name: str, description: str = "") -> dict[str, Any]:
        url = f"{self.api_url}/api/projects"
        try:
            with httpx.Client(timeout=self.timeout, follow_redirects=True, headers=self._get_headers()) as client:
                resp = client.post(url, json={"name": name, "description": description})
                if resp.status_code in (200, 201):
                    return resp.json()
                raise CloudClientError(
                    f"Failed to create project: {resp.text}",
                    status_code=resp.status_code,
                )
        except httpx.RequestError as exc:
            raise CloudClientError(f"Connection error reaching {self.api_url}: {exc}")

    def get_project(self, project_id: str) -> dict[str, Any]:
        url = f"{self.api_url}/api/projects/{project_id}"
        try:
            with httpx.Client(timeout=self.timeout, headers=self._get_headers()) as client:
                resp = client.get(url)
                if resp.status_code == 200:
                    return resp.json()
                raise CloudClientError(
                    f"Project not found: {resp.text}",
                    status_code=resp.status_code,
                )
        except httpx.RequestError as exc:
            raise CloudClientError(f"Connection error reaching {self.api_url}: {exc}")

    def _resolve_app_id(
        self,
        project_id: str,
        project_name: str | None = None,
        framework: str | None = None,
        port: int | None = None,
    ) -> str:
        """Find or create an AppDeployment for the given project_id in Blockhost PaaS."""
        headers = self._get_headers()
        try:
            with httpx.Client(timeout=self.timeout, headers=headers) as client:
                # 1. First check if project_id is already directly an app deployment ID
                r = client.get(f"{self.api_url}/api/apps/{project_id}")
                if r.status_code == 200:
                    return project_id

                # 2. Check if an app is linked to this project_id
                r = client.get(f"{self.api_url}/api/apps")
                if r.status_code == 200:
                    apps = r.json()
                    for app in apps:
                        if str(app.get("project_id")) == str(project_id):
                            return app["id"]

                # 3. If project_id wasn't an app, create an AppDeployment for this project
                fw = (framework or "docker_image").lower()
                kind = "docker_image"
                if fw in ("nextjs", "next.js", "next"):
                    kind = "nextjs"
                elif fw in ("fastapi", "python"):
                    kind = "fastapi"
                elif fw in ("xania",):
                    kind = "xania"
                elif fw in ("react", "vite", "vue", "static", "static_site"):
                    kind = "static_site"

                payload = {
                    "name": (project_name or f"app-{str(project_id)[:8]}")[:100],
                    "deployment_kind": kind,
                    "source_type": "upload",
                    "internal_port": port or (3000 if kind == "nextjs" else (80 if kind == "static_site" else 8000)),
                    "ram_limit_mb": 512,
                    "cpu_limit": 0.5,
                    "project_id": project_id,
                }
                r = client.post(f"{self.api_url}/api/apps", json=payload)
                if r.status_code in (200, 201):
                    return r.json()["id"]
        except Exception:
            pass

        return project_id

    def upload_bundle(
        self,
        project_id: str,
        archive_bytes: bytes,
        project_name: str | None = None,
        framework: str | None = None,
        port: int | None = None,
        base_hash: str | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        headers = self._get_headers()
        if base_hash:
            headers["X-BlockHost-Base-Hash"] = base_hash
        params = {"force": "true"} if force else {}

        files = {
            "bundle": ("bundle.tar.gz", io.BytesIO(archive_bytes), "application/gzip"),
            "file": ("bundle.tar.gz", io.BytesIO(archive_bytes), "application/gzip"),
        }

        # 1. Try legacy/studio route: /api/projects/{project_id}/sync
        url = f"{self.api_url}/api/projects/{project_id}/sync"
        try:
            with httpx.Client(timeout=30.0, headers=headers) as client:
                resp = client.post(url, files=files, params=params)
                if resp.status_code in (200, 201):
                    return resp.json()
                if resp.status_code == 409:
                    error_detail = "Workspace diverged on remote"
                    try:
                        err_json = resp.json()
                        error_detail = err_json.get("detail", {}).get("message") or err_json.get("detail") or resp.text
                    except Exception:
                        pass
                    raise CloudClientError(
                        f"Workspace diverged: {error_detail}",
                        status_code=409,
                        response_text=resp.text,
                    )
                if resp.status_code != 404:
                    raise CloudClientError(
                        f"Upload sync failed: {resp.text}",
                        status_code=resp.status_code,
                        response_text=resp.text,
                    )
        except httpx.RequestError as exc:
            raise CloudClientError(f"Connection error reaching {self.api_url}: {exc}")

        # 2. If 404, fall back to Blockhost Cloud PaaS: /api/apps/{app_id}/source
        app_id = self._resolve_app_id(project_id, project_name=project_name, framework=framework, port=port)
        url_app = f"{self.api_url}/api/apps/{app_id}/source"
        try:
            with httpx.Client(timeout=30.0, headers=headers) as client:
                resp = client.post(url_app, files={"file": ("bundle.tar.gz", io.BytesIO(archive_bytes), "application/gzip")})
                if resp.status_code in (200, 201):
                    data = resp.json()
                    data["deployment_id"] = app_id
                    return data
                raise CloudClientError(
                    f"Upload sync failed: {resp.text}",
                    status_code=resp.status_code,
                    response_text=resp.text,
                )
        except httpx.RequestError as exc:
            raise CloudClientError(f"Connection error reaching {self.api_url}: {exc}")

    def deploy_project(
        self,
        project_id: str,
        project_name: str | None = None,
        framework: str | None = None,
        port: int | None = None,
    ) -> dict[str, Any]:
        headers = self._get_headers()

        # 1. Try legacy/studio route: /api/projects/{project_id}/deploy
        url = f"{self.api_url}/api/projects/{project_id}/deploy"
        try:
            with httpx.Client(timeout=30.0, headers=headers) as client:
                resp = client.post(url)
                if resp.status_code in (200, 201):
                    return resp.json()
                if resp.status_code != 404:
                    raise CloudClientError(
                        f"Deployment failed: {resp.text}",
                        status_code=resp.status_code,
                        response_text=resp.text,
                    )
        except httpx.RequestError as exc:
            raise CloudClientError(f"Connection error reaching {self.api_url}: {exc}")

        # 2. If 404, fall back to Blockhost Cloud PaaS: /api/apps/{app_id}/deploy
        app_id = self._resolve_app_id(project_id, project_name=project_name, framework=framework, port=port)
        url_app = f"{self.api_url}/api/apps/{app_id}/deploy"
        try:
            with httpx.Client(timeout=30.0, headers=headers) as client:
                resp = client.post(url_app)
                if resp.status_code in (200, 201):
                    data = resp.json()
                    data["deployment_id"] = app_id
                    return data
                raise CloudClientError(
                    f"Deployment failed: {resp.text}",
                    status_code=resp.status_code,
                    response_text=resp.text,
                )
        except httpx.RequestError as exc:
            raise CloudClientError(f"Connection error reaching {self.api_url}: {exc}")

    def pull_project_files(self, project_id: str, dest_dir: Path) -> int:
        dest_dir = dest_dir.resolve()
        dest_dir.mkdir(parents=True, exist_ok=True)

        import re
        uuid_match = re.search(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})", project_id)
        if uuid_match:
            project_id = uuid_match.group(1)
        elif "/" in project_id:
            project_id = project_id.rstrip("/").split("/")[-1]

        url = f"{self.api_url}/api/projects/{project_id}/files"
        try:
            with httpx.Client(timeout=self.timeout, headers=self._get_headers()) as client:
                resp = client.get(url)
                if resp.status_code != 200:
                    raise CloudClientError(f"Failed to fetch files list: {resp.text}", status_code=resp.status_code)

                file_items = resp.json()
                count = 0
                for item in file_items:
                    if item.get("is_dir"):
                        continue
                    path_str = item["path"]
                    content_url = f"{self.api_url}/api/projects/{project_id}/files/content"
                    content_resp = client.get(content_url, params={"path": path_str})
                    if content_resp.status_code == 200:
                        file_data = content_resp.json().get("content", "")
                        # The path comes from the server; a compromised project
                        # must not escape dest_dir via '..' segments or an
                        # absolute path (it would otherwise be able to
                        # overwrite ~/.ssh, ~/.bashrc, etc. — audit C-7).
                        local_path = (dest_dir / path_str).resolve()
                        if not local_path.is_relative_to(dest_dir):
                            raise CloudClientError(
                                f"Server returned a path outside the destination directory: {path_str!r}"
                            )
                        local_path.parent.mkdir(parents=True, exist_ok=True)
                        local_path.write_text(file_data, encoding="utf-8")
                        count += 1
                return count
        except httpx.RequestError as exc:
            raise CloudClientError(f"Connection error reaching {self.api_url}: {exc}")

    def get_logs(self, project_id: str, lines: int = 50) -> list[str]:
        import re
        uuid_match = re.search(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})", project_id)
        if uuid_match:
            project_id = uuid_match.group(1)
        elif "/" in project_id:
            project_id = project_id.rstrip("/").split("/")[-1]

        url = f"{self.api_url}/api/projects/{project_id}/logs?lines={lines}"
        try:
            with httpx.Client(timeout=self.timeout, headers=self._get_headers()) as client:
                resp = client.get(url)
                if resp.status_code == 200:
                    data = resp.json()
                    if isinstance(data, list):
                        return data
                    if isinstance(data, dict):
                        return data.get("lines", data.get("logs", []))
                    return [str(data)]
        except Exception:
            pass

        # Fallback to Blockhost Cloud PaaS: /api/apps/{app_id}/logs
        try:
            app_id = self._resolve_app_id(project_id)
            url_app = f"{self.api_url}/api/apps/{app_id}/logs?tail={lines}"
            with httpx.Client(timeout=self.timeout, headers=self._get_headers()) as client:
                resp = client.get(url_app)
                if resp.status_code == 200:
                    data = resp.json()
                    if isinstance(data, list):
                        return data
                    if isinstance(data, dict):
                        return data.get("lines", data.get("logs", []))
                    return [str(data)]
                return [f"Unable to fetch logs: {resp.text}"]
        except Exception as exc:
            return [f"Connection error: {exc}"]

    def get_env_vars(self, app_id: str, reveal: bool = True) -> dict[str, str]:
        import re
        uuid_match = re.search(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})", app_id)
        clean_id = uuid_match.group(1) if uuid_match else app_id.rstrip("/").split("/")[-1]
        clean_id = self._resolve_app_id(clean_id)

        url = f"{self.api_url}/api/apps/{clean_id}/env"
        params = {"reveal": "true"} if reveal else {}
        try:
            with httpx.Client(timeout=self.timeout, headers=self._get_headers()) as client:
                resp = client.get(url, params=params)
                if resp.status_code == 200:
                    return resp.json().get("env_vars", {})
                raise CloudClientError(f"Failed to fetch env vars: {resp.text}", status_code=resp.status_code)
        except httpx.RequestError as exc:
            raise CloudClientError(f"Connection error reaching {self.api_url}: {exc}")

    def update_env_vars(self, app_id: str, env_vars: dict[str, str], redeploy: bool = True) -> dict[str, Any]:
        import re
        uuid_match = re.search(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})", app_id)
        clean_id = uuid_match.group(1) if uuid_match else app_id.rstrip("/").split("/")[-1]
        clean_id = self._resolve_app_id(clean_id)

        url = f"{self.api_url}/api/apps/{clean_id}/env"
        params = {}
        if not redeploy:
            params["redeploy"] = "false"
        try:
            with httpx.Client(timeout=self.timeout, headers=self._get_headers()) as client:
                resp = client.put(url, json=env_vars, params=params)
                if resp.status_code in (200, 201, 202):
                    return resp.json()
                raise CloudClientError(f"Failed to update env vars: {resp.text}", status_code=resp.status_code)
        except httpx.RequestError as exc:
            raise CloudClientError(f"Connection error reaching {self.api_url}: {exc}")

    def get_app(self, app_id: str) -> dict[str, Any]:
        """Fetch details of an application deployment."""
        import re
        uuid_match = re.search(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})", app_id)
        clean_id = uuid_match.group(1) if uuid_match else app_id.rstrip("/").split("/")[-1]
        clean_id = self._resolve_app_id(clean_id)
        url = f"{self.api_url}/api/apps/{clean_id}"
        try:
            with httpx.Client(timeout=self.timeout, headers=self._get_headers()) as client:
                resp = client.get(url)
                if resp.status_code == 200:
                    return resp.json()
                raise CloudClientError(f"Failed to get app {clean_id}: {resp.text}", status_code=resp.status_code)
        except httpx.RequestError as exc:
            raise CloudClientError(f"Connection error reaching {self.api_url}: {exc}")

    def get_openrouter_key(self) -> dict[str, Any]:
        """Fetch the user's dedicated provisioned OpenRouter key and base URL from Blockhost."""
        url = f"{self.api_url}/api/credits/openrouter-key"
        try:
            with httpx.Client(timeout=self.timeout, headers=self._get_headers()) as client:
                resp = client.get(url)
                if resp.status_code == 200:
                    return resp.json()
                raise CloudClientError(f"Failed to fetch OpenRouter key: {resp.text}", status_code=resp.status_code)
        except httpx.RequestError as exc:
            raise CloudClientError(f"Connection error reaching {self.api_url}: {exc}")

    def sync_openrouter_usage(self) -> dict[str, Any]:
        """Reconcile OpenRouter sub-key spend against the user's Blockhost credit balance."""
        url = f"{self.api_url}/api/credits/sync-openrouter"
        try:
            with httpx.Client(timeout=5.0, headers=self._get_headers()) as client:
                resp = client.post(url)
                if resp.status_code == 200:
                    return resp.json()
                return {}
        except Exception:
            return {}

    def meter_prompt(
        self,
        model: str,
        is_byok: bool = False,
        byok_key: str | None = None,
    ) -> dict[str, Any]:
        """Pre-flight credit check/metering for AI prompts against Blockhost.

        BYOK charges 0 credits.
        Managed AI preflights 1 credit (fast models) or 5 credits (heavy models);
        measured token usage is settled separately by BlockHost.
        Raises CloudClientError on 402 with instructions to top up or switch to BYOK.
        """
        url = f"{self.api_url}/api/credits/meter-prompt"
        payload = {
            "model": model,
            "is_byok": is_byok,
            "byok_key": byok_key,
        }
        try:
            with httpx.Client(timeout=self.timeout, headers=self._get_headers()) as client:
                resp = client.post(url, json=payload)
                if resp.status_code == 200:
                    return resp.json()
                if resp.status_code == 402:
                    msg = "AI credits exhausted. Top up $6 for 600 credits or switch to a local BYOK key in bh."
                    try:
                        data = resp.json()
                        if isinstance(data, dict):
                            detail = data.get("detail")
                            if isinstance(detail, dict):
                                msg = detail.get("message") or msg
                            elif isinstance(detail, str):
                                msg = detail
                    except Exception:
                        pass
                    raise CloudClientError(msg, status_code=402, response_text=resp.text)
                raise CloudClientError(
                    f"Credit metering failed: {resp.text}",
                    status_code=resp.status_code,
                    response_text=resp.text,
                )
        except httpx.RequestError as exc:
            raise CloudClientError(f"Connection error reaching {self.api_url}: {exc}")



