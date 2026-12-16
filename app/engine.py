"""Daily workflow engine: calendar -> news -> analysis -> decisions -> risk -> execution -> monitoring
-> exits -> learning -> snapshots. All state lives in the DB so restarts are safe."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import date, datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from . import agents, learning, news, risk
from .calendar import ET, add_trading_days, now_et
from .config_store import get_cfg
from .db import DB, INTEGRITY, utcnow
from .settings import Settings

_LOCK = threading.Lock()


class Engine:
    def __init__(self, db: DB, alp, llm, s: Settings, now_fn: Callable[[], datetime] = now_et, http=None, extra_news=None):
        self.db, self.alp, self.llm, self.s, self.now, self.http, self.extra = db, alp, llm, s, now_fn, http, extra_news

    # ---------- helpers ----------
    def today(self) -> date:
        return self.now().date()

    def pilot_active(self) -> bool:
        return self.s.pilot_start <= self.today().isoformat() <= self.s.pilot_end

    def run(self, job: str, fn: Callable[[], Any]) -> Any:
        """Execute a job with a lock, a run record and loud failure logging."""
        if not _LOCK.acquire(blocking=False):
            self.db.log("INFO", job, "skipped: another job is running")
            return None
        rid = self.db.x("INSERT INTO runs(job,started_at,status) VALUES(?,?,?)", (job, utcnow(), "running"))
        try:
            detail = fn()
            self.db.x("UPDATE runs SET ended_at=?,status='ok',detail=? WHERE id=?", (utcnow(), json.dumps(detail, default=str)[:1000], rid))
            return detail
        except Exception as e:
            self.db.log("ERROR", job, f"{type(e).__name__}: {e}")
            self.db.x("UPDATE runs SET ended_at=?,status='error',detail=? WHERE id=?", (utcnow(), str(e)[:1000], rid))
            return None
        finally:
            _LOCK.release()

    def snapshot(self) -> Dict[str, Any]:
        a = self.alp.account()
        self.db.x("INSERT INTO equity(ts,day,equity,cash,last_equity) VALUES(?,?,?,?,?) ON CONFLICT(ts) DO UPDATE SET equity=excluded.equity,cash=excluded.cash,last_equity=excluded.last_equity",
                  (utcnow(), self.today().isoformat(), float(a["equity"]), float(a["cash"]), float(a.get("last_equity") or a["equity"])))
        return a

    # ---------- main cycle ----------
    def cycle(self) -> Dict[str, Any]:
        return self.run("cycle", self._cycle) or {}

    def _cycle(self) -> Dict[str, Any]:
        db, summary = self.db, {}
        cfg = get_cfg(db)
        clock = self.alp.clock()
        is_open = bool(clock["is_open"])
        summary["market_open"] = is_open
        self._sync_orders()
        # skip heavy work when the market is closed (only ingest news in the hour before the open)
        if not is_open:
            nxt = datetime.fromisoformat(clock["next_open"])
            if (nxt - self.now()).total_seconds() > 3600:
                summary["skipped"] = "market closed"
                return summary
        summary["news"] = news.ingest(db, self.alp, self.s, cfg, self.http, self.extra)
        rows = db.q("SELECT * FROM news WHERE status='new' ORDER BY (source_kind!='news') DESC, published_at DESC LIMIT 20")
        summary["analyzed"] = agents.analyze(self.llm, db, rows)
        self._exits(cfg, clock)
        if is_open:
            summary["decisions"] = self._trade(cfg, clock)
        self.snapshot()
        return summary

    def _trade(self, cfg: Dict[str, Any], clock: Dict[str, Any]) -> Dict[str, int]:
        db = self.db
        allowed = (self.pilot_active() and not cfg["trading_paused"])
        acct = self.alp.account()
        equity, cash = float(acct["equity"]), float(acct["cash"])
        open_trades = db.q("SELECT * FROM trades WHERE status IN ('open','pending_entry','closing')")
        held = sorted({t["ticker"] for t in open_trades})
        cands = db.q("SELECT * FROM news WHERE status='analyzed' AND ticker IS NOT NULL AND impact>=? "
                     "AND sentiment IN ('positive','negative') ORDER BY impact DESC LIMIT 15", (cfg["min_impact"],))
        # mark everything we consider as consumed so it is never decided twice
        for r in cands:
            db.x("UPDATE news SET status='decided' WHERE id=?", (r["id"],))
        decisions = agents.decide(self.llm, db, cfg, cands, held, equity, cash)
        counts = {"buy": 0, "sell": 0, "rejected": 0}
        for d in decisions:
            n = d["news"]
            src_score = n["reliability"]
            wconf = round(0.6 * d["confidence"] + 0.4 * src_score, 4)
            did = db.x("INSERT INTO decisions(ts,news_id,ticker,action,confidence,weighted_confidence,size_pct,hold_days,expected_impact,risk,rationale,source_url,verdict) "
                       "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (utcnow(), n["id"], n["ticker"], d["action"], d["confidence"], wconf, d["size_pct"], d["hold_days"],
                        d["expected_impact"], d["risk"], d["rationale"], n["url"], "pending"))
            if d["action"] == "reject":
                db.x("UPDATE decisions SET verdict='ai_rejected',reject_reason=? WHERE id=?", (d["reject_reason"] or "AI judged evidence insufficient", did))
                counts["rejected"] += 1
            elif d["action"] == "sell":
                t = next((t for t in open_trades if t["ticker"] == n["ticker"] and t["status"] == "open"), None)
                if t:
                    self._close(t, f"negative news: {n['headline'][:120]}")
                    db.x("UPDATE decisions SET verdict='executed' WHERE id=?", (did,))
                    counts["sell"] += 1
                else:
                    db.x("UPDATE decisions SET verdict='rejected',reject_reason=? WHERE id=?", ("long-only: no open position to sell", did))
                    counts["rejected"] += 1
            else:
                reasons = self._buy(d, n, did, wconf, cfg, clock, allowed)
                if reasons:
                    db.x("UPDATE decisions SET verdict='rejected',reject_reason=? WHERE id=?", ("; ".join(reasons), did))
                    db.log("INFO", "risk", f"REJECTED {n['ticker']}: {'; '.join(reasons)}")
                    counts["rejected"] += 1
                else:
                    db.x("UPDATE decisions SET verdict='executed' WHERE id=?", (did,))
                    counts["buy"] += 1
        return counts

    def _buy(self, d, n, did, wconf, cfg, clock, allowed) -> List[str]:
        db, tk = self.db, n["ticker"]
        asset = self.alp.asset(tk)
        try:
            price = self.alp.latest_price(tk)
        except Exception as e:
            return [f"price unavailable: {e}"]
        acct = self.alp.account()
        equity, cash, bp = float(acct["equity"]), float(acct["cash"]), float(acct.get("buying_power", acct["cash"]))
        pos = {p["symbol"]: float(p["market_value"]) for p in self.alp.positions()}
        opn = db.q("SELECT * FROM trades WHERE status IN ('open','pending_entry','closing')")
        pending = sum(t["est_cost"] or 0 for t in opn if t["status"] == "pending_entry")
        size_pct = max(d["size_pct"], 1.0) * (0.5 + 0.5 * wconf)  # transparent: scale AI size by weighted confidence
        qty = risk.size_qty(price, equity, size_pct, cfg)
        cid = f"anch-n{n['id']}-{tk}-buy"
        pub = datetime.fromisoformat(n["published_at"].replace("Z", "+00:00"))
        age_h = (datetime.now(timezone.utc) - pub).total_seconds() / 3600
        mins_left = (datetime.fromisoformat(clock["next_close"]) - self.now()).total_seconds() / 60
        last_day = self.today().isoformat() >= self.s.pilot_end
        ctx = {"ticker": tk, "qty": qty, "price": price, "equity": equity, "cash": cash, "buying_power": bp, "committed": pending,
               "held_value": pos.get(tk, 0.0), "open_tickers": {t["ticker"] for t in opn}, "open_count": len(opn),
               "trades_today": db.one("SELECT COUNT(*) c FROM trades WHERE open_date=?", (self.today().isoformat(),))["c"],
               "sector": n["sector"], "event_type": n["event_type"], "source_kind": n["source_kind"], "news_age_hours": age_h,
               "client_order_id": cid, "existing_client_ids": {r["client_order_id"] for r in db.q("SELECT client_order_id FROM trades")},
               "open_order_tickers": {o["symbol"] for o in self.alp.orders("open")}, "confidence": wconf,
               "trading_allowed": allowed and mins_left > (150 if last_day else 20),  # last pilot day: stop opening early so we can exit same day
               "tradable": bool(asset and asset.get("tradable") and asset.get("status") == "active")}
        bad = risk.validate_buy(ctx, cfg)
        if bad:
            return bad
        hold = min(d["hold_days"], cfg["max_hold_days"], risk.HARD_MAX_HOLD_DAYS)
        deadline = min(add_trading_days(self.today(), hold).isoformat(), max(self.s.pilot_end, self.today().isoformat()))
        try:
            tid = db.x("INSERT INTO trades(ticker,decision_id,news_id,source,source_url,headline,rationale,risk,qty,est_cost,client_order_id,opened_at,open_date,deadline_date,status) "
                       "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (tk, did, n["id"], n["source"], n["url"], n["headline"], d["rationale"], d["risk"], qty, qty * price, cid,
                        utcnow(), self.today().isoformat(), deadline, "pending_entry"))
        except INTEGRITY:
            return ["duplicate client order id"]
        try:
            o = self.alp.submit_order(tk, qty, "buy", cid)
        except Exception as e:
            db.x("UPDATE trades SET status='failed',exit_reason=? WHERE id=?", (f"order submit failed: {e}"[:300], tid))
            return [f"order submit failed: {e}"]
        db.x("UPDATE trades SET entry_order_id=? WHERE id=?", (o["id"], tid))
        db.log("INFO", "exec", f"BUY {qty} {tk} (~${price:.2f}) order {o['id']} news#{n['id']}")
        self._wait_fill(lambda: self._sync_orders())
        return []

    # ---------- exits ----------
    def _exits(self, cfg: Dict[str, Any], clock: Dict[str, Any]) -> None:
        if not clock["is_open"]:
            return
        today = self.today().isoformat()
        local = self.now()
        for t in self.db.q("SELECT * FROM trades WHERE status='open'"):
            try:
                price = self.alp.latest_price(t["ticker"])
            except Exception as e:
                self.db.log("WARN", "exit", f"no price for {t['ticker']}: {e}")
                price = None
            reason = None
            if price and t["entry_price"]:
                chg = (price / t["entry_price"] - 1) * 100
                if chg <= -cfg["stop_loss_pct"]:
                    reason = f"stop-loss hit ({chg:.1f}%)"
                elif chg >= cfg["take_profit_pct"]:
                    reason = f"take-profit hit (+{chg:.1f}%)"
            mins_left = (datetime.fromisoformat(clock["next_close"]) - local).total_seconds() / 60
            if today > t["deadline_date"]:
                reason = "OVERDUE: past 3-trading-day deadline"
            elif today == t["deadline_date"] and (mins_left <= 120 or today >= self.s.pilot_end and mins_left <= 150):
                reason = "holding-period deadline reached"
            elif today >= self.s.pilot_end and mins_left <= 90:
                reason = "pilot window ending: flatten"
            if reason:
                self._close(t, reason)

    def _close(self, t: Dict[str, Any], reason: str) -> None:
        cid = f"anch-t{t['id']}-sell"
        try:
            o = self.alp.submit_order(t["ticker"], t["qty"], "sell", cid)
        except Exception as e:
            self.db.log("ERROR", "exec", f"sell {t['ticker']} failed: {e}")
            return
        self.db.x("UPDATE trades SET status='closing',exit_order_id=?,exit_reason=? WHERE id=?", (o["id"], reason, t["id"]))
        self.db.log("INFO", "exec", f"SELL {t['qty']} {t['ticker']} — {reason}")
        self._wait_fill(lambda: self._sync_orders())

    def _wait_fill(self, fn, tries: int = 6) -> None:
        for _ in range(tries):
            fn()
            if not self.db.q("SELECT 1 FROM trades WHERE status IN ('pending_entry','closing')"):
                return
            time.sleep(2)

    def monitor(self) -> Dict[str, Any]:
        def job():
            cfg = get_cfg(self.db)
            self._sync_orders()
            self._exits(cfg, self.alp.clock())
            self.snapshot()
            return {"open": len(self.db.q("SELECT 1 FROM trades WHERE status='open'"))}
        return self.run("monitor", job) or {}

    # ---------- order reconciliation + learning ----------
    def _sync_orders(self) -> None:
        for t in self.db.q("SELECT * FROM trades WHERE status IN ('pending_entry','closing')"):
            oid = t["entry_order_id"] if t["status"] == "pending_entry" else t["exit_order_id"]
            if not oid:
                continue
            o = self.alp.get_order(oid)
            st = o.get("status")
            if st == "filled":
                px = float(o["filled_avg_price"])
                if t["status"] == "pending_entry":
                    self.db.x("UPDATE trades SET status='open',entry_price=?,qty=? WHERE id=?", (px, int(float(o["filled_qty"])), t["id"]))
                else:
                    pnl = (px - t["entry_price"]) * t["qty"]
                    pct = (px / t["entry_price"] - 1) * 100
                    self.db.x("UPDATE trades SET status='closed',exit_price=?,closed_at=?,pnl=?,pnl_pct=?,direction_correct=? WHERE id=?",
                              (px, utcnow(), pnl, pct, 1 if pnl > 0 else 0, t["id"]))
                    learning.record_outcome(self.db, self.db.one("SELECT * FROM trades WHERE id=?", (t["id"],)))
            elif st in ("canceled", "expired", "rejected"):
                if t["status"] == "pending_entry":
                    self.db.x("UPDATE trades SET status='failed',exit_reason=? WHERE id=?", (f"entry order {st}", t["id"]))
                else:  # exit order failed: reopen so the monitor retries
                    self.db.x("UPDATE trades SET status='open' WHERE id=?", (t["id"],))
