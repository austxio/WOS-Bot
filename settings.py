"""Process-wide settings read from the environment.

The input mode can be changed at runtime from the agent API. Other values are
fixed for the life of the process.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

INPUT_MODES = ("message", "sendinput", "pyautogui")


def input_needs_foreground(mode: str) -> bool:
    """Real pointer and keyboard input hits whichever window is in front.

    Posted window messages do not. They are the only mode that may run while
    Whiteout Survival is in the background, and they never move the cursor.
    """

    return mode != "message"


@dataclass
class Settings:
    input_mode: str = "sendinput"
    click_settle_ms: int = 40
    window_title: str = "Whiteout Survival"
    reset_hour: int = 0
    reset_tz: str = "UTC"

    @classmethod
    def from_env(cls) -> "Settings":
        mode = os.environ.get("WOS_INPUT_MODE", "sendinput").strip().lower()
        if mode not in INPUT_MODES:
            mode = "sendinput"
        try:
            settle = int(os.environ.get("WOS_CLICK_SETTLE_MS", "40"))
        except ValueError:
            settle = 40
        try:
            hour = int(os.environ.get("WOS_RESET_HOUR", "0"))
        except ValueError:
            hour = 0
        hour = min(23, max(0, hour))
        title = os.environ.get("WOS_WINDOW_TITLE", "Whiteout Survival").strip() or "Whiteout Survival"
        tz = os.environ.get("WOS_RESET_TZ", "UTC").strip() or "UTC"
        return cls(
            input_mode=mode,
            click_settle_ms=max(0, min(settle, 2000)),
            window_title=title,
            reset_hour=hour,
            reset_tz=tz,
        )

    def set_input_mode(self, mode: str) -> None:
        cleaned = mode.strip().lower()
        if cleaned not in INPUT_MODES:
            allowed = ", ".join(INPUT_MODES)
            raise ValueError(f"input_mode must be one of: {allowed}")
        self.input_mode = cleaned

    def as_dict(self) -> dict:
        return {
            "input_mode": self.input_mode,
            "input_needs_foreground": input_needs_foreground(self.input_mode),
            "click_settle_ms": self.click_settle_ms,
            "window_title": self.window_title,
            "reset_hour": self.reset_hour,
            "reset_tz": self.reset_tz,
            "modes": list(INPUT_MODES),
        }


SETTINGS = Settings.from_env()
