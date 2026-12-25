"""Parity tests between sysprims catalogs and pyfulmen's synced Crucible tables."""

from __future__ import annotations

from pathlib import Path

import yaml

from pyfulmen.foundry import ExitCode
from pyfulmen.signals import (
    catalog_source,
    exit_code_info,
    list_catalog_signals,
    shell_signal_exit_code,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
CRUCIBLE_SIGNALS_YAML = REPO_ROOT / "config" / "crucible-py" / "library" / "foundry" / "signals.yaml"


def test_catalog_source_metadata_present() -> None:
    source = catalog_source()
    assert source["contract"] == "contract:process-catalog/v0"
    assert isinstance(source["ref"], str) and source["ref"]


def test_signals_catalog_parity_with_crucible_yaml() -> None:
    """All 9 signals in synced Crucible signals.yaml match sysprims' signal catalog."""
    crucible_data = yaml.safe_load(CRUCIBLE_SIGNALS_YAML.read_text(encoding="utf-8"))
    crucible_signals = {entry["id"]: entry for entry in crucible_data["signals"]}
    sysprims_signals = {entry["id"]: entry for entry in list_catalog_signals()}

    assert set(sysprims_signals.keys()) == set(crucible_signals.keys())
    assert len(sysprims_signals) == 9

    for sig_id, cru_entry in crucible_signals.items():
        sp_entry = sysprims_signals[sig_id]
        assert sp_entry["name"] == cru_entry["name"]
        # Verify Unix signal numbers match across linux, darwin, freebsd
        cru_nums = cru_entry.get("unix_numbers") or cru_entry.get("numbers") or {}
        sp_nums = sp_entry.get("numbers", {})
        for plat in ("linux", "darwin", "freebsd"):
            if plat in cru_nums:
                assert sp_nums[plat] == cru_nums[plat], f"Mismatch for {sig_id} on {plat}"
                assert shell_signal_exit_code(sig_id, plat) == 128 + cru_nums[plat]


def test_exit_codes_parity_with_pyfulmen_foundry() -> None:
    """All 58 ExitCode values in pyfulmen.foundry.exit_codes resolve in sysprims."""
    all_codes = list(ExitCode)
    assert len(all_codes) >= 58

    for code in all_codes:
        info = exit_code_info(int(code))
        assert info["code"] == int(code)
        assert isinstance(info["name"], str) and info["name"]
