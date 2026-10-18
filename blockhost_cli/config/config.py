from __future__ import annotations
from enum import Enum
import os
from pathlib import Path
from typing import Any

from pydantic import BaseModel,Field, model_validator

BLOCKHOST_MODELS: list[tuple[str, str]] = [
    ("openrouter/free", "Auto Free Router — Zero-cost auto-routed tool-capable model"),
    ("nvidia/nemotron-3-super-120b-a12b:free", "Nemotron 3 Super 120B (Free) — NVIDIA 120B MoE coding & agentic model"),
    ("anthropic/claude-3.5-sonnet", "Claude 3.5 Sonnet — Best all-around coding & architecture"),
    ("anthropic/claude-3.7-sonnet", "Claude 3.7 Sonnet — Extended thinking & complex refactors"),
    ("openai/gpt-4o", "GPT-4o — Fast multimodal & full-stack generation"),
    ("openai/gpt-4o-mini", "GPT-4o Mini — Ultra-fast lightweight edits"),
    ("deepseek/deepseek-chat", "DeepSeek V3 — High-efficiency code generation"),
    ("deepseek/deepseek-r1", "DeepSeek R1 — Deep reasoning & debugging"),
    ("meta-llama/llama-3.3-70b-instruct", "Llama 3.3 70B — Fast open-weights instruct model"),
    ("qwen/qwen-2.5-coder-32b-instruct", "Qwen 2.5 Coder 32B — Specialized code generation"),
]

BLOCKHOST_MODEL_IDS: frozenset[str] = frozenset(m[0] for m in BLOCKHOST_MODELS)
DEFAULT_BLOCKHOST_MODEL = "openrouter/free"


def is_blockhost_model(model_name: str | None) -> bool:
    if not model_name:
        return False
    cleaned = model_name.strip()
    if cleaned.startswith("openrouter/") and cleaned != "openrouter/free":
        cleaned = cleaned[len("openrouter/"):]
    return cleaned in BLOCKHOST_MODEL_IDS or model_name.strip() in BLOCKHOST_MODEL_IDS


class ModelConfig(BaseModel):
    name:str = ""
    temperature:float = Field(default=1,le=2.00,gt=0.00)
    context_window:int|None = 160_000


class CustomModelConfig(BaseModel):
    """Stores the user's BYOK ('Your Models') configuration so switching to a
    Blockhost platform model never overwrites their custom credentials."""
    name: str = ""
    api_key: str = ""
    base_url: str = ""

    def is_configured(self) -> bool:
        return bool(self.name and self.name.strip())

class ShellEnvironmentPolicy(BaseModel):
    ignore_default_excludes:bool = False
    excludes_patterns: list[str] = Field(
    default_factory=lambda: ["*KEY*", "*TOKEN*", "*SECRET*"]
)
    set_vars:dict[str,str] = Field(default_factory=dict)


class MCPServersConfig(BaseModel):
    enabled:bool = True
    startup_timeout_seconds:float = 10 
    command:str|None =None
    args:list[str] = Field(default_factory=list)
    env:dict[str,str] = Field(default_factory=dict)
    cwd:Path|None = None

    url:str|None = None


    @model_validator(mode="after")
    def validate_transport(self)->MCPServersConfig:
        has_command = self.command is not None
        has_url = self.url is not None

        if not has_command and not has_url:
            raise ValueError(f"MCP server should have either command (stdio) or url(hhtp/sse)")
        if has_url and has_command:
            raise ValueError(f"MCP server should not have both command (stdio) and url(hhtp/sse) ")
        
        return self


class ApprovalPolicy(str,Enum):
    ON_REQUEST = "on_request"
    ON_FAILURE = 'on_failure'
    AUTO = 'auto'
    AUTO_EDIT = 'auto_edit'
    NEVER="never"
    YOLO="yolo"

class AgentMode(str, Enum):
    """Interactive agent modes (switchable at runtime, e.g. shift+tab or /mode).

    BUILD – normal operation: tools run according to the approval policy.
    PLAN  – read-only research mode: mutating tools are blocked and the model
            is instructed to present an implementation plan instead of edits.
    """
    BUILD = "build"
    PLAN = "plan"

class HookTrigger(str, Enum):
    BEFORE_AGENT = "before_agent"
    AFTER_AGENT = "after_agent"
    BEFORE_TOOL = "before_tool"
    AFTER_TOOL = "after_tool"
    ON_ERROR = "on_error"


