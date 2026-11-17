"""Cliente autenticado para Hyperliquid Testnet (consulta en vivo + ejecución real)."""
import os
import time
from typing import Any, Dict, Optional

_ENV_PATH = "/root/AlgrokQuant/.env"
_SZ_DECIMALS_DEFAULT = {"BTC": 5, "ETH": 4, "SOL": 2}
_TITULAR_BY_COIN = {
    "SOL": "STRAT-20261024-028",
    "BTC": "CAP-20261107-001",
    "ETH": "CAP-20261107-002",
}
_STATE_CACHE: Dict[str, Any] = {"ts": 0.0, "data": None}


def _load_hl_creds() -> tuple[str, str]:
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


def _get_clients():
    from eth_account import Account
    from hyperliquid.exchange import Exchange
    from hyperliquid.info import Info
    from hyperliquid.utils import constants

    addr, priv = _load_hl_creds()
    if not addr or not priv:
        return None, None, ""
    info = Info(constants.TESTNET_API_URL, skip_ws=True, timeout=4.0)
    wallet = Account.from_key(priv)
    exchange = Exchange(wallet, constants.TESTNET_API_URL, account_address=addr, timeout=6.0)
    return info, exchange, addr


def get_testnet_state(max_age_sec: float = 10.0) -> Optional[Dict[str, Any]]:
    """Devuelve el estado real en vivo de la cuenta Hyperliquid Testnet."""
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
        us = info.user_state(addr)
        ms = us.get("marginSummary") or {}
        eq = float(ms.get("accountValue") or 0.0)
        withdrawable = float(us.get("withdrawable") or eq)

        open_positions = []
        total_unrealized = 0.0
        for ap in us.get("assetPositions") or []:
            pos = ap.get("position") or {}
            szi = float(pos.get("szi") or 0.0)
            if abs(szi) <= 0:
                continue
            unr = float(pos.get("unrealizedPnl") or 0.0)
            total_unrealized += unr
            coin = str(pos.get("coin") or "")
            open_positions.append({
                "symbol": f"{coin}-PERP",
                "coin": coin,
                "side": "BUY" if szi > 0 else "SELL",
                "lots": abs(szi),
                "entry_price": float(pos.get("entryPx") or 0.0),
                "floating_pnl": round(unr, 4),
                "margin_used": float(pos.get("marginUsed") or 0.0),
                "venue": "HYPERLIQUID_TESTNET",
                "branch": "CAPITAL_PROPIO",
                "strategy": _TITULAR_BY_COIN.get(coin, "STRAT-20261024-028"),
            })

        recent_fills = []
        try:
            import datetime as _dt
            fills_raw = info.user_fills(addr) or []
            grouped: Dict[Any, Dict[str, Any]] = {}
            for fl in fills_raw[:150]:
                oid = fl.get("oid")
                coin = str(fl.get("coin") or "")
                sz = float(fl.get("sz") or 0.0)
                px = float(fl.get("px") or 0.0)
                cpnl = float(fl.get("closedPnl") or 0.0)
                fee = float(fl.get("fee") or 0.0)
                t_ms = int(fl.get("time") or 0)
                gkey = (oid, coin, fl.get("dir"))
                if gkey not in grouped:
                    grouped[gkey] = {
                        "strategy_id": _TITULAR_BY_COIN.get(coin, "STRAT-20261024-028"),
                        "symbol": f"{coin}-PERP",
                        "direction": "BUY" if fl.get("side") == "B" else "SELL",
                        "dir_label": str(fl.get("dir") or ""),
                        "lots": 0.0,
                        "_px_sz": 0.0,
                        "closed_pnl": 0.0,
                        "fee_usd": 0.0,
                        "t_ms": t_ms,
                        "oid": oid,
                        "venue": "HYPERLIQUID_TESTNET",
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
                recent_fills.append({
                    "strategy_id": g["strategy_id"],
                    "symbol": g["symbol"],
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
                })
            recent_fills.sort(key=lambda x: x["timestamp"], reverse=True)
            recent_fills = recent_fills[:80]
        except Exception:
            recent_fills = []

        bal = round(eq - total_unrealized, 4)
        res = {
            "connected": True,
            "address": addr,
            "balance": round(bal, 2),
            "equity": round(eq, 2),
            "withdrawable": round(withdrawable, 2),
            "unrealized_pnl": round(total_unrealized, 2),
            "open_positions": open_positions,
            "open_positions_count": len(open_positions),
            "recent_fills": recent_fills,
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
) -> Dict[str, Any]:
    """Ejecuta una orden de mercado real en Hyperliquid Testnet y coloca SL/TP nativos reduce_only."""
    try:
        info, exchange, addr = _get_clients()
        if not info or not exchange:
            return {"ok": False, "error": "Credenciales HL Testnet no configuradas"}

        mids = info.all_mids()
        mid_px = float(mids.get(coin) or 0.0)
        if mid_px <= 0:
            return {"ok": False, "error": f"Sin precio mid para {coin}"}

        us = info.user_state(addr)
        eq = float((us.get("marginSummary") or {}).get("accountValue") or 0.0)
        if eq <= 10.0:
            return {"ok": False, "error": f"Equity Testnet insuficiente: {eq}"}

        sz_dec = _SZ_DECIMALS_DEFAULT.get(coin, 2)
        max_lev = 5.0
        for a in (info.meta() or {}).get("universe", []):
            if a.get("name") == coin:
                sz_dec = int(a.get("szDecimals", sz_dec))
                max_lev = min(float(a.get("maxLeverage", 10)) * 0.4, 5.0)
                break

        raw_sz = risk_usd / max(sl_dist, 1e-6)
        max_sz = (eq * max_lev) / mid_px
        sz = round(min(raw_sz, max_sz), sz_dec)
        min_sz = 10 ** (-sz_dec)
        if sz < min_sz:
            sz = min_sz

        resp = exchange.market_open(coin, is_buy, sz, slippage=0.02)
        statuses = (((resp or {}).get("response") or {}).get("data") or {}).get("statuses") or []
        filled = statuses[0].get("filled") if statuses and isinstance(statuses[0], dict) else None
        if not filled:
            return {"ok": False, "error": str(resp), "raw": resp}

        avg_px = float(filled.get("avgPx") or mid_px)
        filled_sz = float(filled.get("totalSz") or sz)
        sl_oid = None
        tp_oid = None

        # Colocar SL y TP nativos reduce_only en Hyperliquid Testnet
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
                tp_limit = _round_hl_px(tp_px * (0.98 if is_buy else 1.02), sz_dec)
                tp_resp = exchange.order(
                    coin,
                    not is_buy,
                    filled_sz,
                    tp_limit,
                    {"trigger": {"triggerPx": tp_px, "isMarket": True, "tpsl": "tp"}},
                    reduce_only=True,
                )
                tp_st = (((tp_resp or {}).get("response") or {}).get("data") or {}).get("statuses") or []
                if tp_st and isinstance(tp_st[0], dict):
                    tp_oid = (tp_st[0].get("resting") or tp_st[0].get("filled") or {}).get("oid")

        return {
            "ok": True,
            "oid": filled.get("oid"),
            "avg_px": avg_px,
            "total_sz": filled_sz,
            "sl_oid": sl_oid,
            "tp_oid": tp_oid,
            "raw": resp,
        }
    except Exception as e:
        return {"ok": False, "error": str(e)}


def close_testnet_market(coin: str, sz: Optional[float] = None) -> Dict[str, Any]:
    """Cancela órdenes trigger SL/TP pendientes y cierra la posición abierta en Hyperliquid Testnet."""
    try:
        info, exchange, addr = _get_clients()
        if not info or not exchange:
            return {"ok": False, "error": "Credenciales HL Testnet no configuradas"}

        # Cancelar órdenes SL/TP abiertas para ese coin antes/al cerrar
        cancelled = []
        try:
            for oo in info.open_orders(addr) or []:
                if oo.get("coin") == coin and oo.get("oid") is not None:
                    exchange.cancel(coin, int(oo["oid"]))
                    cancelled.append(oo["oid"])
        except Exception:
            pass

        resp = exchange.market_close(coin, sz=sz, slippage=0.02)
        statuses = (((resp or {}).get("response") or {}).get("data") or {}).get("statuses") or []
        filled = statuses[0].get("filled") if statuses and isinstance(statuses[0], dict) else None
        if filled:
            return {
                "ok": True,
                "oid": filled.get("oid"),
                "avg_px": float(filled.get("avgPx") or 0.0),
                "closed_sz": float(filled.get("totalSz") or 0.0),
                "cancelled_triggers": cancelled,
                "raw": resp,
            }
        return {"ok": False, "cancelled_triggers": cancelled, "error": str(resp), "raw": resp}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def ensure_testnet_subaccounts(
    names: tuple[str, ...] = ("ALGROK_BTC", "ALGROK_ETH", "ALGROK_SOL"),
    state_path: str = "/root/AlgrokQuant/data/paper_trades/hl_subaccounts.json",
    min_interval_sec: float = 1800.0,
) -> Dict[str, Any]:
    """Comprueba si ya se alcanzo el volumen de $100k en Testnet y crea las subcuentas automaticamente."""
    import datetime
    import json
    import re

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

    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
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
            os.makedirs(os.path.dirname(state_path), exist_ok=True)
            with open(state_path, "w", encoding="utf-8") as f:
                json.dump(res, f, indent=2)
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
            os.makedirs(os.path.dirname(state_path), exist_ok=True)
            with open(state_path, "w", encoding="utf-8") as f:
                json.dump(res, f, indent=2)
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
        os.makedirs(os.path.dirname(state_path), exist_ok=True)
        with open(state_path, "w", encoding="utf-8") as f:
            json.dump(res, f, indent=2)
        return res
    except Exception as e:
        return {"unlocked": False, "last_check_utc": now_iso, "error": str(e)}
