"""News analysis agent and trading decision agent. LLM output is treated as untrusted:
tickers, URLs and ids are always re-validated against the stored (real) news rows."""
from __future__ import annotations

import json
from typing import Any, Dict, List

from .db import DB, utcnow
from .llm import LLM

SENT = {"positive", "negative", "neutral"}

ANALYST_SYS = (
    "You are a cautious financial news analyst for a US-equities paper-trading pilot. Use ONLY the text provided; "
    "never invent facts, tickers or numbers. For each item return the single primary US ticker it is about "
    "(must be one of that item's candidate tickers, else null). Return JSON: "
    '{"items":[{"id":int,"ticker":str|null,"sentiment":"positive|negative|neutral","impact":0..1,'
    '"event_type":"earnings|guidance|merger_acquisition|regulatory|product|analyst_rating|legal|macro|management_change|offering|other",'
    '"sector":str,"is_recap":bool,"explanation":"<=25 words, why it should move the stock over 1-3 trading days"}]}. '
    "impact = how clearly and strongly this specific, new event should move the stock in 1-3 days "
    "(0 = vague/old/already priced in, 1 = major surprise). is_recap=true if it is a roundup, rehash or opinion piece."
)

DECIDER_SYS = (
    "You are the trading decision agent for a $100k US-equities PAPER portfolio, long-only, holding 1-3 trading days. "
    "Each candidate is an analysed news event. BUY only when the evidence is specific, recent, positive and not contradicted. "
    "SELL only if the ticker is currently held and the news is clearly negative. Otherwise REJECT. "
    "Rejecting is always acceptable; a trade without a good reason is worse than no trade. Do not trade market-wide "
    "commentary or recaps. Prefer higher source reliability. Return JSON: "
    '{"decisions":[{"news_id":int,"ticker":str,"action":"buy|sell|reject","confidence":0..1,"size_pct":0..10,'
    '"hold_days":1..3,"expected_impact":str,"risk":str,"rationale":"2-3 sentences citing the specific event",'
    '"reject_reason":str|null}]}. Include every candidate.'
)


def analyze(llm: LLM, db: DB, rows: List[Dict[str, Any]], batch: int = 10) -> int:
    if len(rows) > batch:
        return sum(analyze(llm, db, rows[i:i + batch], batch) for i in range(0, len(rows), batch))
    if not rows:
        return 0
    payload = [{"id": r["id"], "headline": r["headline"], "summary": (r["summary"] or "")[:300], "source": r["source"],
                "published": r["published_at"], "candidate_tickers": json.loads(r["tickers"])} for r in rows]
    out = llm.json(ANALYST_SYS, json.dumps(payload), "analyze")
    if isinstance(out, list):  # model sometimes returns the bare list
        out = {"items": out}
    done = 0
    by_id = {r["id"]: r for r in rows}
    for it in out.get("items", []):
        r = by_id.get(it.get("id"))
        if not r:
            continue
        cands = json.loads(r["tickers"])
        tk = it.get("ticker")
        sent = it.get("sentiment") if it.get("sentiment") in SENT else "neutral"
        try:
            imp = max(0.0, min(1.0, float(it.get("impact", 0))))
        except (TypeError, ValueError):
            imp = 0.0
        status = "analyzed" if (tk in cands and not it.get("is_recap")) else "rejected_analysis"
        db.x("UPDATE news SET ticker=?,sentiment=?,impact=?,event_type=?,sector=?,explanation=?,status=? WHERE id=?",
             (tk if tk in cands else None, sent, imp, str(it.get("event_type", "other")).lower(),
              str(it.get("sector", "")).lower(), str(it.get("explanation", ""))[:400], status, r["id"]))
        done += 1
    db.x("UPDATE news SET status='unanalyzed' WHERE status='new' AND id IN (%s)" % ",".join(str(r["id"]) for r in rows))
    return done


def decide(llm: LLM, db: DB, cfg: Dict[str, Any], cands: List[Dict[str, Any]], held: List[str], equity: float, cash: float) -> List[Dict[str, Any]]:
    """Returns validated decision dicts (source_url always taken from DB, never from the model)."""
    if not cands:
        return []
    payload = {"constraints": {"max_position_pct": cfg["max_position_pct"], "max_hold_days": cfg["max_hold_days"],
                               "min_confidence": cfg["min_confidence"]},
               "equity": round(equity), "cash": round(cash), "held_tickers": held,
               "candidates": [{"news_id": r["id"], "ticker": r["ticker"], "headline": r["headline"],
                               "summary": (r["summary"] or "")[:300], "published": r["published_at"], "source": r["source"],
                               "source_reliability": r["reliability"], "sentiment": r["sentiment"], "impact": r["impact"],
                               "event_type": r["event_type"], "analysis": r["explanation"]} for r in cands]}
    out = llm.json(DECIDER_SYS, json.dumps(payload), "decide")
    if isinstance(out, list):
        out = {"decisions": out}
    by_id = {r["id"]: r for r in cands}
    res = []
    for d in out.get("decisions", []):
        r = by_id.get(d.get("news_id"))
        if not r or str(d.get("ticker", "")).upper() != r["ticker"]:
            continue  # model referenced a news item/ticker we did not give it
        act = d.get("action") if d.get("action") in ("buy", "sell", "reject") else "reject"
        try:
            conf = max(0.0, min(1.0, float(d.get("confidence", 0))))
            size = max(0.0, min(10.0, float(d.get("size_pct", 0))))
            hold = max(1, min(3, int(d.get("hold_days", 1))))
        except (TypeError, ValueError):
            act, conf, size, hold = "reject", 0.0, 0.0, 1
        res.append({"news": r, "action": act, "confidence": conf, "size_pct": size, "hold_days": hold,
                    "expected_impact": str(d.get("expected_impact", ""))[:400], "risk": str(d.get("risk", ""))[:400],
                    "rationale": str(d.get("rationale", ""))[:800], "reject_reason": d.get("reject_reason")})
    return res
