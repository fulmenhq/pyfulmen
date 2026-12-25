"""Unit and real-signal subprocess tests for AsyncioSignalBridge."""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
import threading
import time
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
async def test_bridge_on_shutdown_blocks_callback_thread_until_async_hook_finishes() -> None:
    """on_shutdown must block sysprims' callback thread until the async hook finishes."""
    loop = asyncio.get_running_loop()
    loop_thread_id = threading.get_ident()
    events: list[str] = []

    manager = SignalManager(SignalManagerPolicy(subscriptions=("int", "term")))
    bridge = AsyncioSignalBridge(manager, loop=loop)

    async def slow_hook(sig_id: str) -> None:
        events.append(f"start:{sig_id}:{threading.get_ident() == loop_thread_id}")
        await asyncio.sleep(0.15)
        events.append(f"end:{sig_id}")

    bridge.on_shutdown(slow_hook)

    def _worker() -> None:
        for fn in manager._shutdown_hooks:  # noqa: SLF001
            fn("term")
        events.append("worker_returned")

    t = threading.Thread(target=_worker)
    t.start()
    while t.is_alive():
        await asyncio.sleep(0.02)
    t.join(timeout=5.0)

    assert events == ["start:term:True", "end:term", "worker_returned"]


@pytest.mark.asyncio
async def test_bridge_on_shutdown_supports_sync_and_awaitable_and_propagates_errors() -> None:
    """on_shutdown handles sync hooks, awaitable-returning hooks, and propagates exceptions."""
    loop = asyncio.get_running_loop()
    seen: list[str] = []

    manager = SignalManager(SignalManagerPolicy(subscriptions=("int", "term")))
    bridge = AsyncioSignalBridge(manager, loop=loop)

    def sync_hook(sig_id: str) -> None:
        seen.append(f"sync:{sig_id}")

    def awaitable_hook(sig_id: str) -> Any:
        async def _inner() -> None:
            await asyncio.sleep(0.02)
            seen.append(f"awaitable:{sig_id}")

        return _inner()

    async def failing_hook(_sig_id: str) -> None:
        raise RuntimeError("boom-from-async-hook")

    async def timeout_hook(_sig_id: str) -> None:
        raise TimeoutError("hook-timeout")

    bridge.on_shutdown(sync_hook)
    bridge.on_shutdown(awaitable_hook)
    bridge.on_shutdown(failing_hook)
    bridge.on_shutdown(timeout_hook)

    caught: list[Exception] = []

    def _worker() -> None:
        hooks = list(manager._shutdown_hooks)  # noqa: SLF001
        hooks[0]("term")
        hooks[1]("term")
        for hook in hooks[2:]:
            try:
                hook("term")
            except (RuntimeError, TimeoutError) as exc:
                caught.append(exc)

    t = threading.Thread(target=_worker)
    t.start()
    while t.is_alive():
        await asyncio.sleep(0.02)
    t.join(timeout=5.0)

    assert seen == ["sync:term", "awaitable:term"]
    assert len(caught) == 2
    assert "boom-from-async-hook" in str(caught[0])
    assert isinstance(caught[1], TimeoutError)
    assert "hook-timeout" in str(caught[1])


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
    bridge.on_shutdown(lambda sig: called.append(sig))
    loop.close()

    for fn in manager._signal_handlers["term"]:  # noqa: SLF001
        fn("term")
    for fn in manager._shutdown_hooks:  # noqa: SLF001
        fn("term")
    assert called == []


def test_bridge_on_shutdown_does_not_hang_on_idle_or_stopped_loop() -> None:
    """on_shutdown returns promptly if an explicit loop is not running or stops mid-hook."""
    # 1) Open but non-running loop must return immediately (never hang)
    idle_loop = asyncio.new_event_loop()
    try:
        manager = SignalManager(SignalManagerPolicy(subscriptions=("int", "term")))
        bridge = AsyncioSignalBridge(manager, loop=idle_loop)
        bridge.on_shutdown(lambda _sig: None)
        for fn in manager._shutdown_hooks:  # noqa: SLF001
            fn("term")
    finally:
        idle_loop.close()

    # 2) Running loop stopped while async hook is suspended must unblock promptly
    loop = asyncio.new_event_loop()
    started = threading.Event()

    def _run_loop() -> None:
        asyncio.set_event_loop(loop)
        loop.run_forever()

    loop_thread = threading.Thread(target=_run_loop, daemon=True)
    loop_thread.start()
    try:
        # Wait until loop is running
        deadline = time.monotonic() + 5.0
        while not loop.is_running() and time.monotonic() < deadline:
            time.sleep(0.01)

        manager2 = SignalManager(SignalManagerPolicy(subscriptions=("int", "term")))
        bridge2 = AsyncioSignalBridge(manager2, loop=loop)

        async def _suspended_hook(_sig: str) -> None:
            started.set()
            await asyncio.sleep(30.0)

        bridge2.on_shutdown(_suspended_hook)

        worker_done = threading.Event()

        def _worker() -> None:
            for fn in manager2._shutdown_hooks:  # noqa: SLF001
                fn("term")
            worker_done.set()

        w = threading.Thread(target=_worker, daemon=True)
        w.start()
        assert started.wait(timeout=5.0)
        loop.call_soon_threadsafe(loop.stop)
        assert worker_done.wait(timeout=5.0)
        w.join(timeout=5.0)
    finally:
        if loop.is_running():
            loop.call_soon_threadsafe(loop.stop)
        loop_thread.join(timeout=5.0)
        loop.close()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX SIGTERM/SIGINT subprocess signaling")
