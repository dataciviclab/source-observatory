"""
Shared artifact infrastructure for SO MCP modules.

Path constants, artifact resolution (local/GCS), env loading, and helper
utilities used by all other ``so_mcp/_*.py`` modules.

Sibling modules import via ``from . import _artifact`` (package-relative import,
relying on ``so_mcp/`` being installed or ``so_mcp/`` being in ``sys.path``).

Path constants live in ``so_mcp/_paths.py`` — imported normally, no sys.path hack.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

import duckdb
from lab_connectors.gcs.paths import CLEAN_BUCKET, parse_gs_url
from lab_connectors.http import HttpClient

from ._paths import (
    CATALOG_INVENTORY_REPORT_PATH,
    CATALOG_SIGNALS_PATH,
    CHECK_PARQUET_PATH,
    INVENTORY_PARQUET_PATH,
    RADAR_HISTORY_PATH,
    RADAR_SUMMARY_PATH,
    REGISTRY_PATH,
    STATUS_MD_PATH,
    VALIDATED_PARQUET_PATH,
)

# Repo root for relative path display and env file resolution.
_REPO_ROOT = Path(__file__).resolve().parents[1]

_CHECK_PARQUET = CHECK_PARQUET_PATH  # old path, kept for fallback
_VALIDATED_PARQUET = VALIDATED_PARQUET_PATH
_INVENTORY_PARQUET = INVENTORY_PARQUET_PATH
_INVENTORY_REPORT = CATALOG_INVENTORY_REPORT_PATH
_SIGNALS_JSON = CATALOG_SIGNALS_PATH
_RADAR_JSON = RADAR_SUMMARY_PATH
_RADAR_HISTORY_JSON = RADAR_HISTORY_PATH
_STATUS_MD = STATUS_MD_PATH
_REGISTRY_YAML = REGISTRY_PATH
_DEFAULT_CACHE_MAX_AGE_HOURS = 24
_DEFAULT_TIMESTAMP_TOLERANCE_MINUTES = 60
_GCS_INFO_CACHE: dict[str, tuple[float, dict[str, Any] | None]] = {}


class StaleArtifactError(RuntimeError):
    """Nessun artifact valido e fresco: meglio un errore esplicito."""


# ── GCS prefix defaults ──────────────────────────────────────────────────────

_DEFAULT_GCS_PREFIXES: dict[str, str] = {
    "CATALOG_INVENTORY_GCS_PREFIX": f"gs://{CLEAN_BUCKET}/catalog_inventory",
}

_SOURCE_CHECK_ARTIFACT = "source_check_results.parquet"
_CATALOG_INVENTORY_ARTIFACT = "catalog_inventory_latest.parquet"
_CATALOG_INVENTORY_REPORT_ARTIFACT = "catalog_inventory_report.json"

# ── Env loading (lazy, once) ─────────────────────────────────────────────────

_ENV_LOADED = False


def _load_env_file_once() -> None:
    global _ENV_LOADED
    if _ENV_LOADED:
        return
    _ENV_LOADED = True
    env_path = Path(os.environ.get("SO_ENV_FILE") or _REPO_ROOT.parent / ".env")
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        key = key.strip()
        value = value.strip().strip("'\"")
        if key and key not in os.environ:
            os.environ[key] = value


def _env(name: str) -> str | None:
    _load_env_file_once()
    value = os.environ.get(name)
    return value.strip() if value and value.strip() else None


def _artifact_backend() -> str:
    backend = (_env("SO_ARTIFACT_BACKEND") or "auto").lower()
    if backend not in {"auto", "gcs", "local"}:
        return "auto"
    return backend


def _cache_max_age_hours() -> int:
    raw = _env("SO_CACHE_MAX_AGE_HOURS")
    if raw is None:
        return _DEFAULT_CACHE_MAX_AGE_HOURS
    try:
        return max(1, int(raw))
    except ValueError:
        return _DEFAULT_CACHE_MAX_AGE_HOURS


def _gcs_prefix(env_name: str) -> str | None:
    return _env(f"SO_{env_name}") or _env(env_name) or _DEFAULT_GCS_PREFIXES.get(env_name)


def _timestamp_tolerance_minutes() -> int:
    raw = _env("SO_ARTIFACT_TIMESTAMP_TOLERANCE_MINUTES")
    if raw is None:
        return _DEFAULT_TIMESTAMP_TOLERANCE_MINUTES
    try:
        return max(0, int(raw))
    except ValueError:
        return _DEFAULT_TIMESTAMP_TOLERANCE_MINUTES


def _parse_timestamp(value: Any) -> datetime | None:
    """Parse ISO/date/HTTP-date in un datetime UTC; None se non interpretabile."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = parsedate_to_datetime(text)
        except (TypeError, ValueError):
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _gcs_object_info(uri: str, *, timeout: int = 5) -> dict[str, Any] | None:
    """HEAD pubblico GCS: Last-Modified/generation, con cache breve."""
    now = time.monotonic()
    cached = _GCS_INFO_CACHE.get(uri)
    if cached and now - cached[0] < 60:
        return cached[1]
    client = HttpClient(timeout=timeout)
    try:
        result = client.head(_public_url(uri))
        if not result.is_ok or result.response is None:
            info = None
        else:
            info = {
                "last_modified": result.response.headers.get("last-modified"),
                "generation": result.response.headers.get("x-goog-generation"),
                "content_length": result.response.headers.get("content-length"),
            }
    except Exception:
        info = None
    finally:
        client.close()
    _GCS_INFO_CACHE[uri] = (now, info)
    return info


