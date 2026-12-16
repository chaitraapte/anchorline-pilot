"""Tiny SQLite layer (stdlib only). Persistent file; migrations applied from /migrations."""
from __future__ import annotations

import glob
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

MIGRATIONS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "migrations")


def utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class DB:
    def __init__(self, path: str):
        self.path = path
        d = os.path.dirname(os.path.abspath(path))
        os.makedirs(d, exist_ok=True)
        self.migrate()

    def _c(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path, timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        return c

    def q(self, sql: str, args: tuple = ()) -> List[Dict[str, Any]]:
        with closing(self._c()) as c:
            return [dict(r) for r in c.execute(sql, args).fetchall()]

    def one(self, sql: str, args: tuple = ()) -> Optional[Dict[str, Any]]:
        r = self.q(sql, args)
        return r[0] if r else None

    def x(self, sql: str, args: tuple = ()) -> int:
        with closing(self._c()) as c:
            cur = c.execute(sql, args)
            c.commit()
            return cur.lastrowid

    def migrate(self) -> None:
        with closing(self._c()) as c:
            c.execute("CREATE TABLE IF NOT EXISTS schema_migrations(name TEXT PRIMARY KEY)")
            done = {r[0] for r in c.execute("SELECT name FROM schema_migrations")}
            for f in sorted(glob.glob(os.path.join(MIGRATIONS, "*.sql"))):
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
