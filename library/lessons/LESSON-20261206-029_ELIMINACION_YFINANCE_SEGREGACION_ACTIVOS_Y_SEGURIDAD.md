# LESSON-20261206-029 — Eliminación de Yahoo Finance, Segregación por Clase de Activo, Seguridad y Control Remoto

**Fecha:** 2026-12-06 (UTC)  
**Rama Git:** `algrokquant-fleet`

## 1. Causa raíz de la parálisis TradFi en Forward Test y solución
- **Diagnóstico:** Las 27–32 estrategias TradFi (`US500`, `USTEC`, `EURUSD`) habían registrado `0` trades en `libro_a_massive.log` por fallos masivos de `yfinance` (`^NDX`, `^GSPC`, `EURUSD=X`), que devolvían DataFrames vacíos.
- **Solución:** Eliminación completa de `yfinance` en `jev/`, `execution/`, `dashboard/` y `scripts/` (`0` referencias verificadas con `grep` y test de regresión). Sustitución por endpoint nativo `GET /rates` en el bridge MT5 (`scripts/mt5_server.py` + `execution/mt5_client.py`) con fallback a Parquet local.
- **Hallazgo adicional en `EUR_USD`:** Incluso con datos MT5 reales, las 21 estrategias de `EUR_USD` estaban bloqueadas por el filtro genérico `EMA(200)` (el `0.0%` de las velas entre `2026-11-18` y `2026-12-04` estuvo por encima de `EMA200`) y por un sesgo de baja muestra en el screener antiguo.

## 2. Arquitectura diferenciada por clase de activo y cadencia mínima
- **Física por clase de activo (`get_asset_physics` en `scripts/run_massive_100k_screener.py`):**
  - `CRYPTO`: `max_leverage = 3.0`, `min_sl_pct = 0.002`, `min_tp_pct = 0.003`.
  - `INDEX`: `max_leverage = 10.0`, `min_sl_pct = 0.001`, `min_tp_pct = 0.0015`.
  - `FX`: `max_leverage = 20.0`, `min_sl_pct = 0.0005`, `min_tp_pct = 0.00075`.
- **Familias nativas FX (`jev/libro_a_evaluator.py`):** `FX_ASIAN_RANGE_BREAKOUT`, `FX_LONDON_SWEEP_REVERSAL`, `FX_OVERLAP_PULLBACK` y `BOLLINGER_RSI_REVERSION` simétrica sin `EMA200` (`ema_trend=0`, `adx_max`, `session_only`).
- **Cadencia mínima anual:** `>= 18.0` trades/año en `CAPITAL_PROPIO` y `>= 24.0` en `PROP_FIRM`.
- **Despliegue selectivo:** `PROP-20261206-003` (`SPX 5m`, `PROP_FIRM_FUTURES`), `PROP-20261206-005` (`SPX 5m`, `PROP_FIRM_CFD`) y `PROP-20261206-006` (`SPX 5m`, `PROP_FIRM_CFD` L+S) desplegadas en Forward Test (`116` estrategias activas en Libro A), gobernadas estrictamente bajo **End of Day Drawdown (EOD)** y puerta `MIN_OOS_TRADES_FOR_REAL = 30`.

## 3. Optimización de ejecución, seguridad, suite `pytest` y acceso remoto
- **Hyperliquid:** Entrada Post-Only Maker (`Alo`, espera `2.5` s + fallback Taker), TP Maker Limit, funding horario real (`metaAndAssetCtxs`) y telemetría `slippage_telemetry`.
- **Hardening Dashboard/VPS:** Autenticación `PBKDF2-SHA256` + cookie HMAC `algrok_session` + bloqueo IP por fuerza bruta en `dashboard/backend.py`, `/docs`/`/redoc`/`/openapi.json` en `404`, Streamlit `:8501` ligado a `127.0.0.1`, UFW `limit 22/tcp`, `config/brokers.json` fuera de Git (`chmod 600` en disco) y `57` scripts saneados sin contraseñas hardcodeadas.
- **Tests:** Suite `pytest` creada en `tests/` (**`44 passed`** en local y VPS).
- **Acceso remoto 24/7:** Antigravity CLI (`agy 1.5.25`) configurado en el VPS como servicio `antigravity-cli-daemon.service` (`algrokquant-vps`) apuntando a `/root/AlgrokQuant`.
