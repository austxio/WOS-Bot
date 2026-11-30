"""Window and ADB devices.

Window capture is a BitBlt of the game client area. The process is made
per-monitor DPI aware before any rect is read, so those pixels match the
screenshot and the mouse. Input never calls SetForegroundWindow: posted
messages do not need the game in front, and real clicks are refused unless
the user has already focused it.
"""

from __future__ import annotations

import subprocess
import shutil
import sys
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass

import numpy as np
import cv2

from coords import ClientArea
from session import SessionGate
from settings import SETTINGS, input_needs_foreground

ADB_PATH = shutil.which("adb") or r"C:\Users\xalch\AppData\Local\Android\Sdk\platform-tools\adb.exe"
GPG_PORT = 6520
IS_WINDOWS = sys.platform == "win32"

user32 = None
gdi32 = None


class ForegroundRequired(RuntimeError):
    """Real pointer or keyboard input was asked for while the game is not in front."""


def enable_dpi_awareness() -> str:
    """Make client rects and the cursor use physical pixels.

    Must run before the first Win32 window call. Per-monitor v2 is the mode
    that keeps a moved or DPI-scaled window lined up with the screenshot.
    """

    if not IS_WINDOWS:
        return "not-windows"
    import ctypes

    try:
        fn = ctypes.windll.user32.SetProcessDpiAwarenessContext
        fn.restype = ctypes.c_bool
        fn.argtypes = [ctypes.c_void_p]
        if fn(ctypes.c_void_p(-4)):
            return "per-monitor-v2"
    except Exception:
        pass
    try:
        fn = ctypes.windll.shcore.SetProcessDpiAwareness
        fn.restype = ctypes.c_long
        fn.argtypes = [ctypes.c_int]
        if fn(2) == 0:
            return "per-monitor"
    except Exception:
        pass
    try:
        fn = ctypes.windll.user32.SetProcessDPIAware
        fn.restype = ctypes.c_bool
        if fn():
            return "system"
    except Exception:
        pass
    return "unchanged"


DPI_AWARENESS = enable_dpi_awareness()

if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", ctypes.c_uint32),
            ("biWidth", ctypes.c_int32),
            ("biHeight", ctypes.c_int32),
            ("biPlanes", ctypes.c_uint16),
            ("biBitCount", ctypes.c_uint16),
            ("biCompression", ctypes.c_uint32),
            ("biSizeImage", ctypes.c_uint32),
            ("biXPelsPerMeter", ctypes.c_int32),
            ("biYPelsPerMeter", ctypes.c_int32),
            ("biClrUsed", ctypes.c_uint32),
            ("biClrImportant", ctypes.c_uint32),
        ]
else:
    ctypes = None
    wintypes = None
    BITMAPINFOHEADER = None


@dataclass
class DeviceInfo:
    id: str
    name: str
    type: str
    connected: bool = True


class BaseDevice(ABC):
    session: SessionGate | None = None
    last_delivery: str = ""

    def require_session(self, operation: str) -> None:
        if self.session is not None:
            self.session.require(operation)

    def _guard_capture(self) -> None:
        self.require_session("capture")

    def _guard_input(self) -> None:
        self.require_session("input")

    def screencap(self) -> np.ndarray:
        self._guard_capture()
        return self._screencap()

    def screencap_png(self) -> bytes:
        image = self.screencap()
        ok, buf = cv2.imencode(".png", image)
        if not ok:
            raise RuntimeError("failed to encode screenshot")
        return buf.tobytes()

    def capture_frame(self) -> tuple[np.ndarray, ClientArea]:
        self._guard_capture()
        image = self._screencap()
        area = self._client_area()
        height, width = image.shape[:2]
        if area.width != width or area.height != height:
            area = ClientArea(area.origin_x, area.origin_y, width, height)
        return image, area

    def client_area(self) -> ClientArea:
        self._guard_capture()
        return self._client_area()

    def tap(self, x: int, y: int) -> None:
        self._guard_input()
        self._tap(int(x), int(y))

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 300) -> None:
        self._guard_input()
        self._swipe(int(x1), int(y1), int(x2), int(y2), int(duration_ms))

    def press_back(self) -> None:
        self._guard_input()
        self._press_back()

    def type_text(self, text: str) -> None:
        self._guard_input()
        self._type_text(text)

    def input_needs_foreground(self) -> bool:
        return False

    def ensure_active(self) -> None:
        """Raise when sending input to this device would hit the wrong window.

        ADB has no desktop focus. Window devices override this. Posted messages
        do not call it.
        """

        return None

    def _client_area(self) -> ClientArea:
        size = getattr(self, "_last_size", None)
        if size:
            return ClientArea(0, 0, size[0], size[1])
        image = self._screencap()
        height, width = image.shape[:2]
        return ClientArea(0, 0, width, height)

    def _remember(self, image: np.ndarray) -> np.ndarray:
        self._last_size = (int(image.shape[1]), int(image.shape[0]))
        return image

    @abstractmethod
    def _screencap(self) -> np.ndarray:
        ...

    @abstractmethod
    def _tap(self, x: int, y: int) -> None:
        ...

    @abstractmethod
    def _swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int) -> None:
        ...

    @abstractmethod
    def _press_back(self) -> None:
        ...

    @abstractmethod
    def _type_text(self, text: str) -> None:
        ...

    @abstractmethod
    def info(self) -> DeviceInfo:
        ...


