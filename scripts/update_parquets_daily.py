#!/usr/bin/env python3
"""
Actualizador Diario Automático de Parquets (TradFi + Crypto) · AlgrokQuant
Mantiene actualizados hasta la última vela cerrada:
  1. /root/AlgrokQuant/data/parquet_cache/{SYM}_{1h,2h,4h,1D}_2016_2026.parquet
  2. /root/traiding-hub/data/parquet/{SYM}/5m/year=2026/
  3. /root/AlgrokQuant/data/parquet_cache/BTC_USDT_{1h,4h}_2021_2026.parquet
"""
import os
import tempfile
import time
from pathlib import Path

import pandas as pd
import requests

BASE_DIR = Path("/root/AlgrokQuant")
PARQUET_CACHE = BASE_DIR / "data" / "parquet_cache"
HUB_5M_DIR = Path("/root/traiding-hub/data/parquet")
MT5_BRIDGE_URL = "http://127.0.0.1:8001"

TRADFI_MT5_MAP = {
    "NDX": "USTEC",
    "SPX": "US500",
    "EUR_USD": "EURUSD",
    "USD_JPY": "USDJPY",
}


def _fetch_mt5_rates(mt5_symbol: str, timeframe: str, count: int) -> pd.DataFrame:
    try:
        r = requests.get(
            f"{MT5_BRIDGE_URL}/rates",
            params={"symbol": mt5_symbol, "timeframe": timeframe, "count": int(count)},
            timeout=15,
        )
        if r.status_code != 200:
            return pd.DataFrame()
        bars = (r.json() or {}).get("bars") or []
        if not bars:
            return pd.DataFrame()
        df = pd.DataFrame([
            {
                "t": int(b["t"]),
                "open": float(b["o"]),
                "high": float(b["h"]),
                "low": float(b["l"]),
                "close": float(b["c"]),
                "volume": float(b.get("v", 0.0)),
            }
            for b in bars
        ])
        df.index = pd.to_datetime(df.pop("t"), unit="s", utc=True)
        return _normalize_ohlcv(df)
    except Exception as e:
        print(f"  [WARN] MT5 /rates {mt5_symbol} {timeframe} error: {e}")
        return pd.DataFrame()


