"""Smoke test per scripts/engine/report.py: aggregazioni, build_report, verdict."""

from __future__ import annotations

import pytest

from scripts.engine.report import (
    aggregate_inventory_rows,
    aggregate_source_check,
    build_report,
    compute_formato_aperto,
    compute_operational_verdict,
)

# ── Sample data ──────────────────────────────────────────────────────────────

_SAMPLE_ROWS = [
    {"item_id": "1", "format": "CSV", "organization": "Test Org", "year_min": 2020},
    {"item_id": "2", "format": "JSON", "organization": "Test Org", "year_min": 2021},
    {"item_id": "3", "format": "PDF", "organization": "Other Org", "year_min": 2020},
]

_SAMPLE_RESULTS = [
    {
        "dataset_group": "src/group1",
        "source_id": "test",
        "reachable": True,
        "readiness_score": 3,
        "format": "csv",
        "num_columns": 8,
        "dataset_group_year_min": 2020,
        "dataset_group_year_max": 2024,
        "url": "https://example.com/data1.csv",
    },
    {
        "dataset_group": "src/group2",
        "source_id": "test",
        "reachable": True,
        "readiness_score": 2,
        "format": "csv",
        "num_columns": 5,
        "dataset_group_year_min": 2021,
        "dataset_group_year_max": 2021,
        "url": "https://example.com/data2.csv",
    },
    {
        "dataset_group": "src/group3",
        "source_id": "test",
        "reachable": False,
        "readiness_score": 0,
        "format": "zip",
        "num_columns": 0,
        "dataset_group_year_min": None,
        "dataset_group_year_max": None,
        "url": "https://example.com/data3.zip",
        "error": "HTTP 404",
    },
]


# ── aggregate_inventory_rows ─────────────────────────────────────────────────


class TestAggregateInventoryRows:
    @pytest.mark.smoke
    def test_empty(self):
        agg = aggregate_inventory_rows([])
        assert agg == {"formats": {}, "years_range": None, "organizations": []}

    @pytest.mark.smoke
    def test_basic(self):
        agg = aggregate_inventory_rows(_SAMPLE_ROWS)
        assert agg["formats"] == {"CSV": 1, "JSON": 1, "PDF": 1}
        assert agg["years_range"] == [2020, 2021]
        assert set(agg["organizations"]) == {"Test Org", "Other Org"}

    @pytest.mark.smoke
    def test_handles_nan_format(self):
        rows = [{"item_id": "x", "format": None}]
        agg = aggregate_inventory_rows(rows)
        assert agg["formats"] == {"?": 1}


# ── aggregate_source_check (nuovo schema validated.parquet) ──────────────────


class TestAggregateSourceCheck:
    @pytest.mark.smoke
    def test_empty(self):
        agg = aggregate_source_check([])
        assert agg["total"] == 0

    @pytest.mark.smoke
    def test_basic(self):
        agg = aggregate_source_check(_SAMPLE_RESULTS)
        assert agg["total"] == 3
        assert agg["reachable"] == 2
        assert agg["csv_count"] == 2
        assert agg["with_csv_schema"] == 2
        # H5: readiness solo sulle righe con schema CSV, non su ZIP/SPARQL.
        assert agg["readiness_applicable"] is True
        assert agg["avg_readiness"] == pytest.approx(2.5, 0.1)

    @pytest.mark.smoke
    def test_readiness_not_applicable_without_schema(self):
        results = [
            {"dataset_group": "g1", "reachable": True, "readiness_score": 3, "format": "SPARQL"},
            {"dataset_group": "g2", "reachable": True, "readiness_score": 2, "format": "SPARQL"},
        ]
        agg = aggregate_source_check(results)
        assert agg["readiness_applicable"] is False
        assert agg["avg_readiness"] is None

    @pytest.mark.smoke
    def test_top_items(self):
        agg = aggregate_source_check(_SAMPLE_RESULTS)
        assert len(agg["top_items"]) == 3
        assert agg["top_items"][0]["score"] == 3  # readiness_score piu' alto

    @pytest.mark.smoke
    def test_problematic(self):
        agg = aggregate_source_check(_SAMPLE_RESULTS)
        assert len(agg["problematic"]) == 1
        assert "404" in agg["problematic"][0]["error"]


