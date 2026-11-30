import threading
import time
from pathlib import Path

import cv2
import numpy as np
import pytest

import engine
from device import ForegroundRequired
from engine import STEP_GAP_S, RunResult, Step, Task, load_all_tasks, run_task, validate_task
from ledger import Ledger
from session import SessionClosed, SessionGate
from tests.conftest import FakeDevice
from vision import locate_template


@pytest.fixture(autouse=True)
def no_step_gap(monkeypatch):
    monkeypatch.setattr(engine, "STEP_GAP_S", 0)


def test_existing_tasks_still_load():
    tasks = {task.filename: task for task in load_all_tasks()}
    assert {"daily_rewards.yaml", "exploration.yaml", "mail_reward.yaml"} <= set(tasks)
    first = tasks["daily_rewards.yaml"].steps[0]
    assert first.action == "if_found"
    assert first.then_steps[0].action == "tap_back"
    errors = validate_task(tasks["daily_rewards.yaml"])
    assert any("needs a template image" in error for error in errors)


def test_stop_interrupts_a_wait_before_later_steps():
    device = FakeDevice(np.zeros((20, 20, 3), dtype=np.uint8))
    stop = threading.Event()

    def trip():
        time.sleep(0.15)
        stop.set()

    threading.Thread(target=trip, daemon=True).start()
    task = Task(name="wait", steps=[Step(action="wait", seconds=5), Step(action="tap", x=1, y=1)])
    started = time.monotonic()
    result = run_task(task, device, stop_flag=stop.is_set)
    elapsed = time.monotonic() - started
    assert result.status == "stopped"
    assert elapsed < 1.5
    assert device.taps == []


def test_retries_then_fail_without_tapping(tmp_path, monkeypatch):
    _write_template(tmp_path, "missing-look.png")
    monkeypatch.setattr(engine, "TEMPLATES_DIR", tmp_path)
    monkeypatch.setattr("vision.TEMPLATES_DIR", tmp_path)
    device = FakeDevice(np.full((40, 40, 3), 8, dtype=np.uint8))
    task = Task(
        name="look",
        steps=[
            Step(action="find_and_tap", template="missing-look.png", retries=3, retry_delay=0, timeout=0),
            Step(action="tap", x=4, y=5),
        ],
    )
    result = run_task(task, device)
    assert result.status == "failed"
    assert device.captures == 3
    assert device.taps == []


def test_timeout_stops_retries_early(tmp_path, monkeypatch):
    _write_template(tmp_path, "slow.png")
    monkeypatch.setattr(engine, "TEMPLATES_DIR", tmp_path)
    monkeypatch.setattr("vision.TEMPLATES_DIR", tmp_path)
    device = FakeDevice(np.full((40, 40, 3), 8, dtype=np.uint8))
    task = Task(
        name="slow",
        steps=[Step(
            action="find_and_tap",
            template="slow.png",
            retries=30,
            retry_delay=0.2,
            timeout=0.35,
            optional=True,
        )],
    )
    started = time.monotonic()
    result = run_task(task, device)
    assert result.status == "completed"
    assert time.monotonic() - started < 1.5
    assert device.captures < 10


def test_foreground_is_required_only_when_the_input_mode_needs_it():
    image = np.zeros((10, 10, 3), dtype=np.uint8)

    class Focused(FakeDevice):
        def input_needs_foreground(self):
            return True

        def ensure_active(self):
            self.focus_checks += 1
            raise ForegroundRequired(
                "Whiteout Survival is not the active window. Focus it, then run the task again."
            )

    blocked = Focused(image)
    result = run_task(Task(name="t", steps=[Step(action="tap", x=1, y=1)]), blocked)
    assert result.status == "failed"
    assert "not the active window" in result.error
    assert blocked.taps == []
    assert blocked.focus_checks == 1

    class BackgroundOk(FakeDevice):
        def input_needs_foreground(self):
            return False

        def ensure_active(self):
            raise AssertionError("message mode must not require foreground")

    allowed = BackgroundOk(image)
    result = run_task(Task(name="t", steps=[Step(action="tap", x=2, y=3)]), allowed)
    assert result.status == "completed"
    assert allowed.taps == [(2, 3)]


def test_session_gate_blocks_a_task_before_input():
    device = FakeDevice(np.zeros((10, 10, 3), dtype=np.uint8))
    device.session = SessionGate()
    result = run_task(Task(name="t", steps=[Step(action="tap", x=1, y=1)]), device)
    assert result.status == "failed"
    assert isinstance(result.error, str)
    assert device.taps == []
    with pytest.raises(SessionClosed):
        device.session.require("input")


def test_ledger_does_not_repeat_a_verified_claim_or_a_blind_retry(tmp_path):
    device = FakeDevice(np.zeros((30, 30, 3), dtype=np.uint8))
    book = Ledger(tmp_path / "ledger.jsonl", tz_name="UTC", reset_hour=0)
    task = Task(
        name="VIP",
        steps=[Step(action="tap", x=6, y=7, ledger_surface="vip", ledger_target="free_chest")],
    )
    first = run_task(task, device, ledger=book)
    assert first.status == "completed"
    assert device.taps == [(6, 7)]
    second = run_task(task, device, ledger=book)
    assert second.status == "failed"
    assert device.taps == [(6, 7)]

    book.record(
        surface="vip",
        workflow="VIP",
        target="free_chest",
        action="tap",
        state="claimed",
        verified=True,
    )
    third = run_task(task, device, ledger=book)
    assert third.status == "completed"
    assert device.taps == [(6, 7)]


def test_find_and_tap_records_an_unresolved_attempt(tmp_path, monkeypatch):
    pattern = _write_template(tmp_path, "button.png")
    monkeypatch.setattr(engine, "TEMPLATES_DIR", tmp_path)
    monkeypatch.setattr("vision.TEMPLATES_DIR", tmp_path)
    screen = np.full((80, 80, 3), 15, dtype=np.uint8)
    height, width = pattern.shape[:2]
    screen[10:10 + height, 12:12 + width] = pattern
    device = FakeDevice(screen)
    book = Ledger(tmp_path / "ledger.jsonl")
    task = Task(
        name="Missions",
        steps=[Step(
            action="find_and_tap",
            template="button.png",
            retries=1,
            retry_delay=0,
            timeout=1,
            ledger_surface="daily_missions",
            ledger_target="claim",
        )],
    )
    result = run_task(task, device, ledger=book)
    assert result.status == "completed"
    assert len(device.taps) == 1
    entry = book.latest("daily_missions", "Missions", "claim")
    assert entry is not None
    assert entry.state == "unresolved"
    assert entry.verified is False
    assert entry.evidence["confidence"] >= 0.9

    hit = locate_template(screen, "button.png", templates_dir=tmp_path)
    assert hit is not None
    assert device.taps[0] == hit.center


def _write_template(directory: Path, name: str) -> np.ndarray:
    rng = np.random.default_rng(3)
    pattern = rng.integers(0, 255, (16, 18, 3), dtype=np.uint8)
    cv2.imwrite(str(directory / name), pattern)
    return pattern


def test_step_gap_constant_is_the_historical_pause():
    assert STEP_GAP_S == 0.3
    assert RunResult("completed").status == "completed"