class WindowDevice(BaseDevice):
    def __init__(self, title_substring: str | None = None):
        self.title_sub = title_substring or SETTINGS.window_title
        self._hwnd = None

    def input_needs_foreground(self) -> bool:
        return input_needs_foreground(SETTINGS.input_mode)

    def _require_windows(self) -> None:
        if not IS_WINDOWS:
            raise RuntimeError("Window capture and input require Windows")

    def _find_window(self) -> int:
        self._require_windows()
        if self._hwnd and user32.IsWindow(self._hwnd):
            return self._hwnd

        result = []

        @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
        def enum_cb(hwnd, _):
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length == 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            if self.title_sub.lower() in buf.value.lower():
                result.append(hwnd)
            return True

        user32.EnumWindows(enum_cb, 0)
        if not result:
            raise RuntimeError(f"Window not found: '{self.title_sub}'")
        self._hwnd = result[0]
        return self._hwnd

    def _client_rect(self, hwnd) -> ClientArea:
        """Client origin and size in physical pixels.

        DPI awareness is set at import, so GetClientRect and ClientToScreen
        agree with the screenshot and with SendInput. A window move changes
        the origin; a resize changes the size. Both are read on every call.
        """

        rect = wintypes.RECT()
        user32.GetClientRect(hwnd, ctypes.byref(rect))
        point = wintypes.POINT(0, 0)
        user32.ClientToScreen(hwnd, ctypes.byref(point))
        return ClientArea(int(point.x), int(point.y), int(rect.right), int(rect.bottom))

    def _client_area(self) -> ClientArea:
        return self._client_rect(self._find_window())

    def _screencap(self) -> np.ndarray:
        hwnd = self._find_window()
        area = self._client_rect(hwnd)
        if area.width <= 0 or area.height <= 0:
            raise RuntimeError("Game window client area is empty")
        return self._blit(area)

    def _blit(self, area: ClientArea) -> np.ndarray:
        width, height = area.width, area.height
        hdc_screen = user32.GetDC(0)
        hdc_mem = gdi32.CreateCompatibleDC(hdc_screen)
        bitmap = gdi32.CreateCompatibleBitmap(hdc_screen, width, height)
        try:
            gdi32.SelectObject(hdc_mem, bitmap)
            gdi32.BitBlt(hdc_mem, 0, 0, width, height, hdc_screen, area.origin_x, area.origin_y, 0x00CC0020)
            info = BITMAPINFOHEADER()
            info.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            info.biWidth = width
            info.biHeight = -height
            info.biPlanes = 1
            info.biBitCount = 32
            info.biCompression = 0
            buf = ctypes.create_string_buffer(width * height * 4)
            gdi32.GetDIBits(hdc_mem, bitmap, 0, height, buf, ctypes.byref(info), 0)
        finally:
            gdi32.DeleteObject(bitmap)
            gdi32.DeleteDC(hdc_mem)
            user32.ReleaseDC(0, hdc_screen)
        arr = np.frombuffer(buf, dtype=np.uint8).reshape(height, width, 4)
        return self._remember(arr[:, :, :3].copy())

    def ensure_active(self) -> None:
        hwnd = self._find_window()
        if user32.GetForegroundWindow() != hwnd:
            raise ForegroundRequired(
                "Whiteout Survival is not the active window. Focus it, then run the task again."
            )

    def _deliver(self, actions: dict) -> None:
        from wininput import run_input

        self.last_delivery = run_input(SETTINGS.input_mode, actions, self.ensure_active)

    def _clamp(self, area: ClientArea, x: int, y: int) -> tuple[int, int]:
        if area.width <= 0 or area.height <= 0:
            raise RuntimeError("Game window client area is empty")
        return max(0, min(area.width - 1, x)), max(0, min(area.height - 1, y))

    def _tap(self, x: int, y: int) -> None:
        from wininput import post_click, sendinput_click

        hwnd = self._find_window()
        area = self._client_rect(hwnd)
        x, y = self._clamp(area, x, y)
        screen_x, screen_y = area.origin_x + x, area.origin_y + y

        def message():
            post_click(hwnd, x, y)

        def sendinput():
            sendinput_click(screen_x, screen_y, SETTINGS.click_settle_ms)

        def pyautogui():
            self._pyautogui_click(screen_x, screen_y)

        self._deliver({"message": message, "sendinput": sendinput, "pyautogui": pyautogui})

    def _swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int) -> None:
        from wininput import post_swipe, sendinput_swipe

        hwnd = self._find_window()
        area = self._client_rect(hwnd)
        x1, y1 = self._clamp(area, x1, y1)
        x2, y2 = self._clamp(area, x2, y2)
        steps = max(5, duration_ms // 20)

        def message():
            post_swipe(hwnd, x1, y1, x2, y2, steps)

        def sendinput():
            sendinput_swipe(
                area.origin_x + x1,
                area.origin_y + y1,
                area.origin_x + x2,
                area.origin_y + y2,
                duration_ms,
            )

        def pyautogui():
            self._pyautogui_swipe(
                area.origin_x + x1,
                area.origin_y + y1,
                area.origin_x + x2,
                area.origin_y + y2,
                duration_ms,
            )

        self._deliver({"message": message, "sendinput": sendinput, "pyautogui": pyautogui})

    def _press_back(self) -> None:
        from wininput import VK_ESCAPE, post_key, sendinput_vk

        hwnd = self._find_window()

        def message():
            post_key(hwnd, VK_ESCAPE)

        def sendinput():
            sendinput_vk(VK_ESCAPE)

        def pyautogui():
            import pyautogui

            pyautogui.press("escape")

        self._deliver({"message": message, "sendinput": sendinput, "pyautogui": pyautogui})

    def _type_text(self, text: str) -> None:
        from wininput import post_text, sendinput_text

        hwnd = self._find_window()

        def message():
            post_text(hwnd, text)

        def sendinput():
            sendinput_text(text)

        def pyautogui():
            import pyautogui

            if any(ord(ch) > 127 for ch in text):
                raise RuntimeError("pyautogui cannot type non-ASCII text")
            pyautogui.write(text, interval=0.02)

        self._deliver({"message": message, "sendinput": sendinput, "pyautogui": pyautogui})

    def _pyautogui_click(self, screen_x: int, screen_y: int) -> None:
        import pyautogui

        prev_x, prev_y = pyautogui.position()
        try:
            pyautogui.click(screen_x, screen_y)
            time.sleep(0.05)
        finally:
            pyautogui.moveTo(prev_x, prev_y)

    def _pyautogui_swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int) -> None:
        import pyautogui

        prev_x, prev_y = pyautogui.position()
        try:
            pyautogui.moveTo(x1, y1)
            pyautogui.mouseDown()
            steps = max(5, duration_ms // 20)
            for index in range(1, steps + 1):
                frac = index / steps
                ix = int(x1 + (x2 - x1) * frac)
                iy = int(y1 + (y2 - y1) * frac)
                pyautogui.moveTo(ix, iy)
                time.sleep(duration_ms / 1000 / steps)
            pyautogui.mouseUp()
        finally:
            pyautogui.moveTo(prev_x, prev_y)

    def info(self) -> DeviceInfo:
        try:
            self._find_window()
            connected = True
        except RuntimeError:
            connected = False
        return DeviceInfo(
            id="window",
            name=f"Window: {self.title_sub}",
            type="window",
            connected=connected,
        )


class ADBDevice(BaseDevice):
    def __init__(self, serial: str, adb_path: str = ADB_PATH):
        self.serial = serial
        self.adb = adb_path

    def _run(self, args: list[str], raw: bool = False) -> bytes | str:
        cmd = [self.adb, "-s", self.serial] + args
        result = subprocess.run(cmd, capture_output=True, timeout=30)
        if result.returncode != 0 and not raw:
            raise RuntimeError(f"adb error: {result.stderr.decode(errors='replace')}")
        return result.stdout if raw else result.stdout.decode(errors="replace")

    def _screencap(self) -> np.ndarray:
        raw = self._run(["exec-out", "screencap", "-p"], raw=True)
        arr = np.frombuffer(raw, dtype=np.uint8)
        image = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if image is None:
            raise RuntimeError("Failed to decode ADB screenshot")
        return self._remember(image)

    def _tap(self, x: int, y: int) -> None:
        self.last_delivery = "adb"
        self._run(["shell", "input", "tap", str(x), str(y)])

    def _swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int) -> None:
        self.last_delivery = "adb"
        self._run(["shell", "input", "swipe", str(x1), str(y1), str(x2), str(y2), str(duration_ms)])

    def _press_back(self) -> None:
        self.last_delivery = "adb"
        self._run(["shell", "input", "keyevent", "KEYCODE_BACK"])

    def _type_text(self, text: str) -> None:
        self.last_delivery = "adb"
        self._run(["shell", "input", "text", _adb_text(text)])

    def info(self) -> DeviceInfo:
        return DeviceInfo(id=self.serial, name=f"ADB: {self.serial}", type="adb", connected=True)


