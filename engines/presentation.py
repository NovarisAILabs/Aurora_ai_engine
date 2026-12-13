"""Presentation engine: builds .pptx slides with titles, bullets, and speaker notes."""

from __future__ import annotations

import time
from typing import Any, Dict, List

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.util import Inches, Pt

from core.math_engine import MathEngine
from core.validator import ValidationError, Validator
from core.media_assets import build_image_asset, image_caption, image_spec_for

THEME_DEFAULT = {"primary": "1F4E79", "accent": "2E9BD6", "font": "Calibri"}


class PresentationEngine:
    extension = ".pptx"

    def build(self, title: str, data: Dict[str, Any], theme: Dict[str, Any] | None) -> str:
        palette = {**THEME_DEFAULT, **(theme or {})}
        slides: List[Dict[str, Any]] = Validator.check_non_empty("data.slides", data.get("slides"))
        if len(slides) > 100:
            raise ValidationError("Presentations are limited to 100 content slides.")

        rows = data.get("stats_rows") or []
        stats = MathEngine.summarize(MathEngine.extract_numbers(rows, data.get("value_key", "value")))

        prs = Presentation()
        self._title_slide(prs, title, str(data.get("subtitle", "")), palette)

        for idx, slide_spec in enumerate(slides, start=1):
            if not isinstance(slide_spec, dict):
                raise ValidationError(f"Slide {idx} is not a valid object")
            self._content_slide(prs, slide_spec, palette, allow_paid_inference=bool(data.get("allow_paid_inference", False)))

        if stats["count"] > 0:
            self._stats_slide(prs, stats, palette)

        path = Validator.temp_path(self.extension)
        prs.save(path)
        Validator.verify_file(path, self.extension)
        return path

    def _title_slide(self, prs: Presentation, title: str, subtitle: str, palette: Dict[str, str]) -> None:
        slide = prs.slides.add_slide(prs.slide_layouts[0])
        slide.shapes.title.text = title
        slide.shapes.title.text_frame.paragraphs[0].font.color.rgb = RGBColor.from_string(
            palette["primary"].lstrip("#")
        )
        if subtitle:
            slide.placeholders[1].text = subtitle

    def _content_slide(
        self, prs: Presentation, spec: Dict[str, Any], palette: Dict[str, str],
        allow_paid_inference: bool = False,
    ) -> None:
        slide = prs.slides.add_slide(prs.slide_layouts[1])
        heading = str(spec.get("title", ""))
        if not heading:
            raise ValidationError("Every slide requires a title")
        slide.shapes.title.text = heading
        slide.shapes.title.text_frame.paragraphs[0].font.color.rgb = RGBColor.from_string(
            palette["primary"].lstrip("#")
        )

        body = slide.placeholders[1].text_frame
        body.clear()
        raw_bullets = spec.get("bullets", [])
        if not isinstance(raw_bullets, list) or len(raw_bullets) > 100:
            raise ValidationError("Slide bullets must be a list of at most 100 items.")
        bullets: List[str] = [str(b) for b in raw_bullets]
        Validator.check_non_empty(f"bullets for slide '{heading}'", bullets)
        for idx, bullet in enumerate(bullets):
            paragraph = body.paragraphs[0] if idx == 0 else body.add_paragraph()
            paragraph.text = bullet
            paragraph.font.size = Pt(18)
            paragraph.font.color.rgb = RGBColor.from_string("404040")

        visual_spec = image_spec_for(spec)
        if visual_spec:
            visual_path = build_image_asset(visual_spec, heading, 1280, 720, allow_paid_inference=allow_paid_inference)
            try:
                body.left = Inches(0.7)
                body.top = Inches(1.55)
                body.width = Inches(5.7)
                body.height = Inches(5.2)
                slide.shapes.add_picture(
                    str(visual_path), Inches(6.8), Inches(1.55),
                    width=Inches(5.8), height=Inches(3.35)
                )
                caption = image_caption(visual_spec)
                if caption:
                    textbox = slide.shapes.add_textbox(Inches(6.85), Inches(5.05), Inches(5.6), Inches(0.55))
                    textbox.text_frame.text = caption
                    for paragraph in textbox.text_frame.paragraphs:
                        paragraph.font.size = Pt(10)
                source = getattr(visual_path, "name", "")
                _ = source
            finally:
                visual_path.unlink(missing_ok=True)

        notes = str(spec.get("notes", ""))
        if notes:
            slide.notes_slide.notes_text_frame.text = notes

    def _stats_slide(self, prs: Presentation, stats: Dict[str, float], palette: Dict[str, str]) -> None:
        slide = prs.slides.add_slide(prs.slide_layouts[1])
        slide.shapes.title.text = "Key Numbers"
        body = slide.placeholders[1].text_frame
        body.clear()
        lines = [
            f"Count: {stats['count']}",
            f"Total: {stats['sum']}",
            f"Average: {stats['mean']}",
            f"Min / Max: {stats['min']} / {stats['max']}",
            f"Std Dev: {stats['std_dev']}",
        ]
        for idx, line in enumerate(lines):
            paragraph = body.paragraphs[0] if idx == 0 else body.add_paragraph()
            paragraph.text = line
            paragraph.font.size = Pt(20)
            paragraph.font.color.rgb = RGBColor.from_string(palette["primary"].lstrip("#"))
        slide.notes_slide.notes_text_frame.text = "Aggregated by the AURORA math engine."