def _local_artifact_timestamp(artifact: "_ParquetArtifact | _JsonArtifact") -> datetime | None:
    """Timestamp interno dell'artifact locale; None se non disponibile.

    Non usiamo il solo mtime: un git checkout può assegnare un mtime recente
    a un contenuto vecchio. Per inventory/JSON leggiamo il timestamp interno;
    per validated usiamo pipeline/summary.json.
    """
    path = artifact.local_path
    if not path.exists():
        return None
    try:
        if isinstance(artifact, _JsonArtifact):
            payload = json.loads(path.read_text(encoding="utf-8"))
            for key in ("generated_at", "captured_at", "probe_date"):
                parsed = _parse_timestamp(payload.get(key))
                if parsed:
                    return parsed
            return None
        if artifact.name == "catalog_inventory_latest.parquet":
            escaped = str(path).replace("'", "''")
            con = duckdb.connect()
            try:
                row = con.execute(
                    f"SELECT max(captured_at) FROM read_parquet('{escaped}')"
                ).fetchone()
            finally:
                con.close()
            return _parse_timestamp(row[0] if row else None)
        summary = _REPO_ROOT / "data" / "pipeline" / "summary.json"
        if summary.exists():
            payload = json.loads(summary.read_text(encoding="utf-8"))
            return _parse_timestamp(payload.get("generated_at"))
        return None
    except Exception:
        return None


def _probe_local_parquet(path: Path) -> bool:
    try:
        escaped = str(path).replace("'", "''")
        con = duckdb.connect()
        try:
            con.execute(f"SELECT 1 FROM read_parquet('{escaped}') LIMIT 1").fetchone()
            return True
        finally:
            con.close()
    except Exception:
        return False


# ── Artifact types ────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class _ParquetArtifact:
    name: str
    local_path: Path
    gcs_env: str
    gcs_key: str

    def gcs_uri(self) -> str | None:
        prefix = _gcs_prefix(self.gcs_env)
        if prefix is None:
            return None
        return f"{prefix.rstrip('/')}/{self.gcs_key}"


@dataclass(frozen=True)
class _JsonArtifact:
    name: str
    local_path: Path
    gcs_env: str
    gcs_key: str

    def gcs_uri(self) -> str | None:
        prefix = _gcs_prefix(self.gcs_env)
        if prefix is None:
            return None
        return f"{prefix.rstrip('/')}/{self.gcs_key}"


# ── Artifact factory functions ───────────────────────────────────────────────


def _source_check_parquet() -> _ParquetArtifact:
    """Nuovo validated.parquet, con fallback al vecchio source_check_results."""
    path = _VALIDATED_PARQUET if _VALIDATED_PARQUET.exists() else _CHECK_PARQUET
    artifact_name = "validated.parquet" if _VALIDATED_PARQUET.exists() else _SOURCE_CHECK_ARTIFACT
    gcs_key = (
        "pipeline/validated.parquet"
        if _VALIDATED_PARQUET.exists()
        else "source-check/source_check_results.parquet"
    )
    return _ParquetArtifact(
        name=artifact_name,
        local_path=path,
        gcs_env="CATALOG_INVENTORY_GCS_PREFIX",
        gcs_key=gcs_key,
    )


