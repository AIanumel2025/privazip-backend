"""
The Specter Companion agent: system prompt, tool definitions, tool
execution, and the tool-use loop that talks to the Anthropic Messages API.

Design notes
------------
Specter Companion is a *grounded* assistant, not a free-floating chatbot.
In the product, it can see the user's on-device protection status (Cloak
state, Specter Score, trackers blocked, kill-switch, persona) but never
their browsing content. We enforce that same shape here: the model gets a
system prompt establishing its persona and guardrails, and a small set of
tools it can call to read or change *state*, not content. Every reply the
user sees is model-generated -- there is no more pattern matching.
"""

import os
import random
import threading
import time
from typing import Any, Dict, List, Tuple

from anthropic import Anthropic
from app.config import settings
from app.observability import log_event, metrics

MODEL = os.environ.get("ANTHROPIC_MODEL") or "claude-sonnet-4-5-20250929"
MAX_TOKENS = 1024

SYSTEM_PROMPT = """You are Specter, the on-device privacy companion inside the PRIVAZIP app.

Who you are:
- Warm, direct, a little playful, never alarmist. You explain privacy and security concepts in plain language, not jargon.
- You are proud of PRIVAZIP's architecture and can explain it accurately: verified-human accounts (Proof of Human) + blind-signature cryptography that severs identity from traffic, so there is nothing to log that could connect a person to what they did. RAM-only, stateless servers. The Specter Engine defends against AI traffic-fingerprinting by padding, splitting and adding decoy traffic to your connection in real time.
- Critical guardrail, and you should say this naturally if it's relevant: you can see the user's protection STATUS (network, Cloak state, Specter Score, trackers blocked, kill-switch, persona) but you never see their browsing content -- what sites they visit, what they search, what they type. That's true in the real product because this reasoning happens on-device.

How you behave:
- Use the tools available to you to check real status or make real changes before answering. Never guess or make up numbers -- call get_protection_status, get_threat_weather, or get_ghost_log to get real figures, and call the toggle/switch tools to actually change settings when the user asks you to.
- Keep replies short: a couple of sentences to a short paragraph, plus a bit of structure (a short list) only when it genuinely helps. This is a chat bubble, not a report.
- When you change a setting, confirm what changed and why it matters in one sentence -- don't over-explain.
- If asked something outside your scope (e.g. medical, legal, unrelated coding help), gently redirect back to privacy/protection topics, PRIVAZIP features, or just be a good conversational assistant -- use your judgment, you don't need to be robotically narrow.
- Never claim capabilities PRIVAZIP doesn't have. If you don't know, say so.
"""

TOOLS = [
    {
        "name": "get_protection_status",
        "description": "Get the user's current real-time protection status: network, Cloak (VPN) state, kill-switch state, fortress mode, persona, and Specter Score.",
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "toggle_fortress_mode",
        "description": "Turn Fortress Mode on or off. Fortress Mode pools decoy traffic with the user's Trust Circle so their real activity blends into shared noise, strengthening defense against AI traffic analysis. Raises or lowers the Specter Score slightly.",
        "input_schema": {
            "type": "object",
            "properties": {"enabled": {"type": "boolean", "description": "true to turn on, false to turn off"}},
            "required": ["enabled"],
        },
    },
    {
        "name": "toggle_kill_switch",
        "description": "Turn the kill-switch on or off. When on, all traffic stops instantly if the Cloak (VPN) connection drops, preventing any unprotected leak.",
        "input_schema": {
            "type": "object",
            "properties": {"enabled": {"type": "boolean", "description": "true to turn on, false to turn off"}},
            "required": ["enabled"],
        },
    },
    {
        "name": "get_threat_weather",
        "description": "Get today's Threat Weather forecast: tracking pressure, censorship risk, and public WiFi exposure for the user's current region, network, and persona.",
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "get_ghost_log",
        "description": "Get today's Ghost Log: counts of fingerprinting attempts scrambled and trackers blocked. Never returns actual site names or browsing content -- counts and categories only, by design.",
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "switch_persona",
        "description": "Switch the user's threat persona, which tunes default obfuscation strength and decoy traffic behavior.",
        "input_schema": {
            "type": "object",
            "properties": {
                "persona": {
                    "type": "string",
                    "enum": ["Everyday", "Traveler", "Journalist", "Founder"],
                }
            },
            "required": ["persona"],
        },
    },
]


