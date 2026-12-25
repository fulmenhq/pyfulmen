"""HTTP admin signal endpoint adapter (``AdminSignalEndpoint``).

Framework-agnostic scaffold for ``POST /admin/signal`` mirroring the
``rsfulmen`` and ``tsfulmen`` dispatcher-callback design:

- Applications supply authentication, optional rate limiting, and an explicit
  ``dispatch`` callback.
- This helper handles input validation, catalog signal resolution via
  ``sysprims``, correlation ID generation/validation, Unicode control-character
  sanitization, and structured audit logging.
- Never calls ``signal.signal`` or ``os.kill``.
"""

from __future__ import annotations

import hmac
import json
import logging as stdlib_logging
import unicodedata
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from pyfulmen.signals._sysprims_loader import require_sysprims

_sysprims = require_sysprims()

from sysprims import CatalogError, list_catalog_signals, resolve_signal  # noqa: E402

MAX_CORRELATION_ID_LENGTH: int = 128
MAX_REASON_LENGTH: int = 512

DEFAULT_ALLOWED_SIGNAL_IDS: tuple[str, ...] = ("hup", "term", "int", "quit", "usr1", "usr2")

_CONTROL_CATEGORIES: frozenset[str] = frozenset({"Cc", "Zl", "Zp"})


def _is_control_char(ch: str) -> bool:
    return unicodedata.category(ch) in _CONTROL_CATEGORIES


def _has_control_chars(value: str) -> bool:
    return any(_is_control_char(ch) for ch in value)


def _sanitize_log_field(value: str, max_len: int) -> str:
    cleaned = "".join(" " if _is_control_char(ch) else ch for ch in value).strip()
    return cleaned[:max_len]


@dataclass(frozen=True)
class SignalRequest:
    """Incoming ``POST /admin/signal`` request payload."""

    signal: str
    reason: str | None = None
    correlation_id: str | None = None


@dataclass(frozen=True)
class SignalDispatchMetadata:
    """Validated metadata handed to the application's ``dispatch`` callback."""

    signal_id: str
    signal_name: str
    correlation_id: str
    identity: str | None = None
    reason: str | None = None


@dataclass(frozen=True)
class SignalResponse:
    """Accepted ``POST /admin/signal`` response."""

    status: str
    signal: str
    signal_id: str
    correlation_id: str
    message: str
    status_code: int = 202


@dataclass(frozen=True)
class SignalErrorResponse:
    """Rejected ``POST /admin/signal`` response."""

    status: str
    error: str
    message: str
    status_code: int
    valid_signals: tuple[str, ...] | None = None


@dataclass(frozen=True)
class AuthResult:
    """Result returned by an endpoint authentication hook."""

    authenticated: bool
    identity: str | None = None
    reason: str | None = None


@dataclass(frozen=True)
class RateLimitResult:
    """Result returned by an endpoint rate-limit hook."""

    allowed: bool
    remaining: int | None = None
    reset_at: float | None = None


AuthHook = Callable[[Any], AuthResult]
RateLimitHook = Callable[[str, str], RateLimitResult]
SignalDispatcher = Callable[[str, SignalDispatchMetadata], None]


def create_bearer_token_auth(expected_token: str, *, identity: str = "bearer") -> AuthHook:
    """Create a constant-time bearer token authentication hook.

    Accepts a header mapping (case-insensitive ``Authorization`` header and
    case-insensitive ``Bearer`` scheme) or an object with a ``headers`` mapping
    attribute.
    """
    if not isinstance(expected_token, str) or not expected_token.strip():
        raise ValueError("expected_token must be a non-empty, non-whitespace string")
    expected_bytes = expected_token.encode("utf-8")

    def _auth(req: Any) -> AuthResult:
        headers: Mapping[str, Any] | None = None
        if isinstance(req, Mapping):
            headers = req
        elif hasattr(req, "headers") and isinstance(req.headers, Mapping):
            headers = req.headers

        if headers is None:
            return AuthResult(authenticated=False, reason="missing headers")

        raw_auth: str | None = None
        for key, value in headers.items():
            if isinstance(key, str) and key.lower() == "authorization" and isinstance(value, str):
                raw_auth = value
                break

        if not raw_auth or len(raw_auth) <= 7 or raw_auth[:7].lower() != "bearer ":
            return AuthResult(authenticated=False, reason="missing bearer token")

        provided = raw_auth[7:].encode("utf-8")
        if not hmac.compare_digest(provided, expected_bytes):
            return AuthResult(authenticated=False, reason="invalid bearer token")

        return AuthResult(authenticated=True, identity=identity)

    return _auth


