import numpy as np
import pandas as pd

from jev.libro_a_evaluator import compute_causal_signals
from scripts.run_massive_100k_screener import (
    _format_symbolic_trigger,
    build_param_grid,
    evaluate_dataset_causal,
)


def _make_ohlcv_df(close_arr: np.ndarray, spread: float = 0.002, start: str = "2026-01-01 00:00:00+00:00") -> pd.DataFrame:
    idx = pd.date_range(start=start, periods=len(close_arr), freq="1h", tz="UTC")
    return pd.DataFrame(
        {
            "Open": close_arr,
            "High": close_arr * (1.0 + spread),
            "Low": close_arr * (1.0 - spread),
            "Close": close_arr,
            "Volume": np.full(len(close_arr), 1000.0),
        },
        index=idx,
    )


def test_fx_bollinger_rsi_without_ema_triggers_below_ema200():
    # Downtrend keeps close well below EMA200, then spikes sharply down & up in mean-reverting range
    base = np.concatenate([
        np.linspace(1.20, 1.05, 160),
        np.array([1.05, 1.045, 1.04, 1.035, 1.01, 1.05, 1.052, 1.075, 1.05]),
    ])
    df = _make_ohlcv_df(base, spread=0.001)

    params_no_ema = {
        "bb_period": 14,
        "std_dev": 1.5,
        "rsi_low": 40.0,
        "rsi_high": 60.0,
        "ema_trend": 0,
        "long_only": False,
    }
    res_no_ema = compute_causal_signals(df, family="BOLLINGER_RSI_REVERSION", params=params_no_ema, allow_short=True)
    assert res_no_ema["buy"].sum() >= 1
    assert "NoEMA" in res_no_ema["reason_buy"]

    # Backward compatibility: ema_trend=200 still suppresses BUY when close < EMA200
    params_ema200 = {**params_no_ema, "ema_trend": 200}
    res_ema200 = compute_causal_signals(df, family="BOLLINGER_RSI_REVERSION", params=params_ema200, allow_short=True)
    assert res_ema200["buy"].sum() == 0
    assert ">EMA(200)" in res_ema200["reason_buy"]


def test_fx_bollinger_rsi_adx_max_and_session_filters(monkeypatch):
    close = np.linspace(1.10, 1.09, 100)
    close[-1] = 1.04  # Sharp lower BB + RSI < 30 drop
    df = _make_ohlcv_df(close, spread=0.001, start="2026-01-01 00:00:00+00:00")
    # Force last bar hour = 03:00 UTC (outside 07..17) vs 12:00 UTC (inside 07..17)
    idx_out = pd.date_range("2026-01-01 00:00:00+00:00", periods=100, freq="1h", tz="UTC")
    # Make last timestamp 03:00 UTC by starting at 00:00 + 99h = day 5 03:00 UTC
    df_out = df.copy()
    df_out.index = idx_out
    assert df_out.index[-1].hour == 3

    df_in = df.copy()
    df_in.index = pd.date_range("2026-01-01 09:00:00+00:00", periods=100, freq="1h", tz="UTC")
    assert df_in.index[-1].hour == 12

    params_sess = {
        "bb_period": 14,
        "std_dev": 1.5,
        "rsi_low": 40.0,
        "rsi_high": 60.0,
        "ema_trend": 0,
        "adx_max": 25.0,
        "session_only": True,
        "long_only": False,
    }

    # Mock _adx cleanly to verify adx_max gating deterministically
    monkeypatch.setattr("jev.libro_a_evaluator._adx", lambda frame, period=14: pd.Series(18.0, index=frame.index))
    res_in = compute_causal_signals(df_in, family="BOLLINGER_RSI_REVERSION", params=params_sess, allow_short=True)
    res_out = compute_causal_signals(df_out, family="BOLLINGER_RSI_REVERSION", params=params_sess, allow_short=True)
    assert bool(res_in["buy"][-1]) is True
    assert bool(res_out["buy"][-1]) is False

    # High ADX (>= adx_max) blocks entry even inside session hours
    monkeypatch.setattr("jev.libro_a_evaluator._adx", lambda frame, period=14: pd.Series(35.0, index=frame.index))
    res_high_adx = compute_causal_signals(df_in, family="BOLLINGER_RSI_REVERSION", params=params_sess, allow_short=True)
    assert bool(res_high_adx["buy"][-1]) is False