class TestAggregateSourceCheckCatalogOnly:
    def test_skipped_rows_excluded_from_formats(self):
        results = [
            {"dataset_group": "a", "validation_skipped": True},
            {"dataset_group": "b", "validation_skipped": True},
            {"dataset_group": "c", "format": "csv", "num_columns": 3, "readiness_score": 9},
        ]
        agg = aggregate_source_check(results)
        assert agg["validation_skipped"] == 2
        assert agg["formats"] == {"csv": 1}
        assert agg["no_year"] == 1


# ── compute_formato_aperto ──────────────────────────────────────────────────


class TestFormatoAperto:
    @pytest.mark.smoke
    def test_from_source_check(self):
        result = compute_formato_aperto(_SAMPLE_RESULTS)
        assert result["total"] == 3
        assert result["fonte"] == "source_check"
        assert result["perc_aperto"] == pytest.approx(66.7)

    @pytest.mark.smoke
    def test_from_inventory_fallback(self):
        result = compute_formato_aperto([], rows=_SAMPLE_ROWS)
        assert result["total"] == 3
        assert result["perc_aperto"] == pytest.approx(66.7)

    @pytest.mark.smoke
    def test_nan_resource_format_falls_back(self):
        results = [{"reachable": True, "resource_format": float("nan"), "format": "csv"}]
        result = compute_formato_aperto(results)
        assert result["perc_aperto"] == 100.0


# ── compute_operational_verdict ──────────────────────────────────────────────


class TestOperationalVerdict:
    @pytest.mark.smoke
    def test_empty(self):
        v = compute_operational_verdict({}, {"total_items": 0}, {"total_scored": 0})
        assert v["label"] == "NO_DATA"

    def test_health_only(self):
        v = compute_operational_verdict(
            {}, {"total_items": 0}, {"total_scored": 0}, observation_mode="radar-only"
        )
        assert v["label"] == "HEALTH_ONLY"

    @pytest.mark.smoke
    def test_stable(self):
        v = compute_operational_verdict(
            {},
            {"total_items": 10},
            {"total_scored": 10, "reachable": 10, "coverage_pct": 100.0},
        )
        assert v["score"] == "stable"

    @pytest.mark.smoke
    def test_down(self):
        radar = {"status": "RED"}
        v = compute_operational_verdict(radar, {"total_items": 10}, {"total_scored": 10})
        assert v["label"] == "DOWN"

    @pytest.mark.smoke
    def test_inventory_changed(self):
        inventory = {"total_items": 50, "delta": 10}
        v = compute_operational_verdict(
            {}, inventory, {"total_scored": 50, "reachable": 50, "coverage_pct": 100.0}
        )
        assert v["label"] == "INVENTORY_CHANGED"

    def test_unreachable(self):
        v = compute_operational_verdict(
            {}, {"total_items": 10}, {"total_scored": 10, "reachable": 2, "coverage_pct": 100.0}
        )
        assert v["label"] == "UNREACHABLE"

    def test_catalog_only(self):
        v = compute_operational_verdict(
            {},
            {"total_items": 10},
            {"total_scored": 10, "reachable": 0, "validation_skipped": 10},
        )
        assert v["label"] == "CATALOG_ONLY"

    def test_catalog_only_inventory_changed(self):
        v = compute_operational_verdict(
            {},
            {"total_items": 10, "delta": 10},
            {"total_scored": 10, "reachable": 0, "validation_skipped": 10},
        )
        assert v["label"] == "INVENTORY_CHANGED"
        assert "catalog_only" in v["triggers"]

    def test_not_probeable(self):
        v = compute_operational_verdict(
            {},
            {"total_items": 27},
            {"total_scored": 27, "reachable": 0, "not_checked_non_csv": 27, "coverage_pct": 100.0},
        )
        assert v["label"] == "NOT_PROBEABLE"

    def test_stale_rows(self):
        v = compute_operational_verdict(
            {},
            {"total_items": 10, "stale_items": 3},
            {"total_scored": 10, "reachable": 10, "coverage_pct": 100.0},
        )
        assert v["label"] == "STALE"


# ── build_report (integration smoke) ─────────────────────────────────────────


