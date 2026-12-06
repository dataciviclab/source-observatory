---
name: portal-scout
description: Dato un URL, riconosce protocollo e dimensione del catalogo con so-source scout e decide se aggiungerlo al registry.
license: MIT
metadata:
  version: "2.0"
  owner: "DataCivicLab"
---

# Skill: portal-scout

Verifica se un portale è un catalogo osservabile e merita di essere aggiunto al
registry. Lo scout **non scrive artifact e non modifica il registry**: produce
le misure e lo stub da incollare.

## Entry

- **Input**: URL di un portale (`https://...`)
- **Precondizione**: URL fornito, non ancora nel registry (verificato con pre-check)

## Pre-check obbligatorio

Prima di qualsiasi probe, verifica che il portale non sia già nel sistema:

```bash
so-source find-url "<URL>"          # è già in validated o inventory?
so-source report <source_id>        # già nel registry? (identity + health + verdict)
```

**Se già catalogato (source_id noto)**: usa `so-source report <source_id>` per
il quadro completo (identity, health, inventory, source_check, verdict) e
restituisci `already_known` con riferimento all'entry.

## Steps

### 1. Scout (un comando)

```bash
so-source scout "<URL>"          # umano
so-source scout "<URL>" --json   # per parsare i campi
```

Restituisce, senza scrivere nulla:

| Campo | Significato |
|---|---|
| `status` / `http_code` | raggiungibilità (RED = fonte down) |
| `protocol` | `ckan`, `sdmx`, `sparql`, `html`, `file`, `opendatasoft` |
| `items` | dimensione della testa del catalogo (non tutto l'inventario) |
| `formats` | formati del campione (HTML/SDMX/SPARQL), assente per CKAN |
| `sample` | primi item, per capire di cosa parla il catalogo |
| `note` | limite o suggerimento (`file`, sottopagine, collector assente) |
| `registry_stub` | entry YAML pronta; vuota se protocollo non supportato, fonte rossa o 0 item |

Se `status = RED` → `no-go` (fonte down), senza altri passi.

### 2. Interpreta il protocollo

| `protocol` | Enumerateabile? | Observation mode |
|---|---|---|
| `ckan` | sì (`items` = package totali) | `catalog-watch` |
| `sdmx` | sì (`items` = dataflow) | `catalog-watch` |
| `sparql` | sì (`items` = named graph) | `catalog-watch` |
| `html` con `items > 0` | sì, via `area_pages` | `catalog-watch` |
| `html` con `items = 0` | no su quella pagina | passa l'URL di una sezione |
| `opendatasoft` | sì, ma **nessun collector SO** | `radar-only` o blocco |
| `file` | non è un catalogo | non va in registry |

Lo scout non inventa un catalogo: se una pagina linka sottopagine, lo dice
(`items = 0` + nota). In quel caso ripeti lo scout sull'URL di sezione.

### 3. Se HTML: scegli le `area_pages`

- la home raramente linka file: usa le pagine di sezione;
- lo stub generato contiene una sola `area_pages` (l'URL sondato): aggiungi le
  altre sezioni a mano, sono una scelta di registry, non una deduzione;
- controlla che il numero di item sia plausibile rispetto a quello che vedi.

### 4. Conferma prima di mergiare

Incolla lo stub in `data/radar/sources_registry.yaml`, completa `name`,
`publisher`, `topic_hint` e la `note`, poi verifica sull'entry vera:

```bash
so-source probe <source_id>        # GREEN/YELLOW/RED
so-source inventory <source_id>    # item, formati, anni
```

Se `inventory` torna 0 item o un errore, il problema è l'enumerabilità, non il
probe: torna al passo 3 o declassa a `radar-only`.

## Decisione

| Condizione (`so-source scout`) | Verdict |
|---|---|
| `ckan` / `sdmx` / `sparql` con `items > 0` | `go registry — catalog-watch` |
| `html` con file in pagina o in `area_pages` | `go registry — catalog-watch` |
| `html` con 0 file e sezioni individuate | `go registry — catalog-watch` dopo scout di sezione |
| `html` senza sezioni enumerabili | `go registry — radar-only` |
| `opendatasoft` | `need-more-info`: serve un collector, non una entry |
| `file` | `no-go`: è un dataset, non un catalogo |
| RED / WAF | `no-go` (o `need-more-info` se il portale è noto e temporaneamente giù) |

## Output

```markdown
## portal-scout: <URL>

**Protocollo**: [ckan / sdmx / sparql / html / opendatasoft / file]
**Item misurati**: [N, con formati se disponibili]
**Enumerateabile**: [sì / no / limitato]
**Già in registry**: [sì / no]
**Observation mode suggerito**: [catalog-watch / radar-only]

**Misure**:
- reachability: [200 / timeout / errore]
- content-type: [...]
- campione: [primi item, se utili alla domanda]

**Verdict**: [go registry / no-go / need-more-info / already_known]

**Next step**: [incollare lo stub + `so-source inventory <id>` / skip / collector]
```

## Exit

- `go registry` → aggiungere l'entry, verificare con `probe` + `inventory`, aprire PR
- `already_known` → indicare source_id esistente e suo stato
- `no-go` / `need-more-info` → stop, con il motivo misurato
