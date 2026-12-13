"""AURORA Video Engine - renders narrated multi-scene MP4 videos on CPU.

Each scene becomes one image (via the image engine) plus narration (edge-tts). If voice
synthesis is unreachable the scene is rendered silent instead of failing the whole video.
"""

from __future__ import annotations

import asyncio
import logging
import os
import json
import hashlib
import subprocess
import tempfile
import threading
import urllib.parse
from pathlib import Path
from typing import List

import requests

import edge_tts
from moviepy.editor import AudioFileClip, ImageClip, concatenate_videoclips
from moviepy.video.fx.all import fadein, fadeout
from PIL import Image, ImageDraw, ImageFont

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
        # Keep the legacy single-provider setting working; otherwise use the
        # configurable multi-provider chain and always retain the local renderer.
        strict_ai = bool(
            data.get("require_ai_video")
            or str(data.get("video_mode", "")).lower() == "ai_only"
            or str(data.get("generation_mode", "")).lower() == "ai_only"
        )
        selected = os.getenv("AURORA_VIDEO_PROVIDER", "").strip().lower()
        if strict_ai:
            # Explicit AI-only requests must never silently degrade to a slideshow
            # or a different provider. The selected LTX adapter owns the failure.
            providers = ["huggingface_zerogpu"]
        elif selected:
            providers = [selected, "local"]
        else:
            configured = os.getenv(
                "AURORA_VIDEO_PROVIDERS",
                "huggingface_zerogpu,fal,huggingface_providers,pollinations,local",
            )
            allowed = {"huggingface_zerogpu", "fal", "huggingface_providers", "pollinations", "wan_diffusers", "local"}
            providers = [item.strip().lower() for item in configured.split(",") if item.strip().lower() in allowed]
            if "local" not in providers:
                providers.append("local")

        for provider in providers:
            try:
                if provider == "huggingface_zerogpu":
                    remote_path = self._build_hf_zerogpu_video(title, data)
                elif provider == "fal":
                    remote_path = self._build_fal_video(title, data)
                elif provider == "huggingface_providers":
                    remote_path = self._build_hf_video(title, data)
                elif provider == "pollinations":
                    remote_path = self._build_pollinations_video(title, data)
                elif provider == "wan_diffusers":
                    remote_path = self._build_wan_diffusers_video(title, data)
                elif provider == "local":
                    remote_path = None
                else:
                    remote_path = None
                if remote_path is not None:
                    self.last_provider = {
                        "huggingface_zerogpu": "huggingface-zerogpu-ltx-2.3",
                        "huggingface_providers": "huggingface-inference-providers",
                        "wan_diffusers": "wan2.1-diffusers",
                    }.get(provider, provider)
                    return remote_path
            except Exception as exc:  # provider outages must not disable ordinary local rendering
                log.warning("Video provider %s failed (%s); trying the next provider.", provider, type(exc).__name__)
                if strict_ai:
                    raise ValidationError(f"AI-only video generation failed via {provider}: {exc}") from exc
            if strict_ai and remote_path is None:
                raise ValidationError(
                    "AI-only video generation did not return a generated video. "
                    "Check AURORA_HF_ZEROGPU_ENABLED, HF_TOKEN2/HF_TOKEN, Space availability, and logs."
                )

        if strict_ai:
            raise ValidationError("AI-only video generation could not be completed; no fallback was used.")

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
                    {"prompt": prompt, "seed": 100 + idx,
                     "allow_paid_inference": bool(data.get("allow_paid_inference", False))},
                    {"width": int(os.getenv("AURORA_VIDEO_WIDTH", "854")), "height": int(os.getenv("AURORA_VIDEO_HEIGHT", "480"))},
                )
                temp_assets.append(img_path)
                overlay_text = str(scene.get("overlay_text") or scene.get("caption") or scene.get("title") or "").strip()
                if overlay_text:
                    overlay_path = self._make_scene_overlay(img_path, overlay_text[:180])
                    temp_assets.append(overlay_path)
                    img_path = overlay_path

                audio_clip = self._narrate(narration, voice, temp_assets)
                if audio_clip is not None:
                    audio_clips.append(audio_clip)
                    default_duration = max(audio_clip.duration + 0.4, 2.5)
                else:
                    default_duration = max(len(narration.split()) / 2.5, 2.5)
                try:
                    duration = float(scene.get("duration", default_duration))
                except (TypeError, ValueError):
                    duration = default_duration
                duration = max(2.0, min(30.0, duration))

                img_clip = ImageClip(str(img_path)).set_duration(duration)
                transition = str(data.get("transition", "fade")).lower()
                if transition not in {"fade", "none"}:
                    transition = "fade"
                if transition == "fade":
                    fade_seconds = min(0.45, duration / 4)
                    img_clip = fadein(img_clip, fade_seconds)
                    img_clip = fadeout(img_clip, fade_seconds)
                if audio_clip is not None:
                    img_clip = img_clip.set_audio(audio_clip)
                clips.append(img_clip)

            final_video = concatenate_videoclips(clips, method="chain")
            out_tmp = tempfile.NamedTemporaryFile(delete=False, suffix=self.extension)
            out_path = Path(out_tmp.name)
            out_tmp.close()

            # MoviePy otherwise writes its intermediate AAC file into the
            # process working directory, which may be read-only on hosted runtimes.
            audio_tmp = tempfile.NamedTemporaryFile(
                prefix="aurora-moviepy-", delete=False, suffix=".m4a"
            )
            audio_tmp_path = Path(audio_tmp.name)
            audio_tmp.close()
            audio_tmp_path.unlink(missing_ok=True)

            render_fps = max(12, min(24, int(os.getenv("AURORA_VIDEO_FPS", "20"))))
            final_video.write_videofile(
                str(out_path),
                fps=render_fps,
                codec="libx264",
                audio_codec="aac",
                preset="ultrafast",
                threads=1,
                temp_audiofile=str(audio_tmp_path),
                remove_temp=True,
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
            if "audio_tmp_path" in locals():
                audio_tmp_path.unlink(missing_ok=True)
            if not success and out_path is not None:
                out_path.unlink(missing_ok=True)

    @staticmethod
    def _make_scene_overlay(source: Path, text: str) -> Path:
        """Render a readable lower-third caption without external font services."""
        handle = tempfile.NamedTemporaryFile(delete=False, suffix=".png")
        output_path = Path(handle.name)
        handle.close()
        try:
            with Image.open(source).convert("RGBA") as image:
                width, height = image.size
                overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
                draw = ImageDraw.Draw(overlay)
                font = ImageFont.load_default()
                max_width = max(120, width - 100)
                lines = []
                current = ""
                for word in text.split():
                    candidate = (current + " " + word).strip()
                    if current and draw.textbbox((0, 0), candidate, font=font)[2] > max_width:
                        lines.append(current)
                        current = word
                    else:
                        current = candidate
                if current:
                    lines.append(current)
                lines = lines[:3]
                box_height = min(height // 2, 28 + len(lines) * 28)
                top = height - box_height
                draw.rectangle((0, top, width, height), fill=(8, 14, 28, 190))
                y = top + 12
                for line in lines:
                    draw.text((36, y), line, font=font, fill=(255, 255, 255, 255))
                    y += 28
                Image.alpha_composite(image, overlay).convert("RGB").save(output_path, format="PNG")
            return output_path
        except Exception:
            output_path.unlink(missing_ok=True)
            raise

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



    @staticmethod
    def _verify_generative_mp4(path: Path) -> None:
        """Fail closed unless the MP4 decodes and contains changing video frames."""
        if path.stat().st_size < 5000 or path.stat().st_size > 100_000_000:
            raise ValidationError("Hugging Face ZeroGPU returned an empty or oversized MP4.")
        with path.open("rb") as stream:
            stream.seek(4)
            if stream.read(4) != b"ftyp":
                raise ValidationError("Hugging Face ZeroGPU returned an invalid MP4 container.")
        try:
            probe = subprocess.run(
                ["ffprobe", "-v", "error", "-select_streams", "v:0",
                 "-show_entries", "stream=codec_type,duration,nb_frames:format=duration",
                 "-of", "json", str(path)],
                capture_output=True, text=True, timeout=20, check=True,
            )
            metadata = json.loads(probe.stdout or "{}")
            streams = metadata.get("streams") or []
            if not streams or streams[0].get("codec_type") != "video":
                raise ValidationError("Hugging Face output contains no decodable video stream.")
            duration = float(streams[0].get("duration") or metadata.get("format", {}).get("duration") or 0)
            if duration < 0.5:
                raise ValidationError("Hugging Face output is too short to verify as a video.")
            frame_hashes = []
            for timestamp in (min(0.25, duration / 4), max(0.25, duration - 0.25)):
                decoded = subprocess.run(
                    ["ffmpeg", "-v", "error", "-ss", str(timestamp), "-i", str(path),
                     "-frames:v", "1", "-vf", "scale=32:32", "-f", "rawvideo",
                     "-pix_fmt", "rgb24", "pipe:1"],
                    capture_output=True, timeout=20, check=True,
                )
                if not decoded.stdout:
                    raise ValidationError("Hugging Face output contains undecodable video frames.")
                frame_hashes.append(hashlib.sha256(decoded.stdout).digest())
            if frame_hashes[0] == frame_hashes[1]:
                raise ValidationError(
                    "Hugging Face output has identical sampled frames; refusing to label a static-image conversion as AI video."
                )
        except ValidationError:
            raise
        except (FileNotFoundError, subprocess.SubprocessError, ValueError, json.JSONDecodeError) as exc:
            raise ValidationError(
                f"Could not verify generated video frames ({type(exc).__name__}); ffmpeg and ffprobe are required."
            ) from exc

    def _build_hf_zerogpu_video(self, title: str, data: dict) -> Path | None:
        """Generate real text-to-video through the verified LTX-2.3 Gradio Space."""
        enabled = os.getenv("AURORA_HF_ZEROGPU_ENABLED", "false").strip().lower()
        strict_ai = bool(data.get("require_ai_video"))
        if enabled not in {"1", "true", "yes"}:
            if strict_ai:
                raise ValidationError("Hugging Face ZeroGPU is disabled; set AURORA_HF_ZEROGPU_ENABLED=true.")
            return None
        token = os.getenv("HF_TOKEN2") or os.getenv("HF_TOKEN")
        if not token:
            if strict_ai:
                raise ValidationError("Hugging Face ZeroGPU needs HF_TOKEN2 or HF_TOKEN; no token value is logged.")
            return None
        space = os.getenv("AURORA_HF_ZEROGPU_SPACE", "Lightricks/LTX-2-3").strip()
        api_name = os.getenv("AURORA_HF_ZEROGPU_API", "/generate_video").strip()
        scenes = data.get("scenes") if isinstance(data.get("scenes"), list) else []
        prompt = str(data.get("prompt") or " ".join(
            str(scene.get("prompt") or scene.get("text") or "")
            for scene in scenes if isinstance(scene, dict)
        ) or title).strip()[:2000]
        if not prompt:
            raise ValidationError("A non-empty text-to-video prompt is required.")
        try:
            duration = float(data.get("duration", os.getenv("AURORA_HF_ZEROGPU_DURATION", "2")))
        except (TypeError, ValueError):
            duration = 2.0
        duration = min(10.0, max(1.0, duration))
        output_path: Path | None = None
        try:
            import inspect
            from gradio_client import Client

            # Gradio Client authentication was named hf_token in older releases
            # and token in newer releases. Match the installed public signature.
            client_parameters = inspect.signature(Client).parameters
            if "token" in client_parameters:
                auth_kwargs = {"token": token}
            elif "hf_token" in client_parameters:
                auth_kwargs = {"hf_token": token}
            else:
                raise ValidationError(
                    "Installed gradio_client exposes neither token nor hf_token authentication."
                )
            client = Client(space, verbose=False, **auth_kwargs)
            # Current Space app.py order: input_image, prompt, duration,
            # enhance_prompt, seed, randomize_seed, height, width.
            result = client.predict(
                None, prompt, duration, True,
                int(data.get("seed", 42)), True, 1024, 1536,
                api_name=api_name,
            )
            video_result = result[0] if isinstance(result, (tuple, list)) else result
            if isinstance(video_result, dict):
                video_result = (video_result.get("video") or video_result.get("path")
                                or video_result.get("name") or video_result.get("url"))
                if isinstance(video_result, dict):
                    video_result = video_result.get("path") or video_result.get("url")
            if isinstance(video_result, (bytes, bytearray)):
                raw = bytes(video_result)
            elif isinstance(video_result, (str, os.PathLike)) and Path(video_result).is_file():
                raw = Path(video_result).read_bytes()
            else:
                raise ValidationError("Hugging Face returned no local video file; check the Space queue and Gradio response.")
            if len(raw) > 100_000_000:
                raise ValidationError("Hugging Face ZeroGPU video exceeds the 100 MB output limit.")
            handle = tempfile.NamedTemporaryFile(delete=False, suffix=self.extension)
            output_path = Path(handle.name)
            with handle:
                handle.write(raw)
            self._verify_generative_mp4(output_path)
            return output_path
        except ValidationError:
            if output_path:
                output_path.unlink(missing_ok=True)
            raise
        except Exception as exc:  # surface auth, queue, quota, timeout and endpoint errors to callers
            if output_path:
                output_path.unlink(missing_ok=True)
            message = str(exc).replace(token, "[REDACTED]")[:500]
            status = getattr(exc, "status_code", None)
            category = "provider error"
            lowered = message.lower()
            if status in (401, 403) or "unauthorized" in lowered or "forbidden" in lowered:
                category = "authentication/permission error"
            elif status == 429 or "quota" in lowered or "rate limit" in lowered or "queue" in lowered:
                category = "quota/queue error"
            elif "timeout" in lowered or "timed out" in lowered:
                category = "timeout"
            log.exception("Hugging Face ZeroGPU %s", category)
            raise ValidationError(f"Hugging Face ZeroGPU {category} ({type(exc).__name__}): {message}") from exc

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

    def _build_hf_video(self, title: str, data: dict) -> Path | None:
        """Generate MP4 through Hugging Face's unified, auto-routed provider API."""
        # Prefer the dedicated inference credential while preserving HF_TOKEN
        # as a backwards-compatible fallback for existing deployments.
        token = os.getenv("HF_TOKEN2") or os.getenv("HF_TOKEN")
        if not token:
            return None
        if os.getenv("AURORA_ALLOW_PAID_INFERENCE", "false").lower() not in {"1", "true", "yes"} or not data.get("allow_paid_inference"):
            log.info("Hugging Face video inference skipped without explicit paid-inference approval.")
            return None
        scenes = data.get("scenes") if isinstance(data.get("scenes"), list) else []
        prompt = str(data.get("prompt") or " ".join(
            str(scene.get("prompt") or scene.get("text") or "")
            for scene in scenes if isinstance(scene, dict)
        ) or title).strip()[:2000]
        try:
            from huggingface_hub import InferenceClient
            client = InferenceClient(
                provider=os.getenv("AURORA_HF_VIDEO_PROVIDER", "auto"),
                api_key=token,
                timeout=int(os.getenv("AURORA_HF_VIDEO_TIMEOUT", "600")),
            )
            video = client.text_to_video(
                prompt,
                model=os.getenv("AURORA_HF_VIDEO_MODEL", "Wan-AI/Wan2.2-TI2V-5B"),
            )
            if not isinstance(video, (bytes, bytearray)) or len(video) > 100_000_000:
                raise ValidationError("Hugging Face returned an invalid or oversized video.")
            handle = tempfile.NamedTemporaryFile(delete=False, suffix=self.extension)
            output_path = Path(handle.name)
            with handle:
                handle.write(video)
            with output_path.open("rb") as video_file:
                video_file.seek(4)
                if output_path.stat().st_size < 5000 or video_file.read(4) != b"ftyp":
                    raise ValidationError("Hugging Face returned an invalid MP4.")
            return output_path
        except Exception as exc:  # noqa: BLE001 - try next provider
            log.warning("Hugging Face video inference failed (%s)", type(exc).__name__)
            if "output_path" in locals():
                output_path.unlink(missing_ok=True)
            return None

    def _build_pollinations_video(self, title: str, data: dict) -> Path | None:

        """Optional hosted video provider. Requires a Pollinations key and may be billable."""
        token = os.getenv("POLLINATIONS_API_KEY")
        if not token:
            log.warning("Pollinations video selected but POLLINATIONS_API_KEY is not configured; using local slideshow.")
            return None
        if os.getenv("AURORA_ALLOW_PAID_INFERENCE", "false").lower() not in {"1", "true", "yes"} or not data.get("allow_paid_inference"):
            log.info("Pollinations video skipped without explicit paid-inference approval.")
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
