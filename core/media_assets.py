"""Shared helpers for generated visual assets embedded in AURORA artifacts."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from core.validator import ValidationError
from engines.image import ImageEngine

MAX_EMBEDDED_IMAGES = 8


def image_prompt(spec: Any) -> str:
    """Accept a prompt string or a small image-spec object."""
    if isinstance(spec, str):
        prompt = spec.strip()
    elif isinstance(spec, dict):
        prompt = str(spec.get("prompt") or spec.get("description") or "").strip()
    else:
        prompt = ""
    if not prompt:
        raise ValidationError("An embedded image needs a non-empty prompt.")
    if len(prompt) > ImageEngine.MAX_PROMPT_CHARS:
        raise ValidationError("Embedded image prompts are limited to 1,000 characters.")
    return prompt


def image_caption(spec: Any) -> str:
    return str(spec.get("caption", "")).strip()[:300] if isinstance(spec, dict) else ""


def normalize_image_specs(specs: Any) -> list[Any]:
    if specs is None:
        return []
    if isinstance(specs, (str, dict)):
        result = [specs]
    elif isinstance(specs, list):
        result = specs
    else:
        raise ValidationError("'images' must be an image spec or a list of image specs.")
    if len(result) > MAX_EMBEDDED_IMAGES:
        raise ValidationError(f"Artifacts are limited to {MAX_EMBEDDED_IMAGES} embedded images.")
    return result


def build_image_asset(spec: Any, title: str, width: int = 1024, height: int = 768, seed: int = 42, allow_paid_inference: bool = False) -> Path:
    prompt = image_prompt(spec)
    actual_seed = spec.get("seed", seed) if isinstance(spec, dict) else seed
    return ImageEngine().build(
        title[:120],
        {"prompt": prompt, "seed": actual_seed, "style": spec.get("style") if isinstance(spec, dict) else None,
         "quality": spec.get("quality") if isinstance(spec, dict) else None,
         "negative_prompt": spec.get("negative_prompt") if isinstance(spec, dict) else None,\n          "allow_paid_inference": bool(allow_paid_inference)},
        {"width": width, "height": height},
    )


def image_spec_for(item: dict[str, Any]) -> Any:
    """Read the canonical image field and the convenient image_prompt alias."""
    return item.get("image") or item.get("image_prompt")
