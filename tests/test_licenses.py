"""Licenze: normalizzazione, derivazione dall'inventory, scrittura nel registry."""

from __future__ import annotations

import pytest

from scripts._constants import load_registry
from scripts.derive_licenses import apply_to_registry_text, derive
from scripts.licenses import _LICENSES, license_breakdown, normalize_license, source_license

pytestmark = pytest.mark.pure_unit


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("cc-by-4", "cc-by-4.0"),
        ("CC-BY-4.0", "cc-by-4.0"),
        ("Creative Commons Attribuzione 4.0 Internazionale (CC BY 4.0)", "cc-by-4.0"),
        ("cc-by", "cc-by"),
        ("CC-BY", "cc-by"),
        ("CC-BY-3.0", "cc-by-3.0"),
        ("Creative Commons Attribution 3.0", "cc-by-3.0"),
        ("Creative Commons Attribution 3.0 IT", "cc-by-3.0-it"),
        ("Creative Commons Attribuzione 3.0 Italia", "cc-by-3.0-it"),
        ("https://creativecommons.org/licenses/by/3.0/it/", "cc-by-3.0-it"),
        ("cc-by-sa-4.0", "cc-by-sa-4.0"),
        ("CC-BY-SA-4.0", "cc-by-sa-4.0"),
        ("cc-zero", "cc0-1.0"),
        ("Creative Commons CC0 1.0 Universale - Public Domain Dedication (CC0 1.0)", "cc0-1.0"),
        ("Italian Open Data License 2.0 (IODL 2.0)", "iodl-2.0"),
        ("IODL2", "iodl-2.0"),
        ("https://www.dati.gov.it/content/italian-open-data-license-v20", "iodl-2.0"),
        ("Pubblico Dominio", "public-domain"),
    ],
)
def test_normalize_license_known_values(raw: str, expected: str) -> None:
    lic = normalize_license(raw)
    assert lic is not None
    assert lic.id == expected


@pytest.mark.parametrize("raw", [None, "", "   ", "other-open", "???"])
def test_normalize_license_refuses_to_guess(raw: str | None) -> None:
    """Valori ambigui o non licenze: nessuna etichetta inventata."""
    assert normalize_license(raw) is None


def test_source_license_unanimous() -> None:
    lic, reason = source_license(["cc-by"] * 10)
    assert reason == "declared"
    assert lic is not None
    assert lic.id == "cc-by"


def test_source_license_mixed_is_not_declared() -> None:
    """ANAC dichiara CC-BY-4.0 e CC-BY-SA-4.0: a livello fonte non è una sola."""
    lic, reason = source_license(["CC-BY-SA-4.0"] * 61 + ["CC-BY-4.0"] * 9)
    assert lic is None
    assert reason == "mixed"


def test_source_license_public_domain_is_a_license() -> None:
    """MUR: «Pubblico Dominio» è una dichiarazione, non un valore non mappabile."""
    lic, reason = source_license(["Pubblico Dominio"] * 40 + ["cc-by-4"] * 30)
    assert lic is None
    assert reason == "mixed"


def test_source_license_absent_when_nothing_declared() -> None:
    lic, reason = source_license(["", None])
    assert lic is None
    assert reason == "absent"


def test_derive_only_unanimous_sources() -> None:
    registry = {"a": {}, "b": {}, "c": {}}
    values = {"a": ["cc-by"] * 3, "b": ["cc-by", "cc-by-4"], "c": []}
    declared, reasons = derive(registry, values)

    assert set(declared) == {"a"}
    assert declared["a"]["id"] == "cc-by"
    assert reasons["b"] == "mixed"
    assert reasons["c"] == "no_license_data"


def test_apply_to_registry_text_inserts_without_reformatting() -> None:
    """L'inserimento è chirurgico: il resto del file non si muove."""
    text = "a:\n  name: A\n  base_url: https://a/\n  note: 'testo su una riga'\nb:\n  name: B\n"
    declared = {"a": {"id": "cc-by", "title": "CC BY", "url": "https://x/"}}

    out, changed = apply_to_registry_text(text, declared)

    assert changed == 1
    assert out == (
        "a:\n  name: A\n  base_url: https://a/\n"
        "  license:\n    id: cc-by\n    title: CC BY\n    url: https://x/\n"
        "  note: 'testo su una riga'\nb:\n  name: B\n"
    )


def test_apply_to_registry_text_is_idempotent() -> None:
    text = "a:\n  name: A\n  base_url: https://a/\n"
    declared = {"a": {"id": "cc-by", "title": "CC BY", "url": "https://x/"}}

    once, _ = apply_to_registry_text(text, declared)
    twice, changed = apply_to_registry_text(once, declared)

    assert changed == 0
    assert twice == once


def test_license_breakdown_counts_and_orders() -> None:
    """Il conteggio per licenza è quello mostrato per le fonti mixed."""
    items = license_breakdown(["cc-by"] * 3 + ["IODL2"] * 1 + ["", "other-open", None])

    assert [entry["id"] for entry in items] == ["cc-by", "iodl-2.0"]
    assert items[0]["items"] == 3
    assert items[1]["items"] == 1


def test_license_breakdown_ignores_unrecognized_values() -> None:
    """Un valore non mappabile non diventa una voce: meglio ometterlo che indovinare."""
    assert license_breakdown(["other-open", "", None]) == []


def test_registry_license_ids_are_known() -> None:
    """Ogni id nel registry deve esistere nella mappa: niente id orfani."""
    registry = load_registry()
    ids = {cfg["license"]["id"] for cfg in registry.values() if cfg.get("license")}
    assert ids - set(_LICENSES) == set()
