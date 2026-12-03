"""Test della policy unica di quarantena."""

from __future__ import annotations

import math

import pytest

from scripts.collectors.base import (
    STALE_REASON_NOT_CATALOG_WATCH,
    STALE_REASON_UNSCOPED_FALLBACK,
)
from scripts.engine.quarantine import QUARANTINE_REASONS, is_quarantined


@pytest.mark.pure_unit
def test_quarantine_reasons_are_the_two_canonical_tags() -> None:
    assert QUARANTINE_REASONS == {
        STALE_REASON_NOT_CATALOG_WATCH,
        STALE_REASON_UNSCOPED_FALLBACK,
    }


@pytest.mark.pure_unit
@pytest.mark.parametrize(
    "reason, expected",
    [
        ("not_catalog_watch", True),
        ("unscoped_fallback", True),
        ("empty_result", False),
        ("source_429", False),
        ("timeout", False),
        (None, False),
        (math.nan, False),
    ],
)
def test_is_quarantined(reason, expected) -> None:
    assert is_quarantined(reason) is expected


@pytest.mark.contract
def test_consumers_share_the_same_set() -> None:
    """Batch e report devono usare lo stesso oggetto, non copie divergenti."""
    from scripts import build_source_reports
    from scripts.pipeline import run_pipeline

    assert run_pipeline.QUARANTINE_REASONS is QUARANTINE_REASONS
    assert build_source_reports.QUARANTINE_REASONS is QUARANTINE_REASONS
