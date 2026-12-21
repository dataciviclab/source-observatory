"""Probe settimanale centralizzato degli URL referenziati dai dataset Lab-wide.

Risolve i dataset da ACB (``topic_index.json``, branch ``context``), legge i
``dataset.yml`` dei repo (per ora dal workspace locale), estrae gli URL
referenziati riusando ``scripts.catalog.upstream`` e ne salva i validatori HTTP
(``ETag`` / ``Last-Modified`` / ``Content-Length``). Il probe usa
``HttpClient`` (HEAD + GET Range in streaming, senza leggere il body).

Il confronto con lo snapshot precedente produce un ``change_log`` con stati
separati in categorie:

- ``change``: ``changed`` (validatori diversi);
- ``stable``: ``unchanged``;
- ``config``: ``new`` / ``removed`` (target aggiunto/rimosso dai config);
- ``health``: ``missing`` (404/410), ``http_error`` (altri 4xx/5xx);
- ``unobserved``: ``unknown`` (ok ma senza validatori), ``unreachable``
  (rete/timeout/TLS; con ``error_kind`` per la causa).

Niente download del contenuto; senza validatori non si deduce un cambio.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import requests
import yaml
from lab_connectors.http import CircuitOpenError, HttpClient
from lab_connectors.http.types import HttpFallbackError

from scripts.catalog.upstream import extract_upstream_from_source
from scripts.paths import REFERENCED_URLS_DIR_PATH

SCHEMA_VERSION = 2
STATE_CATEGORIES = {
    "changed": "change",
    "unchanged": "stable",
    "new": "config",
    "removed": "config",
    "missing": "health",
    "http_error": "health",
    "unknown": "unobserved",
    "unreachable": "unobserved",
}
TOPIC_INDEX_URL = (
    "https://raw.githubusercontent.com/dataciviclab/agent-context-builder/context/topic_index.json"
)
TOPIC_INDEX_LABEL = "agent-context-builder:context:topic_index.json"
USER_AGENT = "DataCivicLab-SourceObservatory/1.0 (referenced-urls)"
DEFAULT_WORKERS = 8
PROBE_TIMEOUT = 12

_PLACEHOLDER_RE = re.compile(r"\{[^}]+\}")

ProbeFn = Callable[[str], dict[str, Any]]


@dataclass(frozen=True)
class LocalConfig:
    """Un ``dataset.yml`` trovato nel workspace locale."""

    repo: str
    slug: str
    path: str
    text: str


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ── ACB topic_index ──────────────────────────────────────────────────────────


def parse_topic_index(data: dict[str, Any]) -> list[dict[str, str]]:
    """Estrae ``{slug, source_id, repo}`` dai dataset di ACB topic_index.

    Supporta la forma canonica (``datasets`` è una mappa display-name → lista
    di entry) e una lista piatta. Entry senza ``slug`` ignorate.
    """
    raw = data.get("datasets")
    buckets: list[Any]
    if isinstance(raw, dict):
        buckets = list(raw.values())
    elif isinstance(raw, list):
        buckets = raw
    else:
        return []

    out: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for bucket in buckets:
        items = bucket if isinstance(bucket, list) else [bucket]
        for item in items:
            if not isinstance(item, dict):
                continue
            slug = str(item.get("slug") or "").strip()
            if not slug:
                continue
            repo = str(item.get("registry_source") or "").strip()
            source_id = str(item.get("source_id") or "").strip()
            key = (repo, slug)
            if key in seen:
                continue
            seen.add(key)
            out.append({"slug": slug, "source_id": source_id, "repo": repo})
    return out


def fetch_topic_index(url: str = TOPIC_INDEX_URL, timeout: int = 30) -> dict[str, Any]:
    """Scarica ``topic_index.json`` canonico (raw GitHub, pubblico)."""
    client = HttpClient(timeout=timeout, user_agent=USER_AGENT)
    result = client.get(url)
    if not result.is_ok or result.response is None or result.response.status_code >= 400:
        status = result.response.status_code if result.response is not None else "-"
        raise RuntimeError(f"topic_index fetch failed ({status}): {url}")
    payload = json.loads(result.response.text)
    if not isinstance(payload, dict):
        raise ValueError("topic_index non è un oggetto JSON")
    return payload


# ── Config locali ────────────────────────────────────────────────────────────


def _repo_dir_for(path: Path, workspace_root: Path) -> Path | None:
    """Directory del repo che contiene ``path`` (marcatore ``.git``)."""
    cur = path.parent
    while cur != workspace_root and workspace_root in cur.parents:
        if (cur / ".git").exists():
            return cur
        cur = cur.parent
    # Fallback per checkout senza .git (es. export): pyproject o registry.
    cur = path.parent
    while cur != workspace_root and workspace_root in cur.parents:
        if (cur / "registry" / "registry.json").is_file() or (cur / "pyproject.toml").is_file():
            return cur
        cur = cur.parent
    return None


def load_workspace_configs(workspace_root: Path) -> list[LocalConfig]:
    """Individua tutti i ``dataset.yml`` del workspace e il loro repo."""
    root = workspace_root.resolve()
    out: list[LocalConfig] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            d for d in dirnames if d not in {"node_modules", ".venv", ".git", "__pycache__"}
        )
        if "dataset.yml" not in filenames:
            continue
        path = Path(dirpath) / "dataset.yml"
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
            cfg = yaml.safe_load(text) or {}
        except (OSError, yaml.YAMLError):
            continue
        if not isinstance(cfg, dict):
            continue
        slug = str(((cfg.get("dataset") or {}).get("name")) or "").strip()
        if not slug:
            continue
        repo_dir = _repo_dir_for(path, root)
        if repo_dir is None:
            continue
        out.append(
            LocalConfig(
                repo=repo_dir.name,
                slug=slug,
                path=path.relative_to(root).as_posix(),
                text=text,
            )
        )
    return out


# ── Risoluzione target URL ───────────────────────────────────────────────────


def _resolve_url_template(template: str, latest_year: int | None) -> tuple[str | None, str | None]:
    """URL concreto e motivo di non risoluzione (``None`` se ok)."""
    placeholders = _PLACEHOLDER_RE.findall(template)
    unknown = [p for p in placeholders if p != "{year}"]
    if unknown:
        return None, "unresolved_placeholder:" + ",".join(sorted(set(unknown)))
    if "{year}" in placeholders:
        if latest_year is None:
            return None, "no_year_for_placeholder"
        return template.replace("{year}", str(latest_year)), None
    return template, None


def _latest_year(cfg: dict[str, Any]) -> int | None:
    years = (cfg.get("dataset") or {}).get("years")
    if not isinstance(years, list):
        return None
    ints = [int(y) for y in years if isinstance(y, (int, float)) or str(y).isdigit()]
    return max(ints) if ints else None


def _resolve_source_url(
    template: str,
    args: dict[str, Any],
    latest_year: int | None,
) -> tuple[str | None, str | None]:
    """Come il toolkit: ``url`` (+ ``{year}``) più ``url_suffix_by_year[anno]``.

    Regola di ``toolkit.raw._fetch_utils._format_args``: il suffisso dell'anno
    va accodato all'URL; se manca per quell'anno il suffisso è vuoto. Senza un
    anno non si può scegliere il suffisso: meglio ``unresolved`` che probeare
    la base URL sbagliata (404 garantito su questi portali).
    """
    suffix_map = args.get("url_suffix_by_year")
    if isinstance(suffix_map, dict) and latest_year is None:
        return None, "no_year_for_url_suffix"
    resolved, reason = _resolve_url_template(template, latest_year)
    if resolved is None:
        return None, reason
    if isinstance(suffix_map, dict):
        suffix = suffix_map.get(latest_year, "")
        if isinstance(suffix, str):
            resolved += suffix
    return resolved, None


def resolve_targets(
    entries: list[dict[str, str]],
    configs: list[LocalConfig],
) -> dict[str, Any]:
    """Costruisce i target URL deduplicati dai dataset ACB e dai config."""
    by_key: dict[tuple[str, str], LocalConfig] = {}
    for cfg in configs:
        by_key.setdefault((cfg.repo, cfg.slug), cfg)

    targets: dict[str, dict[str, Any]] = {}
    unresolved: list[dict[str, Any]] = []
    stats: Counter[str] = Counter()
    stats["datasets_acb"] = len(entries)

    for entry in entries:
        slug = entry["slug"]
        repo = entry["repo"]
        cfg_record = by_key.get((repo, slug))
        if cfg_record is None:
            stats["config_missing"] += 1
            continue
        try:
            raw_cfg = yaml.safe_load(cfg_record.text) or {}
        except yaml.YAMLError:
            stats["config_invalid"] += 1
            continue
        if not isinstance(raw_cfg, dict):
            stats["config_invalid"] += 1
            continue
        stats["config_found"] += 1
        latest_year = _latest_year(raw_cfg)
        raw_sources = (raw_cfg.get("raw") or {}).get("sources") or []
        url_refs: list[tuple[str, str | None, str | None]] = []
        seen_refs: set[tuple[str, str]] = set()
        for source in raw_sources if isinstance(raw_sources, list) else []:
            if not isinstance(source, dict):
                continue
            stype = str(source.get("type") or "")
            raw_args = source.get("args")
            args: dict[str, Any] = raw_args if isinstance(raw_args, dict) else {}
            for ref in extract_upstream_from_source(source):
                if ref.get("kind") != "url":
                    continue
                template = str(ref.get("id") or "")
                ref_key = (stype, template)
                if not template or ref_key in seen_refs:
                    continue
                seen_refs.add(ref_key)
                if stype in ("http_file", "http_post_file"):
                    resolved, reason = _resolve_source_url(template, args, latest_year)
                else:
                    resolved, reason = _resolve_url_template(template, latest_year)
                url_refs.append((template, resolved, reason))
        if not url_refs:
            stats["no_url_refs"] += 1
            continue
        stats["datasets_with_url_refs"] += 1

        for template, resolved, reason in url_refs:
            if resolved is None:
                unresolved.append(
                    {
                        "template": template,
                        "reason": reason,
                        "dataset": slug,
                        "repo": repo,
                        "config_path": cfg_record.path,
                    }
                )
                continue
            target = targets.setdefault(
                resolved,
                {
                    "url": resolved,
                    "template": template if template != resolved else None,
                    "year": latest_year if template != resolved else None,
                    "datasets": [],
                },
            )
            dataset_identity = {
                "slug": slug,
                "source_id": entry.get("source_id") or "",
                "repo": repo,
                "config_path": cfg_record.path,
            }
            if dataset_identity not in target["datasets"]:
                target["datasets"].append(dataset_identity)

    return {
        "targets": {u: targets[u] for u in sorted(targets)},
        "unresolved": unresolved,
        "stats": dict(stats),
    }


# ── Probe HTTP ───────────────────────────────────────────────────────────────


def _header(headers: Any, name: str) -> str | None:
    """Header case-insensitive (requests usa CaseInsensitiveDict, i test dict)."""
    if headers is None:
        return None
    value = headers.get(name)
    if value is None:
        lowered = name.lower()
        for key, candidate in headers.items():
            if str(key).lower() == lowered:
                value = candidate
                break
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def classify_probe_error(exc: BaseException | None) -> str:
    """Causa leggibile di un errore di probe (per non confondere rete e fonte)."""
    if exc is None:
        return "unknown"
    if isinstance(exc, CircuitOpenError):
        return "circuit_open"
    if isinstance(exc, HttpFallbackError):
        errors = (exc.primary_error, exc.fallback_error)
        if any(isinstance(e, requests.exceptions.SSLError) for e in errors):
            return "tls"
        return classify_probe_error(exc.fallback_error)
    if isinstance(exc, requests.exceptions.Timeout):
        return "timeout"
    if isinstance(exc, requests.exceptions.SSLError):
        return "tls"
    if isinstance(exc, requests.exceptions.ConnectionError):
        text = str(exc).lower()
        if any(
            marker in text
            for marker in (
                "nameresolution",
                "name or service not known",
                "nodename nor servname",
                "temporary failure in name resolution",
            )
        ):
            return "dns"
        return "connection"
    return "other"


def _response_probe(resp: Any, method: str) -> dict[str, Any]:
    headers = getattr(resp, "headers", None)
    content_length: int | None = None
    status = int(resp.status_code)
    if status == 206:
        content_range = _header(headers, "Content-Range") or ""
        tail = content_range.split("/")[-1].strip()
        content_length = int(tail) if tail.isdigit() else None
    else:
        raw_len = _header(headers, "Content-Length")
        content_length = int(raw_len) if raw_len and raw_len.isdigit() else None
    return {
        "status_code": status,
        "method": method,
        "etag": _header(headers, "ETag"),
        "last_modified": _header(headers, "Last-Modified"),
        "content_length": content_length,
        "content_type": _header(headers, "Content-Type"),
        "final_url": str(getattr(resp, "url", "") or ""),
        "error": None,
        "error_kind": None,
    }


def _close_response(resp: Any) -> None:
    closer = getattr(resp, "close", None)
    if callable(closer):
        closer()


def probe_url_validators(
    url: str,
    *,
    timeout: int = PROBE_TIMEOUT,
    user_agent: str = USER_AGENT,
) -> dict[str, Any]:
    """HEAD e fallback GET Range in streaming senza leggere il body.

    Rispetto a ``probe_url_headers`` conserva la causa dell'errore
    (``error_kind``) e non dipende da un'eccezione generica; il body della
    risposta GET non viene mai consumato (serve solo per gli header).
    """
    client = HttpClient(timeout=timeout, user_agent=user_agent, max_retries=1)
    try:
        head_result = client.head(url)
        head_resp = head_result.response
        if head_result.is_ok and head_resp is not None:
            if head_resp.status_code < 400:
                return _response_probe(head_resp, "head")
            _close_response(head_resp)

        range_result = client.get(url, headers={"Range": "bytes=0-0"}, stream=True)
        range_resp = range_result.response
        if range_result.is_ok and range_resp is not None:
            try:
                return _response_probe(range_resp, "get_range")
            finally:
                _close_response(range_resp)

        exc = range_result.err or head_result.err
        return {
            "status_code": None,
            "method": None,
            "etag": None,
            "last_modified": None,
            "content_length": None,
            "content_type": None,
            "final_url": None,
            "error": f"{type(exc).__name__}: {exc}"[:200] if exc else "HEAD/GET failed",
            "error_kind": classify_probe_error(exc),
        }
    finally:
        client.close()


def _normalise_probe(info: dict[str, Any]) -> dict[str, Any]:
    return {
        "status_code": info.get("status_code"),
        "method": info.get("method"),
        "etag": info.get("etag"),
        "last_modified": info.get("last_modified"),
        "content_length": info.get("content_length"),
        "content_type": info.get("content_type"),
        "final_url": info.get("final_url"),
        "error": info.get("error"),
        "error_kind": info.get("error_kind"),
    }


def _default_probe(url: str) -> dict[str, Any]:
    return probe_url_validators(url, timeout=PROBE_TIMEOUT, user_agent=USER_AGENT)


def probe_targets(
    targets: dict[str, dict[str, Any]],
    *,
    probe_fn: ProbeFn | None = None,
    workers: int = DEFAULT_WORKERS,
) -> dict[str, dict[str, Any]]:
    """Probe concorrente dei target URL. Un errore diventa ``unreachable``, non eccezione."""
    fn = probe_fn or _default_probe
    urls = sorted(targets)
    results: dict[str, dict[str, Any]] = {}

    def one(url: str) -> tuple[str, dict[str, Any]]:
        try:
            return url, _normalise_probe(fn(url))
        except Exception as exc:  # noqa: BLE001 — un probe fallito non ferma il batch
            return url, {
                "status_code": None,
                "method": None,
                "etag": None,
                "last_modified": None,
                "content_length": None,
                "content_type": None,
                "final_url": None,
                "error": f"{type(exc).__name__}: {exc}"[:200],
                "error_kind": classify_probe_error(exc),
            }

    if not urls:
        return results
    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        futures = [ex.submit(one, u) for u in urls]
        for future in as_completed(futures):
            url, probe = future.result()
            results[url] = probe
    return {u: results[u] for u in urls}


def build_snapshot(
    resolved: dict[str, Any],
    probes: dict[str, dict[str, Any]],
    *,
    source_label: str = TOPIC_INDEX_LABEL,
) -> dict[str, Any]:
    """Snapshot serializzabile: target + probe + statistiche di risoluzione."""
    urls: dict[str, Any] = {}
    for url, meta in resolved["targets"].items():
        if url not in probes:
            continue
        urls[url] = {**meta, "probe": probes[url]}
    state_counts = Counter(probe_kind(p) for p in probes.values())
    error_counts = Counter(str(p.get("error_kind")) for p in probes.values() if p.get("error_kind"))
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": _now_iso(),
        "source": source_label,
        "stats": resolved.get("stats", {}),
        "probe_summary": {
            "states": dict(state_counts),
            "error_kinds": dict(error_counts),
        },
        "unresolved": resolved.get("unresolved", []),
        "urls": urls,
    }


# ── Confronto validatori e change log ────────────────────────────────────────


def probe_kind(probe: dict[str, Any] | None) -> str:
    """Stato del probe: ``ok_validated``, ``ok_no_validators``, ``missing``, ..."""
    if not probe:
        return "unreachable"
    if probe.get("error"):
        return "unreachable"
    status = probe.get("status_code")
    if status is None:
        return "unreachable"
    if status in (404, 410):
        return "missing"
    if not (200 <= int(status) < 400):
        return "http_error"
    if probe.get("etag") or probe.get("last_modified"):
        return "ok_validated"
    return "ok_no_validators"


def compare_validators(previous: dict[str, Any] | None, current: dict[str, Any] | None) -> str:
    """``same`` / ``different`` / ``unknown`` (stesse regole di ADR-007).

    1. entrambi con ETag → confronto ETag;
    2. entrambi con Last-Modified → date uguali e, se presenti su entrambi,
       Content-Length uguali;
    3. altrimenti ``unknown``: senza validatori non si indovina.
    """
    if not previous or not current:
        return "unknown"
    prev_etag, prev_lm = previous.get("etag"), previous.get("last_modified")
    curr_etag, curr_lm = current.get("etag"), current.get("last_modified")
    if prev_etag and curr_etag:
        return "same" if prev_etag == curr_etag else "different"
    if prev_lm and curr_lm:
        if prev_lm != curr_lm:
            return "different"
        prev_len, curr_len = previous.get("content_length"), current.get("content_length")
        if prev_len is not None and curr_len is not None and prev_len != curr_len:
            return "different"
        return "same"
    return "unknown"


def _probe_summary(probe: dict[str, Any] | None) -> dict[str, Any] | None:
    if not probe:
        return None
    return {
        "status_code": probe.get("status_code"),
        "method": probe.get("method"),
        "etag": probe.get("etag"),
        "last_modified": probe.get("last_modified"),
        "content_length": probe.get("content_length"),
        "content_type": probe.get("content_type"),
        "error": probe.get("error"),
        "error_kind": probe.get("error_kind"),
    }


def _classify_url(
    previous: dict[str, Any] | None,
    current: dict[str, Any] | None,
) -> str:
    if previous is None:
        return "new"
    if current is None:
        return "removed"

    curr_kind = probe_kind(current.get("probe"))
    if curr_kind == "missing":
        return "missing"
    if curr_kind == "unreachable":
        return "unreachable"
    if curr_kind == "http_error":
        return "http_error"
    if curr_kind == "ok_no_validators":
        return "unknown"
    prev_kind = probe_kind(previous.get("probe"))
    if prev_kind != "ok_validated":
        return "unknown"
    verdict = compare_validators(previous.get("probe"), current.get("probe"))
    return {"same": "unchanged", "different": "changed"}.get(verdict, "unknown")


def build_change_log(
    previous: dict[str, Any] | None,
    current: dict[str, Any],
) -> dict[str, Any]:
    """Confronta due snapshot e aggrega gli esiti per URL, categoria e dataset."""
    prev_urls: dict[str, Any] = (previous or {}).get("urls") or {}
    curr_urls: dict[str, Any] = current.get("urls") or {}
    all_urls = sorted(set(prev_urls) | set(curr_urls))

    changes: dict[str, Any] = {}
    counts: Counter[str] = Counter()
    counts_by_category: Counter[str] = Counter()
    by_dataset: dict[str, dict[str, Any]] = {}

    for url in all_urls:
        prev_entry = prev_urls.get(url)
        curr_entry = curr_urls.get(url)
        state = _classify_url(prev_entry, curr_entry)
        category = STATE_CATEGORIES[state]
        counts[state] += 1
        counts_by_category[category] += 1
        datasets = (curr_entry or prev_entry or {}).get("datasets") or []
        entry = {
            "state": state,
            "category": category,
            "datasets": datasets,
            "template": (curr_entry or prev_entry or {}).get("template"),
            "year": (curr_entry or prev_entry or {}).get("year"),
            "previous": _probe_summary((prev_entry or {}).get("probe")),
            "current": _probe_summary((curr_entry or {}).get("probe")),
        }
        changes[url] = entry
        for ds in datasets:
            slug = str(ds.get("slug") or "")
            if not slug:
                continue
            agg = by_dataset.setdefault(
                slug,
                {
                    "source_id": ds.get("source_id") or "",
                    "repo": ds.get("repo") or "",
                    "states": Counter(),
                },
            )
            agg["states"][state] += 1

    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": current.get("generated_at") or _now_iso(),
        "previous_generated_at": (previous or {}).get("generated_at"),
        "baseline": previous is None,
        "counts": dict(counts),
        "counts_by_category": dict(counts_by_category),
        "by_dataset": {
            slug: {**agg, "states": dict(agg["states"])} for slug, agg in sorted(by_dataset.items())
        },
        "urls": changes,
    }


# ── Orchestrazione / CLI ─────────────────────────────────────────────────────


def run_watch(
    *,
    topic_index: dict[str, Any],
    configs: list[LocalConfig],
    out_dir: Path,
    probe_fn: ProbeFn | None = None,
    workers: int = DEFAULT_WORKERS,
    max_urls: int | None = None,
    source_label: str = TOPIC_INDEX_LABEL,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Risolve, probea, salva snapshot e change_log (vs ``latest.json``)."""
    entries = parse_topic_index(topic_index)
    resolved = resolve_targets(entries, configs)
    if max_urls is not None:
        keep = dict(list(resolved["targets"].items())[: max(0, max_urls)])
        resolved = {**resolved, "targets": keep}
    probes = probe_targets(resolved["targets"], probe_fn=probe_fn, workers=workers)
    snapshot = build_snapshot(resolved, probes, source_label=source_label)

    latest_path = out_dir / "latest.json"
    previous: dict[str, Any] | None = None
    if latest_path.exists():
        try:
            loaded = json.loads(latest_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                previous = loaded
        except (OSError, json.JSONDecodeError):
            previous = None
    change_log = build_change_log(previous, snapshot)

    out_dir.mkdir(parents=True, exist_ok=True)
    _write_json(latest_path, snapshot)
    _write_json(out_dir / "change_log.json", change_log)
    return snapshot, change_log


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Probe centralizzato degli URL referenziati dai dataset.yml (via ACB)."
    )
    parser.add_argument(
        "--workspace-root",
        type=Path,
        default=Path(os.environ["DATACIVICLAB_WORKSPACE"])
        if os.environ.get("DATACIVICLAB_WORKSPACE")
        else None,
        help="Radice del workspace con i repo locali (default: $DATACIVICLAB_WORKSPACE).",
    )
    parser.add_argument(
        "--topic-index",
        type=Path,
        default=None,
        help="File topic_index.json di ACB (default: scarica dal branch context).",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=REFERENCED_URLS_DIR_PATH,
        help="Directory output per latest.json e change_log.json.",
    )
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS)
    parser.add_argument("--max-urls", type=int, default=None, help="Limite URL (test/prova).")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if args.workspace_root is None:
        print(
            "❌ Serve --workspace-root (o DATACIVICLAB_WORKSPACE) per leggere i dataset.yml",
            file=sys.stderr,
        )
        return 2
    if args.topic_index is not None:
        topic_index = json.loads(args.topic_index.read_text(encoding="utf-8"))
    else:
        topic_index = fetch_topic_index()
    configs = load_workspace_configs(args.workspace_root)
    snapshot, change_log = run_watch(
        topic_index=topic_index,
        configs=configs,
        out_dir=args.out_dir,
        workers=args.workers,
        max_urls=args.max_urls,
    )
    print(
        f"URL probeati: {len(snapshot['urls'])} · "
        f"stati: {json.dumps(change_log['counts'], ensure_ascii=False)}"
    )
    print(f"→ {args.out_dir / 'latest.json'}")
    print(f"→ {args.out_dir / 'change_log.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
