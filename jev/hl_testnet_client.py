"""Cliente autenticado para Hyperliquid Testnet (consulta en vivo + ejecución real por subcuentas)."""
import datetime as _dt
import json
import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple

_ENV_PATH = "/root/AlgrokQuant/.env"
_SUBACCOUNTS_STATE_PATH = "/root/AlgrokQuant/data/paper_trades/hl_subaccounts.json"
_SZ_DECIMALS_DEFAULT = {"BTC": 5, "ETH": 4, "SOL": 2}
_TITULAR_BY_COIN = {
    "SOL": "STRAT-20261024-028",
    "BTC": "CAP-20261107-001",
    "ETH": "CAP-20261107-002",
}
_SUBACCOUNT_BY_COIN: Dict[str, Dict[str, Any]] = {
    "BTC": {
        "name": "ALGROK_BTC",
        "address": "0x73dd7aacf822eec60ce5d439ab19371224f59af8",
        "strategy_id": "CAP-20261107-001",
        "allocated_usd": 500.0,
    },
    "ETH": {
        "name": "ALGROK_ETH",
        "address": "0x80f598bd4b6ba66f3e8ddbc617728240ca815c5d",
        "strategy_id": "CAP-20261107-002",
        "allocated_usd": 500.0,
    },
    "SOL": {
        "name": "ALGROK_SOL",
        "address": "0xdbda84bae62b426077c1a2c506e53745754dac49",
        "strategy_id": "STRAT-20261024-028",
        "allocated_usd": 500.0,
    },
}
_STATE_CACHE: Dict[str, Any] = {"ts": 0.0, "data": None}


