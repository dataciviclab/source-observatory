"""Test per le primitive di probe del motore (``scripts.engine.probe``).

Stavano in ``tests/test_radar_check.py``: il probe è usato da entrambi i ruoli
(radar centrale + ``health`` del catalog per-repo), quindi ora è una primitiva
del motore e i suoi test vivono con lui.
"""

from __future__ import annotations

import pytest
from lab_connectors.http import HttpFallbackError, HttpResult
from lab_connectors.testing import FakeHttpClient, fake_response

import scripts.engine.probe as probe

pytestmark = pytest.mark.contract


class TestClassify:
    def test_classify_response_green(self) -> None:
        assert probe.classify_response(200) == "GREEN"
        assert probe.classify_response(201) == "GREEN"
        assert probe.classify_response(301) == "GREEN"
        assert probe.classify_response(302) == "GREEN"

    def test_classify_response_yellow(self) -> None:
        assert probe.classify_response(400) == "YELLOW"
        assert probe.classify_response(404) == "YELLOW"
        assert probe.classify_response(403) == "YELLOW"

    def test_classify_response_red(self) -> None:
        assert probe.classify_response(500) == "RED"
        assert probe.classify_response(502) == "RED"
        assert probe.classify_response(503) == "RED"


class TestValidateCkan:
    def test_validate_ckan_action_response_ok(self) -> None:
        response = fake_response(
            200,
            json_data={"success": True, "result": []},
            headers={"content-type": "application/json"},
        )
        status, note = probe.validate_ckan_action_response(
            "https://example.test/api/3/action/package_list", response
        )
        assert status == "GREEN"
        assert note is None

    def test_validate_ckan_action_response_missing_success(self) -> None:
        response = fake_response(
            200, json_data={"result": []}, headers={"content-type": "application/json"}
        )
        status, note = probe.validate_ckan_action_response(
            "https://example.test/api/3/action/package_list", response
        )
        assert status == "YELLOW"
        assert "missing" in (note or "").lower()

    def test_validate_ckan_action_response_non_json(self) -> None:
        response = fake_response(
            200,
            text="<html>",
            headers={"content-type": "text/html"},
        )
        status, note = probe.validate_ckan_action_response(
            "https://example.test/api/3/action/package_list", response
        )
        assert status == "YELLOW"
        assert "non-JSON" in (note or "")


class TestProbe:
    def test_probe_url_success(self, monkeypatch) -> None:
        """Primary request succeeds — ssl_fallback_used=None."""
        fake = FakeHttpClient()
        fake.responses["https://demo.test/api/3/action/package_list"] = HttpResult(
            response=fake_response(
                200,
                json_data={"success": True, "result": []},
                headers={"content-type": "application/json"},
            ),
            err=None,
            ssl_fallback_used=None,
        )
        monkeypatch.setattr(probe, "HttpClient", lambda **kw: fake)
        result = probe.probe_url("https://demo.test/api/3/action/package_list")
        assert result.status == "GREEN"
        assert result.http_code == "200"
        assert result.ssl_fallback_used is False

    def test_probe_url_timeout(self, monkeypatch) -> None:
        """Timeout → YELLOW."""
        import requests as real_requests

        fake = FakeHttpClient()
        fake.responses["https://slow.test/api/3/action"] = HttpResult(
            response=None,
            err=real_requests.exceptions.Timeout("Connection timed out"),
            ssl_fallback_used=False,
        )
        monkeypatch.setattr(probe, "HttpClient", lambda **kw: fake)
        result = probe.probe_url("https://slow.test/api/3/action")
        assert result.status == "YELLOW"
        assert "Timeout" in (result.note or "")

    def test_probe_url_connection_error(self, monkeypatch) -> None:
        """ConnectionError → RED."""
        import requests as real_requests

        fake = FakeHttpClient()
        fake.responses["https://dead.test/api/3/action"] = HttpResult(
            response=None,
            err=real_requests.exceptions.ConnectionError("Connection refused"),
            ssl_fallback_used=False,
        )
        monkeypatch.setattr(probe, "HttpClient", lambda **kw: fake)
        result = probe.probe_url("https://dead.test/api/3/action")
        assert result.status == "RED"
        assert "Connection error" in (result.note or "")

    def test_probe_url_ssl_fallback_success(self, monkeypatch) -> None:
        """SSL error first, fallback succeeds — ssl_fallback_used=True."""
        fake = FakeHttpClient()
        fake.responses["https://ssl-broken.test/api/3/action"] = HttpResult(
            response=fake_response(
                200, json_data={"success": True}, headers={"content-type": "application/json"}
            ),
            err=None,
            ssl_fallback_used=True,
        )
        monkeypatch.setattr(probe, "HttpClient", lambda **kw: fake)
        result = probe._probe_once("https://ssl-broken.test/api/3/action")
        assert result.ssl_fallback_used is True
        assert result.status == "GREEN"

    def test_probe_url_ssl_fallback_double_failure(self, monkeypatch) -> None:
        """SSL error first, fallback also fails — ssl_fallback_used=False in HttpResult.

        But ssl_failure_err is the primary SSLError → ssl_fallback_used=True in ProbeResult.
        """
        import requests as real_requests

        ssl_exc = real_requests.exceptions.SSLError("SSL cert verify failed")
        fallback_exc = real_requests.exceptions.ConnectionError("Connection refused after fallback")
        fake = FakeHttpClient()
        fake.responses["https://ssl-broken.test/api/3/action"] = HttpResult(
            response=None,
            err=HttpFallbackError(primary_error=ssl_exc, fallback_error=fallback_exc),
            ssl_fallback_used=False,
        )
        monkeypatch.setattr(probe, "HttpClient", lambda **kw: fake)
        result = probe._probe_once("https://ssl-broken.test/api/3/action")
        # ssl_failure_err is the primary SSLError → ssl_fallback_used=True in ProbeResult
        assert result.ssl_fallback_used is True
        assert "SSL verify failed" in (result.note or "")

    def test_probe_url_sdmx_uses_allstubs_and_dedicated_timeout(self, monkeypatch) -> None:
        """URL SDMX → fetch con ?detail=allstubs e timeout dedicato (180s).

        Il catalogo SDMX completo (ISTAT) va in timeout con il timeout standard
        (10s): la fetch deve usare detail=allstubs e SDMX_TIMEOUT_SECONDS.
        """
        fake = FakeHttpClient()
        sdmx_url = "https://sdmx.test/dataflow/IT1"
        fake.responses[sdmx_url + "?detail=allstubs"] = HttpResult(
            response=fake_response(200, text="<ok/>", headers={"content-type": "application/xml"}),
            err=None,
            ssl_fallback_used=None,
        )
        captured: dict = {}

        def _fake_client(**kw) -> FakeHttpClient:
            captured.update(kw)
            return fake

        monkeypatch.setattr(probe, "HttpClient", _fake_client)
        result = probe.probe_url(sdmx_url)
        assert result.status == "GREEN"
        assert result.http_code == "200"
        assert captured.get("timeout") == probe.SDMX_TIMEOUT_SECONDS
        assert captured.get("timeout") != probe.TIMEOUT_SECONDS


