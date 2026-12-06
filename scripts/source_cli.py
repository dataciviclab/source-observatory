"""CLI del Source Observatory — probe, inventory, report, stato e query artifact.

Interfaccia canonica per umani e agenti (il server MCP è deprecato):

  so-source probe <id>       Probe HTTP di una fonte → GREEN/YELLOW/RED
  so-source inventory <id>   Inventario live della fonte → conteggi, formati
  so-source report <id>      Source report completo (legge dal catalog per-repo
                             o dal registry centrale)
  so-source status           Riepilogo: fonti, radar, verdict
  so-source search [query]   Cerca nell'inventory pubblicato (full-text,
                             --keyword, o lista item con --source-id)
  so-source find-url <url>   Cerca un URL in validated + inventory
  so-source scout <url>      Probe + protocollo + conteggio di un URL non registrato
                             (nessun artifact: serve a decidere se registrarlo)
  so-source check            Query validated.parquet o stato build inventory
                             (--include-diff per lo stato per fonte)
  so-source dashboard        KPI di tutte le fonti (sources_dashboard.json)

Le fonti si risolvono da:
  1. [tool.observatory] del pyproject nel CWD (o --repo-root)
  2. sources_registry.yaml centrale (fallback)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

# ── Risoluzione fonte ─────────────────────────────────────────────────────────


def _load_from_pyproject(repo_root: Path) -> dict[str, Any] | None:
    """Prova a caricare la config da [tool.observatory] del pyproject locale."""
    try:
        from scripts.catalog.config import load_observatory_config

        return load_observatory_config(repo_root)
    except Exception:
        return None


def _load_from_registry(source_id: str) -> dict[str, Any] | None:
    """Fallback: carica dal sources_registry.yaml centrale."""
    try:
        from scripts._constants import load_registry

        reg = load_registry()
        entry = reg.get(source_id)
        if entry:
            return {**entry, "source_id": source_id}
    except Exception:
        pass
    return None


def _resolve_source(source_id: str, repo_root: Path | None) -> dict[str, Any] | None:
    if repo_root:
        cfg = _load_from_pyproject(repo_root)
        if cfg and cfg.get("source_id") == source_id:
            return cfg
    # Cerca nel CWD
    cfg = _load_from_pyproject(Path.cwd())
    if cfg and cfg.get("source_id") == source_id:
        return cfg
    return _load_from_registry(source_id)


# ── so-probe ─────────────────────────────────────────────────────────────────


def cmd_probe(args: argparse.Namespace) -> int:
    cfg = _resolve_source(args.source_id, args.repo_root)
    if not cfg:
        print(
            f"❌ Fonte '{args.source_id}' non trovata (pyproject locale né registry centrale)",
            file=sys.stderr,
        )
        return 2

    from scripts.engine.probe import probe_url

    url = cfg["base_url"]
    print(f"🔭 probing {args.source_id}: {url}")
    result = probe_url(url, user_agent=cfg.get("user_agent"), probe=cfg.get("probe"))
    print(f"  status:   {result.status}")
    print(f"  http:     {result.http_code}")
    if result.note:
        print(f"  note:     {result.note}")
    if result.ssl_fallback_used:
        print("  ssl:      fallback used")
    if result.final_url and result.final_url != url:
        print(f"  redirect: {result.final_url}")

    return 0 if result.status == "GREEN" else 1


# ── so-inventory ─────────────────────────────────────────────────────────────


def cmd_inventory(args: argparse.Namespace) -> int:
    cfg = _resolve_source(args.source_id, args.repo_root)
    if not cfg:
        print(f"❌ Fonte '{args.source_id}' non trovata", file=sys.stderr)
        return 2

    from datetime import datetime, timezone

    from scripts.collectors.base import inventory_cfg
    from scripts.engine.source_collect import collect_one

    captured_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    timeout = int(inventory_cfg(cfg).get("timeout", 120))
    print(f"📦 inventory {args.source_id} ({cfg['protocol']})...")
    collect = collect_one(args.source_id, cfg, captured_at, timeout=timeout)
    rows = collect["rows"]

    if collect["outcome"] != "ok":
        print(f"  esito:  {collect['outcome']} ({collect['reason']})")
        if collect["error"]:
            print(f"  errore: {collect['error']}")
        return 1 if collect["outcome"] in {"error", "timeout"} else 0

    # Riepilogo
    formats: dict[str, int] = {}
    for r in rows:
        fmt = r.get("format") or "?"
        formats[fmt] = formats.get(fmt, 0) + 1

    print(f"  items:  {len(rows)}")
    print(f"  formati: {dict(sorted(formats.items(), key=lambda x: -x[1]))}")

    if args.json:
        print(
            json.dumps(
                rows[: args.limit] if args.limit else rows,
                indent=2,
                ensure_ascii=False,
                default=str,
            )
        )
    elif args.limit:
        print(f"\n  primi {args.limit} item:")
        for r in rows[: args.limit]:
            print(f"    {r.get('format', '?'):<8} {str(r.get('title') or r.get('item_name'))[:60]}")

    return 0


# ── so-report ────────────────────────────────────────────────────────────────


def cmd_report(args: argparse.Namespace) -> int:
    # 1) Prova il catalog per-repo
    for root in [args.repo_root, Path.cwd()]:
        if root is None:
            continue
        catalog_path = root / "registry" / "catalog.json"
        if catalog_path.exists():
            catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
            if catalog.get("source_id") == args.source_id:
                print(json.dumps(catalog, indent=2, ensure_ascii=False))
                return 0

    # 2) Fallback: report centrale
    reports_dir = Path(__file__).resolve().parents[1] / "data" / "reports" / "source_reports"
    central = reports_dir / f"{args.source_id}.json"
    if central.exists():
        print(central.read_text(encoding="utf-8"))
        return 0

    print(
        f"❌ Nessun report per '{args.source_id}' (né catalog per-repo né centrale)",
        file=sys.stderr,
    )
    return 2


# ── so-run ───────────────────────────────────────────────────────────────────


def cmd_run(args: argparse.Namespace) -> int:
    """E2E di una fonte: collect → validate → report → state."""
    from scripts.source_run import run_source

    try:
        state = run_source(
            args.source_id,
            validate=not args.no_validate,
            workers=args.workers,
            max_groups=args.max_groups,
        )
    except ValueError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(state, indent=2, ensure_ascii=False, default=str))
        return 0

    print(f"\n{state['source_id']}: {state['outcome']} → {state['verdict']}")
    print(
        f"  righe: {state['rows_total']} "
        f"(active {state['rows_active']}, stale {state['rows_stale']})"
    )
    print(
        f"  validate: {'sì' if state['validated'] else 'no'} · gruppi {state['validated_groups']}"
    )
    print(f"  ultimo successo: {state['last_success_at']}")
    if state["error"]:
        print(f"  errore: {state['error']}")
    print(f"  artifact: data/sources/{state['source_id']}/")
    return 0


# ── so-status ────────────────────────────────────────────────────────────────


def cmd_status(args: argparse.Namespace) -> int:
    # Radar centrale
    from scripts._constants import RADAR_SUMMARY_PATH

    if RADAR_SUMMARY_PATH.exists():
        radar = json.loads(RADAR_SUMMARY_PATH.read_text(encoding="utf-8"))
        sources = radar.get("sources", [])
        by_status: dict[str, int] = {}
        for s in sources:
            st = s.get("status", "?")
            by_status[st] = by_status.get(st, 0) + 1
        print(f"🔭 Radar centrale: {len(sources)} fonti — {dict(sorted(by_status.items()))}")
        red = [s["id"] for s in sources if s.get("status") == "RED"]
        if red:
            print(f"  🔴 RED: {', '.join(red)}")
    else:
        print("🔭 Radar centrale: non disponibile (radar_summary.json assente)")

    # Catalog per-repo nel CWD
    catalog_path = Path.cwd() / "registry" / "catalog.json"
    if catalog_path.exists():
        c = json.loads(catalog_path.read_text(encoding="utf-8"))
        h = c.get("health", {})
        v = c.get("operational_verdict", {})
        sc = c.get("source_check", {})
        print(f"\n📦 Catalog locale: {c.get('source_id')}")
        print(f"  radar:     {h.get('radar_status')} (streak {h.get('streak')})")
        print(f"  inventario: {c.get('inventory', {}).get('total_items')} item")
        print(f"  validate:  {sc.get('reachable')}/{sc.get('total_scored')} reachable")
        print(f"  verdict:   {v.get('label')} {v.get('triggers', [])}")
        probes = c.get("pattern_probes", [])
        if probes:
            avail = sum(1 for p in probes if p.get("available"))
            print(f"  probes:    {avail}/{len(probes)} available")

    return 0


# ── so-search ────────────────────────────────────────────────────────────────


def cmd_search(args: argparse.Namespace) -> int:
    from scripts.inventory_query import inventory_search

    result = inventory_search(
        query=args.query,
        source_id=args.source_id,
        protocol=args.protocol,
        keyword=args.keyword,
        limit=args.limit,
        offset=args.offset,
    )
    if result.get("error"):
        print(f"❌ {result.get('message') or result['error']}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False, default=str))
        return 0

    if "sources" in result:
        print(
            f"🔎 '{result['keyword']}': {result['returned']} fonti "
            f"(inventory: {result['total_items_in_inventory']} item)"
        )
        for row in result["sources"]:
            print(
                f"  {row['source_id']:<28} {row['protocol']:<8} "
                f"{row['item_count']:>6} item  {row['organizations'] or ''}"
            )
        return 0

    label_query = (result.get("filters") or {}).get("query") or args.source_id
    print(
        f"🔎 '{label_query}': {result['returned']} risultati"
        f"{' (altri disponibili)' if result.get('has_more') else ''}"
    )
    for row in result.get("results", []):
        label = row.get("title") or row.get("item_name") or row.get("item_id") or ""
        print(f"  {row.get('source_id', '?'):<28} {str(label)[:70]}")
    return 0


# ── so-find-url ──────────────────────────────────────────────────────────────


def cmd_find_url(args: argparse.Namespace) -> int:
    from scripts.find_url import find_by_url

    result = find_by_url(args.url)
    if result.get("error"):
        print(f"❌ {result.get('message') or result['error']}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False, default=str))
        return 0

    print(f"🔗 {result['query_url']}")
    print(f"  validated: {len(result.get('validated_groups', []))} gruppi")
    for row in result.get("validated_groups", [])[:5]:
        label = row.get("url") or row.get("source_id") or ""
        print(f"    {str(label)[:80]}")
    print(f"  inventory: {len(result.get('catalog_inventory', []))} item")
    for row in result.get("catalog_inventory", [])[:5]:
        label = row.get("title") or row.get("item_name") or row.get("item_id") or ""
        print(f"    {str(label)[:80]}")
    for key in ("validated_error", "catalog_inventory_error"):
        if result.get(key):
            print(f"  {key}: {result[key]}", file=sys.stderr)
    return 0


# ── so-scout ─────────────────────────────────────────────────────────────────


def cmd_scout(args: argparse.Namespace) -> int:
    from scripts.scout import format_result_text, scout_url, to_json

    try:
        result = scout_url(args.url, timeout=args.timeout)
    except ValueError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(to_json(result))
    else:
        print(format_result_text(result))
    return 0 if result.status != "RED" else 1


# ── so-check ─────────────────────────────────────────────────────────────────


def cmd_check(args: argparse.Namespace) -> int:
    from scripts.source_check_query import inventory_diff, inventory_status, query_inventory

    if args.include_diff:
        result: dict[str, Any] = inventory_status(args.source_id)
        if args.source_id and "error" not in result:
            result["diff"] = inventory_diff(args.source_id)
    else:
        result = query_inventory(
            source_id=args.source_id,
            min_score=args.min_score,
            limit=args.limit,
            has_results=args.has_results,
            grouped=args.grouped,
        )
    if result.get("error"):
        print(f"❌ {result['error']}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False, default=str))
        return 0

    rows = result.get("results", [])
    if rows:
        print(f"✅ validated: {len(rows)} risultati")
        for row in rows:
            label = row.get("dataset_group") or row.get("item_id") or row.get("source_id") or ""
            score = row.get("best_score", row.get("readiness_score", "?"))
            print(f"  {str(row.get('source_id', '?')):<24} score={str(score):<4} {str(label)[:60]}")
        return 0

    sources = result.get("sources", [])
    print(f"📋 inventory report: {len(sources)} fonti (captured {result.get('captured_at', '?')})")
    for row in sources:
        print(
            f"  {row.get('source_id', '?'):<24} "
            f"status={str(row.get('status', '?')):<12} rows={row.get('rows', 0)}"
        )
    return 0


# ── so-dashboard ─────────────────────────────────────────────────────────────


def cmd_dashboard(args: argparse.Namespace) -> int:
    from scripts.source_report import dashboard

    result = dashboard()
    if result.get("error"):
        print(f"❌ {result['error']}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False, default=str))
        return 0

    print(
        f"📊 dashboard: {result.get('total_sources', '?')} fonti "
        f"(generated {result.get('generated_at', '?')})"
    )
    summary = result.get("summary") or {}
    if summary:
        print(f"  summary: {json.dumps(summary, ensure_ascii=False)}")
    for row in result.get("sources", []):
        print(
            f"  {str(row.get('source_id', '?')):<28} "
            f"radar={str(row.get('radar')):<8} "
            f"inventory={row.get('inventory_items', 0):<6} "
            f"verdict={row.get('verdict', '?')}"
        )
    return 0


# ── CLI ──────────────────────────────────────────────────────────────────────


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="so-source",
        description=(
            "Comandi del Source Observatory: probe, inventory, report, run, status "
            "e query artifact (search, find-url, check, dashboard)."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_probe = sub.add_parser("probe", help="Probe HTTP di una fonte")
    p_probe.add_argument("source_id")
    p_probe.add_argument("--repo-root", type=Path, default=None)
    p_probe.set_defaults(func=cmd_probe)

    p_inv = sub.add_parser("inventory", help="Inventario della fonte")
    p_inv.add_argument("source_id")
    p_inv.add_argument("--repo-root", type=Path, default=None)
    p_inv.add_argument("--json", action="store_true", help="Output JSON")
    p_inv.add_argument("--limit", type=int, default=10, help="Righe in output (default 10)")
    p_inv.set_defaults(func=cmd_inventory)

    p_rep = sub.add_parser("report", help="Source report completo")
    p_rep.add_argument("source_id")
    p_rep.add_argument("--repo-root", type=Path, default=None)
    p_rep.set_defaults(func=cmd_report)

    p_run = sub.add_parser("run", help="E2E: collect → validate → report → state")
    p_run.add_argument("source_id")
    p_run.add_argument("--no-validate", action="store_true", help="Salta la validate item-level")
    p_run.add_argument("--workers", type=int, default=1, help="Worker per la validate (default 1)")
    p_run.add_argument("--max-groups", type=int, default=None, help="Limita i gruppi validati")
    p_run.add_argument("--json", action="store_true", help="Stampa solo lo state JSON")
    p_run.set_defaults(func=cmd_run)

    p_status = sub.add_parser("status", help="Riepilogo stato")
    p_status.set_defaults(func=cmd_status)

    p_search = sub.add_parser(
        "search", help="Cerca nell'inventory pubblicato (full-text, keyword o fonte)"
    )
    p_search.add_argument("query", nargs="?", default=None, help="Testo da cercare")
    p_search.add_argument("--source-id", default=None)
    p_search.add_argument("--protocol", default=None)
    p_search.add_argument("--keyword", default=None, help="Raggruppa per fonte (recommend)")
    p_search.add_argument("--limit", type=int, default=25)
    p_search.add_argument("--offset", type=int, default=0)
    p_search.add_argument("--json", action="store_true", help="Output JSON")
    p_search.set_defaults(func=cmd_search)

    p_find_url = sub.add_parser("find-url", help="Cerca un URL in validated + inventory")
    p_find_url.add_argument("url")
    p_find_url.add_argument("--json", action="store_true", help="Output JSON")
    p_find_url.set_defaults(func=cmd_find_url)

    p_scout = sub.add_parser(
        "scout",
        help="Scout di un URL non registrato: probe, protocollo, conteggio",
    )
    p_scout.add_argument("url", help="URL del portale, catalogo o file da sondare")
    p_scout.add_argument(
        "--timeout",
        type=int,
        default=60,
        help="Timeout per probe e collector (default 60; SDMX ha timeout dedicato)",
    )
    p_scout.add_argument("--json", action="store_true", help="Output JSON")
    p_scout.set_defaults(func=cmd_scout)

    p_check = sub.add_parser("check", help="Query validated.parquet o stato build inventory")
    p_check.add_argument("--source-id", default=None)
    p_check.add_argument("--min-score", type=int, default=None)
    p_check.add_argument("--limit", type=int, default=50)
    p_check.add_argument("--grouped", action="store_true")
    p_check.add_argument("--include-diff", action="store_true")
    p_check.add_argument("--has-results", dest="has_results", action="store_true", default=None)
    p_check.add_argument("--no-has-results", dest="has_results", action="store_false")
    p_check.add_argument("--json", action="store_true", help="Output JSON")
    p_check.set_defaults(func=cmd_check)

    p_dashboard = sub.add_parser("dashboard", help="KPI di tutte le fonti")
    p_dashboard.add_argument("--json", action="store_true", help="Output JSON")
    p_dashboard.set_defaults(func=cmd_dashboard)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
