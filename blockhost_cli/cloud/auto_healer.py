from __future__ import annotations

import re
from pathlib import Path
from rich.console import Console

console = Console()

PACKAGE_ALIASES: dict[str, str] = {
    "jose": "python-jose",
    "jwt": "pyjwt",
    "dotenv": "python-dotenv",
    "bs4": "beautifulsoup4",
    "cv2": "opencv-python",
    "PIL": "pillow",
    "yaml": "pyyaml",
    "sklearn": "scikit-learn",
}


VALID_PYPI_NAME = re.compile(r"^[a-zA-Z0-9]([a-zA-Z0-9_\-\.]*[a-zA-Z0-9])?$")

# Standard library and internal modules that must NEVER be installed from PyPI
BANNED_PACKAGES: set[str] = {
    "sys", "os", "posix", "nt", "subprocess", "shutil", "ctypes", "builtins",
    "pty", "socket", "math", "time", "json", "re", "threading", "multiprocessing",
    "asyncio", "typing", "pathlib", "itertools", "functools", "collections",
    "importlib", "gc", "dis", "traceback", "inspect", "platform", "signal",
    "pickle", "marshal", "copy", "errno", "io", "string", "struct", "unittest",
}


def sanitize_package_name(pkg: str) -> str | None:
    cleaned = pkg.strip().lower()
    if cleaned in BANNED_PACKAGES:
        return None
    if len(cleaned) <= 100 and VALID_PYPI_NAME.match(cleaned) and not cleaned.startswith("-"):
        return cleaned
    return None


class AutoHealer:
    MAX_ATTEMPTS = 2

    def __init__(self, cwd: Path):
        self.cwd = cwd.resolve()
        self.attempts = 0

    def can_attempt(self) -> bool:
        return self.attempts < self.MAX_ATTEMPTS

    def diagnose_and_suggest_fix(self, error_log: str) -> dict[str, str] | None:
        if not self.can_attempt():
            console.print("\n[yellow]⚠ Maximum auto-healing attempts reached (2/2). Stopping automated retry.[/yellow]")
            return None

        # 1. Regex check for Missing Python Module
        match = re.search(r"ModuleNotFoundError:\s+No module named ['\"]([^'\"]+)['\"]", error_log)
        if match:
            raw_module = match.group(1).split(".")[0]
            pkg_name = PACKAGE_ALIASES.get(raw_module, raw_module)
            clean_name = sanitize_package_name(pkg_name)
            if not clean_name:
                console.print(f"[yellow]⚠ AutoHealer detected module '{raw_module}' but rejected package name as unsafe.[/yellow]")
                return None

            return {
                "type": "missing_package",
                "package": clean_name,
                "description": f"Missing Python package '{clean_name}' imported by your application.",
                "action": f"Append '{clean_name}' to requirements.txt",
            }

        # 2. Syntax Error
        syntax_match = re.search(r"SyntaxError:\s+(.+?)\s+on line\s+(\d+)", error_log)
        if syntax_match:
            msg, line = syntax_match.group(1), syntax_match.group(2)
            return {
                "type": "syntax_error",
                "description": f"Python SyntaxError on line {line}: {msg}",
                "action": "Manual fix required",
            }

        return None

    def apply_package_fix(self, package_name: str) -> bool:
        clean_name = sanitize_package_name(package_name)
        if not clean_name:
            console.print(f"[bold red]✗ Refusing to patch requirements.txt: unsafe package name '{package_name}'[/bold red]")
            return False

        req_path = self.cwd / "requirements.txt"
        package_line = clean_name

        try:
            existing = ""
            if req_path.exists():
                existing = req_path.read_text(encoding="utf-8")
                existing_pkgs = set()
                for raw_line in existing.splitlines():
                    line_no_comment = raw_line.split("#", 1)[0].strip()
                    if not line_no_comment or line_no_comment.startswith("-"):
                        continue
                    pkg_token = re.split(r"[=<>!~;\[\s@]", line_no_comment, maxsplit=1)[0].strip().lower()
                    if pkg_token:
                        existing_pkgs.add(pkg_token)
                if package_line.lower() in existing_pkgs:
                    return False  # Already present

            with open(req_path, "a", encoding="utf-8") as f:
                if existing and not existing.endswith("\n"):
                    f.write("\n")
                f.write(f"{package_line}\n")

            self.attempts += 1
            console.print(f"[bold green]✔[/bold green] Added [cyan]{package_line}[/cyan] to [dim]requirements.txt[/dim] (Attempt {self.attempts}/{self.MAX_ATTEMPTS})")
            return True
        except Exception as exc:
            console.print(f"[bold red]✗ Failed to update requirements.txt:[/bold red] {exc}")
            return False
