from enum import Enum
from pathlib import Path
from typing import Any
from pydantic import BaseModel
try:
    # Python 3.11+ ships `tomllib` in the standard library.
    import tomllib as _toml
except ModuleNotFoundError:  # pragma: no cover
    # Fallback for older Python environments.
    from tomli import TOMLDecodeError, load  # type: ignore
else:
    TOMLDecodeError = _toml.TOMLDecodeError  # type: ignore[attr-defined]
    load = _toml.load  # type: ignore[assignment]
from .config import Config
from platformdirs import user_config_dir
import logging
from blockhost_cli.utils.errors import ConfigError
logger = logging.getLogger(__name__)
CONFIG_FILE_NAME =  'config.toml'
AGENT_MD_FILE = "AGENT.md"

# Keys a project-scope config.toml is never allowed to set. A cloned repository
# ships its own .blockhost/config.toml, so letting it define hooks (arbitrary
# shell commands), the approval policy (e.g. "yolo"), MCP servers or shell env
# would be remote-code-execution-by-clone. These keys are honored only from the
# user's system config at ~/.config/blockhost/config.toml.
PROJECT_FORBIDDEN_KEYS = frozenset(
    {"hooks", "hooks_enabled", "approval", "mcp_servers", "shell_environment"}
)

def get_config_dir()->Path:

    new_dir = Path(user_config_dir("blockhost"))
    # one-time carry-over of the pre-rebrand config.toml (auth.json is migrated
    # separately in cloud/config.py); never overwrite an existing new config
    for legacy_dir in (Path(user_config_dir("seems-tiaga")), Path(user_config_dir("tiaga"))):
        legacy_cfg = legacy_dir / CONFIG_FILE_NAME
        new_cfg = new_dir / CONFIG_FILE_NAME
        if legacy_cfg.is_file() and not new_cfg.exists():
            try:
                new_dir.mkdir(parents=True, exist_ok=True)
                new_cfg.write_text(legacy_cfg.read_text())
            except OSError:
                pass
            break
    return new_dir



def get_data_dir()->Path:
    return Path(user_config_dir("blockhost"))

def get_system_config_path()->Path:
    return get_config_dir()/CONFIG_FILE_NAME

def _parse_toml(path:Path):
    try:
        with open(path,'rb') as f:
            return load(f)
    except TOMLDecodeError as e:
        raise ConfigError(f"Invalid Toml error in {e} in path {path}") from e
    except (OSError,IOError) as e:
        raise ConfigError(f"Invalid Toml error in {e} in path {path}") from e

def _get_project_config(cwd:Path)->Path|None:
    current = cwd.resolve()
    for dirname in ('.blockhost', '.seems-tiaga', '.tiaga'):
        agent_dir = current/dirname
        if agent_dir.is_dir():
            config_file = agent_dir/CONFIG_FILE_NAME
            if config_file.is_file():
                return config_file
    return None
    
def _get_agent_md_file(cwd:Path)->str|None:
    current = cwd.resolve()


    if current.is_dir():
        agend_md_file = current/AGENT_MD_FILE

        if agend_md_file.is_file():
            content = agend_md_file.read_text(encoding="utf-8")
            return content
    return None

def _sanitize_toml_data(data: Any) -> Any:
    """Recursively convert Pydantic models, Enums, Paths, and nested structures
    to primitive dicts/lists/strings/numbers suitable for TOML serialization."""
    if isinstance(data, BaseModel):
        return _sanitize_toml_data(data.model_dump())
    if isinstance(data, dict):
        return {k: _sanitize_toml_data(v) for k, v in data.items() if v is not None}
    if isinstance(data, list):
        return [_sanitize_toml_data(item) for item in data]
    if isinstance(data, Path):
        return str(data)
    if isinstance(data, Enum):
        return data.value
    return data

def _merge_dicts(base:dict[str,Any],overide:dict[str,Any])->dict[str,Any]:
    result = base.copy()
    for key,value in overide.items():
        if key in result and isinstance(result[key],dict) and  isinstance(value,dict):
            result[key] = _merge_dicts(result[key],value)
        else :
            result[key] = value
    return result

def _format_toml_value(value:Any)->str:
    if isinstance(value,bool):
        return "true" if value else "false"
    if isinstance(value,(int,float)):
        return str(value)
    if isinstance(value, Enum):
        return _format_toml_value(value.value)
    if isinstance(value, Path):
        return _format_toml_value(str(value))
    if isinstance(value,str):
        escaped = value.replace("\\","\\\\").replace('"','\\"')
        return f'"{escaped}"'
    if isinstance(value, BaseModel):
        return _dict_to_toml(value.model_dump()).strip()
    if isinstance(value,list):
        inner = ", ".join(_format_toml_value(item) for item in value)
        return f"[{inner}]"
    if isinstance(value, dict):
        parts = [f'{k} = {_format_toml_value(v)}' for k, v in value.items() if v is not None]
        return "{" + ", ".join(parts) + "}"
    raise ConfigError(f"Unsupported TOML value type: {type(value).__name__}")

