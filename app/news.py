"""News + filings ingestion. Real sources only: Alpaca News API (Benzinga feed) and SEC EDGAR 8-K feed.
Nothing is invented: every stored item carries the URL returned by the source."""
from __future__ import annotations

import hashlib
import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import httpx

from .db import DB, utcnow
from .settings import Settings

SOURCE_PRIORS = {"sec_filing": 0.85, "press_release": 0.7, "news": 0.55}
NOISE = re.compile(r"(stocks? (moving|to watch)|top (gainers|losers)|movers|pre-?market|after-?hours|"
                   r"options? (activity|flow)|why .* (shares|stock) (are|is) (trading|moving)|"
                   r"price target (raised|lowered|maintained)|analyst ratings?|what'?s going on|"
                   r"\bETF\b.*\b(flows?|inflows?)|week ahead|market wrap|futures)", re.I)
GOOD_8K_ITEMS = ("1.01", "1.02", "2.01", "2.02", "2.05", "5.02", "8.01")
STOP = {"the", "a", "an", "of", "to", "in", "for", "on", "and", "as", "at", "by", "with", "from", "is", "its"}


def _tokens(s: str) -> set:
    return {w for w in re.findall(r"[a-z0-9]+", s.lower()) if w not in STOP}


def similar(a: str, b: str, thr: float = 0.75) -> bool:
    ta, tb = _tokens(a), _tokens(b)
    return bool(ta and tb) and len(ta & tb) / len(ta | tb) >= thr


def source_name(item_source: str, kind: str) -> str:
    return "sec_8k" if kind == "sec_filing" else (item_source or "unknown").lower()


TICKER_RE = re.compile(r"\((?:NASDAQ|NYSE|NYSE American|Nasdaq)\s*:\s*([A-Z]{1,5})\)")


def ensure_source(db: DB, name: str, kind: str) -> float:
    r = db.one("SELECT score FROM sources WHERE name=?", (name,))
    if r:
        return r["score"]
    prior = SOURCE_PRIORS.get(kind, 0.5)
    db.x("INSERT INTO sources(name,kind,prior,score,updated_at) VALUES(?,?,?,?,?)", (name, kind, prior, prior, utcnow()))
    return prior


def fetch_alpaca(alp, hours: float) -> List[Dict[str, Any]]:
    start = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    out = []
    for n in alp.news(limit=50, start=start):
        if not n.get("url") or not n.get("headline"):
            continue
        out.append({"headline": n["headline"], "summary": (n.get("summary") or "")[:600],
                    "published_at": n.get("created_at"), "source": n.get("source") or "benzinga",
                    "kind": "news", "url": n["url"], "tickers": n.get("symbols") or []})
    return out


def fetch_prnewswire(c: httpx.Client) -> List[Dict[str, Any]]:
    """Official company press releases (PR Newswire RSS). Tickers come from the release text, e.g. '(NASDAQ: ABC)'."""
    r = c.get("https://www.prnewswire.com/rss/news-releases-list.rss", headers={"User-Agent": "Mozilla/5.0"})
    r.raise_for_status()
    out = []
    for it in ET.fromstring(r.content).iter("item"):
        title, link = it.findtext("title", ""), it.findtext("link", "")
        desc = re.sub(r"<[^>]+>", " ", it.findtext("description", "") or "")
        tks = list(dict.fromkeys(TICKER_RE.findall(title + " " + desc)))
        if not (title and link and tks):
            continue
        try:
            from email.utils import parsedate_to_datetime
            pub = parsedate_to_datetime(it.findtext("pubDate", "")).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except Exception:
            continue
        out.append({"headline": title, "summary": " ".join(desc.split())[:500], "published_at": pub, "source": "prnewswire",
                    "kind": "press_release", "url": link, "tickers": tks})
    return out


def _cik_map(db: DB, s: Settings, c: httpx.Client) -> Dict[int, str]:
    raw = db.kv_get("sec_tickers")
    day = db.kv_get("sec_tickers_day")
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if raw and day == today:
        return {int(k): v for k, v in json.loads(raw).items()}
    r = c.get("https://www.sec.gov/files/company_tickers.json", headers={"User-Agent": s.sec_user_agent})
    r.raise_for_status()
    m = {int(v["cik_str"]): v["ticker"] for v in r.json().values()}
    db.kv_set("sec_tickers", json.dumps(m))
    db.kv_set("sec_tickers_day", today)
    return m


