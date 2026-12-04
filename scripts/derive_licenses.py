"""Deriva la licenza a livello di fonte dall'inventory e la scrive nel registry.

Legge ``catalog_inventory_latest.parquet`` (dove i cataloghi CKAN dichiarano
``license_id``/``license_title`` per item), normalizza con
:func:`scripts.licenses.source_license` e scrive un blocco ``license`` nella
fonte **solo** quando tutti gli item concordano.

Default: dry-run. ``--write`` modifica ``sources_registry.yaml`` preservando
commenti e ordine (ruamel round-trip).
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

import duckdb

REPO_ROOT = Path(__file__).resolve().parent.parent

REGISTRY_PATH = REPO_ROOT / "data" / "radar" / "sources_registry.yaml"
INVENTORY_PATH = (
    REPO_ROOT / "data" / "catalog_inventory" / "generated" / "catalog_inventory_latest.parquet"
)


def license_values_by_source(parquet: Path) -> dict[str, list[str | None]]:
    """Valori ``license_id`` per fonte, da tutto l'inventory (anche in quarantena).

    La licenza è metadata dichiarata dalla fonte, non un'osservazione validata:
    un item in quarantena resta una prova di ciò che il portale dichiara. Il
    sottoinsieme validato serve a readiness e freshness, non qui.
    """
    con = duckdb.connect()
    try:
        rows = con.execute(
            f"""
            select source_id, license_id
            from read_parquet('{parquet}')
            where license_id is not null
            """
        ).fetchall()
    finally:
        con.close()
    out: dict[str, list[str | None]] = {}
    for source_id, license_id in rows:
        out.setdefault(str(source_id), []).append(license_id)
    return out


def derive(
    registry: dict, values: dict[str, list[str | None]]
) -> tuple[dict[str, dict], dict[str, str]]:
    """Calcola le licenze dichiarabili e i motivi per le altre fonti."""
    from scripts.licenses import source_license

    declared: dict[str, dict] = {}
    reasons: dict[str, str] = {}
    for source_id in sorted(registry):
        items = values.get(source_id)
        if not items:
            reasons[source_id] = "no_license_data"
            continue
        license_obj, reason = source_license(items)
        reasons[source_id] = reason
        if license_obj is not None:
            declared[source_id] = license_obj.as_dict()
    return declared, reasons


_BLOCK_TEMPLATE = """  license:
    id: {id}
    title: {title}
    url: {url}
"""


def render_license_block(block: dict) -> str:
    """Blocco YAML con indentazione del registry, senza toccare il resto."""
    return _BLOCK_TEMPLATE.format(id=block["id"], title=block["title"], url=block["url"])


def apply_to_registry_text(text: str, declared: dict[str, dict]) -> tuple[str, int]:
    """Inserisce il blocco ``license`` dentro ogni fonte, testo inalterato altrove.

    Il blocco va dopo ``base_url`` (identità della fonte). Se la fonte ha già
    un blocco ``license`` viene sostituito. Zero reformatting: il diff è solo
    quello delle righe aggiunte.
    """
    import re

    changed = 0
    for source_id, block in sorted(declared.items()):
        anchor = re.search(rf"^{re.escape(source_id)}:\n", text, re.MULTILINE)
        if anchor is None:
            continue
        start = anchor.end()
        nxt = re.search(r"^[a-z0-9_]+:\n", text[start:], re.MULTILINE)
        end = start + nxt.start() if nxt else len(text)
        section = text[start:end]

        new_block = render_license_block(block)
        existing = re.search(r"^  license:\n(?:    .*\n)*", section, re.MULTILINE)
        if existing:
            if existing.group(0) == new_block:
                continue
            section = section[: existing.start()] + new_block + section[existing.end() :]
        else:
            base = re.search(r"^  base_url:.*\n", section, re.MULTILINE)
            if base is None:
                continue
            section = section[: base.end()] + new_block + section[base.end() :]
        text = text[:start] + section + text[end:]
        changed += 1
    return text, changed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Deriva le licenze delle fonti dall'inventory.")
    parser.add_argument(
        "--write", action="store_true", help="Scrive il registry (default dry-run)."
    )
    parser.add_argument("--registry", type=Path, default=REGISTRY_PATH)
    parser.add_argument("--inventory", type=Path, default=INVENTORY_PATH)
    args = parser.parse_args(argv)

    if not args.inventory.exists():
        print(f"ERROR: inventory non trovato: {args.inventory}", file=sys.stderr)
        return 1

    from ruamel.yaml import YAML

    yaml = YAML()
    yaml.preserve_quotes = True
    yaml.width = 4096
    yaml.indent(mapping=2, sequence=4, offset=2)
    with args.registry.open(encoding="utf-8") as fh:
        registry = yaml.load(fh)

    values = license_values_by_source(args.inventory)
    declared, reasons = derive(registry, values)

    counts = Counter(reasons.values())
    print(f"Fonti con dati di licenza: {len(values)} — esiti: {dict(counts)}")
    for source_id, block in sorted(declared.items()):
        print(f"  DECLARE {source_id:27} {block['id']}")
    for source_id, reason in sorted(reasons.items()):
        if reason in {"mixed", "undetermined"}:
            sample = Counter(
                " ".join(str(v).split())[:40]
                for v in values.get(source_id, [])
                if v and str(v).strip()
            )
            print(f"  {reason.upper():9} {source_id:27} {dict(sample.most_common(3))}")

    raw = args.registry.read_text(encoding="utf-8")
    new_text, changed = apply_to_registry_text(raw, declared)
    if not args.write:
        print(f"\nDry-run: {changed} fonte/i da aggiornare (nessuna scrittura).")
        return 0

    if changed:
        args.registry.write_text(new_text, encoding="utf-8")
        print(f"\n{changed} fonte/i aggiornate in {args.registry.name}")
    else:
        print("\nNessuna modifica.")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
