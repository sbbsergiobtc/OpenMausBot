#!/usr/bin/env python3
"""
Motor de Búsqueda y Screener Causal Cero Look-Ahead (Arquitectura 5+1 · LESSON-20261107-016)
AlgrokQuant · Jev Quantitative Engine

NORMA MANDATORIA ABSOLUTA:
- PROHIBIDO cualquier sesgo de look-ahead: todas las señales en barra i usan estrictamente
  datos cerrados <= i (con shift(1) en canales Donchian), entran en open[i + latency_bars]
  y evalúan SL/TP/Exit estrictamente en barras futuras sin lectura de retornos futuros.
- Paridad 1:1 con jev/libro_a_evaluator.py: los mismos algoritmos, indicadores,
  parámetros y temporalidades (5m, 15m, 1h, 2h, 4h) se usan en backtest y en Forward Test.
"""

import argparse
import datetime
import hashlib
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

try:
    from numba import njit
except ImportError:
    def njit(*args, **kwargs):
        def decorator(func):
            return func
        return decorator

BASE_DIR = Path("/root/AlgrokQuant") if Path("/root/AlgrokQuant").exists() else Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))
sys.path.insert(0, str(BASE_DIR / "jev"))

from jev.auto_deployer import auto_deploy_strategy
from jev.libro_a_evaluator import CRYPTO_ASSETS, compute_causal_signals
from jev.metrics import calculate_deflated_sharpe_ratio, run_monte_carlo_bootstrap


