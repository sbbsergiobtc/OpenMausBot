#!/usr/bin/env python3
"""
Libro A Massive Forward Test Daemon (Cuenta MT5 #53149480 + Crypto 24/7)
Evalua TODAS las estrategias auditadas individualmente en tiempo real
con riesgo dinamico del 0.1% del equity vivo por trade (efecto compuesto)
y Magic Number unico persistido por estrategia.
"""
import argparse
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
from jev.hl_testnet_client import (
    get_testnet_state,
    open_testnet_market,
    close_testnet_market,
    ensure_testnet_subaccounts,
)

MT5_URL = "http://127.0.0.1:8001"
LIBRO_A_ACCOUNT = "53149480"
RISK_PCT = 0.001  # 0.1% del pool agregado ($1M) por trade en MT5/Pool
INDIVIDUAL_RISK_PCT = 0.01  # 1.0% en el libro individual ($1,000) para paridad 1:1 con backtest
INITIAL_POOL_EQUITY = 1000000.0
STRAT_VIRTUAL_BASE = 1000.0
TESTNET_TITULAR_STRATS = {"STRAT-20261024-028", "CAP-20261107-001", "CAP-20261107-002"}
TESTNET_TITULAR_ALLOCATION_USD = 500.0
TESTNET_RISK_PCT = 0.01  # 1.0% sobre 500 USDC = $5.00 por trade
TESTNET_MAX_DD_PCT = 5.0  # Kill-Switch inmediato si cae >= 5% desde 500 USDC (<= $475.00)
TESTNET_MIN_EQUITY_USD = round(TESTNET_TITULAR_ALLOCATION_USD * (1.0 - TESTNET_MAX_DD_PCT / 100.0), 2)
STATE_PATH = "/root/AlgrokQuant/data/paper_trades/libro_a_massive_state.json"
ORCH_PATH = "/root/AlgrokQuant/data/paper_trades/regime_orchestrator_state.json"
PFT_PATH = "/root/AlgrokQuant/data/paper_trades/prop_firm_forward_test_state.json"
HL_TRADES_HISTORY_PATH = "/root/AlgrokQuant/data/paper_trades/trades_history.json"


def mt5_get(endpoint, params=None):
    last_err = "unknown error"
    for attempt in range(2):
        try:
            r = requests.get(f"{MT5_URL}{endpoint}", params=params or {}, timeout=15)
            return r.json()
        except Exception as e:
            last_err = str(e)
            if attempt == 0:
                time.sleep(0.5)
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


_FUNDING_CACHE = {"ts": 0.0, "rates": {}}


def hl_get_funding_rate(asset):
    """Obtiene el funding rate horario real vigente en Hyperliquid L1 DEX (cache 5 min)."""
    clean_asset = str(asset or "").upper().split("/")[0].replace("-PERP", "").strip()
    now_t = time.time()
    if (now_t - _FUNDING_CACHE["ts"]) < 300.0 and clean_asset in _FUNDING_CACHE["rates"]:
        return _FUNDING_CACHE["rates"][clean_asset]
    try:
        r = requests.post(
            "https://api.hyperliquid.xyz/info",
            json={"type": "metaAndAssetCtxs"},
            timeout=6,
        )
        if r.status_code == 200:
            payload = r.json()
            if isinstance(payload, list) and len(payload) >= 2:
                universe = [u.get("name") for u in (payload[0].get("universe") or [])]
                ctxs = payload[1] or []
                rates = {}
                for idx, name in enumerate(universe):
                    if name and idx < len(ctxs):
                        try:
                            rates[str(name).upper()] = float(ctxs[idx].get("funding") or 0.0)
                        except Exception:
                            pass
                if rates:
                    _FUNDING_CACHE["ts"] = now_t
                    _FUNDING_CACHE["rates"] = rates
                    if clean_asset in rates:
                        return rates[clean_asset]
    except Exception:
        pass
    return _FUNDING_CACHE["rates"].get(clean_asset, 0.0000125)


from jev.json_io import atomic_write_json as _atomic_write_json, safe_read_json as _safe_read_json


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
        _atomic_write_json(HL_TRADES_HISTORY_PATH, hist)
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
            "virtual_base": STRAT_VIRTUAL_BASE,
            "equity": STRAT_VIRTUAL_BASE,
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
            "peak_equity": STRAT_VIRTUAL_BASE,
            "max_dd_pct": 0.0,
            "open_position": None,
            "closed_trades": [],
            "last_signal": "HOLD",
            "last_eval_utc": None,
        }
    else:
        ent = state["strategies"][sid]
        ent["magic_number"] = magic
        for k_def, v_def in (("trades", 0), ("wins", 0), ("losses", 0), ("win_rate", 0.0), ("profit_factor", 0.0), ("gross_win", 0.0), ("gross_loss", 0.0)):
            ent.setdefault(k_def, v_def)
    return state["strategies"][sid]


