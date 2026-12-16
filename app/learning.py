"""Transparent source-reliability learning (no LLM involved).

score = (wins + K * prior) / (trades + K)      -- Beta-mean with prior strength K
A 'win' = the trade closed with profit (the news's predicted direction was right).
Few trades -> score stays near the prior; many losing trades -> score decays toward 0.
"""
from __future__ import annotations

from typing import Any, Dict

from .db import DB, utcnow

K = 5  # prior strength: equivalent to 5 pseudo-trades at the prior score


def score(prior: float, wins: int, trades: int) -> float:
    return round((wins + K * prior) / (trades + K), 4)


def record_outcome(db: DB, trade: Dict[str, Any]) -> float:
    """Update the source behind a closed trade. Persisted in the DB; survives restarts."""
    src = db.one("SELECT * FROM sources WHERE name=?", (trade["source"],))
    if not src:
        return 0.5
    win = 1 if (trade["pnl"] or 0) > 0 else 0
    trades, wins = src["trades"] + 1, src["wins"] + win
    new = score(src["prior"], wins, trades)
    db.x("UPDATE sources SET trades=?,wins=?,pnl=pnl+?,score=?,updated_at=? WHERE name=?",
         (trades, wins, trade["pnl"] or 0, new, utcnow(), trade["source"]))
    db.log("INFO", "learning", f"source {trade['source']}: {src['score']:.3f} -> {new:.3f} "
           f"(trade {trade['id']} {'win' if win else 'loss'}, pnl {trade['pnl']:.2f})")
    return new
