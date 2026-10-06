from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import questionary
from rich.console import Console

from blockhost_cli.cloud.client import CloudClient, CloudClientError
from blockhost_cli.cloud.config import (
    AuthState,
    LinkedProject,
    clear_auth,
    get_default_api_url,
    load_auth,
    save_auth,
    save_linked_project,
)
from blockhost_cli.cloud.detector import detect_framework

console = Console()

CUSTOM_STYLE = questionary.Style([
    ("qmark", "fg:#00d7d7 bold"),
    ("question", "bold"),
    ("answer", "fg:#5fffd7 bold"),
    ("pointer", "fg:#00d7d7 bold"),
    ("highlighted", "fg:#00ffff bold"),
    ("selected", "fg:#5fffd7"),
    ("separator", "fg:#6c6c6c"),
    ("instruction", "fg:#8a8a8a"),
])


def ensure_authenticated(api_url: str | None = None) -> AuthState:
    auth = load_auth()
    target_api = api_url or (auth.api_url if auth else None) or get_default_api_url()
    client = CloudClient(api_url=target_api, token=auth.access_token if auth else None)

    if auth and auth.is_authenticated():
        try:
            profile = client.get_me()
            auth.name = profile.get("name") or profile.get("nickname") or auth.name
            auth.email = profile.get("email", auth.email)
            auth.api_url = target_api
            return auth
        except CloudClientError as err:
            if err.status_code is None:
                # Transport failure (offline) — the stored tokens are still
                # fine and a login prompt can't succeed either.
                console.print(
                    f"[yellow]! Cannot reach {target_api}. Check your connection and try again.[/yellow]"
                )
                raise SystemExit(1) from err
            if err.status_code in (401, 403):
                # Access token expired or revoked — try the stored refresh
                # token (the server rotates it on use) before forcing re-login.
                if auth.refresh_token:
                    try:
                        refreshed = client.refresh(auth.refresh_token)
                        auth.access_token = refreshed.get("access_token") or auth.access_token
                        auth.refresh_token = refreshed.get("refresh_token") or auth.refresh_token
                        profile = client.get_me()
                        auth.name = profile.get("name") or profile.get("nickname") or auth.name
                        auth.email = profile.get("email", auth.email)
                        auth.api_url = target_api
                        save_auth(auth.access_token, auth.email, auth.name, target_api, auth.refresh_token)
                        return auth
                    except CloudClientError as refresh_err:
                        if refresh_err.status_code in (401, 403):
                            # Refresh token revoked as well — drop the stale
                            # credentials so the next login starts clean.
                            clear_auth()
                            auth = None
                else:
                    clear_auth()
                    auth = None
                if auth is None:
                    console.print(
                        "[yellow]! Your stored login is no longer valid. Please sign in again.[/yellow]"
                    )
            # Other HTTP errors (5xx etc.): fall through to the login prompt.

    console.print("\n[bold cyan]▲ Blockhost CLI[/bold cyan] [dim]• Blockhost Cloud Platform[/dim]")
    console.print("[yellow]! No active login found. Please sign in to your Blockhost account:[/yellow]\n")

    email = questionary.text(
        "Email:",
        validate=lambda text: True if "@" in text else "Please enter a valid email address.",
        style=CUSTOM_STYLE,
    ).ask()
    if not email:
        raise SystemExit(1)

    password = questionary.password("Password:", style=CUSTOM_STYLE).ask()
    if not password:
        raise SystemExit(1)

    try:
        with console.status("[cyan]Authenticating...[/cyan]"):
            resp = client.login(email.strip(), password)
    except CloudClientError as err:
        if err.status_code == 403 and "verification_required" in (err.response_text or ""):
            console.print("\n[bold yellow]! Email Verification Required[/bold yellow]")
            console.print(f"[dim]A 6-digit verification code has been sent to {email}.[/dim]\n")
            otp = questionary.text(
                "Enter 6-digit verification code:",
                validate=lambda t: True if len(t.strip()) >= 4 else "Please enter your code.",
                style=CUSTOM_STYLE,
            ).ask()
            if not otp:
                raise SystemExit(1)
            with console.status("[cyan]Verifying code...[/cyan]"):
                try:
                    resp = client.verify_email(email.strip(), otp.strip())
                except CloudClientError as v_err:
                    console.print(f"[bold red]✗ Verification failed:[/bold red] {v_err}")
                    raise SystemExit(1)
        else:
            console.print(f"[bold red]✗ Login failed:[/bold red] {err}")
            raise SystemExit(1)

    token = resp["access_token"]
    refresh_token = resp.get("refresh_token", "")
    profile = client.get_me()
    name = profile.get("name") or profile.get("nickname") or email.split("@")[0]
    save_auth(token, email.strip(), name, target_api, refresh_token)
    console.print(f"[bold green]✔[/bold green] Logged in as [bold white]{name}[/bold white] [dim]<{email}>[/dim]\n")
    return AuthState(access_token=token, email=email, name=name, api_url=target_api, refresh_token=refresh_token)