def _catalog_inventory_parquet() -> _ParquetArtifact:
    return _ParquetArtifact(
        name=_CATALOG_INVENTORY_ARTIFACT,
        local_path=_INVENTORY_PARQUET,
        gcs_env="CATALOG_INVENTORY_GCS_PREFIX",
        gcs_key="catalog_inventory_latest.parquet",
    )


def _catalog_inventory_report_artifact() -> _JsonArtifact:
    return _JsonArtifact(
        name=_CATALOG_INVENTORY_REPORT_ARTIFACT,
        local_path=_INVENTORY_REPORT,
        gcs_env="CATALOG_INVENTORY_GCS_PREFIX",
        gcs_key="catalog_inventory_report.json",
    )


# ── Helpers ───────────────────────────────────────────────────────────────────


def _artifact_not_found(path: Path, artifact_name: str) -> dict[str, Any]:
    return {
        "error": "artifact_not_found",
        "artifact": artifact_name,
        "message": f"{artifact_name} not found at {path}",
        "hint": "Fetch the latest GitHub Actions artifact or run the SO workflow locally.",
    }


def _display_path(path: Path) -> str:
    try:
        return str(path.relative_to(_REPO_ROOT))
    except ValueError:
        return str(path)


def _table_columns(con: duckdb.DuckDBPyConnection, parquet_path: str) -> list[str]:
    return [row[0] for row in con.execute(f'DESCRIBE FROM "{parquet_path}"').fetchall()]


def _select_expr(column: str, columns: set[str]) -> str:
    if column in columns:
        return column
    return f"NULL AS {column}"


# ── Cache info ────────────────────────────────────────────────────────────────


def _artifact_cache_info(
    path: Path,
    *,
    source: str = "local_cache",
    uri: str | None = None,
    fallback_warning: str | None = None,
    selected_reason: str | None = None,
    gcs_last_modified: str | None = None,
) -> dict[str, Any]:
    stat = path.stat()
    modified_at = datetime.fromtimestamp(stat.st_mtime, timezone.utc)
    age_hours = (datetime.now(timezone.utc) - modified_at).total_seconds() / 3600
    max_age_hours = _cache_max_age_hours()
    stale = source == "local_cache" and age_hours > max_age_hours
    info: dict[str, Any] = {
        "source": source,
        "path": _display_path(path),
        "uri": uri,
        "modified_at": modified_at.isoformat(),
        "age_hours": round(age_hours, 2),
        "max_age_hours": max_age_hours,
        "stale": stale,
        "selected_reason": selected_reason,
        "gcs_last_modified": gcs_last_modified,
        "source_of_truth": "GitHub Actions artifact or configured GCS prefix",
    }
    if source == "gcs":
        info["source_of_truth"] = "configured GCS prefix"
    if stale:
        info["warning"] = (
            "Local artifact cache is older than the operational freshness threshold; "
            "refresh it from CI/GCS or regenerate it before using results as current."
        )
    if fallback_warning:
        info["fallback_warning"] = fallback_warning
    return info


# ── GCS download helpers ──────────────────────────────────────────────────────


def _public_url(uri: str) -> str:
    """Convert gs://bucket/key → https://storage.googleapis.com/bucket/key."""
    if not uri.startswith("gs://"):
        return uri
    bucket, key = parse_gs_url(uri)
    return f"https://storage.googleapis.com/{bucket}/{key}"


def _gs_to_s3(uri: str) -> str:
    """Convert gs://bucket/key → s3://bucket/key for DuckDB httpfs.

    DuckDB's httpfs extension reads GCS public buckets via the S3 API,
    using ``s3://`` URIs with ``s3_endpoint = storage.googleapis.com``.
    """
    bucket, key = parse_gs_url(uri)
    return f"s3://{bucket}/{key}"


