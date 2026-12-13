"""Document engine: builds formatted .docx reports and tables, plus native PDF export."""

from __future__ import annotations

from typing import Any, Dict, List

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Inches, Pt, RGBColor

from core.media_assets import build_image_asset, image_caption, image_spec_for, normalize_image_specs
from fpdf import FPDF

from core.math_engine import MathEngine
from core.validator import ValidationError, Validator

THEME_DEFAULT = {"primary": "1F4E79", "font": "Calibri"}


class DocumentEngine:
    extension = ".docx"

    def build(self, title: str, data: Dict[str, Any], theme: Dict[str, Any] | None) -> str:
        palette = {**THEME_DEFAULT, **(theme or {})}
        sections: List[Dict[str, Any]] = Validator.check_non_empty("data.sections", data.get("sections"))
        if len(sections) > 200:
            raise ValidationError("Documents are limited to 200 sections.")

        rows = data.get("table", {}).get("rows") if isinstance(data.get("table"), dict) else None
        if rows and len(rows) > 10000:
            raise ValidationError("Document tables are limited to 10,000 rows.")
        summary = MathEngine.summarize(MathEngine.extract_numbers(rows or [], data.get("value_key", "value")))

        fmt = str(data.get("format", "docx")).lower()
        if fmt == "pdf":
            self.extension = ".pdf"
            return self._build_pdf(title, data, palette, sections, summary)

        self.extension = ".docx"
        return self._build_docx(title, data, palette, sections, summary)

    # ------------------------------------------------------------------ DOCX
    def _build_docx(self, title, data, palette, sections, summary) -> str:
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
            visual_specs = normalize_image_specs(section.get("images") or image_spec_for(section))
            for image_index, visual_spec in enumerate(visual_specs, start=1):
                visual_path = build_image_asset(visual_spec, str(section["heading"]) + "_" + str(image_index), 1200, 800, allow_paid_inference=bool(data.get("allow_paid_inference", False)))
                try:
                    doc.add_picture(str(visual_path), width=Inches(5.8))
                    caption = image_caption(visual_spec)
                    if caption:
                        caption_paragraph = doc.add_paragraph(caption)
                        for run in caption_paragraph.runs:
                            run.italic = True
                finally:
                    visual_path.unlink(missing_ok=True)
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

    # ------------------------------------------------------------------- PDF
    def _build_pdf(self, title, data, palette, sections, summary) -> str:
        pdf = FPDF()
        pdf.set_auto_page_break(auto=True, margin=15)
        pdf.add_page()
        r, g, b = self._hex_to_rgb(palette["primary"])

        pdf.set_text_color(r, g, b)
        pdf.set_font("helvetica", style="B", size=18)
        self._pdf_multi_cell(pdf, 10, title)
        pdf.set_text_color(0, 0, 0)

        subtitle = str(data.get("subtitle", "")).strip()
        if subtitle:
            pdf.set_font("helvetica", style="I", size=11)
            self._pdf_multi_cell(pdf, 8, subtitle)
        pdf.ln(4)

        for section in sections:
            if not isinstance(section, dict) or not section.get("heading"):
                raise ValidationError("Every section requires a heading")
            pdf.set_text_color(r, g, b)
            pdf.set_font("helvetica", style="B", size=13)
            self._pdf_multi_cell(pdf, 8, str(section["heading"]))
            pdf.set_text_color(0, 0, 0)
            visual_specs = normalize_image_specs(section.get("images") or image_spec_for(section))
            for image_index, visual_spec in enumerate(visual_specs, start=1):
                visual_path = build_image_asset(
                    visual_spec,
                    f"{section['heading']}_{image_index}",
                    1200,
                    800,
                    allow_paid_inference=bool(data.get("allow_paid_inference", False)),
                )
                try:
                    pdf.image(str(visual_path), x=pdf.l_margin, w=pdf.w - pdf.l_margin - pdf.r_margin)
                    caption = image_caption(visual_spec)
                    if caption:
                        pdf.set_font("helvetica", style="I", size=9)
                        self._pdf_multi_cell(pdf, 5, caption)
                finally:
                    visual_path.unlink(missing_ok=True)
            pdf.set_font("helvetica", size=11)
            for paragraph in section.get("paragraphs", []):
                self._pdf_multi_cell(pdf, 6, str(paragraph))
                pdf.ln(1)
            for bullet in section.get("bullets", []):
                self._pdf_multi_cell(pdf, 6, f"- {bullet}")
            pdf.ln(3)

        table_spec = data.get("table")
        if isinstance(table_spec, dict) and table_spec.get("rows"):
            self._add_pdf_table(pdf, table_spec, r, g, b)

        if summary["count"] > 0:
            pdf.set_font("helvetica", style="B", size=13)
            self._pdf_multi_cell(pdf, 8, "Statistical Summary")
            pdf.set_font("helvetica", size=11)
            self._pdf_multi_cell(
                pdf, 6,
                f"Across {summary['count']} numeric entries the total is {summary['sum']} "
                f"with an average of {summary['mean']} (min {summary['min']}, max {summary['max']}, "
                f"standard deviation {summary['std_dev']}).",
            )

        path = Validator.temp_path(self.extension)
        pdf.output(path)
        Validator.verify_file(path, self.extension)
        return path

    @staticmethod
    def _pdf_multi_cell(pdf: FPDF, height: float, text: Any) -> None:
        """Write a full-width text block from the left margin.

        FPDF2 advances the cursor to the right edge after multi_cell by default.
        Resetting x before every block prevents a following width=0 cell from
        having zero available width.
        """
        pdf.set_x(pdf.l_margin)
        usable_width = pdf.w - pdf.l_margin - pdf.r_margin
        pdf.multi_cell(usable_width, height, str(text))

    def _add_pdf_table(self, pdf: FPDF, spec: Dict[str, Any], r: int, g: int, b: int) -> None:
        columns: List[str] = [str(c) for c in spec.get("columns", [])]
        rows: List[Dict[str, Any]] = spec.get("rows", [])
        Validator.check_non_empty("table.rows", rows)
        if not columns:
            columns = sorted({key for row in rows for key in row.keys()})

        pdf.set_font("helvetica", style="B", size=12)
        self._pdf_multi_cell(pdf, 8, str(spec.get("title", "Data Table")))

        usable = pdf.w - pdf.l_margin - pdf.r_margin
        col_w = usable / max(len(columns), 1)

        pdf.set_font("helvetica", style="B", size=10)
        pdf.set_text_color(r, g, b)
        for column in columns:
            pdf.cell(col_w, 8, column[:24], border=1)
        pdf.ln()
        pdf.set_text_color(0, 0, 0)
        pdf.set_font("helvetica", size=10)
        for row in rows:
            for column in columns:
                pdf.cell(col_w, 8, str(row.get(column, ""))[:24], border=1)
            pdf.ln()
        pdf.ln(3)

    @staticmethod
    def _hex_to_rgb(hex_str: str) -> tuple[int, int, int]:
        hex_str = hex_str.lstrip("#")
        return tuple(int(hex_str[i : i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]
