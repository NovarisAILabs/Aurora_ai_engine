"""Failure-path cleanup tests for generated design and presentation artifacts."""

from pathlib import Path

import pytest
from PIL import Image
from pptx.presentation import Presentation as PresentationClass

from engines import design, presentation


def test_design_output_is_removed_when_png_save_fails(tmp_path, monkeypatch):
    output = tmp_path / "partial.png"
    output.write_bytes(b"partial")
    monkeypatch.setattr(design.Validator, "temp_path", lambda suffix: str(output))

    def fail_save(self, *args, **kwargs):
        raise OSError("simulated disk write failure")

    monkeypatch.setattr(Image.Image, "save", fail_save)
    with pytest.raises(OSError, match="simulated disk write failure"):
        design.DesignEngine().build(
            "Cleanup test",
            {"kind": "banner", "message": "Hello"},
            None,
        )
    assert not output.exists()


def test_presentation_output_is_removed_when_pptx_save_fails(tmp_path, monkeypatch):
    output = tmp_path / "partial.pptx"
    output.write_bytes(b"partial")
    monkeypatch.setattr(presentation.Validator, "temp_path", lambda suffix: str(output))

    def fail_save(self, *args, **kwargs):
        raise OSError("simulated presentation write failure")

    monkeypatch.setattr(PresentationClass, "save", fail_save)
    with pytest.raises(OSError, match="simulated presentation write failure"):
        presentation.PresentationEngine().build(
            "Cleanup test",
            {"slides": [{"title": "Slide one", "bullets": ["Hello"]}]},
            None,
        )
    assert not output.exists()