def fetch_sec(db: DB, s: Settings, c: httpx.Client) -> List[Dict[str, Any]]:
    url = "https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=8-K&owner=include&count=60&output=atom"
    r = c.get(url, headers={"User-Agent": s.sec_user_agent})
    r.raise_for_status()
    ciks = _cik_map(db, s, c)
    ns = {"a": "http://www.w3.org/2005/Atom"}
    out = []
    for e in ET.fromstring(r.text).findall("a:entry", ns):
        title = e.findtext("a:title", "", ns)
        link = e.find("a:link", ns)
        summ = re.sub(r"<[^>]+>", " ", e.findtext("a:summary", "", ns) or "")
        m = re.match(r"8-K\s*-\s*(.+?)\s*\((\d{10})\)", title)
        if not (m and link is not None):
            continue
        items = [i for i in GOOD_8K_ITEMS if f"Item {i}" in summ]
        tk = ciks.get(int(m.group(2)))
        if not (items and tk):
            continue
        desc = " ".join(summ.split())[:400]
        out.append({"headline": f"{m.group(1)} files 8-K: {desc[:160]}", "summary": desc,
                    "published_at": e.findtext("a:updated", "", ns), "source": "sec_8k", "kind": "sec_filing",
                    "url": link.get("href"), "tickers": [tk]})
    return out


def ingest(db: DB, alp, s: Settings, cfg: Dict[str, Any], http: Optional[httpx.Client] = None,
           extra: Optional[List[Dict[str, Any]]] = None) -> Dict[str, int]:
    """Fetch, dedupe, age-check and store. Returns counts by resulting status."""
    items: List[Dict[str, Any]] = list(extra or [])
    c = http or httpx.Client(timeout=20)
    for name, fn in (("alpaca_news", lambda: fetch_alpaca(alp, cfg["news_max_age_hours"])),
                     ("sec_edgar", lambda: fetch_sec(db, s, c)),
                     ("prnewswire", lambda: fetch_prnewswire(c))):
        if extra is not None:
            break
        try:
            items += fn()
        except Exception as e:  # a failing source must be visible, not fatal
            db.log("ERROR", "news", f"{name} fetch failed: {e}")
    counts: Dict[str, int] = {}
    now = datetime.now(timezone.utc)
    for it in items:
        uid = hashlib.sha1((it["url"] + it["headline"]).encode()).hexdigest()
        if db.one("SELECT 1 FROM news WHERE uid=?", (uid,)):
            continue
        tickers = [t for t in it["tickers"] if re.fullmatch(r"[A-Z]{1,5}", t or "")]
        status = "new"
        try:
            pub = datetime.fromisoformat(it["published_at"].replace("Z", "+00:00"))
            if pub.tzinfo is None:
                pub = pub.replace(tzinfo=timezone.utc)
        except Exception:
            pub, status = now, "stale"
        if status == "new":
            if (now - pub).total_seconds() > cfg["news_max_age_hours"] * 3600:
                status = "stale"
            elif not tickers or len(tickers) > 3:
                status = "no_ticker"
            elif NOISE.search(it["headline"]):
                status = "noise"
            else:
                for r in db.q("SELECT headline FROM news WHERE tickers=? AND fetched_at>?", (json.dumps(tickers), (now - timedelta(hours=48)).strftime("%Y-%m-%dT%H:%M:%SZ"))):
                    if similar(r["headline"], it["headline"]):
                        status = "duplicate"
                        break
        name = source_name(it["source"], it["kind"])
        rel = ensure_source(db, name, it["kind"])
        db.x("INSERT INTO news(uid,headline,summary,published_at,source,source_kind,url,tickers,reliability,status,fetched_at) "
             "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
             (uid, it["headline"], it["summary"], pub.strftime("%Y-%m-%dT%H:%M:%SZ"), name, it["kind"], it["url"],
              json.dumps(tickers), rel, status, utcnow()))
        counts[status] = counts.get(status, 0) + 1
    return counts
