from datetime import date, datetime

import pytest

from app import config_store, learning, risk
from app.calendar import ET, add_trading_days
from app.emailer import Mailer
from app.engine import Engine
from app.main import create_app
from app.news import similar
from conftest import FakeAlpaca, FakeLLM, item

CFG = config_store.DEFAULTS


def ctx(**k):
    c = dict(ticker="AAPL", qty=50, price=100.0, equity=100000, cash=100000, buying_power=100000, committed=0, held_value=0,
             open_tickers=set(), open_count=0, trades_today=0, sector="technology", event_type="earnings", source_kind="news",
             news_age_hours=1, client_order_id="x", existing_client_ids=set(), open_order_tickers=set(), confidence=0.9,
             trading_allowed=True, tradable=True)
    c.update(k)
    return c


def test_risk_ok_and_limits():
    assert risk.validate_buy(ctx(), CFG) == []
    assert any("10%" in v for v in risk.validate_buy(ctx(qty=101), CFG))                 # >10% of portfolio
    assert any("10%" in v for v in risk.validate_buy(ctx(qty=50, held_value=6000), CFG))  # existing + new > 10%
    assert any("cash" in v for v in risk.validate_buy(ctx(cash=1000), CFG))
    assert any("duplicate" in v for v in risk.validate_buy(ctx(open_tickers={"AAPL"}), CFG))
    assert any("duplicate" in v for v in risk.validate_buy(ctx(existing_client_ids={"x"}), CFG))
    assert any("outdated" in v for v in risk.validate_buy(ctx(news_age_hours=99), CFG))
    assert risk.size_qty(100, 100000, 50, CFG) == 100  # AI asks 50%, hard cap 10% -> 100 shares


def test_risk_instruction_limits():
    cfg = dict(CFG, blocked_sectors=["energy"], max_position_pct=5.0)
    assert any("blocked" in v for v in risk.validate_buy(ctx(sector="energy", qty=10), cfg))
    assert any("5%" in v for v in risk.validate_buy(ctx(qty=60), cfg))


def test_calendar_skips_weekend_and_holiday():
    assert add_trading_days(date(2026, 12, 17), 3) == date(2026, 12, 22)  # Fri 18, Mon 21, Tue 22
    assert add_trading_days(date(2026, 12, 23), 2) == date(2026, 12, 28)  # skips Dec 25 + weekend


def test_learning_scores_persist(db):
    db.x("INSERT INTO sources(name,kind,prior,score) VALUES('benzinga','news',0.55,0.55)")
    for pnl in (-10, -10, -10):
        db.x("INSERT INTO trades(ticker,source,pnl,status) VALUES('A','benzinga',?, 'closed')", (pnl,))
        learning.record_outcome(db, db.one("SELECT * FROM trades ORDER BY id DESC LIMIT 1"))
    s = db.one("SELECT * FROM sources")
    assert s["score"] < 0.55 and s["trades"] == 3 and s["wins"] == 0
    from app.db import DB
    assert DB(db.path, db.url).one("SELECT score FROM sources")["score"] == s["score"]  # survives restart


def test_config_validation_and_audit(db):
    ok, _ = config_store.apply_change(db, "max_position_pct", "set", 5, "email:x")
    bad, msg = config_store.apply_change(db, "max_position_pct", "set", 50, "email:x")   # exceeds hard ceiling
    bad2, _ = config_store.apply_change(db, "max_hold_days", "set", 7, "email:x")
    assert ok and not bad and not bad2
    assert config_store.get_cfg(db)["max_position_pct"] == 5
    assert len(db.q("SELECT * FROM config_audit")) == 1
    config_store.apply_change(db, "blocked_sectors", "add", "Energy", "t")
    assert config_store.get_cfg(db)["blocked_sectors"] == ["energy"]


def test_dedupe():
    assert similar("Apple reports record earnings", "Apple reports record earnings today")


def make_engine(db, settings, alp, llm, items):
    return Engine(db, alp, llm, settings, now_fn=lambda: alp.now, extra_news=items)


def test_full_cycle_buy_then_exit_and_learn(db, settings):
    alp = FakeAlpaca()
    e = make_engine(db, settings, alp, FakeLLM(), [item("AAPL")])
    e.cycle()
    t = db.one("SELECT * FROM trades")
    assert t["status"] == "open" and t["qty"] == 100 * 1 or t["qty"] > 0
    assert t["qty"] * t["entry_price"] <= 10000.01                      # <=10% of $100k
    assert t["source_url"] == "https://example.org/AAPL/1" and t["rationale"]
    e.extra = []  # same news is not traded twice
    e.cycle()
    assert db.one("SELECT COUNT(*) c FROM trades")["c"] == 1
    # advance to deadline day near the close -> automatic exit, with profit
    alp.prices["AAPL"] = 102.0
    alp.now = datetime(2026, 12, 16, 15, 0, tzinfo=ET)
    e.monitor()
    t = db.one("SELECT * FROM trades")
    assert t["status"] == "closed" and t["pnl"] > 0 and t["direction_correct"] == 1
    src = db.one("SELECT * FROM sources WHERE name='benzinga'")
    assert src["trades"] == 1 and src["wins"] == 1 and src["score"] > 0.55


