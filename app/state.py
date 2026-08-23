"""
In-memory session state for the Specter Companion demo backend.

This models the "device state" that, in the real PRIVAZIP app, would live
on-device (Cloak status, Specter Score, kill-switch, persona, etc.) and
would never be visible to the backend at all -- only aggregate protection
telemetry would ever leave the device.

For this demo, we simulate that on-device state server-side so the model
has something real to reason over and act on via tool calls.

NOTE: This is an in-memory dict keyed by session_id. It resets whenever the
server restarts and is not shared across multiple server processes/workers.
That's fine for local development and a single-process demo. Before running
this in production behind more than one worker, swap `SESSIONS` for a
shared store (Redis, a database, etc.) -- see README.md "Going to production".
"""

import uuid
from typing import Any, Dict

SESSIONS: Dict[str, Dict[str, Any]] = {}


def new_session() -> str:
    session_id = str(uuid.uuid4())
    SESSIONS[session_id] = default_state()
    return session_id


def default_state() -> Dict[str, Any]:
    return {
        "network": "Public WiFi (Café Nero)",
        "cloak_active": True,
        "kill_switch": True,
        "fortress_mode": False,
        "persona": "Traveler",
        "score": 89,
        "trackers_blocked_today": 89,
        "fingerprint_attempts_scrambled_today": 1204,
        # Conversation history in Anthropic Messages API format.
        "history": [],
    }


def get_state(session_id: str) -> Dict[str, Any]:
    if session_id not in SESSIONS:
        SESSIONS[session_id] = default_state()
    return SESSIONS[session_id]
