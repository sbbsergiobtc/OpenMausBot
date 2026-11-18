# TAXONOMÍA FORMAL Y BLOQUES CONSTRUCTIVOS DE ESTRATEGIAS CUANTITATIVAS (100.000/CICLO · 300.000/DÍA)
**Mesa Cuantitativa Institucional AlgrokQuant · Jev Engine & Enjambre Multi-Agente**
**Frecuencia de Búsqueda:** 3 Ciclos Diarios (`08:00 CET`, `14:00 CET`, `20:00 CET`) × `100.000` combinaciones = **`300.000` Estrategias Evaluadas/Día**

---

## 1. Arquitectura de Generación Combinatoria Vectorizada (100.000 Combinaciones por Ciclo)
En cada uno de los 3 ciclos diarios, el motor vectorizado `JevScreener` explora **100.000 configuraciones paramétricas y estructurales** combinando 6 módulos ortogonales sin sesgo de anticipación (*zero lookahead bias*, señales evaluadas al cierre de la vela $t-1$ y ejecutadas en apertura $t$).

| Bloque Estructural | Función en la Estrategia | Herramientas, Indicadores y Osciladores | Rango de Parámetros Explorados |
| :--- | :--- | :--- | :--- |
| **1. Filtros de Tendencia y Estructura Macro** | Determina el sesgo direccional estructural y filtra operaciones contra-tendencia en regímenes direccionales. | • **EMA Stack** (Exponencial)<br>• **SMA Institucional**<br>• **Supertrend** (ATR-based)<br>• **KAMA** (Kaufman Adaptive MA)<br>• **Donchian Channel** (High/Low)<br>• **Ichimoku Cloud** (Tenkan/Kijun/Senkou)<br>• **Linear Regression Slope** ($\beta_1$) | • `EMA Fast`: $\{8, 9, 12, 13, 20, 21, 34, 50\}$<br>• `EMA Slow`: $\{50, 55, 89, 100, 144, 200\}$<br>• `Donchian N`: $\{10, 14, 20, 28, 40, 55, 89\}$<br>• `Supertrend`: Periodo $\{7, 10, 14, 20\}$, Mult $\{1.5, 2.0, 2.5, 3.0, 3.5\}$ |
| **2. Osciladores de Momentum y Reversión a la Media** | Identifica agotamiento estadístico (*mean-reversion*) o ignición de impulso (*momentum thrust*). | • **Wilder RSI** (Relative Strength Index)<br>• **Connors RSI** ($\text{CRSI}_{3,2,100}$)<br>• **Stochastic RSI** ($\%K, \%D$)<br>• **MACD Histogram** ($12, 26, 9$ y variantes)<br>• **CCI** (Commodity Channel Index)<br>• **Williams %R** & **ROC** (Rate of Change)<br>• **Z-Score Estadístico** ($\frac{P - \mu_N}{\sigma_N}$) | • `RSI Period`: $\{2, 3, 5, 7, 9, 14, 21\}$<br>• `Umbral Oversold`: $\{10, 15, 20, 25, 30, 35\}$<br>• `Umbral Overbought`: $\{65, 70, 75, 80, 85, 90\}$<br>• `Z-Score Lookback`: $\{15, 20, 30, 50, 100\}$, $|Z| \in \{1.5, 1.8, 2.0, 2.2, 2.5, 3.0\}$ |
| **3. Bandas de Volatilidad y Compresión** | Detecta compresión de volatilidad (*Squeeze*) previa a expansiones o extremos estadísticos de desviación. | • **Bollinger Bands** ($\mu \pm k\sigma$)<br>• **Keltner Channels** ($\text{EMA} \pm m \cdot \text{ATR}$)<br>• **TTM Squeeze** ($\text{BB dentro de KC}$)<br>• **ATR Ratio** ($\text{ATR}_{\text{corto}} / \text{ATR}_{\text{largo}}$)<br>• **Chaikin Volatility** & **Yang-Zhang $\sigma$** | • `BB Period`: $\{14, 20, 25, 30\}$, $\sigma \in \{1.5, 1.8, 2.0, 2.2, 2.5, 3.0\}$<br>• `KC Mult`: $\{1.0, 1.25, 1.5, 2.0, 2.5\}$<br>• `ATR Period`: $\{7, 10, 14, 20, 28\}$ |
| **4. Microestructura, Volumen y Flujo Institucional** | Confirma participación institucional real y ancla precios de equilibrio intradía (especialmente en RTH 5m). | • **VWAP Institucional** + Bandas $\pm 1\sigma, \pm 2\sigma, \pm 3\sigma$<br>• **Opening Range Breakout (ORB)** NY/London<br>• **Volume Spike** ($V_t > k \cdot \text{SMA}(V, 20)$)<br>• **OBV** (On-Balance Volume) & **MFI** (Money Flow Index)<br>• **CVD Proxy** (Cumulative Volume Delta) | • `ORB Window`: $\{5\text{m}, 15\text{m}, 30\text{m}, 60\text{m}\}$<br>• `Volume Mult` $k$: $\{1.2, 1.5, 1.8, 2.0, 2.5, 3.0\}$<br>• `VWAP Sigma`: $\{1.0, 1.5, 2.0, 2.5\}$<br>• `MFI Period`: $\{7, 10, 14, 20\}$ |
| **5. Filtros Cuantitativos de Régimen (Orquestador)** | Evita operar en ruido browniano de alta entropía y sincroniza la familia de estrategia con el estado del mercado. | • **Entropía de Shannon Normalizada** ($H_{\text{norm}}$)<br>• **Exponente de Hurst** ($H$ vía R/S Analysis)<br>• **Kaufman Efficiency Ratio** ($\text{KER}_{14}$)<br>• **Wilder ADX** ($14$) + Direccionalidad $+DI/-DI$<br>• **Filtro de Sesión Horaria** (RTH CME 09:30–16:00 ET) | • `H_norm Max`: $\{0.75, 0.78, 0.80, 0.82, 0.84\}$<br>• `Hurst Trend`: $H > \{0.52, 0.55, 0.58\}$<br>• `Hurst MeanRev`: $H < \{0.48, 0.45, 0.42\}$<br>• `ADX Umbral`: $\{18, 20, 22, 25, 30\}$ |
| **6. Gestión de Salidas, Sizing y Riesgo Dinámico** | Protege el capital, dimensiona por volatilidad y asegura asimetría matemática positiva. | • **Stop Loss Dinámico**: $k_{\text{SL}} \cdot \text{ATR}_{14}$ o estructura Swing<br>• **Take Profit Dinámico**: $k_{\text{TP}} \cdot \text{ATR}_{14}$ o retorno a $\mu/\text{VWAP}$<br>• **Trailing Stop**: Chandelier Exit / ATR Trailing<br>• **Time-Stop**: Cierre por agotamiento temporal ($N$ barras)<br>• **EOD Flat**: Cierre forzoso intradía (Prop Firm) | • `SL ATR Mult`: $\{0.8, 1.0, 1.2, 1.5, 1.8, 2.0, 2.5, 3.0\}$<br>• `TP ATR Mult`: $\{1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0\}$<br>• `Time-Stop`: $\{6, 12, 24, 48, 72\}$ barras<br>• `Sizing`: **1.0% Equity** (Capital Propio) / **0.25%–0.50%** (Prop Firm) |

