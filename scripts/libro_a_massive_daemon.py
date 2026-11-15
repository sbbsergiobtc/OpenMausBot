#!/usr/bin/env python3
"""
Libro A Massive Forward Test Daemon (Cuenta MT5 #53149480 + Crypto 24/7)
Evalua TODAS las estrategias auditadas individualmente en tiempo real
con riesgo estandarizado de $1,000 USD por trade (1R = $1,000).
"""
import os
import sys
import json
import zlib
import datetime
import requests

sys.path.insert(0, "/root/AlgrokQuant")
from jev.libro_a_evaluator import (
    ASSET_TO_MT5,
    CRYPTO_ASSETS,
    MarketDataCache,
    load_all_audited_strategies,
    evaluate_strategy_signal,
)

MT5_URL = "http://127.0.0.1:8001"
LIBRO_A_ACCOUNT = "53149480"
RISK_USD_PER_TRADE = 1000.0  # 0.2% de 500k (o 0.1% de 1M) = $1,000 por trade
STATE_PATH = "/root/AlgrokQuant/data/paper_trades/libro_a_massive_state.json"
ORCH_PATH = "/root/AlgrokQuant/data/paper_trades/regime_orchestrator_state.json"
PFT_PATH = "/root/AlgrokQuant/data/paper_trades/prop_firm_forward_test_state.json"


def mt5_get(endpoint, params=None):
    try:
        r = requests.get(f"{MT5_URL}{endpoint}", params=params or {}, timeout=8)
        return r.json()
    except Exception as e:
        return {"status": "error", "message": str(e)}


def mt5_post(endpoint, payload):
    try:
        r = requests.post(f"{MT5_URL}{endpoint}", json=payload, timeout=10)
        return r.json()
    except Exception as e:
        return {"status": "error", "message": str(e)}


