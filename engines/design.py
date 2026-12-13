"""Design engine: generates custom PNG graphics and charts."""

from __future__ import annotations

import time
from typing import Any, Dict, List

from PIL import Image, ImageDraw, ImageFont, ImageOps

from core.math_engine import MathEngine
from core.validator import ValidationError, Validator
from core.media_assets import build_image_asset

THEME_DEFAULT = {
    "primary": "#1F4E79",
    "accent": "#2E9BD6",
    "background": "#FFFFFF",
    "text": "#404040",
    "width": 1200,
    "height": 675,
}


class DesignEngine:
    extension = ".png"

    def build(self, title: str, data: Dict[str, Any], theme: Dict[str, Any] | None) -> str:
        palette = {**THEME_DEFAULT, **(theme or {})}
        kind = str(data.get("kind", "chart")).lower()

        if kind in {"banner", "poster"}:
            labels, series = [], []
            summary = {"count": 0, "sum": 0, "mean": 0}
        else:
            labels, series = self._resolve_series(data)
            if len(series) > 200:
                raise ValidationError("Design charts are limited to 200 data points.")
            summary = MathEngine.summarize(series)

        width = int(palette["width"])
        height = int(palette["height"])
        if width < 200 or height < 200 or width > 4096 or height > 4096:
            raise ValidationError("Image size must be between 200 and 4096 pixels")

        img = Image.new("RGB", (width, height), palette["background"])
        visual_spec = data.get("image") or data.get("image_prompt") or data.get("background_image")
        if visual_spec:
            visual_path = build_image_asset(visual_spec, f"{title}_background", width, height, allow_paid_inference=bool(data.get("allow_paid_inference", False)))
            try:
                with Image.open(visual_path) as generated:
                    background = ImageOps.fit(generated.convert("RGB"), (width, height))
                img.paste(background, (0, 0))
                wash = Image.new("RGBA", (width, height), (255, 255, 255, 112))
                img = Image.alpha_composite(img.convert("RGBA"), wash).convert("RGB")
            finally:
                visual_path.unlink(missing_ok=True)
        draw = ImageDraw.Draw(img)
        self._draw_background(draw, width, height, palette)
        self._draw_title(draw, title, width, palette)

        if kind in ("chart", "bar", "line", "pie"):
            self._draw_chart(draw, kind if kind in ("bar", "line", "pie") else "bar",
                             labels, series, width, height, palette)
        elif kind in {"banner", "poster"}:
            self._draw_banner_body(draw, str(data.get("message", "")), width, height, palette)
        else:
            raise ValidationError(f"Unknown design kind: {kind}")

        footer = str(data.get("caption") or (
            f"n={summary['count']}  sum={summary['sum']}  mean={summary['mean']}"
            if summary["count"] > 0
            else "AURORA Creation Engine"
        ))[:160]
        self._draw_footer(draw, footer, width, height, palette)

        path = Validator.temp_path(self.extension)
        try:
            img.save(path, format="PNG")
            Validator.verify_file(path, self.extension)
            return path
        except Exception:
            Validator.clean_temp_files(path)
            raise

    def _resolve_series(self, data: Dict[str, Any]) -> tuple[List[str], List[float]]:
        rows = data.get("rows")
        if isinstance(rows, list) and rows:
            pass
        elif data.get("values"):
            rows = []
        else:
            raise ValidationError("Design data requires either 'rows' or 'values'")
        if rows:
            value_key = str(data.get("value_key", "value"))
            category_key = str(data.get("category_key", "category"))
            numbers = MathEngine.extract_numbers([r for r in rows if isinstance(r, dict)], value_key)
            Validator.check_non_empty("numeric values in rows", numbers)
            labels, totals = MathEngine.group_and_total(
                [r for r in rows if isinstance(r, dict)], category_key, value_key
            )
            if not labels:
                return [f"Item {i}" for i in range(1, len(numbers) + 1)], numbers
            return labels, totals

        labels = [str(l) for l in data.get("labels", [])]
        series = [float(v) for v in data.get("values", [])]
        Validator.check_non_empty("data.values", series)
        if not labels or len(labels) != len(series):
            labels = [f"Item {i}" for i in range(1, len(series) + 1)]
        return labels, series


    def _font(self, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
        for name in ("DejaVuSans-Bold.ttf", "DejaVuSans.ttf", "Arial.ttf"):
            try:
                return ImageFont.truetype(name, size)
            except OSError:
                continue
        return ImageFont.load_default()

    def _draw_background(self, draw: ImageDraw.ImageDraw, width: int, height: int, palette: Dict[str, Any]) -> None:
        accent = palette["accent"]
        band = int(height * 0.012)
        draw.rectangle([0, 0, width, band], fill=accent)
        draw.rectangle([0, height - band, width, height], fill=accent)

    def _draw_title(self, draw: ImageDraw.ImageDraw, title: str, width: int, palette: Dict[str, Any]) -> None:
        font = self._font(48)
        draw.text((width // 2, 70), title, font=font, fill=palette["primary"], anchor="mm")

    def _draw_footer(self, draw: ImageDraw.ImageDraw, text: str, width: int, height: int, palette: Dict[str, Any]) -> None:
        font = self._font(16 if len(text) > 70 else 20)
        draw.text((width // 2, height - 36), text, font=font, fill=palette["text"], anchor="mm")

    def _draw_chart(
        self,
        draw: ImageDraw.ImageDraw,
        kind: str,
        labels: List[str],
        series: List[float],
        width: int,
        height: int,
        palette: Dict[str, Any],
    ) -> None:
        top, bottom = 140, height - 90
        if kind == "pie":
            self._draw_pie(draw, labels, series, width, top, bottom, palette)
            return

        margin = 100
        chart_w = width - 2 * margin
        max_value = max(series) if series else 1.0
        n = len(series)
        slot = chart_w / n
        label_font = self._font(18)

        if kind == "line":
            points = []
            for i, value in enumerate(series):
                x = margin + slot * (i + 0.5)
                y = bottom - (value / max_value) * (bottom - top) if max_value else bottom
                points.append((x, y))
            draw.line(points, fill=palette["accent"], width=6, joint="curve")
            for x, y in points:
                draw.ellipse([x - 7, y - 7, x + 7, y + 7], fill=palette["primary"])
        else:
            bar_w = slot * 0.62
            for i, value in enumerate(series):
                bar_h = (value / max_value) * (bottom - top) if max_value else 0
                x0 = margin + slot * i + (slot - bar_w) / 2
                draw.rectangle([x0, bottom - bar_h, x0 + bar_w, bottom], fill=palette["primary"])

        for i, label in enumerate(labels):
            x = margin + slot * (i + 0.5)
            draw.text((x, bottom + 18), label[:14], font=label_font, fill=palette["text"], anchor="mm")
            if kind == "bar":
                draw.text(
                    (x, bottom - (series[i] / max_value) * (bottom - top) - 14),
                    f"{series[i]:g}",
                    font=label_font,
                    fill=palette["primary"],
                    anchor="mm",
                )

    def _draw_pie(
        self,
        draw: ImageDraw.ImageDraw,
        labels: List[str],
        series: List[float],
        width: int,
        top: int,
        bottom: int,
        palette: Dict[str, Any],
    ) -> None:
        if any(value < 0 for value in series):
            raise ValidationError("Pie charts cannot contain negative values")
        total = sum(series)
        if total <= 0:
            raise ValidationError("Pie chart requires at least one positive value")
        shares = MathEngine.percentages(series)
        radius = (bottom - top) // 2
        cx, cy = width // 2 - 80, (top + bottom) // 2
        slices = ["#1F4E79", "#2E9BD6", "#63B3ED", "#90CDF4", "#BEE3F8", "#E2E8F0"]
        start = -90.0
        for i, value in enumerate(series):
            extent = value / total * 360.0
            draw.pieslice([cx - radius, cy - radius, cx + radius, cy + radius], start, start + extent,
                          fill=slices[i % len(slices)], outline="#FFFFFF", width=2)
            start += extent

        label_font = self._font(18)
        ly = top
        for i, label in enumerate(labels):
            draw.rectangle([width - 220, ly, width - 195, ly + 20], fill=slices[i % len(slices)])
            draw.text((width - 185, ly + 10), f"{label[:12]}  {shares[i]}%", font=label_font,
                      fill=palette["text"], anchor="lm")
            ly += 32

    def _draw_banner_body(self, draw: ImageDraw.ImageDraw, message: str, width: int, height: int, palette: Dict[str, Any]) -> None:
        if not message:
            raise ValidationError("Banner design requires a message")
        font = self._font(40)
        draw.multiline_text((width // 2, height // 2 + 20), message, font=font,
                            fill=palette["primary"], anchor="mm", align="center", spacing=12)