def _record_closed_trade(
    entry,
    exit_price,
    pnl_usd,
    exit_reason,
    now_iso,
    fees_usd=0.0,
    direct_testnet=False,
    funding_usd=0.0,
    ref_exit_price=None,
):
    pos = entry["open_position"]
    if not pos:
        return
    base_eq = float(entry.get("virtual_base") or STRAT_VIRTUAL_BASE)
    if direct_testnet:
        strat_risk = round(float(pos.get("risk_usd") or (TESTNET_TITULAR_ALLOCATION_USD * TESTNET_RISK_PCT)), 2)
        raw_risk = strat_risk
        strat_pnl = round(float(pnl_usd), 2)
        strat_fee = round(float(fees_usd or 0.0), 2)
        strat_funding = round(float(funding_usd or 0.0), 4)
    else:
        if base_eq > 5000.0:
            base_eq = STRAT_VIRTUAL_BASE
            entry["virtual_base"] = STRAT_VIRTUAL_BASE
        raw_risk = float(pos.get("risk_usd") or (INITIAL_POOL_EQUITY * RISK_PCT))
        strat_risk = round(max(float(entry.get("equity") or base_eq) * INDIVIDUAL_RISK_PCT, 0.10), 4)
        scale = strat_risk / max(raw_risk, 1e-6)
        strat_pnl = round(float(pnl_usd) * scale, 2)
        strat_fee = round(float(fees_usd or 0.0) * scale, 2)
        strat_funding = round(float(funding_usd or 0.0) * scale, 4)

    sig_px = float(pos.get("signal_price") or pos["entry_price"])
    en_px = float(pos["entry_price"])
    ex_px = float(exit_price)
    d_mult = 1.0 if str(pos.get("direction") or "BUY").upper() == "BUY" else -1.0
    entry_slip_bps = round(((en_px - sig_px) / max(sig_px, 1e-9)) * 10000.0 * d_mult, 2)
    er_u = str(exit_reason or "").upper()
    if "SL" in er_u and "TP" not in er_u and pos.get("sl_price"):
        ref_ex = float(pos["sl_price"])
    elif "TP" in er_u and "SL" not in er_u and pos.get("tp_price"):
        ref_ex = float(pos["tp_price"])
    else:
        ref_ex = float(ref_exit_price or ex_px)
    exit_slip_bps = round(((ref_ex - ex_px) / max(ref_ex, 1e-9)) * 10000.0 * d_mult, 2)
    sl_d = max(abs(en_px - float(pos.get("sl_price") or en_px)), 1e-9)
    exit_slip_r = round(((ref_ex - ex_px) / sl_d) * d_mult, 3)

    entry["trades"] += 1
    entry["pnl_usd"] = round(float(entry.get("pnl_usd") or 0.0) + strat_pnl, 2)
    entry["pool_pnl_usd"] = round(float(entry.get("pool_pnl_usd") or 0.0) + float(pnl_usd), 2)
    entry["equity"] = round(base_eq + entry["pnl_usd"], 2)
    entry["roi_pct"] = round((entry["pnl_usd"] / base_eq) * 100.0, 2)

    if strat_pnl > 0:
        entry["wins"] += 1
        entry["gross_win"] = round(float(entry.get("gross_win") or 0.0) + strat_pnl, 2)
    else:
        entry["losses"] += 1
        entry["gross_loss"] = round(float(entry.get("gross_loss") or 0.0) + abs(strat_pnl), 2)

    entry["win_rate"] = round((entry["wins"] / entry["trades"]) * 100.0, 2) if entry["trades"] > 0 else 0.0
    if entry["gross_loss"] > 0:
        entry["profit_factor"] = round(entry["gross_win"] / entry["gross_loss"], 2)
    elif entry["gross_win"] > 0:
        entry["profit_factor"] = 99.0

    peak_eq = float(entry.get("peak_equity") or base_eq)
    if peak_eq > 5000.0 or (direct_testnet and peak_eq > 500.0):
        peak_eq = base_eq
    if entry["equity"] > peak_eq:
        peak_eq = entry["equity"]
    entry["peak_equity"] = peak_eq
    dd = ((peak_eq - entry["equity"]) / peak_eq) * 100.0 if peak_eq > 0 else 0.0
    if dd > float(entry.get("max_dd_pct") or 0.0):
        entry["max_dd_pct"] = round(dd, 2)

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
        "risk_usd": round(strat_risk, 2),
        "fees_usd": strat_fee,
        "funding_usd": strat_funding,
        "signal_price": round(sig_px, 6),
        "entry_slippage_bps": entry_slip_bps,
        "exit_slippage_bps": exit_slip_bps,
        "exit_slippage_r": exit_slip_r,
        "execution_mode": pos.get("execution_mode", "STANDARD"),
        "pnl_usd": strat_pnl,
        "pool_pnl_usd": round(float(pnl_usd), 2),
        "r_mult": round(float(pnl_usd) / max(raw_risk, 1e-6), 2),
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
    eq_v = la.get("equity", la.get("virtual_base", STRAT_VIRTUAL_BASE))
    roi_v = la.get("roi_pct", 0.0)
    tr_v = la.get("trades", 0)
    wr_v = la.get("win_rate", 0.0)
    pf_v = la.get("profit_factor", 0.0)
    item["magic_number"] = la.get("magic_number")
    item["book_a_equity"] = eq_v
    item["book_a_roi_pct"] = roi_v
    item["book_a_trades"] = tr_v
    item["book_a_win_rate"] = wr_v
    item["book_a_pf"] = pf_v
    item["book_a_max_dd_pct"] = la.get("max_dd_pct", 0.0)
    item["book_a_last_signal"] = la.get("last_signal", "HOLD")
    item["book_a_open_position"] = la.get("open_position")
    if tr_v > 0 or la.get("open_position") is not None:
        item["individual_equity_usd"] = eq_v
        item["individual_roi_pct"] = roi_v
        ind_b = item.get("individual_book")
        if not isinstance(ind_b, dict):
            ind_b = {}
            item["individual_book"] = ind_b
        ind_b["initial_balance"] = la.get("virtual_base", STRAT_VIRTUAL_BASE)
        ind_b["equity_usd"] = eq_v
        ind_b["current_equity"] = eq_v
        ind_b["net_pnl_usd"] = la.get("pnl_usd", round(eq_v - la.get("virtual_base", STRAT_VIRTUAL_BASE), 2))
        ind_b["net_roi_pct"] = roi_v
        ind_b["trades_count"] = tr_v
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
            data = _safe_read_json(path, default=None, retries=4, delay=0.05)
            if not isinstance(data, dict):
                continue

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
                _atomic_write_json(path, data)
        except Exception as e:
            print(f"[WARN] Error syncing {path}: {e}")