class HookConfig(BaseModel):
    name: str
    trigger: HookTrigger
    command: str | None = None  # python3 tests.py
    script: str | None = None  # *.sh
    timeout_sec: float = 30
    enabled: bool = True

    @model_validator(mode="after")
    def validate_hook(self) -> HookConfig:
        if not self.command and not self.script:
            raise ValueError("Hook must either have 'command' or 'script'")
        return self



class VoiceConfig(BaseModel):
    enabled: bool = False
    groq_api_key: str | None = None          
    openai_api_key: str | None = None        
    openai_tts_voice: str = "alloy"         
    openai_tts_model: str = "tts-1"         
    wake_word_model: str = "hey tiaga"     
    wake_word_threshold: float = 0.5         
    vad_silence_threshold: float = 0.8       
    vad_aggressiveness: int = 2              

class Config(BaseModel):
    voice: VoiceConfig = Field(default_factory=VoiceConfig)
    model:ModelConfig = Field(default_factory=ModelConfig)
    custom_model: CustomModelConfig = Field(default_factory=CustomModelConfig)
    custom_models: list[CustomModelConfig] = Field(default_factory=list)
    model_source: str = Field(default="auto")  # "blockhost" | "custom" | "auto"
    api_key_value:str|None = Field(default="set_api_key",alias="api_key")
    base_url_value:str|None = Field(default="set_base_url",alias="base_url")
    cwd:Path = Field(default_factory=Path.cwd)
    shell_environment:ShellEnvironmentPolicy = Field(default_factory=ShellEnvironmentPolicy)
    hooks_enabled:bool = False
    hooks: list[HookConfig] = Field(default_factory=list)
    approval:ApprovalPolicy = ApprovalPolicy.ON_REQUEST
    agent_mode:AgentMode = AgentMode.BUILD
    mcp_servers:dict[str,MCPServersConfig] = Field(...,default_factory=dict) 
    max_turns:int = 50
    max_output_tokens:int = 50000
    allowed_tools:list[str]|None = Field(
        default=None,
        description="If set, only these tools will be available for the agent",
    )

    developer_instruction:str|None = None
    user_instruction:str|None = None

    debug:bool  = True

    @model_validator(mode="after")
    def _sync_custom_model_slot(self) -> Config:
        """If legacy api_key/base_url/model are set and custom_model is empty,
        mirror them into custom_model so 'Your Models' is populated automatically.
        Also sync custom_models list with custom_model so multiple models are preserved."""
        has_legacy_key = bool(self.api_key_value and self.api_key_value != "set_api_key")
        has_legacy_url = bool(self.base_url_value and self.base_url_value != "set_base_url")
        if not self.custom_model.is_configured() and (has_legacy_key or has_legacy_url) and self.model.name:
            if not is_blockhost_model(self.model.name) or self.model_source == "custom":
                self.custom_model = CustomModelConfig(
                    name=self.model.name,
                    api_key=self.api_key_value if has_legacy_key else "",
                    base_url=self.base_url_value if has_legacy_url else "",
                )
        if self.custom_model.is_configured():
            if not any(m.name.strip().lower() == self.custom_model.name.strip().lower() for m in self.custom_models if m.name):
                self.custom_models.append(self.custom_model)
        elif self.custom_models:
            matched = self.find_custom_model(self.model.name) if self.model.name else None
            if matched:
                self.custom_model = matched
            else:
                for m in self.custom_models:
                    if m.is_configured():
                        self.custom_model = m
                        break
        if not self.model.name and self.custom_model.is_configured() and self.model_source == "custom":
            self.model.name = self.custom_model.name
        return self

    def get_custom_models(self) -> list[CustomModelConfig]:
        """Return all unique configured custom models."""
        result: list[CustomModelConfig] = []
        seen: set[str] = set()
        for m in self.custom_models:
            if m.is_configured() and m.name.strip().lower() not in seen:
                seen.add(m.name.strip().lower())
                result.append(m)
        if self.custom_model.is_configured() and self.custom_model.name.strip().lower() not in seen:
            result.append(self.custom_model)
        return result

    def upsert_custom_model(self, model: CustomModelConfig) -> None:
        """Add or update a custom model by name and make it active."""
        if not model.name:
            return
        self.custom_model = model
        existing_idx = next(
            (i for i, m in enumerate(self.custom_models) if m.name.strip().lower() == model.name.strip().lower()),
            None,
        )
        if existing_idx is not None:
            self.custom_models[existing_idx] = model
        else:
            self.custom_models.append(model)

    def remove_custom_model(self, model_name: str) -> bool:
        """Remove a custom model by name."""
        target = model_name.strip().lower()
        initial_len = len(self.custom_models)
        self.custom_models = [m for m in self.custom_models if m.name.strip().lower() != target]
        removed = len(self.custom_models) < initial_len
        if self.custom_model.name.strip().lower() == target:
            if self.custom_models:
                self.custom_model = self.custom_models[-1]
            else:
                self.custom_model = CustomModelConfig()
        return removed

    def find_custom_model(self, model_name: str | None) -> CustomModelConfig | None:
        """Find a configured custom model by name."""
        if not model_name:
            return None
        target = model_name.strip().lower()
        alt_target = target[len("openrouter/"):] if target.startswith("openrouter/") else f"openrouter/{target}"
        for m in self.custom_models:
            m_name = m.name.strip().lower()
            if m_name in (target, alt_target):
                return m
        cm_name = self.custom_model.name.strip().lower()
        if cm_name in (target, alt_target):
            return self.custom_model
        return None

    def has_custom_credentials(self) -> bool:
        env_key = os.environ.get("BLOCKHOST_API_KEY") or os.environ.get("TIAGA_API_KEY")
        env_url = os.environ.get("TIAGA_BASE_URL")
        key_ok = bool(env_key) or (self.api_key_value not in (None, "", "set_api_key"))
        url_ok = bool(env_url) or (self.base_url_value not in (None, "", "set_base_url"))
        custom_ok = bool(self.custom_model.is_configured() or any(m.is_configured() for m in self.custom_models))
        return key_ok or url_ok or custom_ok

    def is_using_blockhost_models(self) -> bool:
        """Return True when the active session should use Blockhost's OpenRouter credit key."""
        if self.model_source == "blockhost":
            return True
        if self.model_source == "custom":
            return False
        # If the currently selected model is one of the user's custom models, use custom:
        if self.find_custom_model(self.model_name) is not None:
            return False
        # In "auto" mode: if no custom credentials are set, or if a Blockhost model is selected
        # without an explicit custom key, use Blockhost platform credits.
        if not self.has_custom_credentials():
            return True
        return False

    @property
    def api_key(self)-> str|None:
        val = os.environ.get("BLOCKHOST_API_KEY") or os.environ.get("TIAGA_API_KEY") or self.api_key_value
        if not val or val == "set_api_key":
            return None
        return val

    @api_key.setter
    def api_key(self,value:str|None)->None:
        self.api_key_value = value
        if value is None:
            os.environ.pop("BLOCKHOST_API_KEY", None)
        else:
            os.environ["BLOCKHOST_API_KEY"] = value

    @property
    def base_url(self)->str|None:
        val = os.environ.get("TIAGA_BASE_URL") or self.base_url_value
        if not val or val == "set_base_url":
            return None
        return val

    @base_url.setter
    def base_url(self,value:str|None)->None:
        self.base_url_value = value
        if value is None:
            os.environ.pop("TIAGA_BASE_URL",None)
        else:
            os.environ["TIAGA_BASE_URL"] = value

    @property
    def model_name(self)->str|None:
        return self.model.name
    
    @model_name.setter
    def model_name(self,value:str)->None:
        self.model.name = value

    @property
    def temperature(self)->float:
        return self.model.temperature
    
    @temperature.setter
    def temperature(self,value:float)->None:
        self.model.temperature = value

    
    @property
    def groq_api_key(self) -> str | None:
        return os.environ.get("GROQ_API_KEY") or self.voice.groq_api_key

    @property
    def openai_api_key(self) -> str | None:
        return os.environ.get("OPENAI_API_KEY") or self.voice.openai_api_key


    def validate_config(self, require_api: bool = True) -> list[str]:
        errors:list[str] = []
         
        if require_api:
            has_cloud_auth = False
            try:
                from blockhost_cli.cloud.config import load_auth
                auth = load_auth()
                has_cloud_auth = bool(auth and auth.is_authenticated())
            except Exception:
                pass

            if not has_cloud_auth and not self.has_custom_credentials():
                if not self.api_key or self.api_key == "set_api_key":
                    errors.append('NO API key was found, set TIAGA_API_KEY in environment variable')
                if not self.base_url or self.base_url == "set_base_url":
                    errors.append("NO BASE URL was found, Set TIAGA_BASE_URL in environment variable")
        if not self.cwd.exists():
            errors.append(f"Working directory does not exists at {self.cwd}")
        return errors
    def to_dict(self)->dict[str,Any]:
        return self.model_dump(mode='json')


    
