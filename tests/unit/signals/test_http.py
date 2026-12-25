"""Unit tests for AdminSignalEndpoint and Windows fallback documentation helpers."""

from __future__ import annotations

import logging as stdlib_logging
from unittest.mock import MagicMock

import pytest

from pyfulmen.logging import Logger, LoggingProfile
from pyfulmen.signals import (
    MAX_CORRELATION_ID_LENGTH,
    MAX_REASON_LENGTH,
    AdminSignalEndpoint,
    AuthResult,
    RateLimitResult,
    SignalDispatchMetadata,
    SignalErrorResponse,
    SignalRequest,
    SignalResponse,
    build_windows_fallback_docs,
    create_bearer_token_auth,
    create_signal_endpoint,
    get_windows_fallback_signals,
)


class TestBearerTokenAuth:
    def test_valid_bearer_token(self) -> None:
        auth = create_bearer_token_auth("secret-token-123", identity="ops-bot")
        res = auth({"Authorization": "Bearer secret-token-123"})
        assert res.authenticated is True
        assert res.identity == "ops-bot"

    def test_case_insensitive_header_name_and_scheme(self) -> None:
        auth = create_bearer_token_auth("secret-token-123")
        assert auth({"authorization": "Bearer secret-token-123"}).authenticated is True
        assert auth({"Authorization": "bearer secret-token-123"}).authenticated is True
        assert auth({"Authorization": "BEARER secret-token-123"}).authenticated is True

    def test_invalid_or_missing_token_rejected(self) -> None:
        auth = create_bearer_token_auth("secret-token-123")
        assert auth({"Authorization": "Bearer wrong"}).authenticated is False
        assert auth({"Authorization": "Bearer "}).authenticated is False
        assert auth({}).authenticated is False
        assert auth(None).authenticated is False

    def test_empty_or_whitespace_expected_token_raises(self) -> None:
        with pytest.raises(ValueError, match="non-empty"):
            create_bearer_token_auth("")
        with pytest.raises(ValueError, match="non-empty"):
            create_bearer_token_auth("   \t ")


