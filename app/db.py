"""Tiny SQLite layer (stdlib only). Persistent file; migrations applied from /migrations."""
from __future__ import annotations

import glob
import os
import re
import sqlite3
import threading
from contextlib import closing
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

try:
    import psycopg
    from psycopg.rows import dict_row
    INTEGRITY = (sqlite3.IntegrityError, psycopg.errors.IntegrityError)
except ImportError:  # SQLite-only environments
    psycopg = None
    INTEGRITY = (sqlite3.IntegrityError,)

ID_TABLES = ("news", "decisions", "trades", "config_audit", "runs", "logs", "emails", "outbox", "costs")
MIGRATIONS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "migrations")


def utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class DB:
    """SQLite file by default; PostgreSQL (e.g. Neon) when DATABASE_URL is set (used on Vercel)."""

    def __init__(self, path: str, url: Optional[str] = None):
        self.path = path
        self.url = url or os.environ.get("DATABASE_URL")
        self._conn = None
        self._lock = threading.RLock()
        if not self.url:
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.migrate()

    # ---- SQLite ----
    def _c(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path, timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        return c

    # ---- Postgres ----
    def _pg(self):
        if self._conn is None or self._conn.closed:
            self._conn = psycopg.connect(self.url, row_factory=dict_row, autocommit=True, prepare_threshold=None)
        return self._conn

    def _pg_run(self, sql: str, args: tuple, want_id: bool = False):
        sql = sql.replace("?", "%s")
        if want_id and sql.lstrip().upper().startswith("INSERT"):
            m = re.match(r"\s*INSERT\s+INTO\s+(\w+)", sql, re.I)
            if m and m.group(1).lower() in ID_TABLES and "RETURNING" not in sql.upper():
                sql += " RETURNING id"
        with self._lock:
            for attempt in (0, 1):
                try:
                    cur = self._pg().execute(sql, args)
                    return [dict(r) for r in cur.fetchall()] if cur.description else []
                except psycopg.OperationalError:
                    self._conn = None
                    if attempt:
                        raise

    def q(self, sql: str, args: tuple = ()) -> List[Dict[str, Any]]:
        if self.url:
            return self._pg_run(sql, args)
        with closing(self._c()) as c:
            return [dict(r) for r in c.execute(sql, args).fetchall()]

    def one(self, sql: str, args: tuple = ()) -> Optional[Dict[str, Any]]:
        r = self.q(sql, args)
        return r[0] if r else None

    def x(self, sql: str, args: tuple = ()) -> Optional[int]:
        if self.url:
            r = self._pg_run(sql, args, want_id=True)
            return r[0].get("id") if r else None
        with closing(self._c()) as c:
            cur = c.execute(sql, args)
            c.commit()
            return cur.lastrowid

    def migrate(self) -> None:
        files = sorted(glob.glob(os.path.join(MIGRATIONS, "*.sql")))
        if self.url:
            self._pg_run("CREATE TABLE IF NOT EXISTS schema_migrations(name TEXT PRIMARY KEY)", ())
            done = {r["name"] for r in self._pg_run("SELECT name FROM schema_migrations", ())}
            for f in files:
                n = os.path.basename(f)
                if n in done:
                    continue
                sql = open(f).read().replace("INTEGER PRIMARY KEY AUTOINCREMENT", "SERIAL PRIMARY KEY")
                sql = re.sub(r"\bREAL\b", "DOUBLE PRECISION", sql)
                for stmt in [s.strip() for s in sql.split(";") if s.strip()]:
                    self._pg_run(stmt, ())
                self._pg_run("INSERT INTO schema_migrations(name) VALUES(?)", (n,))
            return
        with closing(self._c()) as c:
            c.execute("CREATE TABLE IF NOT EXISTS schema_migrations(name TEXT PRIMARY KEY)")
            done = {r[0] for r in c.execute("SELECT name FROM schema_migrations")}
            for f in files:
                n = os.path.basename(f)
                if n not in done:
                    c.executescript(open(f).read())
                    c.execute("INSERT INTO schema_migrations VALUES(?)", (n,))
                    c.commit()

    def log(self, level: str, module: str, msg: str) -> None:
        print(f"[{level}] {module}: {msg}", flush=True)
        self.x("INSERT INTO logs(ts,level,module,msg) VALUES(?,?,?,?)", (utcnow(), level, module, msg[:2000]))

    def kv_get(self, key: str, default: Optional[str] = None) -> Optional[str]:
        r = self.one("SELECT value FROM kv WHERE key=?", (key,))
        return r["value"] if r else default

    def kv_set(self, key: str, value: str) -> None:
        self.x("INSERT INTO kv(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
