"""Library errors also inherit the built-in error types used by earlier releases.

Argument, HTTP and filesystem errors retain their native types.
"""

from __future__ import annotations


class ErdoterkepError(Exception):
    """Base class for all errors raised by erdoterkep_client."""


class UnknownLayerError(ErdoterkepError, KeyError):
    """Raised when a layer key, alias, or shortcut cannot be resolved."""


class LayerCapabilityError(ErdoterkepError, ValueError):
    """Raised when a layer does not support the requested WFS/WMS access mode."""


class ResponseFormatError(ErdoterkepError, RuntimeError):
    """Raised when a server response does not match the expected format."""


class MissingDependencyError(ErdoterkepError, RuntimeError):
    """Raised when an optional feature cannot load a required package."""