class AdminSignalEndpoint:
    """Framework-agnostic ``POST /admin/signal`` handler with explicit ``dispatch`` callback."""

    def __init__(
        self,
        *,
        dispatch: SignalDispatcher,
        auth: AuthHook,
        rate_limit: RateLimitHook | None = None,
        allowed_signals: Iterable[str] | None = None,
        logger: Any | None = None,
    ) -> None:
        if not callable(dispatch):
            raise TypeError("dispatch must be callable")
        if not callable(auth):
            raise TypeError("auth must be callable")
        if rate_limit is not None and not callable(rate_limit):
            raise TypeError("rate_limit must be callable or None")

        self._dispatch = dispatch
        self._auth = auth
        self._rate_limit = rate_limit
        self._logger = logger

        raw_allowed = list(allowed_signals) if allowed_signals is not None else list(DEFAULT_ALLOWED_SIGNAL_IDS)
        allowed_ids: list[str] = []
        allowed_names: list[str] = []
        seen: set[str] = set()
        for entry in raw_allowed:
            info = resolve_signal(entry)
            sig_id = str(info["id"])
            sig_name = str(info["name"])
            if sig_id not in seen:
                seen.add(sig_id)
                allowed_ids.append(sig_id)
                allowed_names.append(sig_name)

        self._allowed_ids: frozenset[str] = frozenset(allowed_ids)
        self._allowed_names: tuple[str, ...] = tuple(allowed_names)

    @property
    def allowed_signals(self) -> tuple[str, ...]:
        """Canonical signal names permitted by this endpoint."""
        return self._allowed_names

    def _audit(self, level: str, message: str, context: dict[str, Any]) -> None:
        """Emit a structured audit log to either a pyfulmen Logger or stdlib logging.Logger."""
        if self._logger is None:
            return

        if isinstance(self._logger, stdlib_logging.Logger):
            method_name = "warning" if level in ("warn", "warning") else level
            log_fn = getattr(self._logger, method_name, None)
            if callable(log_fn):
                fields = " ".join(f"{k}={json.dumps(v)}" for k, v in context.items() if v is not None)
                formatted = f"{message} ({fields})" if fields else message
                log_fn(formatted, extra={"audit_context": context})
            return

        # Support pyfulmen.logging.Logger (uses .warn, .info, .error with context=...)
        # as well as custom loggers implementing .warning / .info / .error.
        candidates = ("warn", "warning") if level in ("warn", "warning") else (level,)
        log_fn = None
        for name in candidates:
            fn = getattr(self._logger, name, None)
            if callable(fn):
                log_fn = fn
                break

        if log_fn is None:
            return

        try:
            log_fn(message, context=context)
        except TypeError:
            fields = " ".join(f"{k}={json.dumps(v)}" for k, v in context.items() if v is not None)
            formatted = f"{message} ({fields})" if fields else message
            log_fn(formatted)

    def handle(
        self,
        payload: SignalRequest | Mapping[str, Any],
        req: Any = None,
    ) -> SignalResponse | SignalErrorResponse:
        """Authenticate, validate, rate-limit, dispatch, and audit a signal request."""
        auth_result = self._auth(req)
        if auth_result.authenticated is not True:
            self._audit(
                "warn",
                "Admin signal request rejected: unauthorized",
                {"reason": _sanitize_log_field(str(auth_result.reason or "unauthorized"), 128)},
            )
            return SignalErrorResponse(
                status="error",
                error="unauthorized",
                message=auth_result.reason or "Authentication required",
                status_code=401,
            )

        identity = auth_result.identity or "authenticated"
        safe_identity = _sanitize_log_field(identity, 128)

        if isinstance(payload, SignalRequest):
            raw_signal: Any = payload.signal
            raw_reason: Any = payload.reason
            raw_corr: Any = payload.correlation_id
        elif isinstance(payload, Mapping):
            raw_signal = payload.get("signal")
            raw_reason = payload.get("reason")
            raw_corr = payload.get("correlation_id")
        else:
            self._audit(
                "warn",
                "Admin signal request rejected: invalid_request",
                {"identity": safe_identity, "error": "invalid_request"},
            )
            return SignalErrorResponse(
                status="error",
                error="invalid_request",
                message="Request payload must be a SignalRequest or mapping",
                status_code=400,
            )

        if not isinstance(raw_signal, str) or not raw_signal.strip() or _has_control_chars(raw_signal):
            self._audit(
                "warn",
                "Admin signal request rejected: invalid_signal",
                {"identity": safe_identity, "error": "invalid_signal"},
            )
            return SignalErrorResponse(
                status="error",
                error="invalid_signal",
                message="Field 'signal' must be a non-empty string without control characters",
                status_code=400,
                valid_signals=self._allowed_names,
            )

        if raw_corr is None:
            correlation_id = str(uuid.uuid4())
        elif (
            not isinstance(raw_corr, str)
            or not raw_corr
            or len(raw_corr) > MAX_CORRELATION_ID_LENGTH
            or _has_control_chars(raw_corr)
        ):
            self._audit(
                "warn",
                "Admin signal request rejected: invalid_correlation_id",
                {"identity": safe_identity, "error": "invalid_correlation_id"},
            )
            return SignalErrorResponse(
                status="error",
                error="invalid_correlation_id",
                message=f"Field 'correlation_id' must be 1..{MAX_CORRELATION_ID_LENGTH} printable characters",
                status_code=400,
            )
        else:
            correlation_id = raw_corr

        reason: str | None = None
        if raw_reason is not None:
            if not isinstance(raw_reason, str) or len(raw_reason) > MAX_REASON_LENGTH or _has_control_chars(raw_reason):
                self._audit(
                    "warn",
                    "Admin signal request rejected: invalid_reason",
                    {
                        "identity": safe_identity,
                        "correlation_id": correlation_id,
                        "error": "invalid_reason",
                    },
                )
                return SignalErrorResponse(
                    status="error",
                    error="invalid_reason",
                    message=f"Field 'reason' must be <= {MAX_REASON_LENGTH} printable characters",
                    status_code=400,
                )
            reason = raw_reason

        try:
            resolved = resolve_signal(raw_signal.strip())
        except CatalogError:
            self._audit(
                "warn",
                "Admin signal request rejected: unknown signal",
                {
                    "identity": safe_identity,
                    "correlation_id": correlation_id,
                    "signal": _sanitize_log_field(raw_signal, 64),
                    "error": "invalid_signal",
                },
            )
            return SignalErrorResponse(
                status="error",
                error="invalid_signal",
                message=f"Unknown signal: {_sanitize_log_field(raw_signal, 64)}",
                status_code=400,
                valid_signals=self._allowed_names,
            )

        sig_id = str(resolved["id"])
        sig_name = str(resolved["name"])

        if sig_id not in self._allowed_ids:
            self._audit(
                "warn",
                "Admin signal request rejected: signal_not_allowed",
                {
                    "identity": safe_identity,
                    "correlation_id": correlation_id,
                    "signal": sig_name,
                    "signal_id": sig_id,
                    "error": "signal_not_allowed",
                },
            )
            return SignalErrorResponse(
                status="error",
                error="signal_not_allowed",
                message=f"Signal '{sig_name}' is not allowed on this endpoint",
                status_code=403,
                valid_signals=self._allowed_names,
            )

        if self._rate_limit is not None:
            rl = self._rate_limit(identity, sig_id)
            if rl.allowed is not True:
                self._audit(
                    "warn",
                    "Admin signal request rate-limited",
                    {
                        "signal": sig_name,
                        "signal_id": sig_id,
                        "identity": safe_identity,
                        "correlation_id": correlation_id,
                        "error": "rate_limited",
                    },
                )
                return SignalErrorResponse(
                    status="error",
                    error="rate_limited",
                    message="Rate limit exceeded",
                    status_code=429,
                )

        metadata = SignalDispatchMetadata(
            signal_id=sig_id,
            signal_name=sig_name,
            correlation_id=correlation_id,
            identity=auth_result.identity,
            reason=reason,
        )

        audit_ctx = {
            "signal": sig_name,
            "signal_id": sig_id,
            "identity": safe_identity,
            "correlation_id": correlation_id,
            "reason": _sanitize_log_field(reason, MAX_REASON_LENGTH) if reason else None,
        }

        try:
            self._dispatch(sig_id, metadata)
        except Exception as exc:
            self._audit(
                "error",
                "Admin signal dispatch failed",
                {**audit_ctx, "error": "dispatch_failed", "exception_type": type(exc).__name__},
            )
            return SignalErrorResponse(
                status="error",
                error="dispatch_failed",
                message="Signal dispatch failed",
                status_code=500,
            )

        self._audit("info", "Admin signal dispatched", audit_ctx)

        return SignalResponse(
            status="accepted",
            signal=sig_name,
            signal_id=sig_id,
            correlation_id=correlation_id,
            message=f"Signal {sig_name} dispatched",
            status_code=202,
        )


