import logging
import time
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Callable

import yaml

from device import BaseDevice, ForegroundRequired
from ledger import Ledger
from session import SessionClosed
from vision import locate_template

log = logging.getLogger("wos.engine")

TASKS_DIR = Path(__file__).parent / "tasks"
TEMPLATES_DIR = Path(__file__).parent / "templates"
SCREENSHOTS_DIR = Path(__file__).parent / "screenshots"
TEMPLATE_ACTIONS = {"find_and_tap", "if_found", "loop_until_found", "verify"}
STEP_GAP_S = 0.3


@dataclass
class Step:
    action: str
    template: str = ""
    description: str = ""
    optional: bool = False
    confidence: float = 0.8
    seconds: float = 1.0
    x: int = 0
    y: int = 0
    x1: int = 0
    y1: int = 0
    x2: int = 0
    y2: int = 0
    duration_ms: int = 300
    filename: str = ""
    count: int = 1
    times: int = 1
    timeout: float = 10.0
    retries: int = 3
    retry_delay: float = 1.0
    ignore_badge: bool = False
    task_file: str = ""
    templates: list[str] = field(default_factory=list)
    max_loops: int = 0
    loop_delay: float = 1.0
    then_steps: list["Step"] = field(default_factory=list)
    else_steps: list["Step"] = field(default_factory=list)
    ledger_surface: str = ""
    ledger_workflow: str = ""
    ledger_target: str = ""

    def to_dict(self) -> dict:
        data = asdict(self)
        data["then_steps"] = [step.to_dict() for step in self.then_steps]
        data["else_steps"] = [step.to_dict() for step in self.else_steps]
        return data


_STEP_KEYS = {item.name for item in fields(Step)} - {"then_steps", "else_steps"}


@dataclass
class Task:
    name: str
    description: str = ""
    icon: str = "default"
    steps: list[Step] = field(default_factory=list)
    filename: str = ""


@dataclass
class RunResult:
    status: str
    error: str = ""


LogCallback = Callable[[str, str], None]


def _parse_step(raw_step: dict) -> Step:
    raw = dict(raw_step)
    if "action" not in raw:
        raise ValueError("step is missing action")
    action = raw.pop("action")
    then_raw = raw.pop("then", None) or []
    else_raw = raw.pop("else", None) or []
    raw.pop("then_steps", None)
    raw.pop("else_steps", None)
    known = {key: value for key, value in raw.items() if key in _STEP_KEYS}
    step = Step(**known, action=action)
    step.then_steps = [_parse_step(item) for item in then_raw]
    step.else_steps = [_parse_step(item) for item in else_raw]
    return step


def load_task(yaml_path: str | Path) -> Task:
    path = Path(yaml_path)
    with open(path, encoding="utf-8") as handle:
        data = yaml.safe_load(handle) or {}

    steps = [_parse_step(dict(item)) for item in data.get("steps", [])]
    return Task(
        name=data.get("name", path.stem),
        description=data.get("description", ""),
        icon=data.get("icon", "default"),
        steps=steps,
        filename=path.name,
    )


def load_all_tasks(tasks_dir: Path = TASKS_DIR) -> list[Task]:
    if not tasks_dir.exists():
        return []
    tasks = []
    for path in sorted(tasks_dir.glob("*.yaml")):
        try:
            tasks.append(load_task(path))
        except Exception:
            log.exception("Failed to load task %s", path.name)
    return tasks


def save_task(task_data: dict, filename: str, tasks_dir: Path = TASKS_DIR) -> Path:
    tasks_dir.mkdir(parents=True, exist_ok=True)
    path = tasks_dir / filename
    with open(path, "w", encoding="utf-8") as handle:
        yaml.dump(task_data, handle, default_flow_style=False, sort_keys=False, allow_unicode=True)
    return path


def delete_task(filename: str, tasks_dir: Path = TASKS_DIR):
    path = tasks_dir / filename
    if path.exists():
        path.unlink()


