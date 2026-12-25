"""Unit tests for pyfulmen.signals lazy loading, defaults, glob guard, and CLI."""

from __future__ import annotations

import builtins
import json
import subprocess
import sys
from unittest.mock import patch

import pytest

import pyfulmen.signals as signals
from pyfulmen.cli import main as cli_main
from pyfulmen.signals import (
    FULMEN_DEFAULT_INT_GRACE_MS,
    FULMEN_DEFAULT_TERM_GRACE_MS,
    MAX_SIGNAL_GLOB_PATTERN,
    DoubleTap,
    GraceMs,
    SignalManager,
    SignalManagerPolicy,
    SysprimsError,
    fulmen_default_manager,
    fulmen_default_policy,
    get_module_info,
    match_signal_names,
)
from pyfulmen.signals._sysprims_loader import require_sysprims


class TestLazyImportAndMissingExtra:
    """Importing pyfulmen must never import sysprims; missing extra raises clear ImportError."""

    def test_import_pyfulmen_does_not_import_sysprims(self) -> None:
        code = (
            "import sys, pyfulmen\n"
            "assert 'sysprims' not in sys.modules, 'sysprims eagerly imported'\n"
            "assert 'pyfulmen.signals' not in sys.modules, 'pyfulmen.signals eagerly imported'\n"
            "print('LAZY_OK')\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            check=True,
        )
        assert "LAZY_OK" in proc.stdout

    def test_star_import_pyfulmen_does_not_import_sysprims(self) -> None:
        code = (
            "import sys\n"
            "from pyfulmen import *  # noqa: F403\n"
            "assert 'sysprims' not in sys.modules, 'star import eagerly imported sysprims'\n"
            "assert 'pyfulmen.signals' not in sys.modules, 'star import eagerly imported pyfulmen.signals'\n"
            "print('STAR_IMPORT_OK')\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            check=True,
        )
        assert "STAR_IMPORT_OK" in proc.stdout

    def test_require_sysprims_missing_extra_raises_clear_import_error(self) -> None:
        real_import = builtins.__import__

        def _blocked_import(name: str, *args: object, **kwargs: object) -> object:
            if name == "sysprims":
                raise ImportError("No module named 'sysprims'")
            return real_import(name, *args, **kwargs)

        with (
            patch.dict(sys.modules, {"sysprims": None}),
            patch("builtins.__import__", side_effect=_blocked_import),
            pytest.raises(ImportError, match=r"pyfulmen\[signals\]"),
        ):
            require_sysprims()


class TestFulmenDefaults:
    """Verify fulmen_default_policy() and fulmen_default_manager() shapes."""

    def test_default_constants(self) -> None:
        assert FULMEN_DEFAULT_INT_GRACE_MS == 5_000
        assert FULMEN_DEFAULT_TERM_GRACE_MS == 30_000
        assert MAX_SIGNAL_GLOB_PATTERN == 64

    def test_fulmen_default_policy_unix(self) -> None:
        with patch.object(sys, "platform", "linux"):
            policy = fulmen_default_policy()
        assert isinstance(policy, SignalManagerPolicy)
        assert policy.subscriptions == ("int", "term", "hup")
        assert policy.double_tap == DoubleTap.from_catalog()
        assert policy.grace_ms == GraceMs(int=5_000, term=30_000)

    def test_fulmen_default_policy_windows(self) -> None:
        with patch.object(sys, "platform", "win32"):
            policy = fulmen_default_policy()
        assert policy.subscriptions == ("int", "term")
        assert policy.double_tap == DoubleTap.from_catalog()
        assert policy.grace_ms == GraceMs(int=5_000, term=30_000)

    def test_fulmen_default_manager_is_inert_and_has_exit_adapter(self) -> None:
        manager = fulmen_default_manager()
        assert isinstance(manager, SignalManager)
        assert manager.state()["phase"] == "running"
        assert manager._exit_adapter is not None  # noqa: SLF001
        # Closing an unstarted manager is idempotent
        manager.close()
        manager.close()


class TestMatchSignalNamesGuard:
    """Verify MAX_SIGNAL_GLOB_PATTERN input cap before delegating to sysprims."""

    def test_valid_glob_matches_signals(self) -> None:
        matches = match_signal_names("SIGUSR*")
        assert matches == ["SIGUSR1", "SIGUSR2"]

    def test_pattern_at_max_length_allowed(self) -> None:
        assert match_signal_names("*" * MAX_SIGNAL_GLOB_PATTERN) == match_signal_names("*")

    def test_pattern_exceeding_max_length_rejected(self) -> None:
        with pytest.raises(SysprimsError, match="maximum length"):
            match_signal_names("a" * (MAX_SIGNAL_GLOB_PATTERN + 1))

    def test_non_string_pattern_rejected(self) -> None:
        with pytest.raises(SysprimsError, match="must be a string"):
            match_signal_names(123)  # type: ignore[arg-type]


class TestModuleInfoAndCLI:
    """Verify get_module_info() and pyfulmen signals CLI commands."""

    def test_get_module_info_structure(self) -> None:
        info = get_module_info()
        assert info["name"] == "PyFulmen Signals"
        assert info["catalog_source"]["contract"] == "contract:process-catalog/v0"
        assert info["platform"] == sys.platform
        assert hasattr(signals, "SignalManager")

    def test_cli_signals_info_json(self, capsys: pytest.CaptureFixture[str]) -> None:
        rc = cli_main(["signals", "info", "--format", "json"])
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["catalog_source"]["contract"] == "contract:process-catalog/v0"

    def test_cli_signals_list_json(self, capsys: pytest.CaptureFixture[str]) -> None:
        rc = cli_main(["signals", "list", "--format", "json", "--platform", "all"])
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)
        assert len(payload) == 9
        by_name = {item["signal"]: item for item in payload}
        assert by_name["SIGTERM"]["platforms"]["windows"] is True
        assert by_name["SIGINT"]["platforms"]["windows"] is True
        assert by_name["SIGKILL"]["platforms"]["linux"] is False
        assert by_name["SIGKILL"]["platforms"]["darwin"] is False
        assert by_name["SIGKILL"]["platforms"]["windows"] is False

    def test_cli_signals_list_unknown_platform_does_not_default_to_linux(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        with patch.object(sys, "platform", "openbsd7"):
            rc = cli_main(["signals", "list", "--format", "json"])
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)
        assert all(item["supported"] is False for item in payload)
        assert all(item["platform_support"] == "unsupported" for item in payload)

    def test_cli_signals_windows_fallback_json(self, capsys: pytest.CaptureFixture[str]) -> None:
        rc = cli_main(["signals", "windows-fallback", "--format", "json"])
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)
        assert "SIGHUP" in payload["documentation"]
