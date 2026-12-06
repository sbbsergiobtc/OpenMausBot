import scripts.libro_a_massive_daemon as lam


def test_compute_mt5_lots_respects_bounds_and_vol_min_on_cfd():
    cfd_info = {
        "trade_tick_size": 0.01,
        "trade_tick_value": 0.01,
        "volume_min": 0.1,
        "volume_max": 50.0,
        "volume_step": 0.1,
    }
    # Exact rounding when within bounds (200 * 1 = $200/lot; $100 risk => 0.5 lots)
    assert lam._compute_mt5_lots(cfd_info, sl_dist=200.0, risk_usd=100.0) == 0.5
    # Preserves vol_min=0.1 floor when risk/sl yields tiny size ($10 / 200 = 0.05 => 0.1)
    assert lam._compute_mt5_lots(cfd_info, sl_dist=200.0, risk_usd=10.0) == 0.1
    # Rounds to volume_step and caps at 10.0
    assert lam._compute_mt5_lots(cfd_info, sl_dist=1.0, risk_usd=1000.0) == 10.0

    fx_info = {
        "trade_tick_size": 0.00001,
        "trade_tick_value": 1.0,
        "volume_min": 0.01,
        "volume_max": 50.0,
        "volume_step": 0.01,
    }
    # 500 ticks SL => $500/lot; $1000 risk => 2.00 lots
    assert lam._compute_mt5_lots(fx_info, sl_dist=0.005, risk_usd=1000.0) == 2.0


def test_assign_unique_magic_deterministic_and_collision_free():
    state = {"magic_map": {}, "strategies": {}}
    m1 = lam._assign_unique_magic("CAP-20261118-049", state)
    m2 = lam._assign_unique_magic("CAP-20261118-049", state)
    assert m1 == m2
    assert m1 >= 1000

    # Pre-seed another strategy with candidate of SID_B so SID_B shifts cleanly
    candidate_b = lam._assign_unique_magic("TEST-STRAT-B", {"magic_map": {}, "strategies": {}})
    collision_state = {"magic_map": {"OTHER-STRAT": candidate_b}, "strategies": {}}
    resolved_b = lam._assign_unique_magic("TEST-STRAT-B", collision_state)
    assert resolved_b != candidate_b
    assert resolved_b >= 1000


def _make_entry():
    return {
        "strategy_id": "CAP-20261118-049",
        "magic_number": 123456,
        "asset": "SOL",
        "timeframe": "12h",
        "desk_mode": "CAPITAL_PROPIO",
        "virtual_base": 1000.0,
        "equity": 1000.0,
        "pnl_usd": 0.0,
        "pool_pnl_usd": 0.0,
        "roi_pct": 0.0,
        "trades": 0,
        "wins": 0,
        "losses": 0,
        "win_rate": 0.0,
        "gross_win": 0.0,
        "gross_loss": 0.0,
        "profit_factor": 0.0,
        "peak_equity": 1000.0,
        "max_dd_pct": 0.0,
        "open_position": {
            "direction": "BUY",
            "symbol": "SOL-PERP",
            "venue": "HYPERLIQUID_L1_DEX",
            "lots": 100.0,
            "risk_usd": 1000.0,
            "signal_price": 100.0,
            "entry_price": 100.1,
            "sl_price": 98.1,
            "tp_price": 104.1,
            "entry_time": "2026-12-06T00:00:00+00:00",
            "ticket": "HL-123456-1",
            "execution_mode": "MAKER_ALO",
        },
        "closed_trades": [],
    }


def test_record_closed_trade_scales_pool_and_computes_slippage():
    entry = _make_entry()
    # Pool risk is $1000, individual virtual base $1000 @ 1% => $10 risk => scale 0.01
    lam._record_closed_trade(
        entry,
        exit_price=104.0,
        pnl_usd=1950.0,
        exit_reason="CRYPTO_TP",
        now_iso="2026-12-06T02:00:00+00:00",
        fees_usd=70.0,
        funding_usd=5.0,
        direct_testnet=False,
    )

    assert entry["open_position"] is None
    assert entry["trades"] == 1
    assert entry["wins"] == 1
    assert entry["pnl_usd"] == 19.5
    assert entry["equity"] == 1019.5
    ct = entry["closed_trades"][-1]
    assert ct["fees_usd"] == 0.7
    assert ct["funding_usd"] == 0.05
    # Entry filled at 100.1 vs 100.0 signal -> +10.0 bps adverse for BUY
    assert ct["entry_slippage_bps"] == 10.0
    # Exit at 104.0 vs TP 104.1 -> positive adverse slippage bps
    assert ct["exit_slippage_bps"] > 0.0
    assert ct["execution_mode"] == "MAKER_ALO"


def test_record_closed_trade_direct_testnet_unscaled():
    entry = _make_entry()
    entry["virtual_base"] = 500.0
    entry["equity"] = 500.0
    entry["open_position"]["risk_usd"] = 5.0
    lam._record_closed_trade(
        entry,
        exit_price=98.0,
        pnl_usd=-5.25,
        exit_reason="CRYPTO_SL",
        now_iso="2026-12-06T02:00:00+00:00",
        fees_usd=0.25,
        direct_testnet=True,
    )

    assert entry["pnl_usd"] == -5.25
    assert entry["equity"] == 494.75
    assert entry["losses"] == 1
    assert entry["max_dd_pct"] == 1.05
