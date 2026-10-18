from pathlib import Path

def resolve_path(base: str | Path, path: str | Path) -> Path:
    path = Path(path)
    if path.is_absolute():
        return path.resolve()
    return (Path(base).resolve() / path).resolve()
def display_path_relative_to_cwd(path:str,cwd:Path|None)->str:
    try:
        p = Path(path)
    except Exception as e:
        return str(path)
    if cwd:
        try:
            return str(p.relative_to(cwd))
        except :
            pass
    return str(p)


def is_binary(path:str|Path):
    try:
        with open(path,'rb') as f:
            chunk = f.read(8192)
            return b"\x00" in chunk
    except (OSError,IOError):
        return False
def ensure_parent_directory(path:str|Path):
    path = Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)

    return path


def compute_tree_hash(dir_path: str | Path) -> str:
    """Compute deterministic SHA-256 hash of non-ignored files in directory."""
    import hashlib
    import os

    dir_path = Path(dir_path).resolve()
    if not dir_path.exists() or not dir_path.is_dir():
        return ""

    hasher = hashlib.sha256()
    file_entries = []
    ignored_dirs = {".git", "node_modules", ".venv", "venv", "__pycache__", ".blockhost", ".next", "dist", ".pytest_cache"}

    for root, dirs, files in os.walk(dir_path):
        dirs[:] = [d for d in dirs if d not in ignored_dirs]
        for f in sorted(files):
            if f in {".DS_Store", "Thumbs.db"} or f.endswith((".pyc", ".pyo")):
                continue
            full_path = Path(root) / f
            rel_path = full_path.relative_to(dir_path).as_posix()
            file_entries.append((rel_path, full_path))

    for rel_path, full_path in sorted(file_entries, key=lambda x: x[0]):
        hasher.update(rel_path.encode("utf-8"))
        try:
            hasher.update(full_path.read_bytes())
        except OSError:
            pass

    return hasher.hexdigest()

