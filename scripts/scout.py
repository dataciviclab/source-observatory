"""Scout di un URL non registrato: probe, protocollo e conteggio.

Serve a decidere *se* e *come* registrare una fonte, senza scrivere artifact
e senza toccare ``sources_registry.yaml``. Il passo successivo è aggiungere
la entry e lanciare ``so-source inventory <id>``.

A differenza di ``inventory``, qui si misura solo la testa del catalogo:

- CKAN / Opendatasoft → una richiesta (``package_search`` rows=N, catalog limit=1)
- SDMX → il catalogo dataflow completo (non esiste un count più economico)
- SPARQL → una query sui named graph
- HTML → scan della singola pagina (le ``area_pages`` sono una scelta di registry)
- file → sniff del CSV o solo content-type

L'output è deliberatamente piccolo: protocollo, item, formati, un campione e
uno stub di registry da incollare.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

from lab_connectors.discovery.classify import (
    is_file_like,
    is_sdmx_url,
    is_sparql_endpoint,
)
from lab_connectors.http import HttpClient

from scripts.collectors.base import USER_AGENT, now_utc_iso
from scripts.collectors.ckan import ckan_action_endpoint
from scripts.engine.probe import probe_url
from scripts.engine.source_collect import collect_one

SAMPLE_SIZE = 5
# Formati che il collector html/sdmx/sparql usano per una singola voce.
SUPPORTED_PROTOCOLS = ("ckan", "sdmx", "sparql", "html")


@dataclass
class ScoutResult:
    """Esito di uno scout: nessun artifact, solo misure."""

    url: str
    status: str
    http_code: str
    content_type: str | None = None
    final_url: str | None = None
    protocol: str | None = None
    collector: str | None = None
    items: int | None = None
    formats: dict[str, int] = field(default_factory=dict)
    sample: list[dict[str, str]] = field(default_factory=list)
    note: str | None = None
    source_id_hint: str | None = None
    registry_stub: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "status": self.status,
            "http_code": self.http_code,
            "content_type": self.content_type,
            "final_url": self.final_url,
            "protocol": self.protocol,
            "collector": self.collector,
            "items": self.items,
            "formats": self.formats,
            "sample": self.sample,
            "note": self.note,
            "source_id_hint": self.source_id_hint,
            "registry_stub": self.registry_stub,
        }


# ── helper puri ──────────────────────────────────────────────────────────────


# TLD da togliere in coda; non si usa la lunghezza, perché "mef" è un nome.
_TLD_PARTS = {
    "it",
    "com",
    "org",
    "net",
    "eu",
    "gov",
    "int",
    "info",
    "io",
    "uk",
    "de",
    "fr",
    "es",
    "ch",
    "at",
}


def suggest_source_id(url: str) -> str:
    """Slug leggibile dall'host: ``opendata.comune.bologna.it`` → ``comune_bologna``."""
    host = (urlsplit(url).hostname or "").lower()
    if not host:
        return "nuova_fonte"
    parts = [p for p in host.split(".") if p and not p.startswith("www")]
    while parts and parts[-1] in _TLD_PARTS:
        parts.pop()
    if not parts:
        return "nuova_fonte"
    slug = "_".join(parts[-2:]) if len(parts) > 2 else "_".join(parts)
    return slug.replace("-", "_").replace(".", "_") or "nuova_fonte"


def sdmx_catalog_url(url: str) -> str:
    """URL del catalogo dataflow: aggiunge ``/dataflow/all`` se manca."""
    base = url.split("?")[0].rstrip("/")
    if "/dataflow" in base:
        return base
    return f"{base}/dataflow/all"


def detect_protocol(url: str, content_type: str | None) -> str | None:
    """Protocollo deducibile *senza* rete. ``None`` = serve un probe attivo."""
    lowered = url.lower()
    if is_sdmx_url(url):
        return "sdmx"
    if is_sparql_endpoint(url, content_type):
        return "sparql"
    if "/api/3/action/" in lowered:
        return "ckan"
    if is_file_like(url, content_type, None):
        return "file"
    if url.startswith("file://"):
        return "file"
    return None


def registry_stub(
    result: ScoutResult,
    *,
    observation_mode: str = "catalog-watch",
    today: str | None = None,
) -> str:
    """Entry YAML minimale, con l'ignoranza dichiarata (licenza unknown)."""
    if result.protocol not in SUPPORTED_PROTOCOLS:
        # Nessun collector: registrarla ora vorrebbe dire inventare un protocollo.
        return ""
    slug = result.source_id_hint or "nuova_fonte"
    host = urlsplit(result.url).hostname or result.url
    protocol = result.protocol
    mode = observation_mode
    base = sdmx_catalog_url(result.url) if result.protocol == "sdmx" else result.url
    day = today or datetime.now(timezone.utc).date().isoformat()
    lines = [
        f"{slug}:",
        f"  name: '{host} — da completare'",
        "  publisher: da-completare",
        "  source_kind: catalog",
        f"  protocol: {protocol}",
        f"  observation_mode: {mode}",
        f"  base_url: {base}",
        f"  last_probed: '{day}'",
        "  verdict: go",
        f"  note: 'Registrata da scout il {day}. Licenza non verificata (unknown).'",
    ]
    if result.protocol == "html":
        lines += [
            "  html_portal:",
            "    topic_hint: da-completare",
            f"    homepage: {result.url}",
            "    area_pages:",
            f"      - {result.url}",
        ]
    return "\n".join(lines) + "\n"


