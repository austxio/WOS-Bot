"""JSON control surface for an external agent.

Coordinates are in the game client area (the screenshot). Pass
`normalized: true` to use 0..1 of that area instead of pixels. Capture and
input stay refused until the user starts a session.
"""

from __future__ import annotations

import base64

import cv2
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field

from coords import CoordError, map_point
from ledger import LEDGER_STATES, LedgerError
from session import SessionClosed
from settings import SETTINGS
from device import DPI_AWARENESS, ForegroundRequired
from vision import locate_template

router = APIRouter(prefix="/agent", tags=["agent"])


class TapBody(BaseModel):
    x: float
    y: float
    normalized: bool = False


class SwipeBody(BaseModel):
    x1: float
    y1: float
    x2: float
    y2: float
    normalized: bool = False
    duration_ms: int = 300


class TypeBody(BaseModel):
    text: str


class FindBody(BaseModel):
    template: str
    confidence: float = 0.8
    ignore_badge: bool = False
    multi_scale: bool = True


class SettingsBody(BaseModel):
    input_mode: str | None = None


class SessionBody(BaseModel):
    game_ready: bool = False
    account_ready: bool = False
    user_started: bool = False
    note: str = ""


class LedgerBody(BaseModel):
    surface: str
    workflow: str
    target: str
    action: str
    state: str
    verified: bool = False
    evidence: dict = Field(default_factory=dict)
    detail: str = ""


class DecideBody(BaseModel):
    surface: str
    workflow: str
    target: str
    confirm_available: bool = False


def _fail(status: int, message: str, **extra) -> JSONResponse:
    return JSONResponse({"ok": False, "error": message, **extra}, status_code=status)


def _device(request: Request):
    device = request.app.state.dm.get_current()
    if device is None:
        return None
    return device


def _guard_session(request: Request, operation: str):
    try:
        request.app.state.session.require(operation)
    except SessionClosed as exc:
        return _fail(403, str(exc), session=request.app.state.session.status())
    return None


def _busy(request: Request):
    current = request.app.state.current_task()
    if current:
        return _fail(409, f"a task is running: {current}")
    return None


def _area_or_error(device):
    try:
        return device.client_area(), None
    except SessionClosed as exc:
        return None, exc
    except Exception as exc:
        return None, exc


@router.get("/status")
async def status(request: Request):
    session = request.app.state.session.status()
    body = {
        "ok": True,
        "session": session,
        "settings": SETTINGS.as_dict(),
        "dpi_awareness": DPI_AWARENESS,
        "ledger": request.app.state.ledger.clock(),
        "running_task": request.app.state.current_task(),
        "device": None,
    }
    # Do not inspect the game until a session is open.
    if session["active"]:
        device = _device(request)
        if device is not None:
            info = device.info()
            body["device"] = {
                "id": info.id,
                "name": info.name,
                "type": info.type,
                "connected": info.connected,
                "input_needs_foreground": device.input_needs_foreground(),
                "last_delivery": device.last_delivery,
            }
    return body


@router.get("/session")
async def session_status(request: Request):
    return {"ok": True, "session": request.app.state.session.status()}


@router.post("/session/start")
async def session_start(body: SessionBody, request: Request):
    try:
        request.app.state.session.start(
            {
                "game_ready": body.game_ready,
                "account_ready": body.account_ready,
                "user_started": body.user_started,
            },
            note=body.note,
        )
    except SessionClosed as exc:
        return _fail(400, str(exc), session=request.app.state.session.status())
    request.app.state.log("info", "Session started")
    return {"ok": True, "session": request.app.state.session.status()}


@router.post("/session/stop")
async def session_stop(request: Request):
    request.app.state.session.stop()
    request.app.state.log("info", "Session stopped")
    return {"ok": True, "session": request.app.state.session.status()}


@router.post("/settings")
async def update_settings(body: SettingsBody):
    if body.input_mode is None:
        return {"ok": True, "settings": SETTINGS.as_dict()}
    try:
        SETTINGS.set_input_mode(body.input_mode)
    except ValueError as exc:
        return _fail(400, str(exc))
    return {"ok": True, "settings": SETTINGS.as_dict()}