class TestBuildReport:
    """Test minimale che build_report non crashi con dati realistici."""

    def _make_source_check(self) -> list[dict]:
        return [
            {
                "dataset_group": f"test_src/ds{i}",
                "source_id": "test_src",
                "reachable": True,
                "readiness_score": 3,
                "format": "csv",
                "num_columns": 10,
                "dataset_group_year_min": 2020,
                "dataset_group_year_max": 2024,
            }
            for i in range(5)
        ]

    @pytest.mark.smoke
    def test_minimal(self):
        report = build_report(
            source_id="test_src",
            cfg={"source_kind": "catalog", "protocol": "ckan", "base_url": "https://example.com"},
            radar_result={},
            rows=[{"item_id": "1", "format": "CSV", "organization": "Test"}],
            captured_at="2026-07-16T10:00:00+00:00",
            results=[],
        )
        assert report["source_id"] == "test_src"
        assert report["inventory"]["total_items"] == 1

    @pytest.mark.smoke
    def test_with_data(self):
        report = build_report(
            source_id="test_src",
            cfg={"source_kind": "catalog", "protocol": "ckan", "base_url": "https://example.com"},
            radar_result={},
            rows=[{"item_id": "1", "format": "CSV", "organization": "Test"}],
            captured_at="2026-07-16T10:00:00+00:00",
            results=self._make_source_check(),
        )
        assert report["source_check"]["total_scored"] == 5
        assert report["source_check"]["reachable"] == 5
        assert report["source_check"]["avg_readiness"] == 3.0

    @pytest.mark.smoke
    def test_coverage_uses_logical_groups(self):
        report = build_report(
            source_id="test_src",
            cfg={"source_kind": "catalog", "protocol": "ckan", "base_url": "https://example.com"},
            radar_result={},
            rows=[{"item_id": "1", "format": "CSV", "organization": "Test"}],
            captured_at="2026-07-16T10:00:00+00:00",
            results=self._make_source_check(),
            total_groups=10,
        )
        sc = report["source_check"]
        assert sc["coverage_pct"] == 50.0
        assert sc["coverage_probed_pct"] == 50.0
        assert sc["coverage_status"] == "partial"
        assert sc["groups_total"] == 10
        assert sc["groups_probed"] == 5
        assert sc["reachability_pct"] == 100.0

    @pytest.mark.smoke
    def test_coverage_validatable_denominator(self):
        """H5: la copertura sui gruppi validabili non è schiacciata dai non-CSV."""
        results = [
            {
                "dataset_group": f"xml{i}",
                "source_id": "test_src",
                "reachable": None,
                "format": "xml",
            }
            for i in range(8)
        ] + [
            {
                "dataset_group": f"csv{i}",
                "source_id": "test_src",
                "reachable": 1,
                "format": "csv",
                "num_columns": 3,
            }
            for i in range(2)
        ]
        report = build_report(
            source_id="test_src",
            cfg={"source_kind": "catalog", "protocol": "ckan", "base_url": "https://example.com"},
            radar_result={},
            rows=[{"item_id": "1", "format": "XML", "organization": "Test"}],
            captured_at="2026-07-16T10:00:00+00:00",
            results=results,
            total_groups=10,
        )
        sc = report["source_check"]
        assert sc["coverage_probed_pct"] == 20.0
        assert sc["groups_validatable"] == 2
        assert sc["coverage_validatable_pct"] == 100.0

    @pytest.mark.smoke
    def test_coverage_validatable_clamps_anomaly(self):
        """probed > total: nessuno dei due campi deve superare 100."""
        results = [
            {
                "dataset_group": f"csv{i}",
                "source_id": "test_src",
                "reachable": 1,
                "format": "csv",
                "num_columns": 3,
            }
            for i in range(5)
        ]
        report = build_report(
            source_id="test_src",
            cfg={"source_kind": "catalog", "protocol": "ckan", "base_url": "https://example.com"},
            radar_result={},
            rows=[{"item_id": "1", "format": "CSV", "organization": "Test"}],
            captured_at="2026-07-16T10:00:00+00:00",
            results=results,
            total_groups=3,
        )
        sc = report["source_check"]
        assert sc["coverage_probed_pct"] == 100.0
        assert sc["coverage_validatable_pct"] == 100.0
        assert sc["coverage_anomaly"] == "probed_gt_total"

    @pytest.mark.smoke
    def test_catalog_only_report(self):
        results = [
            {"dataset_group": f"test_src/ds{i}", "validation_skipped": True} for i in range(3)
        ]
        report = build_report(
            source_id="test_src",
            cfg={"source_kind": "catalog", "protocol": "ckan", "base_url": "https://example.com"},
            radar_result={},
            rows=[{"item_id": str(i)} for i in range(3)],
            captured_at=None,
            results=results,
            total_groups=3,
        )
        assert report["source_check"]["catalog_only"] is True
        assert report["source_check"]["probeable_items"] == 0
        assert report["source_check"]["coverage_status"] == "not_applicable"
        assert report["operational_verdict"]["label"] == "CATALOG_ONLY"

    @pytest.mark.smoke
    def test_not_probeable_report(self):
        results = [
            {"dataset_group": f"test_src/ds{i}", "reachable": None, "format": "xlsx,json"}
            for i in range(3)
        ]
        report = build_report(
            source_id="test_src",
            cfg={"source_kind": "catalog", "protocol": "ckan", "base_url": "https://example.com"},
            radar_result={},
            rows=[{"item_id": str(i)} for i in range(3)],
            captured_at=None,
            results=results,
            total_groups=3,
        )
        assert report["source_check"]["probeable_items"] == 0
        assert report["source_check"]["reachability_pct"] is None
        assert report["source_check"]["coverage_status"] == "none"
        assert report["operational_verdict"]["label"] == "NOT_PROBEABLE"

    @pytest.mark.smoke
    def test_timing_filtered(self):
        recent = self._make_source_check()
        report = build_report(
            source_id="test_src",
            cfg={"source_kind": "catalog", "protocol": "html", "base_url": "https://example.com"},
            radar_result={},
            rows=[{"item_id": "1", "format": "CSV", "organization": "Test"}],
            captured_at="2026-07-16T10:00:00+00:00",
            results=recent,
        )
        assert report["source_check"]["total_scored"] == 5


