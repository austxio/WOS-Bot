import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.staticfiles import StaticFiles

from app import RUNTIME_DIRS, ensure_runtime_dirs, listen_bind


def test_listen_bind_defaults_to_localhost(monkeypatch):
    monkeypatch.delenv("WOS_HOST", raising=False)
    monkeypatch.delenv("WOS_PORT", raising=False)
    assert listen_bind() == ("127.0.0.1", 8000)
    monkeypatch.setenv("WOS_HOST", "0.0.0.0")
    monkeypatch.setenv("WOS_PORT", "9000")
    assert listen_bind() == ("0.0.0.0", 9000)


def test_staticfiles_requires_the_directory_first(tmp_path):
    missing = tmp_path / "screenshots"
    with pytest.raises(RuntimeError):
        StaticFiles(directory=missing)
    ensure_runtime_dirs(tmp_path)
    for name in RUNTIME_DIRS:
        assert (tmp_path / name).is_dir()
    StaticFiles(directory=tmp_path / "screenshots")


def test_import_creates_screenshots_when_the_clone_has_none():
    root = Path(__file__).resolve().parents[1]
    code = (
        "import shutil; from pathlib import Path; "
        f"p = Path({str(root)!r}) / 'screenshots'; "
        "shutil.rmtree(p, ignore_errors=True); "
        "import app; "
        "assert (Path(app.ROOT) / 'screenshots').is_dir(); "
        "assert (Path(app.ROOT) / 'data').is_dir(); "
        "print('ok')"
    )
    result = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert "ok" in result.stdout
    assert (root / "screenshots").is_dir()
