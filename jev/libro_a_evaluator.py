import datetime
import json
import os
import re
import sqlite3
import time
from typing import Any, Dict, Optional, Tuple

import numpy as np
import pandas as pd
import requests

try:
    from numba import njit
except ImportError:
    def njit(*args, **kwargs):
        def decorator(func):
            return func
        return decorator

ASSET_TO_PARQUET = {
    "SPX": "SPX",
    "US500": "SPX",
    "ES": "SPX",
    "NDX": "NDX",
    "USTEC": "NDX",
    "NQ": "NDX",
    "EUR_USD": "EUR_USD",
    "EURUSD": "EUR_USD",
    "USD_JPY": "USD_JPY",
    "USDJPY": "USD_JPY",
}

ASSET_TO_MT5 = {
    "SPX": "US500",
    "US500": "US500",
    "ES": "US500",
    "NDX": "USTEC",
    "USTEC": "USTEC",
    "NQ": "USTEC",
    "EUR_USD": "EURUSD",
    "EURUSD": "EURUSD",
    "USD_JPY": "USDJPY",
    "USDJPY": "USDJPY",
    "DAX": "DE40",
    "DE40": "DE40",
}

CRYPTO_ASSETS = {"BTC", "ETH", "SOL"}


def _parse_md_sl_tp(strategy_id: str, lib_dir: str = "/root/AlgrokQuant/library/strategies"):
    path = os.path.join(lib_dir, f"{strategy_id}.md")
    if not os.path.exists(path):
        return None, None
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            txt = f.read()
        m = re.search(r"SL\s*=\s*([\d.]+)\s*\|\s*TP\s*=\s*([\d.]+)", txt)
        if m:
            return float(m.group(1)), float(m.group(2))
    except Exception:
        pass
    return None, None


def _parse_params_json(params_raw: str) -> Dict[str, Any]:
    if not params_raw:
        return {}
    if isinstance(params_raw, dict):
        return dict(params_raw)
    try:
        parsed = json.loads(params_raw)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def load_all_audited_strategies(
    vault_db: str = "/root/AlgrokQuant/data/strategy_vault.db",
    state_json: str = "/root/AlgrokQuant/data/paper_trades/prop_firm_forward_test_state.json",
    lib_dir: str = "/root/AlgrokQuant/library/strategies",
):
    """Loads audited strategies exclusively from strategy_vault.db (ACTIVE_STARTER & BENCH_RESERVE)."""
    strategies: Dict[str, Dict[str, Any]] = {}

    if os.path.exists(vault_db):
        conn = sqlite3.connect(vault_db)
        rows = conn.execute(
            "SELECT strategy_id, asset, timeframe, desk_mode, family, macro_anchor, "
            "regime_gate, symbolic_trigger, params, status "
            "FROM strategies WHERE status IN ('ACTIVE_STARTER', 'BENCH_RESERVE')"
        ).fetchall()
        conn.close()
        for r in rows:
            sid, asset, tf, desk, fam, macro, reg_gate, trig, params_str, status = r
            params_dict = _parse_params_json(params_str)
            sl_md, tp_md = _parse_md_sl_tp(sid, lib_dir)
            sl_val = params_dict.get("sl_atr_mult") if params_dict.get("sl_atr_mult") is not None else sl_md
            tp_val = params_dict.get("tp_atr_mult") if params_dict.get("tp_atr_mult") is not None else tp_md
            strategies[sid] = {
                "strategy_id": sid,
                "asset": str(asset).upper(),
                "timeframe": str(tf or "1h"),
                "desk_mode": str(desk or "CAPITAL_PROPIO"),
                "family": fam or macro or "",
                "macro_anchor": macro or fam or "",
                "regime_gate": reg_gate or "ANY",
                "symbolic_trigger": trig or "",
                "params_raw": params_str or "",
                "params": params_dict,
                "sl_mult": float(sl_val) if sl_val is not None else None,
                "tp_mult": float(tp_val) if tp_val is not None else None,
                "status": status or "BENCH_RESERVE",
            }

    return list(strategies.values())


ALL_SUPPORTED_TIMEFRAMES = ("5m", "15m", "30m", "1h", "2h", "3h", "4h", "12h", "1d")


def parse_timeframe_interval(timeframe_str: str) -> str:
    """Extrae la temporalidad exacta sin colisiones de subcadena (ej. 12h vs 2h, 1d vs 1h)."""
    tf_lower = str(timeframe_str or "1h").lower().strip()
    m = re.search(r"(?:^|[^0-9])(12h|30m|15m|5m|4h|3h|2h|1h|1d)(?:$|[^a-z])", tf_lower)
    if m:
        return m.group(1)
    return "1h"


