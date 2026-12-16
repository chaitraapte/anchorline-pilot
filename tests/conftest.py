import json
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.calendar import ET  # noqa: E402
from app.db import DB  # noqa: E402
from app.settings import Settings  # noqa: E402


class FakeAlpaca:
    """In-memory stand-in for the Alpaca PAPER API (tests only; never used at runtime)."""
    def __init__(self, cash=100000.0):
        self.cash, self.pos, self.ords, self.prices = cash, {}, {}, {"AAPL": 100.0, "MSFT": 200.0, "XOM": 50.0}
        self.is_open, self.now = True, datetime(2026, 12, 14, 10, 0, tzinfo=ET)
    def account(self):
        mv = sum(p["qty"] * self.prices[s] for s, p in self.pos.items())
        return {"equity": str(self.cash + mv), "cash": str(self.cash), "buying_power": str(self.cash), "last_equity": "100000"}
    def positions(self):
        return [{"symbol": s, "qty": str(p["qty"]), "avg_entry_price": str(p["avg"]), "current_price": str(self.prices[s]),
                 "market_value": str(p["qty"] * self.prices[s]), "unrealized_pl": str(p["qty"] * (self.prices[s] - p["avg"])),
                 "unrealized_plpc": str(self.prices[s] / p["avg"] - 1)} for s, p in self.pos.items()]
    def clock(self):
        close = self.now.replace(hour=16, minute=0)
        return {"is_open": self.is_open, "next_close": close.isoformat(), "next_open": (self.now + timedelta(hours=1)).isoformat()}
    def asset(self, s): return {"tradable": True, "status": "active"}
    def latest_price(self, s): return self.prices[s]
    def submit_order(self, symbol, qty, side, client_order_id):
        if any(o["client_order_id"] == client_order_id for o in self.ords.values()):
            raise RuntimeError("duplicate client_order_id")
        oid = f"o{len(self.ords) + 1}"
        px = self.prices[symbol]
        self.ords[oid] = {"id": oid, "status": "filled", "filled_avg_price": str(px), "filled_qty": str(qty), "symbol": symbol, "client_order_id": client_order_id}
        if side == "buy":
            self.cash -= qty * px; self.pos[symbol] = {"qty": qty, "avg": px}
        else:
            self.cash += qty * px; self.pos.pop(symbol, None)
        return self.ords[oid]
    def get_order(self, oid): return self.ords[oid]
    def orders(self, status="all", limit=100): return [] if status == "open" else list(self.ords.values())
    def news(self, **kw): return []


class FakeLLM:
    """Returns canned analysis/decision JSON (tests only)."""
    def __init__(self, conf=0.9, size=10, action="buy", sentiment="positive", hold=2):
        self.conf, self.size, self.action, self.sentiment, self.hold = conf, size, action, sentiment, hold
    def json(self, system, user, kind, max_tokens=0):
        p = json.loads(user) if kind != "email" else {}
        if kind == "analyze":
            return {"items": [{"id": i["id"], "ticker": i["candidate_tickers"][0], "sentiment": self.sentiment, "impact": 0.8,
                               "event_type": "earnings", "sector": "technology", "is_recap": False, "explanation": "Beat estimates."} for i in p]}
        if kind == "decide":
            return {"decisions": [{"news_id": c["news_id"], "ticker": c["ticker"], "action": self.action, "confidence": self.conf, "size_pct": self.size,
                                   "hold_days": self.hold, "expected_impact": "up", "risk": "gap risk", "rationale": "Specific earnings beat.", "reject_reason": "weak"} for c in p["candidates"]]}
        raise AssertionError(kind)


def item(tk="AAPL", n=1, hours_ago=1):
    t = (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"headline": f"{tk} reports record quarterly earnings number {n}", "summary": "Strong results.", "published_at": t,
            "source": "benzinga", "kind": "news", "url": f"https://example.org/{tk}/{n}", "tickers": [tk]}


TABLES = "news,decisions,trades,sources,config,config_audit,runs,logs,emails,outbox,costs,equity,reports,kv"


def _clean(d):
    if d.url:  # running against Postgres: start every test from empty tables
        d.x("TRUNCATE " + TABLES + " RESTART IDENTITY")
    return d


@pytest.fixture
def db(tmp_path):
    return _clean(DB(str(tmp_path / "t.db")))


@pytest.fixture
def settings(tmp_path):
    return Settings(db_path=str(tmp_path / "t.db"), secret_key="k", pw_karthik="kp", pw_anand="ap", pw_family="fp",
                    karthik_email="squad_1@pg27.mesaschool.co", pilot_start="2026-12-14", pilot_end="2026-12-18")
