import json
from pathlib import Path
from types import SimpleNamespace
import sys

import pytest

from core.validator import ValidationError
from engines.video import VideoEngine


def bare_engine():
    engine = VideoEngine.__new__(VideoEngine)
    engine.last_provider = "local-slideshow"
    engine.image_engine = None
    engine._wan_pipeline = None
    engine._wan_model = None
    return engine


def test_ai_only_request_never_falls_back_to_local(monkeypatch):
    monkeypatch.delenv("AURORA_VIDEO_PROVIDER", raising=False)
    engine = bare_engine()

    def fail_provider(title, data):
        raise ValidationError("quota/queue error")

    engine._build_hf_zerogpu_video = fail_provider
    with pytest.raises(ValidationError, match="AI-only video generation failed"):
        engine.build("Test", {"prompt": "moving city", "require_ai_video": True})


def test_ai_only_rejects_disabled_provider(monkeypatch):
    monkeypatch.setenv("AURORA_HF_ZEROGPU_ENABLED", "false")
    monkeypatch.delenv("HF_TOKEN2", raising=False)
    monkeypatch.delenv("HF_TOKEN", raising=False)
    engine = bare_engine()
    with pytest.raises(ValidationError, match="disabled"):
        engine._build_hf_zerogpu_video("Test", {"prompt": "moving city", "require_ai_video": True})


def test_hf_zerogpu_prefers_hf_token2_and_uses_verified_schema(monkeypatch, tmp_path):
    monkeypatch.setenv("AURORA_HF_ZEROGPU_ENABLED", "true")
    monkeypatch.setenv("HF_TOKEN2", "preferred-token")
    monkeypatch.setenv("HF_TOKEN", "fallback-token")
    video_path = tmp_path / "generated.mp4"
    video_path.write_bytes(b"\x00\x00\x00\x18ftyp" + b"x" * 6000)
    calls = {}

    class FakeClient:
        def __init__(self, space, hf_token, verbose):
            calls["space"] = space
            calls["token"] = hf_token

        def predict(self, *args, api_name):
            calls["args"] = args
            calls["api_name"] = api_name
            return (str(video_path), 42)

    monkeypatch.setitem(sys.modules, "gradio_client", SimpleNamespace(Client=FakeClient))
    engine = bare_engine()
    engine._verify_generative_mp4 = lambda path: None
    result = engine._build_hf_zerogpu_video("Test", {"prompt": "moving city", "duration": 2})
    assert result is not None and result.exists()
    assert calls["token"] == "preferred-token"
    assert calls["space"] == "Lightricks/LTX-2-3"
    assert calls["api_name"] == "/generate_video"
    assert calls["args"] == (None, "moving city", 2.0, True, 42, True, 1024, 1536)


def test_hf_zerogpu_supports_legacy_hf_token_client(monkeypatch, tmp_path):
    monkeypatch.setenv("AURORA_HF_ZEROGPU_ENABLED", "true")
    monkeypatch.setenv("HF_TOKEN2", "preferred-token")
    video_path = tmp_path / "generated.mp4"
    video_path.write_bytes(b"\x00\x00\x00\x18ftyp" + b"x" * 6000)
    calls = {}

    class LegacyClient:
        def __init__(self, space, hf_token, verbose):
            calls["space"] = space
            calls["token"] = hf_token

        def predict(self, *args, api_name):
            return str(video_path)

    monkeypatch.setitem(sys.modules, "gradio_client", SimpleNamespace(Client=LegacyClient))
    engine = bare_engine()
    engine._verify_generative_mp4 = lambda path: None
    result = engine._build_hf_zerogpu_video("Test", {"prompt": "moving city"})
    assert result is not None
    assert result.read_bytes() == video_path.read_bytes()
    assert calls["token"] == "preferred-token"
    result.unlink(missing_ok=True)


@pytest.mark.parametrize("same_frames", [True, False])
def test_ai_video_validator_rejects_static_frame_conversion(monkeypatch, tmp_path, same_frames):
    path = tmp_path / "sample.mp4"
    path.write_bytes(b"\x00\x00\x00\x18ftyp" + b"x" * 6000)
    probe = SimpleNamespace(stdout=json.dumps({
        "streams": [{"codec_type": "video", "duration": "2.0"}],
        "format": {"duration": "2.0"},
    }), stderr="")
    frame_a = b"frame-a"
    frame_b = frame_a if same_frames else b"frame-b"
    results = [probe, SimpleNamespace(stdout=frame_a), SimpleNamespace(stdout=frame_b)]

    def fake_run(*args, **kwargs):
        return results.pop(0)

    monkeypatch.setattr("engines.video.subprocess.run", fake_run)
    if same_frames:
        with pytest.raises(ValidationError, match="identical sampled frames"):
            VideoEngine._verify_generative_mp4(path)
    else:
        VideoEngine._verify_generative_mp4(path)
