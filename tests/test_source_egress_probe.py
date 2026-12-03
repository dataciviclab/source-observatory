"""Probe egress dalla CI: status reali delle fonti che falliscono solo in Actions.

Non è un test di regressione: non fallisce se una fonte risponde 403. Serve a
lasciare nel job summary la prova di cosa vede GitHub Actions (WAF, challenge,
timeout) invece di dedurlo. Gira solo in CI.
"""

from __future__ import annotations

import json
import os
import warnings

import pytest
from lab_connectors.http import HttpClient

pytestmark = [
    pytest.mark.smoke,
    pytest.mark.skipif(
        os.environ.get("SO_EGRESS_PROBE") != "1",
        reason="probe egress: opt-in con SO_EGRESS_PROBE=1 (workflow dedicato)",
    ),
]

_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

_TARGETS = [
    (
        "anac",
        "ckan",
        "https://dati.anticorruzione.it/opendata/api/3/action/package_search?rows=1",
    ),
    (
        "adm_opendata",
        "ckan",
        "https://dati.gov.it/opendata/api/3/action/package_search"
        "?rows=1&fq=organization:agenzia-delle-dogane-e-dei-monopoli",
    ),
    (
        "openbdap",
        "ckan",
        "https://bdap-opendata.rgs.mef.gov.it/SpodCkanApi/api/3/action/package_search?rows=1",
    ),
    (
        "mur_ustat",
        "ckan",
        "https://dati-ustat.mur.gov.it/api/3/action/package_search?rows=1",
    ),
    ("opencoesione", "html", "https://opencoesione.gov.it/it/opendata/"),
]


def _write_summary(line: str) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(line + "\n")


@pytest.mark.parametrize("name, kind, url", _TARGETS)
def test_ci_egress_probe(name: str, kind: str, url: str) -> None:
    client = HttpClient(timeout=10, max_retries=1, user_agent=_UA)
    result = client.get(url)
    status = getattr(result.response, "status_code", None)
    text = getattr(result.response, "text", "") or ""
    extra = ""

    if kind == "ckan" and status == 200:
        try:
            extra = f" count={json.loads(text)['result']['count']}"
        except (ValueError, KeyError, TypeError):
            extra = " count=n/a"
    if kind == "html" and status == 200:
        from lab_connectors.discovery.links import extract_data_links

        extra = f" links={len(extract_data_links(url, text))}"

    line = f"PROBE {name} status={status} bytes={len(text)}{extra} err={result.err}"
    _write_summary(f"- `{name}`: status={status} bytes={len(text)}{extra} err={result.err}")
    warnings.warn(line, stacklevel=1)
    print(line)
    # Diagnostica: un timeout o un 403 non devono bloccare la build.
