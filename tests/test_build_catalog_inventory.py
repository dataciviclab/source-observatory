from __future__ import annotations

import pandas as pd
import pytest
from lab_connectors.http import HttpResult
from lab_connectors.testing import FakeHttpClient, fake_response

import scripts.build_catalog_inventory
import scripts.collectors.ckan as collectors_ckan
import scripts.collectors.html as html_collector
import scripts.collectors.sparql as collectors_sparql

pytestmark = pytest.mark.contract


def test_collect_source_carries_user_agent(monkeypatch) -> None:
    """L'UA della fonte viaggia con le righe di inventory fino al validate."""

    class _Result:
        rows = [{"source_id": "anac"}]
        warning = None
        summary = None

    monkeypatch.setattr(
        "scripts.collectors.dispatch",
        lambda source_id, source_cfg, captured_at: _Result(),
    )

    source_id, rows, _, _, err, collect_seconds = scripts.build_catalog_inventory._collect_source(
        "anac",
        {"user_agent": "Browser/1.0", "source_check": {"max_concurrency": 2}},
        "2026-11-06T00:00:00+00:00",
    )

    assert err is None
    assert source_id == "anac"
    assert rows[0]["user_agent"] == "Browser/1.0"
    assert rows[0]["max_concurrency"] == 2
    assert collect_seconds >= 0.0


def test_collect_ckan_inventory_via_package_show_sample(monkeypatch) -> None:
    source_cfg = {
        "base_url": "https://www.inps.it/odapi/api/3/action/package_search",
        "source_kind": "catalog",
        "protocol": "ckan",
        "catalog_baseline": {"method": "package_list"},
        "inventory": {"method": "package_list", "package_show_sample": True, "sample_size": 25},
    }

    def fake_search(*_args, **_kwargs):
        raise ValueError("package_search rotto")

    def fake_package_list(source_id, source_cfg, captured_at, **kwargs):
        return [
            {
                "captured_at": captured_at,
                "source_id": source_id,
                "source_kind": source_cfg.get("source_kind"),
                "protocol": source_cfg.get("protocol"),
                "inventory_method": "package_list",
                "item_kind": "dataset",
                "item_id": "544",
                "item_name": "544",
                "title": None,
                "organization": None,
                "tags": None,
                "notes_excerpt": None,
                "source_url": "https://www.inps.it/odapi/api/3/action/package_list",
                "ordinal": 1,
            }
        ]

    def fake_package_show_sample(*_args, **_kwargs):
        return ([], None)

    monkeypatch.setattr(
        scripts.build_catalog_inventory, "collect_ckan_inventory_via_search", fake_search
    )
    monkeypatch.setattr(
        scripts.build_catalog_inventory,
        "collect_ckan_inventory_via_package_list",
        fake_package_list,
    )
    monkeypatch.setattr(
        scripts.build_catalog_inventory,
        "collect_ckan_inventory_via_package_show_sample",
        fake_package_show_sample,
    )

    rows, warning = scripts.build_catalog_inventory.collect_ckan_inventory(
        "inps", source_cfg, "2026-04-09T12:00:00+00:00"
    )

    assert len(rows) == 1
    assert rows[0]["item_id"] == "544"
    assert rows[0]["title"] is None
    assert warning is not None
    assert warning["type"] == "package_list_with_package_show_sample"
    assert warning["rows_enriched"] == 0


def test_collect_ckan_inventory_inps_enriches_with_package_show_sample(monkeypatch) -> None:
    source_cfg = {
        "base_url": "https://www.inps.it/odapi/api/3/action/package_search",
        "source_kind": "catalog",
        "protocol": "ckan",
        "catalog_baseline": {"method": "package_list"},
        "inventory": {
            "method": "package_list",
            "skip_current_list": True,
            "package_show_sample": True,
            "sample_size": 25,
        },
    }

    def fake_search(*_args, **_kwargs):
        raise ValueError("package_search rotto")

    def fake_package_list(source_id, source_cfg, captured_at, **kwargs):
        return [
            {
                "captured_at": captured_at,
                "source_id": source_id,
                "source_kind": source_cfg.get("source_kind"),
                "protocol": source_cfg.get("protocol"),
                "inventory_method": "package_list",
                "item_kind": "dataset",
                "item_id": "544",
                "item_name": "544",
                "title": None,
                "organization": None,
                "tags": None,
                "notes_excerpt": None,
                "source_url": "https://www.inps.it/odapi/api/3/action/package_list",
                "ordinal": 1,
            },
            {
                "captured_at": captured_at,
                "source_id": source_id,
                "source_kind": source_cfg.get("source_kind"),
                "protocol": source_cfg.get("protocol"),
                "inventory_method": "package_list",
                "item_kind": "dataset",
                "item_id": "545",
                "item_name": "545",
                "title": None,
                "organization": None,
                "tags": None,
                "notes_excerpt": None,
                "source_url": "https://www.inps.it/odapi/api/3/action/package_list",
                "ordinal": 2,
            },
        ]

    def fake_package_show_sample(*_args, **_kwargs):
        return (
            [
                {
                    "item_id": "544",
                    "item_name": "rdc-statistiche",
                    "title": "Reddito di cittadinanza - statistiche",
                    "organization": "INPS",
                    "tags": "welfare",
                    "notes_excerpt": "descrizione",
                    "source_url": "https://www.inps.it/odapi/api/3/action/package_show",
                    "inventory_method": "package_show_sample",
                    "ordinal": 99,
                }
            ],
            {
                "type": "partial_package_show_sample",
                "errors_preview": 1,
                "enriched_count": 1,
                "total_requests": 2,
            },
        )

    monkeypatch.setattr(
        scripts.build_catalog_inventory, "collect_ckan_inventory_via_search", fake_search
    )
    monkeypatch.setattr(
        scripts.build_catalog_inventory,
        "collect_ckan_inventory_via_package_list",
        fake_package_list,
    )
    monkeypatch.setattr(
        scripts.build_catalog_inventory,
        "collect_ckan_inventory_via_package_show_sample",
        fake_package_show_sample,
    )

    rows, warning = scripts.build_catalog_inventory.collect_ckan_inventory(
        "inps", source_cfg, "2026-04-09T12:00:00+00:00"
    )

    assert len(rows) == 2
    assert rows[0]["item_id"] == "544"
    assert rows[0]["title"] == "Reddito di cittadinanza - statistiche"
    assert rows[1]["item_id"] == "545"
    assert rows[1]["title"] is None
    assert warning is not None
    assert warning["type"] == "package_list_with_package_show_sample"
    assert warning["rows_enriched"] == 1
    assert warning["rows_missing_metadata"] == 1
    # Verifica che il sample_warning sia propagato
    assert warning["package_show_sample_warning"]["type"] == "partial_package_show_sample"
    assert warning["package_show_sample_warning"]["errors_preview"] == 1
    assert warning["package_show_sample_warning"]["enriched_count"] == 1