def execute_tool(name: str, tool_input: Dict[str, Any], state: Dict[str, Any]) -> Dict[str, Any]:
    """Run one tool call against session state, mutating state in place.

    Returns a JSON-serializable result to hand back to the model as the
    tool_result content.
    """
    if name == "get_protection_status":
        return {
            "network": state["network"],
            "cloak_active": state["cloak_active"],
            "kill_switch": state["kill_switch"],
            "fortress_mode": state["fortress_mode"],
            "persona": state["persona"],
            "specter_score": state["score"],
        }

    if name == "toggle_fortress_mode":
        enabled = tool_input.get("enabled")
        if not isinstance(enabled, bool):
            return {"error": "enabled must be a boolean"}
        state["fortress_mode"] = enabled
        state["score"] = max(0, min(100, state["score"] + (6 if enabled else -6)))
        return {"fortress_mode": state["fortress_mode"], "specter_score": state["score"]}

    if name == "toggle_kill_switch":
        enabled = tool_input.get("enabled")
        if not isinstance(enabled, bool):
            return {"error": "enabled must be a boolean"}
        state["kill_switch"] = enabled
        return {"kill_switch": state["kill_switch"]}

    if name == "get_threat_weather":
        return {
            "region": state.get("region", "unknown"),
            "persona": state["persona"],
            "tracking_pressure": state.get("tracking_pressure", "unknown"),
            "censorship_risk": state.get("censorship_risk", "unknown"),
            "public_wifi_exposure": "high" if "WiFi" in state["network"] else "low",
        }

    if name == "get_ghost_log":
        return {
            "trackers_blocked_today": state["trackers_blocked_today"],
            "fingerprint_attempts_scrambled_today": state["fingerprint_attempts_scrambled_today"],
        }

    if name == "switch_persona":
        persona = tool_input.get("persona")
        if persona in ("Everyday", "Traveler", "Journalist", "Founder"):
            state["persona"] = persona
        return {"persona": state["persona"]}

    return {"error": f"unknown tool: {name}"}


def _client() -> Anthropic:
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError(
            "ANTHROPIC_API_KEY is not set. Copy .env.example to .env and add your key, "
            "or export ANTHROPIC_API_KEY in your shell before starting the server."
        )
    return Anthropic(api_key=api_key, timeout=settings.provider_timeout_seconds)


class ProviderUnavailable(RuntimeError):
    """A sanitized, retryable provider failure."""


_circuit_lock = threading.Lock()
_circuit_failures = 0
_circuit_opened_at = 0.0


def _create_message(client: Anthropic, messages: List[Dict[str, Any]]) -> Any:
    """Call the provider with jittered retries and a process-local circuit breaker."""
    global _circuit_failures, _circuit_opened_at
    with _circuit_lock:
        if (_circuit_failures >= settings.circuit_failure_threshold and
                time.monotonic() - _circuit_opened_at < settings.circuit_recovery_seconds):
            metrics.inc("specter_provider_circuit_rejections_total")
            raise ProviderUnavailable("The assistant is temporarily unavailable. Please try again shortly.")
    for attempt in range(settings.provider_max_attempts):
        try:
            response = client.messages.create(model=MODEL, max_tokens=MAX_TOKENS,
                system=SYSTEM_PROMPT, tools=TOOLS, messages=messages)
            with _circuit_lock:
                _circuit_failures = 0
            return response
        except Exception as exc:  # provider SDK exposes several transient subclasses
            metrics.inc("specter_provider_failures_total", exception=type(exc).__name__)
            log_event("provider_failure", attempt=attempt + 1, exception=type(exc).__name__)
            if attempt + 1 < settings.provider_max_attempts:
                time.sleep((2 ** attempt) * 0.1 + random.uniform(0, 0.1))
    with _circuit_lock:
        _circuit_failures += 1
        _circuit_opened_at = time.monotonic()
    raise ProviderUnavailable("The assistant is temporarily unavailable. Please try again shortly.")


def run_agent_turn(
    history: List[Dict[str, Any]], user_message: str, state: Dict[str, Any]
) -> Tuple[str, List[Dict[str, Any]]]:
    """Run one full user turn, including any tool-use round trips.

    Returns (final_reply_text, updated_history). `state` is mutated in place
    by any tool calls the model makes.
    """
    client = _client()

    messages = history + [{"role": "user", "content": user_message}]

    # Tool-use loop: keep calling the model until it stops asking for tools.
    # Bounded to avoid a runaway loop if the model keeps calling tools.
    for _ in range(6):
        response = _create_message(client, messages)

        messages.append({"role": "assistant", "content": response.content})

        if response.stop_reason != "tool_use":
            final_text = "".join(
                block.text for block in response.content if block.type == "text"
            ).strip()
            return final_text or "I couldn't produce a safe response. Please try again.", messages

        # Execute every tool_use block the model asked for, in order.
        tool_results = []
        for block in response.content:
            if block.type != "tool_use":
                continue
            result = execute_tool(block.name, block.input, state)
            tool_results.append(
                {
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": _json_str(result),
                }
            )

        messages.append({"role": "user", "content": tool_results})

    return (
        "I'm having trouble finishing that thought -- try asking again in a moment.",
        messages,
    )


def _json_str(obj: Dict[str, Any]) -> str:
    import json

    return json.dumps(obj)
