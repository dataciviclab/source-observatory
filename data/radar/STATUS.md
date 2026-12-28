# Stato Radar

Ultimo run: 2026-12-28

## Sommario

- Fonti controllate: 50
- GREEN: 45
- YELLOW: 4
- RED: 1

## Tipi sorgente

| Tipo | Conteggio |
| --- | --- |
| catalog | 47 |
| portal | 0 |
| source | 0 |

## Modalita' osservazione

| Modalita' | Conteggio | Significato |
| --- | --- | --- |
| radar-only | 21 | Salute della fonte senza segnali di inventario |
| catalog-watch | 29 | Inventario e drift strutturale del catalogo |
| monitor-active | 0 | Caso ristretto con monitoraggio piu' vicino alla risorsa |

Nota: lo stato radar descrive la salute della fonte, non il valore o l'aggiornamento del dataset.

## Stato per fonte

| Fonte | Tipo | Protocollo | Modalita' | Stato | HTTP code |
| --- | --- | --- | --- | --- | --- |
| istat_sdmx | catalog | sdmx | catalog-watch | GREEN | 200 |
| anac | catalog | ckan | catalog-watch | GREEN | 200 |
| inps | api | rest | radar-only | GREEN | 200 |
| openbdap | catalog | ckan | catalog-watch | YELLOW | 200 |
| inail_opendata | catalog | ckan | catalog-watch | GREEN | 200 |
| mim_opendata | catalog | html | catalog-watch | GREEN | 200 |
| dati_camera | catalog | sparql | catalog-watch | YELLOW | 404 |
| dati_senato | catalog | sparql | catalog-watch | GREEN | 200 |
| ispra_linked_data | catalog | sparql | catalog-watch | GREEN | 200 |
| consip_open_data | catalog | ckan | catalog-watch | GREEN | 200 |
| lavoro_opendata | catalog | ckan | catalog-watch | GREEN | 200 |
| mur_ustat | catalog | ckan | catalog-watch | GREEN | 200 |
| opencoesione | catalog | html | catalog-watch | GREEN | 200 |
| mef_dag | catalog | html | radar-only | GREEN | 200 |
| mef_de | catalog | html | radar-only | GREEN | 200 |
| mef_finanze | catalog | html | catalog-watch | GREEN | 200 |
| mef_tesoro | catalog | html | catalog-watch | GREEN | 200 |
| opencivitas | catalog | html | catalog-watch | GREEN | 200 |
| aifa | catalog | html | catalog-watch | GREEN | 200 |
| dait | catalog | html | radar-only | GREEN | 200 |
| eligendo | catalog | html | radar-only | GREEN | 200 |
| mit_opendata | catalog | ckan | catalog-watch | GREEN | 200 |
| openga | catalog | ckan | catalog-watch | RED | 502 |
| giustizia_statistiche | catalog | html | catalog-watch | GREEN | 200 |
| corte_costituzionale | catalog | html | catalog-watch | GREEN | 200 |
| terna_opendata | catalog | rest | radar-only | GREEN | 200 |
| ministero_interno | catalog | ckan | radar-only | GREEN | 200 |
| agid | catalog | ckan | catalog-watch | GREEN | 200 |
| noipa_sparql | catalog | sparql | catalog-watch | GREEN | 200 |
| mimit_rna | catalog | ckan | catalog-watch | GREEN | 200 |
| ministero_turismo_opendata | catalog | ckan | radar-only | GREEN | 200 |
| ministero_salute | catalog | ckan | catalog-watch | GREEN | 200 |
| agcm | catalog | ckan | catalog-watch | GREEN | 200 |
| unioncamere | catalog | ckan | radar-only | GREEN | 200 |
| pagopa | catalog | ckan | radar-only | GREEN | 200 |
| art_opendata | catalog | ckan | catalog-watch | GREEN | 200 |
| aci | catalog | ckan | catalog-watch | GREEN | 200 |
| adm_opendata | catalog | ckan | catalog-watch | GREEN | 200 |
| arera | catalog | html | radar-only | GREEN | 200 |
| covip | catalog | html | catalog-watch | GREEN | 200 |
| agenas | catalog | html | radar-only | GREEN | 200 |
| gse | catalog | html | radar-only | YELLOW | - |
| istat_dbnomics | catalog | rest | radar-only | GREEN | 200 |
| eurostat | api | rest | radar-only | GREEN | 200 |
| normattiva | api | rest | radar-only | GREEN | 200 |
| oecd | catalog | sdmx | radar-only | GREEN | 200 |
| camcom_marche | catalog | html | radar-only | GREEN | 200 |
| cnel_archivio | catalog | html | radar-only | GREEN | 200 |
| comune_bologna_opendata | catalog | html | radar-only | GREEN | 200 |
| italiadomani | catalog | html | radar-only | YELLOW | 403 |

## Note

- `openbdap`: HTTP 200 | content-type: text/html | url finale: https://bdap-opendata.rgs.mef.gov.it/SpodCkanApi/api/3/action/package_list?limit=1 | CKAN API returned non-JSON content
- `dati_camera`: HTTP 404 | content-type: text/html; charset=utf-8 | url finale: https://dati.camera.it/sparql | Catalogo linked-data Camera inventariabile via query SPARQL custom. Il template DCAT generico non valorizza titolo e descrizione perché l'endpoint usa dc:title e dc:description.
- `openga`: HTTP 502 | content-type: text/html | url finale: https://openga.giustizia-amministrativa.it/api/3/action/package_list?limit=1 | Portale CKAN Giustizia Amministrativa — ~270 dataset su ricorsi TAR+CDS, sentenze, ordinanze, pareri. CC-BY 4.0. Aggiornamento mensile. Si incastra con civile_flussi (giustizia ordinaria).

- `gse`: Retry timeout/connection: Timeout (ConnectTimeout)
- `italiadomani`: HTTP 403 | content-type: text/html | url finale: https://www.italiadomani.gov.it/content/sogei-ng/it/it/catalogo-open-data.html | Catalogo Open Data PNRR (ReGiS/Sogei): le pagine dei dataset dichiarano licenza CC-BY-4.0. Da questa rete il fetch diretto risponde 403 Akamai: il probe radar può richiedere proxy/CI.
