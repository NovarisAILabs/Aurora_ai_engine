"""Bounded media-reference storage and metadata/vision helpers for AURORA.

References are opaque UUIDs, stored only on the local service filesystem. No remote
URLs are fetched from user input. Hosted vision is opt-in and never silently billed.
"""
from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

from PIL import Image, ImageStat

from core.validator import ValidationError

MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MEDIA_DIR = Path(os.getenv("AURORA_MEDIA_DIR", tempfile.gettempdir())) / "aurora-media-refs"
MEDIA_DIR.mkdir(parents=True, exist_ok=True)
ALLOWED_VIDEO = {".mp4", ".mov", ".webm", ".m4v"}
ALLOWED_AUDIO = {".mp3", ".wav", ".m4a", ".ogg", ".aac", ".flac"}


def store_media(raw: bytes, filename: str, content_type: str | None = None) -> dict[str, Any]:
    if not raw or len(raw) > MAX_UPLOAD_BYTES:
        raise ValidationError("Media upload must be between 1 byte and 20 MB.")
    suffix = Path(filename or "").suffix.lower()[:10]
    kind = ""
    try:
        with Image.open(io.BytesIO(raw)) as image:
            image.verify()
        kind = "image"
        suffix = ".png" if suffix not in {".png", ".jpg", ".jpeg", ".webp", ".gif"} else suffix
    except Exception:
        if suffix in ALLOWED_VIDEO:
            kind = "video"
        elif suffix in ALLOWED_AUDIO:
            kind = "audio"
        else:
            raise ValidationError("Unsupported media. Upload a valid image, audio, or video file.")
    ref = uuid.uuid4().hex
    path = MEDIA_DIR / f"{ref}{suffix}"
    path.write_bytes(raw)
    record = {
        "media_ref": ref,
        "kind": kind,
        "filename": Path(filename or "upload").name[:160],
        "content_type": content_type or "application/octet-stream",
        "size_bytes": len(raw),
        "created_at": int(time.time()),
        "path": str(path),
    }
    (MEDIA_DIR / f"{ref}.json").write_text(json.dumps(record), encoding="utf-8")
    return record


def resolve_media_ref(ref: str, expected_kind: str | None = None) -> tuple[dict[str, Any], Path]:
    if not ref or len(ref) != 32 or any(c not in "0123456789abcdef" for c in ref.lower()):
        raise ValidationError("Invalid media reference.")
    metadata_path = MEDIA_DIR / f"{ref}.json"
    if not metadata_path.is_file():
        raise ValidationError("Media reference was not found or has expired.")
    record = json.loads(metadata_path.read_text(encoding="utf-8"))
    path = Path(record.get("path", "")).resolve()
    if path.parent != MEDIA_DIR.resolve() or not path.is_file():
        raise ValidationError("Media reference is no longer available.")
    if int(time.time()) - int(record.get("created_at", 0)) > 6 * 60 * 60:
        path.unlink(missing_ok=True)
        metadata_path.unlink(missing_ok=True)
        raise ValidationError("Media reference expired after six hours.")
    if expected_kind and record.get("kind") != expected_kind:
        raise ValidationError(f"This operation requires a {expected_kind} reference.")
    return record, path


def inspect_media(ref: str, allow_paid_inference: bool = False) -> dict[str, Any]:
    record, path = resolve_media_ref(ref)
    result: dict[str, Any] = {
        "media_ref": ref,
        "kind": record["kind"],
        "filename": record["filename"],
        "size_bytes": record["size_bytes"],
        "analysis_level": "metadata",
    }
    if record["kind"] == "image":
        with Image.open(path) as image:
            image.load()
            rgb = image.convert("RGB")
            stat = ImageStat.Stat(rgb.resize((64, 64)))
            result.update({
                "format": image.format,
                "width": image.width,
                "height": image.height,
                "aspect_ratio": round(image.width / max(1, image.height), 4),
                "mode": image.mode,
                "dominant_rgb_approx": [round(v) for v in stat.mean],
            })
        if allow_paid_inference and os.getenv("AURORA_ALLOW_PAID_INFERENCE", "false").lower() in {"1", "true", "yes"}:
            token = os.getenv("HF_TOKEN2") or os.getenv("HF_TOKEN")
            if token:
                try:
                    from huggingface_hub import InferenceClient
                    client = InferenceClient(provider=os.getenv("AURORA_HF_VISION_PROVIDER", "auto"), api_key=token, timeout=90)
                    with Image.open(path) as image:
                        description = client.image_to_text(image, model=os.getenv("AURORA_HF_VISION_MODEL", "Salesforce/blip-image-captioning-large"))
                    result["description"] = str(description)[:1200]
                    result["analysis_level"] = "vision-model"
                except Exception as exc:
                    result["vision_unavailable"] = type(exc).__name__
    else:
        probe = shutil.which("ffprobe")
        if probe:
            completed = subprocess.run(
                [probe, "-v", "error", "-show_entries", "format=duration,format_name:stream=codec_type,width,height,sample_rate,channels", "-of", "json", str(path)],
                capture_output=True, text=True, timeout=15, check=False,
            )
            if completed.returncode == 0:
                try:
                    result["probe"] = json.loads(completed.stdout)
                except json.JSONDecodeError:
                    result["probe"] = None
        result["analysis_level"] = "technical-metadata"
        result["content_understanding"] = "Technical metadata only unless an approved speech/vision model is enabled."
        if allow_paid_inference and os.getenv("AURORA_ALLOW_PAID_INFERENCE", "false").lower() in {"1", "true", "yes"}:
            token = os.getenv("HF_TOKEN2") or os.getenv("HF_TOKEN")
            if token:
                try:
                    from huggingface_hub import InferenceClient
                    client = InferenceClient(
                        provider=os.getenv("AURORA_HF_VISION_PROVIDER", "auto"),
                        api_key=token,
                        timeout=120,
                    )
                    if record["kind"] == "audio":
                        transcript = client.automatic_speech_recognition(
                            path.read_bytes(),
                            model=os.getenv("AURORA_HF_ASR_MODEL", "openai/whisper-large-v3-turbo"),
                        )
                        result["transcript"] = str(
                            transcript.get("text", "") if isinstance(transcript, dict) else getattr(transcript, "text", transcript)
                        )[:12000]
                        result["analysis_level"] = "speech-model"
                    elif record["kind"] == "video":
                        ffmpeg = shutil.which("ffmpeg")
                        duration = 0.0
                        try:
                            duration = float(result.get("probe", {}).get("format", {}).get("duration", 0))
                        except (TypeError, ValueError):
                            pass
                        if ffmpeg:
                            frame_descriptions = []
                            for index in range(3):
                                timestamp = max(0.0, duration * (index + 1) / 4) if duration else float(index * 2)
                                frame = subprocess.run(
                                    [ffmpeg, "-v", "error", "-ss", str(timestamp), "-i", str(path),
                                     "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "pipe:1"],
                                    capture_output=True, timeout=20, check=False,
                                )
                                if frame.returncode == 0 and frame.stdout:
                                    with Image.open(io.BytesIO(frame.stdout)) as image:
                                        caption = client.image_to_text(
                                            image, model=os.getenv("AURORA_HF_VISION_MODEL", "Salesforce/blip-image-captioning-large")
                                        )
                                    frame_descriptions.append({"timestamp_seconds": round(timestamp, 2), "description": str(caption)[:800]})
                            result["key_frames"] = frame_descriptions
                            result["analysis_level"] = "video-vision-model" if frame_descriptions else "technical-metadata"
                except Exception as exc:
                    result["semantic_analysis_unavailable"] = type(exc).__name__
    return result
