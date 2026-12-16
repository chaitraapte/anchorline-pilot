"""Live integration check: python -m scripts.check  (needs your env vars). Prints PASS/FAIL per integration."""
import imaplib, smtplib, sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.settings import Settings
from app.db import DB
from app.alpaca import Alpaca
from app.llm import LLM

s = Settings.from_env()
db = DB(s.db_path)

def t(name, fn):
    try:
        print(f"PASS  {name}: {fn()}")
    except Exception as e:
        print(f"FAIL  {name}: {e}")

a = None
try:
    a = Alpaca(s)
except Exception as e:
    print("FAIL  alpaca init:", e)
if a:
    t("Alpaca account (paper)", lambda: {k: a.account()[k] for k in ("status", "equity", "cash", "buying_power")})
    t("Alpaca market clock", lambda: a.clock())
    t("Alpaca price AAPL", lambda: a.latest_price("AAPL"))
    t("Alpaca news", lambda: f"{len(a.news(limit=5))} items, first: {(a.news(limit=1) or [{}])[0].get('url')}")
from app.news import fetch_sec
import httpx
t("SEC EDGAR 8-K feed", lambda: f"{len(fetch_sec(db, s, httpx.Client(timeout=20)))} usable filings")
t("LLM JSON call", lambda: LLM(s, db).json("Return JSON {\"ok\":true}", "{}", "check", 50))
def smtp():
    with smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, timeout=20) as m: m.login(s.gmail_address, s.gmail_app_password)
    return "login ok"
def imap():
    with imaplib.IMAP4_SSL(s.imap_host) as m: m.login(s.gmail_address, s.gmail_app_password); return m.select("INBOX")[0]
t("SMTP login", smtp); t("IMAP login", imap)