def prompt_project_setup(cwd: Path, client: CloudClient) -> LinkedProject:
    cwd = cwd.resolve()
    dir_name = cwd.name

    # 1. Confirm setup
    setup = questionary.confirm(
        f"Set up and deploy “{dir_name}”?",
        default=True,
        style=CUSTOM_STYLE,
    ).ask()
    if not setup:
        console.print("[dim]Aborted.[/dim]")
        raise SystemExit(0)

    # 2. Scope
    try:
        me = client.get_me()
        user_name = me.get("name", "Personal")
        email = me.get("email", "")
        scope_display = f"Personal ({user_name} <{email}>)"
    except Exception:
        scope_display = "Personal"

    questionary.select(
        "Which scope do you want to deploy to?",
        choices=[scope_display],
        style=CUSTOM_STYLE,
    ).ask()

    # 3. Link or Create
    action = questionary.select(
        "Link to an existing project or create a new one?",
        choices=[
            "Link to existing project",
            "Create a new project",
        ],
        style=CUSTOM_STYLE,
    ).ask()

    project_id = ""
    project_name = ""

    if action == "Link to existing project":
        with console.status("[cyan]Fetching your projects...[/cyan]"):
            projects = client.list_projects()

        if not projects:
            console.print("[yellow]No existing projects found. Let's create one![/yellow]")
            action = "Create a new project"
        else:
            choices = [
                questionary.Choice(
                    title=f"{p['name']} [dim]({p['id'][:8]}...)[/dim]",
                    value=p,
                )
                for p in projects
            ]
            selected_proj = questionary.select(
                "Which project?",
                choices=choices,
                style=CUSTOM_STYLE,
            ).ask()
            if not selected_proj:
                raise SystemExit(1)
            project_id = selected_proj["id"]
            project_name = selected_proj["name"]

    if action == "Create a new project":
        default_name = re.sub(r"[^a-z0-9_-]+", "-", dir_name.lower()).strip("-") or "my-app"
        new_name = questionary.text(
            "What's your project's name?",
            default=default_name,
            validate=lambda val: (
                True
                if re.match(r"^[a-z0-9_-]{1,64}$", val.strip())
                else "Project name must be 1-64 characters, lowercase alphanumeric with '-' or '_'."
            ),
            style=CUSTOM_STYLE,
        ).ask()
        if not new_name:
            raise SystemExit(1)

        with console.status("[cyan]Creating project on Blockhost Cloud...[/cyan]"):
            created = client.create_project(new_name.strip())
            project_id = created["id"]
            project_name = created["name"]
            console.print(f"[bold green]✔[/bold green] Created project [bold cyan]{project_name}[/bold cyan] [dim]({project_id})[/dim]")

    # 4. Framework Detection
    preset = detect_framework(cwd)
    console.print(f"[bold green]✔[/bold green] Detected framework: [bold cyan]{preset.display_name}[/bold cyan]")

    customize = questionary.confirm(
        "Want to modify deployment settings?",
        default=False,
        style=CUSTOM_STYLE,
    ).ask()

    entrypoint = preset.entrypoint
    port = preset.default_port

    if customize:
        entrypoint = questionary.text("Entrypoint:", default=preset.entrypoint, style=CUSTOM_STYLE).ask() or preset.entrypoint
        port_str = questionary.text("Port:", default=str(preset.default_port), style=CUSTOM_STYLE).ask() or str(preset.default_port)
        try:
            port = int(port_str)
        except ValueError:
            port = preset.default_port

    linked = LinkedProject(
        project_id=project_id,
        project_name=project_name,
        framework=preset.name,
        entrypoint=entrypoint,
        port=port,
        api_url=client.api_url,
    )

    save_linked_project(linked, cwd)
    console.print(f"[bold green]✔[/bold green] Linked directory to [bold cyan]{project_name}[/bold cyan] ([dim].blockhost/project.json[/dim])\n")
    return linked


def prompt_resume_session(project_id: str | None = None) -> str | None:
    from blockhost_cli.agent.persistence import PersistenceManager
    pm = PersistenceManager()
    sessions = pm.list_sessions(project_id=project_id)
    if not sessions:
        console.print("[yellow]! No saved conversations found.[/yellow]")
        return None

    choices = []
    for s in sessions:
        title = s.get("title") or "Untitled Conversation"
        proj = f"[{s.get('project_name')}] " if s.get("project_name") else ""
        turns = f"{s.get('turn_count', 0)} turns"
        updated = s.get("updated_at", "")[:16].replace("T", " ")
        display = f"{proj}{title}  ({turns} · {updated})"
        choices.append(questionary.Choice(title=display, value=s["session_id"]))

    selected = questionary.select(
        "Select a conversation to resume:",
        choices=choices,
        style=CUSTOM_STYLE,
    ).ask()
    return selected

