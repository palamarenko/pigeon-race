"""Append-only event log. Postgres in Docker, in-memory for fast tests."""
from __future__ import annotations

import json
import threading
import time

from app.domain import dedup_key

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id          BIGSERIAL PRIMARY KEY,
    dedup_key   TEXT NOT NULL UNIQUE,
    type        TEXT NOT NULL,
    race_id     TEXT,
    timer_id    TEXT,
    body        JSONB NOT NULL,
    received_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS events_race ON events (type, race_id);
CREATE INDEX IF NOT EXISTS events_timer ON events (timer_id);
CREATE TABLE IF NOT EXISTS conflicts (
    id          BIGSERIAL PRIMARY KEY,
    dedup_key   TEXT NOT NULL,
    body        JSONB NOT NULL,
    received_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""

# Everything that can affect one race: the race, its arrivals, the full
# history of every timer that reported for it (clock segments), ring swaps.
RACE_EVENTS = """
SELECT body FROM events
WHERE type = 'ring_replaced'
   OR (type IN ('race', 'arrival') AND race_id = %(race)s)
   OR timer_id IN (SELECT timer_id FROM events WHERE type = 'arrival' AND race_id = %(race)s)
ORDER BY id
"""


def key_text(event: dict) -> str:
    return json.dumps(dedup_key(event))


class MemoryStore:
    def __init__(self):
        self._events: dict[str, dict] = {}
        self._conflicts: list[tuple[str, dict]] = []
        self._lock = threading.Lock()

    def add(self, event: dict) -> bool:
        key = key_text(event)
        with self._lock:
            if key not in self._events:
                self._events[key] = event
                return True
            if self._events[key] != event:
                self._conflicts.append((key, event))
            return False

    def race_events(self, race_id: str) -> list[dict]:
        return list(self._events.values())

    def conflicts(self) -> list[str]:
        return [k for k, _ in self._conflicts]


class PostgresStore:
    def __init__(self, url: str, wait_seconds: float = 60):
        from psycopg_pool import ConnectionPool

        self.pool = ConnectionPool(url, min_size=1, max_size=10, open=False)
        deadline = time.monotonic() + wait_seconds
        while True:  # the DB container may still be starting
            try:
                self.pool.open(wait=True, timeout=5)
                break
            except Exception:
                if time.monotonic() > deadline:
                    raise
                time.sleep(1)
        with self.pool.connection() as conn:
            conn.execute(SCHEMA)

    def add(self, event: dict) -> bool:
        from psycopg.types.json import Jsonb

        key = key_text(event)
        with self.pool.connection() as conn:
            row = conn.execute(
                """INSERT INTO events (dedup_key, type, race_id, timer_id, body)
                   VALUES (%s, %s, %s, %s, %s)
                   ON CONFLICT (dedup_key) DO NOTHING RETURNING id""",
                (key, event["type"], event.get("race_id"), event.get("timer_id"), Jsonb(event)),
            ).fetchone()
            if row:
                return True
            # Same key already stored: identical retry, or a conflicting copy (A3).
            conn.execute(
                """INSERT INTO conflicts (dedup_key, body)
                   SELECT %(key)s, %(body)s FROM events
                   WHERE dedup_key = %(key)s AND body <> %(body)s""",
                {"key": key, "body": Jsonb(event)},
            )
            return False

    def race_events(self, race_id: str) -> list[dict]:
        with self.pool.connection() as conn:
            return [r[0] for r in conn.execute(RACE_EVENTS, {"race": race_id}).fetchall()]

    def conflicts(self) -> list[str]:
        with self.pool.connection() as conn:
            return [r[0] for r in conn.execute("SELECT dedup_key FROM conflicts ORDER BY id").fetchall()]
