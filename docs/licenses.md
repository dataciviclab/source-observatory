# Licenze delle fonti

La licenza è un campo di **fonte**, non di dataset: vive in
`data/radar/sources_registry.yaml` sotto `license` (`id`, `title`, `url`,
`attribution` facoltativa) e viene pubblicata in `sources_dashboard.json` e
`topic_index.sources`.

## Come si legge

| `license_status` | `license` | `licenses` | Significato |
|---|---|---|---|
| `declared` | id | assente | la fonte dichiara una licenza unica |
| `mixed` | `null` | ≥ 2 voci | la fonte dichiara più licenze: nessun valore unico |
| `unknown` | `null` | assente | non dichiarata, oppure non verificabile |

`license: null` **non** significa pubblico dominio. Significa che la fonte non
dichiara una licenza o che non è verificabile: la scheda deve dire «non
dichiarata a monte» (`unknown`) o «licenze diverse» (`mixed`), mai «senza
licenza».

## Come si popola

- **CKAN**: `scripts/derive_licenses.py` legge `license_id` dall'inventory e
  dichiara solo se tutti gli item concordano (`--write` per scrivere, default
  dry-run). Va rilanciato dopo ogni `observatory` in cui un portale cambia
  licenza: l'inventory si aggiorna da solo, il registry no. Esempio reale:
  `mur_ustat` è passato da misto (Pubblico Dominio + CC BY 4.0) a 70/70 IODL
  2.0 nel run del 2026-12-05.
- **Manuale**: per i portali senza metadata si aggiunge il blocco `license` nel
  registry, con l'URL della pagina che la dichiara.
- **Mai dedurre**: se il valore non è riconosciuto resta `unknown`; un footer
  «©» non è una licenza.

## Fonti ancora `unknown` (verificate al 2026-12-22)

| Fonte | Accesso | Perché resta unknown |
|---|---|---|
| `aci` | CKAN (dati.gov.it) | `license_id` vuoto su tutti gli item |
| `adm_opendata` | CKAN (dati.gov.it) | `license_id` vuoto su tutti gli item |
| `openga` | CKAN (GA) | `package_search` senza licenza |
| `agenas` | HTML | nessun riferimento sulla pagina |
| `arera` | HTML | solo «termini e condizioni d'uso» |
| `dait` | HTML | pagina open data senza licenza |
| `comune_bologna_opendata` | HTML | termini rimandano ai singoli dataset; catalogo con licenze non unanimi (676 dataset: CC BY 4.0, CC BY 3.0 IT, ODbL, CC BY 1.0, CC BY-NC 3.0 IT, 1 null) |
| `conto_annuale` | HTML | portale RGS senza licenza aperta né termini di riuso (solo disclaimer/copyright) |
| `eligendo` | HTML | pagina `opendata.php` senza licenza |
| `giustizia_statistiche` | HTML | solo privacy policy |
| `mef_tesoro` | HTML | note legali copyright: uso per fini di lucro con permesso scritto |
| `mef_de` | HTML | note legali copyright; pagina Open Data senza licenza esplicita |
| `mim_opendata` | HTML | catalogo senza licenza |
| `noipa_sparql` | SPARQL | il nodo `metadata/Licenza` esiste ma non ha label né licenza dereferenziabile |
| `oecd` | REST/SDMX | licenza non dichiarata sul portale (da verificare) |
| `opencivitas` | HTML | note legali Sogei: copyright riservato |
| `siope` | HTML | homepage solo Copyright Banca d'Italia, nessuna pagina di licenza/termini |
| `terna_opendata` | REST | API senza termini |
| `istat_dbnomics` | REST | API DBNomics (terza parte); i dati sono ISTAT ma l'accesso no |

Note specifiche:

- **`dati_camera`**: non è più `unknown`. Il catalogo (`http://dati.camera.it/ocd/catalogue`)
  dichiara CC BY 3.0 IT via `dct:license`; i **dataset non hanno licenza
  propria**; i 20 statement CC BY 4.0 sono su nodi `schema:Website`, non sui
  dataset. Dichiarata a livello fonte come CC BY 3.0 IT.
- **`dati_senato`**: non è più `unknown`. La pagina
  [Licenza d'uso](https://dati.senato.it/sito/19?testo_generico=24) dichiara
  CC BY 3.0; registrata come `cc-by-3.0`.
- **`mur_ustat`**: non è più `unknown`. Dichiarava 40 item «Pubblico Dominio» +
  30 CC BY 4.0: `public-domain` è riconosciuto, quindi la fonte è `mixed`.
