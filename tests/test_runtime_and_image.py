"""Tests that run without FastAPI: runtime helpers and the image engine."""

import io
import os
import time
from pathlib import Path

import pytest
from PIL import Image

from core.runtime import RateLimiter, make_slug, purge_stale, resolve_output_dir
from engines.image import ImageEngine


def test_slug_is_filesystem_safe():
    assert make_slug("  Q3 Sales / 2026!! ") == "q3_sales_2026"
    assert make_slug("???") == "artifact"
    assert len(make_slug("a" * 500)) == 60


def test_output_dir_falls_back_when_not_writable(tmp_path):
    blocked = tmp_path / "file_not_dir"
    blocked.write_text("x")  # a file where a directory is expected -> mkdir fails
    chosen = resolve_output_dir(str(blocked / "generated"))
    assert chosen.is_dir()
    assert os.access(chosen, os.W_OK)


def test_purge_stale_removes_only_old_files(tmp_path):
    old, new = tmp_path / "old.png", tmp_path / "new.png"
    old.write_bytes(b"x")
    new.write_bytes(b"x")
    past = time.time() - 7200
    os.utime(old, (past, past))
    assert purge_stale(tmp_path, 3600) == 1
    assert not old.exists() and new.exists()


def test_rate_limiter_blocks_after_limit():
    limiter = RateLimiter(limit=2, window_seconds=60)
    assert limiter.allow("ip") and limiter.allow("ip")
    assert not limiter.allow("ip")
    assert limiter.allow("other")
    assert RateLimiter(limit=0).allow("anything")  # 0 disables limiting


@pytest.fixture()
def offline_engine(monkeypatch):
    engine = ImageEngine()
    for name in list(engine._providers):
        engine._providers[name] = lambda *a, **k: None
    return engine


def test_image_falls_back_to_labelled_png(offline_engine):
    path = offline_engine.build("amoeba", {"prompt": "glowing blue amoeba"}, {"width": 640, "height": 480})
    try:
        assert offline_engine.last_provider == "local-fallback"
        with Image.open(path) as img:
            assert img.format == "PNG" and img.size == (640, 480)
    finally:
        path.unlink(missing_ok=True)


def test_image_provider_jpeg_is_converted_to_real_png(offline_engine):
    buf = io.BytesIO()
    Image.new("RGB", (300, 300), (200, 30, 30)).save(buf, format="JPEG")
    jpeg = buf.getvalue()
    offline_engine._providers["pollinations"] = lambda *a, **k: jpeg
    path = offline_engine.build("x", {"prompt": "red square"}, None)
    try:
        assert offline_engine.last_provider == "pollinations"
        assert path.read_bytes()[:4] == b"\x89PNG"
    finally:
        path.unlink(missing_ok=True)


def test_image_garbage_from_provider_is_rejected(offline_engine):
    offline_engine._providers["pollinations"] = lambda *a, **k: b"<html>rate limited</html>" * 100
    path = offline_engine.build("x", {"prompt": "anything"}, None)
    try:
        assert offline_engine.last_provider == "local-fallback"
    finally:
        path.unlink(missing_ok=True)


def test_image_size_is_clamped_and_provider_errors_are_survived(offline_engine):
    def boom(*a, **k):
        raise RuntimeError("provider exploded")

    offline_engine._providers["pollinations"] = boom
    path = offline_engine.build("x", {"prompt": "p"}, {"width": 99999, "height": "abc"})
    try:
        with Image.open(path) as img:
            assert img.size == (ImageEngine.MAX_DIM, 1024)
    finally:
        path.unlink(missing_ok=True)


def test_provider_order_env(monkeypatch):
    engine = ImageEngine()
    monkeypatch.setenv("AURORA_IMAGE_PROVIDERS", "huggingface, nonsense ,pollinations")
    assert engine._provider_order() == ["huggingface", "pollinations"]
