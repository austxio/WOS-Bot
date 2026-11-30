import asyncio
import json
import time
import base64
import threading
from pathlib import Path
from urllib.parse import quote
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Request, Form, UploadFile, File
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from agent_api import router as agent_router
from device import DPI_AWARENESS, DeviceManager, ForegroundRequired
from engine import (
    TASKS_DIR,
    load_all_tasks,
    load_task,
    save_task,
    delete_task,
    run_task,
    validate_task,
)
from ledger import Ledger
from session import SessionClosed
from settings import SETTINGS
from vision import list_templates, save_template, crop_from_screenshot

ROOT = Path(__file__).parent
RUNTIME_DIRS = ("screenshots", "templates", "tasks", "static", "data")


def ensure_runtime_dirs(root: Path | None = None) -> None:
    """Create directories StaticFiles and the ledger need.

    StaticFiles checks the directory at mount time, which is before the
    lifespan hook runs. A fresh clone has no screenshots/ and used to crash
    on import. Create the directories first.
    """

    base = ROOT if root is None else root
    for name in RUNTIME_DIRS:
        (base / name).mkdir(parents=True, exist_ok=True)


ensure_runtime_dirs()

dm = DeviceManager()
ledger = Ledger(ROOT / "data" / "ledger.jsonl", tz_name=SETTINGS.reset_tz, reset_hour=SETTINGS.reset_hour)

ws_clients: list[WebSocket] = []
task_status: dict[str, dict] = {}
running_task: str | None = None
stop_event = threading.Event()
loop: asyncio.AbstractEventLoop | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global loop
    loop = asyncio.get_running_loop()
    ensure_runtime_dirs()
    yield


app = FastAPI(lifespan=lifespan)
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
app.mount("/template_images", StaticFiles(directory=ROOT / "templates"), name="template_images")
app.mount("/screenshots", StaticFiles(directory=ROOT / "screenshots"), name="screenshots")
views = Jinja2Templates(directory=ROOT / "views")
app.include_router(agent_router)


def current_task() -> str | None:
    return running_task


app.state.dm = dm
app.state.ledger = ledger
app.state.session = dm.session
app.state.current_task = current_task


def broadcast_log(level: str, msg: str):
    ts = time.strftime("%H:%M:%S")
    data = json.dumps({"time": ts, "level": level, "msg": msg})
    if loop is None:
        return
    for ws in ws_clients[:]:
        try:
            asyncio.run_coroutine_threadsafe(ws.send_text(data), loop)
        except Exception:
            pass


app.state.log = broadcast_log


def page(request: Request, template: str, **extra):
    context = {"session": dm.session.status(), **extra}
    return views.TemplateResponse(request, template, context)


@app.head("/")
async def health():
    return Response(status_code=200)


@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request, session_error: str = ""):
    tasks = load_all_tasks()
    devices = dm.list_devices()
    current = dm.get_current()
    current_name = current.info().name if current else "No device"
    return page(
        request,
        "dashboard.html",
        tasks=tasks,
        devices=devices,
        current_device=current_name,
        current_device_connected=current is not None,
        task_status=task_status,
        running_task=running_task,
        templates=list_templates(),
        session_error=session_error,
        dpi_awareness=DPI_AWARENESS,
        input_mode=SETTINGS.input_mode,
    )


@app.post("/session/start")
async def start_session_form(
    game_ready: str = Form(""),
    account_ready: str = Form(""),
    user_started: str = Form(""),
    note: str = Form(""),
):
    try:
        dm.session.start(
            {
                "game_ready": game_ready == "1",
                "account_ready": account_ready == "1",
                "user_started": user_started == "1",
            },
            note=note,
        )
    except SessionClosed as exc:
        return RedirectResponse(f"/?session_error={quote(str(exc))}", status_code=303)
    broadcast_log("info", "Session started")
    return RedirectResponse("/", status_code=303)


@app.post("/session/stop")
async def stop_session_form():
    dm.session.stop()
    stop_event.set()
    broadcast_log("info", "Session stopped")
    return RedirectResponse("/", status_code=303)


@app.get("/ledger", response_class=HTMLResponse)
async def ledger_page(request: Request):
    clock = ledger.clock()
    entries = ledger.entries(clock["reset_day"])
    return page(request, "ledger.html", clock=clock, entries=list(reversed(entries)))


@app.post("/device")
async def set_device(device_id: str = Form(...)):
    dm.set_current(device_id)
    return RedirectResponse("/", status_code=303)


@app.post("/device/connect-gpg")
async def connect_gpg():
    try:
        result = dm.connect_adb()
        return JSONResponse({"status": "ok", "message": result})
    except Exception as exc:
        return JSONResponse({"status": "error", "message": str(exc)}, status_code=500)


@app.get("/devices")
async def list_devices_endpoint():
    devices = dm.list_devices()
    return JSONResponse([{"id": d.id, "name": d.name, "type": d.type} for d in devices])