def test_collect_ckan_inventory_fails_closed_on_search_error(monkeypatch) -> None:
    """H1: il wrapper del centrale non usa package_list come fallback."""
    source_cfg = {
        "base_url": "https://dati.gov.it/opendata/api/3/action/package_list",
        "source_kind": "catalog",
        "protocol": "ckan",
        "inventory": {"fq": "organization:adm"},
    }
    called = []

    def fake_search(*_args, **_kwargs):
        raise RuntimeError("429")

    def fake_package_list(*_args, **_kwargs):
        called.append(True)
        return []

    monkeypatch.setattr(
        scripts.build_catalog_inventory, "collect_ckan_inventory_via_search", fake_search
    )
    monkeypatch.setattr(
        scripts.build_catalog_inventory,
        "collect_ckan_inventory_via_package_list",
        fake_package_list,
    )

    from scripts.collectors.ckan import CkanScopeError

    with pytest.raises(CkanScopeError):
        scripts.build_catalog_inventory.collect_ckan_inventory(
            "adm_opendata", source_cfg, "2026-12-02T00:00:00+00:00"
        )
    assert called == []


def test_ckan_get_json_reports_non_json_response(monkeypatch) -> None:
    fake = FakeHttpClient()
    fake.responses["https://example.test/api/3/action/package_list"] = HttpResult(
        response=fake_response(
            200,
            text="<html>Request Rejected</html>",
            headers={"content-type": "text/html"},
        ),
        err=None,
    )
    monkeypatch.setattr("lab_connectors.http.HttpClient", lambda *a, **kw: fake)

    try:
        collectors_ckan.ckan_get_json("https://example.test/api/3/action/package_list")
    except ValueError as exc:
        message = str(exc)
    else:
        raise AssertionError("Expected non-JSON CKAN response to raise ValueError")

    assert "non-JSON" in message
    assert "Request Rejected" in message


@pytest.mark.skip(reason="SPARQL collector riscritto — mock da aggiornare")
def test_collect_sparql_inventory_groups_distribution_bindings(monkeypatch) -> None:
    source_cfg = {
        "base_url": "https://example.test/sparql",
        "source_kind": "catalog",
        "protocol": "sparql",
        "catalog_baseline": {
            "method": "sparql_query",
            "query_name": "dcat_datasets",
        },
        "sparql": {
            "endpoint_url": "https://example.test/sparql",
            "query_name": "dcat_datasets",
            "limit": 10,
        },
    }
    payload = {
        "results": {
            "bindings": [
                {
                    "dataset": {
                        "type": "uri",
                        "value": "https://example.test/dataset/alpha",
                    },
                    "title": {"type": "literal", "value": "Dataset Alpha"},
                    "description": {
                        "type": "literal",
                        "value": "Descrizione dataset alpha",
                    },
                    "publisherName": {
                        "type": "literal",
                        "value": "Ente demo",
                    },
                    "modified": {"type": "literal", "value": "2026-04-10"},
                    "downloadURL": {
                        "type": "uri",
                        "value": "https://example.test/download/alpha.csv",
                    },
                    "format": {"type": "uri", "value": "CSV"},
                    "theme": {"type": "uri", "value": "ENVI"},
                },
                {
                    "dataset": {
                        "type": "uri",
                        "value": "https://example.test/dataset/alpha",
                    },
                    "downloadURL": {
                        "type": "uri",
                        "value": "https://example.test/download/alpha.ttl",
                    },
                    "format": {"type": "uri", "value": "RDF_TURTLE"},
                    "theme": {"type": "uri", "value": "ENVI"},
                },
                {
                    "dataset": {
                        "type": "uri",
                        "value": "https://example.test/dataset/beta",
                    },
                    "title": {"type": "literal", "value": "Dataset Beta"},
                },
            ]
        }
    }

    def fake_execute(endpoint, query, timeout=60):
        assert endpoint == "https://example.test/sparql"
        assert "LIMIT 10" in query
        return payload["results"]["bindings"]

    monkeypatch.setattr(collectors_sparql, "execute_sparql", fake_execute)

    rows, warning = scripts.build_catalog_inventory.collect_sparql_inventory(
        "demo_sparql", source_cfg, "2026-04-11T12:00:00+00:00"
    )

    assert len(rows) == 2
    assert rows[0]["item_id"] == "https://example.test/dataset/alpha"
    assert rows[0]["item_name"] == "alpha"
    assert rows[0]["title"] == "Dataset Alpha"
    assert rows[0]["organization"] == "Ente demo"
    assert rows[0]["modified"] == "2026-04-10"
    assert rows[0]["distribution_url"] == "https://example.test/download/alpha.csv"
    assert rows[0]["distribution_count"] == 2
    assert rows[0]["format"] == "CSV, RDF_TURTLE"
    assert rows[0]["tags"] is None
    assert rows[0]["theme"] == "ENVI"
    assert rows[1]["item_name"] == "beta"

    assert warning is not None
    assert warning["type"] == "sparql_query_template"
    assert warning["query_name"] == "dcat_datasets"
    assert warning["bindings"] == 3
    assert warning["datasets"] == 2