@njit(fastmath=True)
def simulate_causal_bar_by_bar(
    open_p: np.ndarray,
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    atr: np.ndarray,
    buy_sig: np.ndarray,
    sell_sig: np.ndarray,
    exit_long: np.ndarray,
    exit_short: np.ndarray,
    sl_atr_mult: float,
    tp_atr_mult: float,
    round_trip_friction: float,
    risk_pct: float = 0.01,
    max_leverage: float = 3.0,
    max_holding_bars: int = 96,
    latency_bars: int = 1,
    funding_rate_per_bar: float = 0.0,
    day_ids: Optional[np.ndarray] = None,
    be_trigger_r: float = 0.0,
    trail_atr_mult: float = 0.0,
) -> Tuple[int, int, float, float, float, float, float, np.ndarray, float, float]:
    """
    Simulador causal barra a barra (cero look-ahead):
    - Señal detectada al cierre de la barra i -> entrada en open[i + latency_bars].
    - Break-Even y Trailing Stop evaluados al cierre de i con efecto en i + 1 (cero look-ahead).
    - Registra max_daily_dd_pct (Daily Loss Limit) y max_trade_pnl_pct (Consistencia 40%).
    """
    n = len(close)
    trade_pnls = np.empty(max(1, n // 2), dtype=np.float64)
    num_trades = 0
    wins = 0

    running_eq = 1000.0
    peak_eq = 1000.0
    max_dd_pct = 0.0
    max_daily_dd_pct = 0.0
    max_trade_pnl_pct = 0.0
    cur_day = day_ids[0] if (day_ids is not None and len(day_ids) == n) else -1
    day_start_eq = 1000.0

    gross_win = 0.0
    gross_loss = 0.0
    sum_ret = 0.0
    sum_sq_ret = 0.0
    first_target_bar = -1

    in_pos = 0
    entry_px = 0.0
    sl_px = 0.0
    tp_px = 0.0
    init_sl_dist = 0.0
    pos_units = 0.0
    bars_held = 0

    pending_dir = 0
    pending_bar = -1
    pending_atr = 0.0
    pending_exit_bar = -1

    lat = max(1, int(latency_bars))

    for i in range(50, n):
        if day_ids is not None and len(day_ids) == n and day_ids[i] != cur_day:
            cur_day = day_ids[i]
            day_start_eq = running_eq

        # 1. Ejecutar entrada pendiente al open[i]
        if in_pos == 0 and pending_dir != 0 and i >= pending_bar:
            epx = open_p[i]
            cur_atr = pending_atr if (not np.isnan(pending_atr) and pending_atr > 0.0) else epx * 0.005
            sl_dist = max(epx * 0.002, sl_atr_mult * cur_atr)
            tp_dist = max(epx * 0.003, tp_atr_mult * cur_atr)
            if epx > 0.0 and running_eq > 50.0:
                units = (running_eq * risk_pct) / sl_dist
                max_units = (running_eq * max_leverage) / epx
                if units > max_units:
                    units = max_units
                in_pos = pending_dir
                entry_px = epx
                init_sl_dist = sl_dist
                pos_units = units
                bars_held = 0
                pending_exit_bar = -1
                if in_pos == 1:
                    sl_px = entry_px - sl_dist
                    tp_px = entry_px + tp_dist
                else:
                    sl_px = entry_px + sl_dist
                    tp_px = entry_px - tp_dist
            pending_dir = 0
            pending_bar = -1

        # 2. Gestionar posición abierta en barra i
        if in_pos == 1:
            bars_held += 1
            exit_trade = False
            exit_px = 0.0

            if low[i] <= sl_px:
                exit_px = open_p[i] if open_p[i] < sl_px else sl_px
                exit_trade = True
            elif high[i] >= tp_px:
                exit_px = open_p[i] if open_p[i] > tp_px else tp_px
                exit_trade = True
            elif pending_exit_bar >= 0 and i >= pending_exit_bar:
                exit_px = open_p[i]
                exit_trade = True
            elif bars_held >= max_holding_bars:
                exit_px = close[i]
                exit_trade = True
            elif exit_long[i] and pending_exit_bar < 0:
                pending_exit_bar = i + lat

            if exit_trade:
                gross_pnl = (exit_px - entry_px) * pos_units
                notional = entry_px * pos_units
                comm = notional * (round_trip_friction + (funding_rate_per_bar * bars_held))
                trade_pnl = gross_pnl - comm
                trade_ret = trade_pnl / max(running_eq, 1e-6)
                trade_pct_init = (trade_pnl / 1000.0) * 100.0
                if trade_pct_init > max_trade_pnl_pct:
                    max_trade_pnl_pct = trade_pct_init
                running_eq += trade_pnl

                if num_trades < len(trade_pnls):
                    trade_pnls[num_trades] = trade_ret * 1000.0
                num_trades += 1
                if trade_pnl > 0.0:
                    wins += 1
                    gross_win += trade_pnl
                else:
                    gross_loss += abs(trade_pnl)
                sum_ret += trade_ret
                sum_sq_ret += trade_ret * trade_ret
                in_pos = 0
                pos_units = 0.0
                pending_exit_bar = -1

        elif in_pos == -1:
            bars_held += 1
            exit_trade = False
            exit_px = 0.0

            if high[i] >= sl_px:
                exit_px = open_p[i] if open_p[i] > sl_px else sl_px
                exit_trade = True
            elif low[i] <= tp_px:
                exit_px = open_p[i] if open_p[i] < tp_px else tp_px
                exit_trade = True
            elif pending_exit_bar >= 0 and i >= pending_exit_bar:
                exit_px = open_p[i]
                exit_trade = True
            elif bars_held >= max_holding_bars:
                exit_px = close[i]
                exit_trade = True
            elif exit_short[i] and pending_exit_bar < 0:
                pending_exit_bar = i + lat

            if exit_trade:
                gross_pnl = (entry_px - exit_px) * pos_units
                notional = entry_px * pos_units
                comm = notional * (round_trip_friction + (funding_rate_per_bar * bars_held))
                trade_pnl = gross_pnl - comm
                trade_ret = trade_pnl / max(running_eq, 1e-6)
                trade_pct_init = (trade_pnl / 1000.0) * 100.0
                if trade_pct_init > max_trade_pnl_pct:
                    max_trade_pnl_pct = trade_pct_init
                running_eq += trade_pnl

                if num_trades < len(trade_pnls):
                    trade_pnls[num_trades] = trade_ret * 1000.0
                num_trades += 1
                if trade_pnl > 0.0:
                    wins += 1
                    gross_win += trade_pnl
                else:
                    gross_loss += abs(trade_pnl)
                sum_ret += trade_ret
                sum_sq_ret += trade_ret * trade_ret
                in_pos = 0
                pos_units = 0.0
                pending_exit_bar = -1

        # 2b. Gestión causal Break-Even & Trailing Stop al cierre de i (efecto en i + 1)
        if in_pos == 1 and init_sl_dist > 0.0:
            bar_atr = atr[i] if (not np.isnan(atr[i]) and atr[i] > 0.0) else init_sl_dist
            if be_trigger_r > 0.0 and (close[i] - entry_px) >= (be_trigger_r * init_sl_dist):
                be_px = entry_px * (1.0 + round_trip_friction)
                if be_px > sl_px:
                    sl_px = be_px
            if trail_atr_mult > 0.0 and close[i] > entry_px:
                tr_px = close[i] - (trail_atr_mult * bar_atr)
                if tr_px > sl_px:
                    sl_px = tr_px
        elif in_pos == -1 and init_sl_dist > 0.0:
            bar_atr = atr[i] if (not np.isnan(atr[i]) and atr[i] > 0.0) else init_sl_dist
            if be_trigger_r > 0.0 and (entry_px - close[i]) >= (be_trigger_r * init_sl_dist):
                be_px = entry_px * (1.0 - round_trip_friction)
                if be_px < sl_px:
                    sl_px = be_px
            if trail_atr_mult > 0.0 and close[i] < entry_px:
                tr_px = close[i] + (trail_atr_mult * bar_atr)
                if tr_px < sl_px:
                    sl_px = tr_px

        # 3. Actualizar Peak / Drawdown / Daily Loss Limit tras barra i
        if running_eq > peak_eq:
            peak_eq = running_eq
        dd = ((peak_eq - running_eq) / peak_eq) * 100.0 if peak_eq > 0.0 else 0.0
        if dd > max_dd_pct:
            max_dd_pct = dd
        if day_start_eq > 0.0:
            float_pnl = 0.0
            if in_pos == 1:
                float_pnl = (close[i] - entry_px) * pos_units
            elif in_pos == -1:
                float_pnl = (entry_px - close[i]) * pos_units
            cur_day_eq = running_eq + float_pnl
            d_dd = ((day_start_eq - cur_day_eq) / day_start_eq) * 100.0
            if d_dd > max_daily_dd_pct:
                max_daily_dd_pct = d_dd
        if first_target_bar < 0 and running_eq >= 1060.0:
            first_target_bar = i

        # 4. Programar señal nueva al cierre de barra i para barra i + lat
        if in_pos == 0 and pending_dir == 0 and i + lat < n:
            if buy_sig[i]:
                pending_dir = 1
                pending_bar = i + lat
                pending_atr = atr[i]
            elif sell_sig[i]:
                pending_dir = -1
                pending_bar = i + lat
                pending_atr = atr[i]

    total_pnl_pct = ((running_eq - 1000.0) / 1000.0) * 100.0
    win_rate = (wins / float(num_trades)) * 100.0 if num_trades > 0 else 0.0
    pf = (gross_win / gross_loss) if gross_loss > 1e-9 else (99.0 if gross_win > 0.0 else 0.0)
    if num_trades > 1:
        mean_ret = sum_ret / float(num_trades)
        var_ret = (sum_sq_ret - float(num_trades) * mean_ret * mean_ret) / float(num_trades - 1)
        std_ret = np.sqrt(max(1e-12, var_ret))
        sharpe = (mean_ret / std_ret) * np.sqrt(min(252.0, float(num_trades)))
    else:
        sharpe = 0.0

    return num_trades, wins, total_pnl_pct, max_dd_pct, pf, sharpe, first_target_bar, trade_pnls[:num_trades], max_daily_dd_pct, max_trade_pnl_pct


def _normalize_df(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    cols_lower = {c.lower(): c for c in df.columns}
    rename = {}
    for std_name, title_name in [("open", "Open"), ("high", "High"), ("low", "Low"), ("close", "Close"), ("volume", "Volume")]:
        if std_name in cols_lower:
            rename[cols_lower[std_name]] = title_name
    df = df.rename(columns=rename)
    for tcol in ["datetime", "timestamp", "time", "date", "open_time"]:
        if tcol in cols_lower:
            orig = cols_lower[tcol]
            if tcol == "timestamp" and pd.api.types.is_numeric_dtype(df[orig]):
                df.index = pd.to_datetime(df[orig], unit="ms", utc=True)
            else:
                df.index = pd.to_datetime(df[orig], utc=True)
            break
    if not isinstance(df.index, pd.DatetimeIndex):
        df.index = pd.to_datetime(df.index, utc=True)
    if "Volume" not in df.columns:
        df["Volume"] = 1000.0
    df = df[["Open", "High", "Low", "Close", "Volume"]].dropna().sort_index()
    df = df[~df.index.duplicated(keep="last")]
    return df


def _resample_df(df: pd.DataFrame, rule: str) -> pd.DataFrame:
    return df.resample(rule).agg(
        {"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}
    ).dropna()


def _fetch_hl_public_candles(symbol: str, interval: str) -> Optional[pd.DataFrame]:
    """Descarga velas históricas recientes desde Hyperliquid L1 (par USDC; fuente primaria Crypto)."""
    try:
        import requests
        fetch_iv = "1m" if interval == "2m" else ("1h" if interval == "3h" else interval)
        iv_hours = {
            "1m": 1 / 60, "3m": 3 / 60, "5m": 5 / 60, "15m": 0.25, "30m": 0.5,
            "1h": 1.0, "2h": 2.0, "4h": 4.0, "12h": 12.0, "1d": 24.0,
        }.get(fetch_iv, 1.0)
        end_ms = int(time.time() * 1000)
        start_ms = end_ms - int(4800 * iv_hours * 3600 * 1000)
        resp = requests.post(
            "https://api.hyperliquid.xyz/info",
            json={"type": "candleSnapshot", "req": {"coin": symbol.upper(), "interval": fetch_iv, "startTime": start_ms, "endTime": end_ms}},
            timeout=10,
        )
        if resp.status_code != 200:
            return None
        bars = resp.json() or []
        if not isinstance(bars, list) or len(bars) < 200:
            return None
        df = pd.DataFrame([{"t": int(b["t"]), "Open": float(b["o"]), "High": float(b["h"]), "Low": float(b["l"]), "Close": float(b["c"]), "Volume": float(b["v"])} for b in bars])
        df.index = pd.to_datetime(df.pop("t"), unit="ms", utc=True)
        df = _normalize_df(df)
        if interval == "2m":
            df = _resample_df(df, "2min")
        elif interval == "3h":
            df = _resample_df(df, "3h")
        return df if len(df) >= 200 else None
    except Exception:
        return None


def load_crypto_dataset(symbol: str, tf: str) -> Optional[pd.DataFrame]:
    """Carga datos Crypto exclusivamente de Hyperliquid (USDC) o Binance (USDT) como respaldo multianual; prohibido Yahoo/MT5."""
    s = symbol.lower()
    sym_u = symbol.upper()
    if sym_u not in CRYPTO_ASSETS:
        return None

    # 1. Caché local Hyperliquid USDC exacto
    usdc_p = BASE_DIR / f"data/raw/{s}_usdc_{tf}.csv"
    if usdc_p.exists():
        df_u = _normalize_df(pd.read_csv(usdc_p))
        if len(df_u) >= 200:
            return df_u

    # 2. Caché histórico multianual Binance USDT (máxima duración posible)
    pq_exact = BASE_DIR / f"data/parquet_cache/{sym_u}_USDT_{tf}_2021_2026.parquet"
    if pq_exact.exists():
        return _normalize_df(pd.read_parquet(pq_exact))

    csv_exact = BASE_DIR / f"data/raw/{s}_usdt_{tf}.csv"
    if csv_exact.exists():
        df_c = _normalize_df(pd.read_csv(csv_exact))
        return df_c.tail(35000) if tf in ("1m", "2m", "3m", "5m") else df_c

    # 3. Re-muestreo limpio desde caché base más fino (1m/5m/15m/1h)
    resample_map = {"2m": "2min", "3m": "3min", "15m": "15min", "30m": "30min", "2h": "2h", "3h": "3h", "4h": "4h", "12h": "12h", "1d": "1D"}
    if tf in ("2m", "3m"):
        df1m = load_crypto_dataset(symbol, "1m")
        if df1m is not None and len(df1m) >= 400:
            return _resample_df(df1m, resample_map[tf])
    elif tf == "30m":
        df15 = load_crypto_dataset(symbol, "15m")
        if df15 is not None and len(df15) >= 400:
            return _resample_df(df15, "30min")
    elif tf in ("2h", "3h", "4h", "12h", "1d"):
        df1h = load_crypto_dataset(symbol, "1h")
        if df1h is not None and len(df1h) >= 400:
            return _resample_df(df1h, resample_map[tf])

    # 4. Descarga directa desde Hyperliquid API (USDC) si no hay caché local
    return _fetch_hl_public_candles(sym_u, tf)


def _load_traidinghub_5m(symbol: str, years: Optional[Tuple[str, ...]] = None, rth_only: bool = True, max_bars: int = 0) -> Optional[pd.DataFrame]:
    base_5m = Path(f"/root/traiding-hub/data/parquet/{symbol}/5m")
    if not base_5m.exists():
        return None
    if years is None:
        yr_dirs = sorted([d for d in base_5m.iterdir() if d.is_dir() and d.name.startswith("year=")])
    else:
        yr_dirs = [base_5m / f"year={yr}" for yr in years if (base_5m / f"year={yr}").exists()]
    dfs = []
    for p5 in yr_dirs:
        try:
            pq_file = p5 / "data.parquet"
            target = pq_file if pq_file.exists() else p5
            dfs.append(_normalize_df(pd.read_parquet(target)))
        except Exception as e:
            print(f"  [WARN] Error leyendo {p5}: {e}")
    if not dfs:
        return None
    df = pd.concat(dfs).sort_index()
    df = df[~df.index.duplicated(keep="last")]
    if rth_only:
        df = df[(df.index.hour >= 13) & (df.index.hour <= 20)]
    if max_bars > 0 and len(df) > max_bars:
        df = df.tail(max_bars)
    return df if len(df) >= 200 else None


def load_tradfi_dataset(symbol: str, tf: str, prop_window_days: Optional[int] = None) -> Optional[pd.DataFrame]:
    df: Optional[pd.DataFrame] = None
    yr_filter: Optional[Tuple[str, ...]] = ("2025", "2026") if (prop_window_days is not None and prop_window_days <= 400) else None
    max_5m = 0 if (symbol != "EUR_USD") else 220000
    if tf == "5m":
        df = _load_traidinghub_5m(symbol, years=yr_filter, rth_only=(symbol != "EUR_USD"), max_bars=max_5m)
    elif tf in ("15m", "30m"):
        df5 = _load_traidinghub_5m(symbol, years=yr_filter, rth_only=(symbol != "EUR_USD"), max_bars=max_5m)
        if df5 is not None:
            df = _resample_df(df5, "15min" if tf == "15m" else "30min")
    elif tf in ("1h", "2h", "4h"):
        p = BASE_DIR / f"data/parquet_cache/{symbol}_{tf}_2016_2026.parquet"
        if p.exists():
            df = _normalize_df(pd.read_parquet(p))
    elif tf in ("3h", "12h", "1d"):
        p1h = BASE_DIR / f"data/parquet_cache/{symbol}_1h_2016_2026.parquet"
        if p1h.exists():
            df1h = _normalize_df(pd.read_parquet(p1h))
            rule = {"3h": "3h", "12h": "12h", "1d": "1D"}[tf]
            df = _resample_df(df1h, rule)

    if df is None or len(df) < 200:
        return None
    if prop_window_days is not None and prop_window_days > 0:
        cutoff = df.index.max() - pd.Timedelta(days=int(prop_window_days))
        df_win = df[df.index >= cutoff]
        if len(df_win) >= 200:
            df = df_win
    return df


def build_param_grid(is_crypto: bool, is_prop: bool) -> List[Tuple[str, Dict[str, Any]]]:
    """Construye el espacio paramétrico causal (~100k+ combinaciones totales) compartido con libro_a_evaluator.py."""
    grid: List[Tuple[str, Dict[str, Any]]] = []

    if is_prop:
        for lo_flag in (True, False):
            for dc in (10, 15, 20, 25, 30, 40):
                for ema_t in (50, 100, 200):
                    for adx_m in (16.0, 20.0, 24.0):
                        for sl_m, tp_m in [(1.5, 2.5), (1.5, 3.0), (2.0, 3.5), (2.0, 4.0), (2.5, 4.5)]:
                            grid.append(("DONCHIAN_ADX_BREAKOUT", {
                                "donchian_period": dc, "ema_trend": ema_t, "adx_min": adx_m,
                                "vol_mult": 1.0, "entropy_max": 1.0,
                                "sl_atr_mult": sl_m, "tp_atr_mult": tp_m, "long_only": lo_flag,
                            }))
            for fp, sp in [(8, 21), (10, 30), (12, 36), (15, 45), (20, 50), (20, 100)]:
                for std in (1.5, 2.0, 2.5):
                    for adx_m in (0.0, 18.0, 22.0):
                        for sl_m, tp_m in [(1.5, 2.5), (1.8, 3.0), (2.0, 3.5), (2.5, 4.5)]:
                            grid.append(("EMA_BB_PULLBACK", {
                                "fast_period": fp, "slow_period": sp, "std_dev": std,
                                "adx_min": adx_m, "sl_atr_mult": sl_m, "tp_atr_mult": tp_m, "long_only": lo_flag,
                            }))
            for fp, sp in [(8, 24), (12, 34), (15, 45), (20, 50), (20, 80)]:
                for adx_m in (18.0, 22.0, 25.0):
                    for sl_m, tp_m in [(1.5, 2.5), (2.0, 3.5), (2.0, 4.0)]:
                        grid.append(("TREND_MOMENTUM_HYBRID", {
                            "fast_period": fp, "slow_period": sp, "adx_min": adx_m,
                            "rsi_low": 42.0, "rsi_high": 70.0,
                            "sl_atr_mult": sl_m, "tp_atr_mult": tp_m, "long_only": lo_flag,
                        }))
            for vw in (10, 15, 20, 30, 40):
                for ema_t in (50, 100):
                    for adx_m in (16.0, 20.0, 24.0):
                        for sl_m, tp_m in [(1.5, 2.5), (1.8, 3.0), (2.0, 3.5)]:
                            grid.append(("VWAP_TREND_VOLUME", {
                                "vwap_period": vw, "ema_trend": ema_t, "adx_min": adx_m,
                                "vol_mult": 1.0, "sl_atr_mult": sl_m, "tp_atr_mult": tp_m, "long_only": lo_flag,
                            }))
            for st_p in (7, 10, 14, 20):
                for st_m in (2.0, 2.5, 3.0, 3.5):
                    for adx_m in (18.0, 22.0, 25.0):
                        for sl_m, tp_m in [(1.5, 2.5), (2.0, 3.5), (2.5, 4.5)]:
                            grid.append(("SUPERTREND_ADX_FOLLOW", {
                                "st_period": st_p, "st_mult": st_m, "adx_min": adx_m,
                                "sl_atr_mult": sl_m, "tp_atr_mult": tp_m, "long_only": lo_flag,
                            }))
            for bb_p in (14, 20, 24, 30):
                for std in (1.5, 2.0, 2.5):
                    for rsi_l in (25.0, 30.0, 35.0, 40.0):
                        for ema_t in (21, 34, 55, 89, 144, 200):
                            for sl_m, tp_m in [(1.5, 2.5), (2.0, 3.0), (2.0, 3.5)]:
                                grid.append(("BOLLINGER_RSI_REVERSION", {
                                    "bb_period": bb_p, "std_dev": std, "rsi_low": rsi_l, "rsi_high": 100.0 - rsi_l,
                                    "ema_trend": ema_t, "atr_period": 14, "adx_period": 14, "rsi_period": 14,
                                    "sl_atr_mult": sl_m, "tp_atr_mult": tp_m, "long_only": lo_flag,
                                }))
            for orb_n in (6, 12, 18, 24):
                for ema_t in (21, 55, 89, 144):
                    for adx_p, adx_m in [(10, 18.0), (14, 20.0), (21, 22.0)]:
                        for sess in ("rth_open", "rth_full") if not is_crypto else ("24_7",):
                            for sl_m, tp_m in [(1.5, 2.5), (1.8, 3.2), (2.0, 4.0)]:
                                grid.append(("SESSION_ORB_BREAKOUT", {
                                    "orb_bars": orb_n, "ema_trend": ema_t, "adx_period": adx_p, "adx_min": adx_m,
                                    "atr_period": 14, "session_mode": sess, "atr_rel_min": 0.95,
                                    "sl_atr_mult": sl_m, "tp_atr_mult": tp_m, "long_only": lo_flag,
                                }))
            for z_n in (14, 20, 30, 50):
                for z_th in (1.8, 2.2, 2.5):
                    for ema_t in (34, 89, 144, 200):
                        for rsi_p, rsi_l in [(9, 30.0), (14, 35.0), (21, 40.0)]:
                            for sl_m, tp_m in [(1.5, 2.5), (2.0, 3.5)]:
                                grid.append(("ZSCORE_VWAP_REVERSION", {
                                    "z_period": z_n, "z_thresh": z_th, "ema_trend": ema_t,
                                    "rsi_period": rsi_p, "rsi_low": rsi_l, "rsi_high": 100.0 - rsi_l,
                                    "atr_period": 14, "session_mode": "rth_full" if not is_crypto else "24_7",
                                    "sl_atr_mult": sl_m, "tp_atr_mult": tp_m, "long_only": lo_flag,
                                }))
            for sw_n in (10, 15, 20, 30):
                for ema_t in (34, 55, 89, 144):
                    for rsi_p, rsi_l in [(9, 35.0), (14, 40.0)]:
                        for atr_p in (10, 14, 20):
                            for sl_m, tp_m in [(1.5, 2.8), (2.0, 3.5)]:
                                grid.append(("LIQUIDITY_SWEEP_REVERSAL", {
                                    "sweep_bars": sw_n, "ema_trend": ema_t, "rsi_period": rsi_p,
                                    "rsi_low": rsi_l, "rsi_high": 100.0 - rsi_l, "atr_period": atr_p,
                                    "session_mode": "rth_open" if not is_crypto else "24_7",
                                    "sl_atr_mult": sl_m, "tp_atr_mult": tp_m, "long_only": lo_flag,
                                }))
        return grid

    # Capital Propio (Cripto 24/7 o TradFi)
    long_opts = (True, False)
    for dc in (10, 15, 20, 25, 30, 40):
        for ema_t in (50, 100, 200):
            for adx_m in (16.0, 20.0, 24.0):
                for vol_m in (1.0, 1.15) if is_crypto else (1.0,):
                    for ent in (1.0, 0.78):
                        for lo_flag in long_opts:
                            for sl_m, tp_m in [(1.5, 2.8), (2.0, 3.5), (2.0, 4.0), (2.5, 4.5)]:
                                grid.append(("DONCHIAN_ADX_BREAKOUT", {
                                    "donchian_period": dc, "ema_trend": ema_t, "adx_min": adx_m,
                                    "vol_mult": vol_m, "entropy_max": ent,
                                    "sl_atr_mult": sl_m, "tp_atr_mult": tp_m, "long_only": lo_flag,
                                }))

    for fp, sp in [(8, 21), (8, 30), (12, 36), (16, 48), (20, 50), (20, 100)]:
        for std in (1.5, 2.0, 2.5):
            for adx_m in (0.0, 18.0, 22.0):
                for lo_flag in long_opts:
                    for sl_m, tp_m in [(1.5, 2.5), (1.8, 3.0), (2.0, 3.5), (2.5, 4.5)]:
                        grid.append(("EMA_BB_PULLBACK", {
                            "fast_period": fp, "slow_period": sp, "std_dev": std,
                            "adx_min": adx_m, "sl_atr_mult": sl_m, "tp_atr_mult": tp_m, "long_only": lo_flag,
                        }))

    for fp, sp in [(8, 24), (12, 34), (15, 45), (20, 50), (20, 80)]:
        for adx_m in (18.0, 22.0, 25.0):
            for lo_flag in long_opts:
                for sl_m, tp_m in [(1.5, 2.5), (2.0, 3.5), (2.0, 4.0), (2.5, 4.5)]:
                    grid.append(("TREND_MOMENTUM_HYBRID", {
                        "fast_period": fp, "slow_period": sp, "adx_min": adx_m,
                        "rsi_low": 42.0, "rsi_high": 70.0,
                        "sl_atr_mult": sl_m, "tp_atr_mult": tp_m, "long_only": lo_flag,
                    }))

    for vw in (10, 14, 20, 30, 40):
        for ema_t in (50, 100, 200):
            for adx_m in (16.0, 20.0, 24.0):
                for lo_flag in long_opts:
                    for sl_m, tp_m in [(1.5, 2.5), (1.8, 3.0), (2.0, 3.5)]:
                        grid.append(("VWAP_TREND_VOLUME", {
                            "vwap_period": vw, "ema_trend": ema_t, "adx_min": adx_m,
                            "vol_mult": 1.0, "sl_atr_mult": sl_m, "tp_atr_mult": tp_m, "long_only": lo_flag,
                        }))

    for st_p in (7, 10, 14, 20):
        for st_m in (2.0, 2.5, 3.0, 3.5):
            for adx_m in (18.0, 22.0, 25.0):
                for lo_flag in long_opts:
                    for sl_m, tp_m in [(1.5, 2.5), (2.0, 3.5), (2.5, 4.5)]:
                        grid.append(("SUPERTREND_ADX_FOLLOW", {
                            "st_period": st_p, "st_mult": st_m, "adx_min": adx_m,
                            "sl_atr_mult": sl_m, "tp_atr_mult": tp_m, "long_only": lo_flag,
                        }))

    for bb_p in (14, 20, 24, 30):
        for std in (1.5, 2.0, 2.5):
            for rsi_l in (25.0, 30.0, 35.0, 40.0):
                for ema_t in (21, 34, 55, 89, 144, 200):
                    for lo_flag in long_opts:
                        for sl_m, tp_m in [(1.5, 2.5), (2.0, 3.0), (2.0, 3.5)]:
                            grid.append(("BOLLINGER_RSI_REVERSION", {
                                "bb_period": bb_p, "std_dev": std, "rsi_low": rsi_l, "rsi_high": 100.0 - rsi_l,
                                "ema_trend": ema_t, "atr_period": 14, "adx_period": 14, "rsi_period": 14,
                                "sl_atr_mult": sl_m, "tp_atr_mult": tp_m, "long_only": lo_flag,
                            }))

    for orb_n in (8, 12, 20):
        for ema_t in (21, 55, 89, 144):
            for adx_p, adx_m in [(10, 18.0), (14, 20.0), (21, 22.0)]:
                for lo_flag in long_opts:
                    for sl_m, tp_m in [(1.5, 2.8), (2.0, 3.5), (2.0, 4.0)]:
                        grid.append(("SESSION_ORB_BREAKOUT", {
                            "orb_bars": orb_n, "ema_trend": ema_t, "adx_period": adx_p, "adx_min": adx_m,
                            "atr_period": 14, "session_mode": "24_7" if is_crypto else "rth_full", "atr_rel_min": 0.95,
                            "sl_atr_mult": sl_m, "tp_atr_mult": tp_m, "long_only": lo_flag,
                        }))

    for z_n in (14, 20, 30, 50):
        for z_th in (1.8, 2.2, 2.5):
            for ema_t in (34, 89, 144, 200):
                for rsi_p, rsi_l in [(9, 30.0), (14, 35.0)]:
                    for lo_flag in long_opts:
                        for sl_m, tp_m in [(1.5, 2.5), (2.0, 3.5)]:
                            grid.append(("ZSCORE_VWAP_REVERSION", {
                                "z_period": z_n, "z_thresh": z_th, "ema_trend": ema_t,
                                "rsi_period": rsi_p, "rsi_low": rsi_l, "rsi_high": 100.0 - rsi_l,
                                "atr_period": 14, "session_mode": "24_7",
                                "sl_atr_mult": sl_m, "tp_atr_mult": tp_m, "long_only": lo_flag,
                            }))

    for sw_n in (10, 15, 20, 30):
        for ema_t in (34, 55, 89, 144):
            for rsi_p, rsi_l in [(9, 35.0), (14, 40.0)]:
                for lo_flag in long_opts:
                    for sl_m, tp_m in [(1.5, 2.8), (2.0, 3.5)]:
                        grid.append(("LIQUIDITY_SWEEP_REVERSAL", {
                            "sweep_bars": sw_n, "ema_trend": ema_t, "rsi_period": rsi_p,
                            "rsi_low": rsi_l, "rsi_high": 100.0 - rsi_l, "atr_period": 14,
                            "session_mode": "24_7" if is_crypto else "rth_full",
                            "sl_atr_mult": sl_m, "tp_atr_mult": tp_m, "long_only": lo_flag,
                        }))

    return grid


def _format_symbolic_trigger(family: str, params: Dict[str, Any]) -> str:
    if family == "SESSION_ORB_BREAKOUT":
        return f"SessionORB({params['orb_bars']}) · EMA({params['ema_trend']}) · ADX({params.get('adx_period', 14)})>={params['adx_min']} · {params.get('session_mode', '24_7')}"
    if family == "ZSCORE_VWAP_REVERSION":
        return f"ZScore({params['z_period']})±{params['z_thresh']} · EMA({params['ema_trend']}) · RSI({params.get('rsi_period', 14)})"
    if family == "LIQUIDITY_SWEEP_REVERSAL":
        return f"LiquiditySweep({params['sweep_bars']}) · EMA({params['ema_trend']}) · RSI({params.get('rsi_period', 14)})"
    if family == "EMA_BB_PULLBACK":
        return f"EMA({params['fast_period']}/{params['slow_period']}) · BB {params['std_dev']}σ · ADX>={params['adx_min']}"
    if family == "DONCHIAN_ADX_BREAKOUT":
        return f"Donchian({params['donchian_period']}) · EMA({params['ema_trend']}) · ADX>={params['adx_min']} · Vol>{params['vol_mult']}x"
    if family == "VWAP_TREND_VOLUME":
        return f"VWAP({params['vwap_period']}) · EMA({params['ema_trend']}) · ADX>={params['adx_min']}"
    if family == "TREND_MOMENTUM_HYBRID":
        return f"EMA({params['fast_period']}/{params['slow_period']}) · ADX>={params['adx_min']} · RSI[{params['rsi_low']}-{params['rsi_high']}]"
    if family == "SUPERTREND_ADX_FOLLOW":
        return f"Supertrend({params['st_period']},{params['st_mult']}) · ADX>={params['adx_min']}"
    return f"BB({params.get('bb_period', 20)},{params.get('std_dev', 2.0)}) · RSI<{params.get('rsi_low', 35)}"


FUTURES_DD_BY_ACCOUNT_USD = {
    50000: 4.00,
    100000: 3.50,
    150000: 3.00,
}

FUTURES_DLL_BY_ACCOUNT_USD = {
    50000: 2.40,   # $1,200 / $50,000
    100000: 1.80,  # $1,800 / $100,000
    150000: 1.80,  # $2,700 / $150,000
}


def get_futures_dd_limit(account_size_usd: int = 50000) -> float:
    return float(FUTURES_DD_BY_ACCOUNT_USD.get(int(account_size_usd), 4.00))


def get_futures_dll_limit(account_size_usd: int = 50000) -> float:
    return float(FUTURES_DLL_BY_ACCOUNT_USD.get(int(account_size_usd), 2.40))


def _infer_regime_gate(family: str, params: Dict[str, Any]) -> str:
    fam_u = family.upper()
    if any(k in fam_u for k in ("DONCHIAN", "SUPERTREND", "ORB", "TREND", "VWAP")):
        return "TRENDING_BULL_ONLY" if params.get("long_only") else "TRENDING_LOW_CHAOS"
    if any(k in fam_u for k in ("ZSCORE", "BOLLINGER_RSI", "LIQUIDITY_SWEEP", "EMA_BB")):
        return "RANGE_OR_PULLBACK_BULL" if params.get("long_only") else "LOW_ENTROPY_MEAN_REVERSION"
    return "ANY"


def evaluate_dataset_causal(
    df: pd.DataFrame,
    asset_name: str,
    tf_name: str,
    desk_mode: str,
    dry_run: bool = False,
    futures_account_size_usd: int = 50000,
) -> Tuple[List[Dict[str, Any]], int]:
    """Ejecuta el barrido causal 100% libre de look-ahead sobre (asset, tf, desk_mode)."""
    if df is None or len(df) < 180:
        return [], 0

    is_crypto = asset_name.upper() in CRYPTO_ASSETS
    is_prop = desk_mode.startswith("PROP_FIRM")
    is_futures = is_prop and ("FUTURES" in desk_mode)
    friction = 0.0012 if is_crypto else (0.00015 if is_prop else 0.0002)
    tf_hours_map = {
        "1m": 1.0 / 60.0, "2m": 2.0 / 60.0, "3m": 3.0 / 60.0, "5m": 5.0 / 60.0,
        "15m": 0.25, "30m": 0.5, "1h": 1.0, "2h": 2.0, "3h": 3.0, "4h": 4.0, "12h": 12.0, "1d": 24.0,
    }
    funding_per_bar = (0.0000125 * tf_hours_map.get(tf_name, 1.0)) if is_crypto else 0.0

    if desk_mode == "CAPITAL_PROPIO":
        max_allowed_dd = 18.0
        max_allowed_dll = 100.0
        min_pf = 1.30
        min_trades = 20
        risk_grid = (0.01, 0.015, 0.02)
    elif is_futures:
        max_allowed_dd = get_futures_dd_limit(futures_account_size_usd)
        max_allowed_dll = get_futures_dll_limit(futures_account_size_usd)
        min_pf = 1.30
        min_trades = 15
        risk_grid = (0.0075, 0.010, 0.012)
    else:
        max_allowed_dd = 8.00
        max_allowed_dll = 4.00
        min_pf = 1.30
        min_trades = 15
        risk_grid = (0.010, 0.0125, 0.015)

    mgmt_grid = [(0.0, 0.0), (1.0, 1.8), (1.2, 2.2)]

    n_years = max((df.index[-1] - df.index[0]).total_seconds() / (365.25 * 86400.0), 0.1)
    c0 = float(df["Close"].iloc[0])
    c1 = float(df["Close"].iloc[-1])
    bnh_return_pct = ((c1 - c0) / max(c0, 1e-6)) * 100.0
    bnh_cagr_pct = (((c1 / c0) ** (1.0 / n_years)) - 1.0) * 100.0 if (c1 > 0 and c0 > 0) else 0.0

    open_arr = np.ascontiguousarray(df["Open"].values, dtype=np.float64)
    high_arr = np.ascontiguousarray(df["High"].values, dtype=np.float64)
    low_arr = np.ascontiguousarray(df["Low"].values, dtype=np.float64)
    close_arr = np.ascontiguousarray(df["Close"].values, dtype=np.float64)
    day_ids = np.ascontiguousarray(df.index.strftime("%Y%m%d").astype(np.int64), dtype=np.int64)

    grid = build_param_grid(is_crypto=is_crypto, is_prop=is_prop)
    sig_cache: Dict[str, Dict[str, Any]] = {}
    precomp: Dict[str, Any] = {}
    survivors: List[Dict[str, Any]] = []
    total_trials = 0

    for family, params in grid:
        sig_key_dict = {k: v for k, v in params.items() if k not in ("sl_atr_mult", "tp_atr_mult")}
        sig_key = f"{family}:{json.dumps(sig_key_dict, sort_keys=True)}"
        if sig_key not in sig_cache:
            sig_cache[sig_key] = compute_causal_signals(
                df,
                family=family,
                params=params,
                allow_short=(not params.get("long_only", False)),
                precomp=precomp,
            )
        sig_data = sig_cache[sig_key]

        sl_m = float(params["sl_atr_mult"])
        tp_m = float(params["tp_atr_mult"])

        for be_r, trail_m in mgmt_grid:
            tp_eff = max(tp_m, 5.5) if trail_m > 0.0 else tp_m
            for risk_pct in risk_grid:
                total_trials += 1
                n_tr, wins, tot_pnl_pct, max_dd, pf, _, first_tgt_bar, trade_pnls, max_dll, max_single_pct = simulate_causal_bar_by_bar(
                    open_arr, high_arr, low_arr, close_arr, sig_data["atr"],
                    sig_data["buy"], sig_data["sell"], sig_data["exit_long"], sig_data["exit_short"],
                    sl_m, tp_eff, friction, risk_pct=risk_pct, max_leverage=3.0, max_holding_bars=360, latency_bars=1,
                    funding_rate_per_bar=funding_per_bar, day_ids=day_ids, be_trigger_r=be_r, trail_atr_mult=trail_m,
                )

                if n_tr < min_trades or tot_pnl_pct <= 0.0 or max_dd <= 0.0 or max_dd > max_allowed_dd:
                    continue
                if pf <= min_pf:
                    continue
                if is_prop and max_dll > max_allowed_dll:
                    continue

                tpy = max(1.0, float(n_tr) / n_years)
                rets = trade_pnls / 1000.0
                sr = float((np.mean(rets) / (np.std(rets) + 1e-12)) * np.sqrt(max(tpy, 36.0))) if len(rets) > 1 else 0.0

                ann_cagr = (((1.0 + tot_pnl_pct / 100.0) ** (1.0 / n_years)) - 1.0) * 100.0 if tot_pnl_pct > -100.0 else -100.0
                if desk_mode == "CAPITAL_PROPIO":
                    if ann_cagr <= bnh_cagr_pct:
                        continue
                    if len(open_arr) >= 400:
                        sp_idx = int(len(open_arr) * 0.70)
                        w_start = max(0, sp_idx - 50)
                        is_tr, _, is_pnl, _, is_pf, _, _, _, _, _ = simulate_causal_bar_by_bar(
                            open_arr[:sp_idx], high_arr[:sp_idx], low_arr[:sp_idx], close_arr[:sp_idx], sig_data["atr"][:sp_idx],
                            sig_data["buy"][:sp_idx], sig_data["sell"][:sp_idx], sig_data["exit_long"][:sp_idx], sig_data["exit_short"][:sp_idx],
                            sl_m, tp_eff, friction, risk_pct=risk_pct, max_leverage=3.0, max_holding_bars=360, latency_bars=1,
                            funding_rate_per_bar=funding_per_bar, be_trigger_r=be_r, trail_atr_mult=trail_m,
                        )
                        oos_tr, _, oos_pnl, _, oos_pf, _, _, _, _, _ = simulate_causal_bar_by_bar(
                            open_arr[w_start:], high_arr[w_start:], low_arr[w_start:], close_arr[w_start:], sig_data["atr"][w_start:],
                            sig_data["buy"][w_start:], sig_data["sell"][w_start:], sig_data["exit_long"][w_start:], sig_data["exit_short"][w_start:],
                            sl_m, tp_eff, friction, risk_pct=risk_pct, max_leverage=3.0, max_holding_bars=360, latency_bars=1,
                            funding_rate_per_bar=funding_per_bar, be_trigger_r=be_r, trail_atr_mult=trail_m,
                        )
                        if is_tr < 10 or is_pnl <= 0.0 or is_pf <= min_pf or oos_tr < 6 or oos_pnl <= 0.0 or oos_pf <= min_pf:
                            continue
                    days_to_target = None
                    sprint_tier = f"Multi-Año ({n_years:.1f}y IS/OOS)"
                else:
                    target_pct = 6.0 if is_futures else 8.0
                    if tot_pnl_pct < target_pct:
                        continue
                    # Consistencia 40% en Evaluación: ningún trade individual supera el 40% del total/objetivo
                    if max_single_pct > (0.40 * max(target_pct, tot_pnl_pct)):
                        continue
                    total_days = max(30.0, (df.index[-1] - df.index[50]).total_seconds() / 86400.0)
                    days_to_target = total_days / max(1e-6, tot_pnl_pct / target_pct)
                    if days_to_target > 120.0:
                        continue
                    sprint_tier = (
                        "OPTIMAL_<=30D" if days_to_target <= 30.0
                        else ("FAST_<=60D" if days_to_target <= 60.0 else "VALID_<=120D")
                    )

                # Estrés CAUSAL real @Skeptic: +1 barra extra de latencia (latency=2) y 2.0x fricción + 2.0x funding
                s_tr, _, s_pnl, s_dd, s_pf, s_sr, _, _, _, _ = simulate_causal_bar_by_bar(
                    open_arr, high_arr, low_arr, close_arr, sig_data["atr"],
                    sig_data["buy"], sig_data["sell"], sig_data["exit_long"], sig_data["exit_short"],
                    sl_m, tp_eff, friction * 2.0, risk_pct=risk_pct, max_leverage=3.0, max_holding_bars=360, latency_bars=2,
                    funding_rate_per_bar=funding_per_bar * 2.0, be_trigger_r=be_r, trail_atr_mult=trail_m,
                )
                req_stressed_pf = 1.10 if desk_mode == "CAPITAL_PROPIO" else 1.15
                if s_tr < max(10, min_trades // 2) or s_pf < req_stressed_pf or s_pnl <= 0.0 or s_dd > (max_allowed_dd * 1.15):
                    continue

                cum_curve = np.cumsum(rets)
                wr = (wins / float(n_tr)) * 100.0
                score = (pf * 0.4) + (sr * 0.4) - (max_dd * 0.05) + (s_pf * 0.2)
                if not is_prop:
                    score += min(0.50, n_years * 0.05)
                elif days_to_target is not None and days_to_target <= 15.0:
                    score += 0.75
                elif days_to_target is not None and days_to_target <= 30.0:
                    score += 0.35

                full_params = {**params, "tp_atr_mult": tp_eff, "risk_pct": risk_pct, "be_trigger_r": be_r, "trail_atr_mult": trail_m}
                survivors.append({
                    "asset": asset_name.upper(),
                    "tf": tf_name,
                    "timeframe": tf_name,
                    "desk_mode": desk_mode,
                    "family": family,
                    "macro_anchor": family,
                    "regime_gate": _infer_regime_gate(family, params),
                    "symbolic_trigger": _format_symbolic_trigger(family, full_params),
                    "params": full_params,
                    "sl_atr_mult": sl_m,
                    "tp_atr_mult": tp_eff,
                    "fast_period": params.get("fast_period") or params.get("donchian_period") or params.get("vwap_period") or params.get("bb_period") or params.get("st_period"),
                    "slow_period": params.get("slow_period") or params.get("ema_trend"),
                    "std_dev": params.get("std_dev") or params.get("st_mult"),
                    "n_trades": int(n_tr),
                    "tpy": round(float(tpy), 2),
                    "max_dd": round(float(max_dd), 2),
                    "max_daily_dd": round(float(max_dll), 2),
                    "profit_factor": round(float(pf), 2),
                    "stressed_pf": round(float(s_pf), 2),
                    "stressed_sharpe": round(float(s_sr), 2),
                    "win_rate": round(float(wr), 1),
                    "total_pnl_pct": round(float(tot_pnl_pct), 2),
                    "cagr_pct": round(float(ann_cagr), 2) if desk_mode == "CAPITAL_PROPIO" else None,
                    "bnh_cagr_pct": round(float(bnh_cagr_pct), 2) if desk_mode == "CAPITAL_PROPIO" else None,
                    "sharpe": round(float(sr), 2),
                    "score": round(float(score), 3),
                    "days_to_target": round(float(days_to_target), 1) if days_to_target is not None else None,
                    "sprint_tier": sprint_tier,
                    "cum_curve": cum_curve[:200].tolist(),
                    "sample_pnls": trade_pnls.tolist(),
                })

    sig_cache.clear()
    precomp.clear()
    return survivors, total_trials


def deduplicate_orthogonal(candidates: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    buckets: Dict[str, List[Dict[str, Any]]] = {}
    for c in candidates:
        bkey = f"{c['desk_mode']}_{c['asset']}_{c['tf']}"
        buckets.setdefault(bkey, []).append(c)

    stage2: List[Dict[str, Any]] = []
    for bkey, cands in buckets.items():
        cands.sort(key=lambda x: x["score"], reverse=True)
        retained = [cands[0]]
        for c in cands[1:]:
            curve_c = np.array(c["cum_curve"])
            is_dup = False
            for r in retained:
                if r["family"] == c["family"]:
                    curve_r = np.array(r["cum_curve"])
                    min_len = min(len(curve_c), len(curve_r))
                    if min_len > 10:
                        corr = np.corrcoef(curve_c[:min_len], curve_r[:min_len])[0, 1]
                        if not np.isnan(corr) and corr > 0.85:
                            is_dup = True
                            break
                if len(retained) >= 4:
                    is_dup = True
                    break
            if not is_dup:
                retained.append(c)
        print(f"    - Bucket {bkey}: {len(cands)} candidatas causales -> {len(retained)} familias ortogonales")
        stage2.extend(retained)
    return stage2


def audit_and_deploy(stage2: List[Dict[str, Any]], total_evals: int, today_tag: str, cycle_tag: str, dry_run: bool = False):
    np.random.seed(42)
    approved: List[Dict[str, Any]] = []
    rejected: List[Dict[str, Any]] = []
    n_eff_orth = max(6, len(stage2))

    for c in stage2:
        mode = c["desk_mode"]
        pnls = np.array(c.get("sample_pnls", []), dtype=np.float64)
        rets = pnls / 1000.0
        limit_dd = 18.0 if mode == "CAPITAL_PROPIO" else (get_futures_dd_limit(50000) if "FUTURES" in mode else 8.00)
        ann_fac = max(float(c.get("tpy") or 36.0), 36.0)

        try:
            dsr_res = calculate_deflated_sharpe_ratio(
                observed_sr=min(float(c["sharpe"]), 5.0),
                returns=rets,
                n_trials=max(100, total_evals),
                var_sharpe=0.10,
                annualization_factor=ann_fac,
                n_effective=n_eff_orth,
            )
            dsr_prob = float(dsr_res.get("dsr_prob", 0.0))
        except Exception:
            dsr_prob = 0.0

        try:
            mc_res = run_monte_carlo_bootstrap(
                trade_pnls=pnls,
                n_simulations=1000,
                initial_capital=1000.0,
                ruin_dd_limit_pct=limit_dd,
            )
            p95_dd = float(mc_res.get("p95_max_dd_pct", c["max_dd"] * 1.25))
            ruin_prob = float(mc_res.get("ruin_prob_pct", 0.0))
        except Exception:
            p95_dd = c["max_dd"] * 1.25
            ruin_prob = 0.0

        passed_risk = (p95_dd <= limit_dd * 1.15) and (ruin_prob <= 2.5) and (dsr_prob >= 0.65)
        c_audit = {
            **c,
            "observed_sharpe": c["sharpe"],
            "dsr_prob": round(dsr_prob, 4),
            "mc_p95_dd": round(p95_dd, 2),
            "mc_ruin_prob": round(ruin_prob, 4),
            "passed_skeptic": True,
            "passed_risk": passed_risk,
        }
        if passed_risk:
            c_audit["verdict"] = "APPROVED"
            approved.append(c_audit)
        else:
            c_audit["verdict"] = "REJECTED"
            rejected.append(c_audit)

    # Asignar titulares: Cripto HL (3 subcuentas), TradFi Capital Propio (NDX/SPX) y Fondeo (Futuros/CFD)
    titular_winners: Dict[str, Dict[str, Any]] = {}
    for coin, sid_titular in [("BTC", "CAP-20261107-001"), ("ETH", "CAP-20261107-002"), ("SOL", "STRAT-20261024-028")]:
        coin_cands = [a for a in approved if a["asset"] == coin and a["desk_mode"] == "CAPITAL_PROPIO"]
        if coin_cands:
            coin_cands.sort(key=lambda x: x["score"], reverse=True)
            titular_winners[sid_titular] = coin_cands[0]
    titular_obj_ids = {id(v): k for k, v in titular_winners.items()}

    tradfi_titular_obj_ids = set()
    for coin in ("NDX", "SPX", "EUR_USD"):
        t_cands = [a for a in approved if a["asset"] == coin and a["desk_mode"] == "CAPITAL_PROPIO"]
        if t_cands:
            t_cands.sort(key=lambda x: x["score"], reverse=True)
            tradfi_titular_obj_ids.add(id(t_cands[0]))
    for p_mode in ("PROP_FIRM_FUTURES", "PROP_FIRM_CFD"):
        p_cands = [a for a in approved if a["desk_mode"] == p_mode]
        if p_cands:
            p_cands.sort(key=lambda x: x["score"], reverse=True)
            tradfi_titular_obj_ids.add(id(p_cands[0]))

    idx = 0
    for a in approved:
        mode = a["desk_mode"]
        prefix = "CAP" if mode == "CAPITAL_PROPIO" else "PROP"
        if id(a) in titular_obj_ids:
            cid = titular_obj_ids[id(a)]
            a["role"] = "TITULAR"
        else:
            idx += 1
            cid = f"{prefix}-{today_tag}-{idx:03d}"
            a["role"] = "TITULAR" if id(a) in tradfi_titular_obj_ids else "SUPLENTE"
        a["candidate_id"] = cid
        a["strategy_id"] = cid
        print(
            f" -> [APROBADA CAUSAL] {cid} ({a['role']}) | {mode} | {a['asset']} {a['tf']} | "
            f"{a['family']} | Trades:{a['n_trades']} | PF:{a['profit_factor']} (Stress:{a['stressed_pf']}) | "
            f"Sharpe:{a['sharpe']} | DD:{a['max_dd']}% | DSR:{a['dsr_prob']:.4f} | MC_P95:{a['mc_p95_dd']:.2f}%"
        )

    for r in rejected:
        print(
            f" -> [RECHAZADA] {r['asset']} {r['tf']} {r['family']} | DSR:{r['dsr_prob']:.4f} | MC_P95:{r['mc_p95_dd']:.2f}% | Ruina:{r['mc_ruin_prob']:.2f}%"
        )

    if dry_run:
        print(f"\n[DRY-RUN] Aprobadas causales: {len(approved)} | Rechazadas: {len(rejected)}")
        return approved, rejected

    deployed_count = 0
    for a in approved:
        try:
            ok = auto_deploy_strategy(
                candidate=a,
                audit_phase3={
                    "dsr_prob": a["dsr_prob"],
                    "dsr_details": {"prob": a["dsr_prob"]},
                    "mc_p95_dd": a["mc_p95_dd"],
                    "mc_details": {"p95": a["mc_p95_dd"]},
                    "mc_ruin_prob": a["mc_ruin_prob"],
                },
                skeptic_res={"passed": True, "verdict": f"Causal +1 Bar Latency Stressed PF={a['stressed_pf']}"},
            )
            if ok:
                deployed_count += 1
        except Exception as e:
            print(f"    [WARN] Despliegue de {a['candidate_id']} falló: {e}")

    print(f"[FIN ETAPA 5] Desplegadas con éxito (100% cero look-ahead): {deployed_count}/{len(approved)}")
    return approved, rejected


PROP_OFFICIAL_TFS = ["5m", "15m", "30m"]
CAP_OFFICIAL_TFS = ["15m", "30m", "1h", "2h", "3h", "4h"]


def _grid_signature(is_crypto: bool, is_prop: bool) -> str:
    payload = json.dumps(
        {"v": 2, "is_prop": is_prop, "grid": build_param_grid(is_crypto=is_crypto, is_prop=is_prop)},
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _load_screener_registry(path: Path) -> Dict[str, Any]:
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"entries": {}}


def _save_screener_registry(path: Path, reg: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(reg, ensure_ascii=False, indent=2), encoding="utf-8")


def _update_memory_index(reg: Dict[str, Any], index_path: Path) -> None:
    index_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# ÍNDICE DE MEMORIA DEL SCREENER CAUSAL (NO REPETICIÓN DE EXPERIMENTOS)",
        f"- Actualizado: `{time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())}`",
        "- Temporalidades activas (7): `5m, 15m, 30m, 1h, 2h, 3h, 4h` (eliminadas `1m, 2m, 3m, 12h, 1d`).",
        "",
        "| Clave (Mesa · Activo · TF) | Barras | Última Vela | Pruebas | Superan Filtro | Mejor ROI | Mejor CAGR | Último Ciclo |",
        "| :--- | :---: | :--- | :---: | :---: | :---: | :---: | :--- |",
    ]
    for k, v in sorted(reg.get("entries", {}).items()):
        lines.append(
            f"| `{k}` | {v.get('bars', 0)} | `{v.get('last_bar', '-')}` | {v.get('n_evals', 0)} | "
            f"{v.get('n_survivors', 0)} | {v.get('best_roi', 0.0)}% | {v.get('best_cagr', '-')}% | {v.get('last_cycle', '-')} |"
        )
    index_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description="Screener Causal Cero Look-Ahead (3 Ciclos Especializados)")
    parser.add_argument("--cycle", type=str, default="MANUAL", help="0800 (Prop Firm), 1400 (Crypto), 2000 (TradFi), o MANUAL")
    parser.add_argument("--dry-run", action="store_true", help="Solo evalúa y muestra resultados sin desplegar")
    parser.add_argument("--force", action="store_true", help="Fuerza re-evaluación ignorando memoria de última vela")
    args, _ = parser.parse_known_args()

    cycle_tag = args.cycle.upper()
    today_tag = time.strftime("%Y%m%d", time.gmtime())

    run_prop = cycle_tag in ("0800", "MANUAL", "ALL")
    run_crypto = cycle_tag in ("1400", "MANUAL", "ALL")
    run_tradfi = cycle_tag in ("2000", "MANUAL", "ALL")

    print("=" * 80)
    print(f"SCREENER CAUSAL CERO LOOK-AHEAD [CICLO: {cycle_tag} | prop={run_prop} crypto={run_crypto} tradfi={run_tradfi}]")
    print(f"Timestamp: {time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())}")
    print("=" * 80)

    t0 = time.time()
    stage1_candidates: List[Dict[str, Any]] = []
    total_evals = 0

    reg_path = BASE_DIR / "data" / "screener_evaluated_registry.json"
    mem_index_path = BASE_DIR / "library" / "audit" / "SCREENER_MEMORY_INDEX.md"
    registry = _load_screener_registry(reg_path)
    entries = registry.setdefault("entries", {})

    def _run_bucket(label: str, df: Optional[pd.DataFrame], sym: str, tf: str, mode: str, is_crypto: bool, is_prop: bool) -> None:
        nonlocal total_evals
        if df is None or len(df) < 200:
            return
        last_bar = str(df.index[-1])
        ghash = _grid_signature(is_crypto=is_crypto, is_prop=is_prop)
        reg_key = f"{mode}:{sym}:{tf}"
        prev = entries.get(reg_key)
        if not args.force and prev and prev.get("last_bar") == last_bar and prev.get("grid_hash") == ghash:
            print(f"  [SKIP MEMORIA {label}] ya evaluado con misma última vela ({last_bar}) y mismo grid.")
            return

        cands, n_ev = evaluate_dataset_causal(df, sym, tf, mode, dry_run=args.dry_run)
        total_evals += n_ev
        stage1_candidates.extend(cands)
        best_roi = max((c.get("total_pnl_pct", 0.0) for c in cands), default=0.0)
        best_cagr = max((c.get("cagr_pct") or 0.0 for c in cands), default=0.0)
        entries[reg_key] = {
            "bars": int(len(df)),
            "last_bar": last_bar,
            "grid_hash": ghash,
            "n_evals": int(n_ev),
            "n_survivors": int(len(cands)),
            "best_roi": round(float(best_roi), 2),
            "best_cagr": round(float(best_cagr), 2),
            "last_cycle": f"{today_tag}_{cycle_tag}",
        }
        print(f"  [{label}] {len(df)} barras | {n_ev} pruebas causales -> {len(cands)} superan umbrales")

    # Ciclo 0800 · Turno 1: Prop Firm Sprint (365d · 5m, 15m, 30m)
    if run_prop:
        for sym in ["NDX", "SPX", "EUR_USD"]:
            tfs_prop = PROP_OFFICIAL_TFS if sym in ("NDX", "SPX") else ["15m", "30m"]
            for tf in tfs_prop:
                df = load_tradfi_dataset(sym, tf, prop_window_days=365)
                modes = ["PROP_FIRM_FUTURES", "PROP_FIRM_CFD"] if sym in ("NDX", "SPX") else ["PROP_FIRM_CFD"]
                for mode in modes:
                    _run_bucket(f"{mode} {sym} {tf}", df, sym, tf, mode, is_crypto=False, is_prop=True)

    # Ciclo 1400 · Turno 2: Capital Propio Crypto 24/7 (Hyperliquid/Binance · 15m..4h)
    if run_crypto:
        for sym in ["BTC", "ETH", "SOL"]:
            for tf in CAP_OFFICIAL_TFS:
                df = load_crypto_dataset(sym, tf)
                _run_bucket(f"CRYPTO {sym}/USDC {tf}", df, sym, tf, "CAPITAL_PROPIO", is_crypto=True, is_prop=False)

    # Ciclo 2000 · Turno 3: Capital Propio TradFi 2016-2026 (NDX, SPX, EUR_USD · 15m..4h)
    if run_tradfi:
        for sym in ["NDX", "SPX", "EUR_USD"]:
            for tf in CAP_OFFICIAL_TFS:
                df = load_tradfi_dataset(sym, tf, prop_window_days=None)
                _run_bucket(f"TRADFI {sym} {tf}", df, sym, tf, "CAPITAL_PROPIO", is_crypto=False, is_prop=False)

    if not args.dry_run:
        _save_screener_registry(reg_path, registry)
        _update_memory_index(registry, mem_index_path)

    print(f"\n[ETAPA 1] {total_evals} backtests causales completados en {time.time() - t0:.2f}s -> {len(stage1_candidates)} candidatos.")
    if not stage1_candidates:
        print("[INFO] Sin nuevos candidatos en esta ventana.")
        return

    stage2 = deduplicate_orthogonal(stage1_candidates)
    print(f"[ETAPA 2] {len(stage2)} familias ortogonales tras clustering.")
    approved, rejected = audit_and_deploy(stage2, total_evals, today_tag, cycle_tag, dry_run=args.dry_run)

    if not args.dry_run:
        reports_dir = BASE_DIR / "reports"
        reports_dir.mkdir(parents=True, exist_ok=True)
        rep = [
            f"# INFORME SCREENER CAUSAL CERO LOOK-AHEAD ({today_tag} {cycle_tag})",
            f"- Evaluaciones causales: **{total_evals}**",
            f"- Aprobadas DSR >= 0.65 + @Skeptic Latencia +1 Barra + Fricción 2x: **{len(approved)}**",
            "",
            "| ID | Rol | Mesa | Activo | TF | Familia | Trades | ROI Neto | CAGR | Duración | PF | Stress PF | Sharpe | Max DD | DSR | MC P95 DD |",
            "| :--- | :--- | :--- | :--- | :---: | :--- | :---: | :---: | :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: |",
        ]
        for a in approved:
            cagr_str = f"{a['cagr_pct']}%" if a.get("cagr_pct") is not None else "-"
            dur_str = str(a.get("sprint_tier") or "-")
            rep.append(
                f"| `{a['candidate_id']}` | {a['role']} | {a['desk_mode']} | {a['asset']} | {a['tf']} | "
                f"{a['family']} | {a['n_trades']} | {a['total_pnl_pct']}% | {cagr_str} | {dur_str} | {a['profit_factor']} | {a['stressed_pf']} | "
                f"{a['sharpe']} | {a['max_dd']}% | {a['dsr_prob']} | {a['mc_p95_dd']}% |"
            )
        (reports_dir / f"SCREENER_CAUSAL_{today_tag}_{cycle_tag}.md").write_text("\n".join(rep), encoding="utf-8")


if __name__ == "__main__":
    main()
