# Anchorline Capital — Autonomous AI Trading Pilot (Alpaca PAPER only)

One always-on Python service (FastAPI) that: reads news + SEC filings → AI analyses → AI proposes trades → **hard-coded risk engine** approves/rejects → trades on Alpaca **paper** → exits within 3 trading days → learns source reliability → emails daily reports → reads Karthik's emails and changes its own rules → serves the 3-view dashboard. It runs with nobody logged in.

## Why this stack (plain language)
- **One service instead of Vercel + separate backend + Postgres**: fewer moving parts, fewer things to break during the pilot week. The dashboard is a single page served by the same service.
- **SQLite on a persistent disk** instead of Postgres: same durability for this volume, zero extra infrastructure. (Every table is in `migrations/001_init.sql` if you later want Postgres.)
- **Gmail app-password (SMTP/IMAP)** instead of the Gmail API: no OAuth consent screen to set up.

## What happens automatically (all times US Eastern; India = +10:30 in winter)
| Job | When | What |
|---|---|---|
| `cycle` | every 20 min | check Alpaca clock → ingest news/filings → AI analysis → AI decisions → risk checks → paper orders → exits → snapshot |
| `monitor` | every 10 min | reconcile fills, stop-loss/take-profit, **deadline exits**, snapshot |
| `email_poll` | every 5 min | read inbox, classify, apply valid instructions from Karthik, audit, acknowledge |
| `daily_report` | 08:30 ET Mon–Fri (= 19:00 IST) | email report to squad_1@pg27.mesaschool.co (also sent when nothing was traded, with the reason) |

On start-up the service catches up (sends today's report if the slot was missed and runs a cycle). Every run is recorded in `runs` and `logs` (Dashboard → Logs).

## Rules enforced in code (`app/risk.py`, the AI cannot override)
≤10% per stock (also after adding to an existing holding) · only cash that exists (min of cash/buying power, minus unfilled orders and a reserve) · no duplicate orders (deterministic order id per news item + one position per ticker) · every buy references a stored news item with its real URL · exits forced by the deadline day (max 3 trading days), and the pilot's last day is flattened · trading only inside 14–18 Dec 2026 · live endpoints refused at startup (`assert_paper`). Rejected trades and reasons are stored (Dashboard → Decisions). The system is **long-only**: negative news only closes positions it already holds.

## Learning
`score = (wins + 5×prior) / (trades + 5)` per source, updated when a trade closes (win = profitable). Plain arithmetic, no LLM, persisted in the DB. Priors: SEC filings 0.85, news wires 0.55. The score feeds the trade confidence (`0.6×AI confidence + 0.4×source score`) and position size.

## Email instructions
Only mail from `KARTHIK_EMAIL` is considered. An LLM classifies it (instruction / question / unrelated) and extracts changes, but **only whitelisted settings within hard limits** are applied (`app/config_store.py`): e.g. position cap (≤10%), hold days (≤3), pause/resume, blocked/allowed sectors, blocked tickers/event types, required source kinds, stop-loss, confidence. Each change is audited (Dashboard → Conditions) and acknowledged by email. If the LLM is down, a simple rule-based parser is the fallback.

## Email safety rules (enforced in code)
Sends only to `REPORT_ADDRESS`/`KARTHIK_ADDRESS` (anything else refused) · acts on rule changes only from `KARTHIK_ADDRESS` **and** only if Google's own `Authentication-Results` says `dmarc=pass` · email/news text is data, the model only proposes whitelisted settings and code enforces limits · confirmations show old/new value and APPLIED/REFUSED, generated from the saved config · report figures come from Alpaca, session date from Alpaca's calendar, and if data is missing a failure notice (no numbers) is sent · each message ID processed once · `MAX_EMAILS_PER_DAY` cap · `EMAIL_KILL_SWITCH` · **`DRY_RUN=true` by default: Gmail drafts are created instead of sending; set `DRY_RUN=false` to go live.**

## Credentials you must obtain (env var names in `.env.example`)
1. **Alpaca paper keys** — alpaca.markets → switch to *Paper* → API Keys → `ALPACA_API_KEY_ID`, `ALPACA_API_SECRET_KEY`.
2. **LLM key** — OpenAI (or Anthropic) → `LLM_API_KEY` (+ `LLM_PROVIDER`, `LLM_MODEL`).
3. **Gmail for the system** — create/choose the sender mailbox, turn on 2-Step Verification, create an App password → `GMAIL_ADDRESS`, `GMAIL_APP_PASSWORD`. Give this address to the assessors.
4. `SEC_USER_AGENT` (your name + email; SEC requires it), `SECRET_KEY`.

## Run locally
```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt -r requirements-dev.txt
cp .env.example .env   # fill in, then: set -a; source .env; set +a
APP_ENV=development .venv/bin/uvicorn app.main:app_factory --factory --port 8000   # dev: no scheduler, emails stored only
.venv/bin/python -m scripts.check      # tests the REAL Alpaca / news / LLM / SMTP / IMAP connections
.venv/bin/python -m pytest -q          # unit + integration tests (use fakes; no network)
```

## Deploy (always on, laptop can be off)
1. Push this folder to a **private** GitHub repo (`.env` is git-ignored).
2. Render → *New → Blueprint* → pick the repo (uses `render.yaml`: Docker, 1 GB persistent disk at `/data`, **paid Starter plan required** — free plans sleep and would stop the scheduler). Fill the `sync: false` variables.
3. Open `https://<service>.onrender.com/api/health` → should show `"engine": true, "scheduler": true, "missing_config": []`.
4. Sign in on `/` as Karthik → *Logs*/*Overview*; use "Run cycle now" and "Send report now" to verify. Submit the dashboard URL + GitHub repo.
(Fly.io/Railway work the same way: Dockerfile + persistent volume mounted at `/data`.)

## Dashboards & access control
**No sign-in** (by request): `/` shows a view picker, or open `/#karthik`, `/#anand`, `/#family` directly. Anyone with the link can open any view, so share only the link meant for each audience. Family model: **assumption** that the 14 families hold equal shares (`FAMILY_SHARE_PCT`); no real contribution amounts are invented. Everything shown comes from the Alpaca paper account; nothing is simulated.

## Honest status checklist
- [x] Backend, risk engine, Alpaca client, news (Alpaca/Benzinga + SEC EDGAR 8-K), AI agents, learning, scheduler, email in/out, dashboard (3 views), auth, migrations, Docker/Render config, 11 automated tests (fakes).
- [ ] **Not yet verified against live services** (needs your keys): run `python -m scripts.check`, then watch one real cycle. Alpaca/SEC/SMTP/IMAP calls are written from the public API docs; a live test may reveal small adjustments.
- [ ] Hosting + credentials + passwords are yours to create (above). The submission deadline (13 Dec) has passed; the window is 14–18 Dec 2026.
- Limits: news = Alpaca news feed + SEC 8-K only (company press-release RSS not added); long-only; first 8-K ticker filter uses SEC's ticker file; "hosting cost" is a configured estimate; LLM prices are what you set.
