"""Tassonomia degli errori di collect (motore, senza dipendenze centrali).

Il motivo canonico di staleness vive qui perché lo usano sia il central
(`build_catalog_inventory`, `source_run`) sia `so-catalog` nei repo dati,
senza tirare dentro `scripts._constants`.
"""

from __future__ import annotations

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
