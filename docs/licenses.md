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

## Fonti ancora `unknown` (verificate al 2026-12-28)

| Fonte | Accesso | Perché resta unknown |
|---|---|---|
| `aci` | CKAN (dati.gov.it) | `license_id` vuoto su tutti gli item |
| `adm_opendata` | CKAN (dati.gov.it) | `license_id` vuoto su tutti gli item |
| `openga` | CKAN (GA) | `package_search` senza licenza |
| `agenas` | HTML | nessun riferimento sulla pagina |
| `arera` | HTML | solo «termini e condizioni d'uso» |
| `dait` | HTML | pagina open data senza licenza |
| `eba` | GitHub terzo / Zenodo | repo `ericc001/european-bank-regulatory-data` senza licenza (né GitHub né record Zenodo); rielaborazione terza di dati EBA, `source_id` fuorviante |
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
- **`ecb`**: licenza propria `ecb-statistics-reuse` (non Creative Commons): la
  policy ESCB consente il riuso gratuito delle statistiche pubbliche con
  citazione della fonte (`Source: ECB statistics.`) e senza modifiche.
- **`ec_ameco`, `fts`**: contenuti della Commissione europea sotto il
  [legal notice](https://commission.europa.eu/legal-notice_en) (CC BY 4.0 salvo
  diversa indicazione, Decisione 2011/833/UE). La scheda `data.europa.eu` del
  catalogo DG BUDG non riporta licenza e non è usata come fonte.
- **`ted`**: gli avvisi di appalto pubblicati nel Supplemento alla Gazzetta
  ufficiale UE sono riutilizzabili ai sensi della Decisione 2011/833/UE
  ([legal notice TED](https://ted.europa.eu/en/legal-notice)); il contenuto
  editoriale di TED è CC BY 4.0 (termine separato).
- **`istat_demo`, `istat_situas`, `istat_excel`**: rimandano o sono pubblicati
  sul sito Istat, le cui [Note legali](https://www.istat.it/it/note-legali)
  dichiarano CC BY 4.0 salvo diversa indicazione. `istat_excel` è un
  `source_id` legacy (metodo di accesso): il dataset `istat_non_profit_2023`
  deriva da `Tavole_nonprofit_2023.xlsx` (fogli 1, 2, 22) pubblicato sul
  comunicato Istat «Struttura e profili del settore non profit – Anno 2023».
- **`senato_akn`**: il repo upstream
  `SenatoDellaRepubblica/AkomaNtosoBulkData` ha `LICENSE.MD` e licenza GitHub
  CC BY 4.0; il README e `project.yml` del repo locale `senato-akn` citano
  ancora CC BY 3.0 (dati.senato.it) e vanno riconciliati.
- **`ispra_indicatori`, `ispra_snpa`, `ispra_idrogeo`** (ex `source_id` ACB
  `ispra`): licenza per portale. `indicatoriambientali.isprambiente.it` dichiara
  CC BY 4.0 nel footer; il Report SNPA 50/2026 dichiara CC BY 4.0 IT per dati e
  cartografia (il sito `snpambiente.it` non ha licenza generale); i dati IFFI su
  IdroGEO sono CC BY-SA 4.0 (documenti «Licenza e condizioni d'uso» e termini
  di `progettoiffi.isprambiente.it`).