def _direct_cache_info(
    uri: str,
    *,
    selected_reason: str | None = None,
    gcs_last_modified: str | None = None,
) -> dict[str, Any]:
    """Cache info per artifact letto direttamente da GCS via S3 (nessun file locale)."""
    return {
        "source": "gcs_direct",
        "uri": uri,
        "selected_reason": selected_reason,
        "gcs_last_modified": gcs_last_modified,
        "note": "Lettura diretta da GCS via S3 — nessuna cache locale.",
    }


def _probe_s3_parquet(s3_uri: str) -> bool:
    """Prova a leggere una riga da un parquet su S3 via DuckDB httpfs.

    Restituisce True se l'URI è raggiungibile, False altrimenti.
    Usata da ``auto`` backend per decidere se usare il path remoto o
    cascare sulla cache locale.
    """
    from lab_connectors.duckdb import gcs_connect

    try:
        with gcs_connect(s3_uri) as con:
            row = con.execute(f"SELECT 1 FROM read_parquet('{s3_uri}') LIMIT 1").fetchone()
            return row is not None
    except Exception:
        return False


def _download_public_to_temp(uri: str, tmp_path: Path) -> None:
    """Scarica un artifact GCS pubblico su file temporaneo via HttpClient.

    Usato per artifact JSON (es. catalog_inventory_report.json).
    I parquet usano DuckDB S3 diretto (vedi _resolved_artifact → _ParquetArtifact).
    """
    client = HttpClient(timeout=120)
    try:
        result = client.get(_public_url(uri))
        if not result.is_ok or result.response is None:
            raise RuntimeError(f"Failed to download {uri}: {result.err}")
        tmp_path.write_bytes(result.response.content)
    finally:
        client.close()


def _copy_gcs_to_temp(uri: str, artifact_name: str) -> Path:
    suffix = Path(artifact_name).suffix or ".tmp"
    tmp = tempfile.NamedTemporaryFile(
        prefix=f"so_mcp_{artifact_name}_", suffix=suffix, delete=False
    )
    tmp_path = Path(tmp.name)
    tmp.close()
    try:
        try:
            _download_public_to_temp(uri, tmp_path)
        except Exception:
            subprocess.run(
                ["gcloud", "storage", "cp", uri, str(tmp_path)],
                check=True,
                capture_output=True,
                text=True,
                timeout=120,
            )
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return tmp_path


# ── Artifact resolution (context manager) ─────────────────────────────────────