class MarketDataCache:
    """Fetches and caches Hyperliquid L1 / Binance (solo Crypto) y MT5 Bridge + Parquet (solo TradFi)."""

    _HL_LOOKBACK_HOURS = {
        "1m": 12,
        "2m": 24,
        "3m": 36,
        "5m": 48,
        "15m": 96,
        "30m": 192,
        "1h": 360,
        "2h": 720,
        "3h": 1080,
        "4h": 1200,
        "12h": 3600,
        "1d": 4320,
    }

    def __init__(self, ttl_sec: float = 0.0):
        self._cache: Dict[Any, Tuple[float, pd.DataFrame]] = {}
        self.ttl_sec = float(ttl_sec)

    def _get_cached(self, key: Any, override_ttl: Optional[float] = None) -> Optional[pd.DataFrame]:
        if key not in self._cache:
            return None
        ts, df = self._cache[key]
        ttl = self.ttl_sec if override_ttl is None else override_ttl
        if ttl <= 0.0 or (time.time() - ts) < ttl:
            return df
        return None

    def _set_cached(self, key: Any, df: pd.DataFrame) -> None:
        self._cache[key] = (time.time(), df)

    def _fetch_hl_candles(self, coin: str, interval: str, use_testnet_feed: bool) -> pd.DataFrame:
        url = "https://api.hyperliquid-testnet.xyz/info" if use_testnet_feed else "https://api.hyperliquid.xyz/info"
        fetch_interval = "1m" if interval == "2m" else ("1h" if interval == "3h" else interval)
        lookback_hours = self._HL_LOOKBACK_HOURS.get(interval, 360)
        end_ms = int(time.time() * 1000)
        start_ms = end_ms - lookback_hours * 3600 * 1000
        try:
            resp = requests.post(
                url,
                json={
                    "type": "candleSnapshot",
                    "req": {
                        "coin": coin,
                        "interval": fetch_interval,
                        "startTime": start_ms,
                        "endTime": end_ms,
                    },
                },
                timeout=8,
            )
            if resp.status_code != 200:
                return pd.DataFrame()
            bars = resp.json() or []
            if not isinstance(bars, list) or len(bars) < 60:
                return pd.DataFrame()
            rows = [
                {
                    "t": int(b["t"]),
                    "Open": float(b["o"]),
                    "High": float(b["h"]),
                    "Low": float(b["l"]),
                    "Close": float(b["c"]),
                    "Volume": float(b["v"]),
                }
                for b in bars
            ]
            df = pd.DataFrame(rows)
            df.index = pd.to_datetime(df.pop("t"), unit="ms", utc=True)
            df = df.sort_index().dropna(subset=["Open", "High", "Low", "Close"])
            if interval == "2m":
                df = df.resample("2min").agg({"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}).dropna()
            elif interval == "3h":
                df = df.resample("3h").agg({"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}).dropna()
            return df
        except Exception:
            return pd.DataFrame()

    def _fetch_binance_candles(self, coin: str, interval: str) -> pd.DataFrame:
        """Segunda opción para Cripto únicamente (pares USDT en Binance); prohibido Yahoo/MT5 para Cripto."""
        fetch_interval = "1m" if interval == "2m" else ("1h" if interval == "3h" else interval)
        try:
            resp = requests.get(
                "https://api.binance.com/api/v3/klines",
                params={"symbol": f"{coin.upper()}USDT", "interval": fetch_interval, "limit": 500},
                timeout=8,
            )
            if resp.status_code != 200:
                return pd.DataFrame()
            bars = resp.json() or []
            if not isinstance(bars, list) or len(bars) < 60:
                return pd.DataFrame()
            df = pd.DataFrame(
                [
                    {
                        "t": int(b[0]),
                        "Open": float(b[1]),
                        "High": float(b[2]),
                        "Low": float(b[3]),
                        "Close": float(b[4]),
                        "Volume": float(b[5]),
                    }
                    for b in bars
                ]
            )
            df.index = pd.to_datetime(df.pop("t"), unit="ms", utc=True)
            df = df.sort_index().dropna(subset=["Open", "High", "Low", "Close"])
            if interval == "2m":
                df = df.resample("2min").agg({"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}).dropna()
            elif interval == "3h":
                df = df.resample("3h").agg({"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}).dropna()
            return df
        except Exception:
            return pd.DataFrame()

    def get_candles(
        self,
        asset: str,
        timeframe_str: str,
        use_testnet_feed: bool = False,
        ttl_override: Optional[float] = None,
    ) -> pd.DataFrame:
        asset_up = asset.upper()
        interval = parse_timeframe_interval(timeframe_str)

        if asset_up in CRYPTO_ASSETS:
            hl_key = ("HL", asset_up, interval, bool(use_testnet_feed))
            cached = self._get_cached(hl_key, ttl_override)
            if cached is not None:
                return cached
            df_hl = self._fetch_hl_candles(asset_up, interval, bool(use_testnet_feed))
            if len(df_hl) >= 60:
                self._set_cached(hl_key, df_hl)
                return df_hl
            df_bn = self._fetch_binance_candles(asset_up, interval)
            if len(df_bn) >= 60:
                self._set_cached(hl_key, df_bn)
                return df_bn
            return pd.DataFrame()  # Prohibido Yahoo Finance o MT5 para Cripto

        mt5_sym = ASSET_TO_MT5.get(asset_up, asset_up)
        pq_sym = ASSET_TO_PARQUET.get(asset_up, asset_up)
        fetch_tf = interval if interval in ("5m", "15m", "30m", "1d") else "1h"
        key = ("MT5_TRADFI", mt5_sym, fetch_tf)
        cached = self._get_cached(key, ttl_override)
        if cached is not None:
            return cached

        df = pd.DataFrame()
        # 1. Fuente primaria: IC Markets MT5 Bridge nativo (/rates)
        try:
            cnt = 1500 if fetch_tf in ("5m", "15m", "30m") else (500 if fetch_tf == "1d" else 2500)
            resp = requests.get(
                "http://127.0.0.1:8001/rates",
                params={"symbol": mt5_sym, "timeframe": fetch_tf, "count": cnt},
                timeout=12,
            )
            if resp.status_code == 200:
                payload = resp.json() or {}
                bars = payload.get("bars") or []
                if isinstance(bars, list) and len(bars) >= 60:
                    df_r = pd.DataFrame([
                        {
                            "t": int(b["t"]),
                            "Open": float(b["o"]),
                            "High": float(b["h"]),
                            "Low": float(b["l"]),
                            "Close": float(b["c"]),
                            "Volume": float(b.get("v", 0.0)),
                        }
                        for b in bars
                    ])
                    df_r.index = pd.to_datetime(df_r.pop("t"), unit="s", utc=True)
                    df = df_r.sort_index().dropna(subset=["Open", "High", "Low", "Close"])
        except Exception:
            df = pd.DataFrame()

        # 2. Respaldo institucional: Parquet local (MT5 / Hub 5m)
        if len(df) < 60:
            try:
                if fetch_tf in ("5m", "15m", "30m"):
                    hub_file = f"/root/traiding-hub/data/parquet/{pq_sym}/5m/year=2026/data.parquet"
                    if os.path.exists(hub_file):
                        df_p = pd.read_parquet(hub_file)
                        if "timestamp" in df_p.columns:
                            ts_col = pd.to_numeric(df_p["timestamp"], errors="coerce")
                            unit = "ns" if ts_col.max() > 1e16 else "ms"
                            df_p.index = pd.to_datetime(ts_col, unit=unit, utc=True)
                        df_p = df_p.rename(columns={
                            "open": "Open", "high": "High", "low": "Low", "close": "Close", "volume": "Volume"
                        })
                        cols = [c for c in ("Open", "High", "Low", "Close", "Volume") if c in df_p.columns]
                        df_p = df_p[cols].sort_index().dropna(subset=["Open", "High", "Low", "Close"])
                        if "Volume" not in df_p.columns:
                            df_p["Volume"] = 0.0
                        if fetch_tf in ("15m", "30m"):
                            rule = "15min" if fetch_tf == "15m" else "30min"
                            df_p = df_p.resample(rule).agg({
                                "Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"
                            }).dropna()
                        df = df_p.tail(1500)
                else:
                    tf_tag = "1D" if fetch_tf == "1d" else "1h"
                    pq_file = f"/root/AlgrokQuant/data/parquet_cache/{pq_sym}_{tf_tag}_2016_2026.parquet"
                    if os.path.exists(pq_file):
                        df_p = pd.read_parquet(pq_file).tail(2500)
                        df_p = df_p.rename(columns={
                            "open": "Open", "high": "High", "low": "Low", "close": "Close", "volume": "Volume"
                        })
                        if not isinstance(df_p.index, pd.DatetimeIndex):
                            df_p.index = pd.to_datetime(df_p.index, utc=True)
                        elif df_p.index.tzinfo is None:
                            df_p.index = df_p.index.tz_localize("UTC")
                        else:
                            df_p.index = df_p.index.tz_convert("UTC")
                        if "Volume" not in df_p.columns:
                            df_p["Volume"] = 0.0
                        df = df_p[["Open", "High", "Low", "Close", "Volume"]].sort_index().dropna(subset=["Open", "High", "Low", "Close"])
            except Exception:
                df = pd.DataFrame()

        self._set_cached(key, df)
        return df


def _atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    h, l, c = df["High"], df["Low"], df["Close"]
    tr = pd.concat([h - l, (h - c.shift(1)).abs(), (l - c.shift(1)).abs()], axis=1).max(axis=1)
    return tr.rolling(n).mean()


def _rsi(close: pd.Series, n: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(n).mean()
    loss = (-delta.clip(upper=0)).rolling(n).mean()
    rs = gain / loss.replace(0, np.nan)
    return 100.0 - (100.0 / (1.0 + rs))


def _adx(df: pd.DataFrame, n: int = 14) -> pd.Series:
    h, l, c = df["High"], df["Low"], df["Close"]
    up = h.diff()
    dn = -l.diff()
    plus_dm = np.where((up > dn) & (up > 0), up, 0.0)
    minus_dm = np.where((dn > up) & (dn > 0), dn, 0.0)
    tr = pd.concat([h - l, (h - c.shift(1)).abs(), (l - c.shift(1)).abs()], axis=1).max(axis=1)
    atr = tr.rolling(n).mean().replace(0, np.nan)
    pdi = 100.0 * pd.Series(plus_dm, index=df.index).rolling(n).mean() / atr
    mdi = 100.0 * pd.Series(minus_dm, index=df.index).rolling(n).mean() / atr
    dx = 100.0 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    return dx.rolling(n).mean()


@njit(fastmath=True)
def _shannon_entropy_nb(arr: np.ndarray, window: int = 48, bins: int = 10) -> np.ndarray:
    n = len(arr)
    out = np.full(n, np.nan, dtype=np.float64)
    max_ent = np.log2(float(bins))
    hist = np.zeros(bins, dtype=np.int32)
    for i in range(window, n):
        mn = 1e30
        mx = -1e30
        cnt = 0
        for j in range(i - window + 1, i + 1):
            v = arr[j]
            if not np.isnan(v):
                cnt += 1
                if v < mn:
                    mn = v
                if v > mx:
                    mx = v
        if cnt < 10:
            continue
        rng = mx - mn
        if rng < 1e-12:
            out[i] = 0.0
            continue
        for b in range(bins):
            hist[b] = 0
        scale = float(bins) / rng
        for j in range(i - window + 1, i + 1):
            v = arr[j]
            if not np.isnan(v):
                idx = int((v - mn) * scale)
                if idx >= bins:
                    idx = bins - 1
                elif idx < 0:
                    idx = 0
                hist[idx] += 1
        ent = 0.0
        for b in range(bins):
            if hist[b] > 0:
                p = float(hist[b]) / float(cnt)
                ent -= p * np.log2(p)
        out[i] = ent / max_ent
    return out


def _shannon_entropy(close: pd.Series, window: int = 48, bins: int = 10) -> pd.Series:
    log_rets = np.log(close / close.shift(1)).values.astype(np.float64)
    return pd.Series(_shannon_entropy_nb(log_rets, window=window, bins=bins), index=close.index)


@njit(fastmath=True)
def _supertrend_nb(h: np.ndarray, l: np.ndarray, c: np.ndarray, atr: np.ndarray, multiplier: float) -> Tuple[np.ndarray, np.ndarray]:
    n = len(c)
    st = np.empty(n, dtype=np.float64)
    direction = np.ones(n, dtype=np.int32)
    final_up = np.empty(n, dtype=np.float64)
    final_dn = np.empty(n, dtype=np.float64)
    hl2_0 = 0.5 * (h[0] + l[0])
    final_up[0] = hl2_0 + multiplier * atr[0]
    final_dn[0] = hl2_0 - multiplier * atr[0]
    st[0] = final_dn[0]
    for i in range(1, n):
        hl2 = 0.5 * (h[i] + l[i])
        basic_up = hl2 + multiplier * atr[i]
        basic_dn = hl2 - multiplier * atr[i]
        final_up[i] = basic_up if (basic_up < final_up[i - 1] or c[i - 1] > final_up[i - 1]) else final_up[i - 1]
        final_dn[i] = basic_dn if (basic_dn > final_dn[i - 1] or c[i - 1] < final_dn[i - 1]) else final_dn[i - 1]
        prev_dir = direction[i - 1]
        if prev_dir == -1 and c[i] > final_up[i - 1]:
            direction[i] = 1
        elif prev_dir == 1 and c[i] < final_dn[i - 1]:
            direction[i] = -1
        else:
            direction[i] = prev_dir
        st[i] = final_dn[i] if direction[i] == 1 else final_up[i]
    return st, direction


def _supertrend(df: pd.DataFrame, period: int = 10, multiplier: float = 3.0) -> Tuple[pd.Series, pd.Series]:
    h = np.ascontiguousarray(df["High"].values, dtype=np.float64)
    l = np.ascontiguousarray(df["Low"].values, dtype=np.float64)
    c = np.ascontiguousarray(df["Close"].values, dtype=np.float64)
    atr = np.ascontiguousarray(_atr(df, period).bfill().values, dtype=np.float64)
    st, direction = _supertrend_nb(h, l, c, atr, float(multiplier))
    return pd.Series(st, index=df.index), pd.Series(direction, index=df.index)


def compute_causal_signals(
    df: pd.DataFrame,
    family: str,
    params: Optional[Dict[str, Any]] = None,
    sid: str = "",
    trig: str = "",
    allow_short: bool = True,
    precomp: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Motor unificado 100% causal (cero look-ahead) compartido entre backtest y ejecución en vivo.
    Calcula las máscaras booleanas (buy, sell, exit_long, exit_short) y los multiplicadores SL/TP.
    """
    p = params or {}
    pc = precomp if precomp is not None else {}
    close = df["Close"]
    high = df["High"]
    low = df["Low"]
    if "_vol" not in pc:
        pc["_vol"] = df["Volume"].replace(0, 1.0) if "Volume" in df.columns else pd.Series(1.0, index=df.index)
    vol = pc["_vol"]

    def get_atr(period: int = 14) -> pd.Series:
        k = ("atr", int(period))
        if k not in pc:
            pc[k] = _atr(df, int(period))
        return pc[k]

    atr_n = int(p.get("atr_period") or 14)
    atr_s = get_atr(atr_n)

    def get_ema(span: int) -> pd.Series:
        k = ("ema", int(span))
        if k not in pc:
            pc[k] = close.ewm(span=int(span), adjust=False).mean()
        return pc[k]

    def get_sma(n: int) -> pd.Series:
        k = ("sma", int(n))
        if k not in pc:
            pc[k] = close.rolling(int(n)).mean()
        return pc[k]

    def get_std(n: int) -> pd.Series:
        k = ("std", int(n))
        if k not in pc:
            pc[k] = close.rolling(int(n)).std()
        return pc[k]

    adx_n = int(p.get("adx_period") or 14)
    rsi_n = int(p.get("rsi_period") or 14)

    def get_adx14() -> pd.Series:
        k = ("adx", adx_n)
        if k not in pc:
            pc[k] = _adx(df, adx_n).fillna(0.0)
        return pc[k]

    def get_rsi14() -> pd.Series:
        k = ("rsi", rsi_n)
        if k not in pc:
            pc[k] = _rsi(close, rsi_n).fillna(50.0)
        return pc[k]

    def get_vol_sma20() -> pd.Series:
        if "_vol_sma20" not in pc:
            pc["_vol_sma20"] = vol.rolling(20).mean()
        return pc["_vol_sma20"]

    def get_entropy48() -> pd.Series:
        if "_ent48" not in pc:
            pc["_ent48"] = _shannon_entropy(close, 48, 10).fillna(1.0)
        return pc["_ent48"]

    sl_mult = float(p.get("sl_atr_mult") or 2.0)
    tp_mult = float(p.get("tp_atr_mult") or 3.0)
    if sl_mult > 6.0:
        sl_mult = 2.0
    if tp_mult > 12.0:
        tp_mult = 3.5

    fam_u = str(family or "").upper()
    long_only = bool(p.get("long_only", False)) or (not allow_short)

    false_s = pd.Series(False, index=df.index)
    buy_s = false_s.copy()
    sell_s = false_s.copy()
    exit_l_s = false_s.copy()
    exit_s_s = false_s.copy()
    reason_buy = fam_u or "SIGNAL"
    reason_sell = fam_u or "SIGNAL"
    reason_exit = "Signal Exit"
    mapped = True

    # 1. TREND_MOMENTUM_HYBRID
    if "TREND_MOMENTUM_HYBRID" in fam_u:
        fast_n = int(p.get("fast_period") or 20)
        slow_n = int(p.get("slow_period") or 50)
        adx_min = float(p.get("adx_min") or 22.0)
        rsi_low = float(p.get("rsi_low") or 45.0)
        rsi_high = float(p.get("rsi_high") or 68.0)

        ema_f = get_ema(fast_n)
        ema_s = get_ema(slow_n)
        adx14 = get_adx14()
        rsi14 = get_rsi14()

        buy_s = (
            (ema_f > ema_s)
            & (adx14 >= adx_min)
            & (close.shift(1) <= ema_f.shift(1))
            & (close > ema_f)
            & (rsi14 >= rsi_low)
            & (rsi14 <= rsi_high)
        )
        if not long_only:
            sell_s = (
                (ema_f < ema_s)
                & (adx14 >= adx_min)
                & (close.shift(1) >= ema_f.shift(1))
                & (close < ema_f)
                & (rsi14 >= (100.0 - rsi_high))
                & (rsi14 <= (100.0 - rsi_low))
            )
        exit_l_s = close < ema_s
        exit_s_s = close > ema_s
        reason_buy = f"TrendMomentumHybrid: EMA({fast_n}>{slow_n}) & ADX>={adx_min} & RSI[{rsi_low}-{rsi_high}]"
        reason_sell = f"TrendMomentumHybrid: EMA({fast_n}<{slow_n}) & ADX>={adx_min}"
        reason_exit = f"Lost EMA({slow_n})"

    # 2. DONCHIAN_ADX_BREAKOUT / VOLATILITY_BREAKOUT_LONG
    elif "DONCHIAN" in fam_u or "VOLATILITY_BREAKOUT" in fam_u or sid == "RES-CRYPTO-ETH-001":
        dc_n = int(p.get("donchian_period") or p.get("fast_period") or 20)
        dc_exit_n = int(p.get("donchian_exit_period") or max(10, dc_n // 2))
        ema_n = int(p.get("ema_trend") or p.get("slow_period") or 50)
        adx_min = float(p.get("adx_min") or 20.0)
        vol_mult = float(p.get("vol_mult") if p.get("vol_mult") is not None else 1.15)
        entropy_max = float(p.get("entropy_max") if p.get("entropy_max") is not None else 1.0)

        if ("dc_h", dc_n) not in pc:
            pc[("dc_h", dc_n)] = high.rolling(dc_n).max().shift(1)
            pc[("dc_l", dc_n)] = low.rolling(dc_n).min().shift(1)
        if ("dc_ex_l", dc_exit_n) not in pc:
            pc[("dc_ex_l", dc_exit_n)] = low.rolling(dc_exit_n).min().shift(1)
            pc[("dc_ex_s", dc_exit_n)] = high.rolling(dc_exit_n).max().shift(1)
        dc_high = pc[("dc_h", dc_n)]
        dc_low = pc[("dc_l", dc_n)]
        dc_exit_l = pc[("dc_ex_l", dc_exit_n)]
        dc_exit_s = pc[("dc_ex_s", dc_exit_n)]
        ema_t = get_ema(ema_n)
        adx14 = get_adx14()
        vol_sma20 = get_vol_sma20()
        has_real_vol = bool(vol.std() > 1e-6 and not (vol <= 1.0).all())
        vol_ok = (vol > vol_mult * vol_sma20) if (vol_mult > 0 and has_real_vol) else pd.Series(True, index=df.index)
        if entropy_max < 0.99:
            h_norm = get_entropy48()
            ent_ok = h_norm <= entropy_max
        else:
            ent_ok = pd.Series(True, index=df.index)

        buy_s = (close > dc_high) & (close > ema_t) & (adx14 >= adx_min) & vol_ok & ent_ok
        if not long_only and "VOLATILITY_BREAKOUT_LONG" not in fam_u:
            sell_s = (close < dc_low) & (close < ema_t) & (adx14 >= adx_min) & vol_ok & ent_ok
        exit_l_s = (close < dc_exit_l) | (close < ema_t)
        exit_s_s = (close > dc_exit_s) | (close > ema_t)
        reason_buy = f"Donchian({dc_n}) Breakout & EMA({ema_n}) & ADX>={adx_min} & Vol>{vol_mult}x"
        reason_sell = f"Donchian({dc_n}) Breakdown & EMA({ema_n}) & ADX>={adx_min}"
        reason_exit = f"Lost Donchian({dc_exit_n}) or EMA({ema_n})"

    # 3. VWAP_TREND_VOLUME
    elif "VWAP" in fam_u or sid in ("RES-NDX-008-REV", "RES-FUT-ES-001"):
        vwap_n = int(p.get("vwap_period") or p.get("fast_period") or 20)
        ema_n = int(p.get("ema_trend") or p.get("slow_period") or 50)
        adx_min = float(p.get("adx_min") or 20.0)
        vol_mult = float(p.get("vol_mult") if p.get("vol_mult") is not None else 1.0)

        if ("vwap", vwap_n) not in pc:
            pc[("vwap", vwap_n)] = (close * vol).rolling(vwap_n).sum() / vol.rolling(vwap_n).sum().replace(0, np.nan)
        vwap = pc[("vwap", vwap_n)]
        ema_t = get_ema(ema_n)
        adx14 = get_adx14()
        vol_sma20 = get_vol_sma20()
        has_real_vol = bool(vol.std() > 1e-6 and not (vol <= 1.0).all())
        vol_ok = (vol >= vol_mult * vol_sma20) if (vol_mult > 0 and has_real_vol) else pd.Series(True, index=df.index)

        buy_s = (close.shift(1) <= vwap.shift(1)) & (close > vwap) & (close > ema_t) & (adx14 >= adx_min) & vol_ok
        if not long_only:
            sell_s = (close.shift(1) >= vwap.shift(1)) & (close < vwap) & (close < ema_t) & (adx14 >= adx_min) & vol_ok
        exit_l_s = close < (vwap - 0.5 * atr_s)
        exit_s_s = close > (vwap + 0.5 * atr_s)
        reason_buy = f"VWAP({vwap_n}) Bull Cross & EMA({ema_n}) & ADX>={adx_min}"
        reason_sell = f"VWAP({vwap_n}) Bear Cross & EMA({ema_n}) & ADX>={adx_min}"
        reason_exit = f"Lost VWAP({vwap_n})"

    # 4. EMA_BB_PULLBACK (incl. QUANT_ALPHA con EMA(fast/slow) · BB stdσ)
    elif "EMA_BB_PULLBACK" in fam_u or re.search(r"EMA\((\d+)/(\d+)\).*BB\s*([\d.]+)", str(trig or "")):
        m_hybrid = re.search(r"EMA\((\d+)/(\d+)\).*BB\s*([\d.]+)", str(trig or ""))
        fast_n = int(p.get("fast_period") or (m_hybrid.group(1) if m_hybrid else 12))
        slow_n = int(p.get("slow_period") or (m_hybrid.group(2) if m_hybrid else 36))
        bb_std = float(p.get("std_dev") or (m_hybrid.group(3) if m_hybrid else 2.0))
        adx_min = float(p.get("adx_min") or 0.0)

        ema_f = get_ema(fast_n)
        ema_s = get_ema(slow_n)
        sma20 = get_sma(20)
        std20 = get_std(20)
        upper_bb = sma20 + bb_std * std20
        lower_bb = sma20 - bb_std * std20
        adx14 = get_adx14()
        adx_ok = (adx14 >= adx_min) if adx_min > 0 else pd.Series(True, index=df.index)

        buy_s = (ema_f > ema_s) & adx_ok & ((close <= lower_bb) | ((close.shift(1) <= lower_bb.shift(1)) & (close > close.shift(1))))
        if not long_only:
            sell_s = (ema_f < ema_s) & adx_ok & ((close >= upper_bb) | ((close.shift(1) >= upper_bb.shift(1)) & (close < close.shift(1))))
        exit_l_s = close < ema_s
        exit_s_s = close > ema_s
        reason_buy = f"EMA({fast_n}>{slow_n}) & LowerBB({bb_std}s)"
        reason_sell = f"EMA({fast_n}<{slow_n}) & UpperBB({bb_std}s)"
        reason_exit = f"Lost EMA({slow_n})"

    # 5. SUPERTREND_ADX_FOLLOW
    elif "SUPERTREND" in fam_u:
        st_p = int(p.get("st_period") or p.get("fast_period") or 10)
        st_m = float(p.get("st_mult") or p.get("std_dev") or 3.0)
        adx_min = float(p.get("adx_min") or 20.0)
        if ("st", st_p, st_m) not in pc:
            pc[("st", st_p, st_m)] = _supertrend(df, period=st_p, multiplier=st_m)
        _, st_dir = pc[("st", st_p, st_m)]
        adx14 = get_adx14()
        buy_s = (st_dir.shift(1) == -1) & (st_dir == 1) & (adx14 >= adx_min)
        if not long_only:
            sell_s = (st_dir.shift(1) == 1) & (st_dir == -1) & (adx14 >= adx_min)
        exit_l_s = st_dir == -1
        exit_s_s = st_dir == 1
        reason_buy = f"Supertrend({st_p},{st_m}) Bull Flip & ADX>={adx_min}"
        reason_sell = f"Supertrend({st_p},{st_m}) Bear Flip & ADX>={adx_min}"
        reason_exit = f"Supertrend({st_p},{st_m}) Flip"

    # 5b. SESSION_ORB_BREAKOUT (Opening Range / Session Impulse Breakout 100% causal)
    elif "SESSION_ORB" in fam_u or "ORB_BREAKOUT" in fam_u:
        orb_n = int(p.get("orb_bars") or p.get("fast_period") or 12)
        ema_n = int(p.get("ema_trend") or p.get("slow_period") or 55)
        adx_min = float(p.get("adx_min") or 18.0)
        if ("orb_h", orb_n) not in pc:
            pc[("orb_h", orb_n)] = high.rolling(orb_n).max().shift(1)
            pc[("orb_l", orb_n)] = low.rolling(orb_n).min().shift(1)
        orb_h = pc[("orb_h", orb_n)]
        orb_l = pc[("orb_l", orb_n)]
        ema_t = get_ema(ema_n)
        adx_s = get_adx14()
        buy_s = (close > orb_h) & (close > ema_t) & (adx_s >= adx_min)
        if not long_only:
            sell_s = (close < orb_l) & (close < ema_t) & (adx_s >= adx_min)
        exit_l_s = close < ema_t
        exit_s_s = close > ema_t
        reason_buy = f"SessionORB({orb_n}) Bull & EMA({ema_n}) & ADX({adx_n})>={adx_min}"
        reason_sell = f"SessionORB({orb_n}) Bear & EMA({ema_n}) & ADX({adx_n})>={adx_min}"
        reason_exit = f"Lost EMA({ema_n})"

    # 5c. ZSCORE_VWAP_REVERSION (Reversión estadística por Z-Score causal)
    elif "ZSCORE" in fam_u:
        z_n = int(p.get("z_period") or p.get("bb_period") or 20)
        z_th = float(p.get("z_thresh") or p.get("std_dev") or 2.0)
        rsi_low = float(p.get("rsi_low") or 35.0)
        rsi_high = float(p.get("rsi_high") or 65.0)
        ema_n = int(p.get("ema_trend") or 89)
        sma_z = get_sma(z_n)
        std_z = get_std(z_n).replace(0, np.nan)
        z_score = (close - sma_z) / std_z
        rsi_s = get_rsi14()
        ema_t = get_ema(ema_n)
        buy_s = (z_score <= -z_th) & (rsi_s <= rsi_low) & (close > ema_t)
        if not long_only:
            sell_s = (z_score >= z_th) & (rsi_s >= rsi_high) & (close < ema_t)
        exit_l_s = z_score >= 0.0
        exit_s_s = z_score <= 0.0
        reason_buy = f"ZScore({z_n})<=-{z_th} & RSI({rsi_n})<={rsi_low} & >EMA({ema_n})"
        reason_sell = f"ZScore({z_n})>={z_th} & RSI({rsi_n})>={rsi_high} & <EMA({ema_n})"
        reason_exit = f"ZScore({z_n}) Mean Reversion"

    # 5d. LIQUIDITY_SWEEP_REVERSAL (Barrido de liquidez + rechazo en cierre de vela)
    elif "LIQUIDITY_SWEEP" in fam_u:
        sw_n = int(p.get("sweep_bars") or p.get("fast_period") or 20)
        ema_n = int(p.get("ema_trend") or 89)
        rsi_low = float(p.get("rsi_low") or 40.0)
        rsi_high = float(p.get("rsi_high") or 60.0)
        if ("sw_l", sw_n) not in pc:
            pc[("sw_l", sw_n)] = low.rolling(sw_n).min().shift(1)
            pc[("sw_h", sw_n)] = high.rolling(sw_n).max().shift(1)
        prev_l = pc[("sw_l", sw_n)]
        prev_h = pc[("sw_h", sw_n)]
        ema_t = get_ema(ema_n)
        rsi_s = get_rsi14()
        o_bar = df["Open"]
        buy_s = (low < prev_l) & (close > prev_l) & (close > o_bar) & (rsi_s <= rsi_low) & (close > ema_t)
        if not long_only:
            sell_s = (high > prev_h) & (close < prev_h) & (close < o_bar) & (rsi_s >= rsi_high) & (close < ema_t)
        exit_l_s = close < prev_l
        exit_s_s = close > prev_h
        reason_buy = f"LiquiditySweep({sw_n}) Bull Rejection & EMA({ema_n})"
        reason_sell = f"LiquiditySweep({sw_n}) Bear Rejection & EMA({ema_n})"
        reason_exit = f"Sweep({sw_n}) Invalidation"

    # 6. BOLLINGER_RSI_REVERSION & Legacy Bollinger Dip / Session Mean Reversion
    elif (
        "BOLLINGER_RSI" in fam_u
        or "BOLLINGER DIP" in fam_u
        or "SESSION MEAN REVERSION" in fam_u
        or sid in ("CAP-SPX-006", "CAP-NDX-005", "PROP-FX-EUR-001")
    ):
        if sid in ("CAP-SPX-006", "CAP-NDX-005") or "BOLLINGER DIP" in fam_u:
            ema200 = get_ema(200)
            sma20 = get_sma(20)
            std20 = get_std(20)
            lower_bb = sma20 - 1.2 * std20
            buy_s = (close < lower_bb) & (close > ema200)
            exit_l_s = close > sma20
            sl_mult, tp_mult = 1.5, 2.5
            reason_buy = "Close < LowerBB(20,1.2) & > EMA200"
            reason_exit = "Close > MiddleBB(20)"
        elif sid == "PROP-FX-EUR-001" or "SESSION MEAN REVERSION" in fam_u:
            hrs = df.index.hour
            sma24 = get_sma(24)
            std24 = get_std(24)
            lower_bb = sma24 - 2.0 * std24
            rsi14 = get_rsi14()
            buy_s = (hrs >= 7) & (hrs <= 17) & (close < lower_bb) & (rsi14 < 35.0)
            exit_l_s = close > sma24
            sl_mult, tp_mult = 1.5, 2.0
            reason_buy = "Session(7-17) & LowerBB(24,2.0) & RSI<35"
            reason_exit = "Mean Reversion MiddleBB(24)"
        else:
            bb_n = int(p.get("bb_period") or p.get("fast_period") or 20)
            bb_std = float(p.get("std_dev") or 2.0)
            rsi_low = float(p.get("rsi_low") or 35.0)
            rsi_high = float(p.get("rsi_high") or 65.0)
            if "ema_trend" in p:
                ema_n = int(p["ema_trend"] or 0)
            elif "slow_period" in p:
                ema_n = int(p["slow_period"] or 0)
            else:
                ema_n = 100
            adx_max = float(p.get("adx_max") or 0.0)
            session_only = bool(p.get("session_only", False))

            sma = get_sma(bb_n)
            std = get_std(bb_n)
            lower_bb = sma - bb_std * std
            upper_bb = sma + bb_std * std
            rsi14 = get_rsi14()

            buy_s = (close < lower_bb) & (rsi14 < rsi_low)
            if not long_only:
                sell_s = (close > upper_bb) & (rsi14 > rsi_high)

            if ema_n > 0:
                ema_t = get_ema(ema_n)
                buy_s = buy_s & (close > ema_t)
                if not long_only:
                    sell_s = sell_s & (close < ema_t)

            if adx_max > 0.0:
                adx_ok = get_adx14() < adx_max
                buy_s = buy_s & adx_ok
                if not long_only:
                    sell_s = sell_s & adx_ok

            if session_only and isinstance(df.index, pd.DatetimeIndex):
                hrs = df.index.hour
                sess_ok = (hrs >= 7) & (hrs <= 17)
                buy_s = buy_s & sess_ok
                if not long_only:
                    sell_s = sell_s & sess_ok

            exit_l_s = close > sma
            exit_s_s = close < sma
            extra_tags = []
            if adx_max > 0.0:
                extra_tags.append(f"ADX<{adx_max}")
            if session_only:
                extra_tags.append("Sess(7-17)")
            extra_suffix = (" & " + " & ".join(extra_tags)) if extra_tags else ""
            if ema_n > 0:
                reason_buy = f"BB({bb_n},{bb_std}) & RSI<{rsi_low} & >EMA({ema_n}){extra_suffix}"
                reason_sell = f"UpperBB({bb_n},{bb_std}) & RSI>{rsi_high} & <EMA({ema_n}){extra_suffix}"
            else:
                reason_buy = f"BB({bb_n},{bb_std}) & RSI<{rsi_low} & NoEMA{extra_suffix}"
                reason_sell = f"UpperBB({bb_n},{bb_std}) & RSI>{rsi_high} & NoEMA{extra_suffix}"
            reason_exit = f"Mean Reversion SMA({bb_n})"

    # 7. Legacy Opening Range (CAP-NDX-008/009/010)
    elif "OPENING RANGE" in fam_u or sid in ("CAP-NDX-008", "CAP-NDX-009", "CAP-NDX-010"):
        hrs = df.index.hour
        o_bar = df["Open"]
        rng = (high - low).clip(lower=1e-6)
        body_ratio = (close - o_bar).abs() / rng
        ema200 = close.ewm(span=200, adjust=False).mean()
        in_open = (hrs == 14) | (hrs == 15)
        if sid == "CAP-NDX-008":
            buy_s = in_open & (close > o_bar)
            sl_mult, tp_mult = 1.5, 3.0
            reason_buy = "15h Opening Bullish (1:2)"
        elif sid == "CAP-NDX-009":
            buy_s = in_open & (body_ratio >= 0.50) & (close > o_bar) & (close > ema200)
            sell_s = in_open & (body_ratio >= 0.50) & (close < o_bar) & (close < ema200)
            sl_mult, tp_mult = 1.5, 3.0
            reason_buy = "Arquetipo 1: Body>=50% & >EMA200"
            reason_sell = "Arquetipo 1: Body>=50% & <EMA200"
        else:
            buy_s = in_open & (rng >= 1.2 * atr_s) & (close > o_bar)
            sell_s = in_open & (rng >= 1.2 * atr_s) & (close < o_bar)
            sl_mult, tp_mult = 1.5, 2.5
            reason_buy = "Arquetipo 2: Range>=1.2ATR Bull"
            reason_sell = "Arquetipo 2: Range>=1.2ATR Bear"
        exit_l_s = hrs >= 20
        exit_s_s = hrs >= 20
        reason_exit = "EOD Flat Rule (21:00/22:00 CET)"

    # 8. Keltner Exhaustion (RES-SPX-007-REV)
    elif "KELTNER" in fam_u or sid == "RES-SPX-007-REV":
        ema20 = close.ewm(span=20, adjust=False).mean()
        lower_kc = ema20 - 1.5 * atr_s
        rsi14 = _rsi(close, 14)
        buy_s = (close < lower_kc) & (rsi14 < 30.0)
        exit_l_s = close > ema20
        sl_mult, tp_mult = 1.5, 2.5
        reason_buy = "Close < LowerKC(20,1.5) & RSI<30"
        reason_exit = "Mean Reversion EMA20"

    # 9. London Breakout (RES-EUR-002-LON)
    elif "LONDON BREAKOUT" in fam_u or sid == "RES-EUR-002-LON":
        hrs = df.index.hour
        prev_max = high.rolling(4).max().shift(1)
        buy_s = (hrs == 8) & (high > prev_max)
        sl_mult, tp_mult = 1.5, 2.5
        reason_buy = "London 08:00 Breakout"

    # 10. FX_ASIAN_RANGE_BREAKOUT (Ruptura causal del rango asiático 00-06 UTC al abrir Londres)
    elif "FX_ASIAN_RANGE_BREAKOUT" in fam_u:
        if isinstance(df.index, pd.DatetimeIndex):
            if "_fx_asia" not in pc:
                day_k = df.index.normalize()
                hrs_a = df.index.hour
                asia_h = high.where(hrs_a < 7).groupby(day_k).cummax().groupby(day_k).ffill()
                asia_l = low.where(hrs_a < 7).groupby(day_k).cummin().groupby(day_k).ffill()
                pc["_fx_asia"] = (hrs_a, asia_h, asia_l)
            hrs_a, asia_h, asia_l = pc["_fx_asia"]
            entry_end = int(p.get("entry_end_hour") or 10)
            rng_atr_max = float(p.get("range_atr_max") or 4.0)
            buf_atr = float(p.get("buf_atr") or 0.0)
            exit_hr = int(p.get("exit_hour") or 18)

            asia_rng = asia_h - asia_l
            valid_asia = asia_h.notna() & asia_l.notna() & (asia_rng > 0.0) & (asia_rng <= rng_atr_max * atr_s)
            in_lon = (hrs_a >= 7) & (hrs_a <= entry_end)
            buf = buf_atr * atr_s

            buy_s = in_lon & valid_asia & (close > asia_h + buf) & (close.shift(1) <= asia_h + buf)
            if not long_only:
                sell_s = in_lon & valid_asia & (close < asia_l - buf) & (close.shift(1) >= asia_l - buf)
            exit_l_s = hrs_a >= exit_hr
            exit_s_s = hrs_a >= exit_hr
            reason_buy = f"FX AsianBreak(07-{entry_end:02d}h · Rng<={rng_atr_max}ATR)"
            reason_sell = f"FX AsianBreakShort(07-{entry_end:02d}h · Rng<={rng_atr_max}ATR)"
            reason_exit = f"FX Session Exit {exit_hr:02d}h"

    # 11. FX_LONDON_SWEEP_REVERSAL (Fakeout / barrido de liquidez del rango asiático)
    elif "FX_LONDON_SWEEP_REVERSAL" in fam_u:
        if isinstance(df.index, pd.DatetimeIndex):
            if "_fx_asia" not in pc:
                day_k = df.index.normalize()
                hrs_a = df.index.hour
                asia_h = high.where(hrs_a < 7).groupby(day_k).cummax().groupby(day_k).ffill()
                asia_l = low.where(hrs_a < 7).groupby(day_k).cummin().groupby(day_k).ffill()
                pc["_fx_asia"] = (hrs_a, asia_h, asia_l)
            hrs_a, asia_h, asia_l = pc["_fx_asia"]
            entry_end = int(p.get("entry_end_hour") or 11)
            min_wick = float(p.get("min_wick_ratio") or 0.25)
            exit_hr = int(p.get("exit_hour") or 17)

            o_bar = df["Open"]
            bar_rng = (high - low).clip(lower=1e-9)
            asia_mid = 0.5 * (asia_h + asia_l)
            valid_asia = asia_h.notna() & asia_l.notna() & ((asia_h - asia_l) > 0.0)
            in_lon = (hrs_a >= 7) & (hrs_a <= entry_end)

            low_wick = (np.minimum(o_bar, close) - low) / bar_rng
            up_wick = (high - np.maximum(o_bar, close)) / bar_rng
            buy_s = in_lon & valid_asia & (low < asia_l) & (close > asia_l) & (close > o_bar) & (low_wick >= min_wick)
            if not long_only:
                sell_s = in_lon & valid_asia & (high > asia_h) & (close < asia_h) & (close < o_bar) & (up_wick >= min_wick)
            exit_l_s = (close >= asia_mid) | (hrs_a >= exit_hr)
            exit_s_s = (close <= asia_mid) | (hrs_a >= exit_hr)
            reason_buy = f"FX LondonSweepBull(07-{entry_end:02d}h · Wick>={min_wick:.0%})"
            reason_sell = f"FX LondonSweepBear(07-{entry_end:02d}h · Wick>={min_wick:.0%})"
            reason_exit = f"FX AsiaMid / Session {exit_hr:02d}h"

    # 12. FX_OVERLAP_PULLBACK (Pullback tendencial en solape Londres-NY 12-16 UTC)
    elif "FX_OVERLAP_PULLBACK" in fam_u:
        if isinstance(df.index, pd.DatetimeIndex):
            hrs_o = df.index.hour
            fast_n = int(p.get("fast_period") or 12)
            slow_n = int(p.get("slow_period") or 36)
            adx_min = float(p.get("adx_min") or 18.0)
            exit_hr = int(p.get("exit_hour") or 20)

            ema_f = get_ema(fast_n)
            ema_s = get_ema(slow_n)
            adx14 = get_adx14()
            o_bar = df["Open"]
            in_ov = (hrs_o >= 12) & (hrs_o <= 16)

            buy_s = in_ov & (ema_f > ema_s) & (adx14 >= adx_min) & (low <= ema_f) & (close > ema_f) & (close > o_bar)
            if not long_only:
                sell_s = in_ov & (ema_f < ema_s) & (adx14 >= adx_min) & (high >= ema_f) & (close < ema_f) & (close < o_bar)
            exit_l_s = (ema_f < ema_s) | (hrs_o >= exit_hr)
            exit_s_s = (ema_f > ema_s) | (hrs_o >= exit_hr)
            reason_buy = f"FX OverlapPullbackBull(EMA {fast_n}/{slow_n} · ADX>={adx_min})"
            reason_sell = f"FX OverlapPullbackBear(EMA {fast_n}/{slow_n} · ADX>={adx_min})"
            reason_exit = f"FX EMA Cross / Exit {exit_hr:02d}h"

    else:
        mapped = False

    # Filtros opcionales de sesión y volatilidad relativa (100% causales)
    session_mode = str(p.get("session_mode") or "24_7").lower()
    if session_mode != "24_7" and hasattr(df.index, "hour"):
        hrs = df.index.hour
        if session_mode == "rth_open":
            sess_mask = (hrs >= 13) & (hrs <= 16)
        elif session_mode == "rth_full":
            sess_mask = (hrs >= 13) & (hrs <= 20)
        elif session_mode == "london_ny":
            sess_mask = ((hrs >= 7) & (hrs <= 10)) | ((hrs >= 13) & (hrs <= 16))
        else:
            sess_mask = pd.Series(True, index=df.index)
        buy_s = buy_s & sess_mask
        sell_s = sell_s & sess_mask

    atr_rel_min = float(p.get("atr_rel_min") or 0.0)
    if atr_rel_min > 0.0:
        if ("atr_ma50", atr_n) not in pc:
            pc[("atr_ma50", atr_n)] = atr_s.rolling(50).mean()
        vol_regime_ok = atr_s >= (pc[("atr_ma50", atr_n)] * atr_rel_min)
        buy_s = buy_s & vol_regime_ok
        sell_s = sell_s & vol_regime_ok

    def _to_bool_arr(x) -> np.ndarray:
        if isinstance(x, (pd.Series, pd.Index)):
            return x.fillna(False).to_numpy(dtype=np.bool_)
        if isinstance(x, bool):
            return np.full(len(df), x, dtype=np.bool_)
        return np.asarray(x, dtype=np.bool_)

    return {
        "mapped": mapped,
        "buy": _to_bool_arr(buy_s),
        "sell": _to_bool_arr(sell_s),
        "exit_long": _to_bool_arr(exit_l_s),
        "exit_short": _to_bool_arr(exit_s_s),
        "atr": atr_s.values.astype(np.float64),
        "sl_mult": sl_mult,
        "tp_mult": tp_mult,
        "reason_buy": reason_buy,
        "reason_sell": reason_sell,
        "reason_exit": reason_exit,
    }


def evaluate_strategy_signal(
    strat: dict,
    df: pd.DataFrame,
    open_direction: Optional[str] = None,
) -> dict:
    """
    Evaluates a single strategy on its OHLCV DataFrame (zero look-ahead: uses last closed bar -1).
    Returns dict: {signal: 'BUY'|'SELL'|'EXIT'|'HOLD', price, atr, sl_dist, tp_dist, reason, bar_ts}
    """
    if df.empty or len(df) < 60:
        return {"signal": "HOLD", "reason": "Insufficient data"}

    interval = parse_timeframe_interval(strat.get("timeframe", "1h"))
    work_df = df
    # Re-muestreo limpio si la serie base es más fina que la temporalidad objetivo
    resample_rules = {
        "2m": ("2min", pd.Timedelta(minutes=1.5)),
        "3m": ("3min", pd.Timedelta(minutes=2.5)),
        "30m": ("30min", pd.Timedelta(minutes=25)),
        "2h": ("2h", pd.Timedelta(hours=1.5)),
        "3h": ("3h", pd.Timedelta(hours=2.5)),
        "4h": ("4h", pd.Timedelta(hours=3.0)),
        "12h": ("12h", pd.Timedelta(hours=8.0)),
        "1d": ("1D", pd.Timedelta(hours=20.0)),
    }
    if interval in resample_rules and len(df) > 100:
        rule_str, min_med = resample_rules[interval]
        deltas = df.index.to_series().diff().dropna()
        if not deltas.empty and deltas.median() < min_med:
            work_df = df.resample(rule_str).agg(
                {"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}
            ).dropna()

    if len(work_df) < 50:
        return {"signal": "HOLD", "reason": "Insufficient resampled bars"}

    # Evaluar siempre sobre velas cerradas (excluyendo la barra actual en formación)
    if len(work_df) > 55:
        work_df = work_df.iloc[:-1]

    bar_ts = str(work_df.index[-1])
    last_price = float(work_df["Close"].iloc[-1])

    sid = strat["strategy_id"]
    fam = strat.get("family") or strat.get("macro_anchor") or ""
    trig = strat.get("symbolic_trigger", "")
    params = strat.get("params") if isinstance(strat.get("params"), dict) else _parse_params_json(strat.get("params_raw", ""))
    if strat.get("sl_mult") is not None and params.get("sl_atr_mult") is None:
        params["sl_atr_mult"] = strat["sl_mult"]
    if strat.get("tp_mult") is not None and params.get("tp_atr_mult") is None:
        params["tp_atr_mult"] = strat["tp_mult"]

    is_crypto = str(strat.get("asset", "")).upper() in CRYPTO_ASSETS
    allow_short_flag = not bool(params.get("long_only", not is_crypto))
    res = compute_causal_signals(
        work_df,
        family=fam,
        params=params,
        sid=sid,
        trig=trig,
        allow_short=allow_short_flag,
    )

    atr_val = float(res["atr"][-1]) if not np.isnan(res["atr"][-1]) else last_price * 0.005
    atr_val = max(atr_val, last_price * 0.001)
    sl_mult = res["sl_mult"]
    tp_mult = res["tp_mult"]

    signal = "HOLD"
    reason = "No trigger"
    if not res["mapped"]:
        signal = "HOLD"
        reason = "Unmapped strategy (no generic fallback)"
    else:
        b_now = bool(res["buy"][-1])
        s_now = bool(res["sell"][-1])
        ex_l_now = bool(res["exit_long"][-1])
        ex_s_now = bool(res["exit_short"][-1])

        if open_direction == "BUY":
            if ex_l_now:
                signal, reason = "EXIT", res["reason_exit"]
        elif open_direction == "SELL":
            if ex_s_now:
                signal, reason = "EXIT", res["reason_exit"]
        else:
            if b_now:
                signal, reason = "BUY", res["reason_buy"]
            elif s_now:
                signal, reason = "SELL", res["reason_sell"]
            elif ex_l_now:
                signal, reason = "EXIT", res["reason_exit"]

    return {
        "signal": signal,
        "price": last_price,
        "atr": atr_val,
        "sl_dist": sl_mult * atr_val,
        "tp_dist": tp_mult * atr_val,
        "reason": reason,
        "bar_ts": bar_ts,
        "timeframe_used": interval,
    }
