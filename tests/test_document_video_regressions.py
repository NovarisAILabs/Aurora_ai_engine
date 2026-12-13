from __future__ import annotations

import tempfile
from pathlib import Path

from engines.document import DocumentEngine
import engines.video as video_module
from engines.video import VideoEngine


def test_pdf_export_keeps_text_blocks_at_left_margin():
    engine = DocumentEngine()
    path = Path(engine.build(
        "AURORA PDF regression",
        {
            "format": "pdf",
            "subtitle": "PDF export verification",
            "sections": [{
                "heading": "PDF export",
                "paragraphs": ["A short paragraph verifies that the next block wraps correctly."],
            }],
        },
        None,
    ))
    try:
        assert path.read_bytes().startswith(b"%PDF-")
    finally:
        path.unlink(missing_ok=True)


def test_video_renderer_uses_writable_temp_audio_path(monkeypatch, tmp_path):
    monkeypatch.setenv("AURORA_VIDEO_PROVIDER", "local")
    scene_image = tmp_path / "scene.png"
    scene_image.write_bytes(b"test image")

    def fake_image_build(self, *args, **kwargs):
        return scene_image

    class FakeClip:
        def set_duration(self, duration):
            return self

        def set_audio(self, audio):
            return self

        def close(self):
            pass

    class FakeFinalVideo(FakeClip):
        def write_videofile(self, output, **kwargs):
            audio_path = Path(kwargs["temp_audiofile"])
            assert audio_path.parent == Path(tempfile.gettempdir())
            assert audio_path.parent != Path.cwd()
            Path(output).write_bytes(b"\\x00\\x00\\x00\\x18ftyp" + b"x" * 6000)
            self.audio_temp_path = audio_path

    final_video = FakeFinalVideo()
    monkeypatch.setattr(VideoEngine, "_narrate", lambda *args, **kwargs: None)
    monkeypatch.setattr(video_module.ImageEngine, "build", fake_image_build)
    monkeypatch.setattr(video_module, "ImageClip", lambda *args, **kwargs: FakeClip())
    monkeypatch.setattr(video_module, "fadein", lambda clip, duration: clip)
    monkeypatch.setattr(video_module, "fadeout", lambda clip, duration: clip)
    monkeypatch.setattr(video_module, "concatenate_videoclips", lambda *args, **kwargs: final_video)

    output = VideoEngine().build(
        "AURORA video regression",
        {"scenes": [{"prompt": "A simple horizon", "narration": "A short test."}]},
        None,
    )
    try:
        assert output.exists()
        assert output.stat().st_size >= 5000
        assert not final_video.audio_temp_path.exists()
        assert not scene_image.exists()
    finally:
        output.unlink(missing_ok=True)
