# PyFulmen Signals Module

## Overview

`pyfulmen.signals` delegates signal catalogs, exit-code catalogs, the pure policy reducer, and the runtime `SignalManager` to **`sysprims`** behind the optional `pyfulmen[signals]` extra, and provides Fulmen default policy helpers plus asyncio and HTTP admin endpoint adapters on top.

- **Install:** `pip install 'pyfulmen[signals]'` (or `pip install 'pyfulmen[full]'`).
- **Lazy loading:** `import pyfulmen` never imports `sysprims` or `pyfulmen.signals`. Importing `pyfulmen.signals` without the extra raises `ImportError` naming `pyfulmen[signals]`.
- **Single handler owner:** `sysprims.SignalManager` owns `signal.signal` on Python's main thread (one active manager per process). `pyfulmen` never calls `signal.signal` or `loop.add_signal_handler`.

## Quick Start

### Sync Usage (`fulmen_default_manager`)

```python
from pyfulmen.signals import fulmen_default_manager

manager = fulmen_default_manager()
manager.on_shutdown(lambda sig_id: print(f"Shutting down on {sig_id}..."))
manager.on_reload(lambda: print("Reloading configuration..."))

# Handlers attach only when start() / __enter__() runs on the main thread
with manager:
    manager.wait()
```

`fulmen_default_policy()` configures:

- Subscriptions: `("int", "term", "hup")` on Unix, `("int", "term")` on Windows
- Double-tap: `DoubleTap.from_catalog()` (2000ms window, exit code `130`)
- Grace deadlines: `FULMEN_DEFAULT_INT_GRACE_MS = 5_000` (5s), `FULMEN_DEFAULT_TERM_GRACE_MS = 30_000` (30s)

`fulmen_default_manager()` pairs that policy with an `os._exit` process exit adapter (required because `sysprims` invokes the exit adapter from its dispatch thread). Note that `os._exit` skips `atexit` handlers, `finally` blocks, and buffered output, and `HUP` is a no-op unless a reload hook is registered.

Bare `SignalManager()` uses `sysprims` opt-in defaults: no grace deadlines, no double-tap, and no exit adapter.

### Asyncio Usage (`AsyncioSignalBridge`)

`asyncio.run()` installs its own `SIGINT` handler before entering the coroutine, so calling `manager.start()` inside `asyncio.run()` raises `SignalManagerError("foreign_handler", ...)`. Always start the manager **before** `asyncio.run()`, then construct `AsyncioSignalBridge(manager)` inside `main()`:

```python
import asyncio
from pyfulmen.signals import AsyncioSignalBridge, fulmen_default_manager


async def main(manager) -> None:
    stop_event = asyncio.Event()
    bridge = AsyncioSignalBridge(manager)

    async def cleanup(sig_id: str) -> None:
        try:
            await asyncio.sleep(0.1)
        finally:
            stop_event.set()

    bridge.on_shutdown(cleanup)
    bridge.on_reload(lambda: print("Reload requested"))
    await stop_event.wait()


manager = fulmen_default_manager()
with manager:
    asyncio.run(main(manager))
```

`bridge.on_shutdown()` blocks `sysprims`' callback thread until the async hook finishes so grace deadlines and double-tap force-exit remain enforced while cleanup runs. The shutdown hook must cause `main()` to return (for example by setting `stop_event`) so `with manager:` exits and restores OS signal handlers; once shutdown completes, the manager stops and ignores further signals until `close()`. `bridge.on()` and `bridge.on_reload()` dispatch via `call_soon_threadsafe`.

### Admin Signal Endpoint (`POST /admin/signal`)

```python
from pyfulmen.signals import (
    AdminSignalEndpoint,
    SignalRequest,
    build_windows_fallback_docs,
    create_bearer_token_auth,
)

endpoint = AdminSignalEndpoint(
    dispatch=lambda sig_id, meta: print(f"Dispatched {sig_id} ({meta.correlation_id})"),
    auth=create_bearer_token_auth("replace-with-strong-secret"),
)

response = endpoint.handle(
    SignalRequest(signal="SIGHUP", reason="operator reload"),
    req={"Authorization": "Bearer replace-with-strong-secret"},
)

# Generate Markdown curl examples for Windows HTTP fallback signals
docs = build_windows_fallback_docs("http://127.0.0.1:8080")
```

`AdminSignalEndpoint` enforces authentication before payload parsing, validates signals against `sysprims.resolve_signal()`, rejects Unicode control characters (`Cc`/`Zl`/`Zp`) and oversized `correlation_id` (>128) / `reason` (>512), applies optional rate limiting, logs audit events to either `pyfulmen.logging.Logger` or stdlib `logging.Logger`, and returns HTTP 500 (`dispatch_failed`) if `dispatch` raises.

### Guarded Signal Glob Matching

```python
from pyfulmen.signals import MAX_SIGNAL_GLOB_PATTERN, match_signal_names

matches = match_signal_names("SIGUSR*")  # ["SIGUSR1", "SIGUSR2"]
```

`match_signal_names()` enforces `MAX_SIGNAL_GLOB_PATTERN = 64` before delegating to `sysprims.match_signal_names()`.

## CLI Commands

Requires `pyfulmen[signals]`:

```bash
pyfulmen signals info --format json
pyfulmen signals list --platform all --format json
pyfulmen signals windows-fallback --format markdown
```

## Test Suite

- `tests/unit/signals/test_reducer_conformance.py` — replays 36 shared `reducer.vectors.json` conformance vectors
- `tests/unit/signals/test_catalog_parity.py` — verifies 9 signals and 58 exit codes against synced Crucible tables
- `tests/unit/signals/test_init.py` — lazy import, missing-extra `ImportError`, `fulmen_default_policy`/`fulmen_default_manager`, glob guard, CLI
- `tests/unit/signals/test_asyncio.py` — `AsyncioSignalBridge` blocking shutdown, real-signal subprocess tests, `start()`-before-`asyncio.run()` ordering
- `tests/unit/signals/test_http.py` — `AdminSignalEndpoint` auth, allowlist, rate limit, Unicode control chars, logger parity, 500 `dispatch_failed`
- `tests/integration/test_signals_integration.py` — end-to-end manager lifecycle and adapter integration