def _find_latest_close_fill(tn_state, asset, entry_time_iso=""):
    """Busca el fill de cierre más reciente en Hyperliquid Testnet para un activo."""
    if not isinstance(tn_state, dict):
        return {}
    clean_coin = str(asset or "").upper().split("/")[0].replace("-PERP", "").strip()
    for fl in tn_state.get("recent_fills") or []:
        fl_coin = str(fl.get("coin") or fl.get("symbol") or "").upper().split("-")[0].strip()
        if fl_coin != clean_coin:
            continue
        dir_label = str(fl.get("dir_label") or "")
        if not dir_label.startswith("Close") and float(fl.get("closed_pnl") or 0.0) == 0.0:
            continue
        ts = str(fl.get("timestamp") or "")
        if entry_time_iso and ts and ts < entry_time_iso:
            continue
        return fl
    return {}


def run_cycle(data_cache=None, sync_disk=True, quiet=False):
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
    state = load_state()
    state["last_run_utc"] = now_iso

    strategies = load_all_audited_strategies()
    active_sids = {s["strategy_id"] for s in strategies}
    pruned_sids = [
        sid for sid in list(state.get("strategies", {}).keys())
        if sid not in active_sids
    ]
    for sid in pruned_sids:
        state["strategies"].pop(sid, None)
        state.get("magic_map", {}).pop(sid, None)
    if pruned_sids:
        sync_disk = True
        print(f"  [PURGE] Podadas {len(pruned_sids)} estrategias no aprobadas/obsoletas de Libro A.")
    if not quiet:
        print(f"[{now_iso}] Libro A Massive Daemon: {len(strategies)} estrategias auditadas cargadas.")

    tn_state = {}
    hl_live_positions_by_coin = {}
    hl_sub_by_coin = {}
    try:
        tn_res = get_testnet_state(max_age_sec=0.0)
        if isinstance(tn_res, dict) and tn_res.get("connected"):
            tn_state = tn_res
            for p in tn_state.get("open_positions") or []:
                c = str(p.get("coin") or "").upper()
                if c:
                    hl_live_positions_by_coin[c] = p
            for sub in (tn_state.get("subaccounts") or {}).values():
                c = str(sub.get("coin") or "").upper()
                if c:
                    hl_sub_by_coin[c] = sub
    except Exception as e:
        print(f"  [WARN] HL Testnet pre-reconciliation error: {e}")

    # Check MT5 Bridge & 53149480 account (max_age=15 avoids thrashing login during forward_test sync)
    has_open_tradfi = any(
        isinstance(_sd.get("open_position"), dict) and str(_sd.get("asset") or "").upper() not in CRYPTO_ASSETS
        for _sd in (state.get("strategies") or {}).values()
    )
    mt5_acc = mt5_get("/account", {"account": LIBRO_A_ACCOUNT, "max_age": 15})
    mt5_online = mt5_acc.get("status") == "ok"
    open_tickets = {}
    sym_info_cache = {}

    if mt5_online:
        state["mt5_account_info"] = mt5_acc["account"]
        mt5_equity = float(mt5_acc["account"].get("equity") or mt5_acc["account"].get("balance") or INITIAL_POOL_EQUITY)
        if has_open_tradfi or sync_disk:
            pos_res = mt5_get("/positions", {"account": LIBRO_A_ACCOUNT})
            for p in pos_res.get("positions", []):
                open_tickets[int(p["ticket"])] = p
        if not quiet:
            print(f"  [MT5 #{LIBRO_A_ACCOUNT}] Online | Balance: {mt5_acc['account'].get('balance')} | Equity: {mt5_equity} | Risk 0.1%: ${mt5_equity * RISK_PCT:,.2f} | Open Pos: {len(open_tickets)}")
    else:
        mt5_equity = float(state.get("mt5_account_info", {}).get("equity") or INITIAL_POOL_EQUITY)
        if not quiet:
            print(f"  [MT5 #{LIBRO_A_ACCOUNT}] Offline/Unavailable: {mt5_acc.get('message')}")

    tradfi_risk_usd = round(max(mt5_equity * RISK_PCT, 1.0), 2)
    crypto_pool_equity = float(state.get("crypto_pool_equity", INITIAL_POOL_EQUITY))
    crypto_risk_usd = round(max(crypto_pool_equity * RISK_PCT, 1.0), 2)
    state["current_tradfi_risk_usd"] = tradfi_risk_usd
    state["current_crypto_risk_usd"] = crypto_risk_usd

    if data_cache is None:
        data_cache = MarketDataCache()
    opened_count = 0
    closed_count = 0

    for strat in strategies:
        sid = strat["strategy_id"]
        asset = strat["asset"]
        entry = _ensure_strat_entry(state, strat)
        entry["last_eval_utc"] = now_iso

        is_crypto = asset in CRYPTO_ASSETS
        is_titular = sid in TESTNET_TITULAR_STRATS
        mt5_sym = ASSET_TO_MT5.get(asset)

        pos = entry["open_position"]

        # 1. Fetch candles & evaluate signal en su temporalidad real
        df = data_cache.get_candles(
            asset,
            strat["timeframe"],
            use_testnet_feed=is_titular,
            ttl_override=3.0 if is_titular else 8.0,
        )
        open_dir = pos.get("direction") if isinstance(pos, dict) else None
        sig_res = evaluate_strategy_signal(strat, df, open_direction=open_dir)
        sig = sig_res["signal"]
        entry["last_signal"] = sig

        # 2. Check existing open position & Kill-Switch del 5% en tiempo real
        sub_info = hl_sub_by_coin.get(asset, {}) if is_titular else {}
        sub_eq = float(sub_info.get("equity") or 0.0) if is_titular else 0.0
        if is_titular:
            entry["virtual_base"] = TESTNET_TITULAR_ALLOCATION_USD
            entry["timeframe"] = strat["timeframe"]
            if sub_eq < 20.0:
                sub_eq = float(entry.get("equity") or TESTNET_TITULAR_ALLOCATION_USD)
                if sub_eq <= 0 or sub_eq > 1500.0:
                    sub_eq = TESTNET_TITULAR_ALLOCATION_USD
            else:
                entry["equity"] = round(sub_eq, 2)
                entry["pnl_usd"] = round(sub_eq - TESTNET_TITULAR_ALLOCATION_USD, 2)
                entry["roi_pct"] = round((entry["pnl_usd"] / TESTNET_TITULAR_ALLOCATION_USD) * 100.0, 2)

            # Kill-Switch 5% en tiempo real con cierre inmediato
            if tn_state.get("connected") and sub_eq <= TESTNET_MIN_EQUITY_USD:
                if entry.get("status") != "KILL_SWITCH_5PCT_PAUSED":
                    print(f"  [HL KILL-SWITCH 5%] {sid} ({asset}) activado: equity=${sub_eq:.2f} <= ${TESTNET_MIN_EQUITY_USD:.2f}")
                entry["status"] = "KILL_SWITCH_5PCT_PAUSED"
                if asset in hl_live_positions_by_coin or pos is not None:
                    tn_kill = close_testnet_market(asset, sz=pos.get("testnet_sz") if pos else None)
                    print(f"  [HL KILL-SWITCH CLOSE] {sid} ({asset}) -> {tn_kill}")
                    tn_after = get_testnet_state(max_age_sec=0.0) or tn_state
                    after_sub = next((s for s in (tn_after.get("subaccounts") or {}).values() if str(s.get("coin") or "").upper() == asset), {})
                    after_eq = float(after_sub.get("equity") or sub_eq)
                    if pos is not None:
                        close_fill = _find_latest_close_fill(tn_after, asset, pos.get("entry_time", ""))
                        exit_px = float(tn_kill.get("avg_px") or close_fill.get("price") or sig_res.get("price") or pos["entry_price"])
                        real_net_pnl = float(close_fill.get("net_pnl_usd") or 0.0)
                        fill_fee = float(close_fill.get("fee_usd") or 0.0)
                        _record_closed_trade(
                            entry, exit_px, real_net_pnl, "KILL_SWITCH_5PCT_CLOSE", now_iso,
                            fees_usd=fill_fee, direct_testnet=True,
                        )
                        _append_hl_trade_history({
                            "source": "LIBRO_A_MASSIVE",
                            "trade_id": pos.get("ticket"),
                            "strategy": sid,
                            "strategy_id": sid,
                            "magic_number": entry.get("magic_number"),
                            "symbol": f"{asset}-PERP",
                            "direction": "LONG" if pos["direction"] == "BUY" else "SHORT",
                            "venue": "HYPERLIQUID_TESTNET",
                            "subaccount": pos.get("subaccount") or sub_info.get("name"),
                            "entry_time": pos["entry_time"],
                            "exit_time": now_iso,
                            "entry_price": pos["entry_price"],
                            "exit_price": exit_px,
                            "sl_price": pos.get("sl_price"),
                            "tp_price": pos.get("tp_price"),
                            "qty": pos.get("lots"),
                            "size_usdc": round(float(pos.get("lots") or 0.0) * float(pos["entry_price"]), 2),
                            "fees": round(fill_fee, 4),
                            "pnl_usdc": round(real_net_pnl, 4),
                            "pnl_usd": round(real_net_pnl, 4),
                            "reason": "KILL_SWITCH_5PCT_CLOSE",
                        })
                    entry["equity"] = round(after_eq, 2)
                    entry["pnl_usd"] = round(after_eq - TESTNET_TITULAR_ALLOCATION_USD, 2)
                    entry["roi_pct"] = round((entry["pnl_usd"] / TESTNET_TITULAR_ALLOCATION_USD) * 100.0, 2)
                    entry["open_position"] = None
                    hl_live_positions_by_coin.pop(asset, None)
                    closed_count += 1
                continue

        if pos is not None:
            if not is_crypto and pos.get("ticket"):
                tkt = int(pos["ticket"])
                if mt5_online and tkt not in open_tickets:
                    # Closed on MT5 (SL or TP hit!)
                    hist = mt5_get("/position_history", {"position_id": tkt, "account": LIBRO_A_ACCOUNT})
                    deals = hist.get("deals", [])
                    total_profit = sum(float(d.get("profit", 0.0)) + float(d.get("swap", 0.0)) + float(d.get("commission", 0.0)) for d in deals)
                    exit_px = float(deals[-1].get("price", sig_res.get("price", pos["entry_price"]))) if deals else pos["entry_price"]
                    _record_closed_trade(entry, exit_px, total_profit, "MT5_SL_TP", now_iso, ref_exit_price=sig_res.get("price"))
                    closed_count += 1
                    print(f"  [CLOSED MT5] {sid} Ticket {tkt} | PnL: ${total_profit:.2f}")
                elif mt5_online and sig == "EXIT":
                    close_res = mt5_post("/close", {"ticket": tkt, "account": LIBRO_A_ACCOUNT})
                    if close_res.get("status") == "ok":
                        hist = mt5_get("/position_history", {"position_id": tkt, "account": LIBRO_A_ACCOUNT})
                        deals = hist.get("deals", [])
                        total_profit = sum(float(d.get("profit", 0.0)) + float(d.get("swap", 0.0)) + float(d.get("commission", 0.0)) for d in deals)
                        exit_px = float(deals[-1].get("price", sig_res.get("price", pos["entry_price"]))) if deals else sig_res.get("price", pos["entry_price"])
                        _record_closed_trade(entry, exit_px, total_profit, "SIGNAL_EXIT", now_iso, ref_exit_price=sig_res.get("price"))
                        closed_count += 1
                        print(f"  [EXIT MT5] {sid} Ticket {tkt} | PnL: ${total_profit:.2f}")
            elif is_crypto and is_titular:
                # Reconciliación real con Hyperliquid Testnet (sin cierres simulados por feeds externos)
                d_dir = pos["direction"]
                if tn_state.get("connected") and asset not in hl_live_positions_by_coin:
                    close_fill = _find_latest_close_fill(tn_state, asset, pos.get("entry_time", ""))
                    exit_px = float(close_fill.get("price") or sig_res.get("price") or pos["entry_price"])
                    real_net_pnl = float(close_fill.get("net_pnl_usd") or 0.0)
                    fill_fee = float(close_fill.get("fee_usd") or 0.0)
                    _record_closed_trade(
                        entry,
                        exit_px,
                        real_net_pnl,
                        "HL_NATIVE_SL_TP",
                        now_iso,
                        fees_usd=fill_fee,
                        direct_testnet=True,
                    )
                    entry["last_close_epoch"] = time.time()
                    if sub_info.get("equity") is not None and float(sub_info.get("equity") or 0.0) >= 20.0:
                        entry["equity"] = round(sub_eq, 2)
                        entry["pnl_usd"] = round(sub_eq - TESTNET_TITULAR_ALLOCATION_USD, 2)
                        entry["roi_pct"] = round((entry["pnl_usd"] / TESTNET_TITULAR_ALLOCATION_USD) * 100.0, 2)
                    _append_hl_trade_history({
                        "source": "LIBRO_A_MASSIVE",
                        "trade_id": pos.get("ticket"),
                        "strategy": sid,
                        "strategy_id": sid,
                        "magic_number": entry.get("magic_number"),
                        "symbol": f"{asset}-PERP",
                        "direction": "LONG" if d_dir == "BUY" else "SHORT",
                        "venue": "HYPERLIQUID_TESTNET",
                        "subaccount": pos.get("subaccount") or sub_info.get("name"),
                        "entry_time": pos["entry_time"],
                        "exit_time": now_iso,
                        "entry_price": pos["entry_price"],
                        "exit_price": exit_px,
                        "sl_price": pos.get("sl_price"),
                        "tp_price": pos.get("tp_price"),
                        "qty": pos.get("lots"),
                        "size_usdc": round(float(pos.get("lots") or 0.0) * float(pos["entry_price"]), 2),
                        "fees": round(fill_fee, 4),
                        "pnl_usdc": round(real_net_pnl, 4),
                        "pnl_usd": round(real_net_pnl, 4),
                        "reason": "HL_NATIVE_SL_TP",
                    })
                    closed_count += 1
                    print(f"  [HL NATIVE SL/TP RECONCILED] {sid} ({asset}) @ {exit_px} | Net PnL: ${real_net_pnl:.2f} | Fee: ${fill_fee:.2f}")
                elif sig == "EXIT" and tn_state.get("connected") and asset in hl_live_positions_by_coin:
                    tn_close = close_testnet_market(asset, sz=pos.get("testnet_sz"))
                    print(f"  [HL TESTNET CLOSE] {sid} ({asset}) -> {tn_close}")
                    if tn_close.get("ok"):
                        tn_after = get_testnet_state(max_age_sec=0.0) or tn_state
                        close_fill = _find_latest_close_fill(tn_after, asset, pos.get("entry_time", ""))
                        exit_px = float(tn_close.get("avg_px") or close_fill.get("price") or sig_res.get("price") or pos["entry_price"])
                        real_net_pnl = float(close_fill.get("net_pnl_usd") or 0.0)
                        fill_fee = float(close_fill.get("fee_usd") or 0.0)
                        _record_closed_trade(
                            entry,
                            exit_px,
                            real_net_pnl,
                            "SIGNAL_EXIT",
                            now_iso,
                            fees_usd=fill_fee,
                            direct_testnet=True,
                            ref_exit_price=sig_res.get("price"),
                        )
                        entry["last_close_epoch"] = time.time()
                        after_sub = next((s for s in (tn_after.get("subaccounts") or {}).values() if str(s.get("coin") or "").upper() == asset), {})
                        after_eq = float(after_sub.get("equity") or 0.0)
                        if after_eq >= 20.0:
                            entry["equity"] = round(after_eq, 2)
                            entry["pnl_usd"] = round(after_eq - TESTNET_TITULAR_ALLOCATION_USD, 2)
                            entry["roi_pct"] = round((entry["pnl_usd"] / TESTNET_TITULAR_ALLOCATION_USD) * 100.0, 2)
                        _append_hl_trade_history({
                            "source": "LIBRO_A_MASSIVE",
                            "trade_id": pos.get("ticket"),
                            "strategy": sid,
                            "strategy_id": sid,
                            "magic_number": entry.get("magic_number"),
                            "symbol": f"{asset}-PERP",
                            "direction": "LONG" if d_dir == "BUY" else "SHORT",
                            "venue": "HYPERLIQUID_TESTNET",
                            "subaccount": pos.get("subaccount") or sub_info.get("name"),
                            "entry_time": pos["entry_time"],
                            "exit_time": now_iso,
                            "entry_price": pos["entry_price"],
                            "exit_price": exit_px,
                            "sl_price": pos.get("sl_price"),
                            "tp_price": pos.get("tp_price"),
                            "qty": pos.get("lots"),
                            "size_usdc": round(float(pos.get("lots") or 0.0) * float(pos["entry_price"]), 2),
                            "fees": round(fill_fee, 4),
                            "pnl_usdc": round(real_net_pnl, 4),
                            "pnl_usd": round(real_net_pnl, 4),
                            "reason": "SIGNAL_EXIT",
                        })
                        closed_count += 1
            elif is_crypto and not df.empty:
                # Crypto 24/7 SL/TP/EXIT check usando cotización L1 en vivo (evita falsos SL con High/Low previos de la vela)
                cl = float(df["Close"].iloc[-1])
                q_live = hl_get_l1_quote(asset, cl)
                live_bid = float(q_live["bid"])
                live_ask = float(q_live["ask"])
                d_dir = pos["direction"]
                sl_p, tp_p = pos["sl_price"], pos["tp_price"]
                r_dist = max(abs(pos["entry_price"] - sl_p), 1e-8)
                exit_px, reason = None, None
                if d_dir == "BUY":
                    if live_bid <= sl_p: exit_px, reason = live_bid, "CRYPTO_SL"
                    elif live_bid >= tp_p: exit_px, reason = live_bid, "CRYPTO_TP"
                    elif sig == "EXIT": exit_px, reason = live_bid, "SIGNAL_EXIT"
                else:
                    if live_ask >= sl_p: exit_px, reason = live_ask, "CRYPTO_SL"
                    elif live_ask <= tp_p: exit_px, reason = live_ask, "CRYPTO_TP"
                    elif sig == "EXIT": exit_px, reason = live_ask, "SIGNAL_EXIT"
                if exit_px is not None:
                    mult = 1.0 if d_dir == "BUY" else -1.0
                    raw_r = mult * (exit_px - pos["entry_price"]) / r_dist
                    trade_risk = float(pos.get("risk_usd") or crypto_risk_usd)
                    qty = float(pos.get("lots") or (trade_risk / max(r_dist, 1e-6)))
                    notional = qty * float(pos["entry_price"])
                    hl_taker_fee = round(max(notional * 0.0007, trade_risk * 0.04), 2)
                    try:
                        en_dt = datetime.datetime.fromisoformat(str(pos["entry_time"]).replace("Z", "+00:00"))
                        ex_dt = datetime.datetime.fromisoformat(str(now_iso).replace("Z", "+00:00"))
                        hours_held = max(0.0, (ex_dt - en_dt).total_seconds() / 3600.0)
                    except Exception:
                        hours_held = 0.0
                    f_rate_hr = hl_get_funding_rate(asset)
                    f_sign = 1.0 if d_dir == "BUY" else -1.0
                    funding_cost_usd = round(f_sign * notional * f_rate_hr * hours_held, 4)
                    pnl_usd = (raw_r * trade_risk) - hl_taker_fee - funding_cost_usd
                    _record_closed_trade(
                        entry,
                        exit_px,
                        pnl_usd,
                        reason,
                        now_iso,
                        fees_usd=hl_taker_fee,
                        funding_usd=funding_cost_usd,
                        ref_exit_price=sig_res.get("price"),
                    )
                    if sig_res.get("bar_ts"):
                        entry["last_entry_bar_ts"] = f"{sig_res['bar_ts']}:{d_dir}"
                    last_ct = entry["closed_trades"][-1] if entry.get("closed_trades") else {}
                    strat_pnl = float(last_ct.get("pnl_usd", 0.0))
                    state["crypto_pool_equity"] = round(float(state.get("crypto_pool_equity", INITIAL_POOL_EQUITY)) + strat_pnl, 2)
                    crypto_risk_usd = round(max(state["crypto_pool_equity"] * RISK_PCT, 1.0), 2)
                    state["current_crypto_risk_usd"] = crypto_risk_usd
                    scale_1k = float(last_ct.get("risk_usd", 1.0)) / max(trade_risk, 1e-6)
                    if sid in TESTNET_TITULAR_STRATS:
                        tn_close = close_testnet_market(asset, sz=pos.get("testnet_sz"))
                        print(f"  [HL TESTNET CLOSE] {sid} ({asset}) -> {tn_close}")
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
                        "qty": round(qty * scale_1k, 6),
                        "size_usdc": round(notional * scale_1k, 2),
                        "fees": last_ct.get("fees_usd", round(hl_taker_fee * scale_1k, 2)),
                        "pnl_usdc": last_ct.get("pnl_usd", round(pnl_usd * scale_1k, 2)),
                        "pnl_usd": last_ct.get("pnl_usd", round(pnl_usd * scale_1k, 2)),
                        "pool_pnl_usd": round(pnl_usd, 2),
                        "reason": reason,
                    })
                    closed_count += 1
                    print(f"  [CLOSED HL L1] {sid} ({asset}) | {reason} | PnL: ${pnl_usd:.2f} | Fee=${hl_taker_fee:.2f} (Riesgo=${trade_risk:.2f})")

        # 3. Open new position if flat and signal is BUY or SELL (max 1 entry per closed bar across ALL venues)
        bar_ts = sig_res.get("bar_ts")
        sig_bar_key = f"{bar_ts}:{sig}" if bar_ts else None
        if entry["open_position"] is None and sig in ("BUY", "SELL") and "price" in sig_res:
            if sig_bar_key and sig_bar_key == entry.get("last_entry_bar_ts"):
                continue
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
                        mt5_fill_px = float((order_res.get("result") or {}).get("price") or px)
                        strat_open_risk = round(float(entry.get("equity") or STRAT_VIRTUAL_BASE) * RISK_PCT, 2)
                        entry["open_position"] = {
                            "direction": sig,
                            "symbol": mt5_sym,
                            "venue": "MT5_ICMARKETS",
                            "lots": lots,
                            "risk_usd": strat_open_risk,
                            "pool_risk_usd": tradfi_risk_usd,
                            "magic_number": magic,
                            "signal_price": round(float(px), 6),
                            "entry_price": round(mt5_fill_px, 6),
                            "sl_price": sl_p,
                            "tp_price": tp_p,
                            "entry_time": now_iso,
                            "ticket": tkt,
                            "reason": sig_res["reason"],
                        }
                        entry["last_entry_bar_ts"] = sig_bar_key
                        opened_count += 1
                        print(f"  [OPEN MT5] {sid} (magic={magic}) -> {sig} {lots} {mt5_sym} @ {px:.4f} | SL={sl_p} TP={tp_p} | Risk=${tradfi_risk_usd:.2f} | Ticket={tkt}")
                    else:
                        # E.g. Market closed on weekend (retcode 10018) -> graceful skip
                        pass

            elif is_crypto and is_titular:
                bar_ts = sig_res.get("bar_ts")
                sig_bar_key = f"{bar_ts}:{sig}" if bar_ts else None
                if asset in hl_live_positions_by_coin:
                    pass
                elif sig_bar_key and sig_bar_key == entry.get("last_entry_bar_ts"):
                    pass
                elif entry.get("status") == "KILL_SWITCH_5PCT_PAUSED" or sub_eq <= TESTNET_MIN_EQUITY_USD:
                    pass
                else:
                    tn_risk_usd = round(max(sub_eq * TESTNET_RISK_PCT, 1.5), 2)
                    tn_open = open_testnet_market(asset, sig == "BUY", risk_usd=tn_risk_usd, sl_dist=sl_dist, tp_dist=tp_dist)
                    print(f"  [HL TESTNET OPEN] {sid} ({asset}, tf={strat['timeframe']}, risk=${tn_risk_usd:.2f}) -> {tn_open}")
                    if tn_open.get("ok"):
                        exec_px = float(tn_open.get("avg_px") or px)
                        sl_p = tn_open.get("sl_px") or round(exec_px - sl_dist if sig == "BUY" else exec_px + sl_dist, 6)
                        tp_p = tn_open.get("tp_px") or round(exec_px + tp_dist if sig == "BUY" else exec_px - tp_dist, 6)
                        magic = entry["magic_number"]
                        hl_order_id = f"HL-{magic}-{int(datetime.datetime.now(datetime.timezone.utc).timestamp())}"
                        entry["open_position"] = {
                            "direction": sig,
                            "symbol": f"{asset}-PERP",
                            "venue": "HYPERLIQUID_TESTNET",
                            "subaccount": tn_open.get("subaccount"),
                            "subaccount_address": tn_open.get("subaccount_address"),
                            "routing_mode": tn_open.get("routing_mode"),
                            "lots": float(tn_open.get("total_sz") or 0.0),
                            "risk_usd": tn_risk_usd,
                            "magic_number": magic,
                            "signal_price": round(float(px), 6),
                            "execution_mode": tn_open.get("execution_mode", "TAKER_FALLBACK"),
                            "entry_price": round(exec_px, 6),
                            "sl_price": sl_p,
                            "tp_price": tp_p,
                            "entry_time": now_iso,
                            "ticket": hl_order_id,
                            "reason": sig_res["reason"],
                            "bar_ts": bar_ts,
                            "testnet_oid": tn_open.get("oid"),
                            "testnet_sz": tn_open.get("total_sz"),
                            "testnet_sl_oid": tn_open.get("sl_oid"),
                            "testnet_tp_oid": tn_open.get("tp_oid"),
                        }
                        entry["last_entry_bar_ts"] = sig_bar_key
                        hl_live_positions_by_coin[asset] = entry["open_position"]
                        opened_count += 1

            elif is_crypto:
                quote = hl_get_l1_quote(asset, px)
                exec_px = quote["ask"] if sig == "BUY" else quote["bid"]
                sl_p = round(exec_px - sl_dist if sig == "BUY" else exec_px + sl_dist, 6)
                tp_p = round(exec_px + tp_dist if sig == "BUY" else exec_px - tp_dist, 6)
                qty = round(crypto_risk_usd / max(sl_dist, 1e-6), 6)
                magic = entry["magic_number"]
                hl_order_id = f"HL-{magic}-{int(datetime.datetime.now(datetime.timezone.utc).timestamp())}"
                strat_open_risk = round(float(entry.get("equity") or STRAT_VIRTUAL_BASE) * RISK_PCT, 2)
                strat_lots = round(qty * (strat_open_risk / max(crypto_risk_usd, 1e-6)), 6)
                entry["open_position"] = {
                    "direction": sig,
                    "symbol": f"{quote['coin']}-PERP",
                    "venue": "HYPERLIQUID_L1_DEX",
                    "lots": strat_lots,
                    "risk_usd": strat_open_risk,
                    "pool_lots": qty,
                    "pool_risk_usd": crypto_risk_usd,
                    "magic_number": magic,
                    "signal_price": round(float(px), 6),
                    "execution_mode": "L1_QUOTED",
                    "entry_price": round(exec_px, 6),
                    "sl_price": sl_p,
                    "tp_price": tp_p,
                    "spread_bps": quote["spread_bps"],
                    "quote_source": quote["source"],
                    "entry_time": now_iso,
                    "ticket": hl_order_id,
                    "reason": sig_res["reason"],
                }
                entry["last_entry_bar_ts"] = sig_bar_key
                opened_count += 1
                print(f"  [OPEN HL L1] {sid} (magic={magic}) -> {sig} {qty} {quote['coin']}-PERP @ {exec_px:.4f} (spread={quote['spread_bps']}bps) | SL={sl_p:.4f} TP={tp_p:.4f} | ID={hl_order_id}")

    if sync_disk or opened_count > 0 or closed_count > 0:
        tracked = [
            _tr
            for _sd in (state.get("strategies") or {}).values()
            for _tr in (_sd.get("closed_trades") or [])
            if "entry_slippage_bps" in _tr or "exit_slippage_bps" in _tr
        ]
        by_v = {}
        for _tr in tracked:
            v = str(_tr.get("venue") or "UNKNOWN")
            b = by_v.setdefault(v, {"trades": 0, "entry_bps_sum": 0.0, "exit_bps_sum": 0.0, "funding_usd_sum": 0.0})
            b["trades"] += 1
            b["entry_bps_sum"] += float(_tr.get("entry_slippage_bps") or 0.0)
            b["exit_bps_sum"] += float(_tr.get("exit_slippage_bps") or 0.0)
            b["funding_usd_sum"] += float(_tr.get("funding_usd") or 0.0)
        for v, b in by_v.items():
            n_v = max(1, b["trades"])
            b["avg_entry_bps"] = round(b.pop("entry_bps_sum") / n_v, 2)
            b["avg_exit_bps"] = round(b.pop("exit_bps_sum") / n_v, 2)
            b["total_funding_usd"] = round(b.pop("funding_usd_sum"), 4)
        n_tr_sl = len(tracked)
        state["slippage_telemetry"] = {
            "tracked_trades": n_tr_sl,
            "avg_entry_slippage_bps": round(sum(float(t.get("entry_slippage_bps") or 0.0) for t in tracked) / max(1, n_tr_sl), 2) if n_tr_sl else 0.0,
            "avg_exit_slippage_bps": round(sum(float(t.get("exit_slippage_bps") or 0.0) for t in tracked) / max(1, n_tr_sl), 2) if n_tr_sl else 0.0,
            "avg_exit_slippage_r": round(sum(float(t.get("exit_slippage_r") or 0.0) for t in tracked) / max(1, n_tr_sl), 3) if n_tr_sl else 0.0,
            "worst_exit_slippage_r": round(max((float(t.get("exit_slippage_r") or 0.0) for t in tracked), default=0.0), 3),
            "total_funding_usd": round(sum(float(t.get("funding_usd") or 0.0) for t in tracked), 4),
            "by_venue": by_v,
        }
        _atomic_write_json(STATE_PATH, state)

        sync_dashboard_states(state)
        try:
            if not tn_state:
                tn_state = get_testnet_state(max_age_sec=0.0) or {}
            if isinstance(tn_state, dict) and tn_state.get("connected"):
                acc_path = "/root/AlgrokQuant/data/paper_trades/account_state.json"
                acc_data = {}
                if os.path.exists(acc_path):
                    with open(acc_path, "r", encoding="utf-8") as f:
                        acc_data = json.load(f)
                acc_data["balance"] = tn_state["balance"]
                acc_data["equity"] = tn_state["equity"]
                acc_data["withdrawable"] = tn_state["withdrawable"]
                acc_data["open_positions"] = tn_state["open_positions_count"]
                acc_data["realized_pnl"] = round(tn_state["balance"] - 1757.97, 2)
                acc_data["allocated_capital"] = 1500.0
                tn_closed = sum(
                    1
                    for _sd in (state.get("strategies") or {}).values()
                    for _tr in (_sd.get("closed_trades") or [])
                    if str(_tr.get("venue") or "").upper() == "HYPERLIQUID_TESTNET"
                )
                acc_data["total_trades"] = max(int(acc_data.get("total_trades") or 0), tn_closed)
                acc_data["subaccounts"] = tn_state.get("subaccounts", {})
                acc_data["address"] = tn_state["address"]
                acc_data["exchange"] = "hyperliquid_testnet_live"
                acc_data["updated_at"] = now_iso
                _atomic_write_json(acc_path, acc_data)
        except Exception as e:
            print(f"[WARN] HL Testnet state sync: {e}")
        try:
            ensure_testnet_subaccounts(min_interval_sec=0.0 if closed_count > 0 else 1800.0)
        except Exception as e:
            print(f"[WARN] HL Subaccounts check: {e}")

    if (not quiet) or opened_count > 0 or closed_count > 0:
        print(f"[{now_iso}] Ciclo Libro A completado: {opened_count} abiertas, {closed_count} cerradas.")
    return opened_count, closed_count