class TestResourceUrlExtraction:
    """Tests for _resource_first_url, _landing_page, _distribution_url helpers."""

    def test_resource_first_url_returns_first_valid(self):
        item = {
            "resources": [
                {"url": None, "format": "xls"},
                {"url": "  http://example.com/file1.csv  ", "format": "csv"},
                {"url": "http://example.com/file2.pdf", "format": "pdf"},
            ]
        }
        assert collectors_ckan._resource_first_url(item) == "http://example.com/file1.csv"

    def test_resource_first_url_skips_empty_and_none(self):
        item = {
            "resources": [
                {"url": ""},
                {"url": None},
                {"url": "  "},
                {"url": "http://valid.it/file.xls"},
            ]
        }
        assert collectors_ckan._resource_first_url(item) == "http://valid.it/file.xls"

    def test_resource_first_url_returns_none_when_no_resources(self):
        assert collectors_ckan._resource_first_url({}) is None
        assert collectors_ckan._resource_first_url({"resources": []}) is None

    def test_landing_page_prefers_item_url_over_resource(self):
        item = {
            "url": "https://dati.it/dataset/123",
            "resources": [{"url": "http://download.it/file.csv"}],
        }
        assert collectors_ckan._landing_page(item) == "https://dati.it/dataset/123"

    def test_landing_page_falls_back_to_first_resource_url(self):
        item = {"resources": [{"url": "http://download.it/file.csv", "format": "csv"}]}
        assert collectors_ckan._landing_page(item) == "http://download.it/file.csv"

    def test_landing_page_returns_none_when_no_url_anywhere(self):
        assert collectors_ckan._landing_page({}) is None
        assert collectors_ckan._landing_page({"resources": []}) is None

    def test_distribution_url_picks_best_format(self):
        """Should prefer CSV over XLS, not just take the first resource."""
        item = {
            "url": "https://dati.it/dataset/123",
            "resources": [
                {"url": "http://download.it/file1.xls", "format": "xls"},
                {"url": "http://download.it/file2.csv", "format": "csv"},
            ],
        }
        assert collectors_ckan._distribution_url(item) == "http://download.it/file2.csv"

    def test_distribution_url_returns_none_when_no_resources(self):
        assert collectors_ckan._distribution_url({}) is None
        assert collectors_ckan._distribution_url({"resources": []}) is None


def test_extract_ckan_inventory_row_includes_landing_page_and_distribution_url():
    """extract_ckan_inventory_row should populate landing_page and distribution_url from resources."""
    item = {
        "id": "pkg-1",
        "name": "pkg-one",
        "title": "Test Dataset",
        "organization": {"title": "Test Org"},
        "tags": [{"name": "test"}],
        "notes": "Description",
        "url": "https://example.it/dataset/pkg-one",
        "resources": [
            {"url": "http://example.it/data.csv", "format": "csv"},
            {"url": "http://example.it/data.json", "format": "json"},
        ],
    }
    source_cfg = {
        "source_kind": "catalog",
        "protocol": "ckan",
        "base_url": "https://example.it/api",
    }
    row = collectors_ckan.extract_ckan_inventory_row(
        source_id="test_src",
        source_cfg=source_cfg,
        captured_at="2026-04-25T12:00:00+00:00",
        item=item,
        endpoint="https://example.it/api/package_show",
        ordinal=1,
        inventory_method="package_search",
    )
    assert row["landing_page"] == "https://example.it/dataset/pkg-one"
    assert row["distribution_url"] == "http://example.it/data.csv"
    assert row["format"] == "csv,json"


def test_extract_ckan_inventory_row_phantom_item_has_none_for_urls():
    """A phantom item (from package_list without enrichment) should have None for landing_page and distribution_url."""
    item = {"id": "123", "name": "123"}  # no title, no resources
    source_cfg = {
        "source_kind": "catalog",
        "protocol": "ckan",
        "base_url": "https://example.it/api",
    }
    row = collectors_ckan.extract_ckan_inventory_row(
        source_id="test_src",
        source_cfg=source_cfg,
        captured_at="2026-04-25T12:00:00+00:00",
        item=item,
        endpoint="https://example.it/api/package_list",
        ordinal=1,
        inventory_method="package_list",
    )
    assert row["landing_page"] is None
    assert row["distribution_url"] is None
    assert row["title"] is None


