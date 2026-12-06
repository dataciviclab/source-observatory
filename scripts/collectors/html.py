"""HTML portal collector — CSV Magnet scan for portals without structured API.

Phase 2 della pipeline SO: quick survey per portali HTML senza API catalog.

Strategia:
  - Se sitemap_url: parse sitemap → campione N pagine → infer pattern → estimate
  - Se area_pages: fetch diretto di ogni area page → link data diretti

Output:
  - rows: [{url, format, prefix, year_signal, topic, landing_page}] — per source-check
  - summary: {total_links_estimate, by_format, prefix_matrix, series, topics, method}

Non fa full crawl (191 pagine). Campiona per stimare.

Il motore di estrazione link è in ``lab_connectors.discovery.links``.
Questo modulo è solo orchestratore: fetch pagine, costruisce righe SO, calcola summary.

Uso:
    from collectors.html import collect
    result = collect("dati_salute", source_cfg, captured_at)
"""

from __future__ import annotations

import random
import re
import time
from collections import Counter
from typing import Any

from lab_connectors.discovery.classify import resolve_preview_kind
from lab_connectors.discovery.links import DataLink, extract_data_links, group_links
from lab_connectors.http import HttpClient
from lab_connectors.http.probe import probe_url_headers

from scripts.collectors.robots import RobotsGuard
from scripts.engine.portal import fetch_sitemap_pages, probe_html_portal

from .base import CollectorResult

# ─── HTML Parsing ──────────────────────────────────────────────────────────────


def _extract_page_meta(html: str) -> dict[str, str]:
    """Estrae title e description da HTML."""
    meta: dict[str, str] = {}

    m = re.search(r"<title[^>]*>([^<]+)</title>", html, re.IGNORECASE)
    if m:
        raw = m.group(1).strip()
        if raw.startswith("Open Data - "):
            raw = raw[12:]
        meta["title"] = raw

    desc = re.search(
        r'<meta\s+name=["\']description["\']\s+content=["\']([^"\']+)["\']',
        html,
        re.IGNORECASE,
    )
    if desc:
        meta["description"] = desc.group(1).strip()[:200]

    return meta


# ─── URL Analysis (mantenuto per backward compat nei test SO) ─────────────────


def _extract_prefix(filename: str) -> str:
    """Delega a lab_connectors.discovery.links."""
    from lab_connectors.discovery.links import extract_prefix

    return extract_prefix(filename)


def _extract_years(filename: str) -> list[int]:
    """Delega a lab_connectors.discovery.links."""
    from lab_connectors.discovery.links import extract_years

    return extract_years(filename)


def _guess_topic(url: str, topic_hint: str | None) -> str:
    return topic_hint or "unknown"


# ─── Sitemap Helper ───────────────────────────────────────────────────────────
# fetch_sitemap_pages() è in scripts.engine.portal (primitiva del motore).


# ─── Shared row building & stats ─────────────────────────────────────────────


def _build_row(
    link: DataLink,
    source_id: str,
    base_url: str,
    topic_hint: str | None,
    *,
    page_meta: dict[str, dict[str, str]] | None = None,
    data_page_url: str | None = None,
) -> dict[str, Any]:
    """Costruisce una riga per source-check da un DataLink."""
    url = link.url
    prefix = link.prefix
    years = link.years
    topic = _guess_topic(url, topic_hint)
    filename = url.split("/")[-1].rsplit(".", 1)[0]

    page_title: str | None = None
    page_desc: str | None = None
    if page_meta and data_page_url:
        meta = page_meta.get(data_page_url)
        if meta:
            page_title = meta.get("title")
            page_desc = meta.get("description")

    return {
        "source_id": source_id,
        "source_kind": "catalog",
        "protocol": "html",
        "source_url": base_url,
        "item_id": filename[:100],
        "item_name": prefix,
        "item_slug": filename[:100],
        "title": page_title or f"{prefix} {topic}",
        "organization": None,
        "tags": None,
        "notes_excerpt": page_desc,
        "landing_page": data_page_url or link.page_url or base_url,
        "distribution_url": url,
        "datastore_active": False,
        "resource_count": 1,
        "issued": None,
        "modified": None,
        "url": url,
        "format": link.format,
        "prefix": prefix,
        "year_signal": years[0] if years else None,
        "topic": topic,
    }


