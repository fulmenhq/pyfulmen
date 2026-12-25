"""Lazy import guard for the optional ``pyfulmen[signals]`` dependency (``sysprims``)."""

from __future__ import annotations

from types import ModuleType

_INSTALL_HINT = (
    "pyfulmen.signals requires the optional 'signals' extra (sysprims). "
    "Install it with: pip install 'pyfulmen[signals]'"
)


def require_sysprims() -> ModuleType:
    """Import and return ``sysprims``, raising a clear ``ImportError`` if missing."""
    try:
        import sysprims
    except ImportError as exc:
        raise ImportError(_INSTALL_HINT) from exc
    return sysprims
