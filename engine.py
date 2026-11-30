import time
import yaml
from pathlib import Path
from dataclasses import dataclass, field
from typing import Callable

from device import BaseDevice
from vision import find_template

TASKS_DIR = Path(__file__).parent / "tasks"
TEMPLATES_DIR = Path(__file__).parent / "templates"
TEMPLATE_ACTIONS = {"find_and_tap", "if_found", "loop_until_found", "verify"}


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

    def to_dict(self) -> dict:
        from dataclasses import asdict
        d = asdict(self)
        d["then_steps"] = [s.to_dict() for s in self.then_steps]
        d["else_steps"] = [s.to_dict() for s in self.else_steps]
        return d


@dataclass
class Task:
    name: str
    description: str = ""
    icon: str = "default"
    steps: list[Step] = field(default_factory=list)
    filename: str = ""


LogCallback = Callable[[str, str], None]


def _parse_step(s: dict) -> Step:
    then_raw = s.pop("then", None) or []
    else_raw = s.pop("else", None) or []
    step = Step(**{k: v for k, v in s.items() if k != "action"}, action=s["action"])
    step.then_steps = [_parse_step(t) for t in then_raw]
    step.else_steps = [_parse_step(t) for t in else_raw]
    return step


def load_task(yaml_path: str | Path) -> Task:
    p = Path(yaml_path)
    with open(p) as f:
        data = yaml.safe_load(f)

    steps = [_parse_step(dict(s)) for s in data.get("steps", [])]

    return Task(
        name=data.get("name", p.stem),
        description=data.get("description", ""),
        icon=data.get("icon", "default"),
        steps=steps,
        filename=p.name,
    )


def load_all_tasks(tasks_dir: Path = TASKS_DIR) -> list[Task]:
    if not tasks_dir.exists():
        return []
    tasks = []
    for p in sorted(tasks_dir.glob("*.yaml")):
        try:
            tasks.append(load_task(p))
        except Exception:
            pass
    return tasks


def save_task(task_data: dict, filename: str, tasks_dir: Path = TASKS_DIR) -> Path:
    tasks_dir.mkdir(parents=True, exist_ok=True)
    p = tasks_dir / filename
    with open(p, "w") as f:
        yaml.dump(task_data, f, default_flow_style=False, sort_keys=False, allow_unicode=True)
    return p


def delete_task(filename: str, tasks_dir: Path = TASKS_DIR):
    p = tasks_dir / filename
    if p.exists():
        p.unlink()


def run_task(task: Task, dev: BaseDevice, log: LogCallback | None = None, stop_flag: Callable[[], bool] | None = None):
    def emit(level: str, msg: str):
        if log:
            log(level, msg)

    errors = validate_task(task)
    if errors:
        for error in errors:
            emit("error", error)
        emit("error", f"Task not started: {task.name}")
        return

    dev.ensure_active()
    emit("info", f"Starting: {task.name}")
    _run_steps(task.steps, dev, emit, stop_flag)
    emit("success", f"Task completed: {task.name}")


def validate_task(task: Task, templates_dir: Path = TEMPLATES_DIR) -> list[str]:
    """Return configuration errors before a task is allowed to send input."""
    errors: list[str] = []

    def check_steps(steps: list[Step], location: str):
        for index, step in enumerate(steps, start=1):
            label = f"{location} step {index} ({step.action})"
            if step.action in TEMPLATE_ACTIONS:
                if not step.template:
                    errors.append(f"{label} needs a template image")
                elif not (templates_dir / step.template).is_file():
                    errors.append(f"{label} template is missing: {step.template}")
            if step.action == "loop_templates":
                if not step.templates:
                    errors.append(f"{label} needs at least one template image")
                for template in step.templates:
                    if not (templates_dir / template).is_file():
                        errors.append(f"{label} template is missing: {template}")
            if step.action == "run_task" and not step.task_file:
                errors.append(f"{label} needs a task file")
            check_steps(step.then_steps, f"{label} THEN")
            check_steps(step.else_steps, f"{label} ELSE")

    check_steps(task.steps, task.name)
    return errors


