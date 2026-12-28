"""Normalizzazione delle licenze dichiarate dai portali.

I cataloghi dichiarano la licenza in forme diverse (``cc-by``, ``cc-by-4``,
``CC-BY-4.0``, "Creative Commons Attribuzione 4.0 Internazionale (CC BY 4.0)",
"Italian Open Data License 2.0 (IODL 2.0)”, un URL…). Questo modulo le porta a
un identificatore stabile e leggibile.

Regola: si dichiara una licenza **solo** quando tutti gli item della fonte
concordano e il valore grezzo è riconosciuto. Un valore sconosciuto o un misto
non produce una licenza: meglio ``unknown`` che un'etichetta inventata.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

CC_BY_4 = "https://creativecommons.org/licenses/by/4.0/"
CC_BY_3 = "https://creativecommons.org/licenses/by/3.0/"
CC_BY = "https://opendefinition.org/licenses/cc-by/"
CC_BY_SA_4 = "https://creativecommons.org/licenses/by-sa/4.0/"
CC0_1 = "https://creativecommons.org/publicdomain/zero/1.0/"
IODL_2 = "https://www.dati.gov.it/content/italian-open-data-license-v20"
PUBLIC_DOMAIN = "https://www.normattiva.it/uri-res/N2Ls?urn:nir:stato:legge:1941-04-22;633"


@dataclass(frozen=True)
class License:
    """Licenza a livello di fonte."""

    id: str
    title: str
    url: str
    attribution: str | None = None

    def as_dict(self) -> dict[str, str]:
        out = {"id": self.id, "title": self.title, "url": self.url}
        if self.attribution:
            out["attribution"] = self.attribution
        return out


_LICENSES: dict[str, License] = {
    "cc-by-4.0": License(
        id="cc-by-4.0",
        title="Creative Commons Attribution 4.0 International (CC BY 4.0)",
        url=CC_BY_4,
    ),
    "cc-by": License(
        id="cc-by",
        title="Creative Commons Attribution (CC BY, versione non dichiarata)",
        url=CC_BY,
    ),
    "cc-by-3.0": License(
        id="cc-by-3.0",
        title="Creative Commons Attribution 3.0 (CC BY 3.0)",
        url=CC_BY_3,
    ),
    "cc-by-sa-4.0": License(
        id="cc-by-sa-4.0",
        title="Creative Commons Attribution-ShareAlike 4.0 International (CC BY-SA 4.0)",
        url=CC_BY_SA_4,
    ),
    "cc0-1.0": License(
        id="cc0-1.0",
        title="Creative Commons CC0 1.0 Universal (pubblico dominio)",
        url=CC0_1,
    ),
    "iodl-2.0": License(
        id="iodl-2.0",
        title="Italian Open Data License 2.0 (IODL 2.0)",
        url=IODL_2,
    ),
    "public-domain": License(
        id="public-domain",
        title="Pubblico dominio",
        url=PUBLIC_DOMAIN,
    ),
    "cc-by-3.0-it": License(
        id="cc-by-3.0-it",
        title="Creative Commons Attribution 3.0 Italia (CC BY 3.0 IT)",
        url="https://creativecommons.org/licenses/by/3.0/it/",
    ),
    "cc-by-sa-3.0": License(
        id="cc-by-sa-3.0",
        title="Creative Commons Attribution-ShareAlike 3.0 (CC BY-SA 3.0)",
        url="https://creativecommons.org/licenses/by-sa/3.0/",
    ),
    "cc-by-nc-sa-3.0-it": License(
        id="cc-by-nc-sa-3.0-it",
        title=(
            "Creative Commons Attribuzione-Non commerciale-Condividi allo stesso modo "
            "3.0 Italia (CC BY-NC-SA 3.0 IT)"
        ),
        url="https://creativecommons.org/licenses/by-nc-sa/3.0/it/",
    ),
    "eu-reuse-2011-833": License(
        id="eu-reuse-2011-833",
        title="Riuso dei documenti UE con citazione della fonte (Decisione 2011/833/UE)",
        url="https://ec.europa.eu/eurostat/web/main/help/copyright-notice",
    ),
    "ecb-statistics-reuse": License(
        id="ecb-statistics-reuse",
        title=("Policy regarding the reuse of ESCB statistics (citazione fonte, nessuna modifica)"),
        url=(
            "https://www.ecb.europa.eu/stats/ecb_statistics/"
            "governance_and_quality_framework/html/usage_policy.en.html"
        ),
    ),
}


def normalize_license(raw: str | None) -> License | None:
    """Porta un valore grezzo a una licenza nota, o ``None`` se non lo è.

    ``None`` non significa «nessuna licenza»: significa «non riconosciuto».
    Chi chiama deve trattarlo come assenza di informazione, non come CC0.
    """
    if raw is None:
        return None
    value = " ".join(str(raw).strip().lower().split())
    if not value:
        return None

    # URL della licenza (es. IODL pubblicata su dati.gov.it)
    if "italian-open-data-license" in value:
        return _LICENSES["iodl-2.0"]

    if "pubblico dominio" in value or value in {"public-domain", "public domain"}:
        return _LICENSES["public-domain"]
    if "iodl" in value:
        return _LICENSES["iodl-2.0"]
    if "cc0" in value or "cc-zero" in value:
        return _LICENSES["cc0-1.0"]
    if "by-sa" in value or "attribution-sharealike" in value:
        return _LICENSES["cc-by-sa-4.0"]
    if "by 4" in value or "by-4" in value or "by4" in value or "attribuzione 4" in value:
        return _LICENSES["cc-by-4.0"]
    if (
        value in {"cc-by-3.0-it", "cc by 3.0 it", "cc-by-3-it", "cc by 3 it"}
        or "by/3.0/it" in value
        or (
            ("3.0" in value or "by-3" in value or "by 3" in value)
            and ("italia" in value or "italy" in value or value.endswith(" it"))
        )
    ):
        return _LICENSES["cc-by-3.0-it"]
    if value in {"cc-by-3.0", "cc by 3.0", "cc-by-3", "cc by 3"} or (
        "attribution 3.0" in value and "italia" not in value and "italy" not in value
    ):
        return _LICENSES["cc-by-3.0"]
    if value in {"cc-by", "cc by", "creative commons attribution"}:
        return _LICENSES["cc-by"]
    return None


def license_breakdown(values: Iterable[str | None]) -> list[dict[str, object]]:
    """Conteggio per licenza **riconosciuta**, ordinato per numero di item.

    Serve al dashboard per le fonti ``mixed``: gli item con licenza riconosciuta
    sono attribuiti, gli altri (vuoti o non mappabili) restano fuori dal conteggio
    — il totale degli item lo dice già l'inventario.
    """
    counts: dict[str, int] = {}
    for raw in values:
        lic = normalize_license(raw)
        if lic is None:
            continue
        counts[lic.id] = counts.get(lic.id, 0) + 1

    out: list[dict[str, object]] = []
    for license_id, items in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
        lic = _LICENSES[license_id]
        out.append({"id": lic.id, "title": lic.title, "url": lic.url, "items": items})
    return out


def source_license(values: Iterable[str | None]) -> tuple[License | None, str]:
    """Licenza a livello di fonte e motivo dell'esito.

    Motivi: ``declared`` (tutti gli item concordi e riconosciuti), ``mixed``
    (gli item dichiarano licenze diverse), ``absent`` (nessun item dichiara),
    ``undetermined`` (c'è un valore ma non è riconosciuto).
    """
    found: set[str] = set()
    unknown = False
    seen = False
    for raw in values:
        lic = normalize_license(raw)
        if lic is None:
            if raw is not None and str(raw).strip():
                unknown = True
            continue
        seen = True
        found.add(lic.id)

    if not seen:
        return None, "undetermined" if unknown else "absent"
    if unknown:
        return None, "undetermined"
    if len(found) > 1:
        return None, "mixed"
    return _LICENSES[next(iter(found))], "declared"