class TestAdminSignalEndpoint:
    def test_dispatches_validated_signal_with_metadata(self) -> None:
        dispatched: list[tuple[str, SignalDispatchMetadata]] = []
        endpoint = create_signal_endpoint(
            dispatch=lambda sig_id, meta: dispatched.append((sig_id, meta)),
            auth=create_bearer_token_auth("tok"),
        )

        resp = endpoint.handle(
            SignalRequest(signal="SIGHUP", reason="config reload", correlation_id="corr-42"),
            req={"Authorization": "Bearer tok"},
        )

        assert isinstance(resp, SignalResponse)
        assert resp.status == "accepted"
        assert resp.status_code == 202
        assert resp.signal == "SIGHUP"
        assert resp.signal_id == "hup"
        assert resp.correlation_id == "corr-42"
        assert len(dispatched) == 1
        sig_id, meta = dispatched[0]
        assert sig_id == "hup"
        assert meta.signal_name == "SIGHUP"
        assert meta.reason == "config reload"
        assert meta.correlation_id == "corr-42"

    def test_unauthorized_and_truthy_non_bool_auth_fail_closed(self) -> None:
        dispatched: list[str] = []
        endpoint = AdminSignalEndpoint(
            dispatch=lambda sig_id, _meta: dispatched.append(sig_id),
            auth=lambda _req: AuthResult(authenticated=False, reason="bad token"),
        )
        resp = endpoint.handle({"signal": "SIGTERM"})
        assert isinstance(resp, SignalErrorResponse)
        assert resp.status_code == 401
        assert resp.error == "unauthorized"

        # Truthy non-boolean must NOT pass authentication
        truthy_endpoint = AdminSignalEndpoint(
            dispatch=lambda sig_id, _meta: dispatched.append(sig_id),
            auth=lambda _req: AuthResult(authenticated="false"),  # type: ignore[arg-type]
        )
        truthy_resp = truthy_endpoint.handle({"signal": "SIGTERM"})
        assert isinstance(truthy_resp, SignalErrorResponse)
        assert truthy_resp.status_code == 401
        assert dispatched == []

    def test_unknown_and_disallowed_signals_rejected(self) -> None:
        dispatched: list[str] = []
        endpoint = AdminSignalEndpoint(
            dispatch=lambda sig_id, _meta: dispatched.append(sig_id),
            auth=lambda _req: AuthResult(authenticated=True, identity="tester"),
            allowed_signals=["hup", "term"],
        )

        unknown = endpoint.handle({"signal": "SIGBOGUS"})
        assert isinstance(unknown, SignalErrorResponse)
        assert unknown.status_code == 400
        assert unknown.error == "invalid_signal"

        disallowed = endpoint.handle({"signal": "SIGUSR1"})
        assert isinstance(disallowed, SignalErrorResponse)
        assert disallowed.status_code == 403
        assert disallowed.error == "signal_not_allowed"
        assert dispatched == []

    def test_rate_limit_blocks_dispatch_including_truthy_non_bool(self) -> None:
        dispatched: list[str] = []
        endpoint = AdminSignalEndpoint(
            dispatch=lambda sig_id, _meta: dispatched.append(sig_id),
            auth=lambda _req: AuthResult(authenticated=True, identity="tester"),
            rate_limit=lambda _ident, _sig: RateLimitResult(allowed=False, remaining=0),
        )
        resp = endpoint.handle({"signal": "SIGTERM"})
        assert isinstance(resp, SignalErrorResponse)
        assert resp.status_code == 429
        assert resp.error == "rate_limited"

        truthy_rl = AdminSignalEndpoint(
            dispatch=lambda sig_id, _meta: dispatched.append(sig_id),
            auth=lambda _req: AuthResult(authenticated=True, identity="tester"),
            rate_limit=lambda _ident, _sig: RateLimitResult(allowed="no"),  # type: ignore[arg-type]
        )
        rl_resp = truthy_rl.handle({"signal": "SIGTERM"})
        assert isinstance(rl_resp, SignalErrorResponse)
        assert rl_resp.status_code == 429
        assert dispatched == []

    def test_control_chars_including_unicode_c1_and_line_separators_rejected(self) -> None:
        endpoint = AdminSignalEndpoint(
            dispatch=lambda _sig_id, _meta: None,
            auth=lambda _req: AuthResult(authenticated=True, identity="tester"),
        )

        for bad in ("abc\ndef", "abc\u0085def", "abc\u009bdef", "abc\u2028def", "abc\u2029def"):
            bad_corr = endpoint.handle({"signal": "SIGTERM", "correlation_id": bad})
            assert isinstance(bad_corr, SignalErrorResponse)
            assert bad_corr.status_code == 400
            assert bad_corr.error == "invalid_correlation_id"

            bad_reason = endpoint.handle({"signal": "SIGTERM", "reason": bad})
            assert isinstance(bad_reason, SignalErrorResponse)
            assert bad_reason.status_code == 400
            assert bad_reason.error == "invalid_reason"

        long_corr = endpoint.handle({"signal": "SIGTERM", "correlation_id": "x" * (MAX_CORRELATION_ID_LENGTH + 1)})
        assert isinstance(long_corr, SignalErrorResponse)
        assert long_corr.error == "invalid_correlation_id"

        long_reason = endpoint.handle({"signal": "SIGTERM", "reason": "r" * (MAX_REASON_LENGTH + 1)})
        assert isinstance(long_reason, SignalErrorResponse)
        assert long_reason.error == "invalid_reason"

    def test_dispatch_failure_returns_500_without_leaking_exception_and_audits_error(self) -> None:
        mock_logger = MagicMock()
        mock_logger.warn = MagicMock()
        mock_logger.info = MagicMock()
        mock_logger.error = MagicMock()

        def _failing_dispatch(_sig_id: str, _meta: SignalDispatchMetadata) -> None:
            raise RuntimeError("internal-secret-db-password")

        endpoint = AdminSignalEndpoint(
            dispatch=_failing_dispatch,
            auth=lambda _req: AuthResult(authenticated=True, identity="ops"),
            logger=mock_logger,
        )

        resp = endpoint.handle(SignalRequest(signal="SIGTERM", correlation_id="corr-500"))
        assert isinstance(resp, SignalErrorResponse)
        assert resp.status_code == 500
        assert resp.error == "dispatch_failed"
        assert "internal-secret-db-password" not in resp.message
        mock_logger.info.assert_not_called()
        mock_logger.error.assert_called_once()
        err_ctx = mock_logger.error.call_args.kwargs["context"]
        assert err_ctx["correlation_id"] == "corr-500"
        assert err_ctx["error"] == "dispatch_failed"

    def test_audit_works_with_pyfulmen_logger_and_stdlib_logger(self, caplog: pytest.LogCaptureFixture) -> None:
        # 1) pyfulmen.logging.Logger (uses .warn, .info, .error with context=...)
        pyfulmen_logger = Logger(service="signals-test", profile=LoggingProfile.STRUCTURED)
        pyfulmen_logger.warn = MagicMock()  # type: ignore[method-assign]
        pyfulmen_logger.info = MagicMock()  # type: ignore[method-assign]

        ep_pf = AdminSignalEndpoint(
            dispatch=lambda _sig_id, _meta: None,
            auth=lambda req: AuthResult(authenticated=bool(req), identity="alice"),
            allowed_signals=["hup"],
            logger=pyfulmen_logger,
        )
        assert ep_pf.handle({"signal": "SIGHUP"}, req=None).status_code == 401
        assert ep_pf.handle({"signal": "SIGKILL"}, req=True).status_code == 403
        assert ep_pf.handle({"signal": "SIGHUP", "correlation_id": "c-1"}, req=True).status_code == 202
        assert pyfulmen_logger.warn.call_count == 2
        assert pyfulmen_logger.info.call_count == 1

        # 2) stdlib logging.Logger (uses .warning, .info, .error with formatted fields + extra)
        std_logger = stdlib_logging.getLogger("test.admin.signal")
        ep_std = AdminSignalEndpoint(
            dispatch=lambda _sig_id, _meta: None,
            auth=lambda req: AuthResult(authenticated=bool(req), identity="bob\u0085line"),
            allowed_signals=["hup"],
            logger=std_logger,
        )
        with caplog.at_level(stdlib_logging.INFO, logger="test.admin.signal"):
            ep_std.handle({"signal": "SIGHUP"}, req=None)
            ep_std.handle({"signal": "SIGBOGUS", "correlation_id": "c-bad"}, req=True)
            ep_std.handle({"signal": "SIGHUP", "correlation_id": "c-ok"}, req=True)

        messages = [rec.getMessage() for rec in caplog.records]
        assert any("unauthorized" in m for m in messages)
        assert any("c-bad" in m and "bob line" in m for m in messages)
        assert any("c-ok" in m and "SIGHUP" in m and "bob line" in m for m in messages)
        # Ensure C1 U+0085 was sanitized out of logged identity
        assert all("\u0085" not in m for m in messages)


class TestWindowsFallbackHelpers:
    def test_get_windows_fallback_signals_only_http_fallbacks(self) -> None:
        fallbacks = get_windows_fallback_signals()
        assert set(fallbacks) == {"SIGHUP", "SIGUSR1", "SIGUSR2"}
        assert "SIGPIPE" not in fallbacks
        assert "SIGALRM" not in fallbacks
        assert "SIGTERM" not in fallbacks
        assert "SIGINT" not in fallbacks
        assert "SIGKILL" not in fallbacks

    def test_build_windows_fallback_docs(self) -> None:
        docs = build_windows_fallback_docs("http://127.0.0.1:9000")
        assert "## SIGHUP" in docs
        assert "## SIGPIPE" not in docs
        assert "## SIGALRM" not in docs
        assert "http://127.0.0.1:9000/admin/signal" in docs
        assert "Authorization: Bearer" in docs
