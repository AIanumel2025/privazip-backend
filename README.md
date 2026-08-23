# PRIVAZIP Backend — Specter Companion

> [!IMPORTANT]
> **PRIVAZIP is actively being developed and is not yet production-ready.** This repository is a local demonstration of the Specter Companion experience. Deployment architecture, hosting instructions, availability, and release details will be published as the product matures.

PRIVAZIP's backend powers **Specter Companion**, an AI-assisted privacy interface for the PRIVAZIP VPN concept. Instead of making users interpret a collection of switches and security counters on their own, Specter can explain the current protection state in plain language and—after an explicit request—use a constrained set of tools to change supported settings.

The service combines FastAPI, Anthropic's Messages API with tool use, durable PostgreSQL-backed sessions, authenticated client telemetry, tier-aware quotas, and a small browser-based client.

## What this backend is for

The service connects a conversational assistant to a deliberately narrow representation of VPN protection state. Specter can:

- inspect the latest consented VPN-client measurement of network, Cloak state, kill switch, Fortress Mode, persona, and Specter Score;
- enable or disable the kill switch and Fortress Mode;
- switch among the `Everyday`, `Traveler`, `Journalist`, and `Founder` personas;
- report submitted regional “Threat Weather” signals while clearly returning `unknown` when no signal exists;
- report aggregate Ghost Log counters without returning browsing history; and
- answer privacy questions through an AI model while keeping actions grounded in defined tools.

The assistant is intentionally **not** given visited URLs, search terms, page contents, or typed data. An opted-in VPN client submits only the minimum protection measurements needed by the tools; setting actions update the session representation that the embedding client is responsible for applying to its device controls.

### Architecture at a glance

```text
Browser demo
   │  POST /api/session and POST /api/chat
   ▼
FastAPI application
   ├── PostgreSQL session, conversation, telemetry, and quota store
   └── Specter agent loop
          ├── Anthropic Messages API
          └── constrained tools that read or mutate session state
```

| Area | Current implementation | Responsibility |
| --- | --- | --- |
| HTTP API | `app/main.py` | Session creation, chat validation, health response, CORS, and static-file hosting |
| AI orchestration | `app/agent.py` | System prompt, tool schemas, bounded tool-use loop, and model configuration |
| Durable state | `app/state.py` | Persistent protection state, bounded conversation memory, telemetry, consent, and quotas |
| Operations | `app/observability.py` | Privacy-safe JSON event logs and Prometheus-format counters |
| Demo UI | `static/specter-companion.html` | Chat experience, suggested prompts, status display, and API calls |

## Who benefits from VPNs with AI integration?

AI does not make a VPN tunnel inherently more secure. Its value here is in making security controls easier to understand and operate. Potential beneficiaries include:

- **Everyday users** who want clear answers such as “Am I protected on this network?” without learning networking terminology.
- **Travelers and remote workers** who regularly move between hotel, airport, café, and coworking networks and need context-aware reminders.
- **Journalists, researchers, and civil-society teams** who may need stronger defaults and concise explanations of their protection posture. This prototype is not a substitute for organizational security advice or a threat-model review.
- **Founders and small teams** that lack dedicated security staff but still need understandable privacy controls.
- **People with accessibility or usability needs** who benefit from a conversational alternative to navigating several settings screens.
- **Support and education teams** that want consistent, plain-language explanations of privacy features.

The integration should remain assistive rather than autonomous: actions need to be constrained, state must be verified before claims are made, and consequential changes should be visible and reversible.

## Set up the prototype locally

### Prerequisites

- Docker Engine with Docker Compose (recommended), or Python 3.10+ and PostgreSQL 14+
- An Anthropic API key with access to the configured model
- A modern browser

### 1. Clone and enter the project

```bash
git clone <repository-url>
cd privazip-backend
```

### 2. Run the portable Docker stack (recommended)

Copy the example environment file and provide your model API key:

```bash
cp .env.example .env
# Edit .env and set ANTHROPIC_API_KEY.
docker compose up --build -d
docker compose ps
```

Open <http://127.0.0.1:8000/>. Compose starts both the API and PostgreSQL, waits for the database health check, and stores database files in the named `postgres_data` volume. To move the application to another machine, copy the repository (and your uncommitted `.env`) and run the same `docker compose up --build -d` command. Never commit `.env`.

Stop the services with `docker compose down`. This preserves database data; use `docker compose down -v` only when you intentionally want to delete it. View runtime output with `docker compose logs -f app`.

