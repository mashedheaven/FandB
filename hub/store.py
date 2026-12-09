"""Append-only event log + idempotency keys.

SQLite by default (edge mini-PC friendly); Postgres when DATABASE_URL starts with
postgres:// or postgresql://. The event log is what drives analytics, model refits and
sim-vs-SIL replay comparisons.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from typing import Iterable, Optional


class EventStore:
    def __init__(self, url: Optional[str] = None):
        self.url = url or os.environ.get("DATABASE_URL", "sqlite:///data/hub.db")
        self._lock = threading.Lock()
        self.pg = self.url.startswith(("postgres://", "postgresql://"))
        if self.pg:
            import psycopg

            self.conn = psycopg.connect(self.url, autocommit=True)
            ph = "%s"
            ddl = [
                "CREATE TABLE IF NOT EXISTS events (id BIGSERIAL PRIMARY KEY, run TEXT, ts DOUBLE PRECISION, kind TEXT, payload JSONB)",
                "CREATE TABLE IF NOT EXISTS idem (key TEXT PRIMARY KEY, result TEXT)",
            ]
        else:
            path = self.url.removeprefix("sqlite:///")
            if path != ":memory:":
                os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
            self.conn.execute("PRAGMA journal_mode=WAL")
            ph = "?"
            ddl = [
                "CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, run TEXT, ts REAL, kind TEXT, payload TEXT)",
                "CREATE TABLE IF NOT EXISTS idem (key TEXT PRIMARY KEY, result TEXT)",
            ]
        self.ph = ph
        for q in ddl:
            self.conn.execute(q)
        self.run = "default"
        self._buf: list[tuple] = []

    def _exec(self, q: str, args: tuple = ()):
        with self._lock:
            return self.conn.execute(q.replace("?", self.ph), args)

    def append(self, kind: str, ts: float, payload: dict) -> None:
        self._buf.append((self.run, ts, kind, json.dumps(payload, default=str)))
        if len(self._buf) >= 50:
            self.flush()

    def flush(self) -> None:
        if not self._buf:
            return
        buf, self._buf = self._buf, []
        with self._lock:
            q = ("INSERT INTO events (run, ts, kind, payload) VALUES (%s, %s, %s, %s::jsonb)" if self.pg
                 else "INSERT INTO events (run, ts, kind, payload) VALUES (?, ?, ?, ?)")
            if self.pg:
                with self.conn.cursor() as cur:
                    cur.executemany(q, buf)
            else:
                self.conn.executemany(q, buf)

    def events(self, run: Optional[str] = None, kinds: Iterable[str] | None = None) -> list[dict]:
        self.flush()
        rows = self._exec("SELECT ts, kind, payload FROM events WHERE run = ? ORDER BY id", (run or self.run,)).fetchall()
        out = []
        ks = set(kinds) if kinds else None
        for ts, kind, payload in rows:
            if ks and kind not in ks:
                continue
            out.append({"ts": ts, "kind": kind, "payload": payload if isinstance(payload, dict) else json.loads(payload)})
        return out

    def seen(self, key: str) -> Optional[str]:
        row = self._exec("SELECT result FROM idem WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def remember(self, key: str, result: str = "ok") -> None:
        if self.pg:
            self._exec("INSERT INTO idem (key, result) VALUES (?, ?) ON CONFLICT (key) DO NOTHING", (key, result))
        else:
            self._exec("INSERT OR IGNORE INTO idem (key, result) VALUES (?, ?)", (key, result))

    def new_run(self, run: str) -> None:
        self.flush()
        self.run = run
