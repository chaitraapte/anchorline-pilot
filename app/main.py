"""FastAPI app: role-based dashboard API + the autonomous scheduler (runs with nobody logged in)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import threading
import time
from typing import Any, Dict, Optional

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from . import reports
from .alpaca import Alpaca
from .calendar import ET, now_et
from .config_store import get_cfg
from .db import DB
from .emailer import Mailer
from .engine import Engine
from .llm import LLM
from .settings import Settings

STATIC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static")
ROLES = ("karthik", "anand", "family")


def make_token(secret: str, role: str, ttl: int = 12 * 3600) -> str:
    p = base64.urlsafe_b64encode(json.dumps({"r": role, "e": int(time.time()) + ttl}).encode()).decode()
    return p + "." + hmac.new(secret.encode(), p.encode(), hashlib.sha256).hexdigest()


def read_token(secret: str, tok: str) -> Optional[str]:
    try:
        p, sig = tok.split(".")
        if not hmac.compare_digest(sig, hmac.new(secret.encode(), p.encode(), hashlib.sha256).hexdigest()):
            return None
        d = json.loads(base64.urlsafe_b64decode(p))
        return d["r"] if d["e"] > time.time() else None
    except Exception:
        return None


class Login(BaseModel):
    role: str
    password: str


class Run(BaseModel):
    job: str


def create_app(s: Optional[Settings] = None, engine: Optional[Engine] = None, mailer: Optional[Mailer] = None, start_scheduler: Optional[bool] = None) -> FastAPI:
    s = s or Settings.from_env()
    db = DB(s.db_path)
    for m in s.missing():
        db.log("WARN", "startup", f"missing configuration: {m}")
    if engine is None:
        try:
            llm = LLM(s, db)
            engine = Engine(db, Alpaca(s), llm, s)
            mailer = mailer or Mailer(s, db, llm)
        except Exception as e:
            db.log("ERROR", "startup", f"engine not started: {e}")
    app = FastAPI(title="Anchorline Capital — Autonomous Pilot")
    app.state.s, app.state.db, app.state.engine, app.state.mailer = s, db, engine, mailer
    pw = {"karthik": s.pw_karthik, "anand": s.pw_anand, "family": s.pw_family}

    def need(*allowed: str):
        """Sign-in disabled by request: every view is open. (Kept as a hook so auth can be re-enabled.)"""
        return lambda: allowed[0]

    # ---------- data builders ----------
    def portfolio() -> Dict[str, Any]:
        if not engine:
            raise HTTPException(503, "Alpaca/engine not configured: " + "; ".join(s.missing()))
        a = engine.alp.account()
        eq, cash, last = float(a["equity"]), float(a["cash"]), float(a.get("last_equity") or a["equity"])
        pos = [{"symbol": p["symbol"], "qty": float(p["qty"]), "avg_entry": float(p["avg_entry_price"]), "price": float(p["current_price"]),
                "value": float(p["market_value"]), "pl": float(p["unrealized_pl"]), "pl_pct": float(p["unrealized_plpc"]) * 100} for p in engine.alp.positions()]
        series = [{"t": r["ts"], "equity": r["equity"]} for r in db.q("SELECT ts,equity FROM equity ORDER BY ts")]
        daily = [{"day": r["day"], "equity": r["equity"]} for r in db.q("SELECT day, equity FROM equity WHERE ts IN (SELECT MAX(ts) FROM equity GROUP BY day) ORDER BY day")]
        return {"data_source": "Alpaca PAPER account (real prices, pretend money)", "simulated": False,
                "equity": eq, "cash": cash, "start": s.initial_capital, "pnl": eq - s.initial_capital, "pnl_pct": (eq / s.initial_capital - 1) * 100,
                "daily_pnl": eq - last, "daily_pct": (eq / last - 1) * 100, "positions": pos, "series": series, "daily": daily}

    def trade_rows(limit: int = 200):
        return db.q("SELECT * FROM trades WHERE status!='failed' ORDER BY id DESC LIMIT ?", (limit,))

    # ---------- routes ----------
    @app.get("/api/health")
    def health():
        last = db.one("SELECT job,status,ended_at FROM runs WHERE job='cycle' ORDER BY id DESC LIMIT 1")
        return {"ok": True, "env": s.app_env, "engine": bool(engine), "scheduler": bool(getattr(app.state, "sched", None)),
                "paper_only": True, "missing_config": s.missing(), "last_cycle": last}

    @app.get("/api/anand")
    def anand(role: str = Depends(need("anand", "karthik"))):
        p = portfolio()
        t = db.q("SELECT status,pnl FROM trades")
        closed = [x for x in t if x["status"] == "closed"]
        p.update({"trades_closed": len(closed), "trades_open": sum(1 for x in t if x["status"] in ("open", "closing", "pending_entry")),
                  "win_rate": (sum(1 for x in closed if (x["pnl"] or 0) > 0) / len(closed) * 100) if closed else None,
                  "realised_pnl": sum(x["pnl"] or 0 for x in closed),
                  "activity": [{"ticker": r["ticker"], "status": r["status"], "opened": r["opened_at"], "pnl": r["pnl"]} for r in trade_rows(30)]})
        return p

    @app.get("/api/family")
    def family(role: str = Depends(need("family", "anand", "karthik"))):
        p = portfolio()
        sh = s.family_share_pct / 100
        tot = p["equity"] or 1
        hold = [{"symbol": h["symbol"], "weight_pct": h["value"] / tot * 100, "value": h["value"] * sh, "pl": h["pl"] * sh} for h in p["positions"]]
        hold.append({"symbol": "Cash", "weight_pct": p["cash"] / tot * 100, "value": p["cash"] * sh, "pl": 0})
        return {"family": s.family_name, "data_source": p["data_source"], "simulated": False,
                "model": f"Allocation model (assumption, not actual contributions): the 14 families are assumed to hold equal {s.family_share_pct:.2f}% shares of the pooled portfolio.",
                "share_pct": s.family_share_pct, "start": p["start"] * sh, "value": p["equity"] * sh, "pnl": p["pnl"] * sh, "pnl_pct": p["pnl_pct"],
                "daily_pnl": p["daily_pnl"] * sh, "holdings": hold, "series": [{"t": x["t"], "value": x["equity"] * sh} for x in p["series"]]}

    @app.get("/api/karthik")
    def karthik(role: str = Depends(need("karthik"))):
        p = portfolio()
        days = [r["day"] for r in db.q("SELECT DISTINCT day FROM costs UNION SELECT DISTINCT day FROM equity ORDER BY day DESC LIMIT 14")]
        src = db.q("SELECT * FROM sources ORDER BY score DESC")
        return {**p, "trades": trade_rows(), "sources": src,
                "decisions": db.q("SELECT d.*, n.headline FROM decisions d LEFT JOIN news n ON n.id=d.news_id ORDER BY d.id DESC LIMIT 100"),
                "news": db.q("SELECT id,headline,published_at,source,url,ticker,sentiment,impact,reliability,explanation,status FROM news ORDER BY id DESC LIMIT 100"),
                "costs": [{"day": d, **reports.day_cost(db, s, d)} for d in days],
                "logs": db.q("SELECT ts,level,module,msg FROM logs ORDER BY id DESC LIMIT 150"),
                "runs": db.q("SELECT * FROM runs ORDER BY id DESC LIMIT 30"),
                "config": get_cfg(db), "config_audit": db.q("SELECT * FROM config_audit ORDER BY id DESC LIMIT 50"),
                "emails": db.q("SELECT id,ts,sender,subject,classification,outcome FROM emails ORDER BY id DESC LIMIT 30"),
                "reports": db.q("SELECT day,subject,status,sent_at FROM reports ORDER BY day DESC LIMIT 10"),
                "outbox": db.q("SELECT ts,to_addr,subject,status,error FROM outbox ORDER BY id DESC LIMIT 20"),
                "completed_trades": db.one("SELECT COUNT(*) c FROM trades WHERE status='closed'")["c"], "missing_config": s.missing()}

    @app.post("/api/karthik/run")
    def run_job(b: Run, role: str = Depends(need("karthik"))):
        if not engine:
            raise HTTPException(503, "engine not configured")
        jobs = {"cycle": engine.cycle, "monitor": engine.monitor,
                "report": lambda: engine.run("manual_report", lambda: reports.send_daily(db, engine.alp, s, mailer, now_et().date(), force=True)),
                "email": lambda: engine.run("manual_email", mailer.poll)}
        if b.job not in jobs:
            raise HTTPException(400, "job must be one of " + ",".join(jobs))
        return {"job": b.job, "result": jobs[b.job]()}

    def _cron_jobs():
        return {"cycle": engine.cycle,
                "email": job_email,
                "report": job_report}

    @app.api_route("/api/cron/{job}", methods=["GET", "POST"])
    def cron(job: str, authorization: str = Header(default="")):
        """Called by the external timer (GitHub Actions) because Vercel functions cannot run a background scheduler."""
        secret = os.environ.get("CRON_SECRET")
        if not secret:
            raise HTTPException(503, "CRON_SECRET not configured")
        if not hmac.compare_digest(authorization, "Bearer " + secret):
            raise HTTPException(401, "bad cron token")
        if not engine:
            raise HTTPException(503, "engine not configured: " + "; ".join(s.missing()))
        jobs = _cron_jobs()
        if job not in jobs:
            raise HTTPException(400, "job must be one of " + ",".join(jobs))
        return {"job": job, "result": jobs[job]()}

    @app.get("/")
    def index():
        return FileResponse(os.path.join(STATIC, "index.html"))

    # ---------- autonomous scheduler ----------
    def job_email():
        if not (s.gmail_address and s.gmail_app_password):
            return "email not configured (no Gmail credentials): inbox not read"
        if mailer and engine:
            return engine.run("email_poll", mailer.poll)

    def job_report():
        return engine.run("daily_report", lambda: reports.send_daily(db, engine.alp, s, mailer, now_et().date()))

    if (s.scheduler_enabled if start_scheduler is None else start_scheduler) and engine:
        sc = BackgroundScheduler(timezone=ET, job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 3600})
        sc.add_job(engine.cycle, "interval", minutes=20, id="cycle")
        sc.add_job(engine.monitor, "interval", minutes=10, id="monitor")
        sc.add_job(job_email, "interval", minutes=5, id="email")
        sc.add_job(job_report, "cron", day_of_week="mon-fri", hour=8, minute=30, id="report")  # 08:30 ET = 19:00 IST
        sc.start()
        app.state.sched = sc
        # catch-up after a restart / outage: send today's report if the slot was missed, and run a cycle now
        def catchup():
            n = now_et()
            if (n.hour, n.minute) >= (8, 30) and n.hour < 16:
                job_report()
            engine.cycle()
        threading.Thread(target=catchup, daemon=True).start()
    return app


def app_factory() -> FastAPI:
    return create_app()
