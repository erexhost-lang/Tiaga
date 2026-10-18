from __future__ import annotations

import os
import socket
import subprocess
import sys
from pathlib import Path
from rich.console import Console
from rich.panel import Panel

from blockhost_cli.cloud.config import get_linked_project
from blockhost_cli.cloud.detector import detect_framework

console = Console()


def is_port_in_use(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((host, port)) == 0


def find_free_port(start_port: int = 8000, max_tries: int = 50, host: str = "127.0.0.1") -> int:
    for port in range(start_port, start_port + max_tries):
        if not is_port_in_use(port, host):
            return port
    # Fallback to OS-assigned port
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("", 0))
        return s.getsockname()[1]


def run_dev(cwd: Path, requested_port: int | None = None, reload: bool = True) -> None:
    cwd = cwd.resolve()
    linked = get_linked_project(cwd)
    preset = detect_framework(cwd)

    # 1. Determine Port with Collision Guard
    preferred_port = requested_port
    if not preferred_port:
        env_port = os.getenv("PORT")
        if env_port:
            try:
                preferred_port = int(env_port)
            except ValueError:
                pass

    if not preferred_port:
        preferred_port = linked.port if linked else preset.default_port
        if preset.name == "static_site" and preferred_port == 80:
            preferred_port = 8000

    if is_port_in_use(preferred_port):
        free_port = find_free_port(start_port=preferred_port + 1)
        console.print(f"[yellow]⚠ Port {preferred_port} is currently in use.[/yellow]")
        console.print(f"[bold cyan]⚡ Dynamically allocated free port: {free_port}[/bold cyan]")
        port = free_port
    else:
        port = preferred_port

    # 2. Determine Entrypoint
    entrypoint = linked.entrypoint if linked else preset.entrypoint
    proj_name = linked.project_name if linked else cwd.name
    cloud_domain = f"https://{proj_name.lower().replace('_', '-')}.blockhost.io"

    # 3. Print Dev Dashboard Banner
    body = (
        f"[bold white]Project:[/bold white]      [cyan]{proj_name}[/cyan] [dim]({preset.display_name})[/dim]\n"
        f"[bold white]Local URL:[/bold white]    [bold green]http://127.0.0.1:{port}[/bold green]\n"
        f"[bold white]Cloud URL:[/bold white]    [blue]{cloud_domain}[/blue]\n"
        f"[bold white]Hot Reload:[/bold white]   [green]Active[/green] [dim](watching workspace)[/dim]"
    )
    console.print(Panel(body, title="[bold cyan]▲ Blockhost Dev Server[/bold cyan]", border_style="cyan"))

    # 4. Set PORT env variable and run
    env = os.environ.copy()
    env["PORT"] = str(port)

    # Check if Next.js, static_site, or Python ASGI
    if preset.name == "nextjs" and (cwd / "package.json").exists():
        cmd = ["npm", "run", "dev", "--", "-p", str(port)]
    elif preset.name == "static_site":
        cmd = [sys.executable, "-m", "http.server", str(port)]
    else:
        # Python / Xania / FastAPI
        module_app = entrypoint
        if ":" not in module_app:
            module_app = "main:app"
        cmd = [sys.executable, "-m", "uvicorn", module_app, "--port", str(port)]
        if reload:
            cmd.append("--reload")

    try:
        subprocess.run(cmd, cwd=str(cwd), env=env)
    except KeyboardInterrupt:
        console.print("\n[dim]Stopped dev server.[/dim]")