class TestAggregateBlocked:
    def test_blocked_excluded_from_not_checked(self):
        results = [
            {"dataset_group": "a", "reachable": None, "blocked": True},
            {"dataset_group": "b", "reachable": None, "format": "zip"},
            {"dataset_group": "c", "reachable": True, "num_columns": 3},
        ]
        agg = aggregate_source_check(results)
        assert agg["blocked_items"] == 1
        assert agg["not_checked_non_csv"] == 1
        assert agg["reachable"] == 1

    def test_nan_blocked_is_not_counted(self):
        """NaN arriva dal parquet per le righe senza colonna: non è un blocco."""
        results = [{"dataset_group": "a", "reachable": None, "blocked": float("nan")}]
        agg = aggregate_source_check(results)
        assert agg["blocked_items"] == 0
        assert agg["not_checked_non_csv"] == 1


class TestVerdictBlocked:
    def test_all_blocked_is_unreachable_not_not_probeable(self):
        v = compute_operational_verdict(
            {},
            {},
            {
                "total_scored": 10,
                "reachable": 0,
                "not_checked_non_csv": 0,
                "blocked_items": 10,
                "validation_skipped": 0,
            },
        )
        assert v["label"] == "UNREACHABLE"
        assert "blocked" in v["triggers"]

    def test_blocked_with_healthy_rest_is_stable(self):
        v = compute_operational_verdict(
            {},
            {},
            {
                "total_scored": 10,
                "reachable": 5,
                "not_checked_non_csv": 0,
                "blocked_items": 5,
                "validation_skipped": 0,
            },
        )
        assert v["label"] == "STABLE"


@pytest.mark.pure_unit
def test_report_identity_includes_source_name() -> None:
    """Il nome editoriale della fonte arriva al source report."""
    from scripts.engine.report import build_report

    report = build_report(
        source_id="test_src",
        cfg={
            "name": "Fonte Test",
            "source_kind": "catalog",
            "protocol": "ckan",
            "base_url": "https://example.com",
        },
        radar_result={},
        rows=[],
        captured_at=None,
        results=[],
    )

    assert report["identity"]["source_id"] == "test_src"
    assert report["identity"]["name"] == "Fonte Test"


# ── H4: freshness e delta comparabili ────────────────────────────────────────


def _row(
    fetch: str,
    *,
    status: str = "active",
    method: str = "package_search",
    fallback: bool = False,
) -> dict:
    return {
        "item_id": "1",
        "format": "CSV",
        "organization": "Test",
        "inventory_method": method,
        "source_status": status,
        "fallback_used": fallback,
        "last_successful_fetch": fetch,
    }


_CFG_BASE = {
    "source_kind": "catalog",
    "protocol": "ckan",
    "base_url": "https://example.com",
    "catalog_baseline": {
        "value": 400,
        "method": "package_search",
        "captured_at": "2026-11-01",
    },
}


