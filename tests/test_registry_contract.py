"""Contratto del registry fonti e dei campi licenza nel dashboard."""

from __future__ import annotations

import json

import jsonschema
import pytest
import yaml

from scripts.build_source_reports import (
    REPO_ROOT,
    _dashboard_row,
    _portal_url,
    build_dashboard,
    license_fields,
)

pytestmark = pytest.mark.contract

REGISTRY = REPO_ROOT / "data" / "radar" / "sources_registry.yaml"
SCHEMA = REPO_ROOT / "schemas" / "sources_registry.schema.json"


def _registry() -> dict:
    return yaml.safe_load(REGISTRY.read_text(encoding="utf-8"))


def _row(source_id: str, cfg: dict, license_items: list[dict] | None = None) -> dict:
    return _dashboard_row(
        source_id,
        cfg,
        {"source_check": {}, "operational_verdict": {"score": None}},
        {
            "rows_total": 0,
            "validated_groups": 0,
            "reachable": 0,
            "verdict": "HEALTH_ONLY",
            "freshness_hours": None,
        },
        None,
        "2026-12-04T00:00:00+00:00",
        license_items,
    )


def test_registry_matches_schema() -> None:
    """Il registry è un contratto: se cambia forma, il test lo dice."""
    registry = _registry()
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))

    jsonschema.validate(instance=registry, schema=schema)


def _assert_invariants(row: dict) -> None:
    """Il contratto degli stati: declared / mixed / unknown, senza sovrapposizioni."""
    status = row["license_status"]
    if status == "declared":
        assert row["license"] is not None
        assert "licenses" not in row
        assert row["license_title"]
        assert str(row["license_url"]).startswith("http")
    elif status == "mixed":
        assert row["license"] is None
        assert len(row["licenses"]) >= 2
        assert sum(entry["items"] for entry in row["licenses"]) > 0
    else:
        assert status == "unknown"
        assert row["license"] is None
        assert "licenses" not in row


def test_declared_license_iff_license_present() -> None:
    """``declared`` se e solo se c'è una licenza: nessuno stato incoerente."""
    for source_id, cfg in _registry().items():
        fields = license_fields(cfg)
        assert (fields["license_status"] == "declared") == (fields["license"] is not None), (
            source_id
        )
        _assert_invariants(fields)


def test_dashboard_rows_never_expose_api_portal() -> None:
    """Nessuna riga del registry produce un link «Fonte» verso un'API."""
    rows = [_row(sid, cfg) for sid, cfg in _registry().items()]

    assert [r["source_id"] for r in rows if "/api/" in (r["portal_url"] or "")] == []


def test_dashboard_row_flattens_license() -> None:
    row = _row(
        "x",
        {
            "name": "X",
            "protocol": "ckan",
            "base_url": "https://x/api/3/action/package_list?limit=1",
            "license": {
                "id": "cc-by-4.0",
                "title": "CC BY 4.0",
                "url": "https://creativecommons.org/licenses/by/4.0/",
                "attribution": "Fonte: X",
            },
        },
    )

    assert row["license"] == "cc-by-4.0"
    assert row["license_title"] == "CC BY 4.0"
    assert row["license_url"].startswith("https://creativecommons.org/")
    assert row["license_attribution"] == "Fonte: X"
    assert row["license_status"] == "declared"
    assert row["portal_url"] == "https://x"


def test_mixed_license_exposes_breakdown() -> None:
    """INPS: due licenze dichiarate; ``mixed`` con il conteggio, non ``unknown``."""
    items = [
        {"id": "cc-by", "title": "CC BY", "url": "https://x/cc-by/", "items": 2393},
        {"id": "iodl-2.0", "title": "IODL 2.0", "url": "https://x/iodl/", "items": 104},
    ]
    row = _row("inps", {"name": "INPS", "protocol": "rest", "base_url": "https://x/"}, items)

    assert row["license_status"] == "mixed"
    assert row["license"] is None
    assert [entry["id"] for entry in row["licenses"]] == ["cc-by", "iodl-2.0"]
    _assert_invariants(row)


def test_single_recognized_license_without_registry_is_unknown() -> None:
    """mur_ustat: una sola licenza riconosciuta (le altre non mappabili) → unknown."""
    items = [{"id": "cc-by-4.0", "title": "CC BY 4.0", "url": "https://x/", "items": 30}]
    row = _row("mur_ustat", {"name": "MUR", "protocol": "ckan", "base_url": "https://x/"}, items)

    assert row["license_status"] == "unknown"
    _assert_invariants(row)


def test_registry_license_wins_over_inventory_breakdown() -> None:
    """Il registry è la fonte dichiarata: se c'è, vince sul conteggio."""
    items = [
        {"id": "cc-by", "title": "CC BY", "url": "https://x/", "items": 10},
        {"id": "iodl-2.0", "title": "IODL", "url": "https://y/", "items": 2},
    ]
    cfg = {
        "name": "X",
        "protocol": "ckan",
        "base_url": "https://x/",
        "license": {"id": "cc-by", "title": "CC BY", "url": "https://x/"},
    }
    row = _row("x", cfg, items)

    assert row["license_status"] == "declared"
    assert row["license"] == "cc-by"
    assert "licenses" not in row


def test_dashboard_row_without_license_is_unknown() -> None:
    row = _row("x", {"name": "X", "protocol": "html", "base_url": "https://x/"})

    assert row["license"] is None
    assert row["license_status"] == "unknown"


def test_build_dashboard_shape() -> None:
    """Il payload del dashboard resta quello: fonti, verdetti, protocolli."""
    dashboard = build_dashboard(
        [
            {
                "source_id": "a",
                "protocol": "ckan",
                "verdict": "STABLE",
                "inventory_items": 1,
                "scored_items": 1,
                "reachable": 1,
                "csv_count": 0,
            }
        ]
    )

    assert dashboard["total_sources"] == 1
    assert dashboard["summary"]["by_protocol"] == {"ckan": 1}
    assert "generated_at" in dashboard


def test_eurostat_is_registered_with_license() -> None:
    """La fonte più usata dal Lab deve essere monitorata e avere una licenza."""
    cfg = _registry()["eurostat"]

    assert cfg["protocol"] == "sdmx"
    assert cfg["observation_mode"] == "catalog-watch"
    assert cfg["license"]["id"]


def test_portal_url_for_eurostat_is_human() -> None:
    cfg = _registry()["eurostat"]

    assert "/api/" not in (_portal_url(cfg) or "")


def test_opencup_checks_data_files_and_explains_unreachability() -> None:
    """OpenCUP: chiave uguale al source_id dei dataset, file verificati, licenza dichiarata."""
    cfg = _registry()["opencup"]

    assert cfg["observation_mode"] == "radar-only"
    assert cfg["license"]["id"] == "cc-by-4.0"
    names = {url.split("/")[-2] for url in cfg["probe"]["resources"]}
    assert names == {
        "OpendataProgetti.zip",
        "OpendataLocalizzazione.zip",
        "OpendataSoggetti.zip",
        "OpendataFontiCopertura.zip",
    }
    assert "dismessa" in cfg["probe"]["unreachable_note"]