@contextmanager
def _resolved_artifact(artifact: _ParquetArtifact | _JsonArtifact):
    backend = _artifact_backend()
    uri = artifact.gcs_uri()
    local_path = artifact.local_path
    local_available = local_path.exists()
    now = datetime.now(timezone.utc)
    max_age_hours = _cache_max_age_hours()
    tolerance = timedelta(minutes=_timestamp_tolerance_minutes())

    local_ts = _local_artifact_timestamp(artifact) if local_available else None
    local_age_hours = (now - local_ts).total_seconds() / 3600 if local_ts is not None else None
    if local_age_hours is None and local_available:
        # Fallback esplicito: mtime è meglio di niente, ma non è una prova.
        local_age_hours = (
            now - datetime.fromtimestamp(local_path.stat().st_mtime, timezone.utc)
        ).total_seconds() / 3600
    local_fresh = local_age_hours is not None and local_age_hours <= max_age_hours

    gcs_info = _gcs_object_info(uri) if uri and backend in {"auto", "gcs"} else None
    gcs_ts = _parse_timestamp((gcs_info or {}).get("last_modified"))
    gcs_last_modified = (gcs_info or {}).get("last_modified")

    def _local_info(reason: str, warning: str | None = None) -> dict[str, Any]:
        return _artifact_cache_info(
            local_path,
            source="local_cache",
            uri=uri,
            fallback_warning=warning,
            selected_reason=reason,
            gcs_last_modified=gcs_last_modified,
        )

    def _yield_gcs(reason: str, *, validate: bool = True) -> Any:
        if uri is None:
            raise FileNotFoundError(f"{artifact.name}: nessun GCS URI configurato")
        if isinstance(artifact, _ParquetArtifact):
            s3_uri = _gs_to_s3(uri)
            if validate and not _probe_s3_parquet(s3_uri):
                raise FileNotFoundError(f"{artifact.name}: GCS non leggibile ({uri})")
            return s3_uri, _direct_cache_info(
                s3_uri,
                selected_reason=reason,
                gcs_last_modified=gcs_last_modified,
            )
        tmp_path = _copy_gcs_to_temp(uri, artifact.name)
        return tmp_path, _artifact_cache_info(
            tmp_path,
            source="gcs",
            uri=uri,
            selected_reason=reason,
            gcs_last_modified=gcs_last_modified,
        )

    if backend == "local":
        if not local_available:
            raise FileNotFoundError(f"{artifact.name} not found at {local_path}")
        if isinstance(artifact, _ParquetArtifact) and not _probe_local_parquet(local_path):
            raise FileNotFoundError(f"{artifact.name}: parquet locale non leggibile ({local_path})")
        yield local_path, _local_info("explicit_local")
        return

    if backend == "gcs":
        if uri is None:
            raise FileNotFoundError(f"{artifact.name}: nessun GCS URI configurato")
        # Per i parquet _yield_gcs verifica la leggibilità; per JSON scarica.
        if isinstance(artifact, _ParquetArtifact):
            s3_uri, cache = _yield_gcs("explicit_gcs", validate=False)
            yield s3_uri, cache
            return
        tmp_path, cache = _yield_gcs("explicit_gcs")
        try:
            yield tmp_path, cache
        finally:
            tmp_path.unlink(missing_ok=True)
        return

    # auto
    local_valid = True
    if local_available and isinstance(artifact, _ParquetArtifact):
        local_valid = _probe_local_parquet(local_path)

    if local_available and local_valid and gcs_ts is not None:
        if local_ts is not None and local_ts > gcs_ts + tolerance:
            yield local_path, _local_info("local_newer")
            return
        try:
            s3_uri, cache = _yield_gcs("gcs_newer")
        except Exception:
            if local_fresh:
                yield (
                    local_path,
                    _local_info(
                        "gcs_fallback_local",
                        "GCS non leggibile; uso locale entro la soglia di freschezza.",
                    ),
                )
                return
            raise
        if isinstance(artifact, _ParquetArtifact):
            yield s3_uri, cache
            return
        try:
            yield s3_uri, cache
        finally:
            s3_uri.unlink(missing_ok=True)
        return

    if local_available and local_valid:
        if local_fresh:
            yield (
                local_path,
                _local_info(
                    "local_only_fresh",
                    "GCS non disponibile o senza timestamp; uso locale entro la soglia.",
                ),
            )
            return
        raise StaleArtifactError(
            f"{artifact.name}: locale non fresco "
            f"({local_age_hours:.1f}h > {max_age_hours}h) e GCS non disponibile "
            f"({uri or 'nessun URI'})."
        )

    if uri is not None and gcs_info is not None:
        s3_uri, cache = _yield_gcs("gcs_only")
        if isinstance(artifact, _ParquetArtifact):
            yield s3_uri, cache
            return
        try:
            yield s3_uri, cache
        finally:
            s3_uri.unlink(missing_ok=True)
        return

    raise FileNotFoundError(
        f"{artifact.name} not found locally at {local_path}"
        + (f" and no readable GCS artifact at {uri}" if uri else "")
    )


def _resolved_parquet(
    artifact: _ParquetArtifact,
) -> AbstractContextManager[tuple[Path, dict[str, Any]]]:
    return _resolved_artifact(artifact)


def _resolved_json(artifact: _JsonArtifact) -> AbstractContextManager[tuple[Path, dict[str, Any]]]:
    return _resolved_artifact(artifact)


def _parquet_not_found(artifact: _ParquetArtifact) -> dict[str, Any]:
    return _artifact_not_found(artifact.local_path, artifact.name)


# ── Shared report helpers (used by _inventory, _recommend) ───────────────────


def _load_inventory_report() -> tuple[dict[str, Any], dict[str, Any]] | None:
    artifact = _catalog_inventory_report_artifact()
    try:
        with _resolved_json(artifact) as (path, cache):
            with path.open(encoding="utf-8") as fh:
                return json.load(fh), cache
    except FileNotFoundError:
        return None


def _inventory_source_status(source_id: str) -> dict[str, Any] | None:
    loaded = _load_inventory_report()
    if loaded is None:
        return None
    report, _cache = loaded
    sources = report.get("sources")
    if not isinstance(sources, dict):
        return None
    source_info = sources.get(source_id)
    return source_info if isinstance(source_info, dict) else None
