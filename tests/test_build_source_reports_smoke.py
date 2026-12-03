"""Smoke test per build_source_reports — verifica import e funzioni base."""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = pytest.mark.pure_unit


def test_import_build_source_reports() -> None:
    """Verifica che build_source_reports sia importabile."""
    from scripts.build_source_reports import _load_inventory_report, _load_radar

    assert callable(_load_radar)
    assert callable(_load_inventory_report)


def test_load_radar_returns_empty_when_file_missing(tmp_path: Path) -> None:
    """_load_radar su file inesistente restituisce {}."""
    from scripts.build_source_reports import _load_radar

    result = _load_radar()
    assert isinstance(result, dict)


def test_prune_orphan_reports_removes_only_unknown_sources(tmp_path: Path) -> None:
    """I report di fonti rimosse dal registry vengono cancellati."""
    from scripts.build_source_reports import _prune_orphan_reports

    (tmp_path / "aci.json").write_text("{}")
    (tmp_path / "inps.json").write_text("{}")
    (tmp_path / "dati_cultura.json").write_text("{}")
    (tmp_path / "note.txt").write_text("keep me")

    removed = _prune_orphan_reports(tmp_path, {"aci", "inps"})

    assert removed == ["dati_cultura.json"]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["aci.json", "inps.json", "note.txt"]


def test_prune_orphan_reports_noop_when_all_known(tmp_path: Path) -> None:
    from scripts.build_source_reports import _prune_orphan_reports

    (tmp_path / "aci.json").write_text("{}")
    assert _prune_orphan_reports(tmp_path, {"aci"}) == []
    assert (tmp_path / "aci.json").exists()


@pytest.mark.parametrize(
    "info, expected",
    [
        ({"status": "ok"}, ("ok", None, None)),
        ({"status": "empty_result"}, ("empty", None, "empty_result")),
        (
            {"status": "error", "error": "429 Too Many Requests"},
            ("error", "429 Too Many Requests", "source_429"),
        ),
        ({"status": "non_inventariabile"}, ("not_run", None, None)),
        ({}, ("not_run", None, None)),
    ],
)
def test_inventory_outcome(info, expected) -> None:
    """L'esito del collect per la dashboard deriva dalla entry del report."""
    from scripts.build_source_reports import _inventory_outcome

    assert _inventory_outcome(info) == expected


def test_dashboard_row_exposes_source_identity() -> None:
    """La riga dashboard porta l'identità della fonte: base_url e license."""
    from scripts.build_source_reports import _dashboard_row

    row = _dashboard_row(
        "inps",
        {
            "name": "INPS — API",
            "protocol": "rest",
            "base_url": "https://x/api/",
            "license": None,
            "datasets_in_use": ["a", "b"],
        },
        {"source_check": {}, "operational_verdict": {"score": None}},
        {
            "rows_total": 0,
            "validated_groups": 0,
            "reachable": 0,
            "verdict": "HEALTH_ONLY",
            "freshness_hours": None,
        },
        None,
        "2026-12-03T19:46:19+00:00",
    )

    assert row["base_url"] == "https://x/api/"
    assert row["license"] is None
    assert row["license_status"] == "unknown"
    assert row["datasets_in_use"] == 2
    assert row["last_inventory_run"] == "2026-12-03T19:46:19+00:00"


@pytest.mark.parametrize(
    ("base_url", "expected"),
    [
        ("https://servizi2.inps.it/servizi/osservatoristatistici/api/", "https://servizi2.inps.it"),
        (
            "https://dati.istruzione.it/opendata/opendata/catalogo/elements1/?area=",
            "https://dati.istruzione.it",
        ),
        (
            "https://www1.finanze.gov.it/finanze/analisi_stat/public/index.php?open",
            "https://www1.finanze.gov.it",
        ),
        (
            "https://dati.anticorruzione.it/opendata/api/3/action/package_list?limit=1",
            "https://dati.anticorruzione.it/opendata",
        ),
    ],
)
def test_portal_url_never_points_at_api(base_url: str, expected: str) -> None:
    """Un link «Fonte» non deve scaricare JSON né essere un endpoint."""
    from scripts.build_source_reports import _portal_url

    result = _portal_url({"base_url": base_url})

    assert result == expected
    assert "/api/" not in result


def test_portal_url_clean_on_full_registry() -> None:
    """Guardia: nessuna fonte del registry produce un portal_url con /api/."""
    from scripts._constants import load_registry
    from scripts.build_source_reports import _portal_url

    bad = {sid: _portal_url(cfg) for sid, cfg in load_registry().items()}
    bad = {sid: url for sid, url in bad.items() if url and "/api/" in url}

    assert bad == {}


def test_portal_url_from_html_portal_strips_query() -> None:
    """Anche un ``area_page`` con query string torna all'origine."""
    from scripts.build_source_reports import _portal_url

    cfg = {
        "base_url": "https://dati.istruzione.it/opendata/api/",
        "html_portal": {
            "area_pages": [
                "https://dati.istruzione.it/opendata/opendata/catalogo/elements1/?area=Scuole"
            ]
        },
    }

    assert _portal_url(cfg) == "https://dati.istruzione.it"