def _adb_text(text: str) -> str:
    """Escape a string for `adb shell input text`. Unicode is not reliable there."""

    out = []
    for ch in text:
        if ch == " ":
            out.append("%s")
        elif ch == "%":
            out.append("%%")
        elif ch.isascii() and ch not in "\"'\\()<>|&;$*!?#":
            out.append(ch)
        else:
            raise RuntimeError(
                "ADB input text cannot send this character reliably. Use the game window for unicode."
            )
    return "".join(out)


class DeviceManager:
    def __init__(self, adb_path: str = ADB_PATH):
        self.adb_path = adb_path
        self.session = SessionGate()
        self._current: BaseDevice | None = None

    def _bind(self, device: BaseDevice) -> BaseDevice:
        device.session = self.session
        return device

    def list_devices(self) -> list[DeviceInfo]:
        devices = []
        if IS_WINDOWS:
            window = WindowDevice()
            try:
                window._find_window()
                devices.append(window.info())
            except RuntimeError:
                pass

        try:
            result = subprocess.run([self.adb_path, "devices", "-l"], capture_output=True, timeout=10)
            for line in result.stdout.decode(errors="replace").strip().splitlines()[1:]:
                parts = line.split()
                if len(parts) >= 2 and parts[1] == "device":
                    serial = parts[0]
                    model = ""
                    for part in parts[2:]:
                        if part.startswith("model:"):
                            model = part.split(":", 1)[1]
                    devices.append(DeviceInfo(id=serial, name=model or serial, type="adb"))
        except Exception:
            pass
        return devices

    def get_device(self, device_id: str) -> BaseDevice:
        if device_id == "window":
            return self._bind(WindowDevice())
        return self._bind(ADBDevice(device_id, self.adb_path))

    def get_current(self) -> BaseDevice | None:
        if self._current:
            return self._current
        devices = self.list_devices()
        if devices:
            self._current = self.get_device(devices[0].id)
        return self._current

    def set_current(self, device_id: str) -> None:
        self._current = self.get_device(device_id)

    def attach(self, device: BaseDevice) -> None:
        """Use a specific device instance. Tests use this to install a fake."""

        self._current = self._bind(device)

    def connect_adb(self, host: str = "localhost", port: int = GPG_PORT) -> str:
        result = subprocess.run(
            [self.adb_path, "connect", f"{host}:{port}"],
            capture_output=True,
            timeout=10,
        )
        return result.stdout.decode(errors="replace").strip()
