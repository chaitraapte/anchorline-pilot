CREATE TABLE IF NOT EXISTS news(
  id INTEGER PRIMARY KEY AUTOINCREMENT, uid TEXT UNIQUE, headline TEXT, summary TEXT,
  published_at TEXT, source TEXT, source_kind TEXT, url TEXT, tickers TEXT,
  ticker TEXT, sentiment TEXT, impact REAL, reliability REAL, event_type TEXT, sector TEXT,
  explanation TEXT, status TEXT DEFAULT 'new', fetched_at TEXT);
CREATE INDEX IF NOT EXISTS ix_news_status ON news(status);

CREATE TABLE IF NOT EXISTS decisions(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, news_id INTEGER, ticker TEXT, action TEXT,
  confidence REAL, weighted_confidence REAL, size_pct REAL, hold_days INTEGER,
  expected_impact TEXT, risk TEXT, rationale TEXT, source_url TEXT,
  verdict TEXT, reject_reason TEXT);

CREATE TABLE IF NOT EXISTS trades(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ticker TEXT, decision_id INTEGER, news_id INTEGER,
  source TEXT, source_url TEXT, headline TEXT, rationale TEXT, risk TEXT,
  qty INTEGER, est_cost REAL, entry_price REAL, entry_order_id TEXT, client_order_id TEXT UNIQUE,
  opened_at TEXT, open_date TEXT, deadline_date TEXT,
  exit_order_id TEXT, exit_price REAL, closed_at TEXT, exit_reason TEXT,
  pnl REAL, pnl_pct REAL, direction_correct INTEGER, status TEXT);
CREATE INDEX IF NOT EXISTS ix_trades_status ON trades(status);

CREATE TABLE IF NOT EXISTS sources(
  name TEXT PRIMARY KEY, kind TEXT, prior REAL, score REAL, trades INTEGER DEFAULT 0,
  wins INTEGER DEFAULT 0, pnl REAL DEFAULT 0, updated_at TEXT);

CREATE TABLE IF NOT EXISTS config(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS config_audit(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, key TEXT, old TEXT, new TEXT,
  actor TEXT, email_id INTEGER, reason TEXT);

CREATE TABLE IF NOT EXISTS runs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, job TEXT, started_at TEXT, ended_at TEXT,
  status TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS logs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, level TEXT, module TEXT, msg TEXT);

CREATE TABLE IF NOT EXISTS emails(
  id INTEGER PRIMARY KEY AUTOINCREMENT, message_id TEXT UNIQUE, ts TEXT, sender TEXT,
  subject TEXT, body TEXT, classification TEXT, outcome TEXT);
CREATE TABLE IF NOT EXISTS outbox(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, to_addr TEXT, subject TEXT, body TEXT,
  status TEXT, error TEXT);

CREATE TABLE IF NOT EXISTS costs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, day TEXT, kind TEXT,
  tokens_in INTEGER, tokens_out INTEGER, usd REAL);
CREATE TABLE IF NOT EXISTS equity(
  ts TEXT PRIMARY KEY, day TEXT, equity REAL, cash REAL, last_equity REAL);
CREATE TABLE IF NOT EXISTS reports(
  day TEXT PRIMARY KEY, subject TEXT, body TEXT, status TEXT, sent_at TEXT);
CREATE TABLE IF NOT EXISTS kv(key TEXT PRIMARY KEY, value TEXT);
