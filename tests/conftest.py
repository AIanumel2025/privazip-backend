from dataclasses import replace
import os
import pytest
from fastapi.testclient import TestClient

import app.state as state


@pytest.fixture
def client(monkeypatch):
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("TEST_DATABASE_URL is required for PostgreSQL integration tests")
    configured = replace(state.settings, database_url=database_url, provider_max_attempts=1)
    monkeypatch.setattr(state, "settings", configured)
    state.initialize()
    with state._db() as conn:
        conn.execute("TRUNCATE telemetry, usage, sessions RESTART IDENTITY CASCADE")
    import app.agent as agent
    monkeypatch.setattr(agent, "settings", configured)
    from app.main import app
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def session(client):
    response = client.post("/api/session", json={"telemetry_consent": True})
    assert response.status_code == 200
    data = response.json()
    return data, {"Authorization": f"Bearer {data['access_token']}"}
