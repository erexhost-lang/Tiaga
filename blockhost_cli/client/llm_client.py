import asyncio
import json
import logging
from typing import Any, AsyncGenerator

from dotenv import load_dotenv
from os import getenv

from blockhost_cli.config.config import Config, DEFAULT_BLOCKHOST_MODEL, is_blockhost_model
from blockhost_cli.client.providers import create_provider, ProviderConfig, get_provider_capabilities_info
from .response import StreamEvent, StreamEventType, TextDelta, TokenUsage, ToolCall, ToolCallDelta, parse_tool_call_arguments

load_dotenv()
logger = logging.getLogger(__name__)


class LLM_client:
    """Multi-LLM client supporting Blockhost OpenRouter Credits and BYOK custom providers"""

    def __init__(self, config: Config) -> None:
        self.config = config
        self._provider = None
        self._capabilities = None
        self._provider_sig: tuple[Any, ...] | None = None
        self._using_blockhost_openrouter: bool = False
        self._cloud_client: Any = None
        self._bg_tasks: set[asyncio.Task[Any]] = set()

    def _current_config_sig(self) -> tuple[Any, ...]:
        custom_tup = (
            tuple((m.name, m.api_key, m.base_url) for m in self.config.get_custom_models())
            if hasattr(self.config, "get_custom_models")
            else ()
        )
        return (
            self.config.model_name,
            self.config.api_key,
            self.config.base_url,
            getattr(self.config, "model_source", "auto"),
            self.config.custom_model.name if hasattr(self.config, "custom_model") else "",
            self.config.custom_model.api_key if hasattr(self.config, "custom_model") else "",
            self.config.custom_model.base_url if hasattr(self.config, "custom_model") else "",
            custom_tup,
        )

    async def initialize_provider(self) -> None:
        """Initialize the LLM provider, resolving either Blockhost OpenRouter credits or BYOK credentials."""
        try:
            if self._provider is not None:
                try:
                    await self._provider.close()
                except Exception:
                    pass
                self._provider = None

            use_blockhost = self.config.is_using_blockhost_models()
            api_key = self.config.api_key
            base_url = self.config.base_url
            model_name = self.config.model_name
            self._using_blockhost_openrouter = False
            self._cloud_client = None

            if not use_blockhost:
                cm = None
                if hasattr(self.config, "find_custom_model") and model_name:
                    cm = self.config.find_custom_model(model_name)
                if cm is None and hasattr(self.config, "custom_model") and self.config.custom_model.is_configured():
                    cm = self.config.custom_model
                if cm:
                    if not api_key or api_key == "set_api_key":
                        api_key = cm.api_key
                    if not base_url or base_url == "set_base_url":
                        base_url = cm.base_url
                    if not model_name:
                        model_name = cm.name

            # If using Blockhost platform models,
            # resolve the user's dedicated provisioned OpenRouter key from Blockhost
            if use_blockhost:
                api_key = None
                base_url = "https://openrouter.ai/api/v1"
                resolution_error = None
                try:
                    from blockhost_cli.cloud.config import load_auth, get_default_api_url
                    from blockhost_cli.cloud.client import CloudClient

                    auth = load_auth()
                    token = getattr(auth, "access_token", None) or getattr(auth, "token", None) if auth else None
                    if auth and token:
                        cloud_client = CloudClient(api_url=auth.api_url or get_default_api_url(), token=token)
                        or_info = cloud_client.get_openrouter_key()
                        if or_info and or_info.get("api_key"):
                            api_key = or_info["api_key"]
                            base_url = or_info.get("base_url") or "https://openrouter.ai/api/v1"
                            if not model_name or not is_blockhost_model(model_name):
                                model_name = model_name or DEFAULT_BLOCKHOST_MODEL
                            if model_name.startswith("openrouter/") and model_name != "openrouter/free":
                                model_name = model_name[len("openrouter/"):]
                            self.config.model_name = model_name
                            self._using_blockhost_openrouter = True
                            self._cloud_client = cloud_client
                        elif or_info and or_info.get("error"):
                            resolution_error = or_info["error"]
                    else:
                        resolution_error = "Not authenticated with Blockhost. Run 'blockhost login'."
                except Exception as exc:
                    resolution_error = str(exc)
                    logger.debug("Failed to auto-resolve OpenRouter key from Blockhost: %s", exc)

                if not api_key:
                    raise RuntimeError(
                        f"Could not provision OpenRouter key for Blockhost model '{model_name or DEFAULT_BLOCKHOST_MODEL}'. "
                        f"({resolution_error or 'Key unavailable'}). "
                        "Please run 'blockhost login' or check your account credits."
                    )

            if api_key in ("set_api_key", ""):
                api_key = None
            if base_url in ("set_base_url", ""):
                base_url = None

            effective_model = model_name or DEFAULT_BLOCKHOST_MODEL
            provider_config = ProviderConfig(
                api_key=api_key,
                base_url=base_url,
                model_name=effective_model,
                temperature=self.config.temperature,
            )

            self._provider = create_provider(provider_config)
            await self._provider.initialize()

            self._capabilities = get_provider_capabilities_info(
                effective_model,
                base_url or "",
            )
            self._provider_sig = self._current_config_sig()

            logger.info(f"LLM Provider initialized: {self._capabilities['provider']} (model={effective_model})")
        except Exception as e:
            logger.error(f"Failed to initialize LLM provider: {e}")
            raise

    def get_provider(self):
        """Get the current provider (lazy initialization)"""
        if self._provider is None:
            raise RuntimeError("Provider not initialized. Call initialize_provider() first.")
        return self._provider

    def has_capability(self, capability: str) -> bool:
        """Check if the current provider supports a capability"""
        if not self._capabilities:
            return False
        return self._capabilities.get(capability, False)

    async def close_client(self) -> None:
        """Close the provider client"""
        if self._bg_tasks:
            await asyncio.gather(*list(self._bg_tasks), return_exceptions=True)
            self._bg_tasks.clear()
        if self._provider:
            await self._provider.close()
            self._provider = None
            self._provider_sig = None

    async def chat_completion(
        self,
        message: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        stream: bool = True,
        tool_choice: str | None = None,
    ) -> AsyncGenerator[StreamEvent, None]:
        """Execute a chat completion with automatic provider selection and usage reconciliation."""
        # Lazy initialize or hot-reload provider if config changed mid-session
        if self._provider is None or self._provider_sig != self._current_config_sig():
            await self.initialize_provider()

        provider = self.get_provider()

        # Check if provider supports tool calling, warn if not available
        if tools and not self.has_capability("supports_tool_calls"):
            logger.warning(
                f"Tools requested but provider {self._capabilities['provider']} "
                f"does not support tool calling. Tools will be ignored."
            )
            tools = None

        # Pre-flight prompt metering if using Blockhost managed AI
        if self._using_blockhost_openrouter and self._cloud_client is not None:
            effective_model = self.config.model_name or DEFAULT_BLOCKHOST_MODEL
            try:
                await asyncio.to_thread(
                    self._cloud_client.meter_prompt,
                    model=effective_model,
                    is_byok=False,
                    byok_key=None,
                )
            except Exception as e:
                from blockhost_cli.cloud.client import CloudClientError
                if isinstance(e, CloudClientError) and e.status_code == 402:
                    yield StreamEvent(
                        type=StreamEventType.ERROR,
                        error=str(e),
                    )
                    return
                logger.warning("Pre-flight credit check error: %s", e)

        try:
            async for event in provider.chat_completion(message, tools, stream, tool_choice=tool_choice):
                yield event
        finally:
            if self._using_blockhost_openrouter and self._cloud_client is not None:
                try:
                    task = asyncio.create_task(asyncio.to_thread(self._cloud_client.sync_openrouter_usage))
                    self._bg_tasks.add(task)
                    task.add_done_callback(self._bg_tasks.discard)
                except Exception:
                    pass


        
