import os
import time
import uuid
from datetime import datetime, timezone
from typing import Literal

from dotenv import load_dotenv
load_dotenv()

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from app.agent import ProviderUnavailable, run_agent_turn
from app.observability import log_event, metrics, request_id
from app.state import (authenticate, consume_limit, database_ready, get_state, new_session,
                       record_telemetry, save_state, session_info)
from app.state import session_lock

app = FastAPI(title="Specter Companion API")
app.add_middleware(CORSMiddleware, allow_origins=os.environ.get("CORS_ORIGINS", "http://localhost:8000").split(","),
                   allow_methods=["GET", "POST"], allow_headers=["Authorization", "Content-Type", "X-Request-ID"])


@app.middleware("http")
async def observe_requests(request: Request, call_next):
    rid = request.headers.get("X-Request-ID", str(uuid.uuid4()))[:64]
    token = request_id.set(rid)
    started = time.monotonic()
    try:
        response = await call_next(request)
        metrics.inc("specter_http_requests_total", method=request.method, status=str(response.status_code))
        response.headers["X-Request-ID"] = rid
        log_event("request_complete", method=request.method, path=request.url.path,
                  status=response.status_code, duration_ms=round((time.monotonic() - started) * 1000, 1))
        return response
    finally:
        request_id.reset(token)


class SessionRequest(BaseModel):
    telemetry_consent: bool = False


class SessionResponse(BaseModel):
    session_id: str
    access_token: str
    tier: str
    state: dict


class ChatRequest(BaseModel):
    session_id: str
    message: str = Field(min_length=1, max_length=4000)

    @field_validator("message")
    @classmethod
    def not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("message must not be empty")
        return value


class ChatResponse(BaseModel):
    reply: str
    state: dict
    limit_remaining: int


class TelemetryRequest(BaseModel):
    session_id: str
    observed_at: datetime
    network: str = Field(min_length=1, max_length=80)
    cloak_active: bool
    kill_switch: bool
    fortress_mode: bool
    score: int = Field(ge=0, le=100)
    trackers_blocked_today: int = Field(ge=0)
    fingerprint_attempts_scrambled_today: int = Field(ge=0)
    region: str | None = Field(default=None, max_length=80)
    tracking_pressure: Literal["low", "moderate", "elevated", "high", "unknown"] = "unknown"
    censorship_risk: Literal["low", "moderate", "elevated", "high", "unknown"] = "unknown"

    @field_validator("observed_at")
    @classmethod
    def timezone_required(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("observed_at must include a timezone")
        return value


class ConsentRequest(BaseModel):
    # Consent is immutable for this session in this small API: disabling requires a fresh session.
    enabled: Literal[True]


def bearer_token(authorization: str | None = Header(default=None)) -> str:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="invalid session credentials")
    return authorization[7:]


def require_session(session_id: str, token: str) -> None:
    if not authenticate(session_id, token):
        raise HTTPException(status_code=401, detail="invalid session credentials")


@app.post("/api/session", response_model=SessionResponse)
def create_session(req: SessionRequest = SessionRequest()):
    session_id, token = new_session(telemetry_consent=req.telemetry_consent)
    return {"session_id": session_id, "access_token": token, "tier": "free", "state": _public_state(get_state(session_id))}


@app.post("/api/chat", response_model=ChatResponse)
def chat(req: ChatRequest, token: str = Depends(bearer_token)):
    require_session(req.session_id, token)
    with session_lock(req.session_id):
        allowed, remaining, limit = consume_limit(req.session_id, "chat")
        if not allowed:
            metrics.inc("specter_limit_rejections_total", kind="chat")
            raise HTTPException(status_code=429, detail=f"daily chat limit of {limit} reached", headers={"Retry-After": "3600"})
        state = get_state(req.session_id)
        if state is None:
            raise HTTPException(status_code=404, detail="session not found")
        try:
            reply, updated_history = run_agent_turn(state["history"], req.message, state)
        except ProviderUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc), headers={"Retry-After": "5"})
        except RuntimeError as exc:
            log_event("configuration_error", exception=type(exc).__name__)
            raise HTTPException(status_code=503, detail="The assistant is not configured.")
        state["history"] = updated_history
        save_state(req.session_id, state)
    metrics.inc("specter_chat_turns_total", tier=session_info(req.session_id)["tier"])
    return {"reply": reply, "state": _public_state(state), "limit_remaining": remaining}


@app.post("/api/telemetry", status_code=202)
def telemetry(req: TelemetryRequest, token: str = Depends(bearer_token)):
    require_session(req.session_id, token)
    info = session_info(req.session_id)
    if not info or not info["telemetry_consent"]:
        raise HTTPException(status_code=403, detail="telemetry consent is required")
    observed = req.observed_at.astimezone(timezone.utc)
    if observed > datetime.now(timezone.utc):
        raise HTTPException(status_code=400, detail="observed_at cannot be in the future")
    allowed, remaining, limit = consume_limit(req.session_id, "telemetry")
    if not allowed:
        raise HTTPException(status_code=429, detail=f"telemetry limit of {limit}/minute reached", headers={"Retry-After": "60"})
    payload = req.model_dump(exclude={"session_id", "observed_at"}, exclude_none=True)
    state = record_telemetry(req.session_id, observed.isoformat(), payload)
    metrics.inc("specter_telemetry_events_total", tier=info["tier"])
    return {"accepted": True, "limit_remaining": remaining, "state": _public_state(state)}


def _public_state(state: dict | None) -> dict:
    return {k: v for k, v in (state or {}).items() if k != "history"}


@app.get("/api/health")
def health():
    ready = database_ready()
    if not ready:
        raise HTTPException(status_code=503, detail="database unavailable")
    return {"ok": True, "api_key_configured": bool(os.environ.get("ANTHROPIC_API_KEY")), "storage": "ok"}


@app.get("/metrics", response_class=PlainTextResponse, include_in_schema=False)
def prometheus_metrics():
    return metrics.render()


app.mount("/", StaticFiles(directory="static", html=True), name="static")
