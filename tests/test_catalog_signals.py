"""Test del mapping verdict → segnale legacy per ACB (H2a)."""

from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest

from scripts.build_source_reports import (
    SIGNAL_BY_VERDICT,
    build_catalog_signals,
)

_REPO_ROOT = Path(__file__).resolve().parents[1]
_SCHEMA = json.loads(
    (_REPO_ROOT / "schemas" / "catalog_signals.schema.json").read_text(encoding="utf-8")
)


def _summary(verdict: str, source_id: str = "demo") -> dict:
    return {
        "source_id": source_id,
        "protocol": "ckan",
        "verdict": verdict,
        "inventory_items": 10,
        "scored_items": 5,
        "reachable": 4,
        "avg_readiness": 7.5,
    }


@pytest.mark.pure_unit
@pytest.mark.parametrize(
    "verdict, signal_type, result",
    [
        ("DOWN", "missing_data", "regressione"),
        ("UNREACHABLE", "missing_data", "regressione"),
        ("STALE", "missing_data", "regressione"),
        ("NO_DATA", "missing_data", "regressione"),
        ("INVENTORY_CHANGED", "inventory change", "inventory change"),
        ("PARTIALLY_SCOPED", "follow-up candidate", "missing_data"),
        ("CATALOG_ONLY", "no signal", "stabile"),
        ("NOT_PROBEABLE", "no signal", "stabile"),
        ("HEALTH_ONLY", "no signal", "stabile"),
        ("STABLE", "no signal", "stabile"),
    ],
)
def test_verdict_maps_to_legacy_signal(verdict, signal_type, result) -> None:
    payload = build_catalog_signals([_summary(verdict)])
    signal = payload["signals"][0]
    assert signal["signal_type"] == signal_type
    assert signal["result"] == result
    assert signal["suggested_action"] not in ("", "nessuna") or signal_type == "no signal"


@pytest.mark.pure_unit
def test_unknown_verdict_raises() -> None:
    with pytest.raises(ValueError, match="senza mapping"):
        build_catalog_signals([_summary("NEW_VERDICT")])


@pytest.mark.pure_unit
def test_payload_validates_against_schema() -> None:
    payload = build_catalog_signals([_summary(verdict) for verdict in SIGNAL_BY_VERDICT])
    jsonschema.validate(instance=payload, schema=_SCHEMA)
    assert payload["sources_checked"] == len(SIGNAL_BY_VERDICT)
    assert all(isinstance(s["metric_value"], int) for s in payload["signals"])


@pytest.mark.pure_unit
def test_detail_carries_denominators() -> None:
    signal = build_catalog_signals([_summary("STALE")])["signals"][0]
    assert "verdict=STALE" in signal["detail"]
    assert "items=10" in signal["detail"]
    assert "probed=5" in signal["detail"]
    assert "reachable=80.0%" in signal["detail"]


@pytest.mark.pure_unit
def test_actionable_verdicts_produce_alert_types() -> None:
    """I tipi che ACB considera alert non devono restare `no signal`."""
    alert_types = {"missing_data", "inventory change", "follow-up candidate"}
    actionable = {
        "DOWN",
        "UNREACHABLE",
        "STALE",
        "NO_DATA",
        "INVENTORY_CHANGED",
        "PARTIALLY_SCOPED",
    }
    for verdict in actionable:
        signal = build_catalog_signals([_summary(verdict)])["signals"][0]
        assert signal["signal_type"] in alert_types
