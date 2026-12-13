"""AURORA Video Engine - renders narrated multi-scene MP4 videos on CPU.

Each scene becomes one image (via the image engine) plus narration (edge-tts). If voice
synthesis is unreachable the scene is rendered silent instead of failing the whole video.
"""

from __future__ import annotations

import asyncio
import logging
import os
import tempfile
import threading
import urllib.parse
from pathlib import Path
from typing import List

import requests

import edge_tts
from moviepy.editor import AudioFileClip, ImageClip, concatenate_videoclips

from core.validator import ValidationError
from core.fal_inference import generate_media
from engines.image import ImageEngine

log = logging.getLogger("aurora.video")


class VideoEngine:
    extension = ".mp4"
    MAX_SCENES = 12
    MAX_TEXT_CHARS = 500

    def __init__(self) -> None:
        self.image_engine = ImageEngine()
        self.last_provider = "local-slideshow"
        self._wan_pipeline = None
        self._wan_model = None
        self._wan_lock = threading.Lock()

    def build(self, title: str, data: dict, theme: dict | None = None) -> Path:
        selected_provider = os.getenv("AURORA_VIDEO_PROVIDER", "local").strip().lower()
        if selected_provider == "wan_diffusers":
            wan_path = self._build_wan_diffusers_video(title, data)
            self.last_provider = "wan2.1-diffusers"
            return wan_path
        if selected_provider == "fal":
            remote_path = self._build_fal_video(title, data)
            if remote_path is not None:
                self.last_provider = "fal"
                return remote_path
        if selected_provider == "pollinations":
            remote_path = self._build_pollinations_video(title, data)
            if remote_path is not None:
                self.last_provider = "pollinations"
                return remote_path
        self.last_provider = "local-slideshow"
        scenes = data.get("scenes") or [{"prompt": title, "narration": title}]
        if not isinstance(scenes, list):
            raise ValidationError("'scenes' must be a list of {prompt, narration} objects.")
        if len(scenes) > self.MAX_SCENES:
            raise ValidationError(f"Too many scenes ({len(scenes)}); the limit is {self.MAX_SCENES}.")
        voice = str(data.get("voice", "en-US-AriaNeural"))

        clips: List = []
        audio_clips: List = []
        temp_assets: List[Path] = []
        out_path: Path | None = None
        final_video = None
        success = False

        try:
            for idx, scene in enumerate(scenes):
                if not isinstance(scene, dict):
                    raise ValidationError(f"Scene {idx + 1} must be an object with 'prompt' and 'narration'.")
                prompt = str(scene.get("prompt") or scene.get("text") or title)[: self.MAX_TEXT_CHARS]
                narration = str(scene.get("narration") or scene.get("text") or prompt)[: self.MAX_TEXT_CHARS]

                img_path = self.image_engine.build(
                    f"{title}_{idx}",
                    {"prompt": prompt, "seed": 100 + idx},
                    {"width": 1280, "height": 720},
                )
                temp_assets.append(img_path)

                audio_clip = self._narrate(narration, voice, temp_assets)
                if audio_clip is not None:
                    audio_clips.append(audio_clip)
                    duration = max(audio_clip.duration + 0.4, 2.5)
                else:
                    # ~2.5 spoken words per second, never shorter than 2.5s
                    duration = max(len(narration.split()) / 2.5, 2.5)

                img_clip = ImageClip(str(img_path)).set_duration(duration)
                if audio_clip is not None:
                    img_clip = img_clip.set_audio(audio_clip)
                clips.append(img_clip)

            final_video = concatenate_videoclips(clips, method="compose")
            out_tmp = tempfile.NamedTemporaryFile(delete=False, suffix=self.extension)
            out_path = Path(out_tmp.name)
            out_tmp.close()

            final_video.write_videofile(
                str(out_path),
                fps=24,
                codec="libx264",
                audio_codec="aac",
                logger=None,
            )

            if not out_path.exists() or out_path.stat().st_size < 5000:
                raise ValidationError("Generated MP4 video is empty or corrupted.")
            success = True
            return out_path
        finally:
            for clip in [final_video, *clips, *audio_clips]:
                try:
                    if clip is not None:
                        clip.close()
                except Exception:  # noqa: BLE001
                    pass
            for asset in temp_assets:
                asset.unlink(missing_ok=True)
            if not success and out_path is not None:
                out_path.unlink(missing_ok=True)

    def _build_wan_diffusers_video(self, title: str, data: dict) -> Path:
        """Run the open Wan2.1 1.3B model locally; requires CUDA and optional ML packages."""
        try:
            import torch
            from diffusers import AutoencoderKLWan, WanPipeline
            from diffusers.utils import export_to_video
        except ImportError as exc:
            raise ValidationError("Wan2.1 needs optional packages: install torch, diffusers, transformers and accelerate.") from exc
        if not torch.cuda.is_available():
            raise ValidationError("Wan2.1 local generation requires a CUDA GPU; use the local slideshow or a hosted provider instead.")
        scenes = data.get("scenes") if isinstance(data.get("scenes"), list) else []
        prompt = str(data.get("prompt") or " ".join(
            str(scene.get("prompt") or scene.get("text") or "") for scene in scenes if isinstance(scene, dict)
        ) or title).strip()[:2000]
        if not prompt:
            prompt = title
        model_id = os.getenv("AURORA_WAN_MODEL", "Wan-AI/Wan2.1-T2V-1.3B-Diffusers")
        try:
            with self._wan_lock:
                if self._wan_pipeline is None or self._wan_model != model_id:
                    vae = AutoencoderKLWan.from_pretrained(
                        model_id, subfolder="vae", torch_dtype=torch.float32
                    )
                    self._wan_pipeline = WanPipeline.from_pretrained(
                        model_id, vae=vae, torch_dtype=torch.bfloat16
                    )
                    self._wan_pipeline.enable_model_cpu_offload()
                    self._wan_model = model_id
                negative_prompt = str(data.get("negative_prompt") or
                    "blurry, low quality, distorted motion, flicker, text artifacts")[:500]
                result = self._wan_pipeline(
                    prompt=prompt,
                    negative_prompt=negative_prompt,
                    height=480,
                    width=832,
                    num_frames=81,
                    guidance_scale=5.0,
                )
                frames = result.frames[0]
            output = tempfile.NamedTemporaryFile(delete=False, suffix=self.extension)
            output_path = Path(output.name)
            output.close()
            export_to_video(frames, str(output_path), fps=15)
            with output_path.open("rb") as video_file:
                video_file.seek(4)
                if output_path.stat().st_size < 5000 or video_file.read(4) != b"ftyp":
                    raise ValidationError("Wan2.1 returned an invalid MP4.")
            return output_path
        except ValidationError:
            if "output_path" in locals():
                output_path.unlink(missing_ok=True)
            raise
        except Exception as exc:
            if "output_path" in locals():
                output_path.unlink(missing_ok=True)
            log.exception("Wan2.1 generation failed")
            raise ValidationError(f"Wan2.1 generation failed ({type(exc).__name__}).") from exc


    def _build_fal_video(self, title: str, data: dict) -> Path | None:
        """Generate video on a separately hosted fal GPU endpoint; opt-in and may be billable."""
        token = os.getenv("FAL_API_KEY") or os.getenv("FAL_KEY")
        model = os.getenv("AURORA_FAL_VIDEO_MODEL", "fal-ai/wan/v2.7/text-to-video").strip()
        if not token or not model:
            log.warning("fal video selected without FAL_API_KEY or AURORA_FAL_VIDEO_MODEL; using local slideshow.")
            return None
        if os.getenv("AURORA_ALLOW_PAID_INFERENCE", "false").lower() not in {"1", "true", "yes"} or not data.get("allow_paid_inference"):
            log.info("fal video skipped because paid inference was not explicitly approved.")
            return None
        scenes = data.get("scenes") if isinstance(data.get("scenes"), list) else []
        prompt = str(data.get("prompt") or " ".join(
            str(scene.get("prompt") or scene.get("text") or "")
            for scene in scenes if isinstance(scene, dict)
        ) or title).strip()[:2000]
        if not prompt:
            prompt = title
        try:
            duration = max(2, min(15, int(data.get("duration", 5))))
        except (TypeError, ValueError):
            duration = 5
        payload = {
            "prompt": prompt,
            "duration": duration,
            "aspect_ratio": str(data.get("aspect_ratio") or "16:9"),
            "resolution": str(data.get("resolution") or "720p"),
            "negative_prompt": str(data.get("negative_prompt") or "")[:500],
            "enable_safety_checker": True,
        }
        output_path: Path | None = None
        try:
            raw = generate_media(
                model, payload, "video",
                timeout_seconds=int(os.getenv("AURORA_FAL_VIDEO_TIMEOUT", "600")),
            )
            if not raw:
                return None
            handle = tempfile.NamedTemporaryFile(delete=False, suffix=self.extension)
            output_path = Path(handle.name)
            with handle:
                handle.write(raw)
            with output_path.open("rb") as video_file:
                video_file.seek(4)
                if output_path.stat().st_size < 5000 or video_file.read(4) != b"ftyp":
                    raise ValidationError("Hosted fal provider returned an invalid MP4.")
            return output_path
        except Exception as exc:  # hosted provider failure should preserve the local renderer
            log.warning("fal video generation failed (%s); falling back to local slideshow.", type(exc).__name__)
            if output_path:
                output_path.unlink(missing_ok=True)
            return None

    def _build_pollinations_video(self, title: str, data: dict) -> Path | None:

        """Optional hosted video provider. Requires a Pollinations key and may be billable."""
        token = os.getenv("POLLINATIONS_API_KEY")
        if not token:
            log.warning("Pollinations video selected but POLLINATIONS_API_KEY is not configured; using local slideshow.")
            return None
        scenes = data.get("scenes") if isinstance(data.get("scenes"), list) else []
        prompt = str(data.get("prompt") or " ".join(
            str(scene.get("prompt") or scene.get("text") or "") for scene in scenes if isinstance(scene, dict)
        ) or title).strip()[:2000]
        if not prompt:
            prompt = title
        try:
            duration = max(1, min(15, int(data.get("duration", 5))))
        except (TypeError, ValueError):
            duration = 5
        model = os.getenv("AURORA_POLLINATIONS_VIDEO_MODEL", "alibaba/wan-2.6")
        params = {
            "model": model,
            "duration": duration,
            "aspectRatio": str(data.get("aspect_ratio") or "16:9"),
            "audio": str(bool(data.get("audio", False))).lower(),
        }
        url = f"https://gen.pollinations.ai/video/{urllib.parse.quote(prompt, safe='')}"
        response = None
        output_path = None
        try:
            response = requests.get(
                url, params=params, headers={"Authorization": f"Bearer {token}", "Accept": "video/mp4"},
                timeout=(15, 300), stream=True,
            )
            if response.status_code != 200 or "video" not in response.headers.get("Content-Type", "").lower():
                log.warning("Pollinations video provider returned HTTP %s", response.status_code)
                return None
            handle = tempfile.NamedTemporaryFile(delete=False, suffix=self.extension)
            output_path = Path(handle.name)
            total = 0
            with handle:
                for chunk in response.iter_content(chunk_size=1024 * 256):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > 100_000_000:
                        raise ValidationError("Generated video exceeds the 100 MB output limit.")
                    handle.write(chunk)
            with output_path.open("rb") as video_file:
                video_file.seek(4)
                if output_path.stat().st_size < 5000 or video_file.read(4) != b"ftyp":
                    raise ValidationError("Hosted video provider returned an invalid MP4.")
            return output_path
        except ValidationError:
            if output_path:
                output_path.unlink(missing_ok=True)
            raise
        except Exception as exc:  # remote outage should preserve the local video path
            log.warning("Pollinations video generation failed (%s)", type(exc).__name__)
            if output_path:
                output_path.unlink(missing_ok=True)
            return None
        finally:
            if response is not None:
                response.close()

    def _narrate(self, text: str, voice: str, temp_assets: List[Path]):
        """Return an AudioFileClip for ``text`` or None when speech synthesis fails."""
        audio_tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".mp3")
        audio_path = Path(audio_tmp.name)
        audio_tmp.close()
        temp_assets.append(audio_path)
        try:
            asyncio.run(self._synthesize_voice(text, voice, str(audio_path)))
            if audio_path.stat().st_size < 200:
                raise RuntimeError("voice file is empty")
            return AudioFileClip(str(audio_path))
        except Exception as exc:  # noqa: BLE001
            log.warning("Narration failed (%s: %s); rendering scene without audio", type(exc).__name__, exc)
            return None

    async def _synthesize_voice(self, text: str, voice: str, output_path: str) -> None:
        communicate = edge_tts.Communicate(text, voice)
        await communicate.save(output_path)
