"""Integration tests for sysprims-backed pyfulmen.signals lifecycle and adapters."""

from __future__ import annotations

import asyncio

import pytest

from pyfulmen.signals import (
    AsyncioSignalBridge,
    AuthResult,
    Readiness,
    SignalDispatchMetadata,
    SignalManager,
    SignalManagerPolicy,
    SignalRequest,
    SignalResponse,
    create_signal_endpoint,
    fulmen_default_manager,
)


class TestSignalManagerIntegration:
    def test_context_manager_start_and_clean_teardown(self) -> None:
        policy = SignalManagerPolicy(subscriptions=("int", "term"))
        with SignalManager(policy) as manager:
            assert manager.state()["phase"] == "running"
            manager.stop()
            assert manager.wait(timeout=5.0) is True
        assert manager.state()["phase"] == "stopped"

    def test_fulmen_default_manager_start_readiness_and_close(self) -> None:
        exits: list[int] = []
        manager = fulmen_default_manager()
        manager.set_exit_adapter(exits.append)

        readiness = manager.start()
        try:
            assert isinstance(readiness, Readiness)
            assert "int" in readiness.subscribed or "int" in readiness.skipped
            assert "term" in readiness.subscribed or "term" in readiness.skipped
        finally:
            manager.close()

        assert manager.state()["phase"] == "stopped"
        assert exits == []

    @pytest.mark.asyncio
    async def test_admin_endpoint_and_asyncio_bridge_integration(self) -> None:
        loop = asyncio.get_running_loop()
        manager = SignalManager(SignalManagerPolicy(subscriptions=("int", "term")))
        bridge = AsyncioSignalBridge(manager, loop=loop)

        dispatched: list[SignalDispatchMetadata] = []
        bridge.on_shutdown(lambda _sig: None)

        endpoint = create_signal_endpoint(
            dispatch=lambda _sig_id, meta: dispatched.append(meta),
            auth=lambda _req: AuthResult(authenticated=True, identity="ops"),
        )
        resp = endpoint.handle(SignalRequest(signal="SIGTERM", reason="deploy"))
        assert isinstance(resp, SignalResponse)
        assert resp.status == "accepted"
        assert len(dispatched) == 1
        assert dispatched[0].signal_id == "term"
        manager.close()
