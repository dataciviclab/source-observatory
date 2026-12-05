---
name: portal-scout
description: Dato un URL, identifica protocollo, verifica se è catalogo osservabile e decide se aggiungere al registry.
license: MIT
metadata:
  version: "1.0"
  owner: "DataCivicLab"
---

# Skill: portal-scout

Verifica se un portale è un catalogo osservabile e merita di essere aggiunto al registry.

## Entry

- **Input**: URL di un portale (`https://...`)
- **Precondizione**: URL fornito, non ancora nel registry (verificato con pre-check)

## Pre-check obbligatorio

Prima di qualsiasi probe, verifica che il portale non sia già nel sistema:

```bash
so-source find-url "<URL>"          # è già in validated o inventory?
so-source report <source_id>        # già nel registry? (identity + verdict inclusi)
```

**Se già catalogato (source_id noto)**: usa `so-source report <source_id>` per
un quadro completo (identity + health + inventory + source_check + signals +
verdict). Poi restituisci `already_known` con riferimento all'entry registry.

## Steps

### 1. Probe base

```bash
toolkit scout "<URL>" --json    # status, content-type, reachability
```

Se non raggiungibile → `no-go` (fonte down).

### 2. Rileva protocollo

Usa `toolkit scout` per vedere se la pagina è HTML con link a dati: il campo
`candidate_links` contiene link, formati e totale.

```bash
toolkit scout "<URL>" --json    # candidate_links: lista link, formati, total
```

Poi testa i protocolli noti nell'ordine:

**CKAN** — prova `/api/3/action/package_list`:
```bash
toolkit scout "<base_url>/api/3/action/package_list?limit=1" --json
#   → se 200 + JSON: CKAN confermato
```

**CKAN — verifica enumerateabilità** (solo se confermato CKAN):
```bash
toolkit scout "<base_url>/dataset/<un_package_id_noto>" --json
#   → ckan_resources popolato: catalog-watch confermato
```

**SDMX** — prova l'endpoint REST:
```bash
toolkit scout "<base_url>/rest/dataflow" --json
#   → se 200 + XML/JSON: SDMX confermato
```

**SPARQL** — verifica endpoint su path standard:
```bash
toolkit scout "<base_url>/sparql?query=SELECT+1" --json
#   → se 200 + content-type application/sparql-results+json: sparql confermato
#   → se 200 + text/html: prova <base_url>/query o <base_url>/sparql
#   → se 400 + JSON: sparql presente (richiede query valida)
```

**HTML generico** — se CKAN/SPARQL/SDMX falliti ma `toolkit scout` trova link CSV/JSON/XLSX in `candidate_links`:
```
→ HTML confermato, osservabile ma enumerateabilità limitata
→ observation_mode suggerito: radar-only
```

## Decisione

| Condizione | Verdict |
|---|---|
| CKAN + package_list funziona | `go registry — catalog-watch` |
| SDMX + dataflow accessibili | `go registry — catalog-watch` |
| SPARQL endpoint risponde | `go registry — catalog-watch` |
| HTML con link dati, enumerateabilità limitata | `go registry — radar-only` |
| Rilevato ma enumerate non difendibile | `need-more-info` |
| Non raggiungibile / WAF / errore strutturale | `no-go` |

## Output

```markdown
## portal-scout: <URL>

**Protocollo rilevato**: [CKAN / SDMX / SPARQL / HTML / unknown]
**Catalogo**: [sì / no / parziale]
**Enumerateabile**: [sì / no / limitato]
**Già in registry**: [sì / no]
**Observation mode suggerito**: [catalog-watch / radar-only]

**Probe results**:
- reachability: [200 / timeout / errore]
- content-type: [...]
- protocollo confermato da: [package_list / dataflow / endpoint / link]

**Verdict**: [go registry / no-go / need-more-info / already_known]

**Next step**: [aprire issue per aggiungere / skip / probe ulteriore]
```

## Exit

- `go registry` → aprire issue SO con richiesta di aggiunta al registry (observation_mode suggerito)
- `already_known` → indicare source_id esistente e suo stato
- `no-go` / `need-more-info` → stop, nessuna azione ulteriore
