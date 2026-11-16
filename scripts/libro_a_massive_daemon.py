#!/usr/bin/env python3
"""
Libro A Massive Forward Test Daemon (Cuenta MT5 #53149480 + Crypto 24/7)
Evalua TODAS las estrategias auditadas individualmente en tiempo real
con riesgo dinamico del 0.1% del equity vivo por trade (efecto compuesto)
y Magic Number unico persistido por estrategia.
"""
import os
import sys
import json
import time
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
RISK_PCT = 0.001  # 0.1% del equity vivo por trade (efecto compuesto)
INITIAL_POOL_EQUITY = 1000000.0
STATE_PATH = "/root/AlgrokQuant/data/paper_trades/libro_a_massive_state.json"
ORCH_PATH = "/root/AlgrokQuant/data/paper_trades/regime_orchestrator_state.json"
PFT_PATH = "/root/AlgrokQuant/data/paper_trades/prop_firm_forward_test_state.json"
HL_TRADES_HISTORY_PATH = "/root/AlgrokQuant/data/paper_trades/trades_history.json"


def mt5_get(endpoint, params=None):
    last_err = "unknown error"
    for attempt in range(2):
        try:
            r = requests.get(f"{MT5_URL}{endpoint}", params=params or {}, timeout=20)
            return r.json()
        except Exception as e:
            last_err = str(e)
            if attempt == 0:
                time.sleep(1.5)
    return {"status": "error", "message": last_err}


def mt5_post(endpoint, payload):
    last_err = "unknown error"
    for attempt in range(2):
        try:
            r = requests.post(f"{MT5_URL}{endpoint}", json=payload, timeout=25)
            return r.json()
        except Exception as e:
            last_err = str(e)
            if attempt == 0:
                time.sleep(1.5)
    return {"status": "error", "message": last_err}


def hl_get_l1_quote(asset, fallback_price):
    """Obtiene bid/ask y spread real desde el Orderbook L1 de Hyperliquid DEX."""
    fb = float(fallback_price or 0.0)
    coin_map = {"BTC": "BTC", "ETH": "ETH", "SOL": "SOL"}
    clean_asset = str(asset or "").upper().split("/")[0].replace("-PERP", "").strip()
    coin = coin_map.get(clean_asset, clean_asset)
    try:
        r = requests.post(
            "https://api.hyperliquid.xyz/info",
            json={"type": "l2Book", "coin": coin},
            timeout=5,
        )
        if r.status_code == 200:
            data = r.json()
            levels = data.get("levels") or []
            if len(levels) >= 2 and levels[0] and levels[1]:
                best_bid = float(levels[0][0]["px"])
                best_ask = float(levels[1][0]["px"])
                if best_bid > 0 and best_ask >= best_bid:
                    mid = (best_bid + best_ask) / 2.0
                    spread_bps = ((best_ask - best_bid) / mid) * 10000.0 if mid > 0 else 4.0
                    return {
                        "coin": coin,
                        "bid": best_bid,
                        "ask": best_ask,
                        "mid": mid,
                        "spread_bps": round(spread_bps, 2),
                        "source": "HYPERLIQUID_L2_LIVE",
                    }
    except Exception:
        pass
    best_bid = round(fb * 0.9998, 6)
    best_ask = round(fb * 1.0002, 6)
    return {
        "coin": coin,
        "bid": best_bid,
        "ask": best_ask,
        "mid": fb,
        "spread_bps": 4.0,
        "source": "FALLBACK_SYNTHETIC",
    }


def _append_hl_trade_history(trade_record):
    """Registra el trade cerrado en trades_history.json (manteniendo ultimos 500)."""
    os.makedirs(os.path.dirname(HL_TRADES_HISTORY_PATH), exist_ok=True)
    hist = []
    if os.path.exists(HL_TRADES_HISTORY_PATH):
        try:
            with open(HL_TRADES_HISTORY_PATH, "r", encoding="utf-8") as f:
                loaded = json.load(f)
                if isinstance(loaded, list):
                    hist = loaded
        except Exception:
            hist = []
    hist.append(trade_record)
    hist = hist[-500:]
    try:
        with open(HL_TRADES_HISTORY_PATH, "w", encoding="utf-8") as f:
            json.dump(hist, f, indent=2)
    except Exception as e:
        print(f"[WARN] Error writing {HL_TRADES_HISTORY_PATH}: {e}")


