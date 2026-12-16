"""Environment-driven settings. Secrets only ever come from environment variables."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Optional

PAPER_HOST = "https://paper-api.alpaca.markets"

# development: nothing scheduled, nothing emailed (outbox only). production: fully autonomous.
PROFILES = {
    "development": {"scheduler": False, "send_email": False},
    "production": {"scheduler": True, "send_email": True},
}


def _b(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    return default if v is None else v.strip().lower() in ("1", "true", "yes", "on")


def _f(name: str, default: float) -> float:
    return float(os.environ.get(name, default))


def assert_paper(base_url: str) -> None:
    """Hard guard: this system must never talk to a live brokerage endpoint."""
    if not base_url.rstrip("/").startswith(PAPER_HOST):
        raise RuntimeError(f"Refusing to start: ALPACA_PAPER_BASE_URL must be {PAPER_HOST} (paper only).")


@dataclass
class Settings:
    app_env: str = "development"
    scheduler_enabled: bool = False
    send_email: bool = False
    db_path: str = "data/anchorline.db"
    alpaca_key: Optional[str] = None
    alpaca_secret: Optional[str] = None
    alpaca_base: str = PAPER_HOST
    alpaca_data_base: str = "https://data.alpaca.markets"
    llm_provider: str = "openai"  # openai (any OpenAI-compatible API) | anthropic
    llm_api_key: Optional[str] = None
    llm_model: str = "gpt-4o-mini"
    llm_base_url: str = "https://api.openai.com/v1"
    llm_price_in: float = 0.15   # USD per 1M input tokens (configure to your model's price)
    llm_price_out: float = 0.60  # USD per 1M output tokens
    gmail_address: Optional[str] = None
    gmail_app_password: Optional[str] = None
    dry_run: bool = True              # DRY_RUN: create Gmail drafts instead of sending
    email_kill: bool = False          # EMAIL_KILL_SWITCH: stop all email activity
    max_emails_per_day: int = 10
    google_client_id: Optional[str] = None
    google_client_secret: Optional[str] = None
    google_refresh_token: Optional[str] = None
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 465
    imap_host: str = "imap.gmail.com"
    report_to: str = "squad_1@pg27.mesaschool.co"
    karthik_email: str = "squad_1@pg27.mesaschool.co"
    sec_user_agent: str = "AnchorlinePilot research-bot admin@example.com"
    secret_key: str = "change-me"
    pw_karthik: Optional[str] = None
    pw_anand: Optional[str] = None
    pw_family: Optional[str] = None
    family_name: str = "Representative Family"
    family_share_pct: float = round(100 / 14, 4)  # documented assumption: equal 1/14 split
    infra_cost_per_day: float = 0.25  # configured estimate of hosting cost/day (USD)
    pilot_start: str = "2026-12-14"
    pilot_end: str = "2026-12-18"
    initial_capital: float = 100000.0

    @classmethod
    def from_env(cls) -> "Settings":
        e = os.environ.get
        env = e("APP_ENV", "development")
        if env not in PROFILES:
            raise RuntimeError(f"APP_ENV must be one of {list(PROFILES)}")
        prof = PROFILES[env]
        s = cls(
            app_env=env,
            scheduler_enabled=_b("SCHEDULER_ENABLED", prof["scheduler"]),
            send_email=_b("SEND_EMAIL", prof["send_email"]),
            db_path=e("DB_PATH", "data/anchorline.db"),
            alpaca_key=e("ALPACA_API_KEY_ID"),
            alpaca_secret=e("ALPACA_API_SECRET_KEY"),
            alpaca_base=e("ALPACA_PAPER_BASE_URL", PAPER_HOST),
            alpaca_data_base=e("ALPACA_DATA_BASE_URL", "https://data.alpaca.markets"),
            llm_provider=e("LLM_PROVIDER", "openai"),
            llm_api_key=e("LLM_API_KEY"),
            llm_model=e("LLM_MODEL", "gpt-4o-mini" if e("LLM_PROVIDER", "openai") == "openai" else "claude-haiku-5-5"),
            llm_base_url=e("LLM_BASE_URL", "https://api.openai.com/v1"),
            llm_price_in=_f("LLM_PRICE_IN_PER_MTOK", 0.15),
            llm_price_out=_f("LLM_PRICE_OUT_PER_MTOK", 0.60),
            gmail_address=e("GMAIL_ADDRESS"),
            gmail_app_password=e("GMAIL_APP_PASSWORD"),
            google_client_id=e("GOOGLE_CLIENT_ID"),
            google_client_secret=e("GOOGLE_CLIENT_SECRET"),
            google_refresh_token=e("GOOGLE_REFRESH_TOKEN"),
            report_to=e("REPORT_ADDRESS") or e("REPORT_TO", "squad_1@pg27.mesaschool.co"),
            karthik_email=e("KARTHIK_ADDRESS") or e("KARTHIK_EMAIL", "squad_1@pg27.mesaschool.co"),
            dry_run=_b("DRY_RUN", True),
            email_kill=_b("EMAIL_KILL_SWITCH", False),
            max_emails_per_day=int(_f("MAX_EMAILS_PER_DAY", 10)),
            sec_user_agent=e("SEC_USER_AGENT", cls.sec_user_agent),
            secret_key=e("SECRET_KEY", "change-me"),
            pw_karthik=e("KARTHIK_PASSWORD"),
            pw_anand=e("ANAND_PASSWORD"),
            pw_family=e("FAMILY_PASSWORD"),
            family_name=e("FAMILY_NAME", "Representative Family"),
            family_share_pct=_f("FAMILY_SHARE_PCT", round(100 / 14, 4)),
            infra_cost_per_day=_f("INFRA_COST_PER_DAY_USD", 0.25),
            pilot_start=e("PILOT_START", "2026-12-14"),
            pilot_end=e("PILOT_END", "2026-12-18"),
            initial_capital=_f("INITIAL_CAPITAL", 100000.0),
        )
        assert_paper(s.alpaca_base)
        return s

    def gmail_api(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret and self.google_refresh_token)

    def email_ready(self) -> bool:
        return self.gmail_api() or bool(self.gmail_address and self.gmail_app_password)

    def missing(self) -> list:
        """Credentials that are not configured (reported loudly, never silently ignored)."""
        out = []
        if not (self.alpaca_key and self.alpaca_secret):
            out.append("ALPACA_API_KEY_ID / ALPACA_API_SECRET_KEY")
        if not self.llm_api_key:
            out.append("LLM_API_KEY")
        if not (self.gmail_api() or (self.gmail_address and self.gmail_app_password)):
            out.append("GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET / GOOGLE_REFRESH_TOKEN (Gmail OAuth)")
        if self.secret_key == "change-me":
            out.append("SECRET_KEY")
        return out