@pytest.mark.pure_unit
def test_freshness_uses_last_successful_fetch_not_run_time() -> None:
    """La freschezza misura l'ultimo fetch della fonte, non l'ora del run."""
    report = build_report(
        source_id="src",
        cfg=_CFG_BASE,
        radar_result={},
        rows=[_row("2026-11-09T11:49:40+00:00", status="stale")],
        captured_at="2026-12-02T23:50:23+00:00",
        results=[],
    )
    inventory = report["inventory"]
    assert inventory["checked_at"] == "2026-11-09T11:49:40+00:00"
    assert inventory["freshness_basis"] == "source"
    assert inventory["freshness_hours"] > 500


@pytest.mark.pure_unit
def test_freshness_falls_back_to_run_time_explicitly() -> None:
    report = build_report(
        source_id="src",
        cfg=_CFG_BASE,
        radar_result={},
        rows=[{"item_id": "1", "format": "CSV"}],
        captured_at="2026-12-02T23:50:23+00:00",
        results=[],
    )
    inventory = report["inventory"]
    assert inventory["freshness_basis"] == "run_time"
    assert inventory["checked_at"] == "2026-12-02T23:50:23+00:00"
    # Senza timestamp della fonte non si dichiara un'età del dato.
    assert "freshness_hours" not in inventory
    assert "freshness_unknown" in report["operational_verdict"]["triggers"]


@pytest.mark.pure_unit
def test_delta_is_null_on_stale_rows_with_reason() -> None:
    report = build_report(
        source_id="src",
        cfg=_CFG_BASE,
        radar_result={},
        rows=[
            _row("2026-11-09T11:49:40+00:00", status="stale"),
            _row("2026-11-09T11:49:40+00:00", status="stale"),
        ],
        captured_at="2026-12-02T23:50:23+00:00",
        results=[],
    )
    inventory = report["inventory"]
    assert inventory["delta"] is None
    assert inventory["delta_reason"] == "stale_rows"
    assert inventory["delta_pct"] is None


@pytest.mark.pure_unit
def test_delta_computed_when_comparable() -> None:
    report = build_report(
        source_id="src",
        cfg=_CFG_BASE,
        radar_result={},
        rows=[_row("2026-12-02T23:50:23+00:00") for _ in range(33)],
        captured_at="2026-12-02T23:50:23+00:00",
        results=[],
    )
    inventory = report["inventory"]
    assert inventory["delta"] == -367
    assert inventory["delta_reason"] is None
    assert inventory["delta_pct"] == -91.8


@pytest.mark.pure_unit
def test_delta_null_when_method_changed() -> None:
    report = build_report(
        source_id="src",
        cfg=_CFG_BASE,
        radar_result={},
        rows=[_row("2026-12-02T23:50:23+00:00", method="csv_magnet_area_pages")],
        captured_at="2026-12-02T23:50:23+00:00",
        results=[],
    )
    assert report["inventory"]["delta"] is None
    assert report["inventory"]["delta_reason"] == "method_changed"


@pytest.mark.pure_unit
def test_delta_null_when_fallback_used() -> None:
    report = build_report(
        source_id="src",
        cfg=_CFG_BASE,
        radar_result={},
        rows=[_row("2026-12-02T23:50:23+00:00", fallback=True)],
        captured_at="2026-12-02T23:50:23+00:00",
        results=[],
    )
    assert report["inventory"]["delta"] is None
    assert report["inventory"]["delta_reason"] == "fallback"


@pytest.mark.pure_unit
def test_delta_null_when_methods_are_mixed() -> None:
    """Un inventario con metodi misti non è confrontabile con un baseline unico."""
    report = build_report(
        source_id="src",
        cfg=_CFG_BASE,
        radar_result={},
        rows=[
            _row("2026-12-02T23:50:23+00:00", method="package_search"),
            _row("2026-12-02T23:50:23+00:00", method="package_show_sample"),
        ],
        captured_at="2026-12-02T23:50:23+00:00",
        results=[],
    )
    assert report["inventory"]["delta"] is None
    assert report["inventory"]["delta_reason"] == "mixed_methods"


@pytest.mark.pure_unit
def test_delta_null_on_empty_result() -> None:
    report = build_report(
        source_id="src",
        cfg=_CFG_BASE,
        radar_result={},
        rows=[],
        captured_at="2026-12-02T23:50:23+00:00",
        results=[],
    )
    assert report["inventory"]["delta"] is None
    assert report["inventory"]["delta_reason"] == "empty_result"
    assert report["inventory"]["checked_at"] is None
    assert "freshness_hours" not in report["inventory"]
    assert report["inventory"]["freshness_basis"] is None