def load_state():
    state = None
    if os.path.exists(STATE_PATH):
        try:
            with open(STATE_PATH, "r", encoding="utf-8") as f:
                state = json.load(f)
        except Exception:
            state = None
    if not isinstance(state, dict):
        state = {
            "account_login": LIBRO_A_ACCOUNT,
            "risk_pct": RISK_PCT,
            "crypto_pool_equity": INITIAL_POOL_EQUITY,
            "started_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "last_run_utc": None,
            "magic_map": {},
            "strategies": {},
        }
    state.pop("risk_usd_per_trade", None)
    state["risk_pct"] = RISK_PCT
    if "crypto_pool_equity" not in state:
        state["crypto_pool_equity"] = INITIAL_POOL_EQUITY
    if "magic_map" not in state or not isinstance(state["magic_map"], dict):
        state["magic_map"] = {}
    if "strategies" not in state or not isinstance(state["strategies"], dict):
        state["strategies"] = {}
    return state


def _assign_unique_magic(sid, state):
    """Asigna y persiste un Magic Number determinista y sin colisiones por estrategia."""
    magic_map = state.setdefault("magic_map", {})
    existing = magic_map.get(sid)
    if existing is None:
        existing = state.get("strategies", {}).get(sid, {}).get("magic_number")
    if isinstance(existing, int) and existing >= 1000:
        magic_map[sid] = existing
        return existing

    used = {int(v) for k, v in magic_map.items() if k != sid and isinstance(v, (int, float))}
    for k, v in state.get("strategies", {}).items():
        if k != sid and isinstance(v, dict) and isinstance(v.get("magic_number"), (int, float)):
            used.add(int(v["magic_number"]))

    candidate = (zlib.crc32(sid.encode("utf-8")) & 0x7FFFFFFF)
    if candidate < 1000:
        candidate += 1000
    while candidate in used:
        candidate = (candidate + 1) & 0x7FFFFFFF
        if candidate < 1000:
            candidate = 1000

    magic_map[sid] = candidate
    return candidate


def _ensure_strat_entry(state, strat):
    sid = strat["strategy_id"]
    magic = _assign_unique_magic(sid, state)
    if sid not in state["strategies"]:
        state["strategies"][sid] = {
            "strategy_id": sid,
            "magic_number": magic,
            "asset": strat["asset"],
            "timeframe": strat["timeframe"],
            "desk_mode": strat["desk_mode"],
            "virtual_base": INITIAL_POOL_EQUITY,
            "equity": INITIAL_POOL_EQUITY,
            "pnl_usd": 0.0,
            "roi_pct": 0.0,
            "trades": 0,
            "wins": 0,
            "losses": 0,
            "win_rate": 0.0,
            "gross_win": 0.0,
            "gross_loss": 0.0,
            "profit_factor": 0.0,
            "peak_equity": INITIAL_POOL_EQUITY,
            "max_dd_pct": 0.0,
            "open_position": None,
            "closed_trades": [],
            "last_signal": "HOLD",
            "last_eval_utc": None,
        }
    else:
        state["strategies"][sid]["magic_number"] = magic
    return state["strategies"][sid]


def _record_closed_trade(entry, exit_price, pnl_usd, exit_reason, now_iso, fees_usd=0.0):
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

    risk_usd = float(pos.get("risk_usd") or (INITIAL_POOL_EQUITY * RISK_PCT))
    entry["closed_trades"].append({
        "direction": pos["direction"],
        "symbol": pos.get("symbol"),
        "venue": pos.get("venue"),
        "lots": pos.get("lots"),
        "entry_price": pos["entry_price"],
        "exit_price": exit_price,
        "sl_price": pos.get("sl_price"),
        "tp_price": pos.get("tp_price"),
        "entry_time": pos["entry_time"],
        "exit_time": now_iso,
        "risk_usd": round(risk_usd, 2),
        "fees_usd": round(float(fees_usd or 0.0), 2),
        "pnl_usd": round(pnl_usd, 2),
        "r_mult": round(pnl_usd / max(risk_usd, 1e-6), 2),
        "exit_reason": exit_reason,
        "ticket": pos.get("ticket"),
        "magic_number": entry.get("magic_number"),
    })
    # Keep last 200 closed trades per strategy in state file
    entry["closed_trades"] = entry["closed_trades"][-200:]
    entry["open_position"] = None


def _compute_mt5_lots(sym_info, sl_dist, risk_usd=1000.0):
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


