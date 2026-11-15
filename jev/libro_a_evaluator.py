import os
import re
import json
import sqlite3
import datetime
import numpy as np
import pandas as pd
import yfinance as yf

ASSET_TO_YF = {
    "SPX": "^GSPC",
    "US500": "^GSPC",
    "ES": "^GSPC",
    "NDX": "^NDX",
    "USTEC": "^NDX",
    "NQ": "^NDX",
    "EUR_USD": "EURUSD=X",
    "EURUSD": "EURUSD=X",
    "USD_JPY": "USDJPY=X",
    "USDJPY": "USDJPY=X",
    "DAX": "^GDAXI",
    "DE40": "^GDAXI",
    "BTC": "BTC-USD",
    "ETH": "ETH-USD",
    "SOL": "SOL-USD",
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


def load_all_audited_strategies(
    vault_db: str = "/root/AlgrokQuant/data/strategy_vault.db",
    state_json: str = "/root/AlgrokQuant/data/paper_trades/prop_firm_forward_test_state.json",
    lib_dir: str = "/root/AlgrokQuant/library/strategies",
):
    """Loads all unique audited strategies from strategy_vault.db and state_json."""
    strategies = {}

    if os.path.exists(vault_db):
        conn = sqlite3.connect(vault_db)
        rows = conn.execute(
            "SELECT strategy_id, asset, timeframe, desk_mode, family, symbolic_trigger, params, status "
            "FROM strategies"
        ).fetchall()
        conn.close()
        for r in rows:
            sid, asset, tf, desk, fam, trig, params_str, status = r
            sl_md, tp_md = _parse_md_sl_tp(sid, lib_dir)
            strategies[sid] = {
                "strategy_id": sid,
                "asset": str(asset).upper(),
                "timeframe": str(tf or "1h"),
                "desk_mode": str(desk or "CAPITAL_PROPIO"),
                "family": fam or "",
                "symbolic_trigger": trig or "",
                "params_raw": params_str or "",
                "sl_mult": sl_md,
                "tp_mult": tp_md,
                "status": status or "ACTIVE",
            }

    if os.path.exists(state_json):
        try:
            with open(state_json, "r", encoding="utf-8") as f:
                st = json.load(f)
            for branch in ["capital_propio", "prop_firm"]:
                for s in st.get(branch, {}).get("active_strategies", []):
                    sid = s.get("strategy_id")
                    if sid and sid not in strategies:
                        sl_md, tp_md = _parse_md_sl_tp(sid, lib_dir)
                        strategies[sid] = {
                            "strategy_id": sid,
                            "asset": str(s.get("asset", s.get("symbol", "SPX"))).upper(),
                            "timeframe": str(s.get("timeframe", "1h")),
                            "desk_mode": "CAPITAL_PROPIO" if branch == "capital_propio" else "PROP_FIRM",
                            "family": s.get("family", ""),
                            "symbolic_trigger": s.get("symbolic_trigger", ""),
                            "params_raw": str(s.get("params", "")),
                            "sl_mult": sl_md,
                            "tp_mult": tp_md,
                            "status": s.get("status") or "ACTIVE",
                        }
        except Exception:
            pass

    return list(strategies.values())


class MarketDataCache:
    """Fetches and caches yfinance OHLCV bars per daemon cycle."""

    def __init__(self):
        self._cache = {}

    def get_candles(self, asset: str, timeframe_str: str) -> pd.DataFrame:
        yf_sym = ASSET_TO_YF.get(asset.upper())
        if not yf_sym:
            return pd.DataFrame()

        tf_lower = timeframe_str.lower()
        if "5m" in tf_lower:
            interval, period = "5m", "15d"
        elif "15m" in tf_lower:
            interval, period = "15m", "30d"
        else:
            interval, period = "1h", "90d"

        key = (yf_sym, interval)
        if key in self._cache:
            return self._cache[key]

        try:
            df = yf.download(yf_sym, period=period, interval=interval, progress=False, auto_adjust=True)
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = [c[0] for c in df.columns]
            df = df.dropna(subset=["Open", "High", "Low", "Close"]).copy()
            if df.index.tzinfo is None:
                df.index = df.index.tz_localize("UTC")
            else:
                df.index = df.index.tz_convert("UTC")
            self._cache[key] = df
            return df
        except Exception:
            self._cache[key] = pd.DataFrame()
            return pd.DataFrame()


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
    dx = (100.0 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan))
    return dx.rolling(n).mean()


