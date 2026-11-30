from datetime import datetime, timezone
from zoneinfo import ZoneInfoNotFoundError

import pytest

from ledger import Ledger, LedgerError, reset_day_key, resolve_tz
from session import REQUIRED_CONFIRMATIONS, SessionClosed, SessionGate


def test_session_stays_closed_until_every_confirmation():
    gate = SessionGate()
    with pytest.raises(SessionClosed):
        gate.require("capture")
    partial = {key: True for key, _label in REQUIRED_CONFIRMATIONS}
    partial["user_started"] = False
    with pytest.raises(SessionClosed):
        gate.start(partial)
    assert gate.active is False
    gate.start({key: True for key, _label in REQUIRED_CONFIRMATIONS}, note="desk")
    gate.require("input")
    assert gate.status()["note"] == "desk"
    gate.stop()
    with pytest.raises(SessionClosed):
        gate.require("capture")


def test_utc_does_not_crash_when_the_zone_database_is_missing(monkeypatch, tmp_path):
    def missing(key):
        raise ZoneInfoNotFoundError(str(key))

    monkeypatch.setattr("ledger.ZoneInfo", missing)
    assert resolve_tz("UTC") is timezone.utc
    assert resolve_tz("utc") is timezone.utc
    assert resolve_tz("Asia/Bangkok") is timezone.utc
    book = Ledger(tmp_path / "ledger.jsonl", tz_name="UTC", reset_hour=0)
    assert book.clock()["reset_tz"] == "UTC"
    assert book.reset_day(datetime(2026, 11, 30, 1, 0, tzinfo=timezone.utc)) == "2026-11-30"


def test_reset_day_boundary():
    utc = resolve_tz("UTC")
    assert reset_day_key(datetime(2026, 11, 30, 0, 0, tzinfo=timezone.utc), utc, 0) == "2026-11-30"
    assert reset_day_key(datetime(2026, 11, 29, 23, 59, tzinfo=timezone.utc), utc, 0) == "2026-11-29"
    early = datetime(2026, 11, 30, 9, 30, tzinfo=timezone.utc)
    assert reset_day_key(early, utc, 10) == "2026-11-29"
    assert reset_day_key(datetime(2026, 11, 30, 10, 0, tzinfo=timezone.utc), utc, 10) == "2026-11-30"


def test_verified_claim_is_skipped_and_unresolved_needs_confirmation(tmp_path):
    book = Ledger(tmp_path / "ledger.jsonl", tz_name="UTC", reset_hour=10)
    now = datetime(2026, 11, 30, 11, 0, tzinfo=timezone.utc)
    assert book.decide("daily_missions", "daily", "claim_all")["decision"] == "act"

    book.record(
        surface="daily_missions",
        workflow="daily",
        target="claim_all",
        action="tap",
        state="unresolved",
        verified=False,
        now=now,
    )
    held = book.decide("daily_missions", "daily", "claim_all", reset_day="2026-11-30")
    assert held["decision"] == "confirm"
    allowed = book.decide(
        "daily_missions", "daily", "claim_all", confirm_available=True, reset_day="2026-11-30",
    )
    assert allowed["decision"] == "act"

    book.record(
        surface="daily_missions",
        workflow="daily",
        target="claim_all",
        action="tap",
        state="claimed",
        verified=True,
        evidence={"confidence": 0.97},
        now=now,
    )
    skipped = book.decide(
        "daily_missions", "daily", "claim_all", confirm_available=True, reset_day="2026-11-30",
    )
    assert skipped["decision"] == "skip"

    previous = book.decide(
        "daily_missions", "daily", "claim_all", reset_day="2026-11-29",
    )
    assert previous["decision"] == "act"


def test_claimed_without_verification_is_rejected(tmp_path):
    book = Ledger(tmp_path / "ledger.jsonl")
    with pytest.raises(LedgerError):
        book.record(
            surface="mail",
            workflow="mail",
            target="claim",
            action="tap",
            state="claimed",
            verified=False,
        )
