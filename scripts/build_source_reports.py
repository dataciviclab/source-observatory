#!/usr/bin/env python3
"""
CI script: carica artifact CI e produce source report per ogni fonte.

Legge:
  - sources_registry.yaml
  - radar_summary.json
  - catalog_inventory_latest.parquet
  - catalog_inventory_report.json
  - validated.parquet
  - catalog_signals.json

Produce:
  - data/reports/source_reports/{source_id}.json   (33 file)
  - data/reports/sources_dashboard.json             (index)

Utilizzo:
    python scripts/build_source_reports.py
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from scripts._constants import load_registry, stale_reason_from_exception
from scripts.engine.quarantine import QUARANTINE_REASONS
from scripts.engine.report import build_report
from scripts.licenses import license_breakdown
from scripts.source_run import build_state

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_radar() -> dict[str, dict]:
    """Carica radar_summary.json → {source_id: entry}."""
    path = REPO_ROOT / "data" / "radar" / "radar_summary.json"
    if not path.exists():
        print("⚠️  radar_summary.json non trovato")
        return {}
    data = json.loads(path.read_text())
    return {s["id"]: s for s in data.get("sources", [])}


def _load_inventory_rows() -> dict[str, list[dict]]:
    """Carica inventory parquet → {source_id: [rows]}."""
    path = (
        REPO_ROOT / "data" / "catalog_inventory" / "generated" / "catalog_inventory_latest.parquet"
    )
    if not path.exists():
        print("⚠️  catalog_inventory_latest.parquet non trovato")
        return {}
    import duckdb

    con = duckdb.connect()
    rows = con.execute(f"SELECT * FROM '{path}'").fetchdf().to_dict("records")
    result: dict[str, list[dict]] = {}
    for r in rows:
        sid = r.get("source_id")
        if not sid:
            continue
        if r.get("stale_reason") in QUARANTINE_REASONS:
            continue
        result.setdefault(sid, []).append(r)
    return result


def _load_inventory_licenses() -> dict[str, list[str | None]]:
    """``license_id`` per fonte da **tutto** l'inventory, quarantena inclusa.

    Stessa regola di ``derive_licenses``: la licenza è metadata della fonte, non
    un'osservazione validata, quindi non si filtra sulle righe stale.
    """
    path = (
        REPO_ROOT / "data" / "catalog_inventory" / "generated" / "catalog_inventory_latest.parquet"
    )
    if not path.exists():
        return {}
    import duckdb

    con = duckdb.connect()
    try:
        rows = con.execute(
            f"SELECT source_id, license_id FROM '{path}' WHERE license_id IS NOT NULL"
        ).fetchall()
    finally:
        con.close()
    out: dict[str, list[str | None]] = {}
    for source_id, license_id in rows:
        out.setdefault(str(source_id), []).append(license_id)
    return out


def _load_inventory_report() -> dict:
    """Carica inventoy report → {captured_at, sources: {source_id: info}}."""
    path = REPO_ROOT / "data" / "catalog_inventory" / "generated" / "catalog_inventory_report.json"
    if not path.exists():
        print("⚠️  catalog_inventory_report.json non trovato")
        return {"captured_at": None, "sources": {}}
    data = json.loads(path.read_text())
    return {
        "captured_at": data.get("captured_at"),
        "sources": data.get("sources", {}),
    }


def _load_pipeline_summary() -> dict:
    """Carica summary.json → gruppi totali per fonte (pre-validazione)."""
    path = REPO_ROOT / "data" / "pipeline" / "summary.json"
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def _load_source_check() -> dict[str, list[dict]]:
    """Carica validated.parquet → {source_id: [results]}."""
    # Cerca prima il nuovo validated.parquet, poi fallback al vecchio
    new_path = REPO_ROOT / "data" / "pipeline" / "validated.parquet"
    old_path = (
        REPO_ROOT / "data" / "catalog_inventory" / "generated" / "source_check_results.parquet"
    )

    path = new_path if new_path.exists() else old_path
    if not path.exists():
        print(f"⚠️  Nessun parquet validato trovato (cercato: {new_path})")
        return {}

    label = "validated" if path == new_path else "source_check_results"
    print(f"📊 Caricato {label}.parquet: {path}")
    import duckdb

    con = duckdb.connect()
    rows = con.execute(f"SELECT * FROM '{path}'").fetchdf().to_dict("records")
    result: dict[str, list[dict]] = {}
    for r in rows:
        sid = r.get("source_id")
        if sid:
            result.setdefault(sid, []).append(r)
    return result


def _prune_orphan_reports(reports_dir: Path, registry_keys: set[str]) -> list[str]:
    """Rimuove i report di fonti non più presenti nel registry.

    Senza questa pulizia un report di una fonte rimossa resterebbe in
    ``data/reports/source_reports/`` per sempre, perché il builder scrive
    solo i file delle fonti correnti senza mai cancellare i vecchi.
    """
    removed: list[str] = []
    for path in sorted(reports_dir.glob("*.json")):
        if path.stem in registry_keys:
            continue
        path.unlink()
        removed.append(path.name)
    return removed


def _make_radar_result(entry: dict | None) -> dict | None:
    """Converte entry radar in formato atteso da build_report."""
    if not entry:
        return None
    return {
        "status": entry.get("status"),
        "http_code": entry.get("http_code"),
        "note": entry.get("note"),
        "ssl_fallback_used": entry.get("ssl_fallback_used", False),
    }


def _inventory_outcome(info: dict) -> tuple[str, str | None, str | None]:
    """Esito del collect per una fonte, dalla entry di catalog_inventory_report."""
    status = info.get("status")
    if status == "ok":
        return "ok", None, None
    if status == "empty_result":
        return "empty", None, "empty_result"
    if status in {"error", "timeout"}:
        error = info.get("error") or f"inventory {status}"
        return "error", error, stale_reason_from_exception(Exception(error))
    return "not_run", None, None


def _human_url(url: str) -> str:
    """Riporta un URL a una pagina umana: via endpoint API e query string.

    ``https://host/api/3/action/package_list?limit=1`` → ``https://host``;
    ``https://host/opendata/api/`` → ``https://host``;
    ``https://host/catalogo/?area=X`` → ``https://host``.
    """
    idx = url.find("/api/3/action/")
    if idx != -1:
        return url[:idx]
    parts = urlsplit(url)
    if "/api/" in parts.path or parts.query:
        if parts.scheme and parts.netloc:
            return f"{parts.scheme}://{parts.netloc}"
    return url


def _portal_url(cfg: dict) -> str | None:
    """URL umano della fonte (la pagina che aprirebbe un cittadino).

    ``base_url`` è l'endpoint usato dal collector e non è un link da mostrare:
    per le fonti CKAN è ``.../api/3/action/package_list?limit=1``, per altre è
    un path ``/api/`` o un endpoint con query string. In quei casi si risale
    all'origine del sito: meglio la home di un link che scarica JSON.

    Ordine: ``html_portal.area_pages[0]`` → ``base_url``, normalizzati da
    ``_human_url``.
    """
    pages = (cfg.get("html_portal") or {}).get("area_pages") or []
    if pages:
        return _human_url(str(pages[0]))
    base = cfg.get("base_url")
    if not base:
        return None
    return _human_url(base)


def license_fields(cfg: dict, license_items: list[dict] | None = None) -> dict:
    """Campi licenza della riga dashboard, appiattiti dal blocco del registry.

    Il registry tiene ``license`` come oggetto (id/title/url/attribution); il
    dashboard espone campi piatti così i consumer non devono conoscere la forma
    annidata.

    Stati: ``declared`` (licenza unica nel registry), ``mixed`` (l'inventario
    mostra ≥2 licenze riconosciute e il registry non ne dichiara una), ``unknown``.
    La lista ``licenses`` compare solo per ``mixed``: il registry resta pulito.
    """
    raw = cfg.get("license")
    if isinstance(raw, str):
        raw = {"id": raw}
    block = raw if isinstance(raw, dict) else {}
    license_id = block.get("id") or None

    fields: dict = {
        "license": license_id,
        "license_title": block.get("title"),
        "license_url": block.get("url"),
        "license_attribution": block.get("attribution"),
    }
    if license_id:
        fields["license_status"] = "declared"
        return fields

    items = [i for i in (license_items or []) if i.get("items")]
    if len(items) >= 2:
        fields["license_status"] = "mixed"
        fields["licenses"] = items
        return fields

    fields["license_status"] = "unknown"
    return fields


def _dashboard_row(
    source_id: str,
    cfg: dict,
    report: dict,
    state: dict,
    radar_result: dict | None,
    captured_at: str | None,
    license_items: list[dict] | None = None,
) -> dict:
    """Riga di ``sources_dashboard.json`` per una fonte.

    Stesso stato del runner, niente totali ricalcolati. Espone anche i campi
    identitari che servono alla scheda fonte (``base_url``, ``license``).
    """
    verdict = report.get("operational_verdict", {})
    return {
        "source_id": source_id,
        "name": cfg.get("name"),
        "protocol": cfg.get("protocol"),
        "base_url": cfg.get("base_url"),
        "portal_url": _portal_url(cfg),
        **license_fields(cfg, license_items),
        "radar": (radar_result or {}).get("status"),
        "inventory_items": state["rows_total"],
        "scored_items": state["validated_groups"],
        "reachable": state["reachable"],
        "csv_count": report.get("source_check", {}).get("csv_count", 0),
        "avg_readiness": report.get("source_check", {}).get("avg_readiness"),
        "reachability_pct": report.get("source_check", {}).get("reachability_pct"),
        "coverage_pct": report.get("source_check", {}).get("coverage_pct"),
        "groups_total": report.get("source_check", {}).get("groups_total"),
        "groups_probed": report.get("source_check", {}).get("groups_probed"),
        "coverage_probed_pct": report.get("source_check", {}).get("coverage_probed_pct"),
        "coverage_validatable_pct": report.get("source_check", {}).get("coverage_validatable_pct"),
        "groups_validatable": report.get("source_check", {}).get("groups_validatable"),
        "coverage_status": report.get("source_check", {}).get("coverage_status"),
        "readiness_applicable": report.get("source_check", {}).get("readiness_applicable"),
        "verdict": state["verdict"],
        "verdict_score": verdict.get("score"),
        "last_inventory": report.get("inventory", {}).get("checked_at"),
        "last_inventory_run": captured_at,
        "freshness_hours": state["freshness_hours"],
    }


def build_dashboard(source_summaries: list[dict]) -> dict:
    """Payload di ``sources_dashboard.json``."""
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "report_version": 2,
        "total_sources": len(source_summaries),
        "summary": {
            "by_verdict": dict(Counter(s["verdict"] for s in source_summaries if s["verdict"])),
            "by_protocol": dict(Counter(s["protocol"] for s in source_summaries)),
            "tot_inventory_items": sum(s["inventory_items"] for s in source_summaries),
            "tot_scored_items": sum(s["scored_items"] for s in source_summaries),
            "tot_reachable": sum(s["reachable"] for s in source_summaries),
            "tot_csv_count": sum(s["csv_count"] for s in source_summaries),
        },
        "sources": source_summaries,
    }


def main() -> int:
    t_start = datetime.now()

    # 1. Carica artifact
    reg = load_registry()
    radar_map = _load_radar()
    inventory_rows = _load_inventory_rows()
    inventory_licenses = _load_inventory_licenses()
    inventory_report = _load_inventory_report()
    sc_results = _load_source_check()
    pipeline_summary = _load_pipeline_summary()
    groups_by_source = {
        sid: int(stats.get("groups_total") or stats.get("total") or 0)
        for sid, stats in (pipeline_summary.get("by_source") or {}).items()
    }

    global_captured_at = inventory_report.get("captured_at")

    # 2. Directory output
    reports_dir = REPO_ROOT / "data" / "reports" / "source_reports"
    reports_dir.mkdir(parents=True, exist_ok=True)

    # 3. Genera report per ogni fonte
    source_summaries: list[dict] = []
    ok = 0
    skip = 0

    for source_id, cfg in sorted(reg.items()):
        # Radar
        radar_result = _make_radar_result(radar_map.get(source_id))

        # Inventory rows
        rows = inventory_rows.get(source_id, [])

        # captured_at: dal report se disponibile, altrimenti dalla riga inventory
        captured_at = global_captured_at
        if not captured_at and rows:
            captured_at = rows[0].get("captured_at")

        # Source-check results
        results = sc_results.get(source_id, [])

        # Build report
        try:
            report = build_report(
                source_id=source_id,
                cfg=cfg,
                radar_result=radar_result,
                rows=rows,
                captured_at=captured_at,
                results=results,
                total_groups=groups_by_source.get(source_id),
            )
        except Exception as e:
            print(f"  ❌ {source_id}: build_report fallito — {e}")
            skip += 1
            continue

        # Salva (default=str gestisce Timestamp/datetime da pandas)
        (reports_dir / f"{source_id}.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False, default=str)
        )
        ok += 1

        # Riga per dashboard: stesso stato del runner, niente totali ricalcolati.
        inventory_info = (inventory_report.get("sources") or {}).get(source_id) or {}
        outcome, error, stale_reason = _inventory_outcome(inventory_info)
        state = build_state(
            source_id,
            report,
            outcome=outcome,
            error=error,
            stale_reason=stale_reason,
            last_success_at=report.get("inventory", {}).get("checked_at"),
            timings=report.get("timing") or {},
        )
        source_summaries.append(
            _dashboard_row(
                source_id,
                cfg,
                report,
                state,
                radar_result,
                captured_at,
                license_breakdown(inventory_licenses.get(source_id, [])),
            )
        )

    # 3b. Pulizia report orfani (fonti rimosse dal registry)
    pruned = _prune_orphan_reports(reports_dir, set(reg.keys()))
    if pruned:
        print(f"🧹 Rimossi {len(pruned)} report orfani: {', '.join(pruned)}")

    # 4. Dashboard index
    dashboard = build_dashboard(source_summaries)

    dashboard_path = REPO_ROOT / "data" / "reports" / "sources_dashboard.json"
    dashboard_path.write_text(json.dumps(dashboard, indent=2, ensure_ascii=False, default=str))

    # 5. Catalog signals (per agent-context-builder)
    _write_catalog_signals(source_summaries, captured_at)

    elapsed = (datetime.now() - t_start).total_seconds()
    print(f"\n✅ Report: {ok} generati, {skip} falliti  ({elapsed:.1f}s)")
    print(f"   Report:    {reports_dir}/")
    print(f"   Dashboard: {dashboard_path}")
    return 0 if skip == 0 else 1


SIGNAL_BY_VERDICT: dict[str, tuple[str, str, str]] = {
    "DOWN": ("missing_data", "regressione", "investigate downtime"),
    "UNREACHABLE": ("missing_data", "regressione", "verify used items"),
    "STALE": ("missing_data", "regressione", "refresh inventory"),
    "NO_DATA": ("missing_data", "regressione", "run inventory/validate"),
    "INVENTORY_CHANGED": ("inventory change", "inventory change", "review inventory changes"),
    # Qui signal_type e result divergono di proposito: il tipo dice "serve un
    # follow-up", il result dice che la misura è incompleta (policy 4.4).
    "PARTIALLY_SCOPED": ("follow-up candidate", "missing_data", "complete source-check"),
    "CATALOG_ONLY": ("no signal", "stabile", "nessuna"),
    "NOT_PROBEABLE": ("no signal", "stabile", "nessuna"),
    "HEALTH_ONLY": ("no signal", "stabile", "nessuna"),
    "STABLE": ("no signal", "stabile", "nessuna"),
}


def _signal_for_verdict(source_id: str, verdict: str | None) -> tuple[str, str, str]:
    """Mappa il verdict operativo sul segnale legacy di ACB.

    Un verdict nuovo non mappato è un cambio di contratto: fallisce invece di
    produrre zero alert in silenzio.
    """
    if verdict not in SIGNAL_BY_VERDICT:
        raise ValueError(f"{source_id}: verdict {verdict!r} senza mapping segnale")
    return SIGNAL_BY_VERDICT[verdict]


def build_catalog_signals(
    source_summaries: list[dict],
    captured_at: str | None = None,
) -> dict:
    """Costruisce il payload legacy di catalog_signals (senza I/O).

    ``captured_at`` è il timestamp del run (run-level): la freschezza della
    singola fonte resta in ``inventory.checked_at`` del source report.
    """
    signals = []
    for s in source_summaries:
        signal_type, result, action = _signal_for_verdict(s["source_id"], s.get("verdict"))
        items = int(s.get("inventory_items") or 0)
        scored = int(s.get("scored_items") or 0)
        reachable = int(s.get("reachable") or 0)
        detail = [f"verdict={s.get('verdict')}"]
        if items:
            detail.append(f"items={items}")
        if scored:
            detail.append(f"probed={scored}")
            detail.append(f"reachable={round(reachable / scored * 100, 1)}%")
        if s.get("avg_readiness"):
            detail.append(f"readiness={s['avg_readiness']}")

        signals.append(
            {
                "source": s["source_id"],
                "protocol": s.get("protocol", ""),
                "signal_type": signal_type,
                "result": result,
                "detail": "; ".join(detail),
                "metric_value": scored,
                "suggested_action": action,
            }
        )

    return {
        "captured_at": captured_at or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "sources_checked": len(signals),
        "signals": signals,
    }


def _write_catalog_signals(source_summaries: list[dict], captured_at: str | None) -> None:
    """Genera catalog_signals.json per agent-context-builder (formato legacy).

    Il payload viene validato contro lo schema prima della scrittura: un
    segnale invalido non deve arrivare ad ACB.
    """
    import jsonschema

    catalog_signals = build_catalog_signals(source_summaries, captured_at)
    schema_path = REPO_ROOT / "schemas" / "catalog_signals.schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    jsonschema.validate(instance=catalog_signals, schema=schema)

    signals_path = REPO_ROOT / "data" / "catalog" / "catalog_signals.json"
    signals_path.parent.mkdir(parents=True, exist_ok=True)
    signals_path.write_text(json.dumps(catalog_signals, indent=2, ensure_ascii=False, default=str))


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
