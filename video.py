"""AURORA Video Engine - Renders narrated multi-scene MP4 videos on CPU."""

import asyncio
import tempfile
from pathlib import Path
import edge_tts
from moviepy.editor import AudioFileClip, ImageClip, concatenate_videoclips
from core.validator import ValidationError
from engines.image import ImageEngine

class VideoEngine:
    extension = ".mp4"

    def __init__(self):
        self.image_engine = ImageEngine()

    def build(self, title: str, data: dict, theme: dict | None = None) -> Path:
        scenes = data.get("scenes") or [{"prompt": title, "narration": title}]
        voice = data.get("voice", "en-US-AriaNeural")
        clips = []
        temp_assets = []

        try:
            for idx, scene in enumerate(scenes):
                prompt = scene.get("prompt") or scene.get("text") or title
                narration = scene.get("narration") or scene.get("text") or prompt

                img_path = self.image_engine.build(
                    f"{title}_{idx}",
                    {"prompt": prompt, "seed": 100 + idx},
                    {"width": 1280, "height": 720},
                )
                temp_assets.append(img_path)

                audio_tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".mp3")
                audio_path = Path(audio_tmp.name)
                audio_tmp.close()
                temp_assets.append(audio_path)

                asyncio.run(self._synthesize_voice(narration, voice, str(audio_path)))

                audio_clip = AudioFileClip(str(audio_path))
                duration = max(audio_clip.duration + 0.4, 2.5)
                img_clip = ImageClip(str(img_path)).set_duration(duration).set_audio(audio_clip)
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

            for c in clips:
                c.close()
            final_video.close()

            if not out_path.exists() or out_path.stat().st_size < 5000:
                raise ValidationError("Generated MP4 video is empty or corrupted.")
            return out_path
        finally:
            for asset in temp_assets:
                if asset.exists():
                    asset.unlink(missing_ok=True)

    async def _synthesize_voice(self, text: str, voice: str, output_path: str) -> None:
        communicate = edge_tts.Communicate(text, voice)
        await communicate.save(output_path)