@pytest.mark.pure_unit
def test_stale_outranks_unreachable_in_verdict() -> None:
    """Righe vecchie: il verdict deve dire STALE, non UNREACHABLE."""
    verdict = compute_operational_verdict(
        {},
        {"total_items": 10, "stale_items": 10, "freshness_hours": 564.0},
        {"total_scored": 10, "reachable": 1, "coverage_pct": 100.0},
    )
    assert verdict["label"] == "STALE"
    assert verdict["next_action"] == "refresh inventory"


@pytest.mark.pure_unit
def test_missing_method_nan_is_not_a_method() -> None:
    """NaN di pandas non è un metodo: non deve scattare method_changed."""
    report = build_report(
        source_id="src",
        cfg=_CFG_BASE,
        radar_result={},
        rows=[
            {
                "item_id": "1",
                "format": "CSV",
                "inventory_method": float("nan"),
                "source_status": "active",
                "last_successful_fetch": "2026-12-02T23:50:23+00:00",
            }
            for _ in range(10)
        ],
        captured_at="2026-12-02T23:50:23+00:00",
        results=[],
    )
    inventory = report["inventory"]
    assert inventory["method"] == "package_search"  # dal baseline
    assert inventory["delta"] == -390
    assert inventory["delta_reason"] is None


@pytest.mark.pure_unit
def test_stale_rows_without_validation_is_stale_not_no_data() -> None:
    """Righe preservate ma non validate: il dato esiste ed è vecchio, non manca."""
    verdict = compute_operational_verdict(
        {},
        {"total_items": 10, "stale_items": 10, "freshness_hours": 575.0},
        {"total_scored": 0, "reachable": 0},
    )
    assert verdict["label"] == "STALE"
    assert "no_data" not in verdict["triggers"]


# ── H5: copertura probed vs reachability ────────────────────────────────────


def _results(n: int, *, reachable: bool | None = True, **extra) -> list[dict]:
    return [
        {
            "dataset_group": f"src/g{i}",
            "source_id": "src",
            "reachable": reachable,
            "format": "csv",
            "num_columns": 5,
            "readiness_score": 8,
            **extra,
        }
        for i in range(n)
    ]


def _report_with(total_groups: int | None, results: list[dict]) -> dict:
    return build_report(
        source_id="src",
        cfg={"source_kind": "catalog", "protocol": "ckan", "base_url": "https://ex.it"},
        radar_result={},
        rows=[{"item_id": str(i), "format": "CSV"} for i in range(max(1, len(results)))],
        captured_at="2026-12-03T11:00:00+00:00",
        results=results,
        total_groups=total_groups,
    )


@pytest.mark.pure_unit
def test_coverage_full() -> None:
    sc = _report_with(10, _results(10))["source_check"]
    assert sc["coverage_status"] == "full"
    assert sc["coverage_probed_pct"] == 100.0
    assert sc["reachability_pct"] == 100.0


@pytest.mark.pure_unit
def test_coverage_partial_vs_reachability() -> None:
    """Il caso AGCM: pochi probed su molti gruppi, ma tutti raggiungibili."""
    results = _results(5) + _results(95, reachable=None)
    sc = _report_with(100, results)["source_check"]
    assert sc["groups_total"] == 100
    assert sc["groups_probed"] == 5
    assert sc["coverage_probed_pct"] == 5.0
    assert sc["coverage_status"] == "partial"
    assert sc["reachability_pct"] == 100.0


@pytest.mark.pure_unit
def test_coverage_none() -> None:
    sc = _report_with(10, [])["source_check"]
    assert sc["coverage_probed_pct"] == 0.0
    assert sc["coverage_status"] == "none"
    assert sc["reachability_pct"] is None


@pytest.mark.pure_unit
def test_coverage_unknown_denominator() -> None:
    sc = _report_with(None, [])["source_check"]
    assert sc["coverage_probed_pct"] is None
    assert sc["coverage_status"] == "unknown_denominator"


@pytest.mark.pure_unit
def test_coverage_catalog_only_not_applicable() -> None:
    results = _results(10, reachable=None, validation_skipped=True)
    sc = _report_with(10, results)["source_check"]
    assert sc["coverage_status"] == "not_applicable"
    assert sc["groups_probed"] == 0


