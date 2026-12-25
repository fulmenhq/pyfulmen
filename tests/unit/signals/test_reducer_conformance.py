"""Conformance replay of sysprims' shared signal-manager reducer vectors."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from pyfulmen.signals import SignalManagerError, SignalManagerReducer

VECTORS_PATH = Path(__file__).resolve().parents[2] / "fixtures" / "signals" / "reducer.vectors.json"


def _load_vectors() -> list[dict[str, Any]]:
    data = json.loads(VECTORS_PATH.read_text(encoding="utf-8"))
    return list(data["vectors"])


VECTORS = _load_vectors()


def test_reducer_vectors_corpus_non_empty() -> None:
    assert len(VECTORS) >= 36


@pytest.mark.parametrize("vector", VECTORS, ids=lambda v: str(v["id"]))
def test_reducer_conformance_vector(vector: dict[str, Any]) -> None:
    """Replay each conformance vector through pyfulmen.signals.SignalManagerReducer."""
    reducer = SignalManagerReducer(vector["policy"])

    for step in vector["steps"]:
        event = step["event"]
        if "error" in step:
            before_state = reducer.state()
            with pytest.raises(SignalManagerError) as exc_info:
                reducer.step(event)
            assert exc_info.value.reason_code == step["error"]
            assert reducer.state() == before_state
        else:
            result = reducer.step(event)
            assert result["effects"] == step["effects"]

    assert reducer.state()["phase"] == vector["final_phase"]