class TestErrorToStaleReason:
    """Unit tests per _error_to_stale_reason — funzione pura di mapping exception → tag."""

    @staticmethod
    def _call(exc: Exception) -> str:
        return scripts.build_catalog_inventory._error_to_stale_reason(exc)

    def test_500_internal_error(self):
        exc = Exception("HTTP 500 Internal Server Error at /api/dataflow")
        assert self._call(exc) == "source_500"

    def test_500_just_code(self):
        exc = Exception("500 Server Error")
        assert self._call(exc) == "source_500"

    def test_503_unavailable(self):
        exc = Exception("HTTP 503 Service Unavailable")
        assert self._call(exc) == "source_503"

    def test_429_rate_limit(self):
        exc = Exception("429 Client Error: Too Many Requests for url: https://example.test")
        assert self._call(exc) == "source_429"

    def test_403_forbidden(self):
        exc = Exception("403 Client Error: Forbidden for url: https://example.test")
        assert self._call(exc) == "source_403"

    def test_timeout_connect(self):
        exc = Exception("ConnectTimeoutError: Connection timed out after 30s")
        assert self._call(exc) == "timeout"

    def test_timeout_read(self):
        exc = Exception("ReadTimeout: Connection timed out")
        assert self._call(exc) == "timeout"

    def test_ssl_error(self):
        exc = Exception("SSLError: [SSL: SSLV3_ALERT_HANDSHAKE_FAILURE]")
        assert self._call(exc) == "ssl_error"

    def test_ssl_tls_error(self):
        exc = Exception("TLS negotiation failed")
        assert self._call(exc) == "ssl_error"

    def test_connection_error(self):
        exc = Exception("ConnectionError: Failed to establish connection")
        assert self._call(exc) == "connection_error"

    def test_dns_resolution_error(self):
        exc = Exception("Name or service not known: dati.example.gov.it")
        assert self._call(exc) == "dns_error"

    def test_dns_resolution(self):
        exc = Exception("ResolutionError: Could not resolve host")
        assert self._call(exc) == "dns_error"

    def test_unknown_fallback(self):
        exc = Exception("Something completely unexpected")
        assert self._call(exc) == "unknown"


class TestScanAreaPagesPagination:
    """Tests for _scan_area_pages with page_url_template (pagination)."""

    def test_page_url_template_stops_on_empty_page(self, monkeypatch):
        """Collector stops when a page has no links at all (empty HTML, no <a> tags)."""
        fake = FakeHttpClient()
        fake.responses["https://example.com/data?page=0"] = HttpResult(
            response=fake_response(
                200,
                text='<a href="https://docs.example.com/file1.csv">file1.csv</a>',
                headers={"content-type": "text/html"},
            ),
            err=None,
            ssl_fallback_used=None,
        )
        fake.responses["https://example.com/data?page=1"] = HttpResult(
            response=fake_response(
                200,
                text='<a href="https://docs.example.com/file2.csv">file2.csv</a>',
                headers={"content-type": "text/html"},
            ),
            err=None,
            ssl_fallback_used=None,
        )
        fake.responses["https://example.com/data?page=2"] = HttpResult(
            response=fake_response(
                200,
                text="<html><body><p>No results</p></body></html>",
                headers={"content-type": "text/html"},
            ),
            err=None,
            ssl_fallback_used=None,
        )
        monkeypatch.setattr(html_collector, "HttpClient", lambda **kw: fake)

        rows, scan_params = html_collector._scan_area_pages(
            area_pages=[],
            topic_hint=None,
            source_id="test_source",
            base_url="https://example.com",
            page_delay=0,
            page_url_template="https://example.com/data?page={page}",
            page_start=0,
            page_max=10,
            page_stop_on_empty=True,
        )

        # page 0 (links) + page 1 (links) + page 2 (empty, stop) = 3 pages scanned
        assert scan_params["area_pages_scanned"] == 3
        assert scan_params["method"] == "csv_magnet_area_pages_paginated"
        assert len(rows) == 2
        urls = {r["url"] for r in rows}
        assert urls == {"https://docs.example.com/file1.csv", "https://docs.example.com/file2.csv"}

    def test_page_url_template_continues_when_all_links_are_duplicates(self, monkeypatch):
        """Collector continues past pages where all links are duplicates of previous pages."""
        fake = FakeHttpClient()
        fake.responses["https://example.com/data?page=0"] = HttpResult(
            response=fake_response(
                200,
                text='<a href="https://docs.example.com/file1.csv">file1.csv</a>',
                headers={"content-type": "text/html"},
            ),
            err=None,
            ssl_fallback_used=None,
        )
        fake.responses["https://example.com/data?page=1"] = HttpResult(
            response=fake_response(
                200,
                text='<a href="https://docs.example.com/file1.csv">file1.csv</a>',
                headers={"content-type": "text/html"},
            ),
            err=None,
            ssl_fallback_used=None,
        )
        fake.responses["https://example.com/data?page=2"] = HttpResult(
            response=fake_response(
                200,
                text='<a href="https://docs.example.com/file2.csv">file2.csv</a>',
                headers={"content-type": "text/html"},
            ),
            err=None,
            ssl_fallback_used=None,
        )
        fake.responses["https://example.com/data?page=3"] = HttpResult(
            response=fake_response(
                200, text="<html><body></body></html>", headers={"content-type": "text/html"}
            ),
            err=None,
            ssl_fallback_used=None,
        )
        monkeypatch.setattr(html_collector, "HttpClient", lambda **kw: fake)

        rows, scan_params = html_collector._scan_area_pages(
            area_pages=[],
            topic_hint=None,
            source_id="test_source",
            base_url="https://example.com",
            page_delay=0,
            page_url_template="https://example.com/data?page={page}",
            page_start=0,
            page_max=10,
            page_stop_on_empty=True,
        )

        # page 0 (links) + page 1 (duplicates, continue) + page 2 (new links) + page 3 (empty, stop) = 4
        assert scan_params["area_pages_scanned"] == 4
        assert len(rows) == 2

    def test_page_url_template_respects_page_max(self, monkeypatch):
        """Collector stops at page_max even if pages still have links."""
        fake = FakeHttpClient()
        for i in range(3):
            fake.responses[f"https://example.com/data?page={i}"] = HttpResult(
                response=fake_response(
                    200,
                    text=f'<a href="https://docs.example.com/file{i}.csv">file.csv</a>',
                    headers={"content-type": "text/html"},
                ),
                err=None,
                ssl_fallback_used=None,
            )
        monkeypatch.setattr(html_collector, "HttpClient", lambda **kw: fake)

        rows, scan_params = html_collector._scan_area_pages(
            area_pages=[],
            topic_hint=None,
            source_id="test_source",
            base_url="https://example.com",
            page_delay=0,
            page_url_template="https://example.com/data?page={page}",
            page_start=0,
            page_max=3,
            page_stop_on_empty=True,
        )

        # Should have scanned exactly page_max pages
        assert scan_params["area_pages_scanned"] == 3
        assert len(rows) == 3

    def test_robots_disallow_skips_area_page(self, monkeypatch):
        """Le area page vietate da robots.txt non vengono fetchate."""
        from scripts.collectors.robots import RobotsGuard

        fake = FakeHttpClient()
        fake.responses["https://example.com/robots.txt"] = HttpResult(
            response=fake_response(200, text="User-agent: *\nDisallow: /bloccato\n"),
            err=None,
        )
        fake.responses["https://example.com/libero"] = HttpResult(
            response=fake_response(
                200,
                text='<a href="https://docs.example.com/file.csv">file.csv</a>',
                headers={"content-type": "text/html"},
            ),
            err=None,
        )
        # Se la guardia sbagliasse, il fetch della pagina bloccata esploderebbe:
        # il FakeHttpClient non ha una risposta registrata per quell'URL.
        monkeypatch.setattr(html_collector, "HttpClient", lambda **kw: fake)

        rows, scan_params = html_collector._scan_area_pages(
            area_pages=["https://example.com/bloccato", "https://example.com/libero"],
            topic_hint=None,
            source_id="test_source",
            base_url="https://example.com",
            page_delay=0,
            robots=RobotsGuard(client_factory=lambda **kw: fake),
        )

        assert scan_params["robots_skipped"] == 1
        assert len(rows) == 1
        assert rows[0]["url"] == "https://docs.example.com/file.csv"

    def test_robots_disallow_stops_pagination(self, monkeypatch):
        """Con page_url_template una pagina vietata ferma l'enumerazione."""
        from scripts.collectors.robots import RobotsGuard

        fake = FakeHttpClient()
        fake.responses["https://example.com/robots.txt"] = HttpResult(
            response=fake_response(200, text="User-agent: *\nDisallow: /data\n"),
            err=None,
        )
        monkeypatch.setattr(html_collector, "HttpClient", lambda **kw: fake)

        rows, scan_params = html_collector._scan_area_pages(
            area_pages=[],
            topic_hint=None,
            source_id="test_source",
            base_url="https://example.com",
            page_delay=0,
            page_url_template="https://example.com/data?page={page}",
            page_max=5,
            robots=RobotsGuard(client_factory=lambda **kw: fake),
        )

        assert rows == []
        assert scan_params["robots_skipped"] == 1
        assert scan_params["area_pages_scanned"] == 0


