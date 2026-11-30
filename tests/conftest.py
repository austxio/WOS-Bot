import numpy as np
import pytest
from fastapi.testclient import TestClient

import app as app_module
from coords import ClientArea
from device import BaseDevice, DeviceInfo
from ledger import Ledger
from settings import SETTINGS


class FakeDevice(BaseDevice):
    def __init__(self, image: np.ndarray, area: ClientArea | None = None):
        height, width = image.shape[:2]
        self.image = image
        self.area = area or ClientArea(0, 0, width, height)
        self.taps: list[tuple[int, int]] = []
        self.swipes: list[tuple] = []
        self.backs = 0
        self.typed: list[str] = []
        self.captures = 0
        self.focus_checks = 0

    def _screencap(self) -> np.ndarray:
        self.captures += 1
        return self.image.copy()

    def _client_area(self) -> ClientArea:
        return self.area

    def _tap(self, x: int, y: int) -> None:
        self.taps.append((x, y))

    def _swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int) -> None:
        self.swipes.append((x1, y1, x2, y2, duration_ms))

    def _press_back(self) -> None:
        self.backs += 1

    def _type_text(self, text: str) -> None:
        self.typed.append(text)

    def info(self) -> DeviceInfo:
        return DeviceInfo(id="fake", name="Fake", type="fake", connected=True)


@pytest.fixture
def image():
    return np.zeros((200, 100, 3), dtype=np.uint8)


@pytest.fixture
def fake(image):
    return FakeDevice(image, ClientArea(15, 25, 100, 200))


@pytest.fixture
def client(tmp_path, fake):
    previous_mode = SETTINGS.input_mode
    app_module.dm.attach(fake)
    app_module.dm.session.stop()
    book = Ledger(tmp_path / "ledger.jsonl", tz_name="UTC", reset_hour=0)
    app_module.app.state.ledger = book
    app_module.ledger = book
    app_module.running_task = None
    app_module.stop_event.clear()
    with TestClient(app_module.app) as test_client:
        yield test_client
    app_module.dm.session.stop()
    app_module.dm._current = None
    app_module.running_task = None
    SETTINGS.input_mode = previous_mode


def start_session(client) -> None:
    response = client.post(
        "/agent/session/start",
        json={"game_ready": True, "account_ready": True, "user_started": True, "note": "test"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["session"]["active"] is True
