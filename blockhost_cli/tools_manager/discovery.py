from __future__ import annotations

from blockhost_cli.config.config import Config
from blockhost_cli.tools_manager.layers.discovery import ToolDiscoveryManager
from blockhost_cli.tools_manager.registry import ToolRegistry


class ToolDiscoveryManger(ToolDiscoveryManager):
    """
    Backward-compatible alias for old typo'd class name.
    """

    def __init__(self, config: Config, registry: ToolRegistry):
        super().__init__(config=config, catalog=registry.catalog)


__all__ = [
    "ToolDiscoveryManger",
    "ToolDiscoveryManager",
]
