"""Regression coverage for advanced image and video composition."""
from pathlib import Path

import pytest
from PIL import Image
from docx import Document as WordDocument
from pptx import Presentation

from engines import document, presentation, video


def _fake_image(tmp_path):
    path = tmp_path / "visual.png"
    Image.new("RGB", (320, 180), "navy").save(path)
    return path


def test_document_embeds_multiple_section_images(tmp_path, monkeypatch):
    image_path = _fake_image(tmp_path)
    calls = []

    def fake_build(spec, title, width, height, allow_paid_inference=False):
        calls.append(spec)
        generated = tmp_path / f"generated-{len(calls)}.png"
        Image.new("RGB", (320, 180), "navy").save(generated)
        return generated

    monkeypatch.setattr(document, "build_image_asset", fake_build)
    output = document.DocumentEngine().build(
        "Image report",
        {"sections": [{"heading": "Gallery", "paragraphs": ["Intro"], "images": [
            {"prompt": "first", "caption": "First"}, {"prompt": "second", "caption": "Second"}
        ]}]},
        None,
    )
    try:
        parsed = WordDocument(output)
        assert len(calls) == 2
        assert len(parsed.inline_shapes) == 2
    finally:
        Path(output).unlink(missing_ok=True)


def test_presentation_embeds_four_images_in_grid(tmp_path, monkeypatch):
    image_path = _fake_image(tmp_path)
    calls = []

    def fake_build(spec, title, width, height, allow_paid_inference=False):
        calls.append(spec)
        generated = tmp_path / f"generated-{len(calls)}.png"
        Image.new("RGB", (320, 180), "navy").save(generated)
        return generated

    monkeypatch.setattr(presentation, "build_image_asset", fake_build)
    output = presentation.PresentationEngine().build(
        "Visual deck",
        {"slides": [{"title": "Gallery", "bullets": ["Four visuals"], "images": [
            {"prompt": "one"}, {"prompt": "two"}, {"prompt": "three"}, {"prompt": "four"}
        ]}]},
        None,
    )
    try:
        deck = Presentation(output)
        pictures = [shape for shape in deck.slides[1].shapes if shape.shape_type == 13]
        assert len(calls) == 4
        assert len(pictures) == 4
    finally:
        Path(output).unlink(missing_ok=True)


def test_presentation_rejects_more_than_four_images():
    with pytest.raises(Exception, match="at most four images"):
        presentation.PresentationEngine().build(
            "Too many visuals",
            {"slides": [{"title": "Gallery", "bullets": ["x"], "images": [
                {"prompt": str(index)} for index in range(5)
            ]}]},
            None,
        )


def test_video_scene_overlay_creates_valid_png(tmp_path):
    source = _fake_image(tmp_path)
    overlay = video.VideoEngine._make_scene_overlay(source, "AURORA advanced scene caption")
    try:
        with Image.open(overlay) as rendered:
            assert rendered.format == "PNG"
            assert rendered.size == (320, 180)
    finally:
        overlay.unlink(missing_ok=True)



def test_pdf_embeds_multiple_section_images(tmp_path, monkeypatch):
    calls = []

    def fake_build(spec, title, width, height, allow_paid_inference=False):
        calls.append(spec)
        generated = tmp_path / f"pdf-image-{len(calls)}.png"
        Image.new("RGB", (320, 180), "navy").save(generated)
        return generated

    monkeypatch.setattr(document, "build_image_asset", fake_build)
    output = document.DocumentEngine().build(
        "PDF image report",
        {"format": "pdf", "sections": [{
            "heading": "Gallery",
            "images": [
                {"prompt": "first image", "caption": "First visual"},
                {"prompt": "second image", "caption": "Second visual"},
            ],
        }]},
        None,
    )
    try:
        assert len(calls) == 2
        assert Path(output).read_bytes().startswith(b"%PDF-")
    finally:
        Path(output).unlink(missing_ok=True)
        assert all(not (tmp_path / f"pdf-image-{index}.png").exists() for index in (1, 2))


def test_pdf_preserves_legacy_single_image_field(tmp_path, monkeypatch):
    calls = []

    def fake_build(spec, title, width, height, allow_paid_inference=False):
        calls.append(spec)
        generated = tmp_path / "legacy-pdf-image.png"
        Image.new("RGB", (320, 180), "navy").save(generated)
        return generated

    monkeypatch.setattr(document, "build_image_asset", fake_build)
    output = document.DocumentEngine().build(
        "Legacy PDF image",
        {"format": "pdf", "sections": [{
            "heading": "Legacy",
            "image_prompt": "single existing image",
        }]},
        None,
    )
    try:
        assert calls == ["single existing image"]
        assert Path(output).read_bytes().startswith(b"%PDF-")
    finally:
        Path(output).unlink(missing_ok=True)