def create_signal_endpoint(
    *,
    dispatch: SignalDispatcher,
    auth: AuthHook,
    rate_limit: RateLimitHook | None = None,
    allowed_signals: Iterable[str] | None = None,
    logger: Any | None = None,
) -> AdminSignalEndpoint:
    """Factory returning a configured ``AdminSignalEndpoint``."""
    return AdminSignalEndpoint(
        dispatch=dispatch,
        auth=auth,
        rate_limit=rate_limit,
        allowed_signals=allowed_signals,
        logger=logger,
    )


def get_windows_fallback_signals() -> list[str]:
    """Return HTTP-triggerable catalog signals unsupported natively on Windows.

    Excludes uncatchable signals (``SIGKILL``) and signals whose catalog
    Windows fallbacks are non-HTTP (``SIGPIPE`` exception handling,
    ``SIGALRM`` timer API).
    """
    http_fallback_ids = frozenset(DEFAULT_ALLOWED_SIGNAL_IDS)
    result: list[str] = []
    for entry in list_catalog_signals():
        platform_support = entry.get("platform_support", {})
        if (
            str(entry.get("id", "")) in http_fallback_ids
            and platform_support.get("windows") == "unsupported"
            and entry.get("catchable", False)
        ):
            result.append(str(entry["name"]))
    return result


def build_windows_fallback_docs(base_url: str = "http://localhost:8080") -> str:
    """Generate Markdown documentation for Windows ``POST /admin/signal`` fallbacks."""
    endpoint = f"{base_url.rstrip('/')}/admin/signal"
    timestamp = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    lines = [
        "# Windows Fallback HTTP Endpoints\n",
        "When signals are not supported natively on Windows, trigger them via `POST /admin/signal`:\n",
    ]
    for signal_name in get_windows_fallback_signals():
        body = json.dumps({"signal": signal_name, "source": "pyfulmen.signals", "timestamp": timestamp})
        lines.append(f"## {signal_name}\n")
        lines.append(
            "```bash\n"
            f'curl -X POST -H "Content-Type: application/json" -H "Authorization: Bearer $ADMIN_TOKEN" '
            f"-d '{body}' {endpoint}\n"
            "```\n"
        )
    return "\n".join(lines)