def main():
    parser = argparse.ArgumentParser(description="Libro A Real-Time Forward Test Daemon")
    parser.add_argument("--daemon", action="store_true", help="Ejecución continua en tiempo real")
    parser.add_argument("--interval", type=float, default=3.0, help="Intervalo en segundos entre ciclos")
    args = parser.parse_args()

    if not args.daemon:
        run_cycle(sync_disk=True, quiet=False)
        return

    print(f"[START] Libro A Real-Time Daemon iniciado (intervalo={args.interval}s)", flush=True)
    data_cache = MarketDataCache(ttl_sec=3.0)
    last_disk_sync = 0.0
    last_heartbeat = 0.0
    while True:
        t_start = time.time()
        try:
            do_sync = (t_start - last_disk_sync) >= 30.0
            do_heartbeat = (t_start - last_heartbeat) >= 60.0
            opened, closed = run_cycle(data_cache=data_cache, sync_disk=do_sync, quiet=(not do_heartbeat))
            if do_sync or opened > 0 or closed > 0:
                last_disk_sync = time.time()
            if do_heartbeat:
                last_heartbeat = time.time()
        except Exception as e:
            print(f"[ERROR] Ciclo Tiempo Real: {e}", flush=True)
        elapsed = time.time() - t_start
        sleep_s = max(0.5, args.interval - elapsed)
        time.sleep(sleep_s)


if __name__ == "__main__":
    main()
