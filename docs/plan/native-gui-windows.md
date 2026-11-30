# WOS Bot — Native Windows Desktop GUI Plan

## Context

WOS Bot currently runs as a FastAPI web app opened in a browser. The user wants a **native Windows desktop application** using PyQt6/PySide6 as the primary interface. The existing web UI stays running as a secondary interface (accessible from phone/tablet on the same network). The backend modules (`engine.py`, `device.py`, `vision.py`) are reused directly — the desktop GUI imports them, no HTTP layer needed.

---

## Architecture

```
┌─────────────────────────────────────────────┐
│                  main.py                     │
│         (App entry point, launches both)     │
├──────────────────┬──────────────────────────┤
│   PyQt6 GUI      │   FastAPI (background)   │
│   (primary)      │   (secondary, optional)  │
│                  │                          │
│  ┌─ MainWindow   │   app.py (unchanged)     │
│  ├─ TaskList     │   runs in thread         │
│  ├─ TaskEditor   │   port 8000              │
│  ├─ TemplatesMgr │                          │
│  ├─ LogPanel     │                          │
│  └─ DeviceBar    │                          │
├──────────────────┴──────────────────────────┤
│              Shared Backend                  │
│   engine.py  ·  device.py  ·  vision.py     │
│   tasks/*.yaml  ·  templates/*.png          │
└─────────────────────────────────────────────┘
```

- PyQt6 GUI directly imports `engine`, `device`, `vision` modules
- FastAPI runs in a daemon thread (optional, for remote access)
- Both read/write the same YAML tasks and PNG templates on disk
- Task execution runs in a `QThread`, emits signals for log updates

---

## Phase 1: App Shell & Task Dashboard

Build the main window frame, sidebar navigation, and task list view.

### Files

| File | Action | Purpose |
|------|--------|---------|
| `gui/__init__.py` | New | Package init |
| `gui/main_window.py` | New | QMainWindow: menu bar, toolbar, sidebar, stacked widget |
| `gui/task_list.py` | New | Task dashboard: card-style list, run/stop/edit/delete buttons |
| `gui/theme.py` | New | Dark theme palette + stylesheet (matches existing CSS vars) |
| `gui/workers.py` | New | QThread workers for task execution, device operations |
| `gui/resources.py` | New | Icons, colors, constants |
| `main.py` | New | Entry point: launches QApplication + optional FastAPI thread |
| `requirements.txt` | Modify | Add `PySide6>=6.7.0` |

### main_window.py — MainWindow

- `QMainWindow` with:
  - **Menu bar**: File (Exit), Tasks (New, Import, Export), Device (Select, Connect GPG), Help (About)
  - **Toolbar**: Device selector dropdown (`QComboBox`), Run/Stop buttons, Dry Run toggle
  - **Sidebar**: `QListWidget` with icon items — Tasks, Templates, History (future), Schedules (future)
  - **Central**: `QStackedWidget` switching between task list, task editor, template manager
  - **Bottom dock**: Log panel (`QDockWidget`, resizable, detachable)
  - **Status bar**: Current device, connection status, running task name
  - **System tray**: `QSystemTrayIcon` with context menu (Show/Hide, Run Last Task, Quit)

### task_list.py — TaskListPanel

- `QWidget` with `QVBoxLayout`
- Header: "Tasks" label + "New Task" button
- Scrollable list of task cards (custom `QFrame` widgets):
  - Icon (emoji rendered as text), task name (bold), description (dim)
  - Status badge: Idle/Running/Done/Error with color
  - Action buttons: Run (green), Edit, Delete (red), Duplicate
- Run button triggers `TaskWorker(QThread)` — emits `log_signal(level, msg)` and `finished_signal(status)`
- Stop button sets `stop_event`
- Double-click card to edit

### theme.py — Dark Theme

- Reuse existing CSS color variables as Qt palette:
  - `bg-deep: #080c14`, `bg-base: #0c1220`, `bg-surface: #111827`
  - `accent: #38bdf8`, `green: #34d399`, `red: #fb7185`, `amber: #fbbf24`