def _apply_libro_a_to_item(item, la):
    if not isinstance(item, dict) or not isinstance(la, dict):
        return False
    item["magic_number"] = la.get("magic_number")
    item["book_a_equity"] = la["equity"]
    item["book_a_roi_pct"] = la["roi_pct"]
    item["book_a_trades"] = la["trades"]
    item["book_a_win_rate"] = la["win_rate"]
    item["book_a_pf"] = la["profit_factor"]
    item["book_a_max_dd_pct"] = la.get("max_dd_pct", 0.0)
    item["book_a_last_signal"] = la.get("last_signal", "HOLD")
    item["book_a_open_position"] = la.get("open_position")
    if la.get("trades", 0) > 0 or la.get("open_position") is not None:
        item["individual_equity_usd"] = la["equity"]
        item["individual_roi_pct"] = la["roi_pct"]
        ind_b = item.get("individual_book")
        if not isinstance(ind_b, dict):
            ind_b = {}
            item["individual_book"] = ind_b
        ind_b["initial_balance"] = la.get("virtual_base", INITIAL_POOL_EQUITY)
        ind_b["equity_usd"] = la["equity"]
        ind_b["current_equity"] = la["equity"]
        ind_b["net_pnl_usd"] = la.get("pnl_usd", round(la["equity"] - la.get("virtual_base", INITIAL_POOL_EQUITY), 2))
        ind_b["net_roi_pct"] = la["roi_pct"]
        ind_b["trades_count"] = la["trades"]
        ind_b["max_dd_pct"] = la.get("max_dd_pct", 0.0)
    return True