class TestContentTypeProbe:
    """Test che Content-Type probe ricalcoli by_format nella summary."""

    def test_probe_updates_by_format_in_summary(self, monkeypatch):
        """Dopo il probe, by_format deve riflettere i formati aggiornati, non quelli pre-probe."""
        fake = FakeHttpClient()
        fake.responses["https://example.test/data?page=0"] = HttpResult(
            response=fake_response(
                200,
                text='<a href="https://example.test/data.zip">data</a>',
                headers={"content-type": "text/html"},
            ),
            err=None,
            ssl_fallback_used=None,
        )
        # Il collector fa anche una GET alla base_url per l'area page iniziale
        fake.responses["https://example.test"] = HttpResult(
            response=fake_response(
                200,
                text='<a href="https://example.test/data.zip">data</a>',
                headers={"content-type": "text/html"},
            ),
            err=None,
            ssl_fallback_used=None,
        )
        monkeypatch.setattr(html_collector, "HttpClient", lambda **kw: fake)

        # Monkeypatch probe_url_headers per simulare che data.zip sia in realtà CSV
        original_probe = html_collector.probe_url_headers

        def fake_probe(url, *, timeout=5, **kw):
            if url == "https://example.test/data.zip":
                return {"content_type": "text/csv", "content_disposition": None, "status_code": 200}
            return original_probe(url, timeout=timeout, **kw)

        monkeypatch.setattr(html_collector, "probe_url_headers", fake_probe)

        source_cfg = {
            "source_kind": "catalog",
            "protocol": "html",
            "base_url": "https://example.test",
            "html_portal": {
                "probe_content_type": True,
                "delay_seconds": 0,
            },
        }

        result = html_collector.collect("test_probe", source_cfg, "2026-05-17T12:00:00+00:00")

        # La riga deve avere format=CSV (aggiornato dal probe)
        row_formats = {r.get("format") for r in result.rows}
        assert "CSV" in row_formats, f"Formato non aggiornato dal probe: {row_formats}"

        # by_format nella summary deve riflettere il formato aggiornato
        bf = result.summary.get("by_format", {})
        assert "CSV" in bf, f"by_format non contiene CSV dopo probe: {bf}"
        assert "ZIP" not in bf, f"by_format contiene ancora ZIP pre-probe: {bf}"