def evaluate_strategy_signal(strat: dict, df: pd.DataFrame) -> dict:
    """
    Evaluates a single strategy on its OHLCV DataFrame (zero look-ahead: uses last closed bar -1).
    Returns dict: {signal: 'BUY'|'SELL'|'EXIT'|'HOLD', price, atr, sl_dist, tp_dist, reason}
    """
    if df.empty or len(df) < 60:
        return {"signal": "HOLD", "reason": "Insufficient data"}

    tf_lower = strat["timeframe"].lower()
    # Resample 1h -> 2h or 4h if needed
    work_df = df
    if "4h" in tf_lower and len(df) > 100:
        work_df = df.resample("4h").agg({"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}).dropna()
    elif "2h" in tf_lower and len(df) > 100:
        work_df = df.resample("2h").agg({"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}).dropna()

    if len(work_df) < 50:
        return {"signal": "HOLD", "reason": "Insufficient resampled bars"}

    close = work_df["Close"]
    high = work_df["High"]
    low = work_df["Low"]
    atr_s = _atr(work_df, 14)

    last_price = float(close.iloc[-1])
    last_atr = float(atr_s.iloc[-1]) if not np.isnan(atr_s.iloc[-1]) else last_price * 0.005
    last_atr = max(last_atr, last_price * 0.001)

    sid = strat["strategy_id"]
    fam = strat.get("family", "")
    trig = strat.get("symbolic_trigger", "")

    # Default SL / TP in ATR multiples
    sl_mult = strat.get("sl_mult") or 2.0
    tp_mult = strat.get("tp_mult") or 3.0
    # Cap overly wide SL/TP from percentage-encoded MDs
    if sl_mult > 6.0:
        sl_mult = 2.0
    if tp_mult > 12.0:
        tp_mult = 3.5

    signal = "HOLD"
    reason = "No trigger"

    # 1. Hybrid EMA(fast/slow) · BB stdσ
    m_hybrid = re.search(r"EMA\((\d+)/(\d+)\).*BB\s*([\d.]+)", trig)
    if m_hybrid:
        fast_n = int(m_hybrid.group(1))
        slow_n = int(m_hybrid.group(2))
        bb_std = float(m_hybrid.group(3))

        ema_f = close.ewm(span=fast_n, adjust=False).mean()
        ema_s = close.ewm(span=slow_n, adjust=False).mean()
        sma20 = close.rolling(20).mean()
        std20 = close.rolling(20).std()
        upper_bb = sma20 + bb_std * std20
        lower_bb = sma20 - bb_std * std20

        # Long pullback/breakout or short pullback
        if ema_f.iloc[-1] > ema_s.iloc[-1] and (close.iloc[-1] <= lower_bb.iloc[-1] or (close.iloc[-2] <= lower_bb.iloc[-2] and close.iloc[-1] > close.iloc[-2])):
            signal = "BUY"
            reason = f"EMA({fast_n}>{slow_n}) & LowerBB({bb_std}s)"
        elif ema_f.iloc[-1] < ema_s.iloc[-1] and (close.iloc[-1] >= upper_bb.iloc[-1] or (close.iloc[-2] >= upper_bb.iloc[-2] and close.iloc[-1] < close.iloc[-2])):
            signal = "SELL"
            reason = f"EMA({fast_n}<{slow_n}) & UpperBB({bb_std}s)"

    # 2. Bollinger Dip Reversion (CAP-SPX-006, CAP-NDX-005)
    elif "Bollinger Dip" in fam or sid in ("CAP-SPX-006", "CAP-NDX-005"):
        ema200 = close.ewm(span=200, adjust=False).mean()
        sma20 = close.rolling(20).mean()
        std20 = close.rolling(20).std()
        lower_bb = sma20 - 1.2 * std20
        if close.iloc[-1] < lower_bb.iloc[-1] and close.iloc[-1] > ema200.iloc[-1]:
            signal = "BUY"
            reason = "Close < LowerBB(20,1.2) & > EMA200"
        elif close.iloc[-1] > sma20.iloc[-1]:
            signal = "EXIT"
            reason = "Close > MiddleBB(20)"
        sl_mult, tp_mult = 1.5, 2.5

    # 3. Nasdaq 100 Opening Range (CAP-NDX-008, CAP-NDX-009, CAP-NDX-010)
    elif "Opening Range" in fam or sid in ("CAP-NDX-008", "CAP-NDX-009", "CAP-NDX-010"):
        now_utc = work_df.index[-1]
        # 15:00 CET = 14:00 UTC (winter)
        if now_utc.hour in (14, 15):
            o_bar, c_bar = float(work_df["Open"].iloc[-1]), float(close.iloc[-1])
            h_bar, l_bar = float(high.iloc[-1]), float(low.iloc[-1])
            rng = max(h_bar - l_bar, 1e-6)
            body_ratio = abs(c_bar - o_bar) / rng
            ema200 = float(close.ewm(span=200, adjust=False).mean().iloc[-1])
            if sid == "CAP-NDX-008":
                if c_bar > o_bar:
                    signal = "BUY"
                    reason = "15h Opening Bullish (1:2)"
                    sl_mult, tp_mult = 1.5, 3.0
            elif sid == "CAP-NDX-009":
                if body_ratio >= 0.50:
                    if c_bar > o_bar and c_bar > ema200:
                        signal = "BUY"
                        reason = "Arquetipo 1: Body>=50% & >EMA200"
                    elif c_bar < o_bar and c_bar < ema200:
                        signal = "SELL"
                        reason = "Arquetipo 1: Body>=50% & <EMA200"
                    sl_mult, tp_mult = 1.5, 3.0
            elif sid == "CAP-NDX-010":
                if rng >= 1.2 * last_atr:
                    if c_bar > o_bar:
                        signal = "BUY"
                        reason = "Arquetipo 2: Range>=1.2ATR Bull"
                    else:
                        signal = "SELL"
                        reason = "Arquetipo 2: Range>=1.2ATR Bear"
                    sl_mult, tp_mult = 1.5, 2.5
        elif now_utc.hour >= 20:
            signal = "EXIT"
            reason = "EOD Flat Rule (21:00/22:00 CET)"

    # 4. Session Mean Reversion (PROP-FX-EUR-001)
    elif "Session Mean Reversion" in fam or sid == "PROP-FX-EUR-001":
        hr = work_df.index[-1].hour
        sma24 = close.rolling(24).mean()
        std24 = close.rolling(24).std()
        lower_bb = sma24 - 2.0 * std24
        rsi14 = _rsi(close, 14)
        if 7 <= hr <= 17 and close.iloc[-1] < lower_bb.iloc[-1] and rsi14.iloc[-1] < 35:
            signal = "BUY"
            reason = "Session(7-17) & LowerBB(24,2.0) & RSI<35"
        elif close.iloc[-1] > sma24.iloc[-1]:
            signal = "EXIT"
            reason = "Mean Reversion MiddleBB(24)"
        sl_mult, tp_mult = 1.5, 2.0

    # 5. Keltner Exhaustion (RES-SPX-007-REV)
    elif "Keltner" in fam or sid == "RES-SPX-007-REV":
        ema20 = close.ewm(span=20, adjust=False).mean()
        lower_kc = ema20 - 1.5 * atr_s
        rsi14 = _rsi(close, 14)
        if close.iloc[-1] < lower_kc.iloc[-1] and rsi14.iloc[-1] < 30:
            signal = "BUY"
            reason = "Close < LowerKC(20,1.5) & RSI<30"
        elif close.iloc[-1] > ema20.iloc[-1]:
            signal = "EXIT"
            reason = "Mean Reversion EMA20"
        sl_mult, tp_mult = 1.5, 2.5

    # 6. VWAP Pullback / Trend Following
    elif "VWAP" in fam or sid in ("RES-NDX-008-REV", "STRAT-20261024-028", "RES-FUT-ES-001"):
        vol = work_df["Volume"].replace(0, 1.0)
        vwap = (close * vol).rolling(20).sum() / vol.rolling(20).sum()
        adx14 = _adx(work_df, 14)
        if close.iloc[-2] <= vwap.iloc[-2] and close.iloc[-1] > vwap.iloc[-1] and (np.isnan(adx14.iloc[-1]) or adx14.iloc[-1] > 20):
            signal = "BUY"
            reason = "Cross above VWAP(20)"
        elif close.iloc[-1] < vwap.iloc[-1] - 0.5 * last_atr:
            signal = "EXIT"
            reason = "Lost VWAP"
        sl_mult, tp_mult = 1.5, 2.5

    # 7. London Breakout (RES-EUR-002-LON)
    elif "London Breakout" in fam or sid == "RES-EUR-002-LON":
        hr = work_df.index[-1].hour
        if hr == 8 and len(work_df) > 5:
            prev_max = high.iloc[-5:-1].max()
            if high.iloc[-1] > prev_max:
                signal = "BUY"
                reason = "London 08:00 Breakout"
        sl_mult, tp_mult = 1.5, 2.5

    # 8. Donchian Trend Following (RES-CRYPTO-ETH-001)
    elif "Donchian" in fam or sid == "RES-CRYPTO-ETH-001":
        dc_high = high.rolling(20).max().shift(1)
        dc_low = low.rolling(10).min().shift(1)
        if close.iloc[-1] > dc_high.iloc[-1]:
            signal = "BUY"
            reason = "Close > UpperDonchian(20)"
        elif close.iloc[-1] < dc_low.iloc[-1]:
            signal = "EXIT"
            reason = "Close < LowerDonchian(10)"
        sl_mult, tp_mult = 2.0, 3.0

    # 9. Generic Fallback (20261107 series or RSI+BB)
    else:
        sma20 = close.rolling(20).mean()
        std20 = close.rolling(20).std()
        rsi14 = _rsi(close, 14)
        if close.iloc[-1] < (sma20.iloc[-1] - 1.5 * std20.iloc[-1]) and rsi14.iloc[-1] < 40:
            signal = "BUY"
            reason = "Generic BB(20,1.5) & RSI<40"
        elif close.iloc[-1] > (sma20.iloc[-1] + 1.5 * std20.iloc[-1]) and rsi14.iloc[-1] > 60:
            signal = "SELL"
            reason = "Generic UpperBB(20,1.5) & RSI>60"

    return {
        "signal": signal,
        "price": last_price,
        "atr": last_atr,
        "sl_dist": sl_mult * last_atr,
        "tp_dist": tp_mult * last_atr,
        "reason": reason,
    }
