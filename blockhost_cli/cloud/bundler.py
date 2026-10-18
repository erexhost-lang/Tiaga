from __future__ import annotations

import fnmatch
import io
import os
import tarfile
from dataclasses import dataclass
from pathlib import Path

# ── Strict Built-in Ignore Hierarchy ──────────────────────────────────────────
DEFAULT_BLOCKIGNORE_PATTERNS = [
    # VCS
    ".git",
    ".git/**",
    ".gitignore",
    ".hg",
    ".svn",
    # Virtualenvs & Package Managers
    ".venv",
    ".venv/**",
    "venv",
    "venv/**",
    "env",
    "env/**",
    "node_modules",
    "node_modules/**",
    # Python Caches & Compiled files
    "__pycache__",
    "__pycache__/**",
    "*.pyc",
    "*.pyo",
    "*.pyd",
    ".pytest_cache",
    ".pytest_cache/**",
    ".mypy_cache",
    ".mypy_cache/**",
    ".ruff_cache",
    ".ruff_cache/**",
    # Databases & Heavy State
    "*.sqlite",
    "*.sqlite3",
    "*.db",
    "*.db-journal",
    "*.db-wal",
    "*.db-shm",
    # Secrets & Env Files (Never leaked to cloud bundle)
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "*.crt",
    # CLI Meta
    ".blockhost",
    ".blockhost/**",
    ".tiaga",
    ".tiaga/**",
    # IDE & System
    ".idea",
    ".idea/**",
    ".vscode",
    ".vscode/**",
    ".DS_Store",
    "Thumbs.db",
    # Build artifacts
    "dist",
    "dist/**",
    "build",
    "build/**",
    "*.egg-info",
    "*.egg-info/**",
    ".next",
    ".next/**",
    "out",
    "out/**",
]


@dataclass
class BundleResult:
    archive_bytes: bytes
    file_count: int
    uncompressed_size: int
    compressed_size: int
    files: list[str]

    @property
    def human_compressed_size(self) -> str:
        size = float(self.compressed_size)
        for unit in ("B", "KB", "MB", "GB"):
            if size < 1024.0:
                return f"{size:.1f} {unit}"
            size /= 1024.0
        return f"{size:.1f} TB"


def _load_ignore_file(file_path: Path) -> list[str]:
    patterns: list[str] = []
    if file_path.exists():
        try:
            for line in file_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line and not line.startswith("#"):
                    patterns.append(line)
        except Exception:
            pass
    return patterns


def is_ignored(rel_path: str, patterns: list[str]) -> bool:
    rel_path = rel_path.replace("\\", "/")
    parts = rel_path.split("/")

    # Always preserve .env.example as a safe template file
    if parts[-1] == ".env.example":
        return False

    for pattern in patterns:
        pattern = pattern.replace("\\", "/").rstrip("/")

        # Direct name match anywhere in hierarchy
        if any(fnmatch.fnmatch(part, pattern) for part in parts):
            return True

        # Relative path match
        if fnmatch.fnmatch(rel_path, pattern) or fnmatch.fnmatch(rel_path, f"{pattern}/*"):
            return True

    return False


def create_source_bundle(
    source_dir: Path,
    max_size_mb: int = 100,
) -> BundleResult:
    """
    Creates an in-memory .tar.gz archive of source_dir respecting
    DEFAULT_BLOCKIGNORE_PATTERNS and local .blockignore/.gitignore files.
    """
    source_dir = source_dir.resolve()
    if not source_dir.exists() or not source_dir.is_dir():
        raise ValueError(f"Source directory does not exist: {source_dir}")

    # Compile ignore patterns
    patterns = list(DEFAULT_BLOCKIGNORE_PATTERNS)
    patterns.extend(_load_ignore_file(source_dir / ".gitignore"))
    patterns.extend(_load_ignore_file(source_dir / ".blockignore"))

    buffer = io.BytesIO()
    file_count = 0
    uncompressed_size = 0
    bundled_files: list[str] = []

    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for root, dirs, files in os.walk(source_dir):
            rel_root = os.path.relpath(root, source_dir)
            if rel_root == ".":
                rel_root = ""

            # Filter out ignored directories in-place to prevent traversing them
            dirs_to_keep = []
            for d in dirs:
                dir_rel = os.path.normpath(os.path.join(rel_root, d)).replace("\\", "/")
                if not is_ignored(dir_rel, patterns):
                    dirs_to_keep.append(d)
            dirs[:] = dirs_to_keep

            for f in files:
                file_rel = os.path.normpath(os.path.join(rel_root, f)).replace("\\", "/")
                if is_ignored(file_rel, patterns):
                    continue

                full_path = Path(root) / f
                if full_path.is_symlink():
                    # Only keep symlinks that resolve inside the workspace. An
                    # external target becomes an arbitrary file read/write
                    # primitive when the archive is extracted server-side.
                    try:
                        resolved_target = full_path.resolve()
                        if not resolved_target.is_relative_to(source_dir):
                            continue
                        target_rel = resolved_target.relative_to(source_dir).as_posix()
                        if is_ignored(target_rel, patterns):
                            continue
                    except OSError:
                        continue

                try:
                    stat = full_path.stat()
                    uncompressed_size += stat.st_size
                    tar.add(str(full_path), arcname=file_rel, recursive=False)
                    bundled_files.append(file_rel)
                    file_count += 1
                except Exception:
                    pass

    archive_data = buffer.getvalue()
    compressed_size = len(archive_data)

    max_bytes = max_size_mb * 1024 * 1024
    if compressed_size > max_bytes:
        raise ValueError(
            f"Bundle size ({compressed_size / 1024 / 1024:.1f} MB) exceeds maximum limit of {max_size_mb} MB. "
            "Please add large files or media to .blockignore."
        )

    return BundleResult(
        archive_bytes=archive_data,
        file_count=file_count,
        uncompressed_size=uncompressed_size,
        compressed_size=compressed_size,
        files=bundled_files,
    )