def load_state():
    if os.path.exists(STATE_PATH):
        try:
            with open(STATE_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {
        "account_login": LIBRO_A_ACCOUNT,
        "risk_usd_per_trade": RISK_USD_PER_TRADE,
        "started_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "last_run_utc": None,
        "strategies": {},
    }


def _ensure_strat_entry(state, strat):
    sid = strat["strategy_id"]
    if sid not in state["strategies"]:
        state["strategies"][sid] = {
            "strategy_id": sid,
            "asset": strat["asset"],
            "timeframe": strat["timeframe"],
            "desk_mode": strat["desk_mode"],
            "virtual_base": 1000.0,
            "equity": 1000.0,
            "pnl_usd": 0.0,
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
            "open_position": None,
            "closed_trades": [],
            "last_signal": "HOLD",
            "last_eval_utc": None,
        }
    return state["strategies"][sid]


def _record_closed_trade(entry, exit_price, pnl_usd, exit_reason, now_iso):
    pos = entry["open_position"]
    if not pos:
        return
    entry["trades"] += 1
    entry["pnl_usd"] = round(entry["pnl_usd"] + pnl_usd, 2)
    entry["equity"] = round(entry["virtual_base"] + entry["pnl_usd"], 2)
    entry["roi_pct"] = round((entry["pnl_usd"] / entry["virtual_base"]) * 100.0, 2)

    if pnl_usd > 0:
        entry["wins"] += 1
        entry["gross_win"] = round(entry["gross_win"] + pnl_usd, 2)
    else:
        entry["losses"] += 1
        entry["gross_loss"] = round(entry["gross_loss"] + abs(pnl_usd), 2)

    entry["win_rate"] = round((entry["wins"] / entry["trades"]) * 100.0, 2) if entry["trades"] > 0 else 0.0
    if entry["gross_loss"] > 0:
        entry["profit_factor"] = round(entry["gross_win"] / entry["gross_loss"], 2)
    elif entry["gross_win"] > 0:
        entry["profit_factor"] = 99.0

    if entry["equity"] > entry["peak_equity"]:
        entry["peak_equity"] = entry["equity"]
    dd = ((entry["peak_equity"] - entry["equity"]) / entry["peak_equity"]) * 100.0 if entry["peak_equity"] > 0 else 0.0
    if dd > entry["max_dd_pct"]:
        entry["max_dd_pct"] = round(dd, 2)

    entry["closed_trades"].append({
        "direction": pos["direction"],
        "entry_price": pos["entry_price"],
        "exit_price": exit_price,
        "entry_time": pos["entry_time"],
        "exit_time": now_iso,
        "pnl_usd": round(pnl_usd, 2),
        "r_mult": round(pnl_usd / RISK_USD_PER_TRADE, 2),
        "exit_reason": exit_reason,
        "ticket": pos.get("ticket"),
    })
    # Keep last 200 closed trades per strategy in state file
    entry["closed_trades"] = entry["closed_trades"][-200:]
    entry["open_position"] = None


def _compute_mt5_lots(sym_info, sl_dist, risk_usd=RISK_USD_PER_TRADE):
    tick_size = float(sym_info.get("trade_tick_size", 0.01) or 0.01)
    tick_val = float(sym_info.get("trade_tick_value", 0.01) or 0.01)
    vol_min = float(sym_info.get("volume_min", 0.01) or 0.01)
    vol_max = float(sym_info.get("volume_max", 50.0) or 50.0)
    vol_step = float(sym_info.get("volume_step", 0.01) or 0.01)

    ticks_in_sl = max(sl_dist / tick_size, 1.0)
    risk_per_lot = ticks_in_sl * tick_val
    raw_lots = risk_usd / max(risk_per_lot, 1e-6)
    lots = round(round(raw_lots / vol_step) * vol_step, 2)
    lots = max(vol_min, min(lots, min(vol_max, 10.0)))
    return lots


def sync_dashboard_states(libro_a_state):
    """Propaga metricas reales de Libro A a regime_orchestrator_state.json y prop_firm_forward_test_state.json."""
    strat_map = libro_a_state.get("strategies", {})
    for path in [ORCH_PATH, PFT_PATH]:
        if not os.path.exists(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)

            changed = False
            # regime_orchestrator_state.json -> strategies_ab
            if "strategies_ab" in data and isinstance(data["strategies_ab"], list):
                for item in data["strategies_ab"]:
                    sid = item.get("strategy_id") or item.get("id")
                    if sid in strat_map:
                        la = strat_map[sid]
                        item["book_a_equity"] = la["equity"]
                        item["book_a_roi_pct"] = la["roi_pct"]
                        item["book_a_trades"] = la["trades"]
                        item["book_a_win_rate"] = la["win_rate"]
                        item["book_a_pf"] = la["profit_factor"]
                        changed = True

            # prop_firm_forward_test_state.json -> regime_orchestrator.strategies_ab + libro_a_account
            if "regime_orchestrator" in data and isinstance(data["regime_orchestrator"], dict):
                s_ab = data["regime_orchestrator"].get("strategies_ab", [])
                for item in s_ab:
                    sid = item.get("strategy_id") or item.get("id")
                    if sid in strat_map:
                        la = strat_map[sid]
                        item["book_a_equity"] = la["equity"]
                        item["book_a_roi_pct"] = la["roi_pct"]
                        item["book_a_trades"] = la["trades"]
                        item["book_a_win_rate"] = la["win_rate"]
                        item["book_a_pf"] = la["profit_factor"]
                        changed = True

            if "live_broker_sync" in data and isinstance(data["live_broker_sync"], dict) and libro_a_state.get("mt5_account_info"):
                data["live_broker_sync"]["libro_a_500k"] = libro_a_state["mt5_account_info"]
                changed = True

            if changed:
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2)
        except Exception as e:
            print(f"[WARN] Error syncing {path}: {e}")