### 3. Run directly on the host (optional)

Start PostgreSQL and create a database/user, then create an isolated environment and install dependencies:

```bash
python -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

### 4. Configure the application

Create a `.env` file in the repository root (do not commit it):

```dotenv
ANTHROPIC_API_KEY=your_api_key_here
# Optional override; otherwise app/agent.py uses its current default.
# ANTHROPIC_MODEL=your_supported_model_id
# Optional comma-separated origins if the frontend runs elsewhere.
# CORS_ORIGINS=http://localhost:3000
DATABASE_URL=postgresql://privazip:privazip@localhost:5432/privazip
# HISTORY_LIMIT=40
```

### 5. Start the API and demo

```bash
uvicorn app.main:app --reload
```

Open <http://127.0.0.1:8000/>. The root redirect loads the included Specter Companion client.

### 6. Verify the service

```bash
curl http://127.0.0.1:8000/api/health
curl -X POST http://127.0.0.1:8000/api/session -H 'Content-Type: application/json' \
  -d '{"telemetry_consent":true}'
```

The health endpoint can run without an API key, but chat requests require `ANTHROPIC_API_KEY` and may incur provider usage costs. A basic interaction can be sent after copying the `session_id` from the session response:

```bash
curl -X POST http://127.0.0.1:8000/api/chat \
  -H 'Content-Type: application/json' \
  -d '{"session_id":"PASTE_SESSION_ID","message":"Am I safe on this WiFi?"}'