@pytest.mark.skip(reason="SPARQL collector riscritto — mock da aggiornare")
def test_collect_named_graphs_inventory(monkeypatch):
    """_collect_named_graphs con discover/infer mockati."""
    source_cfg = {
        "source_kind": "catalog",
        "protocol": "sparql",
        "base_url": "https://example.test/sparql",
        "sparql": {
            "endpoint_url": "https://example.test/sparql",
            "inventory_mode": "named_graphs",
            "graph_uri_prefix": "http://dati.test.it/",
            "graph_uri_blacklist": ["localhost"],
            "enrich_schema": True,
            "schema_predicate_limit": 5,
            "timeout_seconds": 30,
        },
    }

    fake_graphs = [
        "http://dati.test.it/composizione/19",
        "http://dati.test.it/ddl/19",
        "http://localhost/internal",
    ]
    fake_schema = [
        {"pred": "http://ex.org/name", "compact_name": "name", "count": 100},
        {"pred": "http://ex.org/age", "compact_name": "age", "count": 50},
    ]

    def mock_discover(endpoint, **kw):
        assert endpoint == "https://example.test/sparql"
        return [g for g in fake_graphs if "localhost" not in g]

    def mock_infer(endpoint, graph_uri, **kw):
        assert endpoint == "https://example.test/sparql"
        return fake_schema

    monkeypatch.setattr(collectors_sparql, "discover_named_graphs", mock_discover)
    monkeypatch.setattr(collectors_sparql, "infer_graph_schema", mock_infer)

    result = collectors_sparql._collect_named_graphs(
        "dati_test",
        source_cfg,
        "2026-05-31T12:00:00+00:00",
    )

    assert len(result.rows) == 2
    assert result.rows[0]["item_id"] == "http://dati.test.it/composizione/19"
    assert result.rows[0]["title"] == "Composizione \u2014 Legislatura 19"
    assert result.rows[1]["item_id"] == "http://dati.test.it/ddl/19"
    assert result.rows[1]["title"] == "Ddl \u2014 Legislatura 19"
    assert result.rows[0]["tags"] is not None
    assert "name(100)" in result.rows[0]["tags"]
    assert result.summary["graphs"] == 2


class TestScanSitemap:
    """Tests for _scan_sitemap_pages with mocked HTTP."""

    def test_basic_sitemap_scan(self, monkeypatch):
        """_scan_sitemap_pages campiona pagine e produce righe."""
        import scripts.collectors.html as html_collector

        # Mock HttpClient per tornare HTML con link CSV
        fake = FakeHttpClient()
        fake.responses["https://example.gov.it/dataset/1"] = HttpResult(
            response=fake_response(
                200,
                text='<a href="https://example.gov.it/data/file1.csv">CSV1</a>',
                headers={"content-type": "text/html"},
            ),
            err=None,
            ssl_fallback_used=None,
        )
        fake.responses["https://example.gov.it/dataset/2"] = HttpResult(
            response=fake_response(
                200,
                text='<a href="https://example.gov.it/data/file2.xlsx">XLSX1</a>',
                headers={"content-type": "text/html"},
            ),
            err=None,
            ssl_fallback_used=None,
        )
        monkeypatch.setattr(html_collector, "HttpClient", lambda **kw: fake)

        rows, scan_params = html_collector._scan_sitemap_pages(
            [
                "https://example.gov.it/dataset/1",
                "https://example.gov.it/dataset/2",
                "https://example.gov.it/other/3",  # non matcha dataset_signals
            ],
            "test_topic",
            "test_source",
            "https://example.gov.it",
            sample_pages=10,
            page_delay=0,
        )

        assert len(rows) == 2
        assert scan_params["method"] == "csv_magnet_sitemap_sample"
        assert scan_params["total_pages"] == 2  # solo 2 matchano dataset_signals
        assert scan_params["pages_probed"] == 2
        assert scan_params["pages_sampled"] == 2
        urls = [r["distribution_url"] for r in rows]
        assert "https://example.gov.it/data/file1.csv" in urls
        assert "https://example.gov.it/data/file2.xlsx" in urls

    def test_sitemap_empty_dataset_pages(self, monkeypatch):
        """_scan_sitemap_pages restituisce errore se nessuna dataset page."""
        import scripts.collectors.html as html_collector

        rows, scan_params = html_collector._scan_sitemap_pages(
            [
                "https://example.gov.it/about",
                "https://example.gov.it/contact",
            ],
            None,
            "test_source",
            "https://example.gov.it",
            page_delay=0,
        )

        assert len(rows) == 0
        assert "error" in scan_params
        assert "no dataset pages found" in scan_params["error"]

    def test_sitemap_fetch_failure(self, monkeypatch):
        """_scan_sitemap_pages con lista vuota → errore."""
        import scripts.collectors.html as html_collector

        rows, scan_params = html_collector._scan_sitemap_pages(
            [],
            None,
            "test_source",
            "https://example.gov.it",
            page_delay=0,
        )

        assert len(rows) == 0
        assert "error" in scan_params
        assert "no dataset pages found" in scan_params["error"]


def test_collect_source_falls_back_to_inventory_max_concurrency(monkeypatch) -> None:
    """Il limite può arrivare da inventory.max_concurrency, non solo source_check."""

    class _Result:
        rows = [{"source_id": "demo"}]
        warning = None
        summary = None

    monkeypatch.setattr(
        "scripts.collectors.dispatch",
        lambda source_id, source_cfg, captured_at: _Result(),
    )

    _, rows, _, _, err, _ = scripts.build_catalog_inventory._collect_source(
        "demo",
        {"inventory": {"max_concurrency": 3}},
        "2026-11-06T00:00:00+00:00",
    )

    assert err is None
    assert rows[0]["max_concurrency"] == 3


def test_collect_source_carries_skip_item_validation(monkeypatch) -> None:
    """Il flag catalog-only arriva alle righe di inventory."""

    class _Result:
        rows = [{"source_id": "demo"}]
        warning = None
        summary = None

    monkeypatch.setattr(
        "scripts.collectors.dispatch",
        lambda source_id, source_cfg, captured_at: _Result(),
    )

    _, rows, _, _, err, _ = scripts.build_catalog_inventory._collect_source(
        "demo",
        {"source_check": {"skip_item_validation": True}},
        "2026-11-06T00:00:00+00:00",
    )

    assert err is None
    assert rows[0]["skip_item_validation"] is True


