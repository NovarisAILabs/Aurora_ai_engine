"""AURORA AI Image Engine - multi-provider image generation with a local fallback.

Provider order defaults to ``pollinations,huggingface`` and can be changed with the
``AURORA_IMAGE_PROVIDERS`` environment variable (for example ``huggingface,pollinations``).
The unified Hugging Face Inference Providers adapter prefers ``HF_TOKEN2`` and falls back to ``HF_TOKEN``; the legacy Hub inference adapter continues to use ``HF_TOKEN``.

Whatever a provider returns is decoded and re-encoded with Pillow, so the file is
always a genuine PNG (providers often send JPEG) and corrupt downloads are rejected.
"""

from __future__ import annotations

import io
import logging
import os
import tempfile
import textwrap
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Callable, Dict, List, Optional

import requests
from PIL import Image, ImageDraw, ImageFont

from core.validator import ValidationError
from core.fal_inference import generate_media

log = logging.getLogger("aurora.image")

_USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) AuroraEngine/1.2"
_RETRY_STATUS = {429, 500, 502, 503, 504}


class ImageEngine:
    extension = ".png"
    MIN_DIM = 256
    MAX_DIM = 2048
    MAX_PROMPT_CHARS = 1000

    def __init__(self) -> None:
        self._local = threading.local()
        self._pipeline = None
        self._pipeline_model = None
        self._pipeline_lock = threading.Lock()
        self._providers: Dict[str, Callable[..., Optional[bytes]]] = {
            "fal": self._fetch_fal,
            "pollinations_v2": self._fetch_pollinations_v2,
            "huggingface_providers": self._fetch_hf_providers,
            "huggingface": self._fetch_hf_inference,
            "diffusers": self._fetch_local_diffusers,
            "pollinations": self._fetch_pollinations,
        }

    # ------------------------------------------------------------------ public API
    @property
    def last_provider(self) -> Optional[str]:
        """Provider that produced the most recent image built on this thread."""
        return getattr(self._local, "provider", None)

    def build(self, title: str, data: dict, theme: dict | None = None) -> Path:
        prompt = str(data.get("prompt") or title).strip()[: self.MAX_PROMPT_CHARS] or title
        style = str(data.get("style") or "").strip()[:120]
        negative = str(data.get("negative_prompt") or "").strip()[:300]
        if style:
            prompt = f"{prompt}. Visual direction: {style}."
        if negative:
            prompt = f"{prompt}. Avoid: {negative}."
        prompt = prompt[: self.MAX_PROMPT_CHARS]
        width = self._clamp((theme or {}).get("width", 1024))
        height = self._clamp((theme or {}).get("height", 1024))
        try:
            seed = int(data.get("seed", 42))
        except (TypeError, ValueError):
            seed = 42

        self._local.allow_paid_inference = bool(data.get("allow_paid_inference", False))
        raw: Optional[bytes] = None
        provider = None
        for name in self._provider_order():
            try:
                raw = self._providers[name](prompt, width, height, seed)
            except Exception as exc:  # noqa: BLE001 - a provider must never take the request down
                log.warning("Image provider %s raised %s: %s", name, type(exc).__name__, exc)
                raw = None
            png = self._to_png(raw) if raw else None
            if png:
                raw, provider = png, name
                break
            raw = None

        if raw is None:
            # A labelled placeholder is not an AI-generated image. Fail honestly
            # so the API/UI cannot mistake a decorative fallback for the requested asset.
            self._local.provider = "unavailable"
            raise ValidationError(
                "AI image generation is unavailable: every configured image provider failed. "
                "No placeholder was created or returned as the requested image."
            )
        self._local.provider = provider

        fd, name = tempfile.mkstemp(suffix=self.extension, prefix="aurora_img_")
        os.close(fd)
        temp_path = Path(name)
        temp_path.write_bytes(raw)
        if temp_path.stat().st_size < 500:
            temp_path.unlink(missing_ok=True)
            raise ValidationError("Generated image file is empty or too small.")
        return temp_path

    # ------------------------------------------------------------------ helpers
    def _clamp(self, value) -> int:
        try:
            return max(self.MIN_DIM, min(self.MAX_DIM, int(value)))
        except (TypeError, ValueError):
            return 1024

    def _provider_order(self) -> List[str]:
        configured = os.getenv("AURORA_IMAGE_PROVIDERS", "pollinations,huggingface,huggingface_providers,diffusers,pollinations_v2,fal")
        order = [p.strip().lower() for p in configured.split(",") if p.strip().lower() in self._providers]
        # Keep the unauthenticated fallback reachable even when deployment config
        # lists only keyed providers. Hosted providers retain their paid-use gates.
        if "pollinations" not in order:
            order.append("pollinations")
        return order or ["pollinations"]

    @staticmethod
    def _to_png(raw: bytes) -> Optional[bytes]:
        """Validate that ``raw`` is a decodable image and normalise it to PNG."""
        try:
            with Image.open(io.BytesIO(raw)) as img:
                img.load()
                if img.width < 64 or img.height < 64:
                    return None
                buf = io.BytesIO()
                img.convert("RGB").save(buf, format="PNG", optimize=True)
                return buf.getvalue()
        except Exception:  # noqa: BLE001
            return None

    @staticmethod
    def _request_with_retry(method: str, url: str, attempts: int = 2, **kwargs) -> Optional[requests.Response]:
        last: Optional[requests.Response] = None
        for attempt in range(attempts):
            try:
                resp = requests.request(method, url, **kwargs)
            except requests.RequestException as exc:
                log.warning("Request to %s failed (%s)", urllib.parse.urlparse(url).netloc, exc)
                resp = None
            if resp is not None:
                if resp.status_code == 200:
                    return resp
                last = resp
                if resp.status_code not in _RETRY_STATUS:
                    break
            if attempt + 1 < attempts:
                time.sleep(1.5 * (attempt + 1))
        if last is not None:
            log.warning("%s answered HTTP %s", urllib.parse.urlparse(url).netloc, last.status_code)
        return None

    # ------------------------------------------------------------------ providers

    def _fetch_fal(self, prompt: str, width: int, height: int, seed: int) -> Optional[bytes]:
        """Optional queued GPU inference through fal; requires FAL_API_KEY and may be billable."""
        if not (os.getenv("FAL_API_KEY") or os.getenv("FAL_KEY")):
            return None
        if os.getenv("AURORA_ALLOW_PAID_INFERENCE", "false").lower() not in {"1", "true", "yes"}:
            return None
        if not getattr(self._local, "allow_paid_inference", False):
            return None
        model = os.getenv("AURORA_FAL_IMAGE_MODEL", "fal-ai/flux-1/schnell")
        ratio = width / max(height, 1)
        if 0.9 <= ratio <= 1.1:
            image_size = "square_hd"
        elif ratio > 1:
            image_size = "landscape_16_9" if ratio >= 1.45 else "landscape_4_3"
        else:
            image_size = "portrait_16_9" if ratio <= 0.7 else "portrait_4_3"
        timeout = int(os.getenv("AURORA_FAL_IMAGE_TIMEOUT", "240"))
        return generate_media(
            model, {"prompt": prompt, "image_size": image_size, "seed": seed,
                    "num_images": 1, "enable_safety_checker": True},
            "image", timeout_seconds=timeout,
        )

    def _fetch_pollinations_v2(self, prompt: str, width: int, height: int, seed: int) -> Optional[bytes]:

        """Current Pollinations API adapter; requires a key and may incur usage charges."""
        token = os.getenv("POLLINATIONS_API_KEY")
        if not token:
            return None
        if os.getenv("AURORA_ALLOW_PAID_INFERENCE", "false").lower() not in {"1", "true", "yes"} or not getattr(self._local, "allow_paid_inference", False):
            return None
        model = os.getenv("AURORA_POLLINATIONS_IMAGE_MODEL", "black-forest-labs/flux.1-schnell")
        url = f"https://gen.pollinations.ai/image/{urllib.parse.quote(prompt, safe='')}"
        params = {
            "model": model,
            "width": width,
            "height": height,
            "seed": seed,
            "quality": os.getenv("AURORA_IMAGE_QUALITY", "high"),
        }
        resp = self._request_with_retry(
            "GET", url, headers={"Authorization": f"Bearer {token}", "Accept": "image/*"},
            params=params, timeout=120,
        )
        if resp is not None and "image" in resp.headers.get("Content-Type", "").lower() and len(resp.content) > 1024:
            return resp.content
        return None

    def _fetch_local_diffusers(self, prompt: str, width: int, height: int, seed: int) -> Optional[bytes]:
        """Optional local open-weight backend. Install torch/diffusers and provide a model id."""
        model = os.getenv("AURORA_LOCAL_IMAGE_MODEL", "").strip()
        if not model:
            return None
        try:
            import torch
            from diffusers import AutoPipelineForText2Image, FluxPipeline
            with self._pipeline_lock:
                if self._pipeline is None or self._pipeline_model != model:
                    dtype = torch.bfloat16 if torch.cuda.is_available() else torch.float32
                    pipeline_class = FluxPipeline if "flux" in model.lower() else AutoPipelineForText2Image
                    self._pipeline = pipeline_class.from_pretrained(model, torch_dtype=dtype)
                    if torch.cuda.is_available():
                        self._pipeline.enable_model_cpu_offload()
                    else:
                        self._pipeline.to("cpu")
                    self._pipeline_model = model
                generator = torch.Generator(device="cuda" if torch.cuda.is_available() else "cpu").manual_seed(seed)
                result = self._pipeline(prompt=prompt, width=width, height=height, generator=generator, num_inference_steps=4 if "schnell" in model.lower() else 25)
                image = result.images[0]
            buf = io.BytesIO()
            image.convert("RGB").save(buf, format="PNG", optimize=True)
            return buf.getvalue()
        except Exception as exc:  # optional dependency/model/hardware failures must allow provider fallback
            log.warning("Local Diffusers image backend unavailable (%s)", type(exc).__name__)
            return None

    def _fetch_pollinations(self, prompt: str, width: int, height: int, seed: int) -> Optional[bytes]:
        encoded = urllib.parse.quote(prompt)
        url = f"https://image.pollinations.ai/prompt/{encoded}"
        params = {"width": width, "height": height, "seed": seed, "nologo": "true"}
        resp = self._request_with_retry(
            "GET", url, params=params, headers={"User-Agent": _USER_AGENT},
            timeout=50, attempts=3,
        )
        if resp is not None and "image" in resp.headers.get("Content-Type", "") and len(resp.content) > 1024:
            return resp.content
        return None

    def _fetch_hf_providers(self, prompt: str, width: int, height: int, seed: int) -> Optional[bytes]:
        """Use Hugging Face's unified Inference Providers router (auto-failover)."""
        # Keep the existing read-only Hub token available to legacy Hub operations.
        # The dedicated inference token takes precedence for routed provider calls.
        token = os.getenv("HF_TOKEN2") or os.getenv("HF_TOKEN")
        if not token:
            return None
        if os.getenv("AURORA_ALLOW_PAID_INFERENCE", "false").lower() not in {"1", "true", "yes"} or not getattr(self._local, "allow_paid_inference", False):
            return None
        try:
            from huggingface_hub import InferenceClient
            client = InferenceClient(
                provider=os.getenv("AURORA_HF_IMAGE_PROVIDER", "auto"),
                api_key=token,
                timeout=int(os.getenv("AURORA_HF_IMAGE_TIMEOUT", "180")),
            )
            image = client.text_to_image(
                prompt,
                model=os.getenv("AURORA_HF_IMAGE_MODEL", "black-forest-labs/FLUX.1-schnell"),
                width=min(width, 1024),
                height=min(height, 1024),
                seed=seed,
            )
            output = io.BytesIO()
            image.save(output, format="PNG")
            return output.getvalue()
        except Exception as exc:  # noqa: BLE001 - provider failures allow fallback
            log.warning("Hugging Face Inference Providers image generation failed (%s)", type(exc).__name__)
            return None

    def _fetch_hf_inference(self, prompt: str, width: int, height: int, seed: int) -> Optional[bytes]:
        token = os.getenv("HF_TOKEN")
        if not token:
            return None
        if os.getenv("AURORA_ALLOW_PAID_INFERENCE", "false").lower() not in {"1", "true", "yes"} or not getattr(self._local, "allow_paid_inference", False):
            return None
        model = os.getenv("HF_IMAGE_MODEL", "black-forest-labs/FLUX.1-schnell")
        url = f"https://router.huggingface.co/hf-inference/models/{model}"
        payload = {"inputs": prompt, "parameters": {"width": min(width, 1024), "height": min(height, 1024), "seed": seed}}
        resp = self._request_with_retry(
            "POST", url, headers={"Authorization": f"Bearer {token}"}, json=payload, timeout=60
        )
        if resp is not None and len(resp.content) > 1024:
            return resp.content
        return None

    # ------------------------------------------------------------------ fallback
    def _render_local_fallback(self, title: str, prompt: str, width: int, height: int) -> bytes:
        """Clearly labelled placeholder so a failed provider never looks like a real result."""
        img = Image.new("RGB", (width, height), color=(15, 23, 42))
        draw = ImageDraw.Draw(img)
        for y in range(height):
            r = int(15 + (y / height) * 20)
            g = int(23 + (y / height) * 45)
            b = int(42 + (y / height) * 85)
            draw.line([(0, y), (width, y)], fill=(r, g, b))

        margin = max(24, width // 20)
        draw.rectangle([margin, margin, width - margin, height - margin], outline=(56, 189, 248), width=4)

        def font(size: int):
            try:
                return ImageFont.load_default(size=size)
            except TypeError:  # very old Pillow
                return ImageFont.load_default()

        big, small = font(max(18, width // 38)), font(max(14, width // 56))
        x, y = margin + 32, margin + 32
        draw.text((x, y), "AURORA VISUAL - PLACEHOLDER", fill=(56, 189, 248), font=big)
        y += max(18, width // 38) * 2
        draw.text(
            (x, y),
            "No image provider responded. Set HF_TOKEN or retry later.",
            fill=(251, 191, 36),
            font=small,
        )
        y += max(14, width // 56) * 3
        wrap_at = max(20, (width - 2 * (margin + 32)) // max(7, width // 110))
        for line in textwrap.wrap(prompt, width=wrap_at)[:12]:
            draw.text((x, y), line, fill=(241, 245, 249), font=small)
            y += max(14, width // 56) + 8

        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()
