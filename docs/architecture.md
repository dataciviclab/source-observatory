# Source Observatory — Guida Architettura

## Struttura scripts/

```
scripts/
  engine/              # package: primitive del MOTORE (condivise col centrale)
    formats.py         # scoring dei formati (collector + validatori)
    probe.py           # probe HTTP di una fonte (radar + catalog)
    portal.py          # profiling portali HTML (sitemap, RSS, JSON API)
    report.py          # aggregazioni + build report di fonte (funzione pura)
  collectors/          # package: logica di inventory e validazione per protocollo
    base.py            # utility condivise: CollectorResult, strip_query
    ckan.py            # collector + validatore CKAN
    sdmx.py            # collector + validatore SDMX
    sparql.py          # collector + validatore SPARQL
    html.py            # collector HTML (scraping pagine con link a dati)
    _validate_base.py  # validazione comune: HEAD probe + sniff CSV + readiness_score
  catalog/             # package: engine per-repo (so-catalog → registry/catalog.json)
  pipeline/
    run_pipeline.py    # orchestrazione: merge → validate in sequenza
    _merge_utils.py    # merge/dedup: normalizzazione titoli, dataset_group, slug
  build_catalog_inventory.py   # entry point: enumera fonti → parquet
  build_source_reports.py      # entry point: produce report per fonte + dashboard
  radar_check.py               # health check HTTP su tutte le fonti (radar)
  _constants.py                # costanti/path del centrale (ri-esporta engine.formats)
  gha/                         # helper per CI (gcs upload, publish summary)
```

**Confine del motore**: `engine/`, `collectors/`, `catalog/` e `pipeline/` sono il
motore — ciò che un repo dati installa per generare il proprio catalog. Non
importano moduli del centrale (`_constants`, `radar_check`): è il
centrale a importare dal motore. Il gate è `tests/test_engine_boundary.py`.

**L'uso dei dataset vive in ACB.** `topic_index.usage` e `datasets[source_id]`
dicono quali dataset usano una fonte; SO non tiene più una copia. Il campo
`datasets_in_use` dentro `registry/catalog.json` di un repo dati è un'altra cosa
(artefatto locale del repo, da `registry/registry.json`) e non va confuso con
l'uso Lab-wide.

## Referenced URLs (probe settimanale, prototipo)

`scripts/referenced_urls.py` controlla se sono cambiati i validatori HTTP
(`ETag` / `Last-Modified` / `Content-Length`) degli URL dichiarati nei
`dataset.yml` consumati dal Lab. Riusa `scripts/catalog/upstream.py` per
estrarre i riferimenti e `lab_connectors.http.probe.probe_url_headers` per il
probe (HEAD + GET Range in streaming, niente download del contenuto).

- **Scope**: solo i dataset presenti in ACB `topic_index` (branch `context`),
  non tutti i config del workspace. Per URL con `{year}` o
  `url_suffix_by_year` si risolve **solo l'anno più recente** di
  `dataset.years`; gli anni precedenti non sono monitorati.
- **`url_suffix_by_year`**: suffisso dell'anno più recente accodato all'URL,
  come in `toolkit.raw._fetch_utils._format_args`; se manca l'anno o la mappa
  non ha una voce per l'anno più recente il target resta `unresolved` (motivo
  `no_suffix_for_year:<anno>`) e non viene probeato. Il toolkit a runtime
  accoderebbe una stringa vuota, ma il probe non deve misurare la base URL
  come se fosse il file dell'anno.
- **Baseline**: `data/referenced_urls/latest.json` (versionato).
  `change_log.json` è operativo e gitignored finché non ha un consumer.
- **Stati del `change_log`**: categorie `change` (`changed`), `stable`
  (`unchanged`), `config` (`new`/`removed`), `health` (`missing` 404/410,
  `http_error`), `unobserved` (`unknown` senza validatori, `unreachable` con
  `error_kind`: `timeout`/`dns`/`tls`/`connection`/`circuit_open`/`other`/`unknown`).
- **Config dei target**: in locale dal workspace (`--workspace-root`); in CI
  serve un backend GitHub (follow-up).

## Funnel attuale

```
Radar (daily)
  │ HEAD probe su ogni fonte
  │ → radar_summary.json, radar_history.json
  ▼
Osservazione (registry)
  │ observation_mode: catalog-watch / radar-only
  ▼
Catalog inventory (weekly)
  │ Enumera item per protocollo (CKAN, SDMX, SPARQL, HTML)
  │ → catalog_inventory_latest.parquet
  ▼
Pipeline: merge + validate (weekly)
  │ 1. MERGE: raggruppa item in dataset logici (normalizzazione titoli)
  │ 2. VALIDATE: per ogni gruppo, scegli URL migliore → HEAD probe → sniff CSV
  │    → readiness_score 0-10
  │ → validated.parquet, summary.json
  ▼
Report (weekly)
  │ Aggrega per fonte: reachable, readiness medio, formati, CSV con schema
  │ → source_reports/*.json, sources_dashboard.json
```

## Regola fondamentale: usa `HttpClient` per chiamate HTTP

Tutti gli script che fanno chiamate HTTP **devono** usare `HttpClient` da `lab_connectors.http`,
non `requests.get()` diretto. Motivo: SSL fallback automatico, retry, backoff, User-Agent coerente.

## Validatori per protocollo

Ogni protocollo ha un validatore specializzato, cablato in `scripts/collectors/__init__.py`:

| Protocollo | Validatore | Logica |
|---|---|---|
| CKAN | `ckan.validate_items` | HEAD probe + sniff CSV |
| HTML | `ckan.validate_items` | HEAD probe + sniff CSV (stessa logica) |
| SDMX | `sdmx.validate_items` | Nessun probe HTTP — validazione su metadati (api_base_url, distribution_url, dimensioni) |
| SPARQL | `sparql.validate_items` | COUNT query su endpoint named graph |

I protocolli non ancora cablati usano `validate_tabular_group` come fallback.

## readiness_score 0-10

Il readiness_score sostituisce il vecchio intake_score 0-100. È calcolato in `_validate_base.py:235-253`:

```
reachable (2) + formato_aperto (2) + colonne >= 3 (2) / > 0 (1)
+ status 200 (1) + delimiter (1) + encoding utf-8 (1) + anni noti (1)
= 0-10

Penalità: sniff fallito su falso CSV (-3), content-type non CSV (-1)
```

## Directory

| Directory | Cosa contiene | Versionato |
|---|---|---|
| `scripts/` | Codice runtime e query artifact (`so-source search/check/find-url/scout`) | ✅ |
| `data/radar/` | Radar summary, history, registry | ✅ |
| `data/reports/` | Report per fonte + dashboard | ✅ |
| `data/pipeline/` | validated.parquet, summary.json | ❌ (cache operativa) |
| `data/catalog_inventory/generated/` | inventory parquet + report | ❌ (cache operativa) |
| `tests/` | Test | ✅ |
| `skills/` | Guide operative per agenti | ✅ |
| `docs/` | Documentazione | ✅ |

### GCS artifact paths

```
gs://dataciviclab-clean/catalog_inventory/
  catalog_inventory_latest.parquet
  catalog_inventory_report.json
  pipeline/validated.parquet
```

## Dipendenze

- **lab-connectors**: HttpClient, DuckDB + GCS connect, SPARQL executor
- **toolkit**: scout.http (probe, link extractor), scout.infer (granularità e anni), profile.preview (preview URL)
