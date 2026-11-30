from pathlib import Path

import cv2
import numpy as np

from vision import find_template, locate_template


def _template(path: Path) -> np.ndarray:
    rng = np.random.default_rng(7)
    pattern = rng.integers(0, 255, (24, 28, 3), dtype=np.uint8)
    pattern[0, :, :] = 0
    pattern[-1, :, :] = 255
    cv2.imwrite(str(path), pattern)
    return pattern


def test_finds_template_on_a_sample_image(tmp_path):
    pattern = _template(tmp_path / "claim.png")
    screen = np.full((120, 160, 3), 30, dtype=np.uint8)
    screen[40:64, 70:98] = pattern
    hit = find_template(screen, "claim.png", confidence=0.95, templates_dir=tmp_path)
    assert hit is not None
    assert hit.confidence >= 0.95
    assert hit.scale == 1.0
    assert hit.center == (70 + 14, 40 + 12)


def test_multi_scale_finds_a_resized_screen(tmp_path):
    # Low-frequency shapes survive a resize. Pixel noise does not, so this
    # sample is a drawn icon rather than random bytes.
    pattern = np.zeros((48, 48, 3), np.uint8)
    cv2.circle(pattern, (24, 24), 16, (255, 80, 40), -1)
    cv2.rectangle(pattern, (6, 6), (20, 22), (0, 255, 128), -1)
    cv2.line(pattern, (4, 40), (44, 10), (30, 30, 255), 3)
    cv2.imwrite(str(tmp_path / "shape.png"), pattern)
    screen = np.full((160, 180, 3), 30, np.uint8)
    screen[50:98, 60:108] = pattern
    scaled = cv2.resize(screen, None, fx=0.8, fy=0.8, interpolation=cv2.INTER_AREA)
    hit = find_template(scaled, "shape.png", confidence=0.8, templates_dir=tmp_path)
    assert hit is not None
    assert hit.scale != 1.0
    assert hit.confidence >= 0.8
    cx, cy = hit.center
    assert cx == pytest_approx((60 + 24) * 0.8, abs=6)
    assert cy == pytest_approx((50 + 24) * 0.8, abs=6)


def pytest_approx(value, abs):
    import pytest
    return pytest.approx(value, abs=abs)


def test_below_threshold_returns_none_but_locate_keeps_the_score(tmp_path):
    _template(tmp_path / "claim.png")
    screen = np.full((80, 80, 3), 12, dtype=np.uint8)
    assert find_template(screen, "claim.png", confidence=0.9, templates_dir=tmp_path) is None
    best = locate_template(screen, "claim.png", confidence=0.9, templates_dir=tmp_path)
    assert best is not None
    assert best.confidence < 0.9


def test_ignore_badge_matches_when_the_corner_changes(tmp_path):
    pattern = _template(tmp_path / "quest.png")
    pattern = pattern.copy()
    screen = np.full((100, 100, 3), 20, dtype=np.uint8)
    changed = pattern.copy()
    changed[:8, -8:] = 255
    screen[30:54, 20:48] = changed
    hit = find_template(
        screen, "quest.png", confidence=0.8, templates_dir=tmp_path, ignore_badge=True,
    )
    assert hit is not None
    assert abs(hit.x - 20) <= 2
    assert abs(hit.y - 30) <= 2


def test_real_mail_button_sample():
    root = Path(__file__).resolve().parents[1]
    template_path = root / "templates" / "mail_button.png"
    template = cv2.imread(str(template_path), cv2.IMREAD_COLOR)
    assert template is not None
    height, width = template.shape[:2]
    screen = np.full((height + 80, width + 90, 3), 25, dtype=np.uint8)
    screen[30:30 + height, 40:40 + width] = template
    hit = find_template(screen, "mail_button.png", confidence=0.95, templates_dir=root / "templates")
    assert hit is not None
    assert hit.center[0] == pytest_approx(40 + width / 2, abs=2)
    assert hit.center[1] == pytest_approx(30 + height / 2, abs=2)
