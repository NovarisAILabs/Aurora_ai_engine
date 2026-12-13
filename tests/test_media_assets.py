"""Regression tests for generated visuals embedded across artifact engines."""
import zipfile

from openpyxl import load_workbook
from PIL import Image
from pptx import Presentation as PptxPresentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from docx import Document as DocxDocument

from engines.image import ImageEngine
from engines.document import DocumentEngine
from engines.presentation import PresentationEngine
from engines.spreadsheet import SpreadsheetEngine
from engines.design import DesignEngine
from engines.code_app import CodeAppEngine


def install_fake_image_provider(monkeypatch, tmp_path):
    counter = {"value": 0}

    def fake_build(self, title, data, theme=None):
        counter["value"] += 1
        width = int((theme or {}).get("width", 320))
        height = int((theme or {}).get("height", 180))
        path = tmp_path / f"visual-{counter['value']}.png"
        Image.new("RGB", (width, height), (40, 100, 180)).save(path, format="PNG")
        return path

    monkeypatch.setattr(ImageEngine, "build", fake_build)


def test_document_embeds_section_image_in_docx(monkeypatch, tmp_path):
    install_fake_image_provider(monkeypatch, tmp_path)
    path = DocumentEngine().build("Visual Report", {
        "sections": [{"heading": "Overview", "image": {"prompt": "blue ocean", "caption": "Ocean view"}}]
    }, None)
    try:
        document = DocxDocument(path)
        assert len(document.inline_shapes) == 1
        assert "Ocean view" in [p.text for p in document.paragraphs]
    finally:
        import os
        os.unlink(path)


def test_presentation_embeds_slide_image(monkeypatch, tmp_path):
    install_fake_image_provider(monkeypatch, tmp_path)
    path = PresentationEngine().build("Visual Slides", {
        "slides": [{"title": "Overview", "bullets": ["First point"], "image": {"prompt": "blue ocean"}}]
    }, None)
    try:
        presentation = PptxPresentation(path)
        pictures = [shape for shape in presentation.slides[1].shapes if shape.shape_type == MSO_SHAPE_TYPE.PICTURE]
        assert len(pictures) == 1
    finally:
        import os
        os.unlink(path)


def test_spreadsheet_embeds_image_at_requested_cell(monkeypatch, tmp_path):
    install_fake_image_provider(monkeypatch, tmp_path)
    path = SpreadsheetEngine().build("Visual Data", {
        "rows": [{"category": "A", "value": 3}, {"category": "B", "value": 4}],
        "images": [{"prompt": "blue ocean", "cell": "D2"}],
    }, None)
    try:
        workbook = load_workbook(path)
        assert len(workbook["Data"]._images) == 1
        assert workbook["Data"]._images[0].anchor._from.col == 3
    finally:
        import os
        os.unlink(path)


def test_design_poster_uses_generated_background(monkeypatch, tmp_path):
    install_fake_image_provider(monkeypatch, tmp_path)
    path = DesignEngine().build("Ocean Poster", {
        "kind": "poster", "message": "Protect our oceans", "image_prompt": "blue ocean"
    }, None)
    try:
        with Image.open(path) as image:
            assert image.size == (1200, 675)
            assert image.format == "PNG"
    finally:
        import os
        os.unlink(path)


def test_code_project_packages_generated_image(monkeypatch, tmp_path):
    install_fake_image_provider(monkeypatch, tmp_path)
    path = CodeAppEngine().build("Visual App", {
        "files": [{"path": "index.html", "content": "<h1>Hello</h1>"}],
        "images": [{"prompt": "blue ocean", "path": "assets/ocean.png"}],
    })
    try:
        with zipfile.ZipFile(path) as archive:
            assert "assets/ocean.png" in archive.namelist()
            assert archive.read("assets/ocean.png").startswith(b"\x89PNG")
            assert archive.testzip() is None
    finally:
        path.unlink(missing_ok=True)
