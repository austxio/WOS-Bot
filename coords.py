"""Client-area coordinate mapping.

Pixel coordinates are in the game client area, which is also the screenshot.
Normalized coordinates are 0..1 across that same area, so they survive a
resize. The screen point is the client point plus the client origin.

A DPI-aware process already receives physical pixels from GetClientRect and
ClientToScreen. Do not multiply those by DPI/96. Multiplying again is what
sends clicks to the wrong place on a scaled display.
"""

from __future__ import annotations

from dataclasses import dataclass


class CoordError(ValueError):
    """Coordinates do not fall inside the game client area."""


@dataclass(frozen=True)
class ClientArea:
    origin_x: int
    origin_y: int
    width: int
    height: int


@dataclass(frozen=True)
class MappedPoint:
    client_x: int
    client_y: int
    screen_x: int
    screen_y: int
    width: int
    height: int

    @property
    def normalized(self) -> tuple[float, float]:
        nx = 0.0 if self.width <= 1 else self.client_x / (self.width - 1)
        ny = 0.0 if self.height <= 1 else self.client_y / (self.height - 1)
        return nx, ny


def _finite(value, name: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise CoordError(f"{name} is not a number: {value!r}") from exc
    if number != number or number in (float("inf"), float("-inf")):
        raise CoordError(f"{name} is not finite: {value!r}")
    return number


def to_client_pixels(width: int, height: int, x, y, *, normalized: bool) -> tuple[int, int]:
    """Map a request point into client pixels.

    Normalized 0 is the first pixel and 1 is the last pixel. Pixel values are
    rounded and must land inside the client area.
    """

    if width <= 0 or height <= 0:
        raise CoordError(f"client area is empty ({width}x{height})")
    px = _finite(x, "x")
    py = _finite(y, "y")
    if normalized:
        if not 0.0 <= px <= 1.0 or not 0.0 <= py <= 1.0:
            raise CoordError(f"normalized coordinates must be within 0..1, got ({px}, {py})")
        cx = int(round(px * (width - 1))) if width > 1 else 0
        cy = int(round(py * (height - 1))) if height > 1 else 0
    else:
        cx = int(round(px))
        cy = int(round(py))
        if not (0 <= cx < width and 0 <= cy < height):
            raise CoordError(
                f"pixel coordinates ({cx}, {cy}) are outside the client area {width}x{height}"
            )
    return cx, cy


def map_point(area: ClientArea, x, y, *, normalized: bool = False) -> MappedPoint:
    cx, cy = to_client_pixels(area.width, area.height, x, y, normalized=normalized)
    return MappedPoint(
        client_x=cx,
        client_y=cy,
        screen_x=area.origin_x + cx,
        screen_y=area.origin_y + cy,
        width=area.width,
        height=area.height,
    )


def point_in_child_client(
    parent_origin: tuple[int, int],
    child_origin: tuple[int, int],
    parent_x: int,
    parent_y: int,
) -> tuple[int, int]:
    """Convert a parent-client point into a child window's client point.

    Both origins are physical screen pixels of each window's client (0, 0).
    """

    screen_x = parent_origin[0] + parent_x
    screen_y = parent_origin[1] + parent_y
    return screen_x - child_origin[0], screen_y - child_origin[1]


def absolute_mouse_coords(
    x: int,
    y: int,
    virtual_left: int,
    virtual_top: int,
    virtual_width: int,
    virtual_height: int,
) -> tuple[int, int]:
    """Map a physical screen point into SendInput's 0..65535 virtual desktop.

    SendInput absolute moves include monitors that sit left of or above the
    primary display, so the origin is the virtual screen, not (0, 0).
    """

    if virtual_width <= 1 or virtual_height <= 1:
        raise CoordError(f"virtual screen is empty ({virtual_width}x{virtual_height})")
    ax = int(round((x - virtual_left) * 65535 / (virtual_width - 1)))
    ay = int(round((y - virtual_top) * 65535 / (virtual_height - 1)))
    return max(0, min(65535, ax)), max(0, min(65535, ay))


def unaware_client_to_physical(
    logical_x: int,
    logical_y: int,
    logical_origin: tuple[int, int],
    dpi_scale: float,
) -> tuple[int, int]:
    """Conversion a DPI-unaware process would have to apply itself.

    The bot does not use this. It calls SetProcessDpiAwarenessContext so the
    rects it reads are already physical pixels. This function exists so the
    mistake (scaling an already-physical point) stays visible in tests.
    """

    if dpi_scale <= 0:
        raise CoordError(f"dpi scale must be positive, got {dpi_scale}")
    return (
        int(round(logical_origin[0] * dpi_scale)) + int(round(logical_x * dpi_scale)),
        int(round(logical_origin[1] * dpi_scale)) + int(round(logical_y * dpi_scale)),
    )
