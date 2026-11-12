---
tipo: lesson
id_leccion: LESSON-20261112-026
titulo: "Auditoría Decenal Dukascopy (2016-2026), Resolución del Motor de Backtest y Filosofía de Esperanza Matemática Invariante"
fecha: 2026-11-12
autor: Nexus & Sergio
origen: Directiva Metodológica de Sergio y Corrección Integral del Motor Parquet VectorBT
relevancia: CRÍTICA / GOBERNANZA SUPREMA
tags:
  - algrokquant
  - dukascopy
  - backtest
  - 10_anos
  - esperanza_matematica
  - capital_propio
  - vectorbt
  - parquet_cache
---

# 🏛️ Lección Aprendida y Directiva de Gobernanza: `LESSON-20261112-026`
## Auditoría Decenal Dukascopy (2016–2026) y Validación de Invarianza Temporal

### 1. Principio Fundamental: La Esperanza Matemática como Invariante Cuantitativo
En sesión del 12 de noviembre de 2026, Sergio establece un principio metodológico cardinal:
> *No tiene sentido realizar ajustes a una estrategia únicamente con el pretexto de forzar resultados a largo plazo o adaptarla artificialmente a un backtest de 10 años vs 5 años. Si una estrategia explota una anomalía estructural real del mercado y posee una esperanza matemática positiva $\mathbb{E}[X] > 0$, debe manifestar su ventaja estadística de forma coherente en el tiempo sin sobreajuste ni trampas al solitario.*

La diferencia de temporalidad (5m vs 1h vs 4h) refleja la frecuencia del muestreo y la microestructura de costes, pero las reglas del modelo no deben modificarse ad-hoc para ajustarse a una ventana arbitraria.

---

### 2. Diagnóstico del Error en la Carga de Dukascopy
Se identificaron 4 causas raíz concurrentes que impedían ejecutar backtests completos desde 2016 en todas las temporalidades:

1. **Discrepancia de Particiones:**
   - La base de datos Dukascopy en `/root/traiding-hub/data/parquet/<ASSET>` contenía los 11 años completos (**2016–2026**) en la partición `5m`.
   - Sin embargo, la carpeta pre-agregada `1h` únicamente contenía datos a partir de **2023**.
   - `_load_asset_dataframe()` detectaba la presencia de `1h/year=2026` y seleccionaba la carpeta `1h`, perdiendo todos los años previos a 2023.
2. **Truncado Rígido de Años (`max_years`):**
   - El cargador limitaba artificialmente la lectura a `year_dirs[:max_years]` (`max_years = 2` para 5m y `4` para 1h), descartando entre 7 y 9 años de historial.
3. **Truncado de Barras (`window_bars = 4000`):**
   - `/api/simulate_strategy` forzaba `window_bars=4000`. En 5m, 4.000 barras equivalen a escasos 14 días de negociación.
4. **Colapso Temporal en Datetime (Milisegundos Epoch):**
   - En ficheros TradFi (SPX, NDX, EUR_USD), la columna `timestamp` almacena enteros en milisegundos (`ms`). Si se parseaba sin `unit='ms'`, pandas interpretaba nanosegundos, colapsando 10 años en 5 minutos del 1 de enero de 1970 (1 sola barra).

---

### 3. Solución Implementada en el Motor
- **Remuestreador Universal Automático:** `_load_asset_dataframe()` ahora detecta si se requiere histórico completo decenal (`window_bars <= 0`). En tal caso, utiliza la partición `5m` (que abarca 2016-2026) y remuestrea a 5m, 15m, 30m, 1h, 2h, 4h o 1D de forma vectorial.
- **Pre-compilación de Cache Decenal:** Se generaron y validaron en `/root/AlgrokQuant/data/parquet_cache/` los archivos unificados 2016–2026 para SPX (1h, 2h, 4h, 1D), NDX (1h, 2h, 4h, 1D), EUR/USD (1h, 4h) y BTC/USDT (2021–2026), reduciendo el tiempo de carga a < 0.05 segundos.
- **Soporte `full_history` en API:** `/api/simulate_strategy` ahora admite `full_history: True` y `window_bars: 0`, devolviendo en `data_source` el rango exacto de fechas verificado.

---

### 4. Tabla Maestra de Rendimiento Decenal (2016–2026)

Evaluación real con VectorBT aplicando fricciones reales (comisiones + slippage):

| Estrategia ID | Activo | Timeframe | Periodo Dukascopy | Trades | Win Rate | Profit Factor | Max Drawdown | ROI Neto Total | Veredicto Gobernanza |
| :--- | :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| **`CAP-SPX-006`** | **SPX** | **4h** | **2016-10 a 2026-10 (10 Años)** | **318** | **74.2%** | **1.58** | **14.69%** | **+45.55%** | ✅ **APROBADA (Rentable 10Y)** |
| **`CAP-NDX-005`** | **NDX** | **2h** | **2016-10 a 2026-10 (10 Años)** | **365** | **73.2%** | **1.30** | **14.77%** | **+31.97%** | ✅ **APROBADA (Rentable 10Y)** |
| **`PROP-SPX-005`** | **SPX** | **1D** | **2016-10 a 2026-10 (10 Años)** | **248** | **73.4%** | **1.52** | **18.04%** | **+49.70%** | ✅ **APROBADA (Rentable 10Y)** |
| **`STRAT-20261028-035`** | **BTC** | **1h** | **2021-10 a 2026-09 (5 Años)** | **242** | **36.4%** | **1.17** | **30.88%** | **+61.42%** | ✅ **APROBADA Cripto** |
| `PROP-FX-EUR-001` | EUR/USD | 1h | 2016-10 a 2026-10 (10 Años) | 839 | 58.2% | 0.97 | 12.34% | -3.19% | ⚠️ Requiere Orquestador |
| `PROP-SPX-RTH-007` | SPX | 5m | 2016-10 a 2026-10 (10 Años) | 1,306 | 59.1% | 0.62 | 40.05% | -39.77% | ❌ Desgaste Fricción |

### 5. Conclusiones
1. **Modelos Decenales Robustos:** `CAP-SPX-006` y `CAP-NDX-005` son cuantitativamente rentables a lo largo de toda la década 2016–2026 con un Win Rate superior al $73\%$ y un Max Drawdown inferior al $15\%$ (dentro del límite de Capital Propio $\le 20\%$).
2. **Papel del Orquestador en Forex e Intradía 5m:** Las estrategias intradía de 5m y Forex un-hedged sufren deterioro si operan de forma incondicional durante tendencias macro prolongadas o acumulación de fricción. El Orquestador de Régimen es la salvaguarda obligatoria que las activa solo en sus regímenes óptimos.
