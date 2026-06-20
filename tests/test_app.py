"""End-to-end tests over the HTTP layer: serving, the turn flow, SSE, errors."""

import pytest
from starlette.testclient import TestClient

import app as appmod
from poker.engine import GameEngine


@pytest.fixture(autouse=True)
def fast_and_fresh():
    """Zero the animation delay and give each test a fresh, seeded game."""
    appmod.BOT_DELAY = 0.0
    appmod.engine = GameEngine(seed=2024)
    appmod.subscribers.clear()
    yield


def test_index_serves_html():
    with TestClient(appmod.app) as c:
        r = c.get("/")
        assert r.status_code == 200
        assert "德州扑克" in r.text


def test_newhand_reaches_human_turn_or_settles():
    with TestClient(appmod.app) as c:
        assert c.post("/newhand").status_code == 200
        st = c.get("/state").json()
        assert st["hand_no"] == 1
        assert st["is_human_turn"] or st["hand_over"]
        if st["is_human_turn"]:
            assert st["moves"] is not None
            assert st["analysis"]["equity"] is not None


def test_human_can_play_a_full_hand_over_http():
    with TestClient(appmod.app) as c:
        c.post("/newhand")
        guard = 0
        while guard < 100:
            guard += 1
            st = c.get("/state").json()
            if st["hand_over"]:
                break
            if st["is_human_turn"]:
                acts = st["moves"]["actions"]
                action = "CHECK" if "CHECK" in acts else ("CALL" if "CALL" in acts else "FOLD")
                r = c.post("/action", json={"action": action})
                assert r.status_code == 200
            else:
                break  # bots already driven by the endpoint; should be human or over
        st = c.get("/state").json()
        assert st["hand_over"]
        assert "review" in st and st["review"]["winners"]


def test_illegal_action_returns_400():
    with TestClient(appmod.app) as c:
        c.post("/newhand")
        st = c.get("/state").json()
        if not st["is_human_turn"]:
            pytest.skip("hand settled before human action")
        r = c.post("/action", json={"action": "TELEPORT"})
        assert r.status_code == 400
        assert "error" in r.json()


def test_action_out_of_turn_returns_400():
    with TestClient(appmod.app) as c:
        # no hand started yet -> human action must be rejected
        r = c.post("/action", json={"action": "CHECK"})
        assert r.status_code == 400


# Note: the SSE endpoint (`/events`) serves an infinite stream, which the
# synchronous TestClient cannot drain without blocking on teardown. It is
# verified end-to-end against a live Uvicorn server instead (see scripts/
# smoke_sse.py), not here.
