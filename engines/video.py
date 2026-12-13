"""AURORA Video Engine - renders narrated multi-scene MP4 videos on CPU.

Each scene becomes one image (via the image engine) plus narration (edge-tts). If voice
synthesis is unreachable the scene is rendered silent instead of failing the whole video.
"""

from __future__ import annotations

import asyncio
import logging
import tempfile
from pathlib import Path
from typing import List

import edge_tts
from moviepy.editor import AudioFileClip, ImageClip, concatenate_videoclips

from core.validator import ValidationError
from engines.image import ImageEngine

log = logging.getLogger("aurora.video")


class VideoEngine:
    extension = ".mp4"
    MAX_SCENES = 12
    MAX_TEXT_CHARS = 500

    def __init__(self) -> None:
        self.image_engine = ImageEngine()

    def build(self, title: str, data: dict, theme: dict | None = None) -> Path:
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
