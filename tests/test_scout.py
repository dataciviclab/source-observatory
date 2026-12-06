"""Scout di un URL non registrato: detection, conteggio, stub di registry."""

from __future__ import annotations

import pytest

from scripts.scout import (
    ScoutResult,
    detect_protocol,
    registry_stub,
    scout_url,
    sdmx_catalog_url,
    suggest_source_id,
)
from scripts.source_cli import main

pytestmark = pytest.mark.pure_unit


class TestPureHelpers:
    @pytest.mark.parametrize(
        ("url", "expected"),
        [
            ("https://opendata.comune.bologna.it/", "comune_bologna"),
            ("https://www.dati.gov.it/opendata", "dati"),
            ("https://sdmx.oecd.org/public/rest", "sdmx_oecd"),
            ("", "nuova_fonte"),
        ],
    )
    def test_suggest_source_id(self, url: str, expected: str) -> None:
        assert suggest_source_id(url) == expected

    def test_sdmx_catalog_url_adds_dataflow(self) -> None:
        assert (
            sdmx_catalog_url("https://sdmx.oecd.org/public/rest")
            == "https://sdmx.oecd.org/public/rest/dataflow/all"
        )

    def test_sdmx_catalog_url_keeps_existing(self) -> None:
        url = "https://esploradati.istat.it/SDMXWS/rest/dataflow/IT1"
        assert sdmx_catalog_url(url) == url

    @pytest.mark.parametrize(
        ("url", "ct", "expected"),
        [
            ("https://x.it/api/3/action/package_list", "json", "ckan"),
            ("https://sdmx.example.org/public/rest", "application/xml", "sdmx"),
            ("https://x.it/sparql", "text/html", "sparql"),
            ("https://x.it/dati/bilancio.csv", "text/html", "file"),
            ("https://x.it/opendata", "text/html", None),
        ],
    )
    def test_detect_protocol(self, url: str, ct: str, expected: str | None) -> None:
        assert detect_protocol(url, ct) == expected


class TestRegistryStub:
    def test_html_stub_has_area_pages(self) -> None:
        result = ScoutResult(
            url="https://www.dt.mef.gov.it/it/debito_pubblico/dati_statistici/",
            status="GREEN",
            http_code="200",
            protocol="html",
            source_id_hint="dt_mef",
        )
        stub = registry_stub(result, today="2026-12-05")
        assert "protocol: html" in stub
        assert "observation_mode: catalog-watch" in stub
        assert "area_pages:" in stub
        assert "2026-12-05" in stub
        assert "unknown" in stub

    def test_unsupported_protocol_has_no_stub(self) -> None:
        result = ScoutResult(
            url="https://opendata.comune.bologna.it/",
            status="GREEN",
            http_code="200",
            protocol="opendatasoft",
            source_id_hint="comune_bologna",
        )
        assert registry_stub(result) == ""