def run_task(
    task: Task,
    dev: BaseDevice,
    log: LogCallback | None = None,
    stop_flag: Callable[[], bool] | None = None,
    ledger: Ledger | None = None,
) -> RunResult:
    def emit(level: str, msg: str):
        if log:
            log(level, msg)

    errors = validate_task(task)
    if errors:
        for error in errors:
            emit("error", error)
        emit("error", f"Task not started: {task.name}")
        return RunResult("failed", "; ".join(errors))

    try:
        dev.require_session("task run")
    except SessionClosed as exc:
        emit("error", str(exc))
        emit("error", f"Task not started: {task.name}")
        return RunResult("failed", str(exc))

    # Real clicks and keys hit the foreground window. Refuse those before the
    # task starts. Posted messages do not need the game in front, and this
    # never focuses the window itself.
    if dev.input_needs_foreground():
        try:
            dev.ensure_active()
        except (ForegroundRequired, RuntimeError) as exc:
            emit("error", str(exc))
            emit("error", f"Task not started: {task.name}")
            return RunResult("failed", str(exc))

    emit("info", f"Starting: {task.name}")
    result = _run_steps(task.steps, dev, emit, stop_flag, ledger=ledger, task_name=task.name)
    if result.status == "stopped":
        emit("warn", f"Task stopped: {task.name}")
    elif result.status == "failed":
        emit("error", f"Task failed: {task.name}")
    else:
        emit("success", f"Task completed: {task.name}")
    return result


def validate_task(task: Task, templates_dir: Path | None = None) -> list[str]:
    """Return configuration errors before a task is allowed to send input."""
    directory = TEMPLATES_DIR if templates_dir is None else templates_dir
    errors: list[str] = []

    def check_steps(steps: list[Step], location: str):
        for index, step in enumerate(steps, start=1):
            label = f"{location} step {index} ({step.action})"
            if step.action in TEMPLATE_ACTIONS:
                if not step.template:
                    errors.append(f"{label} needs a template image")
                elif not (directory / step.template).is_file():
                    errors.append(f"{label} template is missing: {step.template}")
            if step.action == "loop_templates":
                if not step.templates:
                    errors.append(f"{label} needs at least one template image")
                for template in step.templates:
                    if not (directory / template).is_file():
                        errors.append(f"{label} template is missing: {template}")
            if step.action == "run_task" and not step.task_file:
                errors.append(f"{label} needs a task file")
            check_steps(step.then_steps, f"{label} THEN")
            check_steps(step.else_steps, f"{label} ELSE")

    check_steps(task.steps, task.name)
    return errors


def interruptible_sleep(seconds: float, stop_flag: Callable[[], bool] | None, slice_s: float = 0.05) -> bool:
    """Sleep up to `seconds`. Return True if the global stop fired."""

    if _stopped(stop_flag):
        return True
    if seconds <= 0:
        return False
    deadline = time.monotonic() + seconds
    while True:
        if _stopped(stop_flag):
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(slice_s, remaining))


def _stopped(stop_flag: Callable[[], bool] | None) -> bool:
    return bool(stop_flag and stop_flag())


def _head(index: int, total: int, step: Step) -> str:
    parts = [f"[{index}/{total}]", step.action]
    if step.template:
        parts.append(step.template)
    elif step.templates:
        parts.append(",".join(step.templates))
    if step.description:
        parts.append(f"— {step.description}")
    return " ".join(parts)


def _run_steps(
    steps: list[Step],
    dev: BaseDevice,
    emit: LogCallback,
    stop_flag: Callable[[], bool] | None = None,
    ledger: Ledger | None = None,
    task_name: str = "",
) -> RunResult:
    total = len(steps)
    for index, step in enumerate(steps, start=1):
        if _stopped(stop_flag):
            emit("warn", "Stopped")
            return RunResult("stopped")
        head = _head(index, total, step)
        result = _run_step(step, dev, emit, stop_flag, ledger, task_name, head, index, steps)
        if result.status != "completed":
            return result
        if interruptible_sleep(STEP_GAP_S, stop_flag):
            emit("warn", "Stopped")
            return RunResult("stopped")
    return RunResult("completed")