```

## API reference

### `GET /api/health`

Returns server readiness and whether an API key is configured. It does not validate the key or contact Anthropic.

### `POST /api/session`

Creates a random session credential and returns its initial public state. The optional body is `{"telemetry_consent": true}`; consent defaults to false.

### `POST /api/chat`

Accepts:

```json
{
  "session_id": "session UUID returned by /api/session",
  "message": "Turn on Fortress Mode"
}
```

Send the returned access token as `Authorization: Bearer <token>` on chat and telemetry requests. The chat response contains the model reply, updated public state, and remaining tier allowance. Raw conversation memory is excluded and is bounded by `HISTORY_LIMIT`.

### `POST /api/telemetry`

An authenticated, explicitly consented VPN client can report its measured protection state, including observation time, network label, tunnel/control status, score, and aggregate blocked-event counters. The endpoint validates ranges and freshness, persists the sample, and updates the state used by agent tools. It never accepts URLs or browsing content. Sessions created without `telemetry_consent: true` receive `403`.

### `GET /metrics`

Returns Prometheus text counters for request outcomes, chat turns, telemetry events, provider failures, circuit rejections, and quota rejections. Structured application logs contain request metadata and exception classes, never prompts, responses, access tokens, or telemetry payloads.

## Durability and failure behavior

- PostgreSQL storage survives restarts and supports multiple application workers or hosts. Compose persists it in the `postgres_data` volume; production deployments should use unique credentials, backups, TLS, and preferably a managed PostgreSQL service.
- Conversation memory is retained per authenticated session and pruned to the latest 40 API messages by default.
- `free`, `plus`, and `max` policies define daily chat and per-minute telemetry limits. New public sessions are intentionally `free`; production subscription validation should assign paid tiers server-side.
- Provider calls use a configurable timeout, bounded exponential retries with jitter, and a circuit breaker. Exhausted calls return a sanitized `503` with `Retry-After` rather than leaking SDK details.
- Every response has an `X-Request-ID`, and metrics/logs make failures and saturation diagnosable without collecting chat content.

## Tests

Point the integration suite at a dedicated, disposable PostgreSQL database. The suite truncates its PRIVAZIP tables before running, so never use a production database:

```bash
export TEST_DATABASE_URL=postgresql://privazip:privazip@localhost:5432/privazip_test
python -m pytest -q
```

The suite covers authenticated access, consent and telemetry validation, persistent conversation memory, honest Ghost Log counters, strict tool arguments, and metrics exposure.

## Supported agent tools

| Tool | Reads or changes |
| --- | --- |
| `get_protection_status` | Reads the latest measured protection state |
| `toggle_fortress_mode` | Toggles Fortress Mode and adjusts the score within `0..100` |
| `toggle_kill_switch` | Toggles the session's kill switch control |
| `get_threat_weather` | Returns measured contextual risk signals or `unknown` |
| `get_ghost_log` | Returns aggregate VPN-client counters without fabricating growth |
| `switch_persona` | Selects one of four allow-listed personas |

The tool loop is capped at six model round trips to avoid an unbounded sequence of calls.

## Edge cases and current limitations

This prototype favors clarity over production completeness. Developers and evaluators should account for the following:

| Scenario | Current behavior | Production direction |
| --- | --- | --- |
| Missing API key | `/api/chat` returns HTTP 500 with a configuration message | Validate configuration at startup and return sanitized operational errors |
| Blank message | Rejected with HTTP 400 | Also enforce an explicit maximum length and request-size limit |
| Unknown session ID | Rejected unless a matching bearer credential exists | Bind sessions to the product's account/device authorization layer |
| Process restart | PostgreSQL restores sessions, bounded memory, telemetry, and quota buckets | Back up the database and define retention/deletion jobs |
| Multiple workers/instances | PostgreSQL coordinates database writes; in-process session locks remain host-local | Add distributed per-session serialization or optimistic concurrency controls |
| Concurrent messages | State/history updates can race | Add per-session serialization, idempotency, and optimistic concurrency controls |
| Long conversations | History grows without pruning | Add token budgeting, summarization, retention limits, and deletion controls |
| Provider outage, timeout, or rate limit | Bounded retries, timeout, circuit breaker, sanitized `503`, and `Retry-After` | Tune thresholds against service-level objectives |
| Invalid model output | Empty or partial text may reach the client | Add response validation and a safe fallback path |
| Tool arguments | Some booleans are coerced and unknown tools return an error object | Validate arguments strictly against schemas and audit rejected calls |
| Browser rendering | Model HTML is escaped, but user-message escaping is minimal | Centralize proven sanitization and adopt a restrictive Content Security Policy |
| CORS | Defaults to `*` | Allow only known production origins and limit methods/headers |
| Authentication and abuse | Not implemented | Add authentication, authorization, quotas, rate limiting, and abuse monitoring |
| Threat Weather/Ghost Log | Uses consented client counters/signals and returns unknown/zero before the first sample | Review client signal provenance and surface freshness in every relevant UI |
| Privacy claims | The demo stores conversation history in server memory and calls a hosted model | Define consent, minimization, retention, redaction, provider policy, and on-device boundaries before release |

Also consider prompt injection, model hallucination, tool authorization, accessibility, localization, telemetry consent, secrets management, dependency scanning, audit logging that excludes sensitive content, and incident response. AI guidance should never be the only control protecting a high-risk user.

## Development notebook

[`docs/privazip_development_process.ipynb`](docs/privazip_development_process.ipynb) is a detailed, valid Jupyter notebook that walks through the project's goals, architecture, agent/tool design, API flow, privacy boundary, local setup, verification strategy, edge cases, and production roadmap. Its code cells inspect or exercise local components without requiring a live Anthropic call unless explicitly noted.

Launch it with:

```bash
python -m pip install notebook
jupyter notebook docs/privazip_development_process.ipynb
```

Installing Jupyter is optional and is intentionally not included in the runtime requirements.

## Production status and roadmap

**The application is still in the production process.** The included server and UI are a functional development prototype, not a deployed VPN service and not a security guarantee. Details about deployment—including infrastructure, supported platforms, data residency, operational controls, availability targets, and release timing—will be revealed soon.

Before a production release, the project needs at least:

1. a documented threat model and independent security/privacy review;
2. real authentication and device authorization;
3. a deliberate on-device versus server-side data architecture;
4. strict tool permissions, confirmation UX, and immutable security invariants;
5. production storage/session semantics, if server-side state remains necessary;
6. request limits, observability, redaction, failure recovery, and incident response;
7. automated unit, integration, browser, load, and adversarial AI tests;
8. locked dependencies, secret management, CI/CD, and supply-chain controls; and
9. accurate user-facing disclosures, consent, retention, deletion, and support policies.

## Responsible development

- Never commit `.env` files or API keys.
- Treat model responses as untrusted output and tool requests as untrusted input.
- Preserve a human-understandable, reversible path for every setting change.
- Do not infer that a user is safe solely from a score or an AI response.
- Report security issues privately to the maintainers rather than including exploit details in a public issue.

## License and contributions

No license or contribution policy is currently included in this repository. Until maintainers publish them, do not assume permission to redistribute or reuse the code. Contribution and deployment guidance will be added as the project approaches release.
