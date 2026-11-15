---
title: "Registro de Forward Test Masivo Libro A - AlgrokQuant"
date: "2026-11-15"
status: "ONLINE · 107 ESTRATEGIAS CON MAGIC NUMBER Y RIESGO 0.1% COMPUESTO"
daemon: "libro_a_massive_daemon.py + algrokquant-forward-test.service"
account_mt5_libro_a: "53149480 (ICMarketsSC-Demo)"
total_active_strategies: 107
tradfi_mt5_strategies: 84
crypto_hyperliquid_strategies: 23
capital_propio_strategies: 43
prop_firm_strategies: 64
unique_magic_numbers: 107
---

# Registro de Forward Test en Tiempo Real (Snapshot 2026-11-15)

## 1. Estado del Libro A Masivo (`MT5 #53149480` + Hyperliquid L1 DEX)
Despliegue operativo y verificado en producción (`169.58.230.132`) con todas las estrategias auditadas ejecutándose individualmente sin filtros de orquestación:

| Dimensión | Valor Verificado | Detalle Técnico |
| :--- | :--- | :--- |
| **Cuenta MT5 Libro A** | `#53149480` (`ICMarketsSC-Demo`) | Balance y Equity: **`$1,000,000.00 USD`** · Leverage `1:30` |
| **Riesgo Dinámico Compuesto** | **`0.1%` (`risk_pct: 0.001`)** | `$1,000.00 USD` por trade al inicio; recalculado en cada ciclo sobre el equity |
| **Cobertura de Estrategias** | **`107` estrategias (`107` Magic Numbers)** | **`84`** TradFi (`MT5_ICMARKETS`) · **`23`** Crypto (`HYPERLIQUID_L1_DEX`) |
| **Desglose por Mesa** | **`43`** Capital Propio · **`64`** Prop Firm | Segregación verificada en `/api/libro_a_massive` y UI `#libro-a-massive-panel` |
| **Posiciones Abiertas** | `1` (`CAP-20261107-001`, `BTC`, `M#44202880`) | `closed_trades_count: 0` · `total_pnl_usd: $0.00` |
| **Latencia Puente MT5 (`:8001`)** | **`0.200s`** (`/accounts_summary`) | `algrokquant-mt5`, `algrokquant-dashboard`, `algrokquant-forward-test` y `openmausbot` `active` |

---

## 2. Orquestador A/B/C y Visibilidad en Dashboard (`:8080`)
- **`regime_orchestrator.py`** (`2.05s`): `107` estrategias totales (`72` activas hoy, `35` pausadas) preservando `magic_number` y métricas `book_a_*` en `regime_orchestrator_state.json`.
  - **Libro A (Individuales sin filtro):** Equity `$106,548.66` (`-0.42%`) | DD Medio `0.49%`
  - **Libro B (Portafolio Orquestado):** Equity `$106,571.56` (`-0.40%`) | DD Medio `0.46%`
  - **Libro C (Double Q-Learning RL):** Equity `$106,805.69` (`-0.18%`)
- **Dashboard (`http://127.0.0.1:8080`)**:
  - `GET /api/libro_a_massive` (`200 OK`) + `GET /api/forward_state` (`200 OK`, `107/107` con `magic_number`, `libro_a_500k_sync: True`) + panel `#libro-a-massive-panel` operativo con filtros `ALL / OPEN / MT5 / CRYPTO / CAP / PROP`.