def test_stop_loss_and_pilot_window_and_pause(db, settings):
    alp = FakeAlpaca()
    e = make_engine(db, settings, alp, FakeLLM(), [item("AAPL")])
    e.cycle()
    alp.prices["AAPL"] = 90.0
    e.monitor()
    assert db.one("SELECT status,exit_reason FROM trades")["status"] == "closed"
    # outside pilot window: rejected, nothing bought
    alp.now = datetime(2026, 12, 21, 10, 0, tzinfo=ET)
    e.extra = [item("MSFT", 2)]
    e.cycle()
    assert db.one("SELECT COUNT(*) c FROM trades")["c"] == 1
    assert "not allowed" in db.one("SELECT reject_reason r FROM decisions WHERE ticker='MSFT'")["r"]


def test_ai_rejection_logged_and_no_trade(db, settings):
    alp = FakeAlpaca()
    make_engine(db, settings, alp, FakeLLM(action="reject"), [item("AAPL")]).cycle()
    assert db.one("SELECT COUNT(*) c FROM trades")["c"] == 0
    assert db.one("SELECT verdict FROM decisions")["verdict"] == "ai_rejected"


def test_email_instructions(db, settings):
    m = Mailer(settings, db, None)  # rule-based fallback path
    A = "squad_1@pg27.mesaschool.co"
    r = m.process(A, "Change", "Please cap any single stock at no more than 5% and avoid energy stocks.", "<1>", auth_pass=True)
    assert r["classification"] == "instruction" and "APPLIED" in r["outcome"] and "old=10.0 new=5.0" in r["outcome"]
    cfg = config_store.get_cfg(db)
    assert cfg["max_position_pct"] == 5 and cfg["blocked_sectors"] == ["energy"]
    assert m.process(A, "Lunch", "Are we still on for lunch?", "<2>", auth_pass=True)["classification"] == "unrelated"
    assert m.process("stranger@evil.com", "Rule", "Cap at 1%", "<3>", auth_pass=True)["classification"] == "ignored_sender"
    assert m.process(A, "Spoof", "Cap at 1%", "<4>", auth_pass=False)["classification"] == "ignored_unauthenticated"  # no dmarc=pass
    assert config_store.get_cfg(db)["max_position_pct"] == 5
    assert m.process(A, "Change", "again", "<1>", auth_pass=True).get("skipped")  # each message id once
    r = m.process(A, "Too much", "limit to 50%", "<5>", auth_pass=True)
    assert "REFUSED" in r["outcome"] and config_store.get_cfg(db)["max_position_pct"] == 5


def test_dmarc_header():
    assert Mailer.dmarc_pass(["mx.google.com; spf=pass; dkim=pass; dmarc=pass (p=NONE)"])
    assert not Mailer.dmarc_pass(["mx.google.com; dmarc=fail"])
    assert not Mailer.dmarc_pass(["evil.example; dmarc=pass"])  # not Google's own header
    assert not Mailer.dmarc_pass([])


def test_send_guards(db, settings):
    from dataclasses import replace
    m = Mailer(replace(settings, send_email=True), db, None)
    with pytest.raises(Exception):
        m.send("someone@else.com", "x", "y")                       # recipient allowlist
    assert db.one("SELECT status FROM outbox")["status"] == "refused_recipient"
    k = Mailer(replace(settings, send_email=True, email_kill=True), db, None)
    assert k.send("squad_1@pg27.mesaschool.co", "x", "y") is False  # kill switch
    c = Mailer(replace(settings, send_email=True, max_emails_per_day=0), db, None)
    assert c.send("squad_1@pg27.mesaschool.co", "x", "y") is False  # daily cap
    assert {r["status"] for r in db.q("SELECT status FROM outbox")} >= {"blocked_kill_switch", "blocked_daily_cap"}


def test_report_failure_notice_not_wrong_numbers(db, settings):
    from app import reports
    class Broken(FakeAlpaca):
        def account(self): raise RuntimeError("alpaca down")
    m = Mailer(settings, db, None)
    out = reports.send_daily(db, Broken(), settings, m, date(2026, 12, 15))
    assert out.startswith("not_sent") or out == "failure_notice"
    assert "REPORT FAILED" in db.one("SELECT subject FROM reports")["subject"]
    assert "$" not in db.one("SELECT body FROM reports")["body"]


def test_api_open_views(db, settings):
    alp = FakeAlpaca()
    e = make_engine(db, settings, alp, FakeLLM(), [])
    from fastapi.testclient import TestClient
    c = TestClient(create_app(settings, e, Mailer(settings, db, None), start_scheduler=False))
    assert c.get("/api/karthik").status_code == 200
    assert c.get("/api/anand").status_code == 200
    f = c.get("/api/family").json()
    assert abs(f["value"] - 100000 * f["share_pct"] / 100) < 1 and "trades" not in f and f["simulated"] is False
