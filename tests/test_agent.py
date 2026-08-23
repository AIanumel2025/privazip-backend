from app.agent import execute_tool
from app.state import default_state


def test_ghost_log_reports_without_fabricating_growth():
    state = default_state()
    first = execute_tool("get_ghost_log", {}, state)
    second = execute_tool("get_ghost_log", {}, state)
    assert first == second == {"trackers_blocked_today": 0, "fingerprint_attempts_scrambled_today": 0}


def test_tool_boolean_is_strict():
    state = default_state()
    result = execute_tool("toggle_kill_switch", {"enabled": "false"}, state)
    assert "error" in result
    assert state["kill_switch"] is True
