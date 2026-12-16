"""Daily email report (sent ~08:30 US Eastern = ~19:00 India, before the US open) and shared data helpers."""
from __future__ import annotations

import html as H
from datetime import date
from typing import Any, Dict, List, Tuple

from .calendar import add_trading_days, previous_trading_day
from .config_store import get_cfg
from .db import DB, utcnow


def day_cost(db: DB, s, day: str) -> Dict[str, float]:
    llm = db.one("SELECT COALESCE(SUM(usd),0) u, COALESCE(SUM(tokens_in+tokens_out),0) t FROM costs WHERE day=?", (day,))
    return {"llm_usd": round(llm["u"], 4), "tokens": llm["t"], "infra_usd": s.infra_cost_per_day,
            "total_usd": round(llm["u"] + s.infra_cost_per_day, 4)}


def build(db: DB, alp, s, today: date) -> Tuple[str, str, str]:
    cfg = get_cfg(db)
    prev = previous_trading_day(today).isoformat()
    a = alp.account()
    equity, cash, last = float(a["equity"]), float(a["cash"]), float(a.get("last_equity") or a["equity"])
    bought = db.q("SELECT * FROM trades WHERE open_date=? AND status!='failed'", (prev,))
    sold = db.q("SELECT * FROM trades WHERE substr(closed_at,1,10)=?", (prev,))
    open_t = db.q("SELECT * FROM trades WHERE status IN ('open','closing')")
    closed_n = db.one("SELECT COUNT(*) c FROM trades WHERE status='closed'")["c"]
    soon = [t for t in open_t if t["deadline_date"] <= add_trading_days(today, 1).isoformat()]
    cost = day_cost(db, s, prev)
    pos = {p["symbol"]: p for p in alp.positions()}

    L: List[str] = [f"ANCHORLINE CAPITAL — Daily Pilot Report for {today.isoformat()} (covers session {prev})", "",
                    f"Portfolio value: ${equity:,.2f}   |  Daily P/L: ${equity - last:+,.2f} ({(equity / last - 1) * 100:+.2f}%)   |  Cash: ${cash:,.2f}",
                    f"Total P/L vs $ {s.initial_capital:,.0f}: ${equity - s.initial_capital:+,.2f} ({(equity / s.initial_capital - 1) * 100:+.2f}%)",
                    f"Completed trades so far: {closed_n}   |  Open positions: {len(open_t)}",
                    f"System cost for {prev}: ${cost['total_usd']:.2f} (AI ${cost['llm_usd']:.4f} + hosting est. ${cost['infra_usd']:.2f})", ""]
    L.append("BOUGHT")
    L += [f" • {t['qty']} {t['ticker']} @ ${t['entry_price'] or 0:.2f} — {t['rationale']}\n   Source ({t['source']}): {t['source_url']}" for t in bought] or [" • none"]
    L.append("\nSOLD")
    L += [f" • {t['qty']} {t['ticker']} @ ${t['exit_price'] or 0:.2f}, P/L ${t['pnl'] or 0:+,.2f} ({t['pnl_pct'] or 0:+.2f}%) — {t['exit_reason']}\n   Original trigger: {t['headline']} ({t['source_url']})" for t in sold] or [" • none"]
    L.append("\nOPEN POSITIONS (performance so far)")
    for t in open_t:
        p = pos.get(t["ticker"])
        L.append(f" • {t['qty']} {t['ticker']}: entry ${t['entry_price'] or 0:.2f}" + (f", now ${float(p['current_price']):.2f}, unrealised ${float(p['unrealized_pl']):+,.2f}" if p else "") + f", must exit by {t['deadline_date']}")
    if not open_t:
        L.append(" • none")
    L.append("\nAPPROACHING MANDATORY EXIT (today or tomorrow)")
    L += [f" • {t['ticker']} — deadline {t['deadline_date']}" for t in soon] or [" • none"]
    if not bought and not sold:
        why = db.q("SELECT reject_reason r, COUNT(*) n FROM decisions WHERE substr(ts,1,10)=? AND verdict IN ('rejected','ai_rejected') GROUP BY r ORDER BY n DESC LIMIT 5", (prev,))
        nn = db.one("SELECT COUNT(*) c FROM news WHERE substr(fetched_at,1,10)=?", (prev,))["c"]
        L.append(f"\nNO TRADES on {prev}. News items reviewed: {nn}. " + ("Rejections: " + "; ".join(f"{w['r']} (x{w['n']})" for w in why) if why else "No news met the evidence, impact and risk thresholds, so the system stayed in cash rather than trade without a good reason."))
    if cfg["trading_paused"]:
        L.append("\nNOTE: trading is currently PAUSED by instruction.")
    L.append("\nActive conditions: " + ", ".join(f"{k}={v}" for k, v in cfg.items() if v not in ([], False)))
    L.append("\nPaper trading only (Alpaca paper account). Learning exercise, not investment advice.")
    text = "\n".join(L)
    subject = f"Anchorline Daily Report — {today.isoformat()} — ${equity:,.0f} ({equity - last:+,.0f})"
    return subject, text, "<pre style='font-family:Menlo,monospace;font-size:13px;line-height:1.5'>" + H.escape(text) + "</pre>"


def send_daily(db: DB, alp, s, mailer, today: date, force: bool = False) -> str:
    from .calendar import is_trading_day
    if not is_trading_day(today) and not force:
        return "not a trading day"
    r = db.one("SELECT status FROM reports WHERE day=?", (today.isoformat(),))
    if r and r["status"] == "sent" and not force:
        return "already sent"
    subject, text, html = build(db, alp, s, today)
    sent = mailer.send(s.report_to, subject, text, html)
    db.x("INSERT INTO reports(day,subject,body,status,sent_at) VALUES(?,?,?,?,?) ON CONFLICT(day) DO UPDATE SET subject=excluded.subject,body=excluded.body,status=excluded.status,sent_at=excluded.sent_at",
         (today.isoformat(), subject, text, "sent" if sent else "not_sent", utcnow()))
    return "sent" if sent else "stored (email disabled)"
