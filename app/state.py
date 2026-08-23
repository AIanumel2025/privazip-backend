"""Durable, thread-safe SQLite storage for sessions, memory, telemetry and quotas."""
import hashlib
import json
import secrets
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

from app.config import settings

TIERS = {
    "free": {"chat_per_day": 20, "telemetry_per_minute": 30},
    "plus": {"chat_per_day": 200, "telemetry_per_minute": 120},
    "max": {"chat_per_day": 1000, "telemetry_per_minute": 600},
}
_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
 id TEXT PRIMARY KEY, token_hash TEXT NOT NULL, tier TEXT NOT NULL DEFAULT 'free',
 telemetry_consent INTEGER NOT NULL DEFAULT 0, state TEXT NOT NULL,
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS usage (
 session_id TEXT NOT NULL, bucket TEXT NOT NULL, kind TEXT NOT NULL, count INTEGER NOT NULL,
 PRIMARY KEY(session_id, bucket, kind), FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS telemetry (
 id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, observed_at TEXT NOT NULL,
 received_at TEXT NOT NULL, payload TEXT NOT NULL, FOREIGN KEY(session_id) REFERENCES sessions(id) ON DELETE CASCADE
);
"""
_lock = threading.RLock()
_session_locks: dict[str, threading.RLock] = {}


def session_lock(session_id: str) -> threading.RLock:
    """Serialize state-changing turns for one session within this process."""
    with _lock:
        return _session_locks.setdefault(session_id, threading.RLock())


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def _db() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(settings.database_path, timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA journal_mode=WAL")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def initialize() -> None:
    with _lock, _db() as conn:
        conn.executescript(_SCHEMA)


def default_state() -> dict[str, Any]:
    # Unknown/zero values remain honest until the VPN client submits a measurement.
    return {"network": "Unknown", "cloak_active": False, "kill_switch": True,
            "fortress_mode": False, "persona": "Everyday", "score": 0,
            "trackers_blocked_today": 0, "fingerprint_attempts_scrambled_today": 0,
            "telemetry_fresh_at": None, "history": []}


def new_session(tier: str = "free", telemetry_consent: bool = False) -> tuple[str, str]:
    if tier not in TIERS:
        raise ValueError("unknown tier")
    initialize()
    session_id, token, now = secrets.token_urlsafe(18), secrets.token_urlsafe(32), _now()
    with _lock, _db() as conn:
        conn.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?,?)", (session_id, _hash(token), tier,
                     int(telemetry_consent), json.dumps(default_state()), now, now))
    return session_id, token


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def authenticate(session_id: str, token: str) -> bool:
    initialize()
    with _db() as conn:
        row = conn.execute("SELECT token_hash FROM sessions WHERE id=?", (session_id,)).fetchone()
    return bool(row and secrets.compare_digest(row["token_hash"], _hash(token)))


def get_state(session_id: str) -> dict[str, Any] | None:
    initialize()
    with _db() as conn:
        row = conn.execute("SELECT state FROM sessions WHERE id=?", (session_id,)).fetchone()
    return json.loads(row["state"]) if row else None


def save_state(session_id: str, state: dict[str, Any]) -> None:
    state = dict(state)
    state["history"] = state.get("history", [])[-settings.history_limit:]
    with _lock, _db() as conn:
        conn.execute("UPDATE sessions SET state=?, updated_at=? WHERE id=?", (json.dumps(state, default=_serialize), _now(), session_id))


def _serialize(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump()
    if hasattr(value, "__dict__"):
        return value.__dict__
    raise TypeError(f"cannot serialize {type(value).__name__}")


def session_info(session_id: str) -> dict[str, Any] | None:
    with _db() as conn:
        row = conn.execute("SELECT tier, telemetry_consent FROM sessions WHERE id=?", (session_id,)).fetchone()
    return dict(row) if row else None


def consume_limit(session_id: str, kind: str) -> tuple[bool, int, int]:
    info = session_info(session_id)
    if not info:
        return False, 0, 0
    now = datetime.now(timezone.utc)
    bucket = now.strftime("%Y-%m-%d") if kind == "chat" else now.strftime("%Y-%m-%dT%H:%M")
    limit = TIERS[info["tier"]]["chat_per_day" if kind == "chat" else "telemetry_per_minute"]
    with _lock, _db() as conn:
        conn.execute("INSERT INTO usage VALUES (?,?,?,1) ON CONFLICT(session_id,bucket,kind) DO UPDATE SET count=count+1", (session_id, bucket, kind))
        count = conn.execute("SELECT count FROM usage WHERE session_id=? AND bucket=? AND kind=?", (session_id, bucket, kind)).fetchone()[0]
    return count <= limit, max(0, limit - count), limit


def record_telemetry(session_id: str, observed_at: str, payload: dict[str, Any]) -> dict[str, Any]:
    state = get_state(session_id)
    if state is None:
        raise KeyError(session_id)
    state.update(payload)
    state["telemetry_fresh_at"] = observed_at
    received = _now()
    with _lock, _db() as conn:
        conn.execute("INSERT INTO telemetry(session_id,observed_at,received_at,payload) VALUES(?,?,?,?)", (session_id, observed_at, received, json.dumps(payload)))
    save_state(session_id, state)
    return state


initialize()
