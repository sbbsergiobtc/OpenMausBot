import numpy as np
import pandas as pd

from jev.auto_deployer import evaluate_forward_test_incubation_guardian
from jev.regime_orchestrator import analyze_asset_regime


def test_incubation_guardian_zero_trades():
    res = evaluate_forward_test_incubation_guardian({"mc_p95_dd": 5.0}, live_trade_pnls=[], current_drawdown_pct=0.0)
    assert res["trades_evaluated"] == 0
    assert res["traffic_light"] == "GREEN"
    assert res["lot_sizing_multiplier"] == 1.0
    assert res["ready_for_real_account"] is False


def test_incubation_guardian_requires_minimum_30_oos_trades():
    base_strat = {"mc_p95_dd": 5.0, "expected_trade_pnl_usd": 3.0}
    pnls_29 = [3.0 + (0.2 if i % 2 == 0 else -0.1) for i in range(29)]
    res_29 = evaluate_forward_test_incubation_guardian(base_strat, live_trade_pnls=pnls_29, current_drawdown_pct=1.0)
    assert res_29["trades_evaluated"] == 29
    assert res_29["traffic_light"] == "GREEN"
    assert res_29["ready_for_real_account"] is False

    pnls_30 = [3.0 + (0.2 if i % 2 == 0 else -0.1) for i in range(30)]
    res_30 = evaluate_forward_test_incubation_guardian(base_strat, live_trade_pnls=pnls_30, current_drawdown_pct=1.0)
    assert res_30["trades_evaluated"] == 30
    assert res_30["traffic_light"] == "GREEN"
    assert res_30["inside_mc_cone"] is True
    assert res_30["ready_for_real_account"] is True


def test_incubation_guardian_blocks_negative_mean_amber_and_red_eod_dd():
    base_strat = {"mc_p95_dd": 5.0, "expected_trade_pnl_usd": 2.5}

    # Losing series of 30 trades cannot graduate even if inside DD cone
    pnls_losing = [-1.0 for _ in range(30)]
    res_loss = evaluate_forward_test_incubation_guardian(base_strat, live_trade_pnls=pnls_losing, current_drawdown_pct=1.0)
    assert res_loss["ready_for_real_account"] is False

    # Moderate EOD DD between p50 (2.75) and p95 (5.0) triggers AMBER -> 0.5x sizing
    pnls_ok = [2.5 for _ in range(30)]
    res_amber = evaluate_forward_test_incubation_guardian(base_strat, live_trade_pnls=pnls_ok, current_drawdown_pct=3.5)
    assert res_amber["traffic_light"] == "AMBER"
    assert res_amber["lot_sizing_multiplier"] == 0.5
    assert res_amber["ready_for_real_account"] is False

    # EOD DD breach (> mc_p95_dd) triggers RED -> 0.0x sizing
    res_red = evaluate_forward_test_incubation_guardian(base_strat, live_trade_pnls=pnls_ok, current_drawdown_pct=6.5)
    assert res_red["traffic_light"] == "RED"
    assert res_red["lot_sizing_multiplier"] == 0.0
    assert res_red["inside_mc_cone"] is False
    assert res_red["ready_for_real_account"] is False


def _compute_eod_dd_from_daily_closes(daily_closes: list[float]) -> float:
    """Reference EOD-only drawdown over end-of-day settled equity."""
    peak = 0.0
    max_dd = 0.0
    for eq in daily_closes:
        if eq > peak:
            peak = eq
        if peak > 0:
            max_dd = max(max_dd, ((peak - eq) / peak) * 100.0)
    return round(max_dd, 2)


def test_eod_drawdown_ignores_intraday_floating_watermark():
    # Day 1 closes at 50,500 after an intraday unrealized peak of 53,000;
    # Day 2 closes at 50,000. Strict EOD DD is (50,500 - 50,000) / 50,500 = 0.99%
    # (never Trailing DD (53,000 - 50,000) / 53,000 = 5.66%).
    eod_dd = _compute_eod_dd_from_daily_closes([50000.0, 50500.0, 50000.0])
    assert eod_dd == 0.99


def _synthetic_ohlc(close_arr: np.ndarray, spread_frac: float = 0.002) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "open": close_arr * (1.0 - spread_frac * 0.2),
            "high": close_arr * (1.0 + spread_frac),
            "low": close_arr * (1.0 - spread_frac),
            "close": close_arr,
        }
    )


def test_analyze_asset_regime_short_bull_bear_and_chaos():
    short_df = _synthetic_ohlc(np.linspace(100.0, 110.0, 40))
    assert analyze_asset_regime(short_df, "SPX")["regime"] == "RANGING_LATERAL"

    n = 260
    t = np.arange(n, dtype=float)
    bull_close = 100.0 * np.exp(0.003 * t)
    res_bull = analyze_asset_regime(_synthetic_ohlc(bull_close, spread_frac=0.003), "NDX")
    assert res_bull["regime"] == "TRENDING_BULLISH"
    assert res_bull["lot_multiplier"] >= 1.0

    bear_close = 200.0 * np.exp(-0.003 * t)
    res_bear = analyze_asset_regime(_synthetic_ohlc(bear_close, spread_frac=0.003), "EUR_USD")
    assert res_bear["regime"] == "TRENDING_BEARISH"

    rng = np.random.default_rng(42)
    chaos_rets = rng.normal(0.0, 0.05, size=n)
    chaos_close = 100.0 * np.exp(np.cumsum(chaos_rets))
    res_chaos = analyze_asset_regime(_synthetic_ohlc(chaos_close, spread_frac=0.04), "BTC")
    assert res_chaos["regime"] == "HIGH_ENTROPY_CHAOS"
    assert res_chaos["lot_multiplier"] == 0.0
