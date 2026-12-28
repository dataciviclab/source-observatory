"""Probe HTTP di una fonte — primitiva condivisa del motore.

Estrae il probe (radar + catalog) da ``scripts/radar_check.py``: il centrale
lo usa per il radar, il motore per l'``health`` del ``catalog.json``. Prima
il motore importava il modulo centrale (``scripts.radar_check``, 501 righe)
per due soli simboli.

Dipendenze: ``requests`` + ``lab_connectors``. L'unico aggancio al resto del
motore è ``scripts.collectors.sdmx.catalog_fetch_url``, importato lazy solo
per gli URL SDMX.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlsplit

import requests
from lab_connectors.discovery.classify import is_sdmx_url
from lab_connectors.http import HttpClient, HttpFallbackError
from lab_connectors.http.types import ResponseLike

USER_AGENT = "DataCivicLab-SourceObservatory/1.0"
TIMEOUT_SECONDS = 10
# SDMX: i cataloghi serializzano migliaia di dataflow in una risposta unica
# (es. ISTAT ~80s anche con detail=allstubs) → timeout dedicato più alto.
SDMX_TIMEOUT_SECONDS = 180


@dataclass
class ProbeResult:
    status: str
    http_code: str
    note: str | None = None
    ssl_fallback_used: bool = False
    final_url: str | None = None
    content_type: str | None = None


def classify_response(status_code: int) -> str:
    if 200 <= status_code < 400:
        return "GREEN"
    if 400 <= status_code < 500:
        return "YELLOW"
    return "RED"


def validate_ckan_action_response(base_url: str, response: ResponseLike) -> tuple[str, str | None]:
    if "/api/3/action/" not in base_url:
        return classify_response(response.status_code), None

    status = classify_response(response.status_code)
    if status != "GREEN":
        return status, None

    content_type = (response.headers.get("content-type") or "").lower()
    if "json" not in content_type:
        return "YELLOW", "CKAN API returned non-JSON content"

    try:
        payload = response.json()
    except json.JSONDecodeError:
        return "YELLOW", "CKAN API returned invalid JSON"
    except ValueError:
        return "YELLOW", "CKAN API returned unreadable payload"

    if not isinstance(payload, dict) or "success" not in payload:
        return "YELLOW", "CKAN API payload missing expected keys"

    return status, None


def _make_error_result(
    exc: Exception,
    *,
    ssl_fallback_used: bool = False,
    ssl_failure: requests.exceptions.SSLError | None = None,
) -> ProbeResult:
    if isinstance(exc, requests.exceptions.Timeout):
        if ssl_fallback_used:
            note = (
                f"SSL verify failed; fallback timed out ({(ssl_failure or exc).__class__.__name__})"
            )
        else:
            note = f"Timeout ({exc.__class__.__name__})"
        return ProbeResult(
            status="YELLOW",
            http_code="-",
            note=note,
            ssl_fallback_used=ssl_fallback_used,
        )

    if isinstance(exc, requests.exceptions.ConnectionError):
        detail = "connection error" if ssl_fallback_used else "Connection error"
    else:
        detail = "request error" if ssl_fallback_used else "Request error"

    if ssl_fallback_used:
        note = f"SSL verify failed; fallback {detail} ({exc.__class__.__name__})"
    else:
        note = f"{detail} ({exc.__class__.__name__})"

    return ProbeResult(
        status="RED",
        http_code="-",
        note=note,
        ssl_fallback_used=ssl_fallback_used,
    )


def _build_probe_result(
    base_url: str,
    response: ResponseLike,
    *,
    ssl_failure: requests.exceptions.SSLError | Literal[True] | None = None,
) -> ProbeResult:
    status, probe_note = validate_ckan_action_response(base_url, response)
    note = probe_note
    ssl_fallback_used = ssl_failure is not None
    if ssl_failure is not None:
        failure_type = "SSLError" if ssl_failure is True else ssl_failure.__class__.__name__
        note = f"SSL verify failed; fallback verify=False used ({failure_type})"
        if probe_note:
            note = f"{note} | {probe_note}"
    return ProbeResult(
        status=status,
        http_code=str(response.status_code),
        note=note,
        ssl_fallback_used=ssl_fallback_used,
        final_url=str(response.url),
        content_type=response.headers.get("content-type"),
    )


def _error_result(err: Exception | None) -> ProbeResult:
    """HttpResult con errore → ProbeResult RED con nota diagnostica."""
    if err is None:
        return ProbeResult(
            status="RED",
            http_code="-",
            note="Unexpected: response=None without exception from HttpClient",
        )
    ssl_failure_err: requests.exceptions.SSLError | None = None
    error_exc: Exception
    if isinstance(err, HttpFallbackError):
        ssl_failure_err = (
            err.primary_error
            if isinstance(err.primary_error, requests.exceptions.SSLError)
            else None
        )
        error_exc = err.fallback_error
    elif isinstance(err, requests.exceptions.SSLError):
        ssl_failure_err = err
        error_exc = err
    elif isinstance(err, requests.exceptions.RequestException):
        error_exc = err
    else:
        return ProbeResult(
            status="RED",
            http_code="-",
            note=f"Unexpected exception type: {type(err).__name__}: {err}",
        )
    return _make_error_result(
        error_exc,
        ssl_fallback_used=ssl_failure_err is not None,
        ssl_failure=ssl_failure_err,
    )


def _probe_from_http_result(url: str, result: object) -> ProbeResult:
    """Converte un HttpResult di lab-connectors in ProbeResult."""
    response = getattr(result, "response", None)
    if getattr(result, "is_ok", False) and response is not None:
        ssl_failure = getattr(result, "ssl_fallback_used", None)
        return _build_probe_result(
            url,
            response,
            ssl_failure=ssl_failure if ssl_failure else None,
        )
    return _error_result(getattr(result, "err", None))


def _probe_once(
    base_url: str, timeout: int = TIMEOUT_SECONDS, user_agent: str | None = None
) -> ProbeResult:
    """Single probe attempt (no retry). Uses lab_connectors HttpClient with SSL fallback."""
    client = HttpClient(timeout=timeout, user_agent=user_agent or USER_AGENT)
    result = client.get(
        base_url,
        allow_redirects=True,
        stream=True,
    )
    return _probe_from_http_result(base_url, result)


def _check_resources(client: HttpClient, resources: list[str], page: ProbeResult) -> ProbeResult:
    """Verifica i file dati dietro una pagina raggiungibile, con sole HEAD.

    Un 200 sulla pagina non prova che i dati siano disponibili: il file può
    mancare o il WAF può rispondere 200 con una pagina HTML di blocco. Mai GET:
    i file possono pesare GB e alcuni server ignorano ``Range``.
    """
    problems: list[str] = []
    for url in resources:
        name = next((p for p in urlsplit(url).path.split("/") if "." in p), url)
        response = getattr(client.head(url, allow_redirects=True), "response", None)
        if response is None:
            problems.append(f"{name}: nessuna risposta")
            continue
        content_type = (response.headers.get("content-type") or "").lower()
        if not 200 <= response.status_code < 300:
            problems.append(f"{name}: HTTP {response.status_code}")
        elif "text/html" in content_type:
            problems.append(f"{name}: HTML al posto del file")
    if problems:
        page.status = "YELLOW"
        detail = "; ".join(problems)
        page.note = (
            f"Pagina raggiungibile, dati non confermati "
            f"({len(resources) - len(problems)}/{len(resources)} file): {detail}"
        )
    return page


def _probe_request(
    base_url: str,
    probe: dict[str, Any],
    timeout: int = TIMEOUT_SECONDS,
    user_agent: str | None = None,
) -> ProbeResult:
    """Probe configurato per fonte (method/path/json/expect) via HttpClient.

    Serve alle API che non rispondono a un GET (es. INPS ``getStrutturaOsservatorio``)
    e alle fonti in cui la pagina da sola non basta: ``resources`` elenca i file
    dati da verificare con HEAD, ``unreachable_note`` spiega un'assenza di
    risposta che dipende dalla rete del controllo (YELLOW, mai RED).
    """
    method = str(probe.get("method") or "GET").upper()
    path = str(probe.get("path") or "")
    # Senza ``path`` si interroga ``base_url`` così com'è, senza slash aggiunto.
    joined = base_url.rstrip("/") + "/" + path.lstrip("/") if path else base_url
    url = str(probe.get("url") or joined)
    effective_timeout = int(probe.get("timeout") or timeout)
    headers = dict(probe.get("headers") or {})
    json_body = probe.get("json")
    data = probe.get("data")
    retries = int(probe.get("retries") or 0)

    client = HttpClient(timeout=effective_timeout, user_agent=user_agent or USER_AGENT)
    if method == "POST":
        result = client.post(
            url,
            json=json_body,
            data=data,
            retries=retries,
            headers=headers,
            allow_redirects=True,
        )
    else:
        result = client.get(url, headers=headers, allow_redirects=True)

    response = getattr(result, "response", None)
    if getattr(result, "is_ok", False) and response is not None:
        expected_status = probe.get("expect_status")
        if expected_status is not None and int(response.status_code) != int(expected_status):
            return ProbeResult(
                status="RED",
                http_code=str(response.status_code),
                note=f"Expected HTTP {expected_status}",
                content_type=response.headers.get("content-type"),
                final_url=str(response.url),
            )
        expected_type = probe.get("expect_content_type")
        content_type = (response.headers.get("content-type") or "").lower()
        if expected_type and str(expected_type).lower() not in content_type:
            return ProbeResult(
                status="YELLOW",
                http_code=str(response.status_code),
                note=f"Unexpected content-type: {content_type or 'unknown'}",
                content_type=response.headers.get("content-type"),
                final_url=str(response.url),
            )
        page = _build_probe_result(
            url,
            response,
            ssl_failure=getattr(result, "ssl_fallback_used", None) or None,
        )
        resources = probe.get("resources") or []
        if resources and page.status == "GREEN":
            return _check_resources(client, resources, page)
        return page
    failure = _error_result(getattr(result, "err", None))
    unreachable_note = probe.get("unreachable_note")
    if unreachable_note:
        failure.status = "YELLOW"
        failure.note = f"{failure.note}. {unreachable_note}"
    return failure


def probe_url(
    base_url: str,
    user_agent: str | None = None,
    timeout: int | None = None,
    probe: dict[str, Any] | None = None,
) -> ProbeResult:
    """Probe URL with retry/backoff for SDMX endpoints known to be intermittent.

    ``timeout`` vale per gli endpoint non-SDMX; il ramo SDMX usa il timeout dedicato
    ``SDMX_TIMEOUT_SECONDS`` e ignora il parametro.
    """
    effective_timeout = timeout or TIMEOUT_SECONDS
    if probe:
        return _probe_request(base_url, probe, effective_timeout, user_agent)
    if not is_sdmx_url(base_url):
        result = _probe_once(base_url, timeout=effective_timeout, user_agent=user_agent)
        # Retry once with shorter timeout on transient failures (timeout / connection error)
        if result.http_code == "-" and result.status == "YELLOW":
            result2 = _probe_once(base_url, timeout=effective_timeout, user_agent=user_agent)
            # Only upgrade if second attempt succeeds — otherwise keep original note
            if result2.status == "GREEN":
                return result2
            # Annotate with retry info, but keep original status (don't compound)
            retry_note = f"Retry timeout/connection: {result2.note or result2.status}"
            return ProbeResult(
                status=result.status,
                http_code=result2.http_code,
                note=retry_note,
                ssl_fallback_used=result.ssl_fallback_used or result2.ssl_fallback_used,
                final_url=result2.final_url or result.final_url,
                content_type=result2.content_type or result.content_type,
            )
        return result

    # SDMX: catalogo lento (ISTAT ~80s anche con detail=allstubs).
    # Timeout dedicato + payload ridotto per evitare ReadTimeout su cataloghi
    # che serializzano migliaia di dataflow in una risposta unica.
    from scripts.collectors.sdmx import catalog_fetch_url

    sdmx_fetch_url = catalog_fetch_url(base_url)
    return _probe_once(sdmx_fetch_url, timeout=SDMX_TIMEOUT_SECONDS, user_agent=user_agent)