def _atomic_to_parquet(df: pd.DataFrame, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".tmp_", suffix=".parquet", dir=str(target.parent))
    os.close(fd)
    try:
        df.to_parquet(tmp_path)
        os.replace(tmp_path, str(target))
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def _normalize_ohlcv(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    df = df.copy()
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df.columns = [str(c).lower() for c in df.columns]
    cols = [c for c in ("open", "high", "low", "close", "volume") if c in df.columns]
    df = df[cols].copy()
    if "volume" not in df.columns:
        df["volume"] = 0.0
    if not isinstance(df.index, pd.DatetimeIndex):
        df.index = pd.to_datetime(df.index, utc=True)
    elif df.index.tz is None:
        df.index = df.index.tz_localize("UTC")
    else:
        df.index = df.index.tz_convert("UTC")
    df = df.dropna(subset=["open", "high", "low", "close"]).sort_index()
    df = df[~df.index.duplicated(keep="last")]
    return df


def _resample_ohlcv(df: pd.DataFrame, rule: str) -> pd.DataFrame:
    return (
        df.resample(rule)
        .agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
        .dropna(subset=["open", "high", "low", "close"])
    )


def update_tradfi_1h_cache(sym: str, mt5_sym: str) -> None:
    p1h = PARQUET_CACHE / f"{sym}_1h_2016_2026.parquet"
    if not p1h.exists():
        return
    old_df = _normalize_ohlcv(pd.read_parquet(p1h))
    new_df = _fetch_mt5_rates(mt5_sym, "1h", 500)
    if new_df.empty:
        print(f"  [WARN] {sym} 1h MT5 vacío")
        return

    merged = pd.concat([old_df, new_df]).sort_index()
    merged = merged[~merged.index.duplicated(keep="last")]
    _atomic_to_parquet(merged, p1h)

    for tf, rule in [("2h", "2h"), ("4h", "4h"), ("1D", "1D")]:
        ptf = PARQUET_CACHE / f"{sym}_{tf}_2016_2026.parquet"
        if ptf.exists():
            res = _resample_ohlcv(merged, rule)
            _atomic_to_parquet(res, ptf)

    print(f"  [OK] {sym} cache 1h..1D: {len(old_df)} -> {len(merged)} barras (max={merged.index.max()})")


def update_tradfi_5m_hub(sym: str, mt5_sym: str) -> None:
    yr_dir = HUB_5M_DIR / sym / "5m" / "year=2026"
    if not yr_dir.exists():
        return
    data_pq = yr_dir / "data.parquet"
    cur_df = pd.read_parquet(data_pq if data_pq.exists() else yr_dir)
    if "timestamp" in cur_df.columns:
        max_ms = int(cur_df["timestamp"].max())
        last_dt = pd.to_datetime(max_ms, unit="ms", utc=True)
    else:
        last_dt = pd.Timestamp("2026-10-09", tz="UTC")

    new_df = _fetch_mt5_rates(mt5_sym, "5m", 1500)
    if new_df.empty:
        print(f"  [WARN] {sym} 5m MT5 vacío")
        return

    new_df = new_df[new_df.index > last_dt]
    if new_df.empty:
        print(f"  [SKIP] {sym} 5m ya al día (max={last_dt})")
        return

    ts_ms = (new_df.index.as_unit("ns").asi8 // 1_000_000).astype("int64")
    inc_df = pd.DataFrame({
        "timestamp": ts_ms,
        "open": new_df["open"].astype("float64").values,
        "high": new_df["high"].astype("float64").values,
        "low": new_df["low"].astype("float64").values,
        "close": new_df["close"].astype("float64").values,
        "volume": new_df["volume"].astype("float64").values,
        "month": new_df.index.month.astype("int32").values,
    })
    cur_df = cur_df[cur_df["timestamp"] >= 1_000_000_000_000].copy()
    if "month" not in cur_df.columns:
        cur_df["month"] = pd.to_datetime(cur_df["timestamp"], unit="ms", utc=True).dt.month.astype("int32")
    # Merge any leftover live_incremental.parquet and remove conflicting Hive month=11/10 subdirs
    extra_dfs = [cur_df]
    for inc_p in yr_dir.glob("month=*/live_incremental.parquet"):
        try:
            inc_old = pd.read_parquet(inc_p)
            if "month" not in inc_old.columns:
                inc_old["month"] = pd.to_datetime(inc_old["timestamp"], unit="ms", utc=True).dt.month.astype("int32")
            extra_dfs.append(inc_old)
            inc_p.unlink()
        except Exception:
            pass
    merged = pd.concat(extra_dfs + [inc_df], ignore_index=True)
    merged["month"] = merged["month"].astype("int32")
    merged = merged.drop_duplicates(subset=["timestamp"], keep="last").sort_values("timestamp").reset_index(drop=True)
    _atomic_to_parquet(merged, data_pq)
    print(f"  [OK] {sym} 5m hub: +{len(inc_df)} velas nuevas -> {len(merged)} totales (max={new_df.index.max()})")


def update_btc_crypto_cache() -> None:
    p1h = PARQUET_CACHE / "BTC_USDT_1h_2021_2026.parquet"
    if not p1h.exists():
        return
    old_df = _normalize_ohlcv(pd.read_parquet(p1h))
    start_ms = int((old_df.index.max() - pd.Timedelta(hours=24)).timestamp() * 1000)
    end_ms = int(time.time() * 1000)
    rows = []
    cur = start_ms
    while cur < end_ms:
        r = requests.get(
            "https://api.binance.com/api/v3/klines",
            params={"symbol": "BTCUSDT", "interval": "1h", "startTime": cur, "limit": 1000},
            timeout=10,
        )
        if r.status_code != 200:
            break
        batch = r.json()
        if not batch:
            break
        for b in batch:
            rows.append({
                "ts": int(b[0]),
                "open": float(b[1]),
                "high": float(b[2]),
                "low": float(b[3]),
                "close": float(b[4]),
                "volume": float(b[5]),
            })
        cur = int(batch[-1][0]) + 3600_000
        if len(batch) < 1000:
            break
    if not rows:
        print("  [WARN] BTC_USDT Binance sin velas nuevas")
        return
    new_df = pd.DataFrame(rows)
    new_df.index = pd.to_datetime(new_df.pop("ts"), unit="ms", utc=True)
    new_df = _normalize_ohlcv(new_df)
    merged = pd.concat([old_df, new_df]).sort_index()
    merged = merged[~merged.index.duplicated(keep="last")]
    _atomic_to_parquet(merged, p1h)

    p4h = PARQUET_CACHE / "BTC_USDT_4h_2021_2026.parquet"
    if p4h.exists():
        _atomic_to_parquet(_resample_ohlcv(merged, "4h"), p4h)
    print(f"  [OK] BTC_USDT cache 1h/4h: {len(old_df)} -> {len(merged)} barras (max={merged.index.max()})")


def main():
    print(f"=== ACTUALIZACIÓN DIARIA DE PARQUETS ({time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())}) ===")
    for sym, ticker in TRADFI_MT5_MAP.items():
        try:
            update_tradfi_1h_cache(sym, ticker)
            update_tradfi_5m_hub(sym, ticker)
        except Exception as e:
            print(f"  [ERR] {sym}: {e}")
    try:
        update_btc_crypto_cache()
    except Exception as e:
        print(f"  [ERR] BTC_USDT: {e}")
    print("=== FIN ACTUALIZACIÓN PARQUETS ===")


if __name__ == "__main__":
    main()
