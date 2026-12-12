"""Document engine: builds formatted .docx reports and tables."""

from __future__ import annotations

import time
from typing import Any, Dict, List

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt, RGBColor

from core.math_engine import MathEngine
from core.validator import ValidationError, Validator

THEME_DEFAULT = {"primary": "1F4E79", "font": "Calibri"}


class DocumentEngine:
    extension = ".docx"

    def build(self, title: str, data: Dict[str, Any], theme: Dict[str, Any] | None) -> str:
        palette = {**THEME_DEFAULT, **(theme or {})}
        sections: List[Dict[str, Any]] = Validator.check_non_empty("data.sections", data.get("sections"))

        rows = data.get("table", {}).get("rows") if isinstance(data.get("table"), dict) else None
        summary = MathEngine.summarize(MathEngine.extract_numbers(rows or [], data.get("value_key", "value")))

        doc = Document()
        heading = doc.add_heading(title, level=0)
        heading.alignment = WD_ALIGN_PARAGRAPH.CENTER
        for run in heading.runs:
            run.font.color.rgb = RGBColor.from_string(palette["primary"].lstrip("#"))

        subtitle = str(data.get("subtitle", "")).strip()
        if subtitle:
            p = doc.add_paragraph(subtitle)
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            for run in p.runs:
                run.italic = True

        for section in sections:
            if not isinstance(section, dict) or not section.get("heading"):
                raise ValidationError("Every section requires a heading")
            doc.add_heading(str(section["heading"]), level=1)
            for paragraph in section.get("paragraphs", []):
                doc.add_paragraph(str(paragraph))
            bullets = section.get("bullets", [])
            if bullets:
                Validator.check_non_empty(f"bullets in '{section['heading']}'", bullets)
                for bullet in bullets:
                    doc.add_paragraph(str(bullet), style="List Bullet")

        table_spec = data.get("table")
        if isinstance(table_spec, dict) and table_spec.get("rows"):
            self._add_table(doc, table_spec, palette)

        if summary["count"] > 0:
            doc.add_heading("Statistical Summary", level=1)
            doc.add_paragraph(
                f"Across {summary['count']} numeric entries the total is {summary['sum']} "
                f"with an average of {summary['mean']} (min {summary['min']}, max {summary['max']}, "
                f"standard deviation {summary['std_dev']})."
            )

        path = Validator.temp_path(self.extension)
        doc.save(path)
        Validator.verify_file(path, self.extension)
        return path

    def _add_table(self, doc: Document, spec: Dict[str, Any], palette: Dict[str, str]) -> None:
        columns: List[str] = [str(c) for c in spec.get("columns", [])]
        rows: List[Dict[str, Any]] = spec.get("rows", [])
        Validator.check_non_empty("table.rows", rows)
        if not columns:
            columns = sorted({key for row in rows for key in row.keys()})

        doc.add_heading(str(spec.get("title", "Data Table")), level=1)
        table = doc.add_table(rows=1, cols=len(columns))
        table.style = "Light Grid Accent 1"
        table.alignment = WD_TABLE_ALIGNMENT.CENTER

        for idx, column in enumerate(columns):
            cell = table.rows[0].cells[idx]
            cell.text = column
            for paragraph in cell.paragraphs:
                for run in paragraph.runs:
                    run.font.bold = True
                    run.font.size = Pt(11)
                    run.font.color.rgb = RGBColor.from_string(palette["primary"].lstrip("#"))

        for row in rows:
            cells = table.add_row().cells
            for idx, column in enumerate(columns):
                cells[idx].text = str(row.get(column, ""))
