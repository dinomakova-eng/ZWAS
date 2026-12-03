"""Shared Open-Meteo snapshot and refresh lease for request-driven hosts."""

from __future__ import annotations

import json
import os
import time
from functools import lru_cache


def _connect():
    import psycopg
    database_url = os.environ["DATABASE_URL"]
    return psycopg.connect(database_url, connect_timeout=5, sslmode="verify-full",
                           options="-c statement_timeout=10000 -c lock_timeout=5000")


@lru_cache(maxsize=1)
def _ready() -> bool:
    with _connect() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS live_snapshots (
            cache_key TEXT PRIMARY KEY, payload TEXT,
            next_refresh_at TIMESTAMPTZ
        )""")
    return True


@lru_cache(maxsize=2)
def _read_bucket(bucket: int) -> dict | None:
    _ready()
    with _connect() as db:
        row = db.execute("SELECT payload FROM live_snapshots WHERE cache_key='open_meteo'").fetchone()
    return json.loads(row[0]) if row and row[0] else None


def read_snapshot() -> dict | None:
    # Every instance sees another instance's update within 20 seconds.
    return _read_bucket(int(time.monotonic() // 20))


def write_snapshot(payload: dict) -> None:
    _ready()
    with _connect() as db:
        db.execute("""INSERT INTO live_snapshots (cache_key,payload) VALUES ('open_meteo',%s)
            ON CONFLICT(cache_key) DO UPDATE SET payload=excluded.payload""",
            (json.dumps(payload, separators=(",", ":")),))
    _read_bucket.cache_clear()


def claim_refresh() -> bool:
    """Allow one serverless instance to refresh a stale snapshot per two minutes."""
    _ready()
    with _connect() as db:
        db.execute("INSERT INTO live_snapshots (cache_key) VALUES ('open_meteo') ON CONFLICT DO NOTHING")
        claimed = db.execute("""UPDATE live_snapshots
            SET next_refresh_at=NOW() + INTERVAL '2 minutes'
            WHERE cache_key='open_meteo' AND (next_refresh_at IS NULL OR next_refresh_at <= NOW())
            RETURNING cache_key""").fetchone()
    return claimed is not None