- Qt stylesheet (QSS) applying dark theme to all widgets
- Font: Chakra Petch for UI, JetBrains Mono for code/logs (bundled or system fallback)

### workers.py — Background Workers

- `TaskWorker(QThread)`: runs `engine.run_task()`, emits `log(str, str)` signal per log line, emits `finished(str)` on completion
- `DeviceWorker(QThread)`: runs `device_manager.list_devices()` without blocking UI
- `ScreenshotWorker(QThread)`: runs `dev.screencap_png()`, emits `screenshot(bytes)`

### Verification
1. `python main.py` opens a native window with dark theme
2. Sidebar switches between Tasks view and empty placeholder panels
3. Task cards appear for all YAML files in `tasks/`
4. Click Run — task executes, logs stream in bottom dock panel
5. Click Stop — task stops
6. System tray icon present, minimize to tray works
7. FastAPI still accessible at `http://localhost:8000` in browser

---

## Phase 2: Task Editor

Build the visual task editor with a step tree and property panel.

### Files

| File | Action | Purpose |
|------|--------|---------|
| `gui/task_editor.py` | New | Main editor: step tree + property panel + toolbar |
| `gui/step_tree.py` | New | QTreeWidget for step hierarchy with drag-and-drop |
| `gui/step_properties.py` | New | Dynamic property panel for selected step |
| `gui/dialogs.py` | New | New task dialog, template picker dialog |

### task_editor.py — TaskEditorPanel

- `QWidget` with `QSplitter` (horizontal):
  - **Left (40%)**: Step tree (`StepTreeWidget`)
  - **Right (60%)**: Property panel (`StepPropertiesPanel`)
- **Toolbar** at top:
  - Task name (`QLineEdit`), icon selector (`QComboBox`), description (`QLineEdit`)
  - Buttons: Save (`Ctrl+S`), Add Step, Delete Step, Copy Step, Paste Step, Undo, Redo
- Save calls `engine.save_task()` directly
- Undo/Redo via `QUndoStack` (step add, delete, move, property change)

### step_tree.py — StepTreeWidget

- `QTreeWidget` with custom `QTreeWidgetItem` per step
- Columns: # (number), Action (color-coded text), Summary (template name or key param)
- **Hierarchy**: top-level steps are root items, THEN/ELSE/BODY steps are children
  - `if_found` item has "THEN" and "ELSE" child groups
  - `loop` / `loop_until_found` items have "BODY" child group
- **Drag-and-drop**: Qt's built-in `InternalMove` drag mode for reordering
  - Steps draggable within same level and between branches
- **Context menu** (right-click): Add Step Above/Below, Copy, Paste, Duplicate, Delete, Move to Branch
- **Color coding**: action text colored by category:
  - Match actions (find_and_tap, if_found, verify): cyan
  - Input actions (tap, swipe, tap_back): green
  - Control actions (wait, loop, repeat, run_task): amber
  - Debug (screenshot): dim

### step_properties.py — StepPropertiesPanel

- `QScrollArea` with dynamic form, changes based on selected step's action type
- **Common fields**: Action (`QComboBox`), Description (`QLineEdit`)
- **Per-action fields**:
  - `find_and_tap`: Template (`QComboBox` with icon previews), Confidence (`QDoubleSpinBox`), Retries (`QSpinBox`), Retry Delay (`QDoubleSpinBox`), Optional (`QCheckBox`), Ignore Badge (`QCheckBox`)
  - `tap`: X (`QSpinBox`), Y (`QSpinBox`) — with "Pick from screenshot" button
  - `swipe`: X1, Y1, X2, Y2 (`QSpinBox`s), Duration (`QSpinBox`)
  - `wait`: Seconds (`QDoubleSpinBox`)
  - `loop`: Max Loops (`QSpinBox`), Loop Delay (`QDoubleSpinBox`)
  - `loop_until_found`: Template + Max Loops + Loop Delay + Ignore Badge
  - `loop_templates`: Template multi-select (`QListWidget` with checkboxes + thumbnails), Max Loops, Loop Delay
  - `run_task`: Task file (`QComboBox` listing YAML files)
  - `repeat`: Count (`QSpinBox`), Times (`QSpinBox`)
