"""
Institutional MetaTrader 5 Execution Client for AlgrokQuant
Interfaces with the headless MT5 Wine HTTP Bridge running on 127.0.0.1:8001
"""

import logging
import time
from typing import Any, Dict, List, Optional
import requests

logger = logging.getLogger("mt5_client")


class MT5Client:
    """REST Client for the AlgrokQuant MetaTrader 5 Bridge."""

    def __init__(self, base_url: str = "http://127.0.0.1:8001", timeout: float = 45.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def _get_with_retry(self, path: str, params: Optional[Dict[str, Any]] = None) -> requests.Response:
        last_exc = None
        for attempt in range(2):
            try:
                return requests.get(f"{self.base_url}{path}", params=params or {}, timeout=self.timeout)
            except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
                last_exc = e
                if attempt == 0:
                    time.sleep(1.0)
        raise last_exc

    def is_healthy(self) -> bool:
        try:
            r = self._get_with_retry("/health")
            if r.status_code == 200 and r.json().get("status") == "ok":
                return True
            r2 = self._get_with_retry("/accounts_summary")
            if r2.status_code == 200 and isinstance(r2.json(), dict) and any(
                isinstance(v, dict) and v.get("login") for v in r2.json().values()
            ):
                return True
            return False
        except Exception as e:
            logger.error(f"Health check failed: {e}")
            return False

    def get_health(self) -> Dict[str, Any]:
        r = self._get_with_retry("/health")
        r.raise_for_status()
        return r.json()

    def get_account_info(self, account: Optional[str] = None) -> Dict[str, Any]:
        params = {"account": account} if account else {}
        r = self._get_with_retry("/account", params=params)
        r.raise_for_status()
        return r.json()

    def get_accounts_summary(self) -> Dict[str, Any]:
        r = self._get_with_retry("/accounts_summary")
        r.raise_for_status()
        return r.json()

    def get_symbol_info(self, symbol: str) -> Dict[str, Any]:
        r = self._get_with_retry("/symbol_info", params={"symbol": symbol})
        r.raise_for_status()
        return r.json()

    def get_tick(self, symbol: str) -> Dict[str, Any]:
        r = self._get_with_retry("/tick", params={"symbol": symbol})
        r.raise_for_status()
        return r.json()

    def get_rates(self, symbol: str, timeframe: str = "1h", count: int = 500) -> Dict[str, Any]:
        r = self._get_with_retry("/rates", params={"symbol": symbol, "timeframe": timeframe, "count": int(count)})
        r.raise_for_status()
        return r.json()

    def get_positions(self, symbol: Optional[str] = None, account: Optional[str] = None) -> List[Dict[str, Any]]:
        params = {}
        if symbol:
            params["symbol"] = symbol
        if account:
            params["account"] = account
        r = self._get_with_retry("/positions", params=params)
        r.raise_for_status()
        data = r.json()
        return data.get("positions", [])

    def open_order(
        self,
        symbol: str,
        order_type: str,
        volume: float,
        sl: float = 0.0,
        tp: float = 0.0,
        deviation: int = 20,
        magic: int = 20261028,
        comment: str = "AlgrokQuant MT5",
        account: Optional[str] = None
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "symbol": symbol,
            "type": order_type.upper(),
            "volume": float(volume),
            "sl": float(sl),
            "tp": float(tp),
            "deviation": int(deviation),
            "magic": int(magic),
            "comment": comment
        }
        if account:
            payload["account"] = account
        r = requests.post(f"{self.base_url}/order", json=payload, timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def close_position(self, ticket: int, volume: Optional[float] = None, account: Optional[str] = None) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"ticket": int(ticket)}
        if volume is not None:
            payload["volume"] = float(volume)
        if account:
            payload["account"] = account
        r = requests.post(f"{self.base_url}/close", json=payload, timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def close_all(self, symbol: Optional[str] = None, account: Optional[str] = None) -> List[Dict[str, Any]]:
        positions = self.get_positions(symbol=symbol, account=account)
        results = []
        for pos in positions:
            ticket = pos.get("ticket")
            if ticket:
                res = self.close_position(ticket, account=account)
                results.append(res)
        return results