def _run_steps(steps: list[Step], dev: BaseDevice, emit: LogCallback, stop_flag: Callable[[], bool] | None = None):
    for i, step in enumerate(steps):
        if stop_flag and stop_flag():
            emit("warn", "Task stopped by user")
            return

        if step.action == "find_and_tap":
            emit("info", f"Looking for: {step.template}")
            match = _find_with_retry(dev, step, emit)
            if match:
                cx, cy = match
                emit("success", f"Found at ({cx}, {cy})")
                dev.tap(cx, cy)
            elif step.optional:
                emit("warn", f"Not found (optional): {step.template} — skipping")
            else:
                emit("error", f"Not found: {step.template} — aborting")
                return

        elif step.action == "if_found":
            emit("info", f"Checking: {step.template}")
            img = dev.screencap()
            result = find_template(img, step.template, step.confidence, ignore_badge=step.ignore_badge)
            if result:
                emit("success", f"Found {step.template} — THEN")
                _run_steps(step.then_steps, dev, emit, stop_flag)
            else:
                emit("warn", f"Not found {step.template} — ELSE")
                _run_steps(step.else_steps, dev, emit, stop_flag)

        elif step.action == "run_task":
            emit("info", f"Running sub-task: {step.task_file}")
            sub = load_task(TASKS_DIR / step.task_file)
            _run_steps(sub.steps, dev, emit, stop_flag)

        elif step.action == "loop":
            label = step.description or "Loop"
            iteration = 0
            while True:
                if stop_flag and stop_flag():
                    break
                if 0 < step.max_loops <= iteration:
                    break
                iteration += 1
                suffix = f"/{step.max_loops}" if step.max_loops else ""
                emit("info", f"{label} [{iteration}{suffix}]")
                _run_steps(step.then_steps, dev, emit, stop_flag)
                time.sleep(step.loop_delay)
            emit("info", f"{label} ended after {iteration} iterations")

        elif step.action == "loop_until_found":
            label = step.description or f"Wait for {step.template}"
            iteration = 0
            found = False
            while True:
                if stop_flag and stop_flag():
                    break
                if 0 < step.max_loops <= iteration:
                    break
                iteration += 1
                img = dev.screencap()
                result = find_template(img, step.template, step.confidence, ignore_badge=step.ignore_badge)
                if result:
                    emit("success", f"{label} — found after {iteration} checks")
                    if step.then_steps:
                        _run_steps(step.then_steps, dev, emit, stop_flag)
                    found = True
                    break
                suffix = f"/{step.max_loops}" if step.max_loops else ""
                emit("info", f"{label} [{iteration}{suffix}] waiting...")
                time.sleep(step.loop_delay)
            if not found:
                emit("warn", f"{label} — not found after {iteration} checks")

        elif step.action == "loop_templates":
            label = step.description or "Loop templates"
            iteration = 0
            while True:
                if stop_flag and stop_flag():
                    break
                if 0 < step.max_loops <= iteration:
                    break
                iteration += 1
                img = dev.screencap()
                found_any = False
                for tpl in step.templates:
                    result = find_template(img, tpl, step.confidence, ignore_badge=step.ignore_badge)
                    if result:
                        cx, cy = result.center
                        emit("success", f"[{iteration}] {tpl} at ({cx},{cy})")
                        dev.tap(cx, cy)
                        found_any = True
                        time.sleep(0.5)
                        img = dev.screencap()
                if not found_any:
                    emit("info", f"[{iteration}] No templates matched")
                time.sleep(step.loop_delay)
            emit("info", f"{label} ended after {iteration} iterations")

        elif step.action == "wait":
            emit("info", f"Wait {step.seconds}s")
            time.sleep(step.seconds)

        elif step.action == "tap":
            emit("info", f"Tap ({step.x}, {step.y})")
            dev.tap(step.x, step.y)

        elif step.action == "swipe":
            emit("info", f"Swipe ({step.x1},{step.y1}) -> ({step.x2},{step.y2})")
            dev.swipe(step.x1, step.y1, step.x2, step.y2, step.duration_ms)

        elif step.action == "tap_dismiss":
            emit("info", "Dismiss modal — press back")
            dev.press_back()

        elif step.action == "tap_back":
            emit("info", "Press back")
            dev.press_back()

        elif step.action == "screenshot":
            fname = step.filename or f"debug_{i}.png"
            p = Path("screenshots") / fname
            p.parent.mkdir(exist_ok=True)
            p.write_bytes(dev.screencap_png())
            emit("info", f"Screenshot saved: {p}")

        elif step.action == "verify":
            emit("info", f"Verifying: {step.template}")
            found = _find_with_timeout(dev, step)
            if found:
                emit("success", f"Verified: {step.template}")
            else:
                emit("error", f"Verification failed: {step.template} — aborting")
                return

        elif step.action == "repeat":
            emit("info", f"Repeat previous {step.count} steps x{step.times}")
            if i >= step.count:
                repeat_steps = steps[i - step.count:i]
                for _ in range(step.times):
                    _run_steps(repeat_steps, dev, emit, stop_flag)

        else:
            emit("warn", f"Unknown action: {step.action}")

        time.sleep(0.3)


def _find_with_retry(dev: BaseDevice, step: Step, emit) -> tuple[int, int] | None:
    for attempt in range(step.retries):
        img = dev.screencap()
        result = find_template(img, step.template, step.confidence, ignore_badge=step.ignore_badge)
        if result:
            return result.center
        if attempt < step.retries - 1:
            emit("info", f"Retry {attempt + 1}/{step.retries}...")
            time.sleep(step.retry_delay)
    return None


def _find_with_timeout(dev: BaseDevice, step: Step) -> bool:
    deadline = time.time() + step.timeout
    while time.time() < deadline:
        img = dev.screencap()
        result = find_template(img, step.template, step.confidence, ignore_badge=step.ignore_badge)
        if result:
            return True
        time.sleep(1)
    return False
