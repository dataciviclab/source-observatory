"""Test per l'unità E2E di una singola fonte (scripts/source_run.py)."""

from __future__ import annotations

import json

import pandas as pd
import pytest

from scripts import source_run

CFG_BASE = {
    "source_kind": "catalog",
    "protocol": "ckan",
    "observation_mode": "catalog-watch",
    "base_url": "https://example.test/api",
    "catalog_baseline": {"value": 1, "method": "package_search"},
}


def _previous_rows(n: int = 2) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "source_id": "demo_ckan",
                "protocol": "ckan",
                "item_id": f"ds-{i}",
                "item_name": f"Dataset {i}",
                "title": f"Dataset {i}",
                "format": "CSV",
                "source_status": "active",
                "stale_reason": None,
                "scope_status": "explicit",
                "inventory_method": "package_search",
                "last_successful_fetch": "2026-12-02T23:50:23+00:00",
                "captured_at": "2026-12-02T23:50:23+00:00",
            }
            for i in range(n)
        ]
    )


@pytest.mark.pure_unit
def test_preserve_previous_marks_stale_with_real_reason() -> None:
    rows = source_run.preserve_previous(_previous_rows(), "demo_ckan", "source_429")

    assert len(rows) == 2
    assert set(rows["source_status"]) == {"stale"}
    assert set(rows["stale_reason"]) == {"source_429"}
    # la provenienza non viene toccata
    assert set(rows["scope_status"]) == {"explicit"}
    assert set(rows["last_successful_fetch"]) == {"2026-12-02T23:50:23+00:00"}


@pytest.mark.pure_unit
def test_preserve_previous_empty_without_history() -> None:
    assert source_run.preserve_previous(None, "demo_ckan", "source_429").empty
    assert source_run.preserve_previous(pd.DataFrame(), "demo_ckan", "source_429").empty


@pytest.mark.pure_unit
def test_prepare_active_rows_dedupes_and_stamps_fetch() -> None:
    rows = [{"source_id": "demo_ckan", "item_id": "1"}, {"source_id": "demo_ckan", "item_id": "1"}]
    df = source_run.prepare_active_rows(rows, "2026-12-03T10:00:00+00:00")

    assert len(df) == 1
    assert df.iloc[0]["source_status"] == "active"
    assert df.iloc[0]["last_successful_fetch"] == "2026-12-03T10:00:00+00:00"


@pytest.mark.pure_unit
def test_collect_one_maps_429_reason(monkeypatch) -> None:
    def boom(source_id, cfg, captured_at):
        raise RuntimeError("429 Client Error: Too Many Requests")

    monkeypatch.setattr("scripts.collectors.dispatch", boom)
    result = source_run.collect_one("demo_ckan", CFG_BASE, "2026-12-03T10:00:00+00:00")

    assert result["outcome"] == "error"
    assert result["reason"] == "source_429"
    assert "Too Many Requests" in result["error"]


@pytest.mark.pure_unit
def test_run_source_error_preserves_previous_stale(tmp_path, monkeypatch) -> None:
    out = tmp_path / "demo_ckan"
    out.mkdir(parents=True)
    _previous_rows().to_parquet(out / "inventory.parquet", index=False)
    (out / "state.json").write_text(
        json.dumps({"last_success_at": "2026-12-02T23:50:23+00:00"}), encoding="utf-8"
    )

    monkeypatch.setattr(source_run, "load_registry", lambda: {"demo_ckan": CFG_BASE})
    monkeypatch.setattr(source_run, "_radar_entry", lambda sid: None)
    monkeypatch.setattr(
        source_run,
        "collect_one",
        lambda sid, cfg, captured_at, timeout=None: {
            "outcome": "error",
            "rows": [],
            "error": "429 Client Error: Too Many Requests",
            "reason": "source_429",
            "seconds": 1.0,
        },
    )

    state = source_run.run_source("demo_ckan", validate=False, sources_dir=tmp_path)

    inventory = pd.read_parquet(out / "inventory.parquet")
    report = json.loads((out / "report.json").read_text())
    assert state["outcome"] == "error"
    assert state["rows_stale"] == 2
    assert state["last_success_at"] == "2026-12-02T23:50:23+00:00"
    assert set(inventory["stale_reason"]) == {"source_429"}
    assert report["inventory"]["stale_items"] == 2
    assert report["inventory"]["delta"] is None
    assert report["inventory"]["delta_reason"] == "stale_rows"
    assert report["operational_verdict"]["label"] == "STALE"


@pytest.mark.pure_unit
def test_run_source_ok_without_validation(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(source_run, "load_registry", lambda: {"demo_ckan": CFG_BASE})
    monkeypatch.setattr(source_run, "_radar_entry", lambda sid: None)
    monkeypatch.setattr(
        source_run,
        "collect_one",
        lambda sid, cfg, captured_at, timeout=None: {
            "outcome": "ok",
            "rows": [
                {"source_id": sid, "item_id": "1", "title": "A", "format": "CSV"},
                {"source_id": sid, "item_id": "2", "title": "B", "format": "CSV"},
            ],
            "error": None,
            "reason": None,
            "seconds": 1.0,
        },
    )

    state = source_run.run_source("demo_ckan", validate=False, sources_dir=tmp_path)

    report = json.loads((tmp_path / "demo_ckan" / "report.json").read_text())
    assert state["outcome"] == "ok"
    assert state["rows_active"] == 2
    assert state["rows_stale"] == 0
    assert state["validated"] is False
    assert report["inventory"]["active_items"] == 2
    assert report["inventory"]["delta"] == 1


@pytest.mark.pure_unit
def test_collect_one_timeout_returns_without_hanging(monkeypatch) -> None:
    import time as _time

    def slow(source_id, cfg, captured_at):
        _time.sleep(0.5)
        return None

    monkeypatch.setattr("scripts.collectors.dispatch", slow)
    result = source_run.collect_one("demo_ckan", CFG_BASE, "2026-12-03T10:00:00+00:00", timeout=0)

    assert result["outcome"] == "timeout"
    assert result["reason"] == "timeout"
    assert result["rows"] == []
