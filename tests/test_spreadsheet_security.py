"""Regression tests for spreadsheet cell safety and media anchors."""

from pathlib import Path

import pytest
from openpyxl import load_workbook
from PIL import Image

from core.validator import ValidationError
from engines import spreadsheet


def test_untrusted_value_cells_are_written_as_text(tmp_path):
    output = spreadsheet.SpreadsheetEngine().build(
        "Imported data",
        {"rows": [
            {"category": "Normal", "value": 12},
            {"category": "Imported", "value": "=HYPERLINK(\"https://example.invalid\",\"open\")"},
        ]},
        None,
    )
    try:
        workbook = load_workbook(output, data_only=False)
        sheet = workbook["Data"]
        assert sheet["B3"].value == 12
        assert sheet["B4"].value.startswith("'=")
        assert sheet["B4"].data_type == "s"
    finally:
        Path(output).unlink(missing_ok=True)


def test_invalid_image_anchor_is_rejected_and_temp_image_cleaned(tmp_path, monkeypatch):
    generated = tmp_path / "generated.png"
    Image.new("RGB", (64, 64), "navy").save(generated)

    def fake_build(*args, **kwargs):
        return generated

    monkeypatch.setattr(spreadsheet, "build_image_asset", fake_build)
    with pytest.raises(ValidationError, match="Invalid spreadsheet image anchor"):
        spreadsheet.SpreadsheetEngine().build(
            "Bad image anchor",
            {"rows": [{"category": "A", "value": 1}],
             "images": [{"prompt": "sample", "cell": "not-a-cell"}]},
            None,
        )
    assert not generated.exists()
