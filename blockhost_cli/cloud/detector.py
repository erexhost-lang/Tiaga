from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass
class FrameworkPreset:
    name: str
    display_name: str
    entrypoint: str
    start_command: str
    build_command: str | None = None
    default_port: int = 8000
    description: str = ""


PRESETS: dict[str, FrameworkPreset] = {
    "xania": FrameworkPreset(
        name="xania",
        display_name="Xania (Python Fullstack Component Framework)",
        entrypoint="main:app",
        start_command="uvicorn main:app --host 0.0.0.0 --port $PORT",
        build_command="pip install -r requirements.txt",
        default_port=8000,
        description="Reactive Python fullstack framework with server-side rendering and client reactivity",
    ),
    "fastapi": FrameworkPreset(
        name="fastapi",
        display_name="FastAPI (Python REST/Async API)",
        entrypoint="main:app",
        start_command="uvicorn main:app --host 0.0.0.0 --port $PORT",
        build_command="pip install -r requirements.txt",
        default_port=8000,
        description="High-performance async Python web API framework",
    ),
    "nextjs": FrameworkPreset(
        name="nextjs",
        display_name="Next.js (React Framework)",
        entrypoint="package.json",
        start_command="npm start",
        build_command="npm run build",
        default_port=3000,
        description="Production React framework with SSR and API routes",
    ),
    "static_site": FrameworkPreset(
        name="static_site",
        display_name="Static Site (HTML / JS / CSS)",
        entrypoint="index.html",
        start_command="",
        build_command=None,
        default_port=80,
        description="Static frontend files served via lightweight web server",
    ),
}


def detect_framework(source_dir: Path) -> FrameworkPreset:
    source_dir = source_dir.resolve()

    # 1. Check blockhost.toml if exists
    manifest_path = source_dir / "blockhost.toml"
    if manifest_path.exists():
        try:
            try:
                import tomllib
            except ImportError:
                import tomli as tomllib  # type: ignore

            data = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
            fw = data.get("project", {}).get("framework", "").lower()
            if fw in PRESETS:
                return PRESETS[fw]
        except Exception:
            pass

    # 2. Check for Xania imports in python files
    for py_file in source_dir.glob("*.py"):
        try:
            content = py_file.read_text(encoding="utf-8", errors="ignore")
            if "import xania" in content or "from xania" in content:
                return PRESETS["xania"]
        except Exception:
            pass

    # 3. Check for Next.js in package.json
    pkg_json = source_dir / "package.json"
    if pkg_json.exists():
        try:
            data = json.loads(pkg_json.read_text(encoding="utf-8"))
            deps = {**data.get("dependencies", {}), **data.get("devDependencies", {})}
            if "next" in deps:
                return PRESETS["nextjs"]
        except Exception:
            pass

    # 4. Check for FastAPI in python files or requirements
    req_file = source_dir / "requirements.txt"
    if req_file.exists():
        try:
            req_text = req_file.read_text(encoding="utf-8", errors="ignore").lower()
            if "xania" in req_text:
                return PRESETS["xania"]
            if "fastapi" in req_text:
                return PRESETS["fastapi"]
        except Exception:
            pass

    for py_file in source_dir.glob("*.py"):
        try:
            content = py_file.read_text(encoding="utf-8", errors="ignore")
            if "import fastapi" in content or "from fastapi" in content:
                return PRESETS["fastapi"]
        except Exception:
            pass

    # 5. Check for Static site
    if (source_dir / "index.html").exists():
        return PRESETS["static_site"]

    # Default fallback: Xania for Python projects, or FastAPI
    has_python = any(source_dir.glob("*.py"))
    return PRESETS["xania"] if has_python else PRESETS["static_site"]
