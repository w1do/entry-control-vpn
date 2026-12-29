from __future__ import annotations

import importlib
import pkgutil
from collections.abc import Callable, Iterable

from app.mcp.registry import McpToolRegistry


def _iter_tool_modules() -> Iterable[pkgutil.ModuleInfo]:
    modules = [
        info
        for info in pkgutil.iter_modules(__path__, f"{__name__}.")
        if info.name.rsplit(".", 1)[-1] != "__init__"
        and not info.name.rsplit(".", 1)[-1].startswith("_")
    ]
    return sorted(modules, key=lambda info: (info.name.rsplit(".", 1)[-1] != "capabilities", info.name))


def build_default_registry() -> McpToolRegistry:
    registry = McpToolRegistry()
    for info in _iter_tool_modules():
        module = importlib.import_module(info.name)
        register = getattr(module, "register", None)
        if callable(register):
            register_fn: Callable[[McpToolRegistry], None] = register
            register_fn(registry)
    return registry