def _sync_strategy_list(lst, strat_map):
    changed = False
    if isinstance(lst, list):
        for item in lst:
            sid = item.get("strategy_id") or item.get("id")
            if sid in strat_map:
                if _apply_libro_a_to_item(item, strat_map[sid]):
                    changed = True
    return changed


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
            for list_key in ("strategies_ab", "strategies_ab_comparison", "certified_16_strategies"):
                if _sync_strategy_list(data.get(list_key), strat_map):
                    changed = True

            if isinstance(data.get("regime_orchestrator"), dict):
                ro = data["regime_orchestrator"]
                for list_key in ("strategies_ab", "strategies_ab_comparison"):
                    if _sync_strategy_list(ro.get(list_key), strat_map):
                        changed = True

            for branch_key in ("capital_propio", "prop_firm"):
                if isinstance(data.get(branch_key), dict):
                    if _sync_strategy_list(data[branch_key].get("active_strategies"), strat_map):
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
        mt5_equity = float(mt5_acc["account"].get("equity") or mt5_acc["account"].get("balance") or INITIAL_POOL_EQUITY)
        pos_res = mt5_get("/positions", {"account": LIBRO_A_ACCOUNT})
        for p in pos_res.get("positions", []):
            open_tickets[int(p["ticket"])] = p
        print(f"  [MT5 #{LIBRO_A_ACCOUNT}] Online | Balance: {mt5_acc['account'].get('balance')} | Equity: {mt5_equity} | Risk 0.1%: ${mt5_equity * RISK_PCT:,.2f} | Open Pos: {len(open_tickets)}")
    else:
        mt5_equity = float(state.get("mt5_account_info", {}).get("equity") or INITIAL_POOL_EQUITY)
        print(f"  [MT5 #{LIBRO_A_ACCOUNT}] Offline/Unavailable: {mt5_acc.get('message')}")

    tradfi_risk_usd = round(max(mt5_equity * RISK_PCT, 1.0), 2)
    crypto_pool_equity = float(state.get("crypto_pool_equity", INITIAL_POOL_EQUITY))
    crypto_risk_usd = round(max(crypto_pool_equity * RISK_PCT, 1.0), 2)
    state["current_tradfi_risk_usd"] = tradfi_risk_usd
    state["current_crypto_risk_usd"] = crypto_risk_usd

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
                    if reason == "SIGNAL_EXIT":
                        q_exit = hl_get_l1_quote(asset, cl)
                        exit_px = q_exit["bid"] if d_dir == "BUY" else q_exit["ask"]
                    raw_r = mult * (exit_px - pos["entry_price"]) / r_dist
                    trade_risk = float(pos.get("risk_usd") or crypto_risk_usd)
                    qty = float(pos.get("lots") or (trade_risk / max(r_dist, 1e-6)))
                    notional = qty * float(pos["entry_price"])
                    hl_taker_fee = round(max(notional * 0.0007, trade_risk * 0.04), 2)
                    pnl_usd = (raw_r * trade_risk) - hl_taker_fee
                    state["crypto_pool_equity"] = round(float(state.get("crypto_pool_equity", INITIAL_POOL_EQUITY)) + pnl_usd, 2)
                    crypto_risk_usd = round(max(state["crypto_pool_equity"] * RISK_PCT, 1.0), 2)
                    state["current_crypto_risk_usd"] = crypto_risk_usd
                    _record_closed_trade(entry, exit_px, pnl_usd, reason, now_iso, fees_usd=hl_taker_fee)
                    _append_hl_trade_history({
                        "source": "LIBRO_A_MASSIVE",
                        "trade_id": pos.get("ticket"),
                        "strategy": sid,
                        "strategy_id": sid,
                        "magic_number": entry.get("magic_number"),
                        "symbol": f"{asset}-PERP",
                        "direction": "LONG" if d_dir == "BUY" else "SHORT",
                        "venue": "HYPERLIQUID_L1_DEX",
                        "entry_time": pos["entry_time"],
                        "exit_time": now_iso,
                        "entry_price": pos["entry_price"],
                        "exit_price": exit_px,
                        "sl_price": sl_p,
                        "tp_price": tp_p,
                        "qty": qty,
                        "size_usdc": round(notional, 2),
                        "fees": hl_taker_fee,
                        "pnl_usdc": round(pnl_usd, 2),
                        "pnl_usd": round(pnl_usd, 2),
                        "reason": reason,
                    })
                    closed_count += 1
                    print(f"  [CLOSED HL L1] {sid} ({asset}) | {reason} | PnL: ${pnl_usd:.2f} | Fee=${hl_taker_fee:.2f} (Riesgo=${trade_risk:.2f})")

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
                    lots = _compute_mt5_lots(sinfo, sl_dist, tradfi_risk_usd)
                    if sig == "BUY":
                        sl_p = round(px - sl_dist, digits)
                        tp_p = round(px + tp_dist, digits)
                    else:
                        sl_p = round(px + sl_dist, digits)
                        tp_p = round(px - tp_dist, digits)
                    magic = entry["magic_number"]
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
                            "venue": "MT5_ICMARKETS",
                            "lots": lots,
                            "risk_usd": tradfi_risk_usd,
                            "magic_number": magic,
                            "entry_price": px,
                            "sl_price": sl_p,
                            "tp_price": tp_p,
                            "entry_time": now_iso,
                            "ticket": tkt,
                            "reason": sig_res["reason"],
                        }
                        opened_count += 1
                        print(f"  [OPEN MT5] {sid} (magic={magic}) -> {sig} {lots} {mt5_sym} @ {px:.4f} | SL={sl_p} TP={tp_p} | Risk=${tradfi_risk_usd:.2f} | Ticket={tkt}")
                    else:
                        # E.g. Market closed on weekend (retcode 10018) -> graceful skip
                        pass

            elif is_crypto:
                quote = hl_get_l1_quote(asset, px)
                exec_px = quote["ask"] if sig == "BUY" else quote["bid"]
                sl_p = round(exec_px - sl_dist if sig == "BUY" else exec_px + sl_dist, 6)
                tp_p = round(exec_px + tp_dist if sig == "BUY" else exec_px - tp_dist, 6)
                qty = round(crypto_risk_usd / max(sl_dist, 1e-6), 6)
                magic = entry["magic_number"]
                hl_order_id = f"HL-{magic}-{int(datetime.datetime.now(datetime.timezone.utc).timestamp())}"
                entry["open_position"] = {
                    "direction": sig,
                    "symbol": f"{quote['coin']}-PERP",
                    "venue": "HYPERLIQUID_L1_DEX",
                    "lots": qty,
                    "risk_usd": crypto_risk_usd,
                    "magic_number": magic,
                    "entry_price": round(exec_px, 6),
                    "sl_price": sl_p,
                    "tp_price": tp_p,
                    "spread_bps": quote["spread_bps"],
                    "quote_source": quote["source"],
                    "entry_time": now_iso,
                    "ticket": hl_order_id,
                    "reason": sig_res["reason"],
                }
                opened_count += 1
                print(f"  [OPEN HL L1] {sid} (magic={magic}) -> {sig} {qty} {quote['coin']}-PERP @ {exec_px:.4f} (spread={quote['spread_bps']}bps) | SL={sl_p:.4f} TP={tp_p:.4f} | ID={hl_order_id}")

    os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
    with open(STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)

    sync_dashboard_states(state)
    print(f"[{now_iso}] Ciclo Libro A completado: {opened_count} abiertas, {closed_count} cerradas.")


if __name__ == "__main__":
    run_cycle()
