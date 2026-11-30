# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

WOS Bot is a visual automation bot for Whiteout Survival (mobile game). It provides a drag-and-drop task builder GUI backed by OpenCV template matching and Windows/ADB device control. No database — all state is file-based (YAML tasks, PNG templates).

## Commands

```bash
# Install (Python 3.13 on the Windows PC that runs the game)
pip install -r requirements.txt

# Run
python app.py                       # FastAPI on http://127.0.0.1:8000
uvicorn app:app --reload --port 8000

# Tests (no game required)
pytest
```

`pyautogui` is in `requirements.txt`. It is the click fallback. The default input mode is SendInput and does not import pyautogui unless that fallback runs.

## Architecture

**app.py** — FastAPI server. Creates `screenshots/`, `templates/`, `tasks/`, `static/`, and `data/` before mounting static files (a missing `screenshots/` used to crash import). Renders Jinja2 views, exposes the GUI routes and the `/agent` router. Task execution spawns a daemon thread; logs broadcast to WebSocket clients via `asyncio.run_coroutine_threadsafe()`. Only one task runs at a time (`running_task` global + `stop_event` threading.Event). The stop flag is polled during waits.

**agent_api.py** — JSON API an external agent loops on: screenshot, tap, swipe, back, type, find, session, settings, ledger. Coordinates are client pixels or normalized 0..1.

**session.py** — Preflight gate. Capture and input raise `SessionClosed` until the user confirms the game is ready and starts a session. The gate does not focus the game.

**ledger.py** — Append-only `data/ledger.jsonl` keyed by reset day (`WOS_RESET_TZ` / `WOS_RESET_HOUR`). A verified `claimed` row is skipped. An `unresolved` row is not clicked again unless the UI still shows the target.

**engine.py** — Task execution. `validate_task()` checks template files before any input. `run_task()` then requires an open session and, only when the input mode uses the real pointer or keyboard, requires the game window to already be foreground. `find_and_tap` retries with a timeout. Steps may set `ledger_surface` / `ledger_workflow` / `ledger_target`.

**device.py** — `BaseDevice` with `screencap()`, `tap()`, `swipe()`, `press_back()`, `type_text()`, `client_area()`. The process is made per-monitor DPI aware at import.
- `WindowDevice`: Win32 client capture. Input modes are `message` (PostMessage, no cursor move, no foreground check), `sendinput` (cursor save/restore, foreground required, never calls `SetForegroundWindow`), and `pyautogui` (fallback). `ensure_active()` is the foreground refusal.
- `ADBDevice`: `adb exec-out screencap -p` and `adb shell input`.
- `DeviceManager`: enumeration, current device, and the shared `SessionGate`.

**wininput.py** / **coords.py** — message plans, SendInput, and client/screen mapping. Pure functions are what the unit tests call. crosvm is not assumed to honor posted messages.

**vision.py** — `cv2.matchTemplate(TM_CCOEFF_NORMED)`. Scale 1.0 returns immediately when it is confident; otherwise a scale search covers a resized window. `ignore_badge` keeps the bottom-left 65% so a top-right badge is outside the crop. Templates are LRU-cached (64, invalidated by mtime).

**settings.py** — `WOS_INPUT_MODE`, `WOS_CLICK_SETTLE_MS`, `WOS_WINDOW_TITLE`, `WOS_RESET_TZ`, `WOS_RESET_HOUR`.

**adb.py** — Legacy ADB wrapper (mostly superseded by `device.py`).

## Key Directories

- `tasks/` — User-created YAML task definitions
- `templates/` — PNG images used for template matching
- `screenshots/` — Debug screenshots saved by tasks (created on startup, gitignored)
- `data/` — Reset-day action ledger (gitignored)
- `views/` — Jinja2 HTML templates (dashboard, task editor, template manager, ledger)
- `static/` — CSS
- `docs/plan/` — Autonomous operator plan and the future native GUI plan. Do not build the PySide6 GUI unless asked.
- `tests/` — Unit tests. No game or display required.

## Adding a New Step Action

1. Add parameters (if any) to the `Step` dataclass in `engine.py`
2. Add an `elif step.action == "new_action":` branch in `_run_steps()` (engine.py)
3. Update `task_editor.html` if the action needs UI support

## Adding a New Device Type

1. Subclass `BaseDevice` in `device.py`
2. Add discovery logic to `DeviceManager.list_devices()`

## Task YAML Structure

```yaml
name: Display Name
description: What this task does
icon: gift
steps:
  - action: find_and_tap
    template: button.png
    confidence: 0.8
    retries: 3
    optional: true
    ignore_badge: false
  - action: if_found
    template: popup.png
    then:
      - action: find_and_tap
        template: close.png
    else:
      - action: tap_back
  - action: loop
    max_loops: 5
    then:
      - action: find_and_tap
        template: claim.png
  - action: run_task
    task_file: subtask.yaml
```

## Frontend

Jinja2 server-side rendering. HTMX 2.0.4 loaded but minimal use. Real-time log streaming via WebSocket at `/ws/logs` (JSON messages: `{time, level, msg}`). Vanilla JS for task control and form submission.