def _run_step(step, dev, emit, stop_flag, ledger, task_name, head, index, steps) -> RunResult:
    if step.action == "find_and_tap":
        return _find_and_tap(step, dev, emit, stop_flag, ledger, task_name, head)

    if step.action == "if_found":
        emit("info", f"{head}: checking")
        status, located = _locate_once(dev, step)
        if status == "missing":
            emit("error", f"{head}: template is missing")
            return RunResult("failed", f"template is missing: {step.template}")
        if status == "match":
            emit("success", f"{head}: found {located.confidence:.3f} at {located.center} scale {located.scale:.2f} — THEN")
            return _run_steps(step.then_steps, dev, emit, stop_flag, ledger, task_name)
        emit("warn", f"{head}: not found — ELSE")
        return _run_steps(step.else_steps, dev, emit, stop_flag, ledger, task_name)

    if step.action == "run_task":
        emit("info", f"{head}: {step.task_file}")
        sub = load_task(TASKS_DIR / step.task_file)
        errors = validate_task(sub)
        if errors:
            for error in errors:
                emit("error", error)
            return RunResult("failed", "; ".join(errors))
        return _run_steps(sub.steps, dev, emit, stop_flag, ledger, sub.name)

    if step.action == "loop":
        return _loop(step, dev, emit, stop_flag, ledger, task_name, head)

    if step.action == "loop_until_found":
        return _loop_until_found(step, dev, emit, stop_flag, ledger, task_name, head)

    if step.action == "loop_templates":
        return _loop_templates(step, dev, emit, stop_flag, ledger, task_name, head)

    if step.action == "wait":
        emit("info", f"{head}: {step.seconds}s")
        if interruptible_sleep(step.seconds, stop_flag):
            emit("warn", f"{head}: stopped during wait")
            return RunResult("stopped")
        return RunResult("completed")

    if step.action == "tap":
        gate = _ledger_gate(step, task_name, ledger, emit, head, confirm_available=False)
        if gate == "skip":
            return RunResult("completed")
        if gate == "blocked":
            return _blocked(step, head)
        emit("info", f"{head}: ({step.x}, {step.y})")
        dev.tap(step.x, step.y)
        _ledger_record(step, task_name, ledger, "tap", evidence={"x": step.x, "y": step.y})
        return RunResult("completed")

    if step.action == "swipe":
        emit("info", f"{head}: ({step.x1},{step.y1}) -> ({step.x2},{step.y2})")
        dev.swipe(step.x1, step.y1, step.x2, step.y2, step.duration_ms)
        return RunResult("completed")

    if step.action in ("tap_dismiss", "tap_back"):
        emit("info", f"{head}")
        dev.press_back()
        return RunResult("completed")

    if step.action == "screenshot":
        fname = step.filename or f"debug_{index}.png"
        path = SCREENSHOTS_DIR / fname
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(dev.screencap_png())
        emit("info", f"{head}: saved {path.name}")
        return RunResult("completed")

    if step.action == "verify":
        emit("info", f"{head}: timeout {step.timeout:.0f}s")
        found = _find_with_timeout(dev, step, stop_flag, emit, head)
        if found == "stopped":
            return RunResult("stopped")
        if found == "match":
            emit("success", f"{head}: verified")
            return RunResult("completed")
        emit("error", f"{head}: verification failed — aborting")
        return RunResult("failed", f"verification failed: {step.template}")

    if step.action == "repeat":
        emit("info", f"{head}: previous {step.count} steps x{step.times}")
        if index > step.count:
            repeat_steps = steps[index - 1 - step.count:index - 1]
            for _ in range(step.times):
                result = _run_steps(repeat_steps, dev, emit, stop_flag, ledger, task_name)
                if result.status != "completed":
                    return result
        return RunResult("completed")

    emit("warn", f"{head}: unknown action")
    return RunResult("completed")


