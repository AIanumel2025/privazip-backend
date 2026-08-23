from datetime import datetime, timedelta, timezone


def test_session_requires_bearer_token(client, session):
    data, _ = session
    response = client.post("/api/chat", json={"session_id": data["session_id"], "message": "status"})
    assert response.status_code == 401


def test_real_telemetry_updates_public_state(client, session):
    data, headers = session
    payload = {"session_id": data["session_id"], "observed_at": datetime.now(timezone.utc).isoformat(),
        "network": "Office WiFi", "cloak_active": True, "kill_switch": True,
        "fortress_mode": False, "score": 94, "trackers_blocked_today": 12,
        "fingerprint_attempts_scrambled_today": 8, "region": "GB",
        "tracking_pressure": "moderate", "censorship_risk": "low"}
    response = client.post("/api/telemetry", json=payload, headers=headers)
    assert response.status_code == 202
    assert response.json()["state"]["network"] == "Office WiFi"
    assert response.json()["state"]["trackers_blocked_today"] == 12


def test_telemetry_rejects_future_and_missing_consent(client, session):
    data, headers = session
    payload = {"session_id": data["session_id"], "observed_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
        "network": "WiFi", "cloak_active": True, "kill_switch": True, "fortress_mode": False,
        "score": 50, "trackers_blocked_today": 0, "fingerprint_attempts_scrambled_today": 0}
    assert client.post("/api/telemetry", json=payload, headers=headers).status_code == 400
    no_consent = client.post("/api/session", json={}).json()
    payload["session_id"] = no_consent["session_id"]
    payload["observed_at"] = datetime.now(timezone.utc).isoformat()
    no_headers = {"Authorization": f"Bearer {no_consent['access_token']}"}
    assert client.post("/api/telemetry", json=payload, headers=no_headers).status_code == 403


def test_chat_persists_memory(client, session, monkeypatch):
    data, headers = session
    def fake_turn(history, message, state):
        assert history == []
        return "Protected", [{"role": "user", "content": message}, {"role": "assistant", "content": "Protected"}]
    monkeypatch.setattr("app.main.run_agent_turn", fake_turn)
    response = client.post("/api/chat", json={"session_id": data["session_id"], "message": "Status?"}, headers=headers)
    assert response.status_code == 200
    from app.state import get_state
    assert len(get_state(data["session_id"])["history"]) == 2


def test_metrics_are_exposed(client):
    client.get("/api/health")
    response = client.get("/metrics")
    assert response.status_code == 200
    assert "specter_http_requests_total" in response.text


def test_free_tier_chat_quota_is_enforced(client, session, monkeypatch):
    data, headers = session
    monkeypatch.setattr("app.main.run_agent_turn", lambda history, message, state: ("ok", []))
    statuses = [client.post("/api/chat", json={"session_id": data["session_id"], "message": "x"}, headers=headers).status_code for _ in range(21)]
    assert statuses[:20] == [200] * 20
    assert statuses[20] == 429
