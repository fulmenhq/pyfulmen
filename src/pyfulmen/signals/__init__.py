"""PyFulmen Signal Handling Module (``pyfulmen.signals``).

Delegates signal catalogs, exit-code catalogs, the pure policy reducer, and
the runtime ``SignalManager`` to ``sysprims`` (installed via the optional
``pyfulmen[signals]`` extra), and provides Fulmen default policy helpers plus
asyncio and HTTP admin endpoint adapters on top.

Importing ``pyfulmen`` never imports ``sysprims``; ``pyfulmen.signals`` loads
``sysprims`` lazily and raises an ``ImportError`` naming ``pyfulmen[signals]``
when the extra is not installed.

With ``asyncio.run()``, call ``manager.start()`` on the main thread *before*
``asyncio.run(main())`` (since ``asyncio.run()`` installs its own ``SIGINT``
handler), then construct ``AsyncioSignalBridge(manager)`` inside ``main()``.
"""

from __future__ import annotations

import sys
from collections.abc import Mapping
from typing import Any

from pyfulmen.signals._sysprims_loader import require_sysprims

_sysprims = require_sysprims()

# Direct re-exports from sysprims (manager, reducer, catalogs, errors, constants)
from sysprims import (  # noqa: E402
    SIGALRM,
    SIGHUP,
    SIGINT,
    SIGKILL,
    SIGPIPE,
    SIGQUIT,
    SIGTERM,
    SIGUSR1,
    SIGUSR2,
    CatalogError,
    DoubleTap,
    GraceMs,
    Readiness,
    SignalManager,
    SignalManagerError,
    SignalManagerPolicy,
    SignalManagerReducer,
    SysprimsError,
    SysprimsErrorCode,
    catalog_source,
    compare_profile_code,
    exit_code_info,
    interpret_observed_exit,
    list_catalog_signals,
    map_bsd_to_fulmen,
    map_fulmen_to_bsd,
    resolve_signal,
    resolve_signal_name,
    resolve_signal_number,
    shell_presentation,
    shell_signal_exit_code,
)

# Fulmen asyncio adapter (call_soon_threadsafe bridge; no signal.signal calls)
from pyfulmen.signals._asyncio import (  # noqa: E402
    AsyncioSignalBridge,
    AsyncOrSyncReloadCallback,
    AsyncOrSyncSignalCallback,
    bind_asyncio_reload,
    bind_asyncio_shutdown,
    bind_asyncio_signal,
)

# Fulmen default-policy helpers and guarded signal-glob helper
from pyfulmen.signals._defaults import (  # noqa: E402
    FULMEN_DEFAULT_INT_GRACE_MS,
    FULMEN_DEFAULT_TERM_GRACE_MS,
    MAX_SIGNAL_GLOB_PATTERN,
    fulmen_default_manager,
    fulmen_default_policy,
    match_signal_names,
)

# Fulmen HTTP admin signal endpoint adapter
from pyfulmen.signals._http import (  # noqa: E402
    DEFAULT_ALLOWED_SIGNAL_IDS,
    MAX_CORRELATION_ID_LENGTH,
    MAX_REASON_LENGTH,
    AdminSignalEndpoint,
    AuthHook,
    AuthResult,
    RateLimitHook,
    RateLimitResult,
    SignalDispatcher,
    SignalDispatchMetadata,
    SignalErrorResponse,
    SignalRequest,
    SignalResponse,
    build_windows_fallback_docs,
    create_bearer_token_auth,
    create_signal_endpoint,
    get_windows_fallback_signals,
)

__all__ = [
    # sysprims manager, reducer, and policy types
    "DoubleTap",
    "GraceMs",
    "Readiness",
    "SignalManager",
    "SignalManagerError",
    "SignalManagerPolicy",
    "SignalManagerReducer",
    # sysprims errors
    "CatalogError",
    "SysprimsError",
    "SysprimsErrorCode",
    # sysprims catalog functions and signal constants
    "SIGALRM",
    "SIGHUP",
    "SIGINT",
    "SIGKILL",
    "SIGPIPE",
    "SIGQUIT",
    "SIGTERM",
    "SIGUSR1",
    "SIGUSR2",
    "catalog_source",
    "compare_profile_code",
    "exit_code_info",
    "interpret_observed_exit",
    "list_catalog_signals",
    "map_bsd_to_fulmen",
    "map_fulmen_to_bsd",
    "resolve_signal",
    "resolve_signal_name",
    "resolve_signal_number",
    "shell_presentation",
    "shell_signal_exit_code",
    # Fulmen default policy helpers & guarded glob matcher
    "FULMEN_DEFAULT_INT_GRACE_MS",
    "FULMEN_DEFAULT_TERM_GRACE_MS",
    "MAX_SIGNAL_GLOB_PATTERN",
    "fulmen_default_manager",
    "fulmen_default_policy",
    "match_signal_names",
    # Fulmen asyncio adapter
    "AsyncioSignalBridge",
    "AsyncOrSyncReloadCallback",
    "AsyncOrSyncSignalCallback",
    "bind_asyncio_reload",
    "bind_asyncio_shutdown",
    "bind_asyncio_signal",
    # Fulmen HTTP admin signal endpoint adapter
    "DEFAULT_ALLOWED_SIGNAL_IDS",
    "MAX_CORRELATION_ID_LENGTH",
    "MAX_REASON_LENGTH",
    "AdminSignalEndpoint",
    "AuthHook",
    "AuthResult",
    "RateLimitHook",
    "RateLimitResult",
    "SignalDispatcher",
    "SignalDispatchMetadata",
    "SignalErrorResponse",
    "SignalRequest",
    "SignalResponse",
    "build_windows_fallback_docs",
    "create_bearer_token_auth",
    "create_signal_endpoint",
    "get_windows_fallback_signals",
    # Module info
    "get_module_info",
]


def get_module_info() -> Mapping[str, Any]:
    """Return module and sysprims catalog provenance information."""
    from pyfulmen import __version__ as pyfulmen_version

    return {
        "pyfulmen_version": pyfulmen_version,
        "catalog_source": catalog_source(),
        "python_version": sys.version,
        "platform": sys.platform,
        "name": "PyFulmen Signals",
        "description": "Signal handling delegated to sysprims with Fulmen adapters",
    }
