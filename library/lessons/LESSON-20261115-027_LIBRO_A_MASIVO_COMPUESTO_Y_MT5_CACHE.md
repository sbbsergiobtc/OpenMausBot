---
id: LESSON-20261115-027
title: "Libro A Masivo (MT5 #53149480 + Hyperliquid L1), Riesgo Compuesto 0.1% y Caché del Puente MT5"
date: "2026-11-15"
category: "ARCHITECTURE / EXECUTION / FORWARD_TEST"
severity: "HIGH"
status: "DEPLOYED_AND_VERIFIED"
---

# Lección Aprendida 027: Libro A Masivo (`0.1%` Compuesto), Orderbook L1 Hyperliquid y Lock/Caché MT5

## 1. Problema Detectado
1. **Contención en el puente MT5 (`:8001`)**: El servidor Bottle WSGI (`mt5_server.py`) ejecutaba cambios secuenciales de cuenta MT5 (`mt5.login()`) bajo Wine en `/accounts_summary`, bloqueando peticiones concurrentes del daemon `libro_a_massive_daemon.py` y provocando `Read timed out` (>8s).
2. **Desalineación de riesgo y ejecución Crypto en Libro A**: El forward test masivo necesitaba operar con **riesgo dinámico compuesto del `0.1%` del equity** (`$1,000.00` sobre `$1,000,000.0` iniciales, escalando proporcionalmente), identificación individual inequívoca por **Magic Number** (`CRC32` determinista por `strategy_id`) y ejecución realista de los activos Crypto sobre el **Orderbook L1 en vivo de Hyperliquid DEX** (`bid`/`ask` y comisiones taker) en lugar de precios sintéticos.
3. **Bug de clasificación por subcadena (`'PROP'` en `'CAPITAL_PROPIO'`)**: Al filtrar `desk_mode` en `_build_libro_a_massive_payload()` (`backend.py`) y `renderLibroAMassiveTable()` (`index.html`), comprobar `'PROP' in desk_mode.upper()` o `.includes('PROP')` devolvía `true` también para `'CAPITAL_PROPIO'` (`"PROPIO"` contiene `"PROP"`), dejando `capital_propio_count: 0` y `prop_firm_count: 107`.

---

## 2. Solución Implementada y Verificada
1. **Lock reentrante, precalentamiento y caché de 300s en `scripts/mt5_server.py`**:
   - `_MT5_LOCK = threading.RLock()` serializa el acceso a MetaTrader5.
   - Arranque con precalentamiento de las 4 cuentas (`CAPITAL_PROPIO`, `PROP_FIRM_CFD`, `PROP_FIRM_FUTURES`, `LIBRO_A_500K`).
   - `/accounts_summary` usa caché de 300s (`max_age=300`) y limita a 1 cambio de cuenta por llamada no forzada, reduciendo la latencia de respuesta a **`0.200s`**.
   - `libro_a_massive_daemon.py` amplía timeouts (`20s` GET / `25s` POST) con 2 intentos.
2. **Ejecución Hyperliquid L1 DEX (`hl_get_l1_quote`) y aislamiento de curvas**:
   - Consulta en vivo `https://api.hyperliquid.xyz/info` (`l2Book`) con `bid`/`ask`, `spread_bps` (ej. BTC `0.15 bps` verificado), comisiones taker `0.07%` round-trip (mínimo `0.04R`), tickets `HL-<magic>-<ts>` y persistencia en `trades_history.json` con `source: "LIBRO_A_MASSIVE"` (excluido de la curva legacy de `$2k` en `backend.py`).
3. **Separación estricta `CAPITAL_PROPIO` vs `PROP_FIRM`**:
   - Reemplazado por `dm_upper.startswith('PROP') or 'PROP_FIRM' in dm_upper or 'FONDEO' in dm_upper` (y equivalente `isPropDesk` en `index.html`), restaurando el desglose real: **`43` Capital Propio + `64` Prop Firm = `107` estrategias**.

---

## 3. Regla Permanente
- **Nunca usar `'PROP' in desk_mode` como test de Prop Firm**: usar siempre coincidencia por prefijo (`startswith('PROP')`) o identificador explícito (`PROP_FIRM`), dado que `'CAPITAL_PROPIO'` contiene la subcadena `'PROP'`.
- **Nunca cambiar 4 cuentas MT5 en línea dentro de un endpoint consultado por el frontend/daemons**: servir desde caché con TTL y serializar con `RLock`.
