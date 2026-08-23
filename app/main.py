import os

from dotenv import load_dotenv

load_dotenv()  # must run before we read ANTHROPIC_API_KEY anywhere

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app.agent import run_agent_turn
from app.state import get_state, new_session

app = FastAPI(title="Specter Companion API")

# Local dev serves the frontend from the same origin (see StaticFiles mount
# below), so CORS is only needed if you split frontend/backend hosts later.
# Tighten allow_origins to your actual frontend URL before deploying.
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.environ.get("CORS_ORIGINS", "*").split(","),
    allow_methods=["*"],
    allow_headers=["*"],
)


class SessionResponse(BaseModel):
    session_id: str
    state: dict


class ChatRequest(BaseModel):
    session_id: str
    message: str


class ChatResponse(BaseModel):
    reply: str
    state: dict


@app.post("/api/session", response_model=SessionResponse)
def create_session():
    session_id = new_session()
    state = get_state(session_id)
    return {"session_id": session_id, "state": _public_state(state)}


@app.post("/api/chat", response_model=ChatResponse)
def chat(req: ChatRequest):
    state = get_state(req.session_id)
    if not req.message.strip():
        raise HTTPException(status_code=400, detail="message must not be empty")

    try:
        reply, updated_history = run_agent_turn(state["history"], req.message, state)
    except RuntimeError as e:
        # Most likely a missing ANTHROPIC_API_KEY -- surface it clearly.
        raise HTTPException(status_code=500, detail=str(e))

    state["history"] = updated_history
    return {"reply": reply, "state": _public_state(state)}


def _public_state(state: dict) -> dict:
    """Strip internal fields (like raw message history) before sending to the client."""
    return {k: v for k, v in state.items() if k != "history"}


@app.get("/api/health")
def health():
    return {"ok": True, "api_key_configured": bool(os.environ.get("ANTHROPIC_API_KEY"))}


# Serve the frontend as static files from the same origin, so the whole demo
# runs with `uvicorn app.main:app` and no separate frontend server or CORS
# config is needed for local development.
app.mount("/", StaticFiles(directory="static", html=True), name="static")
