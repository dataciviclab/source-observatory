"""Unità E2E di una fonte: collect → preserve → validate → report → state.

Un solo posto per la semantica di una fonte. Lo usano:

- ``scripts/source_cli.py`` (``so-source run/inventory``) per la diagnosi;
- ``scripts/build_catalog_inventory.py`` per collect e preservazione nel batch;
- in prospettiva, il batch e ``so-catalog`` per validate/report.

I/O solo qui e nel chiamante: le funzioni di classificazione sono pure e
testabili senza rete.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pandas as pd

from scripts._constants import load_registry
from scripts.collectors.base import inventory_cfg, now_utc_iso
from scripts.engine.report import build_report
from scripts.engine.source_collect import collect_one  # noqa: F401 — re-export

REPO_ROOT = Path(__file__).resolve().parents[1]
SOURCES_DIR = REPO_ROOT / "data" / "sources"


# ── Righe ────────────────────────────────────────────────────────────────────


def preserve_previous(
    previous: pd.DataFrame | None,
    source_id: str,
    reason: str,
) -> pd.DataFrame:
    """Righe della fonte da tenere quando il collect fallisce o è vuoto.

    Le righe restano attribuibili: cambia solo lo stato, non la provenienza.
    """
    if previous is None or previous.empty or "source_id" not in previous.columns:
        return pd.DataFrame()
    rows = previous[previous["source_id"] == source_id].copy()
    if rows.empty:
        return rows
    rows["source_status"] = "stale"
    rows["stale_reason"] = reason
    return rows


def prepare_active_rows(rows: list[dict[str, Any]], captured_at: str) -> pd.DataFrame:
    """Righe di un collect riuscito, deduplicate per (source_id, item_id)."""
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df["source_status"] = "active"
    df["stale_reason"] = None
    df["last_successful_fetch"] = captured_at
    if "captured_at" not in df.columns:
        df["captured_at"] = captured_at
    if {"source_id", "item_id"}.issubset(df.columns):
        df = df.drop_duplicates(subset=["source_id", "item_id"], keep="first")
    return df.reset_index(drop=True)


# ── Validate ─────────────────────────────────────────────────────────────────


def validate_rows(
    rows: pd.DataFrame,
    *,
    workers: int = 1,
    max_groups: int | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Valida solo le righe attive, restituisce risultati e numero di gruppi."""
    from scripts.pipeline.run_pipeline import run_merge, run_validate

    if rows.empty:
        return [], 0
    merged = run_merge(rows)
    total_groups = int(merged["dataset_group"].nunique()) if "dataset_group" in merged else 0
    results = run_validate(merged, max_groups=max_groups, workers=workers)
    return [r for r in results if r], total_groups


# ── Runner ───────────────────────────────────────────────────────────────────


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _read_parquet(path: Path) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame()
    return pd.read_parquet(path)


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False, default=str),
        encoding="utf-8",
    )


def _radar_entry(source_id: str) -> dict[str, Any] | None:
    path = REPO_ROOT / "data" / "radar" / "radar_summary.json"
    if not path.exists():
        return None
    payload = json.loads(path.read_text(encoding="utf-8"))
    for entry in payload.get("sources", []):
        if entry.get("id") == source_id:
            return {
                "status": entry.get("status"),
                "http_code": entry.get("http_code"),
                "note": entry.get("note"),
                "ssl_fallback_used": entry.get("ssl_fallback_used", False),
            }
    return None


def _max_last_success(inventory: pd.DataFrame) -> str | None:
    if inventory.empty or "last_successful_fetch" not in inventory.columns:
        return None
    values = [v for v in inventory["last_successful_fetch"].tolist() if isinstance(v, str) and v]
    return max(values) if values else None


def run_source(
    source_id: str,
    *,
    validate: bool = True,
    workers: int = 1,
    max_groups: int | None = None,
    sources_dir: Path | None = None,
) -> dict[str, Any]:
    registry = load_registry()
    if source_id not in registry:
        raise ValueError(f"source_id {source_id!r} non presente nel registry")
    cfg = registry[source_id]
    if cfg.get("source_kind") != "catalog":
        raise ValueError(f"{source_id}: source_kind != catalog")
    if cfg.get("observation_mode") != "catalog-watch":
        raise ValueError(f"{source_id}: observation_mode != catalog-watch")

    out_dir = (sources_dir or SOURCES_DIR) / source_id
    out_dir.mkdir(parents=True, exist_ok=True)

    previous_inventory = _read_parquet(out_dir / "inventory.parquet")
    previous_state = _read_json(out_dir / "state.json")
    captured_at = now_utc_iso()
    timeout = int(inventory_cfg(cfg).get("timeout", 120))

    collect = collect_one(source_id, cfg, captured_at, timeout=timeout)
    last_success_at: str | None = None
    if collect["outcome"] == "ok":
        inventory = prepare_active_rows(collect["rows"], captured_at)
        last_success_at = captured_at
    else:
        inventory = preserve_previous(previous_inventory, source_id, collect["reason"])
        last_success_at = _max_last_success(inventory) or previous_state.get("last_success_at")

    active = inventory[inventory["source_status"] == "active"] if not inventory.empty else inventory
    timings: dict[str, Any] = {"collect_seconds": collect["seconds"]}

    results: list[dict[str, Any]] = []
    groups_total = 0
    if validate and not active.empty:
        started = time.monotonic()
        results, groups_total = validate_rows(active, workers=workers, max_groups=max_groups)
        timings["validate_seconds"] = round(time.monotonic() - started, 1)

    report = build_report(
        source_id=source_id,
        cfg=cfg,
        radar_result=_radar_entry(source_id),
        rows=inventory.to_dict("records") if not inventory.empty else [],
        captured_at=captured_at,
        results=results,
        total_groups=groups_total or None,
        timing=timings,
    )

    inventory.to_parquet(out_dir / "inventory.parquet", index=False)
    if results:
        pd.DataFrame(results).to_parquet(out_dir / "validated.parquet", index=False)
    _write_json(out_dir / "report.json", report)

    state = build_state(
        source_id,
        report,
        outcome=collect["outcome"],
        error=collect["error"],
        stale_reason=collect["reason"],
        last_success_at=last_success_at,
        timings=timings,
    )
    _write_json(out_dir / "state.json", state)
    return state


def build_state(
    source_id: str,
    report: dict[str, Any],
    *,
    outcome: str,
    error: str | None = None,
    stale_reason: str | None = None,
    last_success_at: str | None = None,
    timings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Stato di una fonte derivato dal report: unica forma per runner e batch."""
    inventory = report.get("inventory") or {}
    source_check = report.get("source_check") or {}
    verdict = report.get("operational_verdict") or {}
    validated_groups = int(source_check.get("total_scored") or 0)
    return {
        "source_id": source_id,
        "generated_at": report.get("generated_at"),
        "outcome": outcome,
        "last_attempt_at": report.get("generated_at"),
        "last_success_at": last_success_at or inventory.get("checked_at"),
        "error": error,
        "stale_reason": stale_reason,
        "rows_total": int(inventory.get("total_items") or 0),
        "rows_active": int(inventory.get("active_items") or 0),
        "rows_stale": int(inventory.get("stale_items") or 0),
        "validated": validated_groups > 0,
        "validated_groups": validated_groups,
        "reachable": int(source_check.get("reachable") or 0),
        "verdict": verdict.get("label"),
        "triggers": verdict.get("triggers") or [],
        "freshness_hours": inventory.get("freshness_hours"),
        "delta": inventory.get("delta"),
        "delta_reason": inventory.get("delta_reason"),
        "timings": timings or report.get("timing") or {},
    }