@router.get("/screenshot")
async def screenshot(request: Request, format: str = "json"):
    blocked = _guard_session(request, "capture")
    if blocked:
        return blocked
    device = _device(request)
    if device is None:
        return _fail(400, "No device connected")
    try:
        image, area = device.capture_frame()
        ok, buf = cv2.imencode(".png", image)
        if not ok:
            return _fail(500, "failed to encode screenshot")
        png = buf.tobytes()
    except SessionClosed as exc:
        return _fail(403, str(exc), session=request.app.state.session.status())
    except Exception as exc:
        return _fail(500, str(exc))

    height, width = image.shape[:2]
    headers = {
        "X-Client-Width": str(width),
        "X-Client-Height": str(height),
        "X-Client-Origin-X": str(area.origin_x),
        "X-Client-Origin-Y": str(area.origin_y),
    }
    if format == "png":
        return Response(content=png, media_type="image/png", headers=headers)
    return {
        "ok": True,
        "width": width,
        "height": height,
        "origin_x": area.origin_x,
        "origin_y": area.origin_y,
        "byte_size": len(png),
        "image_base64": base64.b64encode(png).decode("ascii"),
    }


@router.post("/tap")
async def tap(body: TapBody, request: Request):
    blocked = _guard_session(request, "input")
    if blocked:
        return blocked
    busy = _busy(request)
    if busy:
        return busy
    device = _device(request)
    if device is None:
        return _fail(400, "No device connected")
    try:
        area = device.client_area()
        point = map_point(area, body.x, body.y, normalized=body.normalized)
        device.tap(point.client_x, point.client_y)
    except CoordError as exc:
        return _fail(400, str(exc))
    except SessionClosed as exc:
        return _fail(403, str(exc), session=request.app.state.session.status())
    except ForegroundRequired as exc:
        return _fail(409, str(exc))
    except Exception as exc:
        return _fail(500, str(exc))
    nx, ny = point.normalized
    request.app.state.log("info", f"Agent tap client ({point.client_x}, {point.client_y})")
    return {
        "ok": True,
        "client": {"x": point.client_x, "y": point.client_y},
        "screen": {"x": point.screen_x, "y": point.screen_y},
        "normalized": {"x": round(nx, 4), "y": round(ny, 4)},
        "width": point.width,
        "height": point.height,
        "input_mode": SETTINGS.input_mode,
        "delivered_by": getattr(device, "last_delivery", ""),
    }


@router.post("/swipe")
async def swipe(body: SwipeBody, request: Request):
    blocked = _guard_session(request, "input")
    if blocked:
        return blocked
    busy = _busy(request)
    if busy:
        return busy
    if not 1 <= body.duration_ms <= 10000:
        return _fail(400, "duration_ms must be between 1 and 10000")
    device = _device(request)
    if device is None:
        return _fail(400, "No device connected")
    try:
        area = device.client_area()
        start = map_point(area, body.x1, body.y1, normalized=body.normalized)
        end = map_point(area, body.x2, body.y2, normalized=body.normalized)
        device.swipe(start.client_x, start.client_y, end.client_x, end.client_y, body.duration_ms)
    except CoordError as exc:
        return _fail(400, str(exc))
    except SessionClosed as exc:
        return _fail(403, str(exc), session=request.app.state.session.status())
    except ForegroundRequired as exc:
        return _fail(409, str(exc))
    except Exception as exc:
        return _fail(500, str(exc))
    request.app.state.log(
        "info",
        f"Agent swipe ({start.client_x},{start.client_y}) -> ({end.client_x},{end.client_y})",
    )
    return {
        "ok": True,
        "start": {"x": start.client_x, "y": start.client_y},
        "end": {"x": end.client_x, "y": end.client_y},
        "screen_start": {"x": start.screen_x, "y": start.screen_y},
        "screen_end": {"x": end.screen_x, "y": end.screen_y},
        "duration_ms": body.duration_ms,
        "width": area.width,
        "height": area.height,
        "delivered_by": getattr(device, "last_delivery", ""),
    }


