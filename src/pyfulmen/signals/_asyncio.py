"""Asyncio adapter for ``sysprims.SignalManager``.

``sysprims.SignalManager`` owns ``signal.signal`` registration on the main
thread and runs user callbacks on its dedicated callback thread (never inside
the raw OS signal handler). This module provides a thin bridge that hands
manager callbacks to an ``asyncio`` event loop via ``call_soon_threadsafe``
without registering competing ``loop.add_signal_handler`` handlers.
"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Callable
from typing import Any

from pyfulmen.signals._sysprims_loader import require_sysprims

_sysprims = require_sysprims()

from sysprims import SignalManager  # noqa: E402

AsyncOrSyncSignalCallback = Callable[[str], Any]
AsyncOrSyncReloadCallback = Callable[[], Any]


def _schedule_on_loop(
    loop: asyncio.AbstractEventLoop,
    pending_tasks: set[asyncio.Task[Any]],
    fn: Callable[..., Any],
    *args: Any,
) -> None:
    """Schedule a sync or async callback onto ``loop`` from any thread."""
    if loop.is_closed():
        return

    def _invoke() -> None:
        if loop.is_closed():
            return
        if inspect.iscoroutinefunction(fn):
            task = loop.create_task(fn(*args))
            pending_tasks.add(task)
            task.add_done_callback(pending_tasks.discard)
        else:
            result = fn(*args)
            if inspect.isawaitable(result):

                async def _await_result(awaitable: Awaitable[Any]) -> Any:
                    return await awaitable

                task = loop.create_task(_await_result(result))
                pending_tasks.add(task)
                task.add_done_callback(pending_tasks.discard)

    try:
        loop.call_soon_threadsafe(_invoke)
    except RuntimeError:
        # Loop closed concurrently between check and schedule.
        return


class AsyncioSignalBridge:
    """Thin ``call_soon_threadsafe`` bridge from ``SignalManager`` to an ``asyncio`` loop.

    Never calls ``signal.signal`` or ``loop.add_signal_handler``; ``SignalManager``
    remains the sole owner of OS signal dispositions.
    """

    def __init__(
        self,
        manager: SignalManager,
        loop: asyncio.AbstractEventLoop | None = None,
    ) -> None:
        self._manager = manager
        self._loop = loop if loop is not None else asyncio.get_running_loop()
        self._pending_tasks: set[asyncio.Task[Any]] = set()

    @property
    def manager(self) -> SignalManager:
        """Underlying ``SignalManager``."""
        return self._manager

    @property
    def loop(self) -> asyncio.AbstractEventLoop:
        """Target ``asyncio`` event loop."""
        return self._loop

    def on(self, signal_id: str, callback: AsyncOrSyncSignalCallback) -> None:
        """Register a signal callback dispatched onto the event loop."""

        def _bridge(sig_id: str) -> None:
            _schedule_on_loop(self._loop, self._pending_tasks, callback, sig_id)

        self._manager.on(signal_id, _bridge)

    def on_shutdown(self, callback: AsyncOrSyncSignalCallback) -> None:
        """Register a shutdown hook dispatched onto the event loop."""

        def _bridge(sig_id: str) -> None:
            _schedule_on_loop(self._loop, self._pending_tasks, callback, sig_id)

        self._manager.on_shutdown(_bridge)

    def on_reload(self, callback: AsyncOrSyncReloadCallback) -> None:
        """Register a reload hook dispatched onto the event loop."""

        def _bridge() -> None:
            _schedule_on_loop(self._loop, self._pending_tasks, callback)

        self._manager.on_reload(_bridge)


def bind_asyncio_signal(
    manager: SignalManager,
    signal_id: str,
    callback: AsyncOrSyncSignalCallback,
    *,
    loop: asyncio.AbstractEventLoop | None = None,
) -> AsyncioSignalBridge:
    """Bind a single signal callback to an ``asyncio`` event loop."""
    bridge = AsyncioSignalBridge(manager, loop=loop)
    bridge.on(signal_id, callback)
    return bridge


def bind_asyncio_shutdown(
    manager: SignalManager,
    callback: AsyncOrSyncSignalCallback,
    *,
    loop: asyncio.AbstractEventLoop | None = None,
) -> AsyncioSignalBridge:
    """Bind a shutdown hook to an ``asyncio`` event loop."""
    bridge = AsyncioSignalBridge(manager, loop=loop)
    bridge.on_shutdown(callback)
    return bridge


def bind_asyncio_reload(
    manager: SignalManager,
    callback: AsyncOrSyncReloadCallback,
    *,
    loop: asyncio.AbstractEventLoop | None = None,
) -> AsyncioSignalBridge:
    """Bind a reload hook to an ``asyncio`` event loop."""
    bridge = AsyncioSignalBridge(manager, loop=loop)
    bridge.on_reload(callback)
    return bridge
