"""Append-only SQLite event log. Every order event is recorded here, and
OrderManager.restore() rebuilds open positions from it after a restart.

Secrets can never enter it: any key containing secret/token/password/key is refused.
"""
import json
import sqlite3
import threading
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from scalper.timeutil import ist_now

_FORBIDDEN = ("secret", "token", "password", "key")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id   INTEGER PRIMARY KEY,
    ts   TEXT NOT NULL,
    type TEXT NOT NULL,
    data TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
"""


def _check_keys(obj: object) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            lk = str(k).lower()
            if any(word in lk for word in _FORBIDDEN):
                raise ValueError(f"refusing to write field {k!r} to the audit log")
            _check_keys(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _check_keys(v)


def _encode(o: object) -> str:
    if isinstance(o, Decimal):
        return str(o)  # Decimals are stored as exact strings, never floats
    if isinstance(o, (datetime, date)):
        return o.isoformat()
    raise TypeError(f"cannot store {type(o).__name__} in the audit log")


class AuditLog:
    def __init__(self, path: str | Path, clock: Callable[[], datetime] = ist_now) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=FULL")
        self._db.executescript(_SCHEMA)

    def append(self, event_type: str, data: dict) -> int:
        _check_keys(data)
        payload = json.dumps(data, default=_encode, sort_keys=True)
        with self._lock:
            cur = self._db.execute(
                "INSERT INTO events (ts, type, data) VALUES (?, ?, ?)",
                (self._clock().isoformat(), event_type, payload))
            return int(cur.lastrowid)

    def events(self, since_id: int = 0) -> list[tuple[int, str, dict]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT id, type, data FROM events WHERE id > ? ORDER BY id", (since_id,)).fetchall()
        return [(i, t, json.loads(d)) for i, t, d in rows]

    def events_with_ts(self, since_id: int = 0) -> list[tuple[int, str, str, dict]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT id, ts, type, data FROM events WHERE id > ? ORDER BY id", (since_id,)).fetchall()
        return [(i, ts, t, json.loads(d)) for i, ts, t, d in rows]

    def close(self) -> None:
        with self._lock:
            self._db.close()