@pytest.mark.pure_unit
def test_coverage_exclusions() -> None:
    results = (
        _results(5)
        + _results(3, reachable=None, blocked=True)
        + _results(2, reachable=None, validation_skipped=True)
    )
    sc = _report_with(10, results)["source_check"]
    assert sc["groups_checked"] == 10
    assert sc["groups_blocked"] == 3
    assert sc["groups_skipped"] == 2
    assert sc["groups_probed"] == 5
    assert sc["coverage_probed_pct"] == 50.0
    assert sc["reachability_pct"] == 100.0


@pytest.mark.pure_unit
def test_coverage_unknown_denominator_with_results() -> None:
    """Senza groups_total non si inventa il denominatore dal numeratore."""
    sc = _report_with(None, _results(5))["source_check"]
    assert sc["coverage_probed_pct"] is None
    assert sc["coverage_status"] == "unknown_denominator"


@pytest.mark.pure_unit
def test_coverage_clamped_when_probed_exceeds_total() -> None:
    sc = _report_with(3, _results(5))["source_check"]
    assert sc["coverage_probed_pct"] == 100.0
    assert sc["coverage_anomaly"] == "probed_gt_total"
    assert sc["coverage_status"] == "full"


@pytest.mark.pure_unit
def test_readiness_ignores_non_csv_with_columns() -> None:
    """Un formato non CSV con columns non deve entrare nella media readiness."""
    results = [
        {
            "dataset_group": "g1",
            "reachable": True,
            "readiness_score": 9,
            "format": "SPARQL",
            "columns": ["s", "p"],
            "num_columns": 2,
        }
    ]
    sc = _report_with(1, results)["source_check"]
    assert sc["readiness_applicable"] is False
    assert sc["avg_readiness"] is None


@pytest.mark.pure_unit
def test_has_schema_with_numpy_columns() -> None:
    """Il parquet reale passa `columns` come array: niente truthiness ambigua."""
    import numpy as np

    results = [
        {
            "dataset_group": "g1",
            "reachable": True,
            "readiness_score": 8,
            "format": "csv",
            "columns": np.array(["a", "b"]),
            "num_columns": 2,
        },
        {
            "dataset_group": "g2",
            "reachable": True,
            "readiness_score": 4,
            "format": "csv",
            "columns": np.array([]),
            "num_columns": 0,
        },
    ]
    sc = _report_with(2, results)["source_check"]
    assert sc["readiness_applicable"] is True
    assert sc["avg_readiness"] == 8.0


@pytest.mark.contract
def test_build_report_reads_columns_from_parquet(tmp_path) -> None:
    """Il giro reale parquet→pandas→build_report deve gestire columns ndarray."""
    import pandas as pd

    path = tmp_path / "validated.parquet"
    pd.DataFrame(
        [
            {
                "dataset_group": "src/g1",
                "source_id": "src",
                "reachable": True,
                "readiness_score": 8,
                "format": "csv",
                "columns": ["a", "b"],
                "num_columns": 2,
            }
        ]
    ).to_parquet(path, index=False)

    results = pd.read_parquet(path).to_dict("records")
    assert type(results[0]["columns"]).__name__ == "ndarray"

    report = build_report(
        source_id="src",
        cfg={"source_kind": "catalog", "protocol": "ckan", "base_url": "https://ex.it"},
        radar_result={},
        rows=[{"item_id": "1", "format": "CSV"}],
        captured_at="2026-12-03T11:00:00+00:00",
        results=results,
        total_groups=1,
    )

    assert report["source_check"]["readiness_applicable"] is True
    assert report["source_check"]["avg_readiness"] == 8.0


@pytest.mark.pure_unit
def test_api_source_health_only_without_inventory() -> None:
    """Una fonte API (radar-only) non ha inventory: verdict HEALTH_ONLY."""
    report = build_report(
        source_id="inps",
        cfg={
            "source_kind": "api",
            "protocol": "rest",
            "observation_mode": "radar-only",
            "base_url": "https://api.example/",
        },
        radar_result={"status": "GREEN", "http_code": "200"},
        rows=[],
        captured_at="2026-12-03T19:00:00+00:00",
        results=[],
    )
    assert report["inventory"]["total_items"] == 0
    assert report["operational_verdict"]["label"] == "HEALTH_ONLY"