def _find_and_tap(step, dev, emit, stop_flag, ledger, task_name, head) -> RunResult:
    emit("info", f"{head}: threshold {step.confidence:.2f}, retries {step.retries}, timeout {step.timeout:.0f}s")
    status, located = _find_with_retry(dev, step, emit, stop_flag, head)
    if status == "stopped":
        return RunResult("stopped")
    if status == "missing":
        if step.optional:
            emit("warn", f"{head}: template missing, skipping")
            return RunResult("completed")
        return RunResult("failed", f"template missing: {step.template}")
    if status != "match":
        detail = ""
        if located is not None:
            detail = f" (best {located.confidence:.3f} at scale {located.scale:.2f})"
        if step.optional:
            emit("warn", f"{head}: not found{detail} — skipping")
            return RunResult("completed")
        emit("error", f"{head}: not found{detail} — aborting")
        return RunResult("failed", f"not found: {step.template}")

    # A fresh match is the UI confirmation an unresolved claim is still there.
    gate = _ledger_gate(step, task_name, ledger, emit, head, confirm_available=True)
    if gate == "skip":
        return RunResult("completed")
    if gate == "blocked":
        return _blocked(step, head)
    cx, cy = located.center
    emit("success", f"{head}: matched {located.confidence:.3f} at ({cx}, {cy}) scale {located.scale:.2f} — tapping")
    dev.tap(cx, cy)
    _ledger_record(
        step,
        task_name,
        ledger,
        "tap",
        evidence={
            "template": step.template,
            "x": located.x,
            "y": located.y,
            "w": located.w,
            "h": located.h,
            "center_x": cx,
            "center_y": cy,
            "confidence": located.confidence,
            "scale": located.scale,
        },
    )
    return RunResult("completed")


def _blocked(step: Step, head: str) -> RunResult:
    if step.optional:
        return RunResult("completed")
    return RunResult("failed", f"{head}: ledger blocked an unverified repeat")


def _loop(step, dev, emit, stop_flag, ledger, task_name, head) -> RunResult:
    label = step.description or "Loop"
    iteration = 0
    while True:
        if _stopped(stop_flag):
            emit("warn", f"{head}: stopped")
            return RunResult("stopped")
        if 0 < step.max_loops <= iteration:
            break
        iteration += 1
        suffix = f"/{step.max_loops}" if step.max_loops else ""
        emit("info", f"{head}: {label} [{iteration}{suffix}]")
        result = _run_steps(step.then_steps, dev, emit, stop_flag, ledger, task_name)
        if result.status != "completed":
            return result
        if interruptible_sleep(step.loop_delay, stop_flag):
            emit("warn", f"{head}: stopped")
            return RunResult("stopped")
    emit("info", f"{head}: ended after {iteration} iterations")
    return RunResult("completed")


def _loop_until_found(step, dev, emit, stop_flag, ledger, task_name, head) -> RunResult:
    iteration = 0
    while True:
        if _stopped(stop_flag):
            emit("warn", f"{head}: stopped")
            return RunResult("stopped")
        if 0 < step.max_loops <= iteration:
            break
        iteration += 1
        status, _located = _locate_once(dev, step)
        if status == "missing":
            emit("error", f"{head}: template is missing")
            return RunResult("failed", f"template missing: {step.template}")
        if status == "match":
            emit("success", f"{head}: found after {iteration} checks")
            if step.then_steps:
                return _run_steps(step.then_steps, dev, emit, stop_flag, ledger, task_name)
            return RunResult("completed")
        suffix = f"/{step.max_loops}" if step.max_loops else ""
        emit("info", f"{head}: [{iteration}{suffix}] waiting")
        if interruptible_sleep(step.loop_delay, stop_flag):
            emit("warn", f"{head}: stopped")
            return RunResult("stopped")
    emit("warn", f"{head}: not found after {iteration} checks")
    return RunResult("completed")


def _loop_templates(step, dev, emit, stop_flag, ledger, task_name, head) -> RunResult:
    iteration = 0
    while True:
        if _stopped(stop_flag):
            emit("warn", f"{head}: stopped")
            return RunResult("stopped")
        if 0 < step.max_loops <= iteration:
            break
        iteration += 1
        try:
            image = dev.screencap()
        except FileNotFoundError:
            image = None
        found_any = False
        if image is not None:
            for template in step.templates:
                try:
                    located = locate_template(
                        image, template, confidence=step.confidence, ignore_badge=step.ignore_badge,
                    )
                except FileNotFoundError as exc:
                    emit("error", f"{head}: {exc}")
                    return RunResult("failed", str(exc))
                if located and located.confidence >= step.confidence:
                    cx, cy = located.center
                    emit("success", f"{head}: [{iteration}] {template} {located.confidence:.3f} at ({cx},{cy}) scale {located.scale:.2f}")
                    dev.tap(cx, cy)
                    found_any = True
                    if interruptible_sleep(0.5, stop_flag):
                        return RunResult("stopped")
                    image = dev.screencap()
        if not found_any:
            emit("info", f"{head}: [{iteration}] no templates matched")
        if interruptible_sleep(step.loop_delay, stop_flag):
            emit("warn", f"{head}: stopped")
            return RunResult("stopped")
    emit("info", f"{head}: ended after {iteration} iterations")
    return RunResult("completed")