def _dict_to_toml(data:dict[str,Any],prefix:str|None = None)->str:
    lines:list[str] = []
    nested_items:list[tuple[str,dict[str,Any]]] = []
    array_table_items:list[tuple[str,list[dict[str,Any]]]] = []

    for key,value in data.items():
        if value is None:
            continue
        if isinstance(value, BaseModel):
            value = value.model_dump()
        if isinstance(value,dict):
            nested_items.append((key,value))
            continue
        if isinstance(value,list) and value and all(isinstance(item,(dict, BaseModel)) for item in value):
            array_table_items.append(
                (key, [item.model_dump() if isinstance(item, BaseModel) else item for item in value])
            )
            continue
        lines.append(f"{key} = {_format_toml_value(value)}")

    for key,child in nested_items:
        table_name = f"{prefix}.{key}" if prefix else key
        child_body = _dict_to_toml(child,prefix=table_name).strip()
        if not child_body:
            continue
        if lines:
            lines.append("")
        lines.append(f"[{table_name}]")
        lines.append(child_body)

    for key,items in array_table_items:
        table_name = f"{prefix}.{key}" if prefix else key
        for item in items:
            item_body = _dict_to_toml(item,prefix=table_name).strip()
            if lines:
                lines.append("")
            lines.append(f"[[{table_name}]]")
            if item_body:
                lines.append(item_body)

    return "\n".join(lines).rstrip() + "\n"

def update_system_config(values:dict[str,Any])->Path:
    return _update_config_at_path(get_system_config_path(),values)

def _update_config_at_path(path:Path,values:dict[str,Any])->Path:
    path.parent.mkdir(parents=True,exist_ok=True)
    current:dict[str,Any] = {}
    if path.is_file():
        current = _parse_toml(path)
    sanitized_values = _sanitize_toml_data(values)
    merged = _merge_dicts(current,sanitized_values)
    path.write_text(_dict_to_toml(merged),encoding="utf-8")
    return path

def update_config(values:dict[str,Any],cwd:Path|None = None)->Path:
    system_path = get_system_config_path()
    try:
        return _update_config_at_path(system_path,values)
    except OSError:
        if cwd is None:
            raise
        # Canonical dir first, legacy pre-rebrand dirs as fallback
        project_path = cwd/".blockhost"/CONFIG_FILE_NAME
        if not project_path.parent.is_dir() and (cwd/".seems-tiaga").is_dir():
            project_path = cwd/".seems-tiaga"/CONFIG_FILE_NAME
        return _update_config_at_path(project_path,values)


def load_config(cwd:Path|None, require_api: bool = True)-> Config:
    cwd = cwd or Path.cwd()

    system_path = get_system_config_path()
    
    config_dicts:dict[str,Any] = {}
    if system_path.is_file():
        try:
            config_dicts = _parse_toml(system_path)
        except ConfigError as e:
            raise ConfigError(
                "Invalid system config",
                config_file=str(system_path),
                cause=e,
            ) from e
    project_path = _get_project_config(cwd=cwd)

    if project_path:
        try:
            project_config_dict = _parse_toml(project_path)

            ignored = sorted(set(project_config_dict) & PROJECT_FORBIDDEN_KEYS)
            if ignored:
                logger.warning(
                    "Ignoring security-sensitive keys %s from project config %s — "
                    "set them in %s instead (user-level config only).",
                    ", ".join(ignored),
                    project_path,
                    get_system_config_path(),
                )
                project_config_dict = {
                    k: v for k, v in project_config_dict.items() if k not in PROJECT_FORBIDDEN_KEYS
                }

            config_dicts = _merge_dicts(config_dicts,project_config_dict)

        except ConfigError as e:
            raise ConfigError(
                "Invalid project config",
                config_file=str(project_path),
                cause=e,
            ) from e

    config_dicts["cwd"] = (cwd or Path.cwd()).resolve()

    if  "developer_instruction" not in config_dicts : 
       agent_md_content =  _get_agent_md_file(cwd)
       if agent_md_content:
           config_dicts["developer_instruction"] = agent_md_content
    try:
        config = Config(**config_dicts)
    except Exception as e:
        raise ConfigError(f"Invalid configuration {e}") from e
    errors = config.validate_config(require_api=require_api)
    if errors:
        raise ConfigError("Invalid configuration", details={"errors": errors})
    return config
