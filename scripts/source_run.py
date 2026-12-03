"""E2E di una singola fonte: collect → preserve → validate → report → state.

Non tocca gli artifact del batch (`data/catalog_inventory/generated/`,
`data/pipeline/`, `data/reports/`): scrive tutto sotto
``data/sources/<source_id>/``. Serve a diagnosticare una fonte senza
dipendere dal run di tutte le altre e a introdurre lo stato per fonte.

Uso:
    python scripts/source_run.py --source-id adm_opendata
    python scripts/source_run.py --source-id opencoesione --no-validate
    python scripts/source_run.py --source-id anac --json

Artifact prodotti:

    data/sources/<id>/inventory.parquet   righe attive o preservate stale
    data/sources/<id>/validated.parquet   solo se la validate è stata eseguita
    data/sources/<id>/report.json         source report (engine.report)
    data/sources/<id>/state.json          stato della fonte
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

import pandas as pd

from scripts._constants import load_registry, stale_reason_from_exception
from scripts.collectors.base import inventory_cfg, now_utc_iso
from scripts.engine.report import build_report

REPO_ROOT = Path(__file__).resolve().parents[1]
SOURCES_DIR = REPO_ROOT / "data" / "sources"

_MISSING = {"not_catalog_watch", "unscoped_fallback"}


# ── Stato e righe ────────────────────────────────────────────────────────────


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


def collect_one(
    source_id: str,
    cfg: dict[str, Any],
    captured_at: str,
    *,
    timeout: int | None = None,
) -> dict[str, Any]:
    """Esegue il collector di una fonte e classifica l'esito.

    ``timeout`` è il limite per fonte (``inventory.timeout`` nel registry).
    Il collector gira in un thread daemon: se scade, il runner torna subito
    con ``outcome=timeout`` senza restare appeso alla richiesta HTTP.
    """
    import threading

    from scripts.collectors import dispatch

    started = time.monotonic()
    box: dict[str, Any] = {}

    def _call() -> None:
        try:
            box["result"] = dispatch(source_id, cfg, captured_at)
        except Exception as exc:
            box["error"] = exc

    thread = threading.Thread(target=_call, daemon=True)
    thread.start()
    thread.join(timeout)
    seconds = round(time.monotonic() - started, 1)

    if thread.is_alive():
        return {
            "outcome": "timeout",
            "rows": [],
            "error": f"Source {source_id} timed out after {timeout}s",
            "reason": "timeout",
            "seconds": seconds,
        }
    if "error" in box:
        exc = box["error"]
        return {
            "outcome": "error",
            "rows": [],
            "error": f"{type(exc).__name__}: {exc}",
            "reason": stale_reason_from_exception(exc),
            "seconds": seconds,
        }

    result = box.get("result")
    rows = list(result.rows or []) if result is not None else []
    user_agent = cfg.get("user_agent")
    max_concurrency = (cfg.get("source_check") or {}).get("max_concurrency")
    if max_concurrency is None:
        max_concurrency = inventory_cfg(cfg).get("max_concurrency")
    for row in rows:
        row.setdefault("protocol", cfg.get("protocol"))
        if isinstance(user_agent, str) and user_agent:
            row["user_agent"] = user_agent
        if isinstance(max_concurrency, int) and max_concurrency > 0:
            row["max_concurrency"] = max_concurrency

    if not rows:
        return {
            "outcome": "empty",
            "rows": [],
            "error": None,
            "reason": "empty_result",
            "seconds": seconds,
        }
    return {"outcome": "ok", "rows": rows, "error": None, "reason": None, "seconds": seconds}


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


# ── Esecuzione ───────────────────────────────────────────────────────────────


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

    rows_active = int((inventory["source_status"] == "active").sum()) if not inventory.empty else 0
    rows_stale = int((inventory["source_status"] == "stale").sum()) if not inventory.empty else 0
    state = {
        "source_id": source_id,
        "generated_at": captured_at,
        "outcome": collect["outcome"],
        "last_attempt_at": captured_at,
        "last_success_at": last_success_at,
        "error": collect["error"],
        "stale_reason": collect["reason"],
        "rows_total": int(len(inventory)),
        "rows_active": rows_active,
        "rows_stale": rows_stale,
        "validated": bool(results),
        "validated_groups": len(results),
        "reachable": sum(1 for r in results if r.get("reachable") is True),
        "generated": report["generated_at"],
        "verdict": report["operational_verdict"]["label"],
        "triggers": report["operational_verdict"]["triggers"],
        "freshness_hours": report["inventory"].get("freshness_hours"),
        "delta": report["inventory"].get("delta"),
        "delta_reason": report["inventory"].get("delta_reason"),
        "timings": timings,
    }
    _write_json(out_dir / "state.json", state)
    return state


def _max_last_success(inventory: pd.DataFrame) -> str | None:
    if inventory.empty or "last_successful_fetch" not in inventory.columns:
        return None
    values = [v for v in inventory["last_successful_fetch"].tolist() if isinstance(v, str) and v]
    return max(values) if values else None


# ── CLI ──────────────────────────────────────────────────────────────────────


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="E2E di una singola fonte SO.")
    parser.add_argument("--source-id", required=True, help="source_id del registry")
    parser.add_argument("--no-validate", action="store_true", help="Salta la validate item-level")
    parser.add_argument("--workers", type=int, default=1, help="Worker per la validate (default 1)")
    parser.add_argument("--max-groups", type=int, default=None, help="Limita i gruppi validati")
    parser.add_argument("--json", action="store_true", help="Stampa solo lo state JSON")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    state = run_source(
        args.source_id,
        validate=not args.no_validate,
        workers=args.workers,
        max_groups=args.max_groups,
    )
    if args.json:
        print(json.dumps(state, indent=2, ensure_ascii=False, default=str))
        return 0
    print(f"\n{state['source_id']}: {state['outcome']} → {state['verdict']}")
    print(
        f"  righe: {state['rows_total']} (active {state['rows_active']}, stale {state['rows_stale']})"
    )
    print(
        f"  validate: {'sì' if state['validated'] else 'no'} · gruppi {state['validated_groups']}"
    )
    print(f"  ultimo successo: {state['last_success_at']}")
    if state["error"]:
        print(f"  errore: {state['error']}")
    print(f"  artifact: data/sources/{state['source_id']}/")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
