from __future__ import annotations

import io
import os
from pathlib import Path
from typing import Any
import httpx

from blockhost_cli import __version__


class CloudClientError(Exception):
    def __init__(self, message: str, status_code: int | None = None, response_text: str | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.response_text = response_text


class CloudClient:
    def __init__(self, api_url: str | None = None, token: str | None = None, timeout: float = 15.0):
        url = api_url or os.getenv("TRIVIA_API_URL") or os.getenv("BLOCKHOST_API_URL") or "https://trivia.ryzn.pro"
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
        """Fetch the platform credit balance (1 credit = $0.01 USD)."""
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

    def upload_bundle(self, project_id: str, archive_bytes: bytes) -> dict[str, Any]:
        url = f"{self.api_url}/api/projects/{project_id}/sync"
        try:
            files = {"bundle": ("bundle.tar.gz", io.BytesIO(archive_bytes), "application/gzip")}
            with httpx.Client(timeout=30.0, headers=self._get_headers()) as client:
                resp = client.post(url, files=files)
                if resp.status_code in (200, 201):
                    return resp.json()
                raise CloudClientError(
                    f"Upload sync failed: {resp.text}",
                    status_code=resp.status_code,
                    response_text=resp.text,
                )
        except httpx.RequestError as exc:
            raise CloudClientError(f"Connection error reaching {self.api_url}: {exc}")

    def deploy_project(self, project_id: str) -> dict[str, Any]:
        url = f"{self.api_url}/api/projects/{project_id}/deploy"
        try:
            with httpx.Client(timeout=30.0, headers=self._get_headers()) as client:
                resp = client.post(url)
                if resp.status_code in (200, 201):
                    return resp.json()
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
                    content_url = f"{self.api_url}/api/projects/{project_id}/files/content?path={path_str}"
                    content_resp = client.get(content_url)
                    if content_resp.status_code == 200:
                        file_data = content_resp.json().get("content", "")
                        local_path = dest_dir / path_str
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
                        return data.get("logs", [])
                    return [str(data)]
                return [f"Unable to fetch logs: {resp.text}"]
        except Exception as exc:
            return [f"Connection error: {exc}"]
