"""Hard-coded risk engine. Pure functions, no LLM, no network: the AI can never override these."""
from __future__ import annotations

import math
from typing import Any, Dict, List

HARD_MAX_POSITION_PCT = 10.0  # assignment ceiling, independent of any runtime config
HARD_MAX_HOLD_DAYS = 3


def size_qty(price: float, equity: float, size_pct: float, cfg: Dict[str, Any]) -> int:
    pct = min(size_pct, cfg["max_position_pct"], HARD_MAX_POSITION_PCT)
    return max(0, math.floor(equity * pct / 100 / price)) if price > 0 else 0


def validate_buy(c: Dict[str, Any], cfg: Dict[str, Any]) -> List[str]:
    """c: ticker, qty, price, equity, cash, buying_power, committed (est cost of unfilled buys),
    held_value (existing value in ticker), open_tickers, open_count, trades_today, sector, event_type,
    source_kind, news_age_hours, client_order_id, existing_client_ids, open_order_tickers,
    confidence, trading_allowed (bool), tradable (bool)."""
    v: List[str] = []
    qty, price, eq = c["qty"], c["price"], c["equity"]
    if not c["trading_allowed"]:
        v.append("trading not allowed now (paused, outside pilot window, or market closed)")
    if cfg["trading_paused"]:
        v.append("trading paused by instruction")
    if not c["tradable"]:
        v.append("asset not tradable on Alpaca")
    if qty < 1 or price <= 0:
        v.append("quantity < 1 share (position too small or price unavailable)")
    cost = qty * price
    pct_limit = min(cfg["max_position_pct"], HARD_MAX_POSITION_PCT)
    if (c["held_value"] + cost) > eq * pct_limit / 100 + 1e-6:
        v.append(f"exceeds {pct_limit:g}% single-stock limit")
    reserve = eq * cfg["cash_reserve_pct"] / 100
    avail = min(c["cash"], c["buying_power"]) - c["committed"] - reserve
    if cost * 1.002 > avail:
        v.append(f"insufficient cash: need {cost:.2f}, available after reserve {avail:.2f}")
    if c["ticker"] in c["open_tickers"] or c["ticker"] in c["open_order_tickers"]:
        v.append("duplicate: position or order already open for this ticker")
    if c["client_order_id"] in c["existing_client_ids"]:
        v.append("duplicate: this news item was already traded")
    if c["open_count"] >= cfg["max_open_positions"]:
        v.append("max open positions reached")
    if c["trades_today"] >= cfg["max_trades_per_day"]:
        v.append("max trades per day reached")
    if c["ticker"] in cfg["blocked_tickers"]:
        v.append("ticker blocked by instruction")
    sec = (c.get("sector") or "").lower()
    if sec and sec in cfg["blocked_sectors"]:
        v.append(f"sector '{sec}' blocked by instruction")
    if cfg["allowed_sectors"] and sec not in cfg["allowed_sectors"]:
        v.append("sector not in allowed list")
    if (c.get("event_type") or "").lower() in cfg["blocked_event_types"]:
        v.append(f"event type '{c['event_type']}' blocked by instruction")
    if cfg["required_source_kinds"] and c["source_kind"] not in cfg["required_source_kinds"]:
        v.append("source kind not permitted by instruction")
    if c["news_age_hours"] > cfg["news_max_age_hours"]:
        v.append("news is outdated")
    if c["confidence"] < cfg["min_confidence"]:
        v.append(f"confidence {c['confidence']:.2f} below minimum {cfg['min_confidence']}")
    return v