@router.post("/back")
async def back(request: Request):
    blocked = _guard_session(request, "input")
    if blocked:
        return blocked
    busy = _busy(request)
    if busy:
        return busy
    device = _device(request)
    if device is None:
        return _fail(400, "No device connected")
    try:
        device.press_back()
    except SessionClosed as exc:
        return _fail(403, str(exc), session=request.app.state.session.status())
    except ForegroundRequired as exc:
        return _fail(409, str(exc))
    except Exception as exc:
        return _fail(500, str(exc))
    request.app.state.log("info", "Agent back")
    return {"ok": True, "delivered_by": getattr(device, "last_delivery", "")}


@router.post("/type")
async def type_text(body: TypeBody, request: Request):
    blocked = _guard_session(request, "input")
    if blocked:
        return blocked
    busy = _busy(request)
    if busy:
        return busy
    if body.text == "":
        return _fail(400, "text is empty")
    device = _device(request)
    if device is None:
        return _fail(400, "No device connected")
    try:
        device.type_text(body.text)
    except SessionClosed as exc:
        return _fail(403, str(exc), session=request.app.state.session.status())
    except ForegroundRequired as exc:
        return _fail(409, str(exc))
    except Exception as exc:
        return _fail(500, str(exc))
    request.app.state.log("info", f"Agent type {len(body.text)} characters")
    return {"ok": True, "length": len(body.text), "delivered_by": getattr(device, "last_delivery", "")}


@router.post("/find")
async def find(body: FindBody, request: Request):
    blocked = _guard_session(request, "capture")
    if blocked:
        return blocked
    if not _safe_template(body.template):
        return _fail(400, "template name must be a file name, not a path")
    device = _device(request)
    if device is None:
        return _fail(400, "No device connected")
    try:
        image, area = device.capture_frame()
        located = locate_template(
            image,
            body.template,
            confidence=body.confidence,
            ignore_badge=body.ignore_badge,
            multi_scale=body.multi_scale,
        )
    except FileNotFoundError as exc:
        return _fail(404, str(exc))
    except SessionClosed as exc:
        return _fail(403, str(exc), session=request.app.state.session.status())
    except Exception as exc:
        return _fail(500, str(exc))

    height, width = image.shape[:2]
    payload = {
        "ok": True,
        "found": False,
        "template": body.template,
        "threshold": body.confidence,
        "width": width,
        "height": height,
        "origin_x": area.origin_x,
        "origin_y": area.origin_y,
    }
    if located is None:
        payload["best_confidence"] = None
        return payload
    hit = located.to_dict()
    payload.update(hit)
    payload["found"] = located.confidence >= body.confidence
    payload["best_confidence"] = located.confidence
    payload["best_scale"] = located.scale
    if width > 1 and height > 1:
        payload["normalized"] = {
            "x": round(hit["center_x"] / (width - 1), 4),
            "y": round(hit["center_y"] / (height - 1), 4),
        }
    return payload


@router.get("/ledger")
async def ledger_list(request: Request, reset_day: str | None = None):
    book = request.app.state.ledger
    try:
        entries = book.entries(reset_day)
    except Exception as exc:
        return _fail(400, str(exc))
    clock = book.clock()
    if reset_day:
        clock["reset_day"] = reset_day
    return {
        "ok": True,
        **clock,
        "count": len(entries),
        "entries": [entry.to_dict() for entry in entries],
    }


@router.post("/ledger")
async def ledger_add(body: LedgerBody, request: Request):
    if body.state not in LEDGER_STATES:
        allowed = ", ".join(LEDGER_STATES)
        return _fail(400, f"state must be one of: {allowed}")
    try:
        entry = request.app.state.ledger.record(
            surface=body.surface,
            workflow=body.workflow,
            target=body.target,
            action=body.action,
            state=body.state,
            verified=body.verified,
            evidence=body.evidence,
            detail=body.detail,
        )
    except LedgerError as exc:
        return _fail(400, str(exc))
    return {"ok": True, "entry": entry.to_dict()}


@router.post("/ledger/decide")
async def ledger_decide(body: DecideBody, request: Request):
    try:
        decision = request.app.state.ledger.decide(
            body.surface,
            body.workflow,
            body.target,
            confirm_available=body.confirm_available,
        )
    except LedgerError as exc:
        return _fail(400, str(exc))
    return {"ok": True, **decision}


def _safe_template(name: str) -> bool:
    if not name or name.startswith("."):
        return False
    if "/" in name or "\\" in name or ".." in name:
        return False
    return True
