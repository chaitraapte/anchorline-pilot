"""Runtime trading conditions: validated, persisted, and every change audited."""
from __future__ import annotations

import json
from typing import Any, Dict, Tuple

from .db import DB, utcnow

# key -> (type, min, max, default)   hard limits live here, so an email can never exceed them
SCHEMA: Dict[str, tuple] = {
    "max_position_pct": ("float", 0.5, 10.0, 10.0),   # assignment hard ceiling: 10%
    "max_hold_days": ("int", 1, 3, 3),                # assignment hard ceiling: 3 trading days
    "min_confidence": ("float", 0.3, 0.95, 0.55),
    "min_impact": ("float", 0.0, 1.0, 0.4),
    "max_open_positions": ("int", 1, 20, 10),
    "max_trades_per_day": ("int", 1, 50, 12),
    "cash_reserve_pct": ("float", 0.0, 50.0, 5.0),
    "stop_loss_pct": ("float", 1.0, 25.0, 4.0),
    "take_profit_pct": ("float", 1.0, 50.0, 6.0),
    "news_max_age_hours": ("float", 1.0, 72.0, 24.0),
    "trading_paused": ("bool",),
    "blocked_tickers": ("list",),
    "blocked_sectors": ("list",),
    "allowed_sectors": ("list",),
    "blocked_event_types": ("list",),
    "required_source_kinds": ("list",),  # subset of news / sec_filing
}
LIST_DEFAULT: Dict[str, Any] = {k: [] for k, v in SCHEMA.items() if v[0] == "list"}
DEFAULTS: Dict[str, Any] = {k: (v[3] if v[0] in ("float", "int") else (False if v[0] == "bool" else [])) for k, v in SCHEMA.items()}
SOURCE_KINDS = {"news", "sec_filing", "press_release"}


def get_cfg(db: DB) -> Dict[str, Any]:
    cfg = dict(DEFAULTS)
    for r in db.q("SELECT key,value FROM config"):
        if r["key"] in SCHEMA:
            cfg[r["key"]] = json.loads(r["value"])
    return cfg


def validate(key: str, op: str, value: Any, current: Any) -> Tuple[bool, Any]:
    """Return (ok, new_value_or_error_message)."""
    if key not in SCHEMA:
        return False, f"unknown setting '{key}'"
    spec = SCHEMA[key]
    t = spec[0]
    try:
        if t in ("float", "int"):
            v = float(value)
            if t == "int":
                if v != int(v):
                    return False, f"{key} must be a whole number"
                v = int(v)
            if not (spec[1] <= v <= spec[2]):
                return False, f"{key} must be between {spec[1]} and {spec[2]} (got {v})"
            return True, v
        if t == "bool":
            if isinstance(value, str):
                value = value.strip().lower() in ("1", "true", "yes", "on")
            return True, bool(value)
        if t == "list":
            items = value if isinstance(value, list) else [value]
            items = [str(i).strip().upper() if key == "blocked_tickers" else str(i).strip().lower() for i in items if str(i).strip()]
            if key == "required_source_kinds" and not set(items) <= SOURCE_KINDS:
                return False, f"required_source_kinds must be within {sorted(SOURCE_KINDS)}"
            cur = list(current or [])
            if op == "add":
                new = cur + [i for i in items if i not in cur]
            elif op == "remove":
                new = [c for c in cur if c not in items]
            else:
                new = items
            return True, new
    except (TypeError, ValueError):
        return False, f"invalid value for {key}: {value!r}"
    return False, "unsupported"


def apply_change(db: DB, key: str, op: str, value: Any, actor: str, reason: str = "", email_id: int = None) -> Tuple[bool, Any]:
    cfg = get_cfg(db)
    ok, res = validate(key, op, value, cfg.get(key))
    if not ok:
        db.log("WARN", "config", f"rejected change {key}={value!r}: {res}")
        return False, res
    old = cfg.get(key)
    if old != res:
        db.x("INSERT INTO config(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, json.dumps(res)))
    db.x("INSERT INTO config_audit(ts,key,old,new,actor,email_id,reason) VALUES(?,?,?,?,?,?,?)",
         (utcnow(), key, json.dumps(old), json.dumps(res), actor, email_id, reason[:500]))
    return True, res
