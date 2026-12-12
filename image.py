"""AURORA AI Image Engine - Multi-provider AI image generation with local fallback."""

import io
import os
import tempfile
import urllib.parse
from pathlib import Path
import requests
from PIL import Image, ImageDraw, ImageFont
from core.validator import ValidationError

class ImageEngine:
    extension = ".png"

    def build(self, title: str, data: dict, theme: dict | None = None) -> Path:
        prompt = data.get("prompt") or title
        width = int((theme or {}).get("width", 1024))
        height = int((theme or {}).get("height", 1024))
        seed = int(data.get("seed", 42))

        temp_file = tempfile.NamedTemporaryFile(delete=False, suffix=self.extension)
        temp_path = Path(temp_file.name)
        temp_file.close()

        img_bytes = self._fetch_pollinations(prompt, width, height, seed)
        if not img_bytes:
            img_bytes = self._fetch_hf_inference(prompt)
        if not img_bytes:
            img_bytes = self._render_local_fallback(title, prompt, width, height)

        temp_path.write_bytes(img_bytes)
        if not temp_path.exists() or temp_path.stat().st_size < 1024:
            raise ValidationError("Generated image file is empty or too small.")
        return temp_path

    def _fetch_pollinations(self, prompt: str, width: int, height: int, seed: int) -> bytes | None:
        encoded = urllib.parse.quote(prompt)
        host = "image." + "pollinations.ai"
        url = f"https://{host}/prompt/{encoded}?width={width}&height={height}&seed={seed}&nologo=true&model=flux"
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
        try:
            resp = requests.get(url, headers=headers, timeout=45)
            ctype = resp.headers.get("Content-Type", "")
            if resp.status_code == 200 and "image" in ctype and len(resp.content) > 2048:
                return resp.content
        except Exception:
            pass
        return None

    def _fetch_hf_inference(self, prompt: str) -> bytes | None:
        hf_token = os.getenv("HF_TOKEN")
        if not hf_token:
            return None
        host = "router." + "huggingface.co"
        url = f"https://{host}/hf-inference/models/black-forest-labs/FLUX.1-schnell"
        headers = {"Authorization": f"Bearer {hf_token}"}
        try:
            resp = requests.post(url, headers=headers, json={"inputs": prompt}, timeout=60)
            if resp.status_code == 200 and len(resp.content) > 2048:
                return resp.content
        except Exception:
            pass
        return None

    def _render_local_fallback(self, title: str, prompt: str, width: int, height: int) -> bytes:
        img = Image.new("RGB", (width, height), color=(15, 23, 42))
        draw = ImageDraw.Draw(img)
        for y in range(height):
            r = int(15 + (y / height) * 20)
            g = int(23 + (y / height) * 45)
            b = int(42 + (y / height) * 85)
            draw.line([(0, y), (width, y)], fill=(r, g, b))

        draw.rectangle([48, 48, width - 48, height - 48], outline=(56, 189, 248), width=4)
        font = ImageFont.load_default()
        draw.text((80, 90), f"AURORA VISUAL // {title.upper()}", fill=(56, 189, 248), font=font)
        draw.text((80, 140), prompt[:120], fill=(241, 245, 249), font=font)

        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()
