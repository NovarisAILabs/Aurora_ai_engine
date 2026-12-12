"""AURORA AI Image Engine - Generates AI images with multi-provider fallback."""

import os
import tempfile
import urllib.parse
from pathlib import Path
import requests
from core.validator import ValidationError

class ImageEngine:
    extension = ".png"

    def build(self, title: str, data: dict, theme: dict | None = None) -> Path:
        prompt = data.get("prompt") or title
        width = int((theme or {}).get("width", 1024))
        height = int((theme or {}).get("height", 1024))
        seed = data.get("seed", 42)

        temp_file = tempfile.NamedTemporaryFile(delete=False, suffix=self.extension)
        temp_path = Path(temp_file.name)
        temp_file.close()

        img_bytes = self._fetch_pollinations(prompt, width, height, seed)
        if not img_bytes:
            img_bytes = self._fetch_hf_inference(prompt)

        if not img_bytes:
            raise RuntimeError("All image generation providers failed or timed out.")

        temp_path.write_bytes(img_bytes)
        if not temp_path.exists() or temp_path.stat().st_size < 1024:
            raise ValidationError("Generated image file is empty or too small.")
        return temp_path

    def _fetch_pollinations(self, prompt: str, width: int, height: int, seed: int) -> bytes | None:
        encoded = urllib.parse.quote(prompt)
        host = "image." + "pollinations.ai"
        url = f"https://{host}/prompt/{encoded}?width={width}&height={height}&seed={seed}&nologo=true"
        try:
            resp = requests.get(url, timeout=45)
            if resp.status_code == 200 and len(resp.content) > 1024:
                return resp.content
        except Exception:
            pass
        return None

    def _fetch_hf_inference(self, prompt: str) -> bytes | None:
        hf_token = os.getenv("HF_TOKEN")
        if not hf_token:
            return None
        host = "api-inference." + "huggingface.co"
        url = f"https://{host}/models/black-forest-labs/FLUX.1-schnell"
        headers = {"Authorization": f"Bearer {hf_token}"}
        try:
            resp = requests.post(url, headers=headers, json={"inputs": prompt}, timeout=60)
            if resp.status_code == 200 and len(resp.content) > 1024:
                return resp.content
        except Exception:
            pass
        return None
