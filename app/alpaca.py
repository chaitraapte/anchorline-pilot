"""Alpaca PAPER trading + market-data + news client (REST, via httpx) with retries.
Endpoints used (Alpaca Trading API v2 / Market Data API): /v2/account, /v2/positions, /v2/clock,
/v2/assets/{sym}, /v2/orders, /v2/orders/{id}, /v2/account/portfolio/history,
data: /v2/stocks/{sym}/trades/latest, /v1beta1/news."""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

import httpx

from .settings import Settings, assert_paper


class AlpacaError(RuntimeError):
    pass


class Alpaca:
    def __init__(self, s: Settings, client: Optional[httpx.Client] = None):
        assert_paper(s.alpaca_base)
        if not (s.alpaca_key and s.alpaca_secret):
            raise AlpacaError("Alpaca credentials missing: set ALPACA_API_KEY_ID and ALPACA_API_SECRET_KEY")
        self.base = s.alpaca_base.rstrip("/").removesuffix("/v2") if hasattr(str, "removesuffix") else s.alpaca_base.rstrip("/").rsplit("/v2", 1)[0]
        self.data = s.alpaca_data_base.rstrip("/")
        self.h = {"APCA-API-KEY-ID": s.alpaca_key, "APCA-API-SECRET-KEY": s.alpaca_secret}
        self.c = client or httpx.Client(timeout=20)

    def _req(self, method: str, url: str, retries: int = 3, **kw) -> Any:
        last = None
        for i in range(retries):
            try:
                r = self.c.request(method, url, headers=self.h, **kw)
                if r.status_code in (429, 500, 502, 503, 504):
                    last = f"{r.status_code} {r.text[:200]}"
                    time.sleep(1.5 * (i + 1))
                    continue
                if r.status_code >= 400:
                    raise AlpacaError(f"{method} {url} -> {r.status_code}: {r.text[:300]}")
                return r.json() if r.content else {}
            except httpx.TransportError as e:
                last = str(e)
                time.sleep(1.5 * (i + 1))
        raise AlpacaError(f"{method} {url} failed after {retries} tries: {last}")

    def account(self) -> Dict[str, Any]:
        return self._req("GET", f"{self.base}/v2/account")

    def positions(self) -> List[Dict[str, Any]]:
        return self._req("GET", f"{self.base}/v2/positions")

    def clock(self) -> Dict[str, Any]:
        return self._req("GET", f"{self.base}/v2/clock")

    def calendar(self, start: str, end: str) -> List[Dict[str, Any]]:
        return self._req("GET", f"{self.base}/v2/calendar", params={"start": start, "end": end})

    def asset(self, symbol: str) -> Optional[Dict[str, Any]]:
        try:
            return self._req("GET", f"{self.base}/v2/assets/{symbol}", retries=1)
        except AlpacaError:
            return None

    def latest_price(self, symbol: str) -> float:
        d = self._req("GET", f"{self.data}/v2/stocks/{symbol}/trades/latest", params={"feed": "iex"})
        return float(d["trade"]["p"])

    def submit_order(self, symbol: str, qty: int, side: str, client_order_id: str) -> Dict[str, Any]:
        body = {"symbol": symbol, "qty": str(qty), "side": side, "type": "market",
                "time_in_force": "day", "client_order_id": client_order_id}
        return self._req("POST", f"{self.base}/v2/orders", json=body, retries=1)

    def get_order(self, order_id: str) -> Dict[str, Any]:
        return self._req("GET", f"{self.base}/v2/orders/{order_id}")

    def orders(self, status: str = "all", limit: int = 100) -> List[Dict[str, Any]]:
        return self._req("GET", f"{self.base}/v2/orders", params={"status": status, "limit": limit, "direction": "desc"})

    def portfolio_history(self, period: str = "1M", timeframe: str = "1D") -> Dict[str, Any]:
        return self._req("GET", f"{self.base}/v2/account/portfolio/history", params={"period": period, "timeframe": timeframe})

    def news(self, limit: int = 50, start: Optional[str] = None) -> List[Dict[str, Any]]:
        p: Dict[str, Any] = {"limit": limit, "sort": "desc"}
        if start:
            p["start"] = start
        return self._req("GET", f"{self.data}/v1beta1/news", params=p).get("news", [])
