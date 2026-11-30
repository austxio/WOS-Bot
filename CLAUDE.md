# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

WOS Bot is a visual automation bot for Whiteout Survival (mobile game). It provides a drag-and-drop task builder GUI backed by OpenCV template matching and Windows/ADB device control. No database — all state is file-based (YAML tasks, PNG templates).

## Commands

```bash
# Install
pip install -r requirements.txt
pip install pyautogui pygetwindow   # needed for WindowDevice (Win32 capture)

# Run
python app.py                       # FastAPI on http://localhost:8000
uvicorn app:app --reload --port 8000  # with auto-reload
```

No test suite or linter is configured.

## Architecture

Five Python modules, ~1000 lines total:

**app.py** — FastAPI server. Mounts static files, renders Jinja2 views, exposes REST + WebSocket API. Task execution spawns a daemon thread; logs broadcast to all WebSocket clients via `asyncio.run_coroutine_threadsafe()`. Only one task runs at a time (`running_task` global + `stop_event` threading.Event).

**engine.py** — Task execution engine. `Task` and `Step` are dataclasses loaded from YAML. `run_task()` calls `_run_steps()` which loops through steps, dispatching by `step.action`. Conditional steps (`if_found`, `loop`, `loop_until_found`) recurse into `_run_steps()` with nested step lists (`then_steps`/`else_steps`). Step actions: `find_and_tap`, `tap`, `wait`, `swipe`, `if_found`, `loop`, `loop_until_found`, `loop_templates`, `run_task`, `tap_back`, `tap_dismiss`, `screenshot`, `verify`, `repeat`.

**device.py** — Device abstraction. `BaseDevice` (ABC) with `screencap() -> np.ndarray`, `tap()`, `swipe()`, `press_back()`. Two implementations:
- `WindowDevice`: Win32 GDI screen capture via ctypes + pyautogui for input. Finds game window by title substring ("Whiteout Survival").
- `ADBDevice`: Wraps `adb exec-out screencap -p` and `adb shell input` commands.
- `DeviceManager`: Enumerates devices, manages current selection.

**vision.py** — OpenCV template matching. `find_template()` uses `cv2.matchTemplate(TM_CCOEFF_NORMED)` with confidence threshold. Templates are LRU-cached (64 entries, invalidated by mtime). `ignore_badge` crops bottom-right 35% of template to skip notification badges. Auto-scales template down if larger than screenshot.

**adb.py** — Legacy ADB wrapper (mostly superseded by `device.py`).

## Key Directories

- `tasks/` — User-created YAML task definitions
- `templates/` — PNG images used for template matching
- `screenshots/` — Debug screenshots saved by tasks
- `views/` — Jinja2 HTML templates (dashboard, task editor, template manager)
- `static/` — CSS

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