def _locate_once(dev, step):
    try:
        image = dev.screencap()
        located = locate_template(image, step.template, confidence=step.confidence, ignore_badge=step.ignore_badge)
    except FileNotFoundError:
        return "missing", None
    if located and located.confidence >= step.confidence:
        return "match", located
    return "miss", located


def _find_with_retry(dev, step, emit, stop_flag, head):
    attempts = max(1, int(step.retries))
    delay = max(0.0, float(step.retry_delay))
    timeout = float(step.timeout or 0)
    deadline = time.monotonic() + timeout if timeout > 0 else None
    best = None
    for attempt in range(1, attempts + 1):
        if _stopped(stop_flag):
            return "stopped", None
        if deadline is not None and time.monotonic() >= deadline:
            emit("warn", f"{head}: timed out after {timeout:.1f}s")
            return "miss", best
        status, located = _locate_once(dev, step)
        if status == "missing":
            emit("error", f"{head}: template is missing: {step.template}")
            return "missing", None
        if status == "match":
            return "match", located
        if located is not None and (best is None or located.confidence > best.confidence):
            best = located
        shown = f"{located.confidence:.3f} scale {located.scale:.2f}" if located is not None else "no overlap"
        emit("info", f"{head}: no match ({shown}, need {step.confidence:.2f}) attempt {attempt}/{attempts}")
        if attempt >= attempts:
            break
        if deadline is not None and time.monotonic() >= deadline:
            emit("warn", f"{head}: timed out after {timeout:.1f}s")
            break
        if interruptible_sleep(delay, stop_flag):
            return "stopped", None
    return "miss", best


def _find_with_timeout(dev, step, stop_flag, emit, head) -> str:
    timeout = float(step.timeout or 0)
    deadline = time.monotonic() + timeout if timeout > 0 else time.monotonic()
    while True:
        if _stopped(stop_flag):
            return "stopped"
        status, _located = _locate_once(dev, step)
        if status == "missing":
            emit("error", f"{head}: template is missing")
            return "miss"
        if status == "match":
            return "match"
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return "miss"
        if interruptible_sleep(min(0.5, remaining), stop_flag):
            return "stopped"


def _ledger_identity(step: Step, task_name: str) -> tuple[str, str, str] | None:
    if not step.ledger_target:
        return None
    surface = step.ledger_surface or "general"
    workflow = step.ledger_workflow or task_name or "task"
    return surface, workflow, step.ledger_target


def _ledger_gate(step, task_name, ledger, emit, head, confirm_available: bool) -> str | None:
    if ledger is None:
        return None
    identity = _ledger_identity(step, task_name)
    if identity is None:
        return None
    surface, workflow, target = identity
    decision = ledger.decide(surface, workflow, target, confirm_available=confirm_available)
    kind = decision["decision"]
    if kind == "skip":
        emit("info", f"{head}: skipped — {decision['reason']}")
        return "skip"
    if kind == "confirm":
        emit("warn", f"{head}: not clicking — {decision['reason']}")
        return "blocked"
    return None


def _ledger_record(step, task_name, ledger, action: str, evidence: dict | None = None) -> None:
    if ledger is None:
        return
    identity = _ledger_identity(step, task_name)
    if identity is None:
        return
    surface, workflow, target = identity
    ledger.record(
        surface=surface,
        workflow=workflow,
        target=target,
        action=action,
        state="unresolved",
        verified=False,
        evidence=evidence or {},
        detail="attempted; not verified yet",
    )