@app.post("/tasks/{filename}/run")
async def run_task_endpoint(filename: str):
    global running_task
    if running_task:
        return JSONResponse({"status": "error", "message": f"Task already running: {running_task}"}, status_code=409)

    dev = dm.get_current()
    if not dev:
        return JSONResponse({"status": "error", "message": "No device connected"}, status_code=400)

    try:
        task = load_task(TASKS_DIR / filename)
    except Exception as exc:
        return JSONResponse({"status": "error", "message": str(exc)}, status_code=400)

    errors = validate_task(task)
    if errors:
        return JSONResponse({"status": "error", "message": "; ".join(errors)}, status_code=400)
    try:
        dev.require_session("task run")
    except SessionClosed as exc:
        return JSONResponse({"status": "error", "message": str(exc)}, status_code=403)
    if dev.input_needs_foreground():
        try:
            dev.ensure_active()
        except ForegroundRequired as exc:
            return JSONResponse({"status": "error", "message": str(exc)}, status_code=409)

    running_task = filename
    stop_event.clear()
    task_status[filename] = {"status": "running", "started": time.strftime("%H:%M:%S")}

    def worker():
        global running_task
        try:
            result = run_task(
                task,
                dev,
                log=broadcast_log,
                stop_flag=stop_event.is_set,
                ledger=ledger,
            )
            if result.status == "completed":
                task_status[filename] = {"status": "done", "finished": time.strftime("%H:%M:%S")}
            elif result.status == "stopped":
                task_status[filename] = {"status": "stopped", "finished": time.strftime("%H:%M:%S")}
            else:
                task_status[filename] = {"status": "error", "error": result.error}
        except Exception as exc:
            broadcast_log("error", str(exc))
            task_status[filename] = {"status": "error", "error": str(exc)}
        finally:
            running_task = None

    threading.Thread(target=worker, daemon=True).start()
    return JSONResponse({"status": "ok"})


@app.post("/tasks/stop")
async def stop_task():
    stop_event.set()
    return JSONResponse({"status": "ok"})


@app.get("/tasks/{filename}/edit", response_class=HTMLResponse)
async def edit_task(request: Request, filename: str):
    task = load_task(TASKS_DIR / filename)
    steps_json = json.dumps([step.to_dict() for step in task.steps])
    return page(
        request,
        "task_editor.html",
        task=task,
        filename=filename,
        templates=list_templates(),
        task_files=[path.name for path in sorted(TASKS_DIR.glob("*.yaml"))],
        is_new=False,
        steps_json=steps_json,
    )


@app.get("/tasks/new", response_class=HTMLResponse)
async def new_task(request: Request):
    return page(
        request,
        "task_editor.html",
        task=None,
        filename="",
        templates=list_templates(),
        task_files=[path.name for path in sorted(TASKS_DIR.glob("*.yaml"))],
        is_new=True,
    )


@app.post("/tasks/{filename}/save")
async def save_task_endpoint(filename: str, request: Request):
    data = await request.json()
    save_task(data, filename)
    return JSONResponse({"status": "ok"})


@app.post("/tasks/create")
async def create_task_endpoint(request: Request):
    data = await request.json()
    filename = data.get("filename", "").strip()
    if not filename:
        filename = data.get("name", "task").lower().replace(" ", "_") + ".yaml"
    if not filename.endswith(".yaml"):
        filename += ".yaml"
    save_task(data, filename)
    return JSONResponse({"status": "ok", "filename": filename})


@app.delete("/tasks/{filename}")
async def delete_task_endpoint(filename: str):
    delete_task(filename)
    return JSONResponse({"status": "ok"})


@app.get("/template-manager", response_class=HTMLResponse)
async def template_manager(request: Request):
    current = dm.get_current()
    return page(
        request,
        "template_mgr.html",
        templates=list_templates(),
        current_device=current.info().name if current else "No device",
    )


@app.post("/screenshot")
async def take_screenshot():
    try:
        dm.session.require("capture")
    except SessionClosed as exc:
        return JSONResponse({"status": "error", "message": str(exc)}, status_code=403)
    dev = dm.get_current()
    if not dev:
        return JSONResponse({"status": "error", "message": "No device"}, status_code=400)
    try:
        png = dev.screencap_png()
        encoded = base64.b64encode(png).decode()
        return JSONResponse({"status": "ok", "image": encoded, "size": len(png)})
    except SessionClosed as exc:
        return JSONResponse({"status": "error", "message": str(exc)}, status_code=403)
    except Exception as exc:
        return JSONResponse({"status": "error", "message": str(exc)}, status_code=500)


@app.post("/template/crop")
async def crop_template(request: Request):
    data = await request.json()
    png_b64 = data["image"]
    png_bytes = base64.b64decode(png_b64)
    x, y, w, h = int(data["x"]), int(data["y"]), int(data["w"]), int(data["h"])
    name = data["name"].strip()
    if not name.endswith(".png"):
        name += ".png"
    cropped = crop_from_screenshot(png_bytes, x, y, w, h)
    save_template(name, cropped)
    return JSONResponse({"status": "ok", "name": name})


@app.post("/template/upload")
async def upload_template(file: UploadFile = File(...)):
    content = await file.read()
    name = file.filename or "uploaded.png"
    save_template(name, content)
    return JSONResponse({"status": "ok", "name": name})


@app.delete("/template/{name}")
async def delete_template(name: str):
    path = ROOT / "templates" / name
    if path.exists():
        path.unlink()
    return JSONResponse({"status": "ok"})


@app.websocket("/ws/logs")
async def ws_logs(ws: WebSocket):
    await ws.accept()
    ws_clients.append(ws)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        if ws in ws_clients:
            ws_clients.remove(ws)


def listen_bind() -> tuple[str, int]:
    """Address for `python app.py`. Localhost unless WOS_HOST / WOS_PORT say otherwise."""

    import os

    host = os.environ.get("WOS_HOST", "127.0.0.1").strip() or "127.0.0.1"
    raw_port = os.environ.get("WOS_PORT", "8000").strip() or "8000"
    return host, int(raw_port)


if __name__ == "__main__":
    import uvicorn

    host, port = listen_bind()
    uvicorn.run("app:app", host=host, port=port)
