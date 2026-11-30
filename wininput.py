"""Win32 click and key delivery, plus the pure message plans tests can run.

`message` posts mouse and key messages to the game window (and the child
under the point). It does not move the cursor and does not require foreground.

`sendinput` is a real pointer event. The cursor is moved and then put back.
It is only used when the game window is already the foreground window, because
a real click lands on whatever is actually in front. This path never calls
SetForegroundWindow.

`pyautogui` is the previous behavior, also without stealing focus. It is the
fallback when SendInput itself fails.

Google Play Games runs the game inside crosvm. That guest reads the host
pointer; it is not known to honor posted Win32 mouse messages. Message mode
is implemented so it can be tried on the real PC. It was not verified here,
and it should be assumed not to reach the game until that PC shows a tap.
"""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass

from coords import absolute_mouse_coords

IS_WINDOWS = sys.platform == "win32"

WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_CHAR = 0x0102
MK_LBUTTON = 0x0001
VK_ESCAPE = 0x1B

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

FALLBACK_ORDER = {
    "message": ("message", "sendinput", "pyautogui"),
    "sendinput": ("sendinput", "pyautogui"),
    "pyautogui": ("pyautogui",),
}


class InputDeliveryError(RuntimeError):
    """Every input method in the fallback chain failed."""


@dataclass(frozen=True)
class WinMessage:
    msg: int
    wparam: int
    lparam: int


def make_lparam(x: int, y: int) -> int:
    """Pack client coordinates the way WM_LBUTTON* expects them."""

    return ((int(y) & 0xFFFF) << 16) | (int(x) & 0xFFFF)


def plan_click(x: int, y: int) -> list[WinMessage]:
    lp = make_lparam(x, y)
    return [
        WinMessage(WM_MOUSEMOVE, 0, lp),
        WinMessage(WM_LBUTTONDOWN, MK_LBUTTON, lp),
        WinMessage(WM_LBUTTONUP, 0, lp),
    ]


def plan_swipe(x1: int, y1: int, x2: int, y2: int, steps: int) -> list[WinMessage]:
    steps = max(1, int(steps))
    messages: list[WinMessage] = []

    def at(index: int) -> tuple[int, int]:
        frac = index / steps
        return int(round(x1 + (x2 - x1) * frac)), int(round(y1 + (y2 - y1) * frac))

    x, y = at(0)
    messages.append(WinMessage(WM_MOUSEMOVE, 0, make_lparam(x, y)))
    messages.append(WinMessage(WM_LBUTTONDOWN, MK_LBUTTON, make_lparam(x, y)))
    for index in range(1, steps + 1):
        x, y = at(index)
        messages.append(WinMessage(WM_MOUSEMOVE, MK_LBUTTON, make_lparam(x, y)))
    messages.append(WinMessage(WM_LBUTTONUP, 0, make_lparam(x, y)))
    return messages


def plan_key(vk: int) -> list[WinMessage]:
    return [
        WinMessage(WM_KEYDOWN, vk, 0x00000001),
        WinMessage(WM_KEYUP, vk, 0xC0000001),
    ]


def plan_text(text: str) -> list[WinMessage]:
    return [WinMessage(WM_CHAR, ord(ch), 0) for ch in text]


def run_input(mode: str, actions: dict, ensure_foreground) -> str:
    """Run the first input method that succeeds.

    `ensure_foreground` is called only for methods that inject real input.
    A successful message post never calls it and never falls through.
    """

    order = FALLBACK_ORDER.get(mode)
    if order is None:
        raise InputDeliveryError(f"unknown input mode: {mode}")
    errors: list[str] = []
    for name in order:
        try:
            if name != "message":
                ensure_foreground()
            actions[name]()
            return name
        except Exception as exc:
            errors.append(f"{name}: {exc}")
    raise InputDeliveryError("input failed — " + "; ".join(errors))


def _lparam(value: int) -> int:
    """Sign-extend a packed 32-bit lParam into a pointer-sized LPARAM."""

    import ctypes

    return ctypes.c_ssize_t(ctypes.c_int32(value & 0xFFFFFFFF).value).value