# ── probe attivi (un solo giro per protocollo) ───────────────────────────────


def probe_ckan(url: str, *, timeout: int = 30) -> dict[str, Any] | None:
    """``package_search`` rows=SAMPLE_SIZE: count senza scaricare il catalogo."""
    endpoint = ckan_action_endpoint(url, "package_search")
    client = HttpClient(timeout=timeout, user_agent=USER_AGENT)
    res = client.get(endpoint, params={"rows": SAMPLE_SIZE})
    if res.is_error or res.response is None or res.response.status_code >= 400:
        return None
    try:
        payload = res.response.json()
    except ValueError:
        return None
    body = payload.get("result") if isinstance(payload, dict) else None
    if not isinstance(body, dict) or "count" not in body:
        return None
    sample = [
        {
            "title": str(item.get("title") or item.get("name") or ""),
            "format": ",".join(
                sorted(
                    {
                        str(r.get("format") or "").lower()
                        for r in (item.get("resources") or [])
                        if r.get("format")
                    }
                )
            ),
        }
        for item in (body.get("results") or [])[:SAMPLE_SIZE]
    ]
    return {"endpoint": endpoint, "count": int(body["count"]), "sample": sample}


def probe_opendatasoft(url: str, *, timeout: int = 30) -> dict[str, Any] | None:
    """Riconosce Opendatasoft dal catalogo v2.1. Nessun collector lo supporta."""
    parts = urlsplit(url)
    endpoint = f"{parts.scheme}://{parts.netloc}/api/explore/v2.1/catalog/datasets?limit=1"
    client = HttpClient(timeout=timeout, user_agent=USER_AGENT)
    res = client.get(endpoint)
    if res.is_error or res.response is None or res.response.status_code >= 400:
        return None
    try:
        payload = res.response.json()
    except ValueError:
        return None
    if not isinstance(payload, dict) or "total_count" not in payload:
        return None
    sample = [
        {"title": str(item.get("dataset_id") or ""), "format": ""}
        for item in (payload.get("results") or [])[:SAMPLE_SIZE]
    ]
    return {"endpoint": endpoint, "count": int(payload["total_count"]), "sample": sample}


def _count_formats(rows: list[dict[str, Any]]) -> dict[str, int]:
    formats: dict[str, int] = {}
    for row in rows:
        fmt = str(row.get("format") or "?")
        formats[fmt] = formats.get(fmt, 0) + 1
    return dict(sorted(formats.items(), key=lambda kv: (-kv[1], kv[0])))


