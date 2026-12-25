"""Fulmen default signal policy helpers and guarded signal-glob helper.

Mirrors ``rsfulmen`` v0.5.0, ``gofulmen`` v0.4.0, and ``tsfulmen`` v0.5.0
default policy shapes per the Crucible signal-handling standard.
"""

from __future__ import annotations

import os
import sys

from pyfulmen.signals._sysprims_loader import require_sysprims

_sysprims = require_sysprims()

from sysprims import (  # noqa: E402
    DoubleTap,
    GraceMs,
    SignalManager,
    SignalManagerPolicy,
    SysprimsError,
    SysprimsErrorCode,
)
from sysprims import (  # noqa: E402
    match_signal_names as _sysprims_match_signal_names,
)

#: Default SIGINT graceful-shutdown deadline in milliseconds (5 seconds).
FULMEN_DEFAULT_INT_GRACE_MS: int = 5_000

#: Default SIGTERM graceful-shutdown deadline in milliseconds (30 seconds).
FULMEN_DEFAULT_TERM_GRACE_MS: int = 30_000

#: Maximum allowed length for signal glob patterns passed to ``match_signal_names``.
MAX_SIGNAL_GLOB_PATTERN: int = 64


def fulmen_default_policy() -> SignalManagerPolicy:
    """Build the standard Fulmen signal manager policy.

    - Subscribes ``("int", "term", "hup")`` on Unix and ``("int", "term")`` on Windows.
    - Enables catalog SIGINT double-tap (``2000ms`` window, exit code ``130``).
    - Configures grace deadlines (``int=5000ms``, ``term=30000ms``).

    Unlike bare ``SignalManager()``, which uses sysprims opt-in defaults
    (no grace deadline, no double-tap, no exit adapter), pairing this policy
    with ``fulmen_default_manager()`` installs an ``os._exit`` adapter so
    expired grace deadlines and SIGINT double-taps terminate the process.
    """
    subscriptions: tuple[str, ...] = ("int", "term") if sys.platform == "win32" else ("int", "term", "hup")
    return SignalManagerPolicy(
        subscriptions=subscriptions,
        double_tap=DoubleTap.from_catalog(),
        grace_ms=GraceMs(
            int=FULMEN_DEFAULT_INT_GRACE_MS,
            term=FULMEN_DEFAULT_TERM_GRACE_MS,
        ),
    )


def _process_exit_adapter(code: int) -> None:
    """Terminate the current process with ``code`` from the signal dispatch thread.

    ``os._exit`` is used rather than ``sys.exit`` because ``SignalManager``
    invokes the exit adapter from its dedicated dispatch thread, where raising
    ``SystemExit`` would terminate only that thread instead of the process.
    """
    os._exit(code)


def fulmen_default_manager() -> SignalManager:
    """Construct a ``SignalManager`` with ``fulmen_default_policy()`` and a process exit adapter.

    Construction is inert: no OS signal handlers are registered until
    ``start()`` is called on the main thread. Call ``close()`` (or use as a
    context manager) for idempotent teardown.
    """
    manager = SignalManager(fulmen_default_policy())
    manager.set_exit_adapter(_process_exit_adapter)
    return manager


def match_signal_names(pattern: str) -> list[str]:
    """Match catalog signal names against a glob pattern with length cap.

    Enforces ``MAX_SIGNAL_GLOB_PATTERN`` (64 characters) before delegating to
    ``sysprims.match_signal_names``.
    """
    if not isinstance(pattern, str):
        raise SysprimsError(SysprimsErrorCode.INVALID_ARGUMENT, "pattern must be a string")
    if len(pattern) > MAX_SIGNAL_GLOB_PATTERN:
        raise SysprimsError(
            SysprimsErrorCode.INVALID_ARGUMENT,
            f"pattern exceeds maximum length of {MAX_SIGNAL_GLOB_PATTERN} characters",
        )
    return _sysprims_match_signal_names(pattern)
