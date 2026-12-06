# Skills — Source Observatory

Procedure ripetibili per osservare, inventariare e valutare fonti pubbliche.

## Le 3 skill

| Skill | Entry | Output |
|---|---|---|
| [portal-scout.md](./portal-scout.md) | URL portale | go registry / no-go / need-more-info |
| [inventory-triage.md](./inventory-triage.md) | source_id o tema | issue SO → source-check |
| [source-check.md](./source-check.md) | item specifico | go intake / watchlist / no-go |

## Flusso

```
proposta / URL
    ↓
portal-scout        → identifica protocollo, decide se aggiungere al registry
    ↓
inventory-triage    → triage item → issue SO per source-check
    ↓
source-check        → verifica singolo item → go intake / watchlist / no-go
    ↓
    → DI (issue intake)
    → watchlist
    → archivio
```

## Comandi CLI

I comandi `so-source` (`search`, `find-url`, `check`, `dashboard`, `report`,
`status`) sono il layer di lettura degli artifact SO e vengono usati dentro le
skill per consultare radar, inventory e registry. `so-source scout <url>` è
l'unico che va in rete senza registry: misura la testa di un catalogo e stampa
lo stub della entry. Il server MCP `so_*` è deprecato dal 2026-12-05 (rimozione
2026-12-19); la mappa è nel
[README del repo](../README.md#consultare-i-dati-artifact).

## Boundary rapido

- `portal-scout` — questo portale è osservabile?
- `inventory-triage` — cosa c'è in questo catalogo?
- `source-check` — questo dataset merita il funnel del Lab?

## Runbook operativo

Vedi [docs/runbook.md](../docs/runbook.md) per dettagli su radar, catalog-watch e inventory.