def post_messages(hwnd: int, messages: list[WinMessage]) -> None:
    if not IS_WINDOWS:
        raise InputDeliveryError("posted input requires Windows")
    import ctypes

    user32 = _user32()
    user32.PostMessageW.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint,
        ctypes.c_size_t,
        ctypes.c_ssize_t,
    ]
    user32.PostMessageW.restype = ctypes.c_bool
    for message in messages:
        if not user32.PostMessageW(hwnd, message.msg, message.wparam, _lparam(message.lparam)):
            raise InputDeliveryError(f"PostMessage failed for message {message.msg:#x}")


def resolve_child(parent_hwnd: int, client_x: int, client_y: int) -> tuple[int, int, int]:
    """Deepest child under a parent-client point, and that child's local point."""

    if not IS_WINDOWS:
        raise InputDeliveryError("child-window lookup requires Windows")
    user32 = _user32()
    target = parent_hwnd
    local_x, local_y = int(client_x), int(client_y)
    for _ in range(8):
        point = _POINT(local_x, local_y)
        child = user32.RealChildWindowFromPoint(target, point)
        if not child or child == target:
            break
        screen = _POINT(local_x, local_y)
        user32.ClientToScreen(target, _byref(screen))
        user32.ScreenToClient(child, _byref(screen))
        target = child
        local_x, local_y = int(screen.x), int(screen.y)
    return target, local_x, local_y


def post_click(parent_hwnd: int, client_x: int, client_y: int) -> None:
    target, x, y = resolve_child(parent_hwnd, client_x, client_y)
    post_messages(target, plan_click(x, y))


def post_swipe(parent_hwnd: int, x1: int, y1: int, x2: int, y2: int, steps: int) -> None:
    target, lx1, ly1 = resolve_child(parent_hwnd, x1, y1)
    lx2, ly2 = _parent_to_target(parent_hwnd, target, x2, y2)
    post_messages(target, plan_swipe(lx1, ly1, lx2, ly2, steps))


def post_key(hwnd: int, vk: int) -> None:
    post_messages(hwnd, plan_key(vk))


def post_text(hwnd: int, text: str) -> None:
    post_messages(hwnd, plan_text(text))


def sendinput_click(screen_x: int, screen_y: int, settle_ms: int) -> None:
    """Click a screen pixel and put the cursor back. Does not change focus."""

    saved = _cursor_pos()
    try:
        _move_abs(screen_x, screen_y)
        _mouse_button(MOUSEEVENTF_LEFTDOWN)
        time.sleep(0.02)
        _mouse_button(MOUSEEVENTF_LEFTUP)
        if settle_ms > 0:
            time.sleep(settle_ms / 1000)
    finally:
        _move_abs(saved[0], saved[1])


