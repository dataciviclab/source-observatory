"""Collect di una fonte: dispatch, arricchimento righe, esito, timeout.

Nessuna dipendenza da pandas: lo usano anche i percorsi base (`so-catalog`)
che non installano l'extra ``validate``.
"""

from __future__ import annotations

import threading
import time
from typing import Any

from scripts.collectors.base import inventory_cfg
from scripts.engine.errors import stale_reason_from_exception


def dispatch_source(
    source_id: str,
    cfg: dict[str, Any],
    captured_at: str,
) -> Any:
    """Collector + arricchimento righe (UA e max_concurrency) per il validate."""
    from scripts.collectors import dispatch

    result = dispatch(source_id, cfg, captured_at)
    user_agent = cfg.get("user_agent")
    max_concurrency = (cfg.get("source_check") or {}).get("max_concurrency")
    if max_concurrency is None:
        max_concurrency = inventory_cfg(cfg).get("max_concurrency")
    for row in result.rows or []:
        row.setdefault("protocol", cfg.get("protocol"))
        if isinstance(user_agent, str) and user_agent:
            row["user_agent"] = user_agent
        if isinstance(max_concurrency, int) and max_concurrency > 0:
            row["max_concurrency"] = max_concurrency
    return result


def classify_outcome(rows: list[dict[str, Any]], error: Exception | None) -> dict[str, Any]:
    """Classifica l'esito del collect con un motivo canonico."""
    if error is not None:
        return {"outcome": "error", "reason": stale_reason_from_exception(error)}
    if not rows:
        return {"outcome": "empty", "reason": "empty_result"}
    return {"outcome": "ok", "reason": None}


def collect_one(
    source_id: str,
    cfg: dict[str, Any],
    captured_at: str,
    *,
    timeout: int | None = None,
) -> dict[str, Any]:
    """Esegue il collector di una fonte e classifica l'esito.

    ``timeout`` è il limite per fonte (``inventory.timeout`` nel registry).
    Il collector gira in un thread daemon: se scade, il runner torna subito
    con ``outcome=timeout`` senza restare appeso alla richiesta HTTP.
    """
    started = time.monotonic()
    box: dict[str, Any] = {}

    def _call() -> None:
        try:
            box["result"] = dispatch_source(source_id, cfg, captured_at)
        except Exception as exc:
            box["error"] = exc

    thread = threading.Thread(target=_call, daemon=True)
    thread.start()
    thread.join(timeout)
    seconds = round(time.monotonic() - started, 1)

    if thread.is_alive():
        return {
            "outcome": "timeout",
            "rows": [],
            "error": f"Source {source_id} timed out after {timeout}s",
            "reason": "timeout",
            "seconds": seconds,
        }
    if "error" in box:
        exc = box["error"]
        return {
            **classify_outcome([], exc),
            "rows": [],
            "error": f"{type(exc).__name__}: {exc}",
            "seconds": seconds,
        }

    result = box.get("result")
    rows = list(result.rows or []) if result is not None else []
    return {
        **classify_outcome(rows, None),
        "rows": rows,
        "error": None,
        "seconds": seconds,
    }