class TestScoutUrl:
    def _probe(self, monkeypatch: pytest.MonkeyPatch, content_type: str | None) -> None:
        from scripts.engine.probe import ProbeResult

        monkeypatch.setattr(
            "scripts.scout.probe_url",
            lambda url, user_agent=None, timeout=None: ProbeResult(
                status="GREEN", http_code="200", content_type=content_type
            ),
        )

    def test_html_counts_links(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._probe(monkeypatch, "text/html; charset=utf-8")
        monkeypatch.setattr("scripts.scout.probe_ckan", lambda *a, **k: None)
        monkeypatch.setattr("scripts.scout.probe_opendatasoft", lambda *a, **k: None)
        monkeypatch.setattr(
            "scripts.scout._collect",
            lambda sid, cfg, timeout: {
                "outcome": "ok",
                "rows": [
                    {"title": "A", "format": "CSV", "distribution_url": "https://x/a.csv"},
                    {"title": "B", "format": "XLS", "distribution_url": "https://x/b.xls"},
                    {"title": "C", "format": "CSV", "distribution_url": "https://x/c.csv"},
                ],
            },
        )

        result = scout_url("https://example.gov.it/opendata")
        assert result.protocol == "html"
        assert result.collector == "html"
        assert result.items == 3
        assert result.formats == {"CSV": 2, "XLS": 1}
        assert "protocol: html" in result.registry_stub

    def test_ckan_detected_from_portal_root(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._probe(monkeypatch, "text/html")
        monkeypatch.setattr(
            "scripts.scout.probe_ckan",
            lambda *a, **k: {"endpoint": "https://x/api/3/action", "count": 70, "sample": []},
        )
        result = scout_url("https://dati.example.gov.it")
        assert result.protocol == "ckan"
        assert result.items == 70
        assert "protocol: ckan" in result.registry_stub

    def test_opendatasoft_is_reported_without_stub(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._probe(monkeypatch, "text/html")
        monkeypatch.setattr("scripts.scout.probe_ckan", lambda *a, **k: None)
        monkeypatch.setattr(
            "scripts.scout.probe_opendatasoft",
            lambda *a, **k: {"endpoint": "e", "count": 679, "sample": []},
        )
        result = scout_url("https://opendata.comune.bologna.it/")
        assert result.protocol == "opendatasoft"
        assert result.items == 679
        assert result.registry_stub == ""

    def test_red_probe_stops(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from scripts.engine.probe import ProbeResult

        monkeypatch.setattr(
            "scripts.scout.probe_url",
            lambda url, user_agent=None, timeout=None: ProbeResult(
                status="RED", http_code="503", note="down"
            ),
        )
        result = scout_url("https://down.example.it")
        assert result.status == "RED"
        assert result.protocol is None
        assert result.note == "down"

    def test_file_url_points_to_preview(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._probe(monkeypatch, "text/csv")
        result = scout_url("https://example.gov.it/dati/bilancio.csv")
        assert result.protocol == "file"
        assert result.registry_stub == ""
        assert "toolkit preview" in (result.note or "")

    def test_collector_timeout_has_no_stub(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._probe(monkeypatch, "text/html")
        monkeypatch.setattr("scripts.scout.probe_ckan", lambda *a, **k: None)
        monkeypatch.setattr("scripts.scout.probe_opendatasoft", lambda *a, **k: None)
        monkeypatch.setattr(
            "scripts.scout._collect",
            lambda sid, cfg, timeout: {
                "outcome": "timeout",
                "rows": [],
                "error": "timed out",
                "reason": "timeout",
            },
        )
        result = scout_url("https://slow.example.gov.it/opendata")
        assert result.status == "RED"
        assert result.items == 0
        assert result.registry_stub == ""

    def test_html_empty_has_no_stub(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._probe(monkeypatch, "text/html")
        monkeypatch.setattr("scripts.scout.probe_ckan", lambda *a, **k: None)
        monkeypatch.setattr("scripts.scout.probe_opendatasoft", lambda *a, **k: None)
        monkeypatch.setattr(
            "scripts.scout._collect",
            lambda sid, cfg, timeout: {
                "outcome": "empty",
                "rows": [],
                "reason": "empty_result",
            },
        )
        result = scout_url("https://example.gov.it/opendata")
        assert result.items == 0
        assert result.registry_stub == ""
        assert "sottopagine" in (result.note or "")

    def test_timeout_reaches_probe(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from scripts.engine.probe import ProbeResult

        seen: dict[str, int | None] = {}

        def fake_probe(url: str, user_agent: str | None = None, timeout: int | None = None):
            seen["timeout"] = timeout
            return ProbeResult(status="GREEN", http_code="200", content_type="text/html")

        monkeypatch.setattr("scripts.scout.probe_url", fake_probe)
        monkeypatch.setattr("scripts.scout.probe_ckan", lambda *a, **k: None)
        monkeypatch.setattr("scripts.scout.probe_opendatasoft", lambda *a, **k: None)
        monkeypatch.setattr(
            "scripts.scout._collect",
            lambda sid, cfg, timeout: {"outcome": "ok", "rows": [{"format": "CSV"}]},
        )
        scout_url("https://example.gov.it/opendata", timeout=7)
        assert seen["timeout"] == 7

    def test_json_shape(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import json

        from scripts.scout import to_json

        self._probe(monkeypatch, "text/html")
        monkeypatch.setattr("scripts.scout.probe_ckan", lambda *a, **k: None)
        monkeypatch.setattr("scripts.scout.probe_opendatasoft", lambda *a, **k: None)
        monkeypatch.setattr(
            "scripts.scout._collect",
            lambda sid, cfg, timeout: {"outcome": "ok", "rows": [{"format": "CSV"}]},
        )
        payload = json.loads(to_json(scout_url("https://example.gov.it/opendata")))
        assert set(payload) == {
            "url",
            "status",
            "http_code",
            "content_type",
            "final_url",
            "protocol",
            "collector",
            "items",
            "formats",
            "sample",
            "note",
            "source_id_hint",
            "registry_stub",
        }
        assert payload["items"] == 1

    def test_cli_output(self, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
        def fake_scout(url: str, timeout: int = 60) -> ScoutResult:
            return ScoutResult(
                url=url,
                status="GREEN",
                http_code="200",
                protocol="html",
                collector="html",
                items=7,
                formats={"CSV": 7},
                source_id_hint="example",
            )

        monkeypatch.setattr("scripts.scout.scout_url", fake_scout)
        rc = main(["scout", "https://example.gov.it/opendata"])
        out = capsys.readouterr().out
        assert rc == 0
        assert "protocollo: html" in out
        assert "item:       7" in out
