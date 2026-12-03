"""Policy unica di quarantena delle righe inventory.

Una riga è in quarantena quando la sua provenienza non è attribuibile alla
fonte (`unscoped_fallback`) o quando la fonte è stata demota
(`not_catalog_watch`). La policy vive nel motore: batch e report la importano,
non la ridefiniscono.
"""

from __future__ import annotations

from scripts.collectors.base import (
    STALE_REASON_NOT_CATALOG_WATCH,
    STALE_REASON_UNSCOPED_FALLBACK,
)

QUARANTINE_REASONS: frozenset[str] = frozenset(
    {
        STALE_REASON_NOT_CATALOG_WATCH,
        STALE_REASON_UNSCOPED_FALLBACK,
    }
)


def is_quarantined(reason: object) -> bool:
    """True se il motivo di staleness mette la riga fuori da validate/report."""
    return reason in QUARANTINE_REASONS