def run_cycle():
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
    state = load_state()
    state["last_run_utc"] = now_iso

    strategies = load_all_audited_strategies()
    print(f"[{now_iso}] Libro A Massive Daemon: {len(strategies)} estrategias auditadas cargadas.")

    # Check MT5 Bridge & 53149480 account
    mt5_acc = mt5_get("/account", {"account": LIBRO_A_ACCOUNT})
    mt5_online = mt5_acc.get("status") == "ok"
    open_tickets = {}
    sym_info_cache = {}

    if mt5_online:
        state["mt5_account_info"] = mt5_acc["account"]
        pos_res = mt5_get("/positions", {"account": LIBRO_A_ACCOUNT})
        for p in pos_res.get("positions", []):
            open_tickets[int(p["ticket"])] = p
        print(f"  [MT5 #{LIBRO_A_ACCOUNT}] Online | Balance: {mt5_acc['account'].get('balance')} | Equity: {mt5_acc['account'].get('equity')} | Open Pos: {len(open_tickets)}")
    else:
        print(f"  [MT5 #{LIBRO_A_ACCOUNT}] Offline/Unavailable: {mt5_acc.get('message')}")

    data_cache = MarketDataCache()
    opened_count = 0
    closed_count = 0

    for strat in strategies:
        sid = strat["strategy_id"]
        asset = strat["asset"]
        entry = _ensure_strat_entry(state, strat)
        entry["last_eval_utc"] = now_iso

        is_crypto = asset in CRYPTO_ASSETS
        mt5_sym = ASSET_TO_MT5.get(asset)

        # 1. Fetch candles & evaluate signal
        df = data_cache.get_candles(asset, strat["timeframe"])
        sig_res = evaluate_strategy_signal(strat, df)
        sig = sig_res["signal"]
        entry["last_signal"] = sig

        # 2. Check existing open position
        pos = entry["open_position"]
        if pos is not None:
            if not is_crypto and pos.get("ticket"):
                tkt = int(pos["ticket"])
                if mt5_online and tkt not in open_tickets:
                    # Closed on MT5 (SL or TP hit!)
                    hist = mt5_get("/position_history", {"position_id": tkt, "account": LIBRO_A_ACCOUNT})
                    deals = hist.get("deals", [])
                    total_profit = sum(float(d.get("profit", 0.0)) + float(d.get("swap", 0.0)) + float(d.get("commission", 0.0)) for d in deals)
                    exit_px = float(deals[-1].get("price", sig_res.get("price", pos["entry_price"]))) if deals else pos["entry_price"]
                    _record_closed_trade(entry, exit_px, total_profit, "MT5_SL_TP", now_iso)
                    closed_count += 1
                    print(f"  [CLOSED MT5] {sid} Ticket {tkt} | PnL: ${total_profit:.2f}")
                elif mt5_online and sig == "EXIT":
                    close_res = mt5_post("/close", {"ticket": tkt, "account": LIBRO_A_ACCOUNT})
                    if close_res.get("status") == "ok":
                        hist = mt5_get("/position_history", {"position_id": tkt, "account": LIBRO_A_ACCOUNT})
                        deals = hist.get("deals", [])
                        total_profit = sum(float(d.get("profit", 0.0)) + float(d.get("swap", 0.0)) + float(d.get("commission", 0.0)) for d in deals)
                        exit_px = float(deals[-1].get("price", sig_res.get("price", pos["entry_price"]))) if deals else sig_res.get("price", pos["entry_price"])
                        _record_closed_trade(entry, exit_px, total_profit, "SIGNAL_EXIT", now_iso)
                        closed_count += 1
                        print(f"  [EXIT MT5] {sid} Ticket {tkt} | PnL: ${total_profit:.2f}")
            elif is_crypto and not df.empty:
                # Crypto 24/7 SL/TP/EXIT check on live candle
                hi, lo, cl = float(df["High"].iloc[-1]), float(df["Low"].iloc[-1]), float(df["Close"].iloc[-1])
                d_dir = pos["direction"]
                sl_p, tp_p = pos["sl_price"], pos["tp_price"]
                r_dist = max(abs(pos["entry_price"] - sl_p), 1e-8)
                exit_px, reason = None, None
                if d_dir == "BUY":
                    if lo <= sl_p: exit_px, reason = sl_p, "CRYPTO_SL"
                    elif hi >= tp_p: exit_px, reason = tp_p, "CRYPTO_TP"
                    elif sig == "EXIT": exit_px, reason = cl, "SIGNAL_EXIT"
                else:
                    if hi >= sl_p: exit_px, reason = sl_p, "CRYPTO_SL"
                    elif lo <= tp_p: exit_px, reason = tp_p, "CRYPTO_TP"
                    elif sig == "EXIT": exit_px, reason = cl, "SIGNAL_EXIT"
                if exit_px is not None:
                    mult = 1.0 if d_dir == "BUY" else -1.0
                    raw_r = mult * (exit_px - pos["entry_price"]) / r_dist
                    # Deduct realistic crypto taker fee + slippage (~0.10% -> ~0.05R)
                    pnl_usd = (raw_r * RISK_USD_PER_TRADE) - (RISK_USD_PER_TRADE * 0.05)
                    _record_closed_trade(entry, exit_px, pnl_usd, reason, now_iso)
                    closed_count += 1
                    print(f"  [CLOSED CRYPTO] {sid} ({asset}) | {reason} | PnL: ${pnl_usd:.2f}")

        # 3. Open new position if flat and signal is BUY or SELL
        if entry["open_position"] is None and sig in ("BUY", "SELL") and "price" in sig_res:
            px = sig_res["price"]
            sl_dist = sig_res["sl_dist"]
            tp_dist = sig_res["tp_dist"]

            if not is_crypto and mt5_sym and mt5_online:
                if mt5_sym not in sym_info_cache:
                    si = mt5_get("/symbol_info", {"symbol": mt5_sym})
                    sym_info_cache[mt5_sym] = si.get("symbol") if si.get("status") == "ok" else None
                sinfo = sym_info_cache[mt5_sym]
                if sinfo:
                    digits = int(sinfo.get("digits", 2))
                    lots = _compute_mt5_lots(sinfo, sl_dist, RISK_USD_PER_TRADE)
                    if sig == "BUY":
                        sl_p = round(px - sl_dist, digits)
                        tp_p = round(px + tp_dist, digits)
                    else:
                        sl_p = round(px + sl_dist, digits)
                        tp_p = round(px - tp_dist, digits)
                    magic = zlib.crc32(sid.encode()) & 0x7FFFFFFF
                    order_res = mt5_post("/order", {
                        "account": LIBRO_A_ACCOUNT,
                        "symbol": mt5_sym,
                        "type": sig,
                        "volume": lots,
                        "sl": sl_p,
                        "tp": tp_p,
                        "magic": magic,
                        "comment": sid[:31],
                    })
                    if order_res.get("status") == "ok":
                        tkt = order_res.get("order") or order_res.get("deal")
                        entry["open_position"] = {
                            "direction": sig,
                            "symbol": mt5_sym,
                            "lots": lots,
                            "entry_price": px,
                            "sl_price": sl_p,
                            "tp_price": tp_p,
                            "entry_time": now_iso,
                            "ticket": tkt,
                            "reason": sig_res["reason"],
                        }
                        opened_count += 1
                        print(f"  [OPEN MT5] {sid} -> {sig} {lots} {mt5_sym} @ {px:.4f} | SL={sl_p} TP={tp_p} | Ticket={tkt}")
                    else:
                        # E.g. Market closed on weekend (retcode 10018) -> graceful skip
                        pass

            elif is_crypto:
                sl_p = px - sl_dist if sig == "BUY" else px + sl_dist
                tp_p = px + tp_dist if sig == "BUY" else px - tp_dist
                entry["open_position"] = {
                    "direction": sig,
                    "symbol": asset,
                    "lots": 1.0,
                    "entry_price": px,
                    "sl_price": sl_p,
                    "tp_price": tp_p,
                    "entry_time": now_iso,
                    "ticket": None,
                    "reason": sig_res["reason"],
                }
                opened_count += 1
                print(f"  [OPEN CRYPTO] {sid} -> {sig} {asset} @ {px:.4f} | SL={sl_p:.4f} TP={tp_p:.4f}")

    os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
    with open(STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)

    sync_dashboard_states(state)
    print(f"[{now_iso}] Ciclo Libro A completado: {opened_count} abiertas, {closed_count} cerradas.")


if __name__ == "__main__":
    run_cycle()