def _compute_summary(
    all_data_links: list[DataLink],
    rows: list[dict[str, Any]],
    topic_hint: str | None,
    *,
    method: str,
    total_pages: int | None = None,
    pages_probed: int | None = None,
    pages_sampled: int | None = None,
    area_pages_scanned: int | None = None,
) -> dict[str, Any]:
    """Calcola le statistiche aggregate da una lista di DataLink.

    Usa ``group_links`` da ``lab_connectors.discovery.links``.
    """
    # Statistiche base
    by_format: dict[str, int] = {}
    years_set: set[int] = set()
    for link in all_data_links:
        fmt = link.format
        by_format[fmt] = by_format.get(fmt, 0) + 1
        for y in link.years:
            years_set.add(y)

    # Raggruppamento intelligente via LC
    groups = group_links(all_data_links)

    prefix_matrix: dict[str, int] = {}
    for g in groups:
        prefix_matrix[g.prefix or g.group_id] = g.count

    series_serializable = {
        g.prefix or g.group_id: {
            "years": g.year_range,
            "count": g.count,
            "formats": sorted(g.formats),
            "sample": g.links[0].url.split("/")[-1] if g.links else "",
        }
        for g in groups
    }

    summary: dict[str, Any] = {
        "by_format": by_format,
        "prefix_matrix": prefix_matrix,
        "series": series_serializable,
        "groups": [
            {
                "group_id": g.group_id,
                "prefix": g.prefix,
                "count": g.count,
                "year_range": g.year_range,
                "formats": sorted(g.formats),
            }
            for g in groups
        ],
        "years_range": [min(years_set), max(years_set)] if years_set else [],
        "topics": dict(Counter(_guess_topic(link.url, topic_hint) for link in all_data_links)),
        "method": method,
    }

    if total_pages is not None:
        summary["total_pages_in_sitemap"] = total_pages
    if pages_probed is not None and pages_sampled is not None:
        links_per_page = len(all_data_links) / pages_probed if pages_probed > 0 else 0
        summary["pages_probed"] = pages_probed
        summary["pages_sampled"] = pages_sampled
        summary["links_found_in_sample"] = len(all_data_links)
        summary["links_per_page_estimate"] = round(links_per_page, 2)
        summary["total_links_estimate"] = int(links_per_page * total_pages) if total_pages else 0
    if area_pages_scanned is not None:
        summary["area_pages_scanned"] = area_pages_scanned
        summary["total_links_exact"] = len(all_data_links)

    return summary


# ─── Core Scan ───────────────────────────────────────────────────────────────


