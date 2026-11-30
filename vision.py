import cv2
import numpy as np
from functools import lru_cache
from pathlib import Path
from dataclasses import dataclass

TEMPLATES_DIR = Path(__file__).parent / "templates"

# Scale 1.0 is always tried first and returned immediately when it is already
# confident, so an unchanged window stays as fast as a single match. Other
# scales cover the game window being resized.
DEFAULT_SCALES: tuple[float, ...] = (
    1.0,
    0.95,
    1.05,
    0.9,
    1.1,
    0.85,
    1.15,
    0.75,
    1.25,
    0.65,
    1.35,
    0.55,
    1.5,
)


@dataclass
class MatchResult:
    x: int
    y: int
    w: int
    h: int
    confidence: float
    scale: float = 1.0

    @property
    def center(self) -> tuple[int, int]:
        return self.x + self.w // 2, self.y + self.h // 2

    def to_dict(self) -> dict:
        cx, cy = self.center
        return {
            "x": self.x,
            "y": self.y,
            "w": self.w,
            "h": self.h,
            "center_x": cx,
            "center_y": cy,
            "confidence": self.confidence,
            "scale": self.scale,
        }


def screenshot_to_cv(png_bytes: bytes) -> np.ndarray:
    arr = np.frombuffer(png_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("Failed to decode screenshot")
    return img


@lru_cache(maxsize=64)
def _load_template(path: str, mtime_ns: int) -> np.ndarray:
    img = cv2.imread(path, cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError(f"Failed to load template: {path}")
    return img


def _get_template(tpl_path: Path) -> np.ndarray:
    if not tpl_path.is_file():
        raise FileNotFoundError(f"Template not found: {tpl_path}")
    mtime = tpl_path.stat().st_mtime_ns
    return _load_template(str(tpl_path), mtime)


def _prepare(template: np.ndarray, ignore_badge: bool) -> tuple[np.ndarray, int, int, int, int]:
    """Return the image to match, its offset inside the original, and the full size.

    ignore_badge keeps the bottom-left 65%. Notification badges sit on the
    top-right, so they are outside the crop. The offset puts the match back
    onto the full template's top-left.
    """

    full_h, full_w = template.shape[:2]
    if not ignore_badge:
        return template, 0, 0, full_w, full_h
    crop_h = max(1, int(full_h * 0.65))
    crop_w = max(1, int(full_w * 0.65))
    cropped = template[full_h - crop_h:full_h, 0:crop_w]
    return cropped, 0, full_h - crop_h, full_w, full_h


def _match_scaled(
    screenshot: np.ndarray,
    template: np.ndarray,
    scale: float,
    offset_x: int,
    offset_y: int,
    full_w: int,
    full_h: int,
) -> MatchResult | None:
    base_h, base_w = template.shape[:2]
    if scale == 1.0:
        scaled = template
        width, height = base_w, base_h
    else:
        width = max(1, int(round(base_w * scale)))
        height = max(1, int(round(base_h * scale)))
        if width < 8 or height < 8:
            return None
        interpolation = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_CUBIC
        scaled = cv2.resize(template, (width, height), interpolation=interpolation)
    screen_h, screen_w = screenshot.shape[:2]
    if width > screen_w or height > screen_h:
        return None
    result = cv2.matchTemplate(screenshot, scaled, cv2.TM_CCOEFF_NORMED)
    _, max_val, _, max_loc = cv2.minMaxLoc(result)
    return MatchResult(
        x=int(max_loc[0] - round(offset_x * scale)),
        y=int(max_loc[1] - round(offset_y * scale)),
        w=max(1, int(round(full_w * scale))),
        h=max(1, int(round(full_h * scale))),
        confidence=round(float(max_val), 4),
        scale=round(float(scale), 4),
    )


def _better(candidate: MatchResult, best: MatchResult | None) -> bool:
    if best is None:
        return True
    if candidate.confidence > best.confidence + 1e-6:
        return True
    if abs(candidate.confidence - best.confidence) <= 1e-6 and abs(candidate.scale - 1.0) < abs(best.scale - 1.0):
        return True
    return False


def locate_template(
    screenshot: np.ndarray | bytes,
    template_name: str,
    confidence: float = 0.8,
    templates_dir: Path | None = None,
    ignore_badge: bool = False,
    multi_scale: bool = True,
    scales: tuple[float, ...] | None = None,
) -> MatchResult | None:
    """Best match across scales. The confidence may be below the threshold.

    None means the template could not be compared (it does not fit at any
    scale), not that the score was low.
    """

    if isinstance(screenshot, bytes):
        screenshot = screenshot_to_cv(screenshot)
    if not template_name:
        raise FileNotFoundError("Template name is empty")
    directory = TEMPLATES_DIR if templates_dir is None else templates_dir
    raw = _get_template(directory / template_name)
    template, offset_x, offset_y, full_w, full_h = _prepare(raw, ignore_badge)

    chosen = tuple(scales) if scales is not None else DEFAULT_SCALES
    if not multi_scale:
        chosen = (1.0,)
    screen_h, screen_w = screenshot.shape[:2]
    base_h, base_w = template.shape[:2]
    if base_w > screen_w or base_h > screen_h:
        fit = min(screen_w / base_w, screen_h / base_h) * 0.9
        if fit > 0 and all(abs(fit - scale) > 0.02 for scale in chosen):
            chosen = chosen + (fit,)

    best: MatchResult | None = None
    for scale in chosen:
        hit = _match_scaled(screenshot, template, scale, offset_x, offset_y, full_w, full_h)
        if hit is None:
            continue
        if (
            scale == 1.0
            and hit.confidence >= confidence
            and (best is None or hit.confidence >= best.confidence)
        ):
            return hit
        if _better(hit, best):
            best = hit
    return best


def find_template(
    screenshot: np.ndarray | bytes,
    template_name: str,
    confidence: float = 0.8,
    templates_dir: Path | None = None,
    ignore_badge: bool = False,
    multi_scale: bool = True,
) -> MatchResult | None:
    hit = locate_template(
        screenshot,
        template_name,
        confidence=confidence,
        templates_dir=templates_dir,
        ignore_badge=ignore_badge,
        multi_scale=multi_scale,
    )
    if hit and hit.confidence >= confidence:
        return hit
    return None


def find_all_templates(
    screenshot: np.ndarray | bytes,
    template_name: str,
    confidence: float = 0.8,
    templates_dir: Path | None = None,
    max_results: int = 10,
) -> list[MatchResult]:
    if isinstance(screenshot, bytes):
        screenshot = screenshot_to_cv(screenshot)

    directory = TEMPLATES_DIR if templates_dir is None else templates_dir
    template = _get_template(directory / template_name)
    th, tw = template.shape[:2]
    if tw > screenshot.shape[1] or th > screenshot.shape[0]:
        return []
    result = cv2.matchTemplate(screenshot, template, cv2.TM_CCOEFF_NORMED)

    matches = []
    result_copy = result.copy()
    for _ in range(max_results):
        _, max_val, _, max_loc = cv2.minMaxLoc(result_copy)
        if max_val < confidence:
            break
        matches.append(MatchResult(
            x=max_loc[0], y=max_loc[1], w=tw, h=th, confidence=round(float(max_val), 4),
        ))
        x, y = max_loc
        cv2.rectangle(
            result_copy,
            (max(0, x - tw // 2), max(0, y - th // 2)),
            (x + tw // 2, y + th // 2),
            0,
            -1,
        )

    return matches


def list_templates(templates_dir: Path | None = None) -> list[str]:
    directory = TEMPLATES_DIR if templates_dir is None else templates_dir
    if not directory.exists():
        return []
    return sorted(p.name for p in directory.iterdir() if p.suffix.lower() in (".png", ".jpg", ".jpeg"))


def save_template(name: str, image_bytes: bytes, templates_dir: Path | None = None) -> Path:
    directory = TEMPLATES_DIR if templates_dir is None else templates_dir
    directory.mkdir(parents=True, exist_ok=True)
    p = directory / name
    p.write_bytes(image_bytes)
    _load_template.cache_clear()
    return p


def crop_from_screenshot(png_bytes: bytes, x: int, y: int, w: int, h: int) -> bytes:
    img = screenshot_to_cv(png_bytes)
    cropped = img[y:y + h, x:x + w]
    ok, buf = cv2.imencode(".png", cropped)
    if not ok:
        raise ValueError("Failed to encode cropped template")
    return buf.tobytes()
