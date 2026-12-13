"""Spreadsheet engine: builds real .xlsx files with formulas, charts, and styling."""

from __future__ import annotations

import time
from typing import Any, Dict, List

from openpyxl import Workbook
from openpyxl.chart import BarChart, LineChart, PieChart, Reference
from openpyxl.drawing.image import Image as XLImage
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from core.math_engine import MathEngine
from core.validator import ValidationError, Validator
from core.media_assets import build_image_asset, normalize_image_specs

THEME_DEFAULT = {"primary": "1F4E79", "accent": "DDEBF7", "font": "Calibri"}


class SpreadsheetEngine:
    extension = ".xlsx"

    def build(self, title: str, data: Dict[str, Any], theme: Dict[str, Any] | None) -> str:
        started = time.perf_counter()
        palette = {**THEME_DEFAULT, **(theme or {})}
        rows: List[Dict[str, Any]] = Validator.check_non_empty("data.rows", data.get("rows"))
        if len(rows) > 10000:
            raise ValidationError("Spreadsheet is limited to 10,000 data rows.")
        if any(not isinstance(row, dict) for row in rows):
            raise ValidationError("Every spreadsheet row must be an object.")
        value_key = data.get("value_key", "value")
        category_key = data.get("category_key", "category")

        numbers = MathEngine.extract_numbers(rows, value_key)
        summary = MathEngine.summarize(numbers)
        if summary["count"] == 0:
            raise ValidationError("No numeric values found in data.rows for the value key")

        wb = Workbook()
        ws = wb.active
        ws.title = "Data"
        ws.sheet_view.showGridLines = False
        ws.freeze_panes = "A3"
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        ws.page_setup.orientation = "landscape"
        ws.print_title_rows = "1:2"
        self._style_sheet(ws, title, rows, value_key, category_key, summary, palette, data.get("notes"))

        if data.get("formulas"):
            self._add_summary_sheet(wb, data["formulas"], palette)

        chart_spec = data.get("chart")
        if isinstance(chart_spec, dict) and chart_spec.get("series"):
            self._add_chart(ws, chart_spec, palette)

        visual_paths = []
        try:
            for idx, visual_spec in enumerate(normalize_image_specs(data.get("images"))):
                visual_path = build_image_asset(visual_spec, f"{title}_visual_{idx + 1}", 640, 360, seed=200 + idx, allow_paid_inference=bool(data.get("allow_paid_inference", False)))
                visual_paths.append(visual_path)
                visual = XLImage(str(visual_path))
                visual.width = min(480, visual.width)
                visual.height = min(270, visual.height)
                anchor = visual_spec.get("cell", visual_spec.get("anchor", f"D{2 + idx * 20}")) if isinstance(visual_spec, dict) else f"D{2 + idx * 20}"
                if not isinstance(anchor, str):
                    raise ValidationError("Spreadsheet image anchors must be Excel cell references such as 'D2'.")
                try:
                    from openpyxl.utils.cell import coordinate_to_tuple
                    row_index, column_index = coordinate_to_tuple(anchor.upper())
                    if row_index < 1 or column_index < 1 or row_index > 1048576 or column_index > 16384:
                        raise ValueError
                except (TypeError, ValueError):
                    raise ValidationError(f"Invalid spreadsheet image anchor: {anchor!r}. Use a cell such as 'D2'.") from None
                ws.add_image(visual, anchor.upper())

            path = Validator.temp_path(self.extension)
            try:
                wb.save(path)
            except Exception:
                Validator.clean_temp_files(path)
                raise
        finally:
            for visual_path in visual_paths:
                visual_path.unlink(missing_ok=True)
        size = Validator.verify_file(path, self.extension)
        _ = (size, started)
        return path

    @staticmethod
    def _safe_cell_text(value: Any) -> Any:
        """Prevent spreadsheet formula injection in user-controlled text cells."""
        if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
            return "'" + value
        return value

    def _style_sheet(
        self,
        ws: Any,
        title: str,
        rows: List[Dict[str, Any]],
        value_key: str,
        category_key: str,
        summary: Dict[str, float],
        palette: Dict[str, str],
        notes: str | None = None,
    ) -> None:
        primary = palette["primary"].lstrip("#")
        accent = palette["accent"].lstrip("#")

        ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=2)
        cell = ws.cell(row=1, column=1, value=self._safe_cell_text(title))
        cell.font = Font(name=palette["font"], size=16, bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor=primary)
        cell.alignment = Alignment(horizontal="center", vertical="center")
        ws.row_dimensions[1].height = 30

        headers = [category_key.title(), value_key.title()]
        for col, header in enumerate(headers, start=1):
            h = ws.cell(row=2, column=col, value=self._safe_cell_text(header))
            h.font = Font(bold=True, color="FFFFFF")
            h.fill = PatternFill("solid", fgColor=primary)
            h.alignment = Alignment(horizontal="center")
            h.border = Border(bottom=Side(style="thin", color=accent))

        for idx, row in enumerate(rows, start=3):
            ws.cell(row=idx, column=1, value=self._safe_cell_text(row.get(category_key, "Unspecified")))
            # Values are normally numeric, but malformed/imported text must never
            # become an executable formula when the workbook is opened.
            ws.cell(row=idx, column=2, value=self._safe_cell_text(row.get(value_key)))
            if idx % 2 == 0:
                for col in (1, 2):
                    ws.cell(row=idx, column=col).fill = PatternFill("solid", fgColor=accent)

        last_data_row = 2 + len(rows)
        ws.auto_filter.ref = f"A2:B{last_data_row}"
        total_row = last_data_row + 1
        total_label = ws.cell(row=total_row, column=1, value="TOTAL")
        total_label.font = Font(bold=True)
        total_cell = ws.cell(row=total_row, column=2)
        total_cell.value = f"=SUM(B3:B{last_data_row})"
        total_cell.font = Font(bold=True)

        mean_row = total_row + 1
        mean_label = ws.cell(row=mean_row, column=1, value="AVERAGE")
        mean_label.font = Font(bold=True)
        mean_cell = ws.cell(row=mean_row, column=2)
        mean_cell.value = f"=AVERAGE(B3:B{last_data_row})"
        mean_cell.font = Font(bold=True)

        ws.column_dimensions["A"].width = min(42, max(18, max(len(str(row.get(category_key, ""))) for row in rows) + 4))
        ws.column_dimensions["B"].width = 18
        if notes:
            note_row = mean_row + 2
            ws.merge_cells(start_row=note_row, start_column=1, end_row=note_row, end_column=2)
            note = ws.cell(row=note_row, column=1, value=self._safe_cell_text(str(notes)[:800]))
            note.font = Font(italic=True, color="9C6500", size=10)
            note.alignment = Alignment(wrap_text=True, vertical="top")
            ws.row_dimensions[note_row].height = 42

    def _add_summary_sheet(self, wb: Workbook, formulas: Dict[str, str], palette: Dict[str, str]) -> None:
        ws = wb.create_sheet("Summary")
        ws.cell(row=1, column=1, value="Formula Report").font = Font(
            size=14, bold=True, color=palette["primary"].lstrip("#")
        )
        for idx, (name, expression) in enumerate(formulas.items(), start=3):
            ws.cell(row=idx, column=1, value=SpreadsheetEngine._safe_cell_text(name)).font = Font(bold=True)
            try:
                ws.cell(row=idx, column=2, value=MathEngine.evaluate_formula(str(expression)))
            except Exception:
                ws.cell(row=idx, column=2, value="invalid formula")
        ws.column_dimensions["A"].width = 26
        ws.column_dimensions["B"].width = 16

    def _add_chart(self, ws: Any, spec: Dict[str, Any], palette: Dict[str, str]) -> None:
        chart_type = str(spec.get("type", "bar")).lower()
        series = [float(v) for v in spec.get("series", [])]
        if not series:
            return
        n = len(series)

        anchor_col = 4
        for idx, value in enumerate(series, start=1):
            ws.cell(row=idx, column=anchor_col, value=value)
        labels = [str(l) for l in spec.get("labels", [])] or [f"Item {i}" for i in range(1, n + 1)]
        for idx, label in enumerate(labels, start=1):
            ws.cell(row=idx, column=anchor_col + 1, value=self._safe_cell_text(label))

        data_ref = Reference(ws, min_col=anchor_col, min_row=1, max_row=n)
        cats_ref = Reference(ws, min_col=anchor_col + 1, min_row=1, max_row=n)

        if chart_type == "line":
            chart: Any = LineChart()
        elif chart_type == "pie":
            chart = PieChart()
        else:
            chart = BarChart()
        chart.title = spec.get("title", "Chart")
        chart.add_data(data_ref, titles_from_data=False)
        if chart_type != "line":
            chart.set_categories(cats_ref)
        ws.add_chart(chart, "E1")