def sendinput_swipe(x1: int, y1: int, x2: int, y2: int, duration_ms: int) -> None:
    saved = _cursor_pos()
    steps = max(5, int(duration_ms) // 20)
    pause = max(0.0, duration_ms / 1000 / steps)
    try:
        _move_abs(x1, y1)
        _mouse_button(MOUSEEVENTF_LEFTDOWN)
        for index in range(1, steps + 1):
            frac = index / steps
            ix = int(round(x1 + (x2 - x1) * frac))
            iy = int(round(y1 + (y2 - y1) * frac))
            _move_abs(ix, iy)
            if pause:
                time.sleep(pause)
        _mouse_button(MOUSEEVENTF_LEFTUP)
    finally:
        _move_abs(saved[0], saved[1])


def sendinput_text(text: str) -> None:
    for ch in text:
        _key_unicode(ord(ch), up=False)
        _key_unicode(ord(ch), up=True)


def sendinput_vk(vk: int) -> None:
    _key_vk(vk, up=False)
    _key_vk(vk, up=True)


def _parent_to_target(parent_hwnd: int, target_hwnd: int, x: int, y: int) -> tuple[int, int]:
    if parent_hwnd == target_hwnd:
        return int(x), int(y)
    user32 = _user32()
    point = _POINT(int(x), int(y))
    user32.ClientToScreen(parent_hwnd, _byref(point))
    user32.ScreenToClient(target_hwnd, _byref(point))
    return int(point.x), int(point.y)


def _user32():
    import ctypes

    return ctypes.windll.user32


def _byref(value):
    import ctypes

    return ctypes.byref(value)


def _POINT(x: int, y: int):
    import ctypes
    from ctypes import wintypes

    return wintypes.POINT(int(x), int(y)) if hasattr(wintypes, "POINT") else _point_type()(int(x), int(y))


def _point_type():
    import ctypes

    class POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    return POINT


def _cursor_pos() -> tuple[int, int]:
    import ctypes
    from ctypes import wintypes

    point = wintypes.POINT()
    if not _user32().GetCursorPos(ctypes.byref(point)):
        raise InputDeliveryError("GetCursorPos failed")
    return int(point.x), int(point.y)


def _virtual_screen() -> tuple[int, int, int, int]:
    user32 = _user32()
    return (
        int(user32.GetSystemMetrics(76)),
        int(user32.GetSystemMetrics(77)),
        int(user32.GetSystemMetrics(78)),
        int(user32.GetSystemMetrics(79)),
    )


def _move_abs(x: int, y: int) -> None:
    left, top, width, height = _virtual_screen()
    ax, ay = absolute_mouse_coords(x, y, left, top, width, height)
    flags = MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK
    if _send_mouse(ax, ay, flags) != 1:
        raise InputDeliveryError("SendInput move failed")


def _mouse_button(flag: int) -> None:
    if _send_mouse(0, 0, flag) != 1:
        raise InputDeliveryError("SendInput button failed")


def _send_mouse(dx: int, dy: int, flags: int) -> int:
    import ctypes

    extra = ctypes.c_ulong(0)
    event = _INPUT(
        type=0,
        ii=_INPUTUNION(mi=_MOUSEINPUT(int(dx), int(dy), 0, int(flags), 0, ctypes.pointer(extra))),
    )
    return int(_user32().SendInput(1, ctypes.byref(event), ctypes.sizeof(event)))


def _key_unicode(code: int, up: bool) -> None:
    flags = KEYEVENTF_UNICODE | (KEYEVENTF_KEYUP if up else 0)
    _send_key(0, code, flags)


def _key_vk(vk: int, up: bool) -> None:
    flags = KEYEVENTF_KEYUP if up else 0
    _send_key(vk, 0, flags)


def _send_key(vk: int, scan: int, flags: int) -> None:
    import ctypes

    extra = ctypes.c_ulong(0)
    event = _INPUT(
        type=1,
        ii=_INPUTUNION(ki=_KEYBDINPUT(int(vk), int(scan), int(flags), 0, ctypes.pointer(extra))),
    )
    sent = _user32().SendInput(1, ctypes.byref(event), ctypes.sizeof(event))
    if sent != 1:
        raise InputDeliveryError("SendInput key failed")


_CTYPES = {}


def _structures():
    """Build the SendInput structs once so the union and the instances match."""

    if _CTYPES:
        return _CTYPES
    import ctypes

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", ctypes.c_long),
            ("dy", ctypes.c_long),
            ("mouseData", ctypes.c_ulong),
            ("dwFlags", ctypes.c_ulong),
            ("time", ctypes.c_ulong),
            ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
        ]

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", ctypes.c_ushort),
            ("wScan", ctypes.c_ushort),
            ("dwFlags", ctypes.c_ulong),
            ("time", ctypes.c_ulong),
            ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
        ]

    class INPUTUNION(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", ctypes.c_ulong), ("ii", INPUTUNION)]

    _CTYPES.update(mouse=MOUSEINPUT, key=KEYBDINPUT, union=INPUTUNION, input=INPUT)
    return _CTYPES


def _MOUSEINPUT(dx, dy, mouse_data, flags, time_stamp, extra):
    return _structures()["mouse"](dx, dy, mouse_data, flags, time_stamp, extra)


def _KEYBDINPUT(vk, scan, flags, time_stamp, extra):
    return _structures()["key"](vk, scan, flags, time_stamp, extra)


def _INPUTUNION(**kwargs):
    return _structures()["union"](**kwargs)


def _INPUT(type, ii):
    return _structures()["input"](type, ii)