def _scan_sitemap_pages(
    page_urls: list[str],
    topic_hint: str | None,
    source_id: str,
    base_url: str,
    *,
    sample_pages: int = 30,
    page_delay: float = 0.2,
    user_agent: str | None = None,
    robots: RobotsGuard | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Scan un portale HTML via lista di URL pagine (es. da sitemap).

    1. Filtra pagine con segnali di dataset
    2. Campiona N pagine
    3. Fetch sample → estrae data link pattern
    4. Stima total links dal sample

    Returns:
        (rows list, scan_params dict with method / total_pages / pages_probed / pages_sampled)
        On error: ([], {"error": "reason"})
    """
    dataset_signals = (
        "/it/dataset/",
        "/dataset/",
        "/dati/",
        "/open-data/",
        "/opendata/",
        "/catalogo/",
    )
    dataset_page_urls = [u for u in page_urls if any(s in u.lower() for s in dataset_signals)]

    if not dataset_page_urls:
        return [], {"error": "no dataset pages found in sitemap"}

    total_pages = len(dataset_page_urls)

    # Sample N pages directly from sitemap
    sampled = list(dataset_page_urls[:])  # copy
    random.shuffle(sampled)
    sample_size = min(sample_pages, len(sampled))
    sampled = sampled[:sample_size]

    all_data_links: list[DataLink] = []
    seen_urls: set[str] = set()
    pages_probed = 0
    robots_skipped = 0
    page_meta: dict[str, dict[str, str]] = {}  # page_url → {title, description}

    for page_url in sampled:
        if robots is not None and not robots.can_fetch(page_url):
            robots_skipped += 1
            continue
        time.sleep(page_delay)
        # Fetch page directly — no separate HEAD probe (saves one round-trip)
        client = HttpClient(timeout=10, user_agent=user_agent)
        result = client.get(page_url)
        if not result.is_ok or result.response is None:
            continue
        pages_probed += 1

        # Extract page metadata (title, description) for enrichment
        page_meta[page_url] = _extract_page_meta(result.response.text)

        links = extract_data_links(page_url, result.response.text)
        for link in links:
            if link.url not in seen_urls:
                seen_urls.add(link.url)
                link.page_url = page_url  # track provenance for metadata enrichment
                all_data_links.append(link)

    rows = [
        _build_row(
            link,
            source_id,
            base_url,
            topic_hint,
            page_meta=page_meta,
            data_page_url=link.page_url or None,
        )
        for link in all_data_links
    ]

    scan_params: dict[str, Any] = {
        "method": "csv_magnet_sitemap_sample",
        "total_pages": total_pages,
        "pages_probed": pages_probed,
        "pages_sampled": sample_size,
    }
    if robots_skipped:
        scan_params["robots_skipped"] = robots_skipped

    return rows, scan_params


def _scan_liferay_catalog(
    topic_hint: str | None,
    source_id: str,
    base_url: str,
    *,
    page_delay: float = 0.3,
    page_url_template: str,
    page_start: int = 0,
    page_max: int = 50,
    timeout_seconds: int = 10,
    max_retries: int = 1,
    user_agent: str | None = None,
    robots: RobotsGuard | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Scan portale Liferay con tabella catalogo strutturata.

    Ogni riga <tr> del tbody contiene:
      - <th> con titolo entry + link landing (/portale/w/...)
      - <td> data pubblicazione (dd/mm/yyyy)
      - <td> link distribuzione (CSV, RDF, XLSX) — piu' link per entry

    Estrae una riga per distribution, condividendo titolo/data/landing.
    Raggruppamento corretto: il titolo e' per-entry, non il meta della pagina.
    """
    from html.parser import HTMLParser

    class LiferayCatalogParser(HTMLParser):
        """Estrae entry dal tbody della tabella catalogo Liferay."""

        def __init__(self) -> None:
            super().__init__()
            self.entries: list[dict[str, Any]] = []
            self._in_tbody = False
            self._in_row = False
            self._in_th = False
            self._in_td = False
            self._current: dict[str, Any] | None = None
            self._td_index = 0
            self._capture_text = False
            self._text_buf: list[str] = []

        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            attrs_d = dict(attrs)
            if tag == "tbody":
                self._in_tbody = True
            elif self._in_tbody and tag == "tr":
                self._in_row = True
                self._current = {
                    "title": None,
                    "landing_url": None,
                    "issued": None,
                    "dist_urls": [],
                }
                self._td_index = 0
            elif self._in_row and tag == "th":
                self._in_th = True
            elif self._in_row and tag == "td":
                self._in_td = True
                self._td_index += 1
            elif self._in_row and tag == "a":
                href = attrs_d.get("href") or ""
                if "/portale/w/" in href and self._current is not None:
                    self._current["landing_url"] = href
                elif "/portale/documents/" in href and self._current is not None:
                    self._current["dist_urls"].append(href)
            elif self._in_th and tag == "a":
                pass  # href già catturato sopra

        def handle_data(self, data: str) -> None:
            if self._in_th and self._current is not None:
                self._text_buf.append(data)
            elif self._in_td and self._td_index == 1 and self._current is not None:
                # Primo <td> = data pubblicazione (dd/mm/yyyy)
                self._text_buf.append(data)

        def handle_endtag(self, tag: str) -> None:
            if tag == "tbody":
                self._in_tbody = False
            elif tag == "tr" and self._in_row:
                self._in_row = False
                if self._current and self._current["dist_urls"]:
                    text = " ".join(self._text_buf).strip()
                    if self._current["title"] is None and text:
                        self._current["title"] = text
                    self.entries.append(self._current)
                self._current = None
                self._text_buf = []
            elif tag == "th":
                self._in_th = False
                if self._current is not None:
                    text = " ".join(self._text_buf).strip()
                    if text:
                        self._current["title"] = text
                self._text_buf = []
            elif tag == "td":
                self._in_td = False
                if self._td_index == 1 and self._current is not None:
                    text = " ".join(self._text_buf).strip()
                    # dd/mm/yyyy — regex esplicita: se la fonte cambia
                    # formato, issued resta None in modo evidente.
                    if text and re.fullmatch(r"\d{2}/\d{2}/\d{4}", text):
                        self._current["issued"] = text
                self._text_buf = []

    all_rows: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    pages_scanned = 0
    _ssl_bypass = False

    page = page_start
    robots_skipped = 0
    while pages_scanned < page_max:
        area_url = page_url_template.format(page=page)
        if robots is not None and not robots.can_fetch(area_url):
            # Pagine sequenziali sullo stesso percorso: se robots blocca
            # una pagina, blocca l'intera enumerazione.
            robots_skipped = 1
            break
        time.sleep(page_delay)
        client = HttpClient(timeout=timeout_seconds, user_agent=user_agent)
        result = None
        for attempt in range(1 + max_retries):
            if _ssl_bypass:
                result = client.get(area_url, verify=False)
            else:
                result = client.get(area_url)
                if result.ssl_fallback_used:
                    _ssl_bypass = True
            if result.is_ok and result.response is not None:
                break
            if attempt < max_retries:
                time.sleep(1.0)  # retry dopo 1s

        if result is None or not result.is_ok or result.response is None:
            break  # dopo retry: fine pagina

        html = result.response.text
        parser = LiferayCatalogParser()
        parser.feed(html)

        if not parser.entries:
            break  # pagina vuota = fine paginazione (anche la prima)

        for entry in parser.entries:
            title = entry.get("title") or "unknown"
            issued = entry.get("issued")
            landing = entry.get("landing_url")
            for dist_url in entry.get("dist_urls", []):
                if dist_url in seen_urls:
                    continue
                seen_urls.add(dist_url)
                # Determina formato dall'URL
                fmt = None
                for ext in (".csv", ".xlsx", ".xls", ".rdf", ".zip", ".json"):
                    if ext in dist_url.lower():
                        fmt = ext.lstrip(".").upper()
                        break
                filename = (
                    dist_url.split("/")[-2]
                    if "/documents/" in dist_url
                    else dist_url.split("/")[-1]
                )
                all_rows.append(
                    {
                        "source_id": source_id,
                        "source_kind": "catalog",
                        "protocol": "html",
                        "source_url": base_url,
                        "item_id": filename[:100],
                        "item_name": filename[:100],
                        "item_slug": filename[:100],
                        "title": title,
                        "organization": None,
                        "tags": None,
                        "notes_excerpt": None,
                        "landing_page": landing or area_url,
                        "distribution_url": dist_url,
                        "datastore_active": False,
                        "resource_count": 1,
                        "issued": issued,
                        "modified": None,
                        "url": dist_url,
                        "format": fmt or "UNKNOWN",
                        "prefix": None,
                        "year_signal": None,
                        "topic": topic_hint or "unknown",
                    }
                )

        pages_scanned += 1
        page += 1

    # ── Risoluzione formato per URL extensionless ─────────────────────────────
    # I portali Liferay servono gli anni storici con URL friendly senza
    # estensione (/documents/0/0/2025_VAR_FSC_1_2025/uuid) — 200 text/csv.
    # HEAD concorrente sui soli UNKNOWN per determinare il formato reale.
    unknown_rows = [r for r in all_rows if r["format"] == "UNKNOWN"]
    if unknown_rows:
        from concurrent.futures import ThreadPoolExecutor, as_completed

        def _resolve_one(row: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
            try:
                info = probe_url_headers(row["url"], timeout=8)
                status = info.get("status_code") or 0
                if 200 <= status < 400:
                    fmt = resolve_preview_kind(
                        row["url"],
                        content_type=info.get("content_type"),
                        content_disposition=info.get("content_disposition"),
                    )
                    return row, fmt
            except Exception:
                pass
            return row, None

        resolved = 0
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(_resolve_one, r) for r in unknown_rows]
            for fut in as_completed(futures):
                row, fmt = fut.result()
                if fmt:
                    row["format"] = fmt
                    resolved += 1
        scan_params_note = f"resolved_unknown={resolved}/{len(unknown_rows)}"
    else:
        scan_params_note = None

    scan_params: dict[str, Any] = {
        "method": "liferay_catalog_table",
        "area_pages_scanned": pages_scanned,
    }
    if robots_skipped:
        scan_params["robots_skipped"] = robots_skipped
    if scan_params_note:
        scan_params["format_resolution"] = scan_params_note
    return all_rows, scan_params


def _fetch_error(url: str, result: Any) -> dict[str, Any]:
    """Dettaglio di un fetch fallito: status, errore e URL."""
    response = getattr(result, "response", None)
    err = getattr(result, "err", None)
    status = getattr(response, "status_code", None)
    if err is not None:
        error = str(err)
    elif response is not None:
        error = f"HTTP {status}"
    else:
        error = "no response"
    return {"url": url, "http_code": status, "error": error}


def _page_stat(url: str, result: Any, links: int) -> dict[str, Any]:
    """Dettaglio di una pagina letta: status, dimensione e link trovati."""
    response = getattr(result, "response", None)
    text = getattr(response, "text", "") or ""
    return {
        "url": url,
        "http_code": getattr(response, "status_code", None),
        "content_length": len(text),
        "links": links,
    }


def _scan_area_pages(
    area_pages: list[str],
    topic_hint: str | None,
    source_id: str,
    base_url: str,
    *,
    page_delay: float = 0.2,
    page_url_template: str | None = None,
    page_start: int = 0,
    page_max: int = 200,
    page_stop_on_empty: bool = True,
    user_agent: str | None = None,
    robots: RobotsGuard | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Scan portale HTML via area_pages (nessun second-level crawl).

    Fetch ogni area page direttamente → estrae tutti i link data.
    Tutto il contenido è sulla pagina area, no pagine figlie.

    Se page_url_template è impostato (es. "https://site.it/page={page}"),
    enumera le pagine automaticamente partendo da page_start, fermandosi
    quando trova una pagina vuota (nessun link data) o raggiunge page_max.

    Error handling: nel branch paginato si usa break su errore (perché le
    pagine sono URL sequenziali sullo stesso server — se una cade, cadono
    tutte). Nel branch area_pages legacy si usa continue (ogni URL è
    indipendente, un errore non implica gli altri).

    Returns:
        (rows list, scan_params dict with method / area_pages_scanned)
    """
    all_data_links: list[DataLink] = []
    seen_urls: set[str] = set()
    pages_scanned = 0
    robots_skipped = 0
    page_meta: dict[str, dict[str, str]] = {}
    fetch_errors: list[dict[str, Any]] = []
    page_stats: list[dict[str, Any]] = []

    if page_url_template:
        page = page_start
        # SSL probe: se la prima pagina va in fallback SSL, usa verify=False
        # per tutte le successive (evita overhead SSL per ogni pagina).
        _ssl_bypass = False
        while pages_scanned < page_max:
            area_url = page_url_template.format(page=page)
            if robots is not None and not robots.can_fetch(area_url):
                # Enumerazione sequenziale: robots blocca l'intero percorso.
                robots_skipped = 1
                break
            time.sleep(page_delay)
            client = HttpClient(timeout=5, user_agent=user_agent)
            if _ssl_bypass:
                result = client.get(area_url, verify=False)
            else:
                result = client.get(area_url)
                if result.ssl_fallback_used:
                    _ssl_bypass = True
            if not result.is_ok or result.response is None:
                fetch_errors.append(_fetch_error(area_url, result))
                break
            status = getattr(result.response, "status_code", None)
            if status in {401, 403, 407, 429} or (status is not None and status >= 500):
                fetch_errors.append(_fetch_error(area_url, result))
                break
            page_meta[area_url] = _extract_page_meta(result.response.text)
            links = extract_data_links(area_url, result.response.text)
            page_stats.append(_page_stat(area_url, result, len(links)))
            links_this_page = []
            for link in links:
                if link.url not in seen_urls:
                    seen_urls.add(link.url)
                    link.page_url = area_url
                    links_this_page.append(link)
                    all_data_links.append(link)
            if not links and page_stop_on_empty:
                pages_scanned += 1
                break
            pages_scanned += 1
            page += 1
        area_pages_scanned = pages_scanned
    else:
        for area_url in area_pages:
            if robots is not None and not robots.can_fetch(area_url):
                robots_skipped += 1
                continue
            time.sleep(page_delay)
            client = HttpClient(timeout=15, user_agent=user_agent)
            result = client.get(area_url)
            if not result.is_ok or result.response is None:
                fetch_errors.append(_fetch_error(area_url, result))
                continue
            status = getattr(result.response, "status_code", None)
            if status is not None and status >= 400:
                fetch_errors.append(_fetch_error(area_url, result))
                continue
            page_meta[area_url] = _extract_page_meta(result.response.text)
            links = extract_data_links(area_url, result.response.text)
            page_stats.append(_page_stat(area_url, result, len(links)))
            for link in links:
                if link.url not in seen_urls:
                    seen_urls.add(link.url)
                    link.page_url = area_url
                    all_data_links.append(link)
        area_pages_scanned = len(area_pages)

    rows = [
        _build_row(
            link,
            source_id,
            base_url,
            topic_hint,
            page_meta=page_meta,
            data_page_url=link.page_url or None,
        )
        for link in all_data_links
    ]

    method = (
        "csv_magnet_area_pages_paginated" if page_url_template else "csv_magnet_area_pages_direct"
    )
    scan_params: dict[str, Any] = {
        "method": method,
        "area_pages_scanned": area_pages_scanned,
    }
    if robots_skipped:
        scan_params["robots_skipped"] = robots_skipped
    if fetch_errors:
        scan_params["fetch_errors"] = fetch_errors
    if page_stats:
        scan_params["pages"] = page_stats

    return rows, scan_params


# ─── Collector Interface ──────────────────────────────────────────────────────


def collect(source_id: str, source_cfg: dict[str, Any], captured_at: str) -> CollectorResult:
    """Collect HTML portal stats via CSV magnet quick survey.

    Strategia:
      - sitemap_url → fetch_sitemap_pages (engine/portal) + sample
      - discovery: auto → probe_html_portal (engine/portal) + sample
      - area_pages → _scan_area_pages (full fetch, exact count)
      - homepage only → quick probe only

    Il motore di estrazione e raggruppamento è in
    ``lab_connectors.discovery.links``.
    Questo modulo orchestra: fetch pagine, costruisce righe SO, calcola summary.

    Returns:
        CollectorResult with rows (data link URLs) and summary (stats).
    """
    html_portal_cfg = source_cfg.get("html_portal", {})

    # base_url da config, con fallback a html_portal.homepage
    # (entrambi i campi sono usati nel registry, homepage è più specifico)
    base_url = source_cfg.get("base_url") or html_portal_cfg.get("homepage") or ""
    if not base_url:
        return CollectorResult(
            rows=[],
            summary={"error": "no base_url configured"},
        )
    sitemap_url = html_portal_cfg.get("sitemap_url")
    discovery_mode = html_portal_cfg.get("discovery")  # None | "auto"
    area_pages = html_portal_cfg.get("area_pages", [])
    topic_hint = html_portal_cfg.get("topic_hint")
    delay = html_portal_cfg.get("delay_seconds", 0.2)
    page_url_template = html_portal_cfg.get("page_url_template")
    page_start = html_portal_cfg.get("page_start", 0)
    page_max = html_portal_cfg.get("page_max", 200)
    page_stop_on_empty = html_portal_cfg.get("page_stop_on_empty", True)
    probe_ct = html_portal_cfg.get("probe_content_type", False)
    sample = html_portal_cfg.get("sample_pages", 30)
    extraction_mode = html_portal_cfg.get("extraction")  # None | "liferay_catalog"
    user_agent = source_cfg.get("user_agent")

    rows: list[dict[str, Any]] = []
    scan_params: dict[str, Any] = {}
    robots = RobotsGuard()

    # ── Liferay catalog table (parser strutturato per portali Liferay) ──
    if extraction_mode == "liferay_catalog" and page_url_template:
        timeout_cfg = html_portal_cfg.get("timeout_seconds", 10)
        max_retries = html_portal_cfg.get("max_retries", 1)
        rows, scan_params = _scan_liferay_catalog(
            topic_hint,
            source_id,
            base_url,
            page_delay=delay,
            page_url_template=page_url_template,
            page_start=page_start,
            page_max=page_max,
            timeout_seconds=timeout_cfg,
            max_retries=max_retries,
            user_agent=user_agent,
            robots=robots,
        )

    # ── Sitemap esplicita configurata nel registry ──
    elif sitemap_url:
        pages = fetch_sitemap_pages(sitemap_url, timeout=15)
        if pages:
            rows, scan_params = _scan_sitemap_pages(
                pages,
                topic_hint,
                source_id,
                base_url,
                sample_pages=sample,
                page_delay=delay,
                user_agent=user_agent,
                robots=robots,
            )
        else:
            scan_params = {"error": "sitemap unreachable"}

    # ── Discovery automatico (robots.txt → sitemap → pagine) ──
    elif discovery_mode == "auto":
        profile = probe_html_portal(base_url, timeout=10)
        if profile.sitemap_pages:
            rows, scan_params = _scan_sitemap_pages(
                profile.sitemap_pages,
                topic_hint,
                source_id,
                base_url,
                sample_pages=sample,
                page_delay=delay,
                user_agent=user_agent,
                robots=robots,
            )
        else:
            scan_params = {"error": "auto-discovery: no sitemap found"}

    # ── Area pages esplicite o paginazione ──
    elif area_pages or page_url_template:
        rows, scan_params = _scan_area_pages(
            area_pages,
            topic_hint,
            source_id,
            base_url,
            page_delay=delay,
            page_url_template=page_url_template,
            page_start=page_start,
            page_max=page_max,
            page_stop_on_empty=page_stop_on_empty,
            user_agent=user_agent,
            robots=robots,
        )
    else:
        # Homepage only probe
        if not robots.can_fetch(base_url):
            return CollectorResult(
                rows=[],
                summary={
                    "type": "csv_magnet_error",
                    "message": "robots.txt disallows homepage",
                    "source_id": source_id,
                },
            )
        client = HttpClient(timeout=5, user_agent=user_agent)
        result = client.get(base_url)
        if not result.is_ok or result.response is None:
            err_msg = str(result.err) if result.err else "unknown"
            return CollectorResult(
                rows=[],
                summary={"type": "csv_magnet_error", "message": err_msg},
            )
        page_meta = {base_url: _extract_page_meta(result.response.text)}
        links = extract_data_links(base_url, result.response.text)
        rows = [
            _build_row(
                link, source_id, base_url, topic_hint, page_meta=page_meta, data_page_url=base_url
            )
            for link in links
        ]
        scan_params = {"method": "csv_magnet_homepage_only"}

    # Check for scan error
    if "error" in scan_params:
        summary: dict[str, Any] = {
            "type": "csv_magnet_error",
            "message": scan_params["error"],
            "source_id": source_id,
        }
        if robots.errors:
            summary["robots_error"] = sorted(robots.errors)
        return CollectorResult(rows=[], summary=summary)

    # Content-Type probe (opt-in): arricchisce formato per URL ambigui
    # ESEGUITO PRIMA di _compute_summary — così by_format è già corretto
    if probe_ct:
        _probe_targets = [
            r for r in rows if r.get("url") and r.get("format") in ("?", "ZIP", "BIN")
        ]
        for row in _probe_targets[:20]:  # max 20 probe per run
            try:
                _info = probe_url_headers(row["url"], timeout=5)
                ct_fmt = resolve_preview_kind(
                    row["url"],
                    content_type=_info.get("content_type"),
                    content_disposition=_info.get("content_disposition"),
                )
            except Exception:
                ct_fmt = None
            if ct_fmt:
                row["format"] = ct_fmt

    # Compute summary (groups e statistiche)
    # Ricostruisce DataLink da rows per group_links dopo eventuali probe CT
    _summary_links = [
        DataLink(
            url=r["distribution_url"],
            format=r.get("format", "?"),
            prefix=r.get("prefix", ""),
            years=[r["year_signal"]] if r.get("year_signal") else [],
        )
        for r in rows
    ]
    # Filtra scan_params: _compute_summary accetta solo parametri noti
    _summary_params = {
        k: v
        for k, v in scan_params.items()
        if k in ("method", "total_pages", "pages_probed", "pages_sampled", "area_pages_scanned")
    }
    summary = _compute_summary(_summary_links, rows, topic_hint, **_summary_params)

    summary["type"] = "csv_magnet"
    summary["source_id"] = source_id

    # Homepage branch: _compute_summary senza area_pages_scanned non produce total_links_exact
    if scan_params.get("method") == "csv_magnet_homepage_only":
        summary["total_links_exact"] = len(rows)

    if probe_ct:
        summary["content_type_probes"] = min(
            len([r for r in rows if r.get("format") not in ("?",)]), 20
        )

    if scan_params.get("robots_skipped"):
        summary["robots_skipped"] = scan_params["robots_skipped"]
    if scan_params.get("fetch_errors"):
        summary["fetch_errors"] = scan_params["fetch_errors"]
    if scan_params.get("pages"):
        summary["pages"] = scan_params["pages"]
    if robots.errors:
        summary["robots_error"] = sorted(robots.errors)

    return CollectorResult(rows=rows, summary=summary)
