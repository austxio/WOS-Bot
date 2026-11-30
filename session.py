"""Session preflight gate.

Capture and input stay off until the user confirms the game is ready and
explicitly starts a session. This module never focuses or touches the game.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

# The three confirmations in docs/plan/autonomous-operator.md.
REQUIRED_CONFIRMATIONS: tuple[tuple[str, str], ...] = (
    ("game_ready", "Whiteout Survival is open and ready."),
    ("account_ready", "The intended account, skin, and screen layout are active."),
    ("user_started", "Other work is finished and this session is explicitly started."),
)


class SessionClosed(RuntimeError):
    """Raised when capture or input is attempted with no active session."""


@dataclass
class SessionGate:
    active: bool = False
    started_at: datetime | None = None
    stopped_at: datetime | None = None
    note: str = ""
    confirmations: dict[str, bool] = field(default_factory=dict)

    def start(self, confirmations: dict, note: str = "") -> None:
        missing = [key for key, _label in REQUIRED_CONFIRMATIONS if not confirmations.get(key)]
        if missing:
            raise SessionClosed(
                "Session not started. Confirm every preflight check first: " + ", ".join(missing) + "."
            )
        self.active = True
        self.started_at = datetime.now(timezone.utc)
        self.stopped_at = None
        self.note = (note or "").strip()
        self.confirmations = {key: True for key, _label in REQUIRED_CONFIRMATIONS}

    def stop(self) -> None:
        if self.active:
            self.stopped_at = datetime.now(timezone.utc)
        self.active = False

    def require(self, operation: str) -> None:
        if not self.active:
            raise SessionClosed(
                f"{operation} is blocked until a session is started. "
                "Confirm the game is ready, then start a session."
            )

    def status(self) -> dict:
        return {
            "active": self.active,
            "started_at": _iso(self.started_at),
            "stopped_at": _iso(self.stopped_at),
            "note": self.note,
            "confirmations": [
                {
                    "id": key,
                    "label": label,
                    "confirmed": bool(self.confirmations.get(key)),
                }
                for key, label in REQUIRED_CONFIRMATIONS
            ],
        }


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(timezone.utc).isoformat()
