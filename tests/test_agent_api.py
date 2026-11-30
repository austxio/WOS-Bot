import base64

import cv2
import numpy as np

import vision
from tests.conftest import start_session


def test_capture_and_input_are_blocked_until_preflight(client):
    for path, kwargs in (
        ("/agent/screenshot", {}),
        ("/agent/tap", {"json": {"x": 1, "y": 1}}),
        ("/agent/swipe", {"json": {"x1": 0, "y1": 0, "x2": 1, "y2": 1}}),
        ("/agent/back", {}),
        ("/agent/type", {"json": {"text": "hi"}}),
        ("/agent/find", {"json": {"template": "mail_button.png"}}),
    ):
        response = client.post(path, **kwargs) if path != "/agent/screenshot" else client.get(path)
        assert response.status_code == 403, path
        assert response.json()["ok"] is False

    shot = client.post("/screenshot")
    assert shot.status_code == 403
    assert "session" in shot.json()["message"].lower()


def test_partial_preflight_does_not_open_a_session(client):
    response = client.post("/agent/session/start", json={"game_ready": True, "account_ready": True})
    assert response.status_code == 400
    assert client.get("/agent/session").json()["session"]["active"] is False


def test_tap_pixels_and_normalized_map_to_the_client(client, fake):
    start_session(client)
    status = client.get("/agent/status").json()
    assert status["session"]["active"] is True
    assert status["device"]["id"] == "fake"
    assert status["dpi_awareness"]

    origin = client.post("/agent/tap", json={"x": 0, "y": 0}).json()
    assert origin["ok"] is True
    assert origin["client"] == {"x": 0, "y": 0}
    assert origin["screen"] == {"x": 15, "y": 25}

    corner = client.post("/agent/tap", json={"x": 1, "y": 1, "normalized": True}).json()
    assert corner["client"] == {"x": 99, "y": 199}
    assert corner["screen"] == {"x": 114, "y": 224}

    outside = client.post("/agent/tap", json={"x": 100, "y": 0})
    assert outside.status_code == 400

    swipe = client.post(
        "/agent/swipe",
        json={"x1": 0.0, "y1": 1.0, "x2": 1.0, "y2": 0.0, "normalized": True, "duration_ms": 400},
    ).json()
    assert swipe["start"] == {"x": 0, "y": 199}
    assert swipe["end"] == {"x": 99, "y": 0}
    assert swipe["screen_start"] == {"x": 15, "y": 224}

    assert client.post("/agent/back").json()["ok"] is True
    assert client.post("/agent/type", json={"text": "สวัสดี"}).json()["length"] == 6
    assert fake.taps == [(0, 0), (99, 199)]
    assert fake.swipes[0][:4] == (0, 199, 99, 0)
    assert fake.backs == 1
    assert fake.typed == ["สวัสดี"]


def test_screenshot_png_and_json_report_client_size(client):
    start_session(client)
    png = client.get("/agent/screenshot?format=png")
    assert png.status_code == 200
    assert png.headers["content-type"].startswith("image/png")
    assert png.headers["x-client-width"] == "100"
    assert png.headers["x-client-height"] == "200"
    assert png.headers["x-client-origin-x"] == "15"
    decoded = cv2.imdecode(np.frombuffer(png.content, dtype=np.uint8), cv2.IMREAD_COLOR)
    assert decoded.shape == (200, 100, 3)

    body = client.get("/agent/screenshot").json()
    raw = base64.b64decode(body["image_base64"])
    assert body["width"] == 100
    assert body["height"] == 200
    assert body["origin_x"] == 15
    assert body["byte_size"] == len(raw)


def test_find_returns_match_location(client, fake, tmp_path, monkeypatch):
    rng = np.random.default_rng(11)
    pattern = rng.integers(0, 255, (18, 16, 3), dtype=np.uint8)
    cv2.imwrite(str(tmp_path / "marker.png"), pattern)
    screen = np.full((200, 100, 3), 20, dtype=np.uint8)
    screen[50:68, 30:46] = pattern
    fake.image = screen
    monkeypatch.setattr(vision, "TEMPLATES_DIR", tmp_path)
    start_session(client)

    body = client.post("/agent/find", json={"template": "marker.png", "confidence": 0.9}).json()
    assert body["found"] is True
    assert body["confidence"] >= 0.9
    assert body["center_x"] == 30 + 8
    assert body["center_y"] == 50 + 9
    assert "normalized" in body

    missing = client.post("/agent/find", json={"template": "nope.png"})
    assert missing.status_code == 404
    escape = client.post("/agent/find", json={"template": "../secrets.png"})
    assert escape.status_code == 400


def test_ledger_api_round_trip(client):
    denied = client.post(
        "/agent/ledger",
        json={
            "surface": "mail",
            "workflow": "mail",
            "target": "claim_all",
            "action": "tap",
            "state": "claimed",
            "verified": False,
        },
    )
    assert denied.status_code == 400

    saved = client.post(
        "/agent/ledger",
        json={
            "surface": "mail",
            "workflow": "mail",
            "target": "claim_all",
            "action": "tap",
            "state": "claimed",
            "verified": True,
            "evidence": {"confidence": 0.99},
        },
    ).json()
    assert saved["entry"]["state"] == "claimed"

    decision = client.post(
        "/agent/ledger/decide",
        json={"surface": "mail", "workflow": "mail", "target": "claim_all", "confirm_available": True},
    ).json()
    assert decision["decision"] == "skip"
    listed = client.get("/agent/ledger").json()
    assert listed["count"] == 1
    page = client.get("/ledger")
    assert page.status_code == 200
    assert "claim_all" in page.text
    assert listed["reset_day"] in page.text


def test_dashboard_session_form_and_task_run_gate(client):
    page = client.get("/")
    assert page.status_code == 200
    assert "Session off" in page.text
    started = client.post(
        "/session/start",
        data={"game_ready": "1", "account_ready": "1", "user_started": "1", "note": "ready"},
        follow_redirects=True,
    )
    assert "Session on" in started.text
    client.post("/session/stop", follow_redirects=True)
    refused = client.post("/agent/tap", json={"x": 1, "y": 1})
    assert refused.status_code == 403


def test_settings_reject_unknown_input_mode(client):
    response = client.post("/agent/settings", json={"input_mode": "magic"})
    assert response.status_code == 400
    ok = client.post("/agent/settings", json={"input_mode": "message"})
    assert ok.json()["settings"]["input_mode"] == "message"
    assert ok.json()["settings"]["input_needs_foreground"] is False
