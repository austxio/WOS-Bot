"""Persistent per-reset-day action ledger.

A verified claim for the current reset day is never repeated. An unresolved
attempt is not clicked again unless the caller has confirmed the control is
still on screen. Records are appended to a JSONL file so a crash keeps the
history that was already written.
"""

from __future__ import annotations

import json
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone, tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

LEDGER_STATES = ("claimed", "skipped", "unavailable", "failed", "unresolved")


class LedgerError(ValueError):
    """A ledger record or query was rejected."""


@dataclass
class LedgerEntry:
    id: str
    reset_day: str
    surface: str
    workflow: str
    target: str
    action: str
    state: str
    verified: bool
    at: str
    evidence: dict = field(default_factory=dict)
    detail: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def resolve_tz(name: str) -> tzinfo:
    """Return a tzinfo for `name`.

    Windows ships no system zone database, so ZoneInfo("UTC") raises
    ZoneInfoNotFoundError until the tzdata package is installed. UTC always
    falls back to datetime.timezone.utc, which does not need that database.
    """

    cleaned = (name or "UTC").strip() or "UTC"
    if cleaned.upper() == "UTC":
        return _utc()
    try:
        return ZoneInfo(cleaned)
    except ZoneInfoNotFoundError:
        return _utc()


def _utc() -> tzinfo:
    try:
        return ZoneInfo("UTC")
    except ZoneInfoNotFoundError:
        return timezone.utc


def reset_day_key(now: datetime, tz: tzinfo, reset_hour: int) -> str:
    """Calendar date of the reset day that contains `now`.

    Hours before `reset_hour` still belong to the previous reset day.
    """

    local = now.astimezone(tz)
    if local.hour < reset_hour:
        local = local - timedelta(days=1)
    return local.date().isoformat()


def next_reset_at(now: datetime, tz: tzinfo, reset_hour: int) -> datetime:
    local = now.astimezone(tz)
    candidate = local.replace(hour=reset_hour, minute=0, second=0, microsecond=0)
    if local >= candidate:
        candidate = candidate + timedelta(days=1)
    return candidate


class Ledger:
    def __init__(self, path: Path, tz_name: str = "UTC", reset_hour: int = 0):
        self.path = Path(path)
        self.tz = resolve_tz(tz_name)
        self.tz_name = getattr(self.tz, "key", None) or "UTC"
        self.reset_hour = min(23, max(0, int(reset_hour)))
        self._lock = threading.Lock()

    def reset_day(self, now: datetime | None = None) -> str:
        return reset_day_key(now or datetime.now(timezone.utc), self.tz, self.reset_hour)

    def clock(self, now: datetime | None = None) -> dict:
        current = now or datetime.now(timezone.utc)
        nxt = next_reset_at(current, self.tz, self.reset_hour)
        return {
            "reset_day": self.reset_day(current),
            "reset_tz": self.tz_name,
            "reset_hour": self.reset_hour,
            "now": current.astimezone(timezone.utc).isoformat(),
            "next_reset_at": nxt.astimezone(timezone.utc).isoformat(),
        }

    def record(
        self,
        *,
        surface: str,
        workflow: str,
        target: str,
        action: str,
        state: str,
        verified: bool = False,
        evidence: dict | None = None,
        detail: str = "",
        now: datetime | None = None,
    ) -> LedgerEntry:
        surface = _required(surface, "surface")
        workflow = _required(workflow, "workflow")
        target = _required(target, "target")
        action = _required(action, "action")
        if state not in LEDGER_STATES:
            allowed = ", ".join(LEDGER_STATES)
            raise LedgerError(f"state must be one of: {allowed}")
        if state == "claimed" and not verified:
            raise LedgerError("a claimed entry must be verified")
        moment = now or datetime.now(timezone.utc)
        entry = LedgerEntry(
            id=uuid.uuid4().hex,
            reset_day=self.reset_day(moment),
            surface=surface,
            workflow=workflow,
            target=target,
            action=action,
            state=state,
            verified=bool(verified),
            at=moment.astimezone(timezone.utc).isoformat(),
            evidence=dict(evidence or {}),
            detail=detail or "",
        )
        line = json.dumps(entry.to_dict(), ensure_ascii=False)
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
                handle.flush()
        return entry

    def entries(self, reset_day: str | None = None) -> list[LedgerEntry]:
        day = reset_day or self.reset_day()
        return [entry for entry in self._read() if entry.reset_day == day]

    def latest(self, surface: str, workflow: str, target: str, reset_day: str | None = None) -> LedgerEntry | None:
        found = [
            entry
            for entry in self.entries(reset_day)
            if entry.surface == surface and entry.workflow == workflow and entry.target == target
        ]
        return found[-1] if found else None

    def decide(
        self,
        surface: str,
        workflow: str,
        target: str,
        *,
        confirm_available: bool = False,
        reset_day: str | None = None,
    ) -> dict:
        """Say whether a workflow may act on this target today.

        `skip` — a verified claim already exists. Do not click.
        `confirm` — the last attempt is unresolved. Click only after the UI
        shows the control is still available (`confirm_available=True`).
        `act` — nothing verified blocks a new attempt. The caller still has
        to look at the screen; this is not permission to click blindly.
        """

        entry = self.latest(surface, workflow, target, reset_day)
        if entry is None:
            decision = {
                "decision": "act",
                "reason": "no ledger entry for this target on the current reset day",
            }
        elif entry.state == "claimed" and entry.verified:
            decision = {
                "decision": "skip",
                "reason": "already verified as claimed for this reset day",
            }
        elif entry.state == "unresolved" and not confirm_available:
            decision = {
                "decision": "confirm",
                "reason": "last attempt is unresolved; retry only after the UI shows it is still available",
            }
        elif entry.state == "unresolved" and confirm_available:
            decision = {
                "decision": "act",
                "reason": "unresolved, and the UI was confirmed still available",
            }
        else:
            decision = {
                "decision": "act",
                "reason": f"latest state is {entry.state}; look at the UI before acting again",
            }
        decision["reset_day"] = reset_day or self.reset_day()
        decision["entry"] = entry.to_dict() if entry else None
        return decision

    def _read(self) -> list[LedgerEntry]:
        if not self.path.exists():
            return []
        entries: list[LedgerEntry] = []
        with self._lock:
            text = self.path.read_text(encoding="utf-8")
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                raw = json.loads(line)
                entries.append(
                    LedgerEntry(
                        id=str(raw["id"]),
                        reset_day=str(raw["reset_day"]),
                        surface=str(raw["surface"]),
                        workflow=str(raw["workflow"]),
                        target=str(raw["target"]),
                        action=str(raw["action"]),
                        state=str(raw["state"]),
                        verified=bool(raw.get("verified", False)),
                        at=str(raw.get("at", "")),
                        evidence=dict(raw.get("evidence") or {}),
                        detail=str(raw.get("detail") or ""),
                    )
                )
            except (json.JSONDecodeError, KeyError, TypeError):
                continue
        return entries


def _required(value: str, name: str) -> str:
    text = (value or "").strip()
    if not text:
        raise LedgerError(f"{name} is required")
    return text