- **Template preview**: When template selected, show 64x64 thumbnail and full-size on hover
- Changing action type rebuilds the form, preserving common field values

### dialogs.py

- `NewTaskDialog`: name, filename, icon, description fields
- `TemplatePickerDialog`: grid of template thumbnails, click to select, search filter

### Verification
1. Click Edit on a task card — editor opens with step tree populated
2. Click a step in tree — properties panel shows correct fields
3. Drag steps to reorder in tree
4. Right-click step — context menu works (copy, paste, delete)
5. Add nested steps inside if_found/loop branches
6. Ctrl+S saves, Ctrl+Z undoes
7. Create new task from scratch, save, appears in task list

---

## Phase 3: Template Manager

### Files

| File | Action | Purpose |
|------|--------|---------|
| `gui/template_manager.py` | New | Template grid + screenshot capture + crop tool |

### template_manager.py — TemplateManagerPanel

- **Template Grid**: `QScrollArea` with flow layout of template cards
  - Each card: `QFrame` with thumbnail (`QLabel` + `QPixmap`), name label, delete button
  - Click to select, double-click for full-size preview dialog
  - Right-click menu: Delete, Rename, Test Match, Open in Explorer
- **Toolbar**:
  - Capture Screenshot button — runs `ScreenshotWorker`, shows result in crop dialog
  - Upload button — `QFileDialog` to pick PNG
  - Search filter (`QLineEdit`) — filters grid by name
- **Screenshot Crop Dialog** (`QDialog`):
  - Displays full screenshot in scrollable `QLabel`
  - Rubber-band selection (`QRubberBand`) for region crop
  - Zoom controls
  - Name input + Save button
  - Crop preview alongside
- **Template Test** (from Phase 3 of original plan):
  - "Test" button on each template card
  - Takes live screenshot, runs `vision.find_template()`, shows annotated result
  - Confidence slider to adjust threshold
  - Draws rectangle overlay on match location with confidence score

### Verification
1. Template grid shows all PNGs from `templates/`
2. Capture Screenshot takes a shot from current device
3. Drag-select a region, name it, save — new template appears in grid
4. Upload a PNG file — appears in grid
5. Test Match — shows annotated screenshot with match rectangle + confidence
6. Delete template removes file and updates grid

---

## Phase 4: Enhanced Features

### 4A. Log Panel Enhancements
- **Modify**: `gui/main_window.py` — log dock widget
- Log level filter toggles (checkboxes: Info, Warn, Error, Success)
- Clear button
- Search/filter text input
- Max 2000 lines (FIFO)
- Right-click: Copy line, Copy all
- Color-coded by level (same scheme as web: cyan=info, green=success, amber=warn, red=error)
- Timestamp column + message column

### 4B. Dry-Run Mode
- **Modify**: `engine.py` — add `dry_run: bool = False` param to `run_task()`
- In dry-run: screencap + template matching runs, but `tap()`/`swipe()`/`press_back()` are skipped
- Logs: `[DRY] Would tap (320, 180)` instead of tapping
- **Modify**: `gui/main_window.py` — toggle button in toolbar

### 4C. Execution History
- **New file**: `history.py` — append-only JSONL log per run
- Each run gets an ID, timestamps, task name, status, full log
- **Modify**: `gui/main_window.py` — History panel in sidebar
- **New file**: `gui/history_panel.py` — table of past runs, click to replay log

### 4D. Task Scheduler
- **New file**: `scheduler.py` — `QTimer`-based scheduler (integrates with Qt event loop)
- Schedule dataclass: task, interval, enabled, last_run
- Stored in `schedules.yaml`
- **New file**: `gui/scheduler_panel.py` — table of schedules with enable/disable toggle
- Scheduler panel accessible from sidebar

