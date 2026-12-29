"""Lazy imports for optional features."""

from importlib import import_module
from types import ModuleType

from .exceptions import MissingDependencyError


def require(module: str, extra: str) -> ModuleType:
    try:
        return import_module(module)
    except ImportError as exc:
        raise MissingDependencyError(
            f"Cannot import {module}. Install the '{extra}' extra with python -m pip install 'erdoterkep-client[{extra}]'"
        ) from exc
