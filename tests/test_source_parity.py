"""Parità tra il percorso batch e `so-source run` sui casi reali.

Stessi input → stesso verdict e stesso stato. Protegge l'orchestrazione, non
`build_report` (che è già condiviso).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from scripts.engine.report import build_report
from scripts.source_run import build_state, run_source

_CFG = {
    "source_kind": "catalog",
    "protocol": "ckan",
    "observation_mode": "catalog-watch",
    "base_url": "https://example.test/api",
    "catalog_baseline": {"value": 1, "method": "package_search"},
}


def _recent_iso(hours_ago: int = 1) -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).isoformat(timespec="seconds")


def _rows(source_id: str, status: str, n: int = 3) -> list[dict]:
    captured_at = _recent_iso()
    stale_fetch = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat(timespec="seconds")
    return [
        {
            "source_id": source_id,
            "protocol": "ckan",
            "item_id": f"ds-{i}",
            "title": f"Dataset {i}",
            "format": "CSV",
            "inventory_method": "package_search",
            "source_status": status,
            "stale_reason": "empty_result" if status == "stale" else None,
            "last_successful_fetch": stale_fetch if status == "stale" else captured_at,
            "captured_at": captured_at,
        }
        for i in range(n)
    ]


def _results(source_id: str, n: int = 3) -> list[dict]:
    return [
        {"dataset_group": f"{source_id}/ds-{i}", "source_id": source_id, "reachable": True}
        for i in range(n)
    ]


def _batch(source_id: str, rows: list[dict], results: list[dict], outcome: str) -> dict:
    report = build_report(
        source_id=source_id,
        cfg=_CFG,
        radar_result=None,
        rows=rows,
        captured_at=_recent_iso(),
        results=results,
        total_groups=len(results) or None,
    )
    error = None
    stale_reason = "empty_result" if outcome == "empty" else None
    return {
        "report": report,
        "state": build_state(
            source_id,
            report,
            outcome=outcome,
            error=error,
            stale_reason=stale_reason,
            last_success_at=report["inventory"].get("checked_at"),
        ),
    }


@pytest.mark.contract
def test_parity_adm_batch_vs_runner(tmp_path, monkeypatch) -> None:
    rows = _rows("adm_opendata", "active")
    results = _results("adm_opendata")

    batch = _batch("adm_opendata", rows, results, "ok")
    assert batch["report"]["operational_verdict"]["label"] == "INVENTORY_CHANGED"
    assert batch["state"]["delta"] == 2

    monkeypatch.setattr("scripts.source_run.load_registry", lambda: {"adm_opendata": _CFG})
    monkeypatch.setattr("scripts.source_run._radar_entry", lambda sid: None)
    monkeypatch.setattr(
        "scripts.source_run.collect_one",
        lambda sid, cfg, ts, timeout=None: {
            "outcome": "ok",
            "rows": rows,
            "error": None,
            "reason": None,
            "seconds": 1.0,
        },
    )
    monkeypatch.setattr(
        "scripts.source_run.validate_rows",
        lambda df, workers=1, max_groups=None: (results, len(results)),
    )

    runner = run_source("adm_opendata", sources_dir=tmp_path)
    runner_report = __import__("json").loads(
        (tmp_path / "adm_opendata" / "report.json").read_text()
    )

    assert runner["verdict"] == batch["state"]["verdict"]
    assert runner["rows_total"] == batch["state"]["rows_total"]
    assert runner["delta"] == batch["state"]["delta"]
    assert (
        runner_report["operational_verdict"]["label"]
        == batch["report"]["operational_verdict"]["label"]
    )


@pytest.mark.contract
def test_parity_opencoesione_batch_vs_runner(tmp_path, monkeypatch) -> None:
    stale_rows = _rows("opencoesione", "stale", n=3)
    batch = _batch("opencoesione", stale_rows, [], "empty")
    assert batch["report"]["operational_verdict"]["label"] == "STALE"
    assert batch["state"]["delta"] is None
    assert batch["state"]["delta_reason"] == "stale_rows"

    out = tmp_path / "opencoesione"
    out.mkdir(parents=True)
    pd.DataFrame(stale_rows).to_parquet(out / "inventory.parquet", index=False)

    monkeypatch.setattr("scripts.source_run.load_registry", lambda: {"opencoesione": _CFG})
    monkeypatch.setattr("scripts.source_run._radar_entry", lambda sid: None)
    monkeypatch.setattr(
        "scripts.source_run.collect_one",
        lambda sid, cfg, ts, timeout=None: {
            "outcome": "empty",
            "rows": [],
            "error": None,
            "reason": "empty_result",
            "seconds": 1.0,
        },
    )

    runner = run_source("opencoesione", sources_dir=tmp_path)

    assert runner["verdict"] == batch["state"]["verdict"] == "STALE"
    assert runner["rows_stale"] == batch["state"]["rows_stale"] == 3
    assert runner["delta"] is None
    assert runner["delta_reason"] == "stale_rows"
