import numpy as np
import pandas as pd

from jev.libro_a_evaluator import compute_causal_signals
from scripts.run_massive_100k_screener import (
    _format_symbolic_trigger,
    build_param_grid,
    evaluate_dataset_causal,
    get_asset_physics,
    simulate_causal_bar_by_bar,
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


def test_asset_physics_and_fx_leverage_sizing():
    p_btc = get_asset_physics("BTC")
    p_ndx = get_asset_physics("NDX")
    p_fx = get_asset_physics("EUR_USD")

    assert p_btc == {"asset_class": "CRYPTO", "max_leverage": 3.0, "min_sl_pct": 0.002, "min_tp_pct": 0.003}
    assert p_ndx == {"asset_class": "INDEX", "max_leverage": 10.0, "min_sl_pct": 0.001, "min_tp_pct": 0.0015}
    assert p_fx == {"asset_class": "FX", "max_leverage": 20.0, "min_sl_pct": 0.0005, "min_tp_pct": 0.00075}

    # Build a synthetic 70-bar 1.0000 FX series where 10-pip SL (0.0010 = 0.1%) hits TP (0.0020 = 0.2%)
    n = 70
    o = np.full(n, 1.0000, dtype=np.float64)
    h = np.full(n, 1.0002, dtype=np.float64)
    l = np.full(n, 0.9998, dtype=np.float64)
    c = np.full(n, 1.0000, dtype=np.float64)
    atr = np.full(n, 0.0010, dtype=np.float64)
    buy = np.zeros(n, dtype=np.bool_)
    sell = np.zeros(n, dtype=np.bool_)
    ex_l = np.zeros(n, dtype=np.bool_)
    ex_s = np.zeros(n, dtype=np.bool_)

    buy[55] = True  # Enters at bar 56 open (1.0000), FX TP=1.0020 (+2R = +2%), legacy TP forced to 1.0030 (+0.9% @ 3x)
    h[58] = 1.0035

    # Under FX physics (20x leverage, min_sl_pct=0.0005), 1% risk on 10-pip SL needs 10x leverage -> full +$20 (+2.0%)
    tr_fx, _, pnl_fx, _, _, _, _, _ = simulate_causal_bar_by_bar(
        o, h, l, c, atr, buy, sell, ex_l, ex_s,
        sl_atr_mult=1.0, tp_atr_mult=2.0, round_trip_friction=0.0,
        risk_pct=0.01, max_leverage=p_fx["max_leverage"], latency_bars=1,
        min_sl_pct=p_fx["min_sl_pct"], min_tp_pct=p_fx["min_tp_pct"],
    )
    # Under legacy Crypto physics (3x leverage, min_sl_pct=0.002), SL forced to 20 pips & capped at 3x -> only +0.6%
    tr_cr, _, pnl_cr, _, _, _, _, _ = simulate_causal_bar_by_bar(
        o, h, l, c, atr, buy, sell, ex_l, ex_s,
        sl_atr_mult=1.0, tp_atr_mult=2.0, round_trip_friction=0.0,
        risk_pct=0.01, max_leverage=p_btc["max_leverage"], latency_bars=1,
        min_sl_pct=p_btc["min_sl_pct"], min_tp_pct=p_btc["min_tp_pct"],
    )
    assert tr_fx == 1 and tr_cr == 1
    assert abs(pnl_fx - 2.0) < 1e-6
    assert pnl_cr < 1.0


def test_fx_asian_range_breakout_is_causal_and_prefix_invariant():
    # Build 3 full days (72 hourly bars) so ATR14 warms up; Day 3 Asian hours 0..6 range [1.0990, 1.1010]
    idx = pd.date_range("2026-01-05 00:00:00+00:00", periods=72, freq="1h", tz="UTC")
    o = np.full(72, 1.1000)
    h = np.full(72, 1.1010)
    l = np.full(72, 1.0990)
    c = np.full(72, 1.1000)

    # Bar idx 56 (Day 3 08:00 UTC) breaks above Asian high 1.1010
    c[56] = 1.1025
    h[56] = 1.1030
    # Bar idx 60 (Day 3 12:00 UTC) breaks higher again AFTER entry window ends (entry_end_hour=10)
    c[60] = 1.1050
    h[60] = 1.1055

    df = pd.DataFrame({"Open": o, "High": h, "Low": l, "Close": c, "Volume": np.full(72, 1000.0)}, index=idx)
    params = {"entry_end_hour": 10, "range_atr_max": 6.0, "buf_atr": 0.0, "exit_hour": 18, "long_only": False}

    res_full = compute_causal_signals(df, family="FX_ASIAN_RANGE_BREAKOUT", params=params, allow_short=True)
    assert res_full["mapped"] is True
    assert bool(res_full["buy"][56]) is True   # 08:00 UTC breakout fires
    assert bool(res_full["buy"][60]) is False  # 12:00 UTC outside [07..10] window does not fire
    assert bool(res_full["exit_long"][66]) is True  # 18:00 UTC session exit fires

    # Zero-lookahead prefix invariance: slicing right at bar 56 produces exact same signal at bar 56
    res_prefix = compute_causal_signals(df.iloc[:57], family="FX_ASIAN_RANGE_BREAKOUT", params=params, allow_short=True)
    assert np.array_equal(res_full["buy"][:57], res_prefix["buy"])


def test_fx_london_sweep_and_overlap_pullback_and_grid():
    idx = pd.date_range("2026-01-05 00:00:00+00:00", periods=72, freq="1h", tz="UTC")
    o = np.full(72, 1.1000)
    h = np.full(72, 1.1010)
    l = np.full(72, 1.0990)
    c = np.full(72, 1.1000)

    # Bar 56 (Day 3 08:00 UTC): sweep below Asian Low (1.0990) down to 1.0970, close bullish at 1.1002
    o[56], l[56], c[56], h[56] = 1.0996, 1.0970, 1.1002, 1.1004
    df_sweep = pd.DataFrame({"Open": o, "High": h, "Low": l, "Close": c, "Volume": np.full(72, 1000.0)}, index=idx)
    res_sw = compute_causal_signals(
        df_sweep,
        family="FX_LONDON_SWEEP_REVERSAL",
        params={"entry_end_hour": 11, "min_wick_ratio": 0.25, "exit_hour": 17, "long_only": False},
        allow_short=True,
    )
    assert res_sw["mapped"] is True
    assert bool(res_sw["buy"][56]) is True

    # Uptrend across 72 bars + overlap pullback at bar 61 (13:00 UTC) touching fast EMA
    t = np.arange(72, dtype=float)
    c_tr = 1.0800 + 0.0005 * t
    o_tr = c_tr - 0.0002
    h_tr = c_tr + 0.0004
    l_tr = c_tr - 0.0006
    l_tr[61] = c_tr[61] - 0.0040  # Deep wick tags fast EMA while closing bullish
    df_ov = pd.DataFrame({"Open": o_tr, "High": h_tr, "Low": l_tr, "Close": c_tr, "Volume": np.full(72, 1000.0)}, index=idx)
    res_ov = compute_causal_signals(
        df_ov,
        family="FX_OVERLAP_PULLBACK",
        params={"fast_period": 8, "slow_period": 21, "adx_min": 16.0, "exit_hour": 20, "long_only": False},
        allow_short=True,
    )
    assert res_ov["mapped"] is True
    assert bool(res_ov["buy"][61]) is True

    fx_grid = build_param_grid(is_crypto=False, is_prop=False, is_fx=True)
    fams = {fam for fam, _ in fx_grid}
    assert {"FX_ASIAN_RANGE_BREAKOUT", "FX_LONDON_SWEEP_REVERSAL", "FX_OVERLAP_PULLBACK", "BOLLINGER_RSI_REVERSION"} <= fams
    assert "OPENING_RANGE" not in fams
    assert "FXAsianBreak" in _format_symbolic_trigger("FX_ASIAN_RANGE_BREAKOUT", fx_grid[0][1])
