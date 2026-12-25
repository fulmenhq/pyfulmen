"""PyFulmen - Python Fulmen libraries for enterprise-scale development.

This package provides templates, processes, and tools for enterprise-scale
development in Python, following the Fulmen ecosystem standards.

Example:
    >>> import pyfulmen
    >>> pyfulmen.__version__  # e.g., '0.3.0'
"""

from __future__ import annotations

import importlib
from importlib.metadata import version as _get_version
from typing import TYPE_CHECKING, Any

__version__ = _get_version("pyfulmen")

# Export public API
__all__ = [
    "__version__",
    "appidentity",
    "ascii",
    "config",
    "crucible",
    "docscribe",
    "error_handling",
    "foundry",
    "fulhash",
    "fulpack",
    "logging",
    "pathfinder",
    "schema",
    "signals",
    "similarity",
    "telemetry",
    "version",
]

# Eagerly exported base submodules (no optional native dependencies)
from . import (
    appidentity,
    ascii,
    config,
    crucible,
    docscribe,
    error_handling,
    foundry,
    fulhash,
    fulpack,
    logging,
    pathfinder,
    schema,
    similarity,
    telemetry,
    version,
)

if TYPE_CHECKING:
    from . import signals as signals


def __getattr__(name: str) -> Any:
    """Lazily load optional-extra submodules such as ``pyfulmen.signals``."""
    if name == "signals":
        return importlib.import_module(".signals", __name__)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
