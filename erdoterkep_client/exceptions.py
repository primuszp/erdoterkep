"""Exception hierarchy for erdoterkep_client.

Every exception raised by this package derives from :class:`ErdoterkepError`
so callers can catch it with a single ``except ErdoterkepError`` if they want
to distinguish library errors from unrelated bugs. Each subclass also derives
from the closest built-in exception type (``KeyError``, ``ValueError``,
``RuntimeError``) that earlier versions of this package raised, so existing
``except ValueError`` / ``except RuntimeError`` call sites keep working
unchanged.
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