def _sample(rows: list[dict[str, Any]]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for row in rows[:SAMPLE_SIZE]:
        out.append(
            {
                "title": str(row.get("title") or row.get("item_name") or row.get("item_id") or ""),
                "format": str(row.get("format") or ""),
                "url": str(row.get("distribution_url") or "")[:160],
            }
        )
    return out


def _collect(source_id: str, cfg: dict[str, Any], timeout: int) -> dict[str, Any]:
    """Inventory mirata su una cfg effimera: nessuna scrittura, timeout gestito."""
    return collect_one(source_id, cfg, now_utc_iso(), timeout=timeout)


# ── scout ────────────────────────────────────────────────────────────────────


def scout_url(
    url: str,
    *,
    timeout: int = 60,
    user_agent: str | None = None,
) -> ScoutResult:
    """Probe + classificazione + conteggio di un URL non registrato."""
    url = (url or "").strip()
    if not url:
        raise ValueError("URL vuoto")

    # SDMX: il probe va fatto sul catalogo dataflow, non sulla radice REST
    # (che risponde 404 e farebbe sembrare rossa una fonte sana).
    protocol_hint = detect_protocol(url, None)
    probe_target = sdmx_catalog_url(url) if protocol_hint == "sdmx" else url

    probe = probe_url(probe_target, user_agent=user_agent, timeout=timeout)
    result = ScoutResult(
        url=url,
        status=probe.status,
        http_code=probe.http_code,
        content_type=probe.content_type,
        final_url=probe.final_url,
    )
    if probe.status == "RED":
        result.note = probe.note or "URL non raggiungibile"
        return result

    result.source_id_hint = suggest_source_id(url)
    protocol = protocol_hint or detect_protocol(url, probe.content_type)

    # HTML o API non dichiarata nell'URL: due probe leggeri per riconoscerla.
    if protocol is None:
        ckan = probe_ckan(url, timeout=min(timeout, 30))
        if ckan is not None:
            protocol = "ckan"
            result.items = ckan["count"]
            result.sample = ckan["sample"]
            result.note = f"count via package_search rows={SAMPLE_SIZE} (campione)"
        else:
            ods = probe_opendatasoft(url, timeout=min(timeout, 30))
            if ods is not None:
                protocol = "opendatasoft"
                result.items = ods["count"]
                result.sample = ods["sample"]
                result.note = "catalogo Opendatasoft: nessun collector SO lo legge"
            else:
                protocol = "html"

    result.protocol = protocol
    collected: dict[str, Any] | None = None

    if protocol == "ckan":
        # Il count è già arrivato dal probe di detection, se è passato da lì:
        # qui si copre solo il caso "URL già /api/3/action/...".
        if result.items is None:
            ckan = probe_ckan(url, timeout=min(timeout, 30))
            if ckan is not None:
                result.items = ckan["count"]
                result.sample = ckan["sample"]
                result.note = f"count via package_search rows={SAMPLE_SIZE} (campione)"

    elif protocol == "sdmx":
        cfg: dict[str, Any] = {
            "protocol": "sdmx",
            "source_kind": "catalog",
            "base_url": sdmx_catalog_url(url),
        }
        collected = _collect(result.source_id_hint, cfg, timeout)

    elif protocol == "sparql":
        cfg = {"protocol": "sparql", "source_kind": "catalog", "base_url": url}
        collected = _collect(result.source_id_hint, cfg, timeout)

    elif protocol == "html":
        cfg = {
            "protocol": "html",
            "source_kind": "catalog",
            "base_url": url,
            "html_portal": {"area_pages": [url], "probe_content_type": True},
        }
        collected = _collect(result.source_id_hint, cfg, timeout)

    elif protocol == "file":
        result.note = note_for_file(url, probe.content_type)
        return result

    else:
        # opendatasoft o protocolli futuri: nessun collector, nessuno stub.
        return result

    # Collectors che tornano righe (sdmx/sparql/html).
    if collected is not None:
        rows = collected.get("rows") or []
        result.collector = protocol
        result.items = len(rows)
        result.formats = _count_formats(rows)
        result.sample = _sample(rows)
        if collected.get("outcome") != "ok":
            result.status = "RED" if collected.get("outcome") == "timeout" else probe.status
            result.note = str(
                collected.get("error") or collected.get("reason") or "collector fallito"
            )
            if protocol == "html" and collected.get("reason") == "empty_result":
                result.note = (
                    "0 file in questa pagina: il catalogo vive nelle sottopagine, "
                    "passa l'URL di una sezione"
                )

    # Stub solo con una misura positiva: una fonte down o una pagina senza
    # item non deve produrre una entry "verdict: go".
    if result.status != "RED" and result.items:
        result.registry_stub = registry_stub(result)
    return result


def note_for_file(url: str, content_type: str | None) -> str:
    """Suggerimento per un URL che punta direttamente a un file."""
    lowered = url.lower()
    if lowered.endswith((".csv", ".tsv")) or "csv" in (content_type or "").lower():
        return "file tabellare: profilalo con `toolkit preview <url>` prima di aprire un dataset"
    return f"file {content_type or 'non identificato'}: non è un catalogo, non va in registry"


def format_result_text(result: ScoutResult) -> str:
    lines = [
        f"🔎 scout {result.url}",
        f"  status:   {result.status} {result.http_code}",
    ]
    if result.content_type:
        lines.append(f"  tipo:     {result.content_type}")
    if result.final_url and result.final_url != result.url:
        lines.append(f"  redirect: {result.final_url}")
    if result.protocol:
        lines.append(f"  protocollo: {result.protocol}")
    if result.collector:
        lines.append(f"  collector:  {result.collector}")
    if result.items is not None:
        lines.append(f"  item:       {result.items}")
    if result.formats:
        lines.append(
            "  formati:    " + ", ".join(f"{fmt} {n}" for fmt, n in result.formats.items())
        )
    if result.sample:
        lines.append("  campione:")
        for item in result.sample:
            label = f"{item.get('format', '')} {item.get('title', '')}".strip()
            lines.append(f"    - {label[:90]}")
    if result.note:
        lines.append(f"  note:       {result.note}")
    if result.registry_stub:
        lines.append("")
        lines.append("stub per sources_registry.yaml:")
        lines.append(result.registry_stub)
    return "\n".join(lines)


def to_json(result: ScoutResult) -> str:
    return json.dumps(result.to_dict(), indent=2, ensure_ascii=False)


__all__ = [
    "ScoutResult",
    "detect_protocol",
    "format_result_text",
    "probe_ckan",
    "probe_opendatasoft",
    "registry_stub",
    "scout_url",
    "sdmx_catalog_url",
    "suggest_source_id",
    "to_json",
]