class TestPreservedInventory:
    """Il merge dell'inventory non deve trattenere fonti rimosse dal registry."""

    @staticmethod
    def _existing() -> pd.DataFrame:
        return pd.DataFrame(
            [
                {"source_id": "aci", "item_id": "1"},
                {"source_id": "dati_cultura", "item_id": "9"},
                {"source_id": "inps", "item_id": "2"},
            ]
        )

    def test_full_run_drops_sources_removed_from_registry(self) -> None:
        preserved = scripts.build_catalog_inventory._preserved_inventory(
            self._existing(),
            this_run_sources={"aci"},
            registry_keys={"aci", "inps"},
            filtered=False,
        )
        assert sorted(preserved["source_id"]) == ["inps"]

    def test_filtered_run_preserves_sources_outside_registry(self) -> None:
        preserved = scripts.build_catalog_inventory._preserved_inventory(
            self._existing(),
            this_run_sources={"aci"},
            registry_keys={"aci", "inps"},
            filtered=True,
        )
        assert sorted(preserved["source_id"]) == ["dati_cultura", "inps"]

    def test_report_entry_dropped_for_removed_source(self) -> None:
        assert (
            scripts.build_catalog_inventory._keep_report_entry(
                "dati_cultura", registry_keys={"aci"}, filtered=False
            )
            is False
        )
        assert (
            scripts.build_catalog_inventory._keep_report_entry(
                "dati_cultura", registry_keys={"aci"}, filtered=True
            )
            is True
        )


class TestRobotsBlockedSource:
    """robots.txt che blocca tutto non deve svuotare l'inventory."""

    def test_detects_all_blocked_from_summary(self) -> None:
        assert scripts.build_catalog_inventory._robots_blocked({"robots_skipped": 6}) is True
        assert (
            scripts.build_catalog_inventory._robots_blocked(
                {"message": "robots.txt disallows homepage"}
            )
            is True
        )

    def test_ignores_empty_catalog(self) -> None:
        assert scripts.build_catalog_inventory._robots_blocked(None) is False
        assert scripts.build_catalog_inventory._robots_blocked({}) is False
        assert scripts.build_catalog_inventory._robots_blocked({"total_links_estimate": 0}) is False

    def test_robots_blocked_preserves_old_rows_as_stale(self) -> None:
        existing = pd.DataFrame(
            [
                {"source_id": "demo", "item_id": "1", "source_status": "active"},
                {"source_id": "altro", "item_id": "2", "source_status": "active"},
            ]
        )
        stale = scripts.build_catalog_inventory._stale_rows(existing, "demo", "robots_disallow")
        assert len(stale) == 1
        assert stale[0]["item_id"] == "1"
        assert stale[0]["source_status"] == "stale"
        assert stale[0]["stale_reason"] == "robots_disallow"

    def test_stale_rows_empty_when_nothing_to_preserve(self) -> None:
        existing = pd.DataFrame([{"source_id": "altro", "item_id": "2"}])
        assert scripts.build_catalog_inventory._stale_rows(existing, "demo", "x") == []
        assert scripts.build_catalog_inventory._stale_rows(None, "demo", "x") == []


class TestDemotedAndEmptySources:
    """Demotion e collector vuoti non devono né costare probe né perdere dati."""

    def test_mark_demoted_stale_only_touches_radar_only(self) -> None:
        preserved = pd.DataFrame(
            [
                {"source_id": "aci", "item_id": "1", "source_status": "active"},
                {"source_id": "agcm", "item_id": "2", "source_status": "active"},
            ]
        )
        registry = {
            "aci": {"observation_mode": "catalog-watch"},
            "agcm": {"observation_mode": "radar-only"},
        }
        out = scripts.build_catalog_inventory._mark_demoted_stale(preserved, registry)
        row = out.set_index("source_id")
        assert row.loc["aci", "source_status"] == "active"
        assert row.loc["agcm", "source_status"] == "stale"
        assert (
            row.loc["agcm", "stale_reason"]
            == scripts.build_catalog_inventory.STALE_REASON_NOT_CATALOG_WATCH
        )

    def test_mark_demoted_stale_noop_when_nothing_demoted(self) -> None:
        preserved = pd.DataFrame([{"source_id": "aci", "item_id": "1"}])
        out = scripts.build_catalog_inventory._mark_demoted_stale(
            preserved, {"aci": {"observation_mode": "catalog-watch"}}
        )
        assert out.equals(preserved)

    def test_has_previous_rows(self) -> None:
        existing = pd.DataFrame([{"source_id": "noipa_sparql", "item_id": "x"}])
        assert scripts.build_catalog_inventory._has_previous_rows(existing, "noipa_sparql") is True
        assert scripts.build_catalog_inventory._has_previous_rows(existing, "altro") is False
        assert scripts.build_catalog_inventory._has_previous_rows(None, "x") is False


def test_main_preserves_explicit_rows_with_real_reason(tmp_path, monkeypatch) -> None:
    """Un errore che scrive un motivo di quarantena non deve perdere righe attribuibili.

    Riproduce ADM/ACI del 2026-12-03: 429 su package_search, righe precedenti
    esplicite. Devono restare stale con `source_429`, non `unscoped_fallback`.
    """
    import sys

    previous = pd.DataFrame(
        [
            {
                "source_id": "demo_ckan",
                "item_id": f"ds-{i}",
                "title": f"Dataset {i}",
                "format": "CSV",
                "source_status": "active",
                "stale_reason": None,
                "scope_status": "explicit",
                "fallback_used": False,
                "inventory_method": "package_search",
                "last_successful_fetch": "2026-12-02T23:50:23+00:00",
                "captured_at": "2026-12-02T23:50:23+00:00",
            }
            for i in range(2)
        ]
    )
    previous.to_parquet(tmp_path / "catalog_inventory_latest.parquet", index=False)

    monkeypatch.setattr(
        scripts.build_catalog_inventory,
        "load_registry",
        lambda *a, **k: {
            "demo_ckan": {
                "protocol": "ckan",
                "base_url": "https://example.test/api",
                "source_kind": "catalog",
                "observation_mode": "catalog-watch",
                "inventory": {},
            }
        },
    )

    def boom(source_id, cfg, captured_at):
        raise RuntimeError("429 Client Error: Too Many Requests")

    monkeypatch.setattr(scripts.build_catalog_inventory, "dispatch_source", boom)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "build_catalog_inventory.py",
            "--out-dir",
            str(tmp_path),
            "--source-ids",
            "demo_ckan",
            "--workers",
            "1",
        ],
    )

    scripts.build_catalog_inventory.main()

    df = pd.read_parquet(tmp_path / "catalog_inventory_latest.parquet")
    assert len(df) == 2
    assert set(df["source_status"]) == {"stale"}
    assert set(df["stale_reason"]) == {"source_429"}
    assert set(df["scope_status"]) == {"explicit"}