### 4E. Coordinate Picker
- **Modify**: `gui/step_properties.py`
- For `tap` and `swipe` steps: "Pick from Screenshot" button
- Takes screenshot, opens overlay dialog where user clicks to set coordinates
- Crosshair cursor, click sets X/Y, coordinates update in property panel

---

## File Structure (Final)

```
WOS/
├── main.py                    # Entry point: QApplication + FastAPI thread
├── gui/
│   ├── __init__.py
│   ├── main_window.py         # QMainWindow, sidebar, toolbar, system tray
│   ├── task_list.py           # Task dashboard with card list
│   ├── task_editor.py         # Editor: splitter with tree + properties
│   ├── step_tree.py           # QTreeWidget for step hierarchy
│   ├── step_properties.py     # Dynamic property form per step type
│   ├── template_manager.py    # Template grid + crop + test match
│   ├── history_panel.py       # Execution history view
│   ├── scheduler_panel.py     # Scheduler table
│   ├── dialogs.py             # Reusable dialogs (new task, template picker, etc.)
│   ├── workers.py             # QThread workers for async operations
│   ├── theme.py               # Dark QSS theme + palette
│   └── resources.py           # Icons, constants
├── history.py                 # JSONL execution log
├── scheduler.py               # QTimer-based task scheduler
├── app.py                     # FastAPI web UI (unchanged, runs in thread)
├── engine.py                  # Task execution engine (minor: add dry_run)
├── device.py                  # Device abstraction (unchanged)
├── vision.py                  # Template matching (minor: add annotate_match)
├── views/                     # Jinja2 templates (unchanged, web UI)
├── static/                    # Web CSS (unchanged)
├── tasks/                     # YAML task files (shared)
└── templates/                 # PNG template images (shared)
```

## New Dependencies

| Package | Purpose |
|---------|---------|
| `PySide6>=6.7.0` | Qt6 GUI framework (LGPL-licensed, no cost) |

PySide6 bundles everything needed: widgets, system tray, threads, undo stack, drag-and-drop. No additional packages required for Phases 1-3.

---

## Implementation Order

| # | Item | Effort | Depends On |
|---|------|--------|------------|
| 1 | `theme.py` + `resources.py` | Small | — |
| 2 | `workers.py` | Small | — |
| 3 | `main_window.py` (shell: sidebar, toolbar, tray) | Medium | 1 |
| 4 | `task_list.py` (dashboard) | Medium | 2, 3 |
| 5 | `main.py` (entry point + FastAPI thread) | Small | 3, 4 |
| 6 | `step_tree.py` | Medium | — |
| 7 | `step_properties.py` | Large | — |
| 8 | `task_editor.py` | Medium | 6, 7 |
| 9 | `dialogs.py` | Small | — |
| 10 | `template_manager.py` | Large | 2 |
| 11 | Log panel enhancements | Small | 3 |
| 12 | Dry-run mode | Small | 4 |
| 13 | `history.py` + `history_panel.py` | Medium | 3 |
| 14 | `scheduler.py` + `scheduler_panel.py` | Medium | 3 |
| 15 | Coordinate picker | Small | 7, 10 |

---

## Verification (End-to-End)

1. `pip install PySide6` then `python main.py`
2. Native dark-themed window opens with sidebar, toolbar, system tray icon
3. Task list shows all YAML tasks with status badges
4. Run a task — logs stream in bottom dock, status updates to Running then Done
5. Edit a task — step tree shows hierarchy, properties panel edits fields, Ctrl+S saves
6. Drag-reorder steps in tree, add/delete steps, undo/redo works
7. Open template manager — grid shows templates, capture + crop workflow creates new templates
8. Test Match on a template — annotated screenshot with confidence overlay
9. Open browser to `http://localhost:8000` — web UI still works simultaneously
10. Minimize to tray — app hides, tray icon right-click shows menu