---

## 2. Distribución Especializada por Ciclo (Cero Trabajo Duplicado · 7 Temporalidades Oficiales)

Temporalidades oficiales activas (**7**): **`5m`, `15m`, `30m`, `1h`, `2h`, `3h`, `4h`** (eliminadas `1m`, `2m`, `3m`, `12h` y `1d`).
Cada uno de los 3 horarios (`08:00`, `14:00`, `20:00 CET`) ejecuta un bloque distinto para no saturar el VPS y registra sus evaluaciones en `data/screener_evaluated_registry.json` + `library/audit/SCREENER_MEMORY_INDEX.md`:

1. **Ciclo `08:00 CET` · Mesa Prop Firm Sprint (Futuros CME & CFDs · Último año `365d`):**
   - **Activos:** `NDX` (`US100`), `SPX` (`US500`) y `EUR_USD` (solo CFD `15m/30m`), 100% Flat EOD.
   - **Timeframes:** **`5m`, `15m`, `30m`**.
   - **Requisitos:** Target **6.0%** (Futuros) / **8.0%** (CFDs), Daily Loss Limit respetado, Max DD **≤ 3.0–4.0%** (Futuros) / **≤ 8.0%** (CFDs), Consistencia 40% en evaluación, Time-to-Target **`< 30d`** (Tier Oro **`≤ 15d`**).

2. **Ciclo `14:00 CET` · Mesa Capital Propio Crypto (24/7 Hyperliquid/Binance · Máximo Histórico):**
   - **Activos:** `BTC/USDC`, `ETH/USDC`, `SOL/USDC`.
   - **Timeframes:** **`15m`, `30m`, `1h`, `2h`, `3h`, `4h`**.
   - **Requisitos:** Split IS (70%) / OOS (30%) positivo, **Superar Buy & Hold ($\text{CAGR} > \text{BnH}$)**, $\text{MaxDD} \le 18.0\%$, salidas con **Trailing Stop / TP extendido (`≥ 5.5× ATR`)** y `DSR >= 0.65`.

3. **Ciclo `20:00 CET` · Mesa Capital Propio TradFi (2016–2026 · Máximo Histórico):**
   - **Activos:** `NDX`, `SPX`, `EUR_USD`.
   - **Timeframes:** **`15m`, `30m`, `1h`, `2h`, `3h`, `4h`**.
   - **Requisitos:** Histórico completo 2016–2026 (cubriendo mercados alcistas, bajistas y laterales), **Superar Buy & Hold ($\text{CAGR} > \text{BnH}$)** en índices, split IS/OOS positivo y `DSR >= 0.65`.

> **Separación Estrategia vs. Cartera:** Cada estrategia individual optimiza su propia ventaja estadística (entrada, SL, Breakeven, Trailing Stop, TP). La activación/desactivación por régimen de mercado (Entropía de Shannon, Z-Score, volatilidad) a nivel multi-bot corresponde exclusivamente al orquestador de cartera (`jev/regime_orchestrator.py`).
