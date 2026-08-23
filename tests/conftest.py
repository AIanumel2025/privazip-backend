from dataclasses import replace
import pytest
from fastapi.testclient import TestClient

import app.state as state


@pytest.fixture
def client(tmp_path, monkeypatch):
    configured = replace(state.settings, database_path=str(tmp_path / "test.db"), provider_max_attempts=1)
    monkeypatch.setattr(state, "settings", configured)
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