def test_probe_post_config(monkeypatch):
    """`probe` con method POST, path, json e expect_content_type."""
    from scripts.engine import probe as probe_module

    calls: list[tuple[str, dict]] = []

    class FakeResp:
        status_code = 200
        headers = {"content-type": "application/json; charset=utf-8"}
        url = "https://api.test/x/"

    class FakeResult:
        is_ok = True
        response = FakeResp()
        err = None
        ssl_fallback_used = None

    class FakeClient:
        def __init__(self, **kw):
            pass

        def post(self, url, **kw):
            calls.append((url, kw))
            return FakeResult()

    monkeypatch.setattr(probe_module, "HttpClient", FakeClient)

    result = probe_module.probe_url(
        "https://api.test/",
        probe={
            "method": "POST",
            "path": "x/",
            "json": {"id": 1},
            "expect_status": 200,
            "expect_content_type": "json",
        },
    )

    assert result.status == "GREEN"
    assert calls[0][0] == "https://api.test/x/"
    assert calls[0][1]["json"] == {"id": 1}


PAGE = "https://portale.test/open-data"
FILES = [
    "https://portale.test/documents/A.zip/uuid-a",
    "https://portale.test/documents/B.zip/uuid-b",
]


def _probe_with_files(monkeypatch, *, page=None, heads=None, **extra):
    """Probe con ``resources``: pagina e HEAD finte, un GET sui file è un errore."""
    calls: list[tuple[str, str]] = []

    class FakeClient:
        def __init__(self, **kw):
            pass

        def get(self, url, **kw):
            assert url == PAGE, f"GET non ammesso su {url}"
            calls.append(("GET", url))
            return page or _ok("text/html")

        def head(self, url, **kw):
            calls.append(("HEAD", url))
            return (heads or {}).get(url) or _ok("application/zip")

    monkeypatch.setattr(probe, "HttpClient", FakeClient)
    result = probe.probe_url(PAGE, probe={"expect_status": 200, "resources": FILES, **extra})
    return result, calls


def _ok(content_type: str, status: int = 200) -> HttpResult:
    return HttpResult(
        response=fake_response(status, headers={"content-type": content_type}),
        err=None,
        ssl_fallback_used=None,
    )


def _failed(exc: Exception) -> HttpResult:
    return HttpResult(response=None, err=exc, ssl_fallback_used=None)


def test_resources_all_available_is_green_without_get(monkeypatch) -> None:
    result, calls = _probe_with_files(monkeypatch)

    assert result.status == "GREEN"
    assert calls == [("GET", PAGE), ("HEAD", FILES[0]), ("HEAD", FILES[1])]


@pytest.mark.parametrize(
    ("head", "expected"),
    [
        (_ok("text/html", 404), "A.zip: HTTP 404"),
        (_ok("text/html;charset=UTF-8"), "A.zip: HTML al posto del file"),
        (_failed(TimeoutError("lento")), "A.zip: nessuna risposta"),
    ],
)
def test_page_200_without_data_is_yellow(monkeypatch, head, expected) -> None:
    """La pagina risponde 200 ma un file non è confermato: mai GREEN."""
    result, _ = _probe_with_files(monkeypatch, heads={FILES[0]: head})

    assert result.status == "YELLOW"
    assert result.http_code == "200"
    assert "1/2 file" in (result.note or "")
    assert expected in (result.note or "")


@pytest.mark.parametrize("error", ["ConnectTimeout", "ConnectionError"])
def test_unreachable_note_is_yellow_and_skips_files(monkeypatch, error) -> None:
    import requests

    exc = getattr(requests.exceptions, error)("runner bloccato")
    result, calls = _probe_with_files(
        monkeypatch, page=_failed(exc), unreachable_note="Non prova che la fonte sia dismessa."
    )

    assert result.status == "YELLOW"
    assert result.http_code == "-"
    assert error in (result.note or "")
    assert "dismessa" in (result.note or "")
    assert calls == [("GET", PAGE)]


def test_connection_error_without_note_stays_red(monkeypatch) -> None:
    import requests

    result, _ = _probe_with_files(
        monkeypatch, page=_failed(requests.exceptions.ConnectionError("giù"))
    )

    assert result.status == "RED"
