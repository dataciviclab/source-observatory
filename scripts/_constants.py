"""Costanti condivise tra gli script di source-observatory.

Le costanti di path sono importate da ``so_mcp._paths`` (unica fonte).
Le utility (validate_schema, stale_reason, load/save) rimangono qui.

``so_mcp`` e' un package installato — import diretto, nessun sys.path hack.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import jsonschema

# Format scoring e stale-reason vivono nel motore: re-export per il centrale.
from scripts.collectors.base import (  # noqa: F401
    STALE_REASON_NOT_CATALOG_WATCH as STALE_REASON_NOT_CATALOG_WATCH,
)
from scripts.collectors.base import (  # noqa: F401
    STALE_REASON_UNSCOPED_FALLBACK as STALE_REASON_UNSCOPED_FALLBACK,
)
from scripts.engine.formats import (  # noqa: F401
    FORMAT_CSV_KEYWORDS as FORMAT_CSV_KEYWORDS,
)
from scripts.engine.formats import (  # noqa: F401
    FORMAT_PRIORITY as FORMAT_PRIORITY,
)
from scripts.engine.formats import (  # noqa: F401
    format_score as format_score,
)
from so_mcp._paths import (
    CATALOG_INVENTORY_DIR_PATH as CATALOG_INVENTORY_DIR_PATH,  # noqa: F401 — re‑export per scripts
)
from so_mcp._paths import (
    CATALOG_INVENTORY_REPORT_PATH as CATALOG_INVENTORY_REPORT_PATH,  # noqa: F401
)
from so_mcp._paths import (
    CATALOG_SIGNALS_PATH as CATALOG_SIGNALS_PATH,  # noqa: F401
)
from so_mcp._paths import (
    CHECK_PARQUET_PATH as CHECK_PARQUET_PATH,  # noqa: F401
)
from so_mcp._paths import (
    INVENTORY_PARQUET_PATH as INVENTORY_PARQUET_PATH,  # noqa: F401
)
from so_mcp._paths import (
    RADAR_HISTORY_PATH as RADAR_HISTORY_PATH,  # noqa: F401
)
from so_mcp._paths import (
    RADAR_SUMMARY_PATH as RADAR_SUMMARY_PATH,  # noqa: F401
)
from so_mcp._paths import (
    REGISTRY_PATH as REGISTRY_PATH,  # noqa: F401
)
from so_mcp._paths import (
    SCHEMA_DIR_PATH as SCHEMA_DIR_PATH,  # noqa: F401
)
from so_mcp._paths import (
    STATUS_MD_PATH as STATUS_MD_PATH,  # noqa: F401
)
from so_mcp._paths import (
    VALIDATED_PARQUET_PATH as VALIDATED_PARQUET_PATH,  # noqa: F401
)

# Repo root per path non esportati da so_mcp._paths (solo script).
_REPO_ROOT = Path(__file__).resolve().parents[1]


def validate_schema(instance: dict, schema_name: str) -> None:
    """Validate a dict against the JSON schema file in schemas/."""
    schema_path = SCHEMA_DIR_PATH / schema_name
    if not schema_path.exists():
        print(f"⚠️  Schema {schema_name} non trovato — skip validazione")
        return
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    try:
        jsonschema.validate(instance=instance, schema=schema)
    except jsonschema.ValidationError as exc:
        print(f"❌ Validazione fallita ({schema_name}): {exc.message}")
        raise


# ── Format priority ranking ──────────────────────────────────────────────────
# Definizione unica nel motore: ``scripts.engine.formats`` (re-export in testa).


# Canonical stale_reason taxonomy for catalog-inventory error classification.
# Used by build_catalog_inventory.py to tag stale rows.
STALE_REASON_TAGS = {
    "source_500": "HTTP 500 — Internal Server Error",
    "source_503": "HTTP 503 — Service Unavailable",
    "source_403": "HTTP 403 — Forbidden (WAF/blocco)",
    "source_429": "HTTP 429 — Too Many Requests (rate limit)",
    "timeout": "Connection or application timeout",
    "ssl_error": "SSL/TLS handshake failure",
    "connection_error": "TCP connection failed",
    "dns_error": "DNS resolution failed",
    "unknown": "Unclassified error",
}


def stale_reason_from_exception(exc: Exception) -> str:
    """Map an exception to a canonical stale_reason tag."""
    msg = str(exc).lower()
    if "500" in msg or "internal server error" in msg:
        return "source_500"
    if "503" in msg or "service unavailable" in msg:
        return "source_503"
    if "429" in msg or "too many requests" in msg:
        return "source_429"
    if "403" in msg or "forbidden" in msg:
        return "source_403"
    if "connecttimeout" in msg or "connection timed out" in msg or "timed out" in msg:
        return "timeout"
    if "ssl_error" in msg or "sslv3" in msg or "tls" in msg or "ssl" in msg:
        return "ssl_error"
    if "connection error" in msg or "connectionerror" in msg or "connect" in msg:
        return "connection_error"
    if (
        "resolution error" in msg
        or "resolutionerror" in msg
        or "name or service not known" in msg
        or "getaddrinfo" in msg
    ):
        return "dns_error"
    return "unknown"


def load_radar_history(path: Path | None = None) -> dict:
    """Load radar history JSON. Returns empty dict if file missing."""
    p = path or RADAR_HISTORY_PATH
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_radar_history(history: dict, path: Path | None = None) -> None:
    """Save radar history JSON."""
    p = path or RADAR_HISTORY_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(history, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def append_radar_probe(history: dict, probe_date: str, sources: list[dict]) -> dict:
    """Append a probe result to radar history, keeping last 14 days."""
    if "probes" not in history:
        history["probes"] = []

    history["probes"].append(
        {
            "probe_date": probe_date,
            "captured_at": datetime.now(timezone.utc).isoformat(),
            "sources": sources,
        }
    )

    # Keep only last 14 days
    cutoff = len(history["probes"]) - 14
    if cutoff > 0:
        history["probes"] = history["probes"][cutoff:]

    return history


def load_registry(path: Path | None = None) -> dict:
    """Load sources registry YAML. Defaults to REGISTRY_PATH."""
    import yaml

    p = path or REGISTRY_PATH
    with p.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise ValueError(f"Registry YAML at {p} must contain a top-level mapping.")
    return data


def save_registry(path: Path | None, registry: dict) -> None:
    """Save registry YAML. Defaults to REGISTRY_PATH."""
    import yaml

    class _RegistryDumper(yaml.SafeDumper):
        """Mantiene le sequenze indentate come nel registry storico."""

        def increase_indent(self, flow: bool = False, indentless: bool = False):
            return super().increase_indent(flow, False)

    p = path or REGISTRY_PATH
    with p.open("w", encoding="utf-8") as fh:
        yaml.dump(
            registry,
            fh,
            Dumper=_RegistryDumper,
            sort_keys=False,
            allow_unicode=True,
            default_flow_style=False,
        )


# ── Utility generiche ──────────────────────────────────────────────────────────


def safe_str(v: object) -> str | None:
    """Convert a value to string, handling pandas NaN and None."""
    import math

    if v is None:
        return None
    if isinstance(v, float) and (math.isnan(v) or v != v):
        return None
    return str(v)


def get_red_source_ids(radar_path: Path | None = None) -> list[str]:
    """Read radar_summary.json and return list of RED source IDs.

    Returns empty list if file is missing or unreadable.
    """
    path = radar_path or RADAR_SUMMARY_PATH
    if not path.exists():
        return []
    try:
        radar = json.loads(path.read_text(encoding="utf-8"))
        return [s["id"] for s in radar.get("sources", []) if s.get("status") == "RED"]
    except Exception:
        return []
