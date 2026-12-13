"""Regression tests for image embedding in presentation slides."""

from pathlib import Path

import pytest
from PIL import Image
from pptx import Presentation

from engines import presentation


@pytest.mark.parametrize("allow_paid", [False, True])
def test_presentation_embeds_slide_image_and_forwards_approval(tmp_path, monkeypatch, allow_paid):
    generated = tmp_path / "slide-image.png"
    Image.new("RGB", (64, 64), "navy").save(generated)
    calls = []

    def fake_build_image_asset(spec, title, width, height, allow_paid_inference=False):
        calls.append({
            "spec": spec,
            "title": title,
            "width": width,
            "height": height,
            "allow_paid_inference": allow_paid_inference,
        })
        return generated

    monkeypatch.setattr(presentation, "build_image_asset", fake_build_image_asset)

    artifact = presentation.PresentationEngine().build(
        "Image-enabled presentation",
        {
            "allow_paid_inference": allow_paid,
            "slides": [{
                "title": "Visual slide",
                "bullets": ["A real image is embedded."],
                "image": {"prompt": "A simple blue geometric illustration", "caption": "Smoke-test visual"},
            }],
        },
        None,
    )
    try:
        deck = Presentation(artifact)
        assert len(deck.slides) == 2
        assert any(shape.shape_type == 13 for shape in deck.slides[1].shapes)
        assert calls and calls[0]["allow_paid_inference"] is allow_paid
        assert calls[0]["width"] == 1280
        assert calls[0]["height"] == 720
    finally:
        Path(artifact).unlink(missing_ok=True)
