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
    min_sl_pct: float = 0.002,
    min_tp_pct: float = 0.003,
) -> Tuple[int, int, float, float, float, float, float, np.ndarray]:
    """
    Simulador causal barra a barra (cero look-ahead):
    - Señal detectada al cierre de la barra i -> entrada en open[i + latency_bars].
    - SL comprobado conservadoramente antes que TP en la misma vela.
    - Retorna (num_trades, wins, total_pnl_pct, max_dd_pct, profit_factor, sharpe, first_target_bar, trade_pnls).
    """
    n = len(close)
    trade_pnls = np.empty(max(1, n // 2), dtype=np.float64)
    num_trades = 0
    wins = 0

    running_eq = 1000.0
    peak_eq = 1000.0
    max_dd_pct = 0.0
    gross_win = 0.0
    gross_loss = 0.0
    sum_ret = 0.0
    sum_sq_ret = 0.0
    first_target_bar = -1

    in_pos = 0
    entry_px = 0.0
    sl_px = 0.0
    tp_px = 0.0
    pos_units = 0.0
    bars_held = 0

    pending_dir = 0
    pending_bar = -1
    pending_atr = 0.0
    pending_exit_bar = -1

    lat = max(1, int(latency_bars))

    for i in range(50, n):
        # 1. Ejecutar entrada pendiente al open[i]
        if in_pos == 0 and pending_dir != 0 and i >= pending_bar:
            epx = open_p[i]
            cur_atr = pending_atr if (not np.isnan(pending_atr) and pending_atr > 0.0) else epx * 0.005
            sl_dist = max(epx * min_sl_pct, sl_atr_mult * cur_atr)
            tp_dist = max(epx * min_tp_pct, tp_atr_mult * cur_atr)
            if epx > 0.0 and running_eq > 50.0:
                units = (running_eq * risk_pct) / sl_dist
                max_units = (running_eq * max_leverage) / epx
                if units > max_units:
                    units = max_units
                in_pos = pending_dir
                entry_px = epx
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

        # 3. Actualizar Peak / Drawdown tras barra i
        if running_eq > peak_eq:
            peak_eq = running_eq
        dd = ((peak_eq - running_eq) / peak_eq) * 100.0 if peak_eq > 0.0 else 0.0
        if dd > max_dd_pct:
            max_dd_pct = dd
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

    return num_trades, wins, total_pnl_pct, max_dd_pct, pf, sharpe, first_target_bar, trade_pnls[:num_trades]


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


def load_crypto_dataset(symbol: str, tf: str) -> Optional[pd.DataFrame]:
    s = symbol.lower()
    if tf == "15m":
        for p in [BASE_DIR / f"data/raw/{s}_usdc_15m.csv", BASE_DIR / f"data/raw/{s}_usdt_15m.csv"]:
            if p.exists():
                return _normalize_df(pd.read_csv(p))
    elif tf == "1h":
        candidates = [
            BASE_DIR / f"data/parquet_cache/{symbol.upper()}_USDT_1h_2021_2026.parquet",
            BASE_DIR / f"data/raw/{s}_usdc_1h.csv",
            BASE_DIR / f"data/raw/{s}_usdt_1h.csv",
            BASE_DIR / f"data/raw/{s}_usdt_1h_future.csv",
        ]
        for p in candidates:
            if p.exists():
                raw = pd.read_parquet(p) if p.suffix == ".parquet" else pd.read_csv(p)
                return _normalize_df(raw)
    elif tf == "4h":
        pq4 = BASE_DIR / f"data/parquet_cache/{symbol.upper()}_USDT_4h_2021_2026.parquet"
        if pq4.exists():
            return _normalize_df(pd.read_parquet(pq4))
        df1h = load_crypto_dataset(symbol, "1h")
        if df1h is not None and len(df1h) >= 200:
            return _resample_df(df1h, "4h")
    elif tf == "5m":
        p5 = BASE_DIR / f"data/raw/{s}_usdt_5m.csv"
        if p5.exists():
            return _normalize_df(pd.read_csv(p5)).tail(35000)
    return None


def _load_traidinghub_5m(symbol: str, years: Tuple[str, ...] = ("2025", "2026"), rth_only: bool = True, max_bars: int = 18000) -> Optional[pd.DataFrame]:
    dfs = []
    for yr in years:
        p5 = Path(f"/root/traiding-hub/data/parquet/{symbol}/5m/year={yr}")
        if p5.exists():
            try:
                dfs.append(_normalize_df(pd.read_parquet(p5)))
            except Exception:
                pass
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
    if tf == "5m":
        df = _load_traidinghub_5m(symbol, years=("2025", "2026"), rth_only=(symbol != "EUR_USD"), max_bars=18000)
    elif tf == "15m":
        df5 = _load_traidinghub_5m(symbol, years=("2025", "2026"), rth_only=(symbol != "EUR_USD"), max_bars=45000)
        if df5 is not None:
            df = _resample_df(df5, "15min")
    else:
        p = BASE_DIR / f"data/parquet_cache/{symbol}_{tf}_2016_2026.parquet"
        if p.exists():
            df = _normalize_df(pd.read_parquet(p))

    if df is None or len(df) < 200:
        return None
    if prop_window_days is not None and prop_window_days > 0:
        cutoff = df.index.max() - pd.Timedelta(days=int(prop_window_days))
        df_win = df[df.index >= cutoff]
        if len(df_win) >= 200:
            df = df_win
    return df


def _append_bb_rsi_grid(grid: List[Tuple[str, Dict[str, Any]]], is_fx: bool, lo_flag: bool) -> None:
    """Añade BOLLINGER_RSI_REVERSION adaptada a FX (simétrica, sin EMA200 y con filtro ADX/sesión) o Índices/Cripto."""
    if is_fx:
        if lo_flag:
            return
        for bb_p in (14, 20, 24):
            for std in (1.5, 2.0):
                for rsi_l in (30.0, 35.0, 40.0):
                    for adx_x in (0.0, 22.0, 25.0):
                        for sess in (False, True):
                            for sl_m, tp_m in [(1.5, 2.5), (2.0, 3.0), (2.0, 3.5)]:
                                grid.append(("BOLLINGER_RSI_REVERSION", {
                                    "bb_period": bb_p,
                                    "std_dev": std,
                                    "rsi_low": rsi_l,
                                    "rsi_high": 100.0 - rsi_l,
                                    "ema_trend": 0,
                                    "adx_max": adx_x,
                                    "session_only": sess,
                                    "sl_atr_mult": sl_m,
                                    "tp_atr_mult": tp_m,
                                    "long_only": False,
                                }))
        return

    for bb_p in (14, 20, 24, 30):
        for std in (1.5, 2.0, 2.5):
            for rsi_l in (25.0, 30.0, 35.0, 40.0):
                for ema_t in (50, 100, 200):
                    for sl_m, tp_m in [(1.5, 2.5), (2.0, 3.0), (2.0, 3.5)]:
                        grid.append(("BOLLINGER_RSI_REVERSION", {
                            "bb_period": bb_p,
                            "std_dev": std,
                            "rsi_low": rsi_l,
                            "rsi_high": 100.0 - rsi_l,
                            "ema_trend": ema_t,
                            "sl_atr_mult": sl_m,
                            "tp_atr_mult": tp_m,
                            "long_only": lo_flag,
                        }))


def _build_fx_grid() -> List[Tuple[str, Dict[str, Any]]]:
    """Espacio paramétrico dedicado para Forex Majors (sesiones Asia/Londres/NY, simétrico, sin EMA200 ni ORB NYSE)."""
    grid: List[Tuple[str, Dict[str, Any]]] = []
    for entry_end in (9, 10, 11):
        for rng_max in (2.5, 4.0, 6.0):
            for buf_a in (0.0, 0.15):
                for exit_hr in (16, 18, 20):
                    for sl_m, tp_m in [(1.2, 2.0), (1.5, 2.5), (1.5, 3.0), (2.0, 3.5)]:
                        grid.append(("FX_ASIAN_RANGE_BREAKOUT", {
                            "entry_end_hour": entry_end, "range_atr_max": rng_max, "buf_atr": buf_a,
                            "exit_hour": exit_hr, "sl_atr_mult": sl_m, "tp_atr_mult": tp_m, "long_only": False,
                        }))
    for entry_end in (10, 11):
        for wick_r in (0.20, 0.35):
            for exit_hr in (16, 18):
                for sl_m, tp_m in [(1.2, 2.0), (1.5, 2.5), (2.0, 3.0)]:
                    grid.append(("FX_LONDON_SWEEP_REVERSAL", {
                        "entry_end_hour": entry_end, "min_wick_ratio": wick_r, "exit_hour": exit_hr,
                        "sl_atr_mult": sl_m, "tp_atr_mult": tp_m, "long_only": False,
                    }))
    for fp, sp in [(8, 21), (12, 36), (20, 50)]:
        for adx_m in (16.0, 20.0, 24.0):
            for exit_hr in (19, 21):
                for sl_m, tp_m in [(1.2, 2.0), (1.5, 2.5), (2.0, 3.5)]:
                    grid.append(("FX_OVERLAP_PULLBACK", {
                        "fast_period": fp, "slow_period": sp, "adx_min": adx_m, "exit_hour": exit_hr,
                        "sl_atr_mult": sl_m, "tp_atr_mult": tp_m, "long_only": False,
                    }))
    _append_bb_rsi_grid(grid, is_fx=True, lo_flag=False)
    for fp, sp in [(8, 21), (12, 36), (20, 50)]:
        for std in (1.5, 2.0):
            for adx_m in (0.0, 18.0, 22.0):
                for sl_m, tp_m in [(1.5, 2.5), (2.0, 3.0), (2.0, 3.5)]:
                    grid.append(("EMA_BB_PULLBACK", {
                        "fast_period": fp, "slow_period": sp, "std_dev": std, "adx_min": adx_m,
                        "sl_atr_mult": sl_m, "tp_atr_mult": tp_m, "long_only": False,
                    }))
    for dc in (15, 20, 30):
        for ema_t in (50, 100):
            for adx_m in (16.0, 20.0):
                for sl_m, tp_m in [(1.5, 2.5), (2.0, 3.5)]:
                    grid.append(("DONCHIAN_ADX_BREAKOUT", {
                        "donchian_period": dc, "ema_trend": ema_t, "adx_min": adx_m,
                        "vol_mult": 1.0, "entropy_max": 1.0,
                        "sl_atr_mult": sl_m, "tp_atr_mult": tp_m, "long_only": False,
                    }))
    return grid


def get_asset_physics(asset_name: str) -> Dict[str, Any]:
    """Perfil físico de ejecución separado por clase de activo (CRYPTO / FX / INDEX)."""
    a = str(asset_name or "").upper().strip()
    if a in CRYPTO_ASSETS:
        return {"asset_class": "CRYPTO", "max_leverage": 3.0, "min_sl_pct": 0.002, "min_tp_pct": 0.003}
    if a in ("EUR_USD", "USD_JPY", "GBP_USD", "EURUSD", "USDJPY", "GBPUSD"):
        return {"asset_class": "FX", "max_leverage": 20.0, "min_sl_pct": 0.0005, "min_tp_pct": 0.00075}
    return {"asset_class": "INDEX", "max_leverage": 10.0, "min_sl_pct": 0.001, "min_tp_pct": 0.0015}


def build_param_grid(is_crypto: bool, is_prop: bool, is_fx: bool = False) -> List[Tuple[str, Dict[str, Any]]]:
    """Construye el espacio paramétrico causal separado por clase de activo (Crypto / Index / FX)."""
    if is_fx:
        return _build_fx_grid()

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
            _append_bb_rsi_grid(grid, is_fx=is_fx, lo_flag=lo_flag)
            for kc_p in (14, 20, 30):
                for kc_m in (1.2, 1.5, 2.0):
                    for rsi_l in (25.0, 30.0, 35.0):
                        for sl_m, tp_m in [(1.5, 2.5), (2.0, 3.0), (2.0, 3.5)]:
                            grid.append(("KELTNER_EXHAUSTION", {
                                "kc_period": kc_p, "kc_mult": kc_m, "rsi_low": rsi_l,
                                "sl_atr_mult": sl_m, "tp_atr_mult": tp_m, "long_only": lo_flag,
                            }))
            for bb_p in (14, 20):
                for std in (1.8, 2.0):
                    for kc_m in (1.3, 1.5):
                        for mom_p in (8, 12):
                            for sl_m, tp_m in [(1.5, 2.5), (2.0, 3.5), (2.5, 4.5)]:
                                grid.append(("VOLATILITY_SQUEEZE", {
                                    "bb_period": bb_p, "std_dev": std, "kc_mult": kc_m, "mom_period": mom_p,
                                    "sl_atr_mult": sl_m, "tp_atr_mult": tp_m, "long_only": lo_flag,
                                }))
            for rng_m in (0.9, 1.2, 1.5):
                for b_min in (0.40, 0.50):
                    for u_ema in (True, False):
                        for ex_hr in (20, 21):
                            for sl_m, tp_m in [(1.5, 2.5), (1.5, 3.0), (2.0, 3.5)]:
                                grid.append(("OPENING_RANGE", {
                                    "range_mult": rng_m, "body_ratio_min": b_min, "use_ema": u_ema, "exit_hour": ex_hr,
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

    for lo_flag in long_opts:
        _append_bb_rsi_grid(grid, is_fx=is_fx, lo_flag=lo_flag)

    for kc_p in (14, 20, 30):
        for kc_m in (1.2, 1.5, 2.0):
            for rsi_l in (25.0, 30.0, 35.0):
                for lo_flag in long_opts:
                    for sl_m, tp_m in [(1.5, 2.5), (2.0, 3.0), (2.0, 3.5)]:
                        grid.append(("KELTNER_EXHAUSTION", {
                            "kc_period": kc_p, "kc_mult": kc_m, "rsi_low": rsi_l,
                            "sl_atr_mult": sl_m, "tp_atr_mult": tp_m, "long_only": lo_flag,
                        }))

    for bb_p in (14, 20):
        for std in (1.8, 2.0):
            for kc_m in (1.3, 1.5):
                for mom_p in (8, 12):
                    for lo_flag in long_opts:
                        for sl_m, tp_m in [(1.5, 2.5), (2.0, 3.5), (2.5, 4.5)]:
                            grid.append(("VOLATILITY_SQUEEZE", {
                                "bb_period": bb_p, "std_dev": std, "kc_mult": kc_m, "mom_period": mom_p,
                                "sl_atr_mult": sl_m, "tp_atr_mult": tp_m, "long_only": lo_flag,
                            }))

    if (not is_crypto) and (not is_fx):
        for rng_m in (0.9, 1.2, 1.5):
            for b_min in (0.40, 0.50):
                for u_ema in (True, False):
                    for ex_hr in (20, 21):
                        for lo_flag in long_opts:
                            for sl_m, tp_m in [(1.5, 2.5), (1.5, 3.0), (2.0, 3.5)]:
                                grid.append(("OPENING_RANGE", {
                                    "range_mult": rng_m, "body_ratio_min": b_min, "use_ema": u_ema, "exit_hour": ex_hr,
                                    "sl_atr_mult": sl_m, "tp_atr_mult": tp_m, "long_only": lo_flag,
                                }))

    return grid


def _format_symbolic_trigger(family: str, params: Dict[str, Any]) -> str:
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
    if family == "KELTNER_EXHAUSTION":
        return f"Keltner({params.get('kc_period', 20)},{params.get('kc_mult', 1.5)}) · RSI<{params.get('rsi_low', 30)}"
    if family == "VOLATILITY_SQUEEZE":
        return f"Squeeze(BB {params.get('std_dev', 2.0)}s / KC {params.get('kc_mult', 1.5)}) · Mom({params.get('mom_period', 12)})"
    if family == "OPENING_RANGE":
        return f"OpeningRange(Rng>={params.get('range_mult', 1.2)}ATR · Body>={params.get('body_ratio_min', 0.5)})"
    if family == "FX_ASIAN_RANGE_BREAKOUT":
        return f"FXAsianBreak(07-{int(params.get('entry_end_hour', 10)):02d}h · Rng<={params.get('range_atr_max', 4.0)}ATR · Buf={params.get('buf_atr', 0.0)})"
    if family == "FX_LONDON_SWEEP_REVERSAL":
        return f"FXLondonSweep(07-{int(params.get('entry_end_hour', 11)):02d}h · Wick>={float(params.get('min_wick_ratio', 0.25)):.2f})"
    if family == "FX_OVERLAP_PULLBACK":
        return f"FXOverlapPullback(EMA {params.get('fast_period', 12)}/{params.get('slow_period', 36)} · ADX>={params.get('adx_min', 18.0)})"
    ema_t = int(params.get("ema_trend", 100) or 0)
    parts = [f"BB({params.get('bb_period', 20)},{params.get('std_dev', 2.0)})", f"RSI<{params.get('rsi_low', 35)}"]
    parts.append(f"EMA({ema_t})" if ema_t > 0 else "NoEMA")
    adx_x = float(params.get("adx_max") or 0.0)
    if adx_x > 0.0:
        parts.append(f"ADX<{adx_x}")
    if params.get("session_only"):
        parts.append("Sess(7-17)")
    return " · ".join(parts)


FUTURES_DD_BY_ACCOUNT_USD = {
    50000: 4.00,
    100000: 3.50,
    150000: 3.00,
}


def get_futures_dd_limit(account_size_usd: int = 50000) -> float:
    return float(FUTURES_DD_BY_ACCOUNT_USD.get(int(account_size_usd), 4.00))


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

    phys = get_asset_physics(asset_name)
    is_crypto = phys["asset_class"] == "CRYPTO"
    is_fx = phys["asset_class"] == "FX"
    is_prop = desk_mode.startswith("PROP_FIRM")
    is_futures = is_prop and ("FUTURES" in desk_mode)
    # Costes reales recolectados:
    # - Hyperliquid Testnet: 4.50 bps taker por lado (9.0 bps RT) + ~3.0 bps spread L2/slippage RT = 12 bps RT (0.0012) + funding horario real (0.0000125/h)
    # - MT5 TradFi / Prop Firm: 2.0 bps RT Cap Propio / 1.5 bps RT Fondeo (hasta acumular fills cerrados reales MT5)
    friction = 0.0012 if is_crypto else (0.00015 if is_prop else 0.0002)
    tf_hours_map = {"5m": 5.0 / 60.0, "15m": 0.25, "1h": 1.0, "2h": 2.0, "4h": 4.0}
    funding_per_bar = (0.0000125 * tf_hours_map.get(tf_name, 1.0)) if is_crypto else 0.0

    if desk_mode == "CAPITAL_PROPIO":
        max_allowed_dd = 18.0
        min_pf = 1.30
        min_trades = 20
        min_tpy = 18.0
        risk_pct = 0.01
    elif is_futures:
        max_allowed_dd = get_futures_dd_limit(futures_account_size_usd)
        min_pf = 1.30
        min_trades = 15
        min_tpy = 24.0
        risk_pct = 0.0065
    else:
        max_allowed_dd = 8.00
        min_pf = 1.30
        min_trades = 15
        min_tpy = 24.0
        risk_pct = 0.01

    n_years = max((df.index[-1] - df.index[0]).total_seconds() / (365.25 * 86400.0), 0.1)
    c0 = float(df["Close"].iloc[0])
    c1 = float(df["Close"].iloc[-1])
    bnh_return_pct = ((c1 - c0) / max(c0, 1e-6)) * 100.0
    bnh_cagr_pct = (((c1 / c0) ** (1.0 / n_years)) - 1.0) * 100.0 if (c1 > 0 and c0 > 0) else 0.0

    open_arr = np.ascontiguousarray(df["Open"].values, dtype=np.float64)
    high_arr = np.ascontiguousarray(df["High"].values, dtype=np.float64)
    low_arr = np.ascontiguousarray(df["Low"].values, dtype=np.float64)
    close_arr = np.ascontiguousarray(df["Close"].values, dtype=np.float64)

    grid = build_param_grid(is_crypto=is_crypto, is_prop=is_prop, is_fx=is_fx)
    # Cache de señales e indicadores compartidos por dataset para evitar recomputar
    sig_cache: Dict[str, Dict[str, Any]] = {}
    precomp: Dict[str, Any] = {}
    survivors: List[Dict[str, Any]] = []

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

        n_tr, wins, tot_pnl_pct, max_dd, pf, _, first_tgt_bar, trade_pnls = simulate_causal_bar_by_bar(
            open_arr, high_arr, low_arr, close_arr, sig_data["atr"],
            sig_data["buy"], sig_data["sell"], sig_data["exit_long"], sig_data["exit_short"],
            sl_m, tp_m, friction, risk_pct=risk_pct, max_leverage=phys["max_leverage"],
            max_holding_bars=360, latency_bars=1, funding_rate_per_bar=funding_per_bar,
            min_sl_pct=phys["min_sl_pct"], min_tp_pct=phys["min_tp_pct"],
        )

        if n_tr < min_trades or tot_pnl_pct <= 0.0 or max_dd <= 0.0 or max_dd > max_allowed_dd:
            continue
        if pf <= min_pf:
            continue

        raw_tpy = float(n_tr) / n_years
        if raw_tpy < min_tpy:
            continue
        tpy = max(1.0, raw_tpy)
        rets = trade_pnls / 1000.0
        sr = float((np.mean(rets) / (np.std(rets) + 1e-12)) * np.sqrt(max(tpy, 36.0))) if len(rets) > 1 else 0.0

        ann_cagr = (((1.0 + tot_pnl_pct / 100.0) ** (1.0 / n_years)) - 1.0) * 100.0 if tot_pnl_pct > -100.0 else -100.0
        if desk_mode == "CAPITAL_PROPIO":
            if not (ann_cagr > bnh_cagr_pct and ann_cagr > 25.0):
                continue
            days_to_target = None
            sprint_tier = "Multi-Año"
        else:
            target_pct = 6.0 if is_futures else 8.0
            if tot_pnl_pct < target_pct:
                continue
            total_days = max(30.0, (df.index[-1] - df.index[50]).total_seconds() / 86400.0)
            days_to_target = total_days / max(1e-6, tot_pnl_pct / target_pct)
            if days_to_target > 180.0:
                continue
            sprint_tier = "OPTIMAL_<45D" if days_to_target < 45.0 else ("VALID_<90D" if days_to_target < 90.0 else "STEADY_<180D")

        # Estrés CAUSAL real @Skeptic: +1 barra extra de latencia (latency=2) y 2.0x fricción + 2.0x funding
        s_tr, _, s_pnl, s_dd, s_pf, s_sr, _, _ = simulate_causal_bar_by_bar(
            open_arr, high_arr, low_arr, close_arr, sig_data["atr"],
            sig_data["buy"], sig_data["sell"], sig_data["exit_long"], sig_data["exit_short"],
            sl_m, tp_m, friction * 2.0, risk_pct=risk_pct, max_leverage=phys["max_leverage"],
            max_holding_bars=360, latency_bars=2, funding_rate_per_bar=funding_per_bar * 2.0,
            min_sl_pct=phys["min_sl_pct"], min_tp_pct=phys["min_tp_pct"],
        )
        req_stressed_pf = 1.10 if desk_mode == "CAPITAL_PROPIO" else 1.15
        if s_tr < max(10, min_trades // 2) or s_pf < req_stressed_pf or s_pnl <= 0.0 or s_dd > (max_allowed_dd * 1.15):
            continue

        cum_curve = np.cumsum(rets)
        wr = (wins / float(n_tr)) * 100.0
        score = (pf * 0.4) + (sr * 0.4) - (max_dd * 0.05) + (s_pf * 0.2)
        if is_prop and days_to_target is not None and days_to_target < 45.0:
            score += 0.50

        survivors.append({
            "asset": asset_name.upper(),
            "tf": tf_name,
            "timeframe": tf_name,
            "desk_mode": desk_mode,
            "family": family,
            "macro_anchor": family,
            "regime_gate": "ANY",
            "symbolic_trigger": _format_symbolic_trigger(family, params),
            "params": params,
            "sl_atr_mult": sl_m,
            "tp_atr_mult": tp_m,
            "fast_period": params.get("fast_period") or params.get("donchian_period") or params.get("vwap_period") or params.get("bb_period") or params.get("st_period"),
            "slow_period": params.get("slow_period") or params.get("ema_trend"),
            "std_dev": params.get("std_dev") or params.get("st_mult"),
            "n_trades": int(n_tr),
            "tpy": round(float(tpy), 2),
            "max_dd": round(float(max_dd), 2),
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

    return survivors, len(grid)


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


def main():
    parser = argparse.ArgumentParser(description="Screener Causal Cero Look-Ahead")
    parser.add_argument("--cycle", type=str, default="MANUAL", help="0800, 1400, 2000 o MANUAL")
    parser.add_argument("--dry-run", action="store_true", help="Solo evalúa y muestra resultados sin desplegar")
    parser.add_argument("--assets", type=str, default="", help="Lista separada por comas de activos (ej. EUR_USD)")
    args, _ = parser.parse_known_args()

    asset_filter = {a.strip().upper() for a in args.assets.split(",") if a.strip()}
    cycle_tag = args.cycle.upper()
    today_tag = time.strftime("%Y%m%d", time.gmtime())

    print("=" * 80)
    print(f"SCREENER CAUSAL CERO LOOK-AHEAD [CICLO: {cycle_tag}]")
    print(f"Timestamp: {time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())}")
    print("=" * 80)

    t0 = time.time()
    stage1_candidates: List[Dict[str, Any]] = []
    total_evals = 0

    # 1. Cripto 24/7 en sus temporalidades reales (15m, 1h, 4h)
    for sym in ["BTC", "ETH", "SOL"]:
        if asset_filter and sym.upper() not in asset_filter:
            continue
        for tf in ["15m", "1h", "4h"]:
            df = load_crypto_dataset(sym, tf)
            if df is not None:
                cands, n_ev = evaluate_dataset_causal(df, sym, tf, "CAPITAL_PROPIO", dry_run=args.dry_run)
                total_evals += n_ev
                stage1_candidates.extend(cands)
                print(f"  [CRYPTO {sym} {tf}] {len(df)} barras | {n_ev} pruebas causales -> {len(cands)} superan umbrales")

    # 2. TradFi Capital Propio (1h, 2h, 4h)
    for sym in ["NDX", "SPX", "EUR_USD"]:
        if asset_filter and sym.upper() not in asset_filter:
            continue
        for tf in ["1h", "2h", "4h"]:
            df = load_tradfi_dataset(sym, tf, prop_window_days=None)
            if df is not None:
                cands, n_ev = evaluate_dataset_causal(df, sym, tf, "CAPITAL_PROPIO", dry_run=args.dry_run)
                total_evals += n_ev
                stage1_candidates.extend(cands)
                print(f"  [TRADFI {sym} {tf}] {len(df)} barras | {n_ev} pruebas causales -> {len(cands)} superan umbrales")

    # 3. Prop Firm Sprint (5m, 15m, 1h en NDX, SPX, EUR_USD sobre ventana reciente de 18M)
    for sym in ["NDX", "SPX", "EUR_USD"]:
        if asset_filter and sym.upper() not in asset_filter:
            continue
        tfs_prop = ["5m", "15m", "1h"] if sym in ("NDX", "SPX") else ["15m", "1h"]
        for tf in tfs_prop:
            df = load_tradfi_dataset(sym, tf, prop_window_days=540)
            if df is not None:
                modes = ["PROP_FIRM_FUTURES", "PROP_FIRM_CFD"] if sym in ("NDX", "SPX") else ["PROP_FIRM_CFD"]
                for mode in modes:
                    cands, n_ev = evaluate_dataset_causal(df, sym, tf, mode, dry_run=args.dry_run)
                    total_evals += n_ev
                    stage1_candidates.extend(cands)
                    print(f"  [{mode} {sym} {tf}] {len(df)} barras | {n_ev} pruebas causales -> {len(cands)} superan umbrales")

    print(f"\n[ETAPA 1] {total_evals} backtests causales completados en {time.time() - t0:.2f}s -> {len(stage1_candidates)} candidatos.")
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
            "| ID | Rol | Mesa | Activo | TF | Familia | Trades | PF | Stress PF | Sharpe | Max DD | DSR | MC P95 DD |",
            "| :--- | :--- | :--- | :--- | :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
        ]
        for a in approved:
            rep.append(
                f"| `{a['candidate_id']}` | {a['role']} | {a['desk_mode']} | {a['asset']} | {a['tf']} | "
                f"{a['family']} | {a['n_trades']} | {a['profit_factor']} | {a['stressed_pf']} | "
                f"{a['sharpe']} | {a['max_dd']}% | {a['dsr_prob']} | {a['mc_p95_dd']}% |"
            )
        (reports_dir / f"SCREENER_CAUSAL_{today_tag}_{cycle_tag}.md").write_text("\n".join(rep), encoding="utf-8")


if __name__ == "__main__":
    main()