class TestAsyncioRealSignalSubprocess:
    """Real-signal subprocess proofs for deadlines, double-tap, and asyncio.run() ordering."""

    def _spawn(self, code: str) -> subprocess.Popen[str]:
        return subprocess.Popen(
            [sys.executable, "-u", "-c", code],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    def _wait_ready(self, proc: subprocess.Popen[str], timeout: float = 10.0) -> None:
        assert proc.stdout is not None
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            line = proc.stdout.readline()
            if "READY" in line:
                return
            if proc.poll() is not None:
                stderr = proc.stderr.read() if proc.stderr else ""
                raise AssertionError(f"Subprocess exited early rc={proc.returncode}: {stderr}")
        raise AssertionError("Timed out waiting for subprocess READY")

    def test_slow_async_shutdown_hook_hits_term_deadline_and_exits_143(self) -> None:
        code = """
import asyncio, os, signal
from pyfulmen.signals import AsyncioSignalBridge, DoubleTap, GraceMs, SignalManager, SignalManagerPolicy

signal.signal(signal.SIGINT, signal.default_int_handler)
signal.signal(signal.SIGTERM, signal.SIG_DFL)

policy = SignalManagerPolicy(
    subscriptions=("int", "term"),
    double_tap=DoubleTap.from_catalog(),
    grace_ms=GraceMs(int=1500, term=500),
)
manager = SignalManager(policy)
manager.set_exit_adapter(os._exit)

async def main():
    bridge = AsyncioSignalBridge(manager)
    async def slow_cleanup(_sig_id):
        await asyncio.sleep(5.0)
    bridge.on_shutdown(slow_cleanup)
    print("READY", flush=True)
    await asyncio.sleep(10.0)

with manager:
    asyncio.run(main())
"""
        proc = self._spawn(code)
        try:
            self._wait_ready(proc)
            os.kill(proc.pid, signal.SIGTERM)
            rc = proc.wait(timeout=5.0)
            assert rc == 143
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()

    def test_double_int_forces_exit_130_during_slow_async_hook(self) -> None:
        code = """
import asyncio, os, signal
from pyfulmen.signals import AsyncioSignalBridge, DoubleTap, GraceMs, SignalManager, SignalManagerPolicy

signal.signal(signal.SIGINT, signal.default_int_handler)
signal.signal(signal.SIGTERM, signal.SIG_DFL)

policy = SignalManagerPolicy(
    subscriptions=("int", "term"),
    double_tap=DoubleTap.from_catalog(),
    grace_ms=GraceMs(int=5000, term=5000),
)
manager = SignalManager(policy)
manager.set_exit_adapter(os._exit)

async def main():
    bridge = AsyncioSignalBridge(manager)
    async def slow_cleanup(_sig_id):
        await asyncio.sleep(5.0)
    bridge.on_shutdown(slow_cleanup)
    print("READY", flush=True)
    await asyncio.sleep(10.0)

with manager:
    asyncio.run(main())
"""
        proc = self._spawn(code)
        try:
            self._wait_ready(proc)
            os.kill(proc.pid, signal.SIGINT)
            time.sleep(0.15)
            os.kill(proc.pid, signal.SIGINT)
            rc = proc.wait(timeout=5.0)
            assert rc == 130
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()

    def test_quick_async_shutdown_hook_completes_cleanly(self) -> None:
        code = """
import asyncio, os, signal
from pyfulmen.signals import AsyncioSignalBridge, DoubleTap, GraceMs, SignalManager, SignalManagerPolicy

signal.signal(signal.SIGINT, signal.default_int_handler)
signal.signal(signal.SIGTERM, signal.SIG_DFL)

policy = SignalManagerPolicy(
    subscriptions=("int", "term"),
    double_tap=DoubleTap.from_catalog(),
    grace_ms=GraceMs(int=2000, term=2000),
)
manager = SignalManager(policy)
manager.set_exit_adapter(os._exit)

async def main():
    done = asyncio.Event()
    bridge = AsyncioSignalBridge(manager)
    async def quick_cleanup(_sig_id):
        await asyncio.sleep(0.1)
        done.set()
    bridge.on_shutdown(quick_cleanup)
    print("READY", flush=True)
    await done.wait()

with manager:
    asyncio.run(main())
print("CLEAN_EXIT", flush=True)
"""
        proc = self._spawn(code)
        try:
            self._wait_ready(proc)
            os.kill(proc.pid, signal.SIGTERM)
            rc = proc.wait(timeout=5.0)
            out = proc.stdout.read() if proc.stdout else ""
            assert rc == 0
            assert "CLEAN_EXIT" in out
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()

    def test_start_inside_asyncio_run_raises_foreign_handler_but_start_before_works(self) -> None:
        code = """
import asyncio, signal
from pyfulmen.signals import AsyncioSignalBridge, SignalManagerError, fulmen_default_manager

signal.signal(signal.SIGINT, signal.default_int_handler)
signal.signal(signal.SIGTERM, signal.SIG_DFL)

async def bad_order():
    m = fulmen_default_manager()
    try:
        m.start()
    except SignalManagerError as exc:
        assert exc.reason_code == "foreign_handler", exc.reason_code
        print("BAD_ORDER_FOREIGN_HANDLER", flush=True)
    else:
        raise AssertionError("Expected foreign_handler when start() runs inside asyncio.run()")

asyncio.run(bad_order())

signal.signal(signal.SIGINT, signal.default_int_handler)
manager = fulmen_default_manager()
async def good_order():
    bridge = AsyncioSignalBridge(manager)
    bridge.on_shutdown(lambda _sig: None)
    print("GOOD_ORDER_OK", flush=True)

with manager:
    asyncio.run(good_order())
"""
        proc = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            check=True,
            timeout=10.0,
        )
        assert "BAD_ORDER_FOREIGN_HANDLER" in proc.stdout
        assert "GOOD_ORDER_OK" in proc.stdout
