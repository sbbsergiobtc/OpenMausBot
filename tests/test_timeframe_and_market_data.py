from pathlib import Path
from unittest.mock import MagicMock
import pandas as pd
import pytest

from jev.libro_a_evaluator import MarketDataCache, parse_timeframe_interval


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("12h", "12h"),
        ("2h", "2h"),
        ("30m", "30m"),
        ("15m", "15m"),
        ("5m", "5m"),
        ("1h", "1h"),
        ("3h", "3h"),
        ("4h", "4h"),
        ("1d", "1d"),
        ("SOL 12h", "12h"),
        ("NDX_30M", "30m"),
        ("unknown", "1h"),
        ("", "1h"),
    ],
)
def test_parse_timeframe_interval(raw, expected):
    assert parse_timeframe_interval(raw) == expected


def _synthetic_mt5_bars(n: int = 80, start_ts: int = 1760000000):
    return [
        {
            "t": start_ts + i * 3600,
            "o": 100.0 + i * 0.1,
            "h": 101.0 + i * 0.1,
            "l": 99.5 + i * 0.1,
            "c": 100.5 + i * 0.1,
            "v": 1000.0 + i,
        }
        for i in range(n)
    ]


@pytest.mark.parametrize(
    "asset,tf,expected_mt5_sym",
    [
        ("EUR_USD", "12h", "EURUSD"),
        ("NDX", "30m", "USTEC"),
        ("SPX", "1h", "US500"),
    ],
)
def test_market_data_cache_tradfi_uses_mt5_rates_and_caches(monkeypatch, asset, tf, expected_mt5_sym):
    calls = []

    def fake_get(url, params=None, timeout=None):
        calls.append((url, dict(params or {}), timeout))
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {"status": "ok", "bars": _synthetic_mt5_bars(80)}
        return resp

    monkeypatch.setattr("jev.libro_a_evaluator.requests.get", fake_get)

    cache = MarketDataCache(ttl_sec=60.0)
    df1 = cache.get_candles(asset, tf, ttl_override=60.0)
    df2 = cache.get_candles(asset, tf, ttl_override=60.0)

    assert len(calls) == 1
    url, params, _ = calls[0]
    assert url == "http://127.0.0.1:8001/rates"
    assert params["symbol"] == expected_mt5_sym
    assert isinstance(df1.index, pd.DatetimeIndex)
    assert str(df1.index.tz) == "UTC"
    assert list(df1.columns) == ["Open", "High", "Low", "Close", "Volume"]
    assert len(df1) == 80
    assert df2.equals(df1)


def test_no_yfinance_references_anywhere_in_python_engine():
    root = Path(__file__).resolve().parent.parent
    offenders = []
    for folder in ("jev", "execution", "dashboard", "scripts"):
        dpath = root / folder
        if not dpath.exists():
            continue
        for pyf in dpath.rglob("*.py"):
            txt = pyf.read_text(encoding="utf-8", errors="ignore")
            if "yfinance" in txt.lower():
                offenders.append(str(pyf.relative_to(root)))
    assert offenders == [], f"yfinance reintroduced in: {offenders}"