def test_fx_param_grid_omits_ema200_and_formats_trigger():
    fx_grid = build_param_grid(is_crypto=False, is_prop=False, is_fx=True)
    fx_bb = [p for fam, p in fx_grid if fam == "BOLLINGER_RSI_REVERSION"]
    assert len(fx_bb) > 0
    assert all(p["ema_trend"] == 0 for p in fx_bb)
    assert all(p["long_only"] is False for p in fx_bb)
    assert any(p["adx_max"] == 22.0 for p in fx_bb)
    assert any(p["session_only"] is True for p in fx_bb)

    idx_grid = build_param_grid(is_crypto=False, is_prop=False, is_fx=False)
    idx_bb = [p for fam, p in idx_grid if fam == "BOLLINGER_RSI_REVERSION"]
    assert any(p["ema_trend"] == 200 for p in idx_bb)

    tag = _format_symbolic_trigger("BOLLINGER_RSI_REVERSION", fx_bb[1])
    assert "NoEMA" in tag


def test_screener_enforces_minimum_annual_trade_cadence(monkeypatch):
    # Construct 2-year hourly series and patch simulate_causal_bar_by_bar to return only 22 trades over 2 years (11 TPY < 18.0)
    idx = pd.date_range("2024-01-01", periods=200, freq="4D", tz="UTC")
    df = pd.DataFrame(
        {
            "Open": np.linspace(1.05, 1.15, len(idx)),
            "High": np.linspace(1.06, 1.16, len(idx)),
            "Low": np.linspace(1.04, 1.14, len(idx)),
            "Close": np.linspace(1.05, 1.15, len(idx)),
            "Volume": np.full(len(idx), 1000.0),
        },
        index=idx,
    )
    pnls = np.full(22, 10.0, dtype=np.float64)
    monkeypatch.setattr(
        "scripts.run_massive_100k_screener.build_param_grid",
        lambda is_crypto, is_prop, is_fx=False: [
            ("BOLLINGER_RSI_REVERSION", {"bb_period": 14, "std_dev": 1.5, "rsi_low": 35.0, "rsi_high": 65.0, "ema_trend": 0, "sl_atr_mult": 1.5, "tp_atr_mult": 2.5, "long_only": False})
        ],
    )
    monkeypatch.setattr(
        "scripts.run_massive_100k_screener.simulate_causal_bar_by_bar",
        lambda *args, **kwargs: (22, 15, 250.0, 2.0, 2.2, 2.5, 10, pnls),
    )

    survivors_cap, _ = evaluate_dataset_causal(df, "EUR_USD", "1h", "CAPITAL_PROPIO", dry_run=True)
    assert survivors_cap == []

    # 45 trades over ~2.18 years (~20.6 TPY) passes CAPITAL_PROPIO (>=18) but is rejected for PROP_FIRM_CFD (<24)
    pnls_45 = np.full(45, 10.0, dtype=np.float64)
    monkeypatch.setattr(
        "scripts.run_massive_100k_screener.simulate_causal_bar_by_bar",
        lambda *args, **kwargs: (45, 30, 250.0, 2.0, 2.2, 2.5, 10, pnls_45),
    )
    survivors_cap_ok, _ = evaluate_dataset_causal(df, "EUR_USD", "1h", "CAPITAL_PROPIO", dry_run=True)
    assert len(survivors_cap_ok) == 1
    assert survivors_cap_ok[0]["tpy"] >= 18.0
    survivors_prop_low, _ = evaluate_dataset_causal(df, "EUR_USD", "1h", "PROP_FIRM_CFD", dry_run=True)
    assert survivors_prop_low == []
