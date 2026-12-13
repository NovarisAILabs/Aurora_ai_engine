"""Tests for reusable media references and truthful inspection output."""
import time

import pytest
from PIL import Image

from core import media_intelligence as media
from core.validator import ValidationError


def test_image_upload_returns_opaque_reference_and_inspection(tmp_path, monkeypatch):
    monkeypatch.setattr(media, "MEDIA_DIR", tmp_path)
    from io import BytesIO
    buffer = BytesIO()
    Image.new("RGB", (320, 180), (20, 80, 140)).save(buffer, format="PNG")
    record = media.store_media(buffer.getvalue(), "reference.png", "image/png")

    assert len(record["media_ref"]) == 32
    assert (tmp_path / f"{record['media_ref']}.json").is_file()
    assert record["path"].startswith(str(tmp_path))
    result = media.inspect_media(record["media_ref"])
    assert result["kind"] == "image"
    assert result["width"] == 320
    assert result["height"] == 180
    assert result["analysis_level"] == "metadata"
    assert "description" not in result


def test_media_reference_enforces_kind_and_expiry(tmp_path, monkeypatch):
    monkeypatch.setattr(media, "MEDIA_DIR", tmp_path)
    from io import BytesIO
    buffer = BytesIO()
    Image.new("RGB", (80, 80), "navy").save(buffer, format="PNG")
    record = media.store_media(buffer.getvalue(), "source.png")
    with pytest.raises(ValidationError, match="requires a video"):
        media.resolve_media_ref(record["media_ref"], expected_kind="video")

    metadata = tmp_path / f"{record['media_ref']}.json"
    payload = __import__("json").loads(metadata.read_text())
    payload["created_at"] = int(time.time()) - 7 * 60 * 60
    metadata.write_text(__import__("json").dumps(payload))
    with pytest.raises(ValidationError, match="expired"):
        media.resolve_media_ref(record["media_ref"])


def test_media_upload_rejects_unsupported_and_oversized_files():
    with pytest.raises(ValidationError, match="Unsupported media"):
        media.store_media(b"not media", "notes.txt")
    with pytest.raises(ValidationError, match="20 MB"):
        media.store_media(b"x" * (media.MAX_UPLOAD_BYTES + 1), "oversized.png")
