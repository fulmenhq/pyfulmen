"""Unit tests for AdminSignalEndpoint and Windows fallback documentation helpers."""

from __future__ import annotations

import pytest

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

    def test_case_insensitive_header_name(self) -> None:
        auth = create_bearer_token_auth("secret-token-123")
        res = auth({"authorization": "Bearer secret-token-123"})
        assert res.authenticated is True

    def test_invalid_or_missing_token_rejected(self) -> None:
        auth = create_bearer_token_auth("secret-token-123")
        assert auth({"Authorization": "Bearer wrong"}).authenticated is False
        assert auth({}).authenticated is False
        assert auth(None).authenticated is False

    def test_empty_expected_token_raises(self) -> None:
        with pytest.raises(ValueError, match="non-empty"):
            create_bearer_token_auth("")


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

    def test_unauthorized_request_never_dispatches(self) -> None:
        dispatched: list[str] = []
        endpoint = AdminSignalEndpoint(
            dispatch=lambda sig_id, _meta: dispatched.append(sig_id),
            auth=lambda _req: AuthResult(authenticated=False, reason="bad token"),
        )

        resp = endpoint.handle({"signal": "SIGTERM"})
        assert isinstance(resp, SignalErrorResponse)
        assert resp.status_code == 401
        assert resp.error == "unauthorized"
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

    def test_rate_limit_blocks_dispatch(self) -> None:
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
        assert dispatched == []

    def test_control_chars_and_length_caps_enforced(self) -> None:
        endpoint = AdminSignalEndpoint(
            dispatch=lambda _sig_id, _meta: None,
            auth=lambda _req: AuthResult(authenticated=True, identity="tester"),
        )

        bad_corr = endpoint.handle({"signal": "SIGTERM", "correlation_id": "abc\ndef"})
        assert isinstance(bad_corr, SignalErrorResponse)
        assert bad_corr.status_code == 400
        assert bad_corr.error == "invalid_correlation_id"

        long_corr = endpoint.handle({"signal": "SIGTERM", "correlation_id": "x" * (MAX_CORRELATION_ID_LENGTH + 1)})
        assert isinstance(long_corr, SignalErrorResponse)
        assert long_corr.error == "invalid_correlation_id"

        bad_reason = endpoint.handle({"signal": "SIGTERM", "reason": "bad\x00reason"})
        assert isinstance(bad_reason, SignalErrorResponse)
        assert bad_reason.error == "invalid_reason"

        long_reason = endpoint.handle({"signal": "SIGTERM", "reason": "r" * (MAX_REASON_LENGTH + 1)})
        assert isinstance(long_reason, SignalErrorResponse)
        assert long_reason.error == "invalid_reason"


class TestWindowsFallbackHelpers:
    def test_get_windows_fallback_signals(self) -> None:
        fallbacks = get_windows_fallback_signals()
        assert "SIGHUP" in fallbacks
        assert "SIGTERM" not in fallbacks
        assert "SIGINT" not in fallbacks
        assert "SIGKILL" not in fallbacks

    def test_build_windows_fallback_docs(self) -> None:
        docs = build_windows_fallback_docs("http://127.0.0.1:9000")
        assert "## SIGHUP" in docs
        assert "http://127.0.0.1:9000/admin/signal" in docs
        assert "Authorization: Bearer" in docs