@pytest.mark.parametrize(
    "scope, fallback, fq, expected",
    [
        ("explicit", False, "organization:demo", False),
        ("unscoped", True, None, True),
        ("unscoped", False, None, False),
        (None, None, "organization:demo", True),
        (None, None, None, False),
    ],
)
def test_previous_rows_unattributable(scope, fallback, fq, expected) -> None:
    """Solo le righe non attribuibili tornano in quarantena su CkanScopeError."""
    row = {"source_id": "demo_ckan"}
    if scope is not None:
        row["scope_status"] = scope
        row["fallback_used"] = fallback
    cfg = {"inventory": {"fq": fq}} if fq else {"inventory": {}}
    result = scripts.build_catalog_inventory._previous_rows_unattributable(
        pd.DataFrame([row]), "demo_ckan", cfg
    )
    assert result is expected


def test_main_quarantines_unattributable_rows_on_ckan_scope_error(tmp_path, monkeypatch) -> None:
    """Fallback non verificato + CkanScopeError → quarantena, non stale visibile."""
    import sys

    from scripts.collectors.ckan import CkanScopeError

    previous = pd.DataFrame(
        [
            {
                "source_id": "demo_ckan",
                "item_id": "ds-1",
                "title": "Dataset 1",
                "format": "CSV",
                "source_status": "active",
                "stale_reason": None,
                "scope_status": "unscoped",
                "fallback_used": True,
                "inventory_method": "package_list",
                "last_successful_fetch": "2026-12-02T23:50:23+00:00",
                "captured_at": "2026-12-02T23:50:23+00:00",
            }
        ]
    )
    previous.to_parquet(tmp_path / "catalog_inventory_latest.parquet", index=False)

    monkeypatch.setattr(
        scripts.build_catalog_inventory,
        "load_registry",
        lambda *a, **k: {
            "demo_ckan": {
                "protocol": "ckan",
                "base_url": "https://example.test/api",
                "source_kind": "catalog",
                "observation_mode": "catalog-watch",
                "inventory": {"fq": "organization:demo"},
            }
        },
    )

    def boom(source_id, cfg, captured_at):
        raise CkanScopeError("CKAN demo_ckan: package_search failed")

    monkeypatch.setattr(scripts.build_catalog_inventory, "dispatch_source", boom)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "build_catalog_inventory.py",
            "--out-dir",
            str(tmp_path),
            "--source-ids",
            "demo_ckan",
            "--workers",
            "1",
        ],
    )

    scripts.build_catalog_inventory.main()

    df = pd.read_parquet(tmp_path / "catalog_inventory_latest.parquet")
    assert set(df["stale_reason"]) == {"unscoped_fallback"}
    assert set(df["source_status"]) == {"stale"}


def test_main_classifies_html_fetch_error(tmp_path, monkeypatch) -> None:
    """Un fetch HTML fallito è error/source_403, non empty_result."""
    import json
    import sys

    from scripts.collectors.base import CollectorResult

    previous = pd.DataFrame(
        [
            {
                "source_id": "demo_html",
                "item_id": "ds-1",
                "title": "Dataset 1",
                "format": "CSV",
                "source_status": "active",
                "stale_reason": None,
                "last_successful_fetch": "2026-12-02T23:50:23+00:00",
                "captured_at": "2026-12-02T23:50:23+00:00",
            }
        ]
    )
    previous.to_parquet(tmp_path / "catalog_inventory_latest.parquet", index=False)

    monkeypatch.setattr(
        scripts.build_catalog_inventory,
        "load_registry",
        lambda *a, **k: {
            "demo_html": {
                "protocol": "html",
                "base_url": "https://ex.it/open-data",
                "source_kind": "catalog",
                "observation_mode": "catalog-watch",
            }
        },
    )

    def fake_dispatch(source_id, cfg, captured_at):
        return CollectorResult(
            rows=[],
            summary={
                "type": "csv_magnet",
                "method": "csv_magnet_area_pages_direct",
                "fetch_errors": [
                    {"url": "https://ex.it/open-data", "http_code": 403, "error": "no response"}
                ],
            },
        )

    monkeypatch.setattr(scripts.build_catalog_inventory, "dispatch_source", fake_dispatch)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "build_catalog_inventory.py",
            "--out-dir",
            str(tmp_path),
            "--source-ids",
            "demo_html",
            "--workers",
            "1",
        ],
    )

    scripts.build_catalog_inventory.main()

    df = pd.read_parquet(tmp_path / "catalog_inventory_latest.parquet")
    report = json.loads((tmp_path / "catalog_inventory_report.json").read_text())
    assert set(df["stale_reason"]) == {"source_403"}
    assert set(df["source_status"]) == {"stale"}
    assert report["sources"]["demo_html"]["status"] == "error"
    assert report["sources"]["demo_html"]["fetch_errors"][0]["http_code"] == 403