def _load_hl_creds() -> Tuple[str, str]:
    addr = os.environ.get("HL_TESTNET_ACCOUNT_ADDRESS", "").strip()
    priv = os.environ.get("HL_TESTNET_PRIVATE_KEY", "").strip()
    if (not addr or not priv) and os.path.exists(_ENV_PATH):
        try:
            with open(_ENV_PATH, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line.startswith("HL_TESTNET_ACCOUNT_ADDRESS=") and not addr:
                        addr = line.split("=", 1)[1].strip().strip('"').strip("'")
                    elif line.startswith("HL_TESTNET_PRIVATE_KEY=") and not priv:
                        priv = line.split("=", 1)[1].strip().strip('"').strip("'")
        except Exception:
            pass
    return addr, priv


def _get_clients(vault_address: Optional[str] = None):
    from eth_account import Account
    from hyperliquid.exchange import Exchange
    from hyperliquid.info import Info
    from hyperliquid.utils import constants

    addr, priv = _load_hl_creds()
    if not addr or not priv:
        return None, None, ""
    info = Info(constants.TESTNET_API_URL, skip_ws=True, timeout=4.0)
    wallet = Account.from_key(priv)
    exchange = Exchange(
        wallet,
        constants.TESTNET_API_URL,
        vault_address=vault_address,
        account_address=addr,
        timeout=6.0,
    )
    return info, exchange, addr


def resolve_execution_target(
    info: Any, master_addr: str, coin: str
) -> Tuple[Optional[str], float, str, str]:
    """Resuelve la subcuenta on-chain asignada al activo (o fallback a libro virtual de 250 USDC)."""
    clean_coin = str(coin or "").upper().split("/")[0].replace("-PERP", "").strip()
    cfg = _SUBACCOUNT_BY_COIN.get(clean_coin)
    if not cfg:
        return None, 500.0, "VIRTUAL_SUBACCOUNT_500", "MASTER"

    sub_addr = str(cfg["address"]).lower()
    sub_name = str(cfg["name"])
    allocated_usd = float(cfg.get("allocated_usd", 500.0))
    try:
        subs = info.query_sub_accounts(master_addr) or []
        for s in subs:
            s_user = str(s.get("subAccountUser") or "").lower()
            s_name = str(s.get("name") or "")
            if s_user == sub_addr or s_name == sub_name:
                ms = (s.get("clearinghouseState") or {}).get("marginSummary") or {}
                sub_eq = float(ms.get("accountValue") or 0.0)
                if sub_eq >= 20.0:
                    return str(s.get("subAccountUser") or cfg["address"]), sub_eq, "SUBACCOUNT_ONCHAIN", sub_name
                break
    except Exception:
        pass
    return None, allocated_usd, "VIRTUAL_SUBACCOUNT_500", sub_name


def _parse_positions(
    us: Dict[str, Any], sub_name: str, sub_addr: str, coin_filter: Optional[str] = None
) -> Tuple[List[Dict[str, Any]], float]:
    positions: List[Dict[str, Any]] = []
    total_unr = 0.0
    for ap in (us or {}).get("assetPositions") or []:
        pos = ap.get("position") or {}
        szi = float(pos.get("szi") or 0.0)
        if abs(szi) <= 0:
            continue
        coin = str(pos.get("coin") or "")
        if coin_filter and coin != coin_filter:
            continue
        unr = float(pos.get("unrealizedPnl") or 0.0)
        total_unr += unr
        cfg = _SUBACCOUNT_BY_COIN.get(coin, {})
        positions.append({
            "symbol": f"{coin}-PERP",
            "coin": coin,
            "side": "BUY" if szi > 0 else "SELL",
            "lots": abs(szi),
            "entry_price": float(pos.get("entryPx") or 0.0),
            "floating_pnl": round(unr, 4),
            "margin_used": float(pos.get("marginUsed") or 0.0),
            "venue": "HYPERLIQUID_TESTNET",
            "branch": "CAPITAL_PROPIO",
            "strategy": cfg.get("strategy_id") or _TITULAR_BY_COIN.get(coin, "STRAT-20261024-028"),
            "subaccount": sub_name,
            "subaccount_address": sub_addr,
        })
    return positions, total_unr


def _parse_fills(
    info: Any, target_addr: str, sub_name: str, sub_addr: str, limit: int = 80
) -> List[Dict[str, Any]]:
    fills_out: List[Dict[str, Any]] = []
    try:
        fills_raw = info.user_fills(target_addr) or []
        grouped: Dict[Any, Dict[str, Any]] = {}
        for fl in fills_raw[:150]:
            oid = fl.get("oid")
            coin = str(fl.get("coin") or "")
            sz = float(fl.get("sz") or 0.0)
            px = float(fl.get("px") or 0.0)
            cpnl = float(fl.get("closedPnl") or 0.0)
            fee = float(fl.get("fee") or 0.0)
            t_ms = int(fl.get("time") or 0)
            gkey = (sub_name, oid, coin, fl.get("dir"))
            if gkey not in grouped:
                cfg = _SUBACCOUNT_BY_COIN.get(coin, {})
                grouped[gkey] = {
                    "strategy_id": cfg.get("strategy_id") or _TITULAR_BY_COIN.get(coin, "STRAT-20261024-028"),
                    "symbol": f"{coin}-PERP",
                    "coin": coin,
                    "direction": "BUY" if fl.get("side") == "B" else "SELL",
                    "dir_label": str(fl.get("dir") or ""),
                    "lots": 0.0,
                    "_px_sz": 0.0,
                    "closed_pnl": 0.0,
                    "fee_usd": 0.0,
                    "t_ms": t_ms,
                    "oid": oid,
                    "venue": "HYPERLIQUID_TESTNET",
                    "subaccount": sub_name,
                    "subaccount_address": sub_addr,
                }
            g = grouped[gkey]
            g["lots"] += sz
            g["_px_sz"] += px * sz
            g["closed_pnl"] += cpnl
            g["fee_usd"] += fee
            if t_ms > g["t_ms"]:
                g["t_ms"] = t_ms
        for g in grouped.values():
            tot_sz = g["lots"]
            avg_px = (g["_px_sz"] / tot_sz) if tot_sz > 0 else 0.0
            ts_iso = _dt.datetime.fromtimestamp(g["t_ms"] / 1000.0, tz=_dt.timezone.utc).isoformat() if g["t_ms"] else ""
            cpnl = round(g["closed_pnl"], 4)
            fee = round(g["fee_usd"], 4)
            fills_out.append({
                "strategy_id": g["strategy_id"],
                "symbol": g["symbol"],
                "coin": g["coin"],
                "direction": g["direction"],
                "dir_label": g["dir_label"],
                "lots": round(tot_sz, 6),
                "price": round(avg_px, 6),
                "closed_pnl": cpnl,
                "fee_usd": fee,
                "net_pnl_usd": round(cpnl - fee, 4),
                "timestamp": ts_iso,
                "oid": g["oid"],
                "venue": g["venue"],
                "subaccount": g["subaccount"],
                "subaccount_address": g["subaccount_address"],
            })
        fills_out.sort(key=lambda x: x["timestamp"], reverse=True)
        return fills_out[:limit]
    except Exception:
        return []


def get_testnet_state(max_age_sec: float = 10.0) -> Optional[Dict[str, Any]]:
    """Devuelve el estado real en vivo de la cuenta Hyperliquid Testnet y sus subcuentas."""
    now = time.time()
    if _STATE_CACHE["data"] is not None and (now - _STATE_CACHE["ts"]) < max_age_sec:
        return _STATE_CACHE["data"]

    addr, _ = _load_hl_creds()
    if not addr:
        return None

    try:
        from hyperliquid.info import Info
        from hyperliquid.utils import constants

        info = Info(constants.TESTNET_API_URL, skip_ws=True, timeout=4.0)
        us = info.user_state(addr) or {}
        ms = us.get("marginSummary") or {}
        master_eq = float(ms.get("accountValue") or 0.0)
        master_withdrawable = float(us.get("withdrawable") or master_eq)

        master_positions, master_unr = _parse_positions(us, "MASTER", addr)
        all_positions: List[Dict[str, Any]] = list(master_positions)
        total_eq = master_eq
        total_withdrawable = master_withdrawable
        total_unrealized = master_unr

        all_fills: List[Dict[str, Any]] = _parse_fills(info, addr, "MASTER", addr, limit=40)

        subs_raw = info.query_sub_accounts(addr) or []
        subaccounts_detail: Dict[str, Any] = {}
        subs_by_addr = {str(s.get("subAccountUser") or "").lower(): s for s in subs_raw if isinstance(s, dict)}
        subs_by_name = {str(s.get("name") or ""): s for s in subs_raw if isinstance(s, dict)}

        for coin, cfg in _SUBACCOUNT_BY_COIN.items():
            sub_name = str(cfg["name"])
            sub_addr = str(cfg["address"])
            s_obj = subs_by_addr.get(sub_addr.lower()) or subs_by_name.get(sub_name) or {}
            s_addr_live = str(s_obj.get("subAccountUser") or sub_addr)
            s_cs = s_obj.get("clearinghouseState") or {}
            s_ms = s_cs.get("marginSummary") or {}
            s_eq = float(s_ms.get("accountValue") or 0.0)
            s_wd = float(s_cs.get("withdrawable") or s_eq)
            s_pos, s_unr = _parse_positions(s_cs, sub_name, s_addr_live)
            s_bal = round(s_eq - s_unr, 4)

            total_eq += s_eq
            total_withdrawable += s_wd
            total_unrealized += s_unr
            all_positions.extend(s_pos)
            all_fills.extend(_parse_fills(info, s_addr_live, sub_name, s_addr_live, limit=40))

            subaccounts_detail[sub_name] = {
                "name": sub_name,
                "address": s_addr_live,
                "coin": coin,
                "strategy_id": cfg["strategy_id"],
                "allocated_usd": float(cfg["allocated_usd"]),
                "equity": round(s_eq, 2),
                "balance": round(s_bal, 2),
                "withdrawable": round(s_wd, 2),
                "unrealized_pnl": round(s_unr, 2),
                "open_positions": s_pos,
            }

        all_fills.sort(key=lambda x: x["timestamp"], reverse=True)
        all_fills = all_fills[:80]

        if subs_raw and os.path.exists(os.path.dirname(_SUBACCOUNTS_STATE_PATH)):
            try:
                now_iso = _dt.datetime.now(_dt.timezone.utc).isoformat()
                sub_state_payload = {
                    "unlocked": True,
                    "unlocked_at": now_iso,
                    "last_check_utc": now_iso,
                    "last_check_epoch": now,
                    "subaccounts": subs_raw,
                }
                from jev.json_io import atomic_write_json
                atomic_write_json(_SUBACCOUNTS_STATE_PATH, sub_state_payload, indent=2)
            except Exception:
                pass

        total_bal = round(total_eq - total_unrealized, 4)
        res = {
            "connected": True,
            "address": addr,
            "balance": round(total_bal, 2),
            "equity": round(total_eq, 2),
            "withdrawable": round(total_withdrawable, 2),
            "unrealized_pnl": round(total_unrealized, 2),
            "master_equity": round(master_eq, 2),
            "master_balance": round(master_eq - master_unr, 2),
            "open_positions": all_positions,
            "open_positions_count": len(all_positions),
            "recent_fills": all_fills,
            "subaccounts": subaccounts_detail,
            "exchange": "hyperliquid_testnet",
        }
        _STATE_CACHE["ts"] = now
        _STATE_CACHE["data"] = res
        return res
    except Exception as e:
        if _STATE_CACHE["data"] is not None:
            return _STATE_CACHE["data"]
        return {"connected": False, "address": addr, "error": str(e)}


def _round_hl_px(px: float, sz_dec: int) -> float:
    """Redondea precio según especificación Hyperliquid Perps (5 cifras significativas y max 6-szDecimals decimales)."""
    if px <= 0:
        return 0.0
    max_dec = max(6 - int(sz_dec), 0)
    return round(float(f"{px:.5g}"), max_dec)


def open_testnet_market(
    coin: str,
    is_buy: bool,
    risk_usd: float,
    sl_dist: float,
    tp_dist: Optional[float] = None,
    prefer_maker: bool = True,
) -> Dict[str, Any]:
    """Ejecuta orden Maker Post-Only (Alo) con fallback Taker en Hyperliquid Testnet y SL/TP nativos."""
    try:
        info, _, addr = _get_clients()
        if not info or not addr:
            return {"ok": False, "error": "Credenciales HL Testnet no configuradas"}

        vault_addr, sub_alloc_eq, routing_mode, sub_name = resolve_execution_target(info, addr, coin)
        _, exchange, _ = _get_clients(vault_address=vault_addr)
        if not exchange:
            return {"ok": False, "error": "No se pudo inicializar Exchange para subcuenta"}

        target_addr = vault_addr or addr
        mids = info.all_mids()
        mid_px = float(mids.get(coin) or 0.0)
        if mid_px <= 0:
            return {"ok": False, "error": f"Sin precio mid para {coin}"}

        us = info.user_state(target_addr)
        eq = float((us.get("marginSummary") or {}).get("accountValue") or 0.0)
        if eq <= 10.0:
            return {"ok": False, "error": f"Equity Testnet insuficiente en {sub_name}: {eq}"}

        effective_eq = eq if vault_addr else min(eq, sub_alloc_eq)
        sz_dec = _SZ_DECIMALS_DEFAULT.get(coin, 2)
        max_lev = 3.0
        for a in (info.meta() or {}).get("universe", []):
            if a.get("name") == coin:
                sz_dec = int(a.get("szDecimals", sz_dec))
                max_lev = min(float(a.get("maxLeverage", 10)) * 0.4, 3.0)
                break

        raw_sz = risk_usd / max(sl_dist, 1e-6)
        max_sz = (effective_eq * max_lev) / mid_px
        sz = round(min(raw_sz, max_sz), sz_dec)
        min_sz = 10 ** (-sz_dec)
        if sz < min_sz:
            sz = min_sz

        execution_mode = "TAKER_FALLBACK"
        filled = None
        resp = None

        if prefer_maker:
            try:
                l2 = info.l2_snapshot(coin) or {}
                levels = l2.get("levels") or []
                maker_px = None
                if len(levels) >= 2 and levels[0] and levels[1]:
                    best_bid = float(levels[0][0]["px"])
                    best_ask = float(levels[1][0]["px"])
                    raw_mpx = best_bid if is_buy else best_ask
                    maker_px = _round_hl_px(raw_mpx, sz_dec)
                if maker_px and maker_px > 0:
                    m_resp = exchange.order(
                        coin,
                        is_buy,
                        sz,
                        maker_px,
                        {"limit": {"tif": "Alo"}},
                        reduce_only=False,
                    )
                    m_st = (((m_resp or {}).get("response") or {}).get("data") or {}).get("statuses") or []
                    st0 = m_st[0] if m_st and isinstance(m_st[0], dict) else {}
                    if st0.get("filled"):
                        filled = st0["filled"]
                        resp = m_resp
                        execution_mode = "MAKER_POST_ONLY"
                    elif st0.get("resting") and st0["resting"].get("oid") is not None:
                        rest_oid = int(st0["resting"]["oid"])
                        filled_maker = False
                        for _ in range(5):
                            time.sleep(0.5)
                            try:
                                open_ords = info.open_orders(target_addr) or []
                                still_open = any(int(oo.get("oid", -1)) == rest_oid for oo in open_ords)
                                if not still_open:
                                    filled_maker = True
                                    break
                            except Exception:
                                pass
                        if filled_maker:
                            fill_px = maker_px
                            fill_sz = sz
                            try:
                                for fl in info.user_fills(target_addr) or []:
                                    if int(fl.get("oid") or -1) == rest_oid:
                                        fill_px = float(fl.get("px") or maker_px)
                                        fill_sz = float(fl.get("sz") or sz)
                                        break
                            except Exception:
                                pass
                            filled = {"oid": rest_oid, "avgPx": fill_px, "totalSz": fill_sz}
                            resp = m_resp
                            execution_mode = "MAKER_POST_ONLY"
                        else:
                            try:
                                exchange.cancel(coin, rest_oid)
                            except Exception:
                                pass
            except Exception:
                filled = None

        if not filled:
            resp = exchange.market_open(coin, is_buy, sz, slippage=0.02)
            statuses = (((resp or {}).get("response") or {}).get("data") or {}).get("statuses") or []
            filled = statuses[0].get("filled") if statuses and isinstance(statuses[0], dict) else None
            if not filled:
                return {"ok": False, "error": str(resp), "raw": resp}

        avg_px = float(filled.get("avgPx") or mid_px)
        filled_sz = float(filled.get("totalSz") or sz)
        sl_oid = None
        tp_oid = None
        sl_px = None
        tp_px = None

        if sl_dist > 0:
            sl_raw = (avg_px - sl_dist) if is_buy else (avg_px + sl_dist)
            sl_px = _round_hl_px(sl_raw, sz_dec)
            if sl_px > 0:
                sl_limit = _round_hl_px(sl_px * (0.98 if is_buy else 1.02), sz_dec)
                sl_resp = exchange.order(
                    coin,
                    not is_buy,
                    filled_sz,
                    sl_limit,
                    {"trigger": {"triggerPx": sl_px, "isMarket": True, "tpsl": "sl"}},
                    reduce_only=True,
                )
                sl_st = (((sl_resp or {}).get("response") or {}).get("data") or {}).get("statuses") or []
                if sl_st and isinstance(sl_st[0], dict):
                    sl_oid = (sl_st[0].get("resting") or sl_st[0].get("filled") or {}).get("oid")

        if tp_dist and tp_dist > 0:
            tp_raw = (avg_px + tp_dist) if is_buy else (avg_px - tp_dist)
            tp_px = _round_hl_px(tp_raw, sz_dec)
            if tp_px > 0:
                tp_resp = exchange.order(
                    coin,
                    not is_buy,
                    filled_sz,
                    tp_px,
                    {"trigger": {"triggerPx": tp_px, "isMarket": False, "tpsl": "tp"}},
                    reduce_only=True,
                )
                tp_st = (((tp_resp or {}).get("response") or {}).get("data") or {}).get("statuses") or []
                if tp_st and isinstance(tp_st[0], dict):
                    tp_oid = (tp_st[0].get("resting") or tp_st[0].get("filled") or {}).get("oid")

        _STATE_CACHE["ts"] = 0.0
        return {
            "ok": True,
            "oid": filled.get("oid"),
            "avg_px": avg_px,
            "total_sz": filled_sz,
            "sl_oid": sl_oid,
            "tp_oid": tp_oid,
            "sl_px": sl_px,
            "tp_px": tp_px,
            "subaccount": sub_name,
            "subaccount_address": target_addr,
            "subaccount_equity": round(eq, 2),
            "routing_mode": routing_mode,
            "execution_mode": execution_mode,
            "raw": resp,
        }
    except Exception as e:
        return {"ok": False, "error": str(e)}


def close_testnet_market(coin: str, sz: Optional[float] = None) -> Dict[str, Any]:
    """Cancela órdenes trigger SL/TP pendientes y cierra la posición abierta en la subcuenta de Hyperliquid Testnet."""
    try:
        info, _, addr = _get_clients()
        if not info or not addr:
            return {"ok": False, "error": "Credenciales HL Testnet no configuradas"}

        vault_addr, _, routing_mode, sub_name = resolve_execution_target(info, addr, coin)
        _, exchange, _ = _get_clients(vault_address=vault_addr)
        if not exchange:
            return {"ok": False, "error": "No se pudo inicializar Exchange para subcuenta"}

        target_addr = vault_addr or addr
        cancelled = []
        try:
            for oo in info.open_orders(target_addr) or []:
                if oo.get("coin") == coin and oo.get("oid") is not None:
                    exchange.cancel(coin, int(oo["oid"]))
                    cancelled.append(oo["oid"])
        except Exception:
            pass

        us = info.user_state(target_addr) or {}
        has_pos = False
        for ap in us.get("assetPositions") or []:
            pos = ap.get("position") or {}
            if pos.get("coin") == coin and abs(float(pos.get("szi") or 0.0)) > 0:
                has_pos = True
                break
        if not has_pos:
            _STATE_CACHE["ts"] = 0.0
            return {
                "ok": True,
                "already_flat": True,
                "cancelled_triggers": cancelled,
                "subaccount": sub_name,
                "subaccount_address": target_addr,
                "routing_mode": routing_mode,
            }

        resp = exchange.market_close(coin, sz=sz, slippage=0.02)
        statuses = (((resp or {}).get("response") or {}).get("data") or {}).get("statuses") or []
        filled = statuses[0].get("filled") if statuses and isinstance(statuses[0], dict) else None
        _STATE_CACHE["ts"] = 0.0
        if filled:
            return {
                "ok": True,
                "oid": filled.get("oid"),
                "avg_px": float(filled.get("avgPx") or 0.0),
                "closed_sz": float(filled.get("totalSz") or 0.0),
                "cancelled_triggers": cancelled,
                "subaccount": sub_name,
                "subaccount_address": target_addr,
                "routing_mode": routing_mode,
                "raw": resp,
            }
        return {"ok": False, "cancelled_triggers": cancelled, "error": str(resp), "raw": resp}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def ensure_testnet_subaccounts(
    names: tuple[str, ...] = ("ALGROK_BTC", "ALGROK_ETH", "ALGROK_SOL"),
    state_path: str = _SUBACCOUNTS_STATE_PATH,
    min_interval_sec: float = 1800.0,
) -> Dict[str, Any]:
    """Comprueba si ya se alcanzo el volumen de $100k en Testnet y crea las subcuentas automaticamente."""
    existing: Dict[str, Any] = {}
    if os.path.exists(state_path):
        try:
            with open(state_path, "r", encoding="utf-8") as f:
                existing = json.load(f)
            if existing.get("unlocked"):
                return existing
            last_ts = float(existing.get("last_check_epoch") or 0.0)
            if (time.time() - last_ts) < min_interval_sec:
                return existing
        except Exception:
            existing = {}

    now_iso = _dt.datetime.now(_dt.timezone.utc).isoformat()
    try:
        info, exchange, addr = _get_clients()
        if not info or not exchange:
            return {"unlocked": False, "error": "Credenciales HL Testnet no configuradas"}

        subs = info.query_sub_accounts(addr) or []
        if isinstance(subs, list) and len(subs) > 0:
            res = {
                "unlocked": True,
                "unlocked_at": existing.get("unlocked_at") or now_iso,
                "last_check_utc": now_iso,
                "last_check_epoch": time.time(),
                "subaccounts": subs,
            }
            from jev.json_io import atomic_write_json
            atomic_write_json(state_path, res, indent=2)
            return res

        first_res = exchange.create_sub_account(names[0])
        if isinstance(first_res, dict) and first_res.get("status") == "ok":
            for nm in names[1:]:
                try:
                    exchange.create_sub_account(nm)
                except Exception:
                    pass
            subs_after = info.query_sub_accounts(addr) or []
            res = {
                "unlocked": True,
                "unlocked_at": now_iso,
                "last_check_utc": now_iso,
                "last_check_epoch": time.time(),
                "subaccounts": subs_after,
            }
            from jev.json_io import atomic_write_json
            atomic_write_json(state_path, res, indent=2)
            print(f"  [HL SUBACCOUNTS UNLOCKED] Subcuentas creadas: {[s.get('name') for s in subs_after]}")
            return res

        msg = str((first_res or {}).get("response") if isinstance(first_res, dict) else first_res)
        m = re.search(r"Traded:\s*\$?(\d+(?:\.\d+)?)", msg)
        traded_usd = float(m.group(1)) if m else 0.0
        res = {
            "unlocked": False,
            "last_check_utc": now_iso,
            "last_check_epoch": time.time(),
            "traded_volume_usd": traded_usd,
            "required_volume_usd": 100000.0,
            "message": msg,
        }
        from jev.json_io import atomic_write_json
        atomic_write_json(state_path, res, indent=2)
        return res
    except Exception as e:
        return {"unlocked": False, "last_check_utc": now_iso, "error": str(e)}
