# LESSON-20261118-028: Replanteamiento Causal Multi-Año, Daily Loss Limit, Gestión Dinámica y Regime Gate

**Fecha:** 2026-11-18  
**Autor:** AlgrokQuant · Directiva de Sergio / Alejandro  
**Estado:** Implementada y verificada en producción (`CAUSAL_FULL_AUDIT`)

---

## 1. Contexto y Diagnóstico
Durante la auditoría integral de cero look-ahead (`open[i+1]`), se detectaron tres cuellos de botella estructurales:
1. Un recorte implícito en `_load_traidinghub_5m()` limitaba `NDX/SPX 5m/15m/30m` a `2025–2026`, ocultando el comportamiento real en `2016–2024`.
2. La combinación rígida `1% riesgo + >25% CAGR` en Capital Propio impedía aprobar estrategias válidas que baten al Buy & Hold con bajo drawdown.
3. El simulador carecía de gestión causal Break-Even / Trailing Stop ATR, control diario de Daily Loss Limit (DLL) y consistencia 40% en el propio backtest de Prop Firm.

## 2. Arquitectura Implementada
- **12 Temporalidades y Cripto Exclusivo USDC (`jev/libro_a_evaluator.py`, `run_massive_100k_screener.py`):** soporte completo de `1m..1d` sin dependencia de horizonte; Cripto restringido a `BTC/USDC`, `ETH/USDC`, `SOL/USDC` con datos primarios de **Hyperliquid** (`0,12%` RT + funding horario real `0,00125%/h`) y respaldo **Binance** (prohibido Yahoo/MT5).
- **Capital Propio (`2016–2026` + IS/OOS):** máximo histórico disponible en Parquet, split obligatorio **70% In-Sample / 30% Out-of-Sample** positivo (`PF > 1.30`), `CAGR > Buy & Hold`, `Max DD <= 18%`, optimizando `risk_pct` (`1,0%–2,0%`) + Break-Even / Trailing Stop ATR causal.
- **Prop Firm (1 año):** control estricto de **Daily Loss Limit** (`2,40%` / `$1.200` en `50k`, `1,80%` en `100k/150k`, `4,0%` en CFDs), Max DD diferenciado (`8%` CFD, `4%/3,5%/3%` Futuros), consistencia `40%` en Evaluación, regla **Anti-Hedging** en misma cuenta/empresa (`scripts/prop_firm_forward_test_daemon.py`, `config/risk_rules.yaml`) y objetivo `<= 15–30 días`.
- **Etiquetado `regime_gate`:** cada estrategia aprobada queda etiquetada con su régimen óptimo para activación/pausa automática por `Nexus` y `jev/regime_orchestrator.py`.

## 3. Resultado Verificado
- Ciclo `CAUSAL_FULL_AUDIT`: **71 / 71 estrategias aprobadas y desplegadas** (`0%` look-ahead, `@Skeptic` `+1 barra` + `2x` fricción, `@Auditor` `DSR >= 0.65`, `Ruina <= 2,5%`).
