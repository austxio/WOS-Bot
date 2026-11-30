import pytest

from device import ForegroundRequired
from wininput import InputDeliveryError, _lparam, make_lparam, run_input


def _boom(message):
    def action():
        raise InputDeliveryError(message)

    return action


def test_lparam_sign_extends_negative_client_coordinates():
    assert _lparam(make_lparam(-1, 5)) == (5 << 16) | 0xFFFF
    packed = make_lparam(10, -1)
    assert packed & 0xFFFFFFFF == 0xFFFF000A
    assert _lparam(packed) < 0


def test_message_mode_does_not_ask_for_foreground():
    calls = []

    def ensure():
        calls.append("foreground")
        raise ForegroundRequired("not active")

    used = run_input("message", {"message": lambda: calls.append("message")}, ensure)
    assert used == "message"
    assert calls == ["message"]


def test_sendinput_refuses_without_foreground_and_does_not_click():
    clicked = []

    def ensure():
        raise ForegroundRequired(
            "Whiteout Survival is not the active window. Focus it, then run the task again."
        )

    with pytest.raises(InputDeliveryError) as raised:
        run_input(
            "sendinput",
            {"sendinput": lambda: clicked.append("send"), "pyautogui": lambda: clicked.append("py")},
            ensure,
        )
    assert clicked == []
    assert "not the active window" in str(raised.value)


def test_message_failure_falls_back_to_sendinput_only_when_foreground_is_ok():
    calls = []

    def ensure():
        calls.append("foreground")

    used = run_input(
        "message",
        {
            "message": _boom("PostMessage failed"),
            "sendinput": lambda: calls.append("send"),
            "pyautogui": lambda: calls.append("py"),
        },
        ensure,
    )
    assert used == "sendinput"
    assert calls == ["foreground", "send"]


def test_sendinput_failure_falls_back_to_pyautogui():
    calls = []

    used = run_input(
        "sendinput",
        {"sendinput": _boom("SendInput move failed"), "pyautogui": lambda: calls.append("py")},
        lambda: calls.append("foreground"),
    )
    assert used == "pyautogui"
    assert calls == ["foreground", "foreground", "py"]
