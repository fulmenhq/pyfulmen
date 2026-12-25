"""Unit tests for the call_soon_threadsafe asyncio signal bridge."""

from __future__ import annotations

import asyncio
import threading
from typing import Any
from unittest.mock import MagicMock

import pytest

from pyfulmen.signals import (
    AsyncioSignalBridge,
    SignalManager,
    SignalManagerPolicy,
    bind_asyncio_reload,
    bind_asyncio_shutdown,
    bind_asyncio_signal,
)


@pytest.mark.asyncio
async def test_bridge_dispatches_async_and_sync_callbacks_via_call_soon_threadsafe() -> None:
    """Callbacks invoked from another thread run on the event loop thread."""
    loop = asyncio.get_running_loop()
    loop_thread_id = threading.get_ident()
    received: list[tuple[str, int]] = []
    done = asyncio.Event()

    manager = SignalManager(SignalManagerPolicy(subscriptions=("int", "term")))
    bridge = AsyncioSignalBridge(manager, loop=loop)

    def sync_handler(sig_id: str) -> None:
        received.append((f"sync:{sig_id}", threading.get_ident()))

    async def async_handler(sig_id: str) -> None:
        await asyncio.sleep(0)
        received.append((f"async:{sig_id}", threading.get_ident()))
        done.set()

    bridge.on("term", sync_handler)
    bridge.on_shutdown(async_handler)

    # Simulate sysprims' dedicated callback thread invoking registered callbacks
    def _worker() -> None:
        for fn in manager._signal_handlers["term"]:  # noqa: SLF001
            fn("term")
        for fn in manager._shutdown_hooks:  # noqa: SLF001
            fn("term")

    t = threading.Thread(target=_worker)
    t.start()
    t.join(timeout=5.0)

    await asyncio.wait_for(done.wait(), timeout=5.0)
    assert ("sync:term", loop_thread_id) in received
    assert ("async:term", loop_thread_id) in received


@pytest.mark.asyncio
async def test_bridge_never_calls_loop_add_signal_handler() -> None:
    """AsyncioSignalBridge must never register competing OS handlers on the loop."""
    loop = asyncio.get_running_loop()
    add_handler_spy = MagicMock(side_effect=AssertionError("add_signal_handler must not be called"))

    original = getattr(loop, "add_signal_handler", None)
    try:
        loop.add_signal_handler = add_handler_spy  # type: ignore[method-assign]
        manager = SignalManager(SignalManagerPolicy(subscriptions=("int", "term")))
        bind_asyncio_signal(manager, "term", lambda sig: None, loop=loop)
        bind_asyncio_shutdown(manager, lambda sig: None, loop=loop)
        bind_asyncio_reload(manager, lambda: None, loop=loop)
    finally:
        if original is not None:
            loop.add_signal_handler = original  # type: ignore[method-assign]

    add_handler_spy.assert_not_called()


def test_bridge_handles_closed_loop_gracefully() -> None:
    """Dispatching after the event loop closes must not raise RuntimeError."""
    loop = asyncio.new_event_loop()
    called: list[Any] = []
    manager = SignalManager(SignalManagerPolicy(subscriptions=("int", "term")))
    bridge = AsyncioSignalBridge(manager, loop=loop)
    bridge.on("term", lambda sig: called.append(sig))
    loop.close()

    for fn in manager._signal_handlers["term"]:  # noqa: SLF001
        fn("term")
    assert called == []
