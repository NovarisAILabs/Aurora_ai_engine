"""Regression tests for the unified Hugging Face image/video provider adapters."""
import sys
from types import SimpleNamespace

from PIL import Image

from engines.image import ImageEngine
from engines.video import VideoEngine


def test_hf_image_provider_requires_both_approvals(monkeypatch):
    monkeypatch.setenv("HF_TOKEN", "test-token")
    monkeypatch.delenv("AURORA_ALLOW_PAID_INFERENCE", raising=False)
    engine = ImageEngine()
    engine._local.allow_paid_inference = True
    assert engine._fetch_hf_providers("test prompt", 512, 512, 42) is None

    monkeypatch.setenv("AURORA_ALLOW_PAID_INFERENCE", "true")
    engine._local.allow_paid_inference = False
    assert engine._fetch_hf_providers("test prompt", 512, 512, 42) is None


def test_hf_image_provider_prefers_hf_token2(monkeypatch):
    calls = {}

    class FakeClient:
        def __init__(self, **kwargs):
            calls.update(kwargs)

    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(InferenceClient=FakeClient))
    monkeypatch.setenv("HF_TOKEN", "read-only-token")
    monkeypatch.setenv("HF_TOKEN2", "inference-token")
    monkeypatch.setenv("AURORA_ALLOW_PAID_INFERENCE", "true")
    engine = ImageEngine()
    engine._local.allow_paid_inference = True
    engine._fetch_hf_providers("test", 512, 512, 1)
    assert calls["api_key"] == "inference-token"


def test_hf_image_provider_falls_back_to_hf_token(monkeypatch):
    calls = {}

    class FakeClient:
        def __init__(self, **kwargs):
            calls.update(kwargs)

    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(InferenceClient=FakeClient))
    monkeypatch.delenv("HF_TOKEN2", raising=False)
    monkeypatch.setenv("HF_TOKEN", "legacy-token")
    monkeypatch.setenv("AURORA_ALLOW_PAID_INFERENCE", "true")
    engine = ImageEngine()
    engine._local.allow_paid_inference = True
    engine._fetch_hf_providers("test", 512, 512, 1)
    assert calls["api_key"] == "legacy-token"


def test_hf_image_provider_uses_unified_router(monkeypatch):
    calls = {}

    class FakeClient:
        def __init__(self, **kwargs):
            calls["client"] = kwargs

        def text_to_image(self, prompt, **kwargs):
            calls["prompt"] = prompt
            calls["params"] = kwargs
            return Image.new("RGB", (64, 64), "blue")

    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(InferenceClient=FakeClient))
    monkeypatch.setenv("HF_TOKEN", "test-token")
    monkeypatch.setenv("AURORA_ALLOW_PAID_INFERENCE", "true")
    engine = ImageEngine()
    engine._local.allow_paid_inference = True

    result = engine._fetch_hf_providers("blue planet", 512, 512, 7)
    assert result and result.startswith(b"\x89PNG\r\n\x1a\n")
    assert calls["client"]["provider"] == "auto"
    assert calls["params"]["model"] == "black-forest-labs/FLUX.1-schnell"
    assert calls["params"]["seed"] == 7


def test_hf_video_provider_requires_both_approvals(monkeypatch):
    monkeypatch.setenv("HF_TOKEN", "test-token")
    monkeypatch.setenv("AURORA_ALLOW_PAID_INFERENCE", "true")
    engine = VideoEngine()
    assert engine._build_hf_video("sample", {"allow_paid_inference": False}) is None


def test_hf_video_provider_prefers_hf_token2(monkeypatch):
    calls = {}
    media = b"\x00\x00\x00\x18ftyp" + (b"m" * 6000)

    class FakeClient:
        def __init__(self, **kwargs):
            calls.update(kwargs)

        def text_to_video(self, prompt, **kwargs):
            return media

    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(InferenceClient=FakeClient))
    monkeypatch.setenv("HF_TOKEN", "read-only-token")
    monkeypatch.setenv("HF_TOKEN2", "inference-token")
    monkeypatch.setenv("AURORA_ALLOW_PAID_INFERENCE", "true")
    engine = VideoEngine()
    output = engine._build_hf_video("test", {"allow_paid_inference": True})
    try:
        assert output is not None
        assert calls["api_key"] == "inference-token"
    finally:
        if output:
            output.unlink(missing_ok=True)


def test_hf_video_provider_returns_validated_mp4(monkeypatch):
    calls = {}
    media = b"\x00\x00\x00\x18ftyp" + (b"m" * 6000)

    class FakeClient:
        def __init__(self, **kwargs):
            calls["client"] = kwargs

        def text_to_video(self, prompt, **kwargs):
            calls["prompt"] = prompt
            calls["params"] = kwargs
            return media

    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(InferenceClient=FakeClient))
    monkeypatch.setenv("HF_TOKEN", "test-token")
    monkeypatch.setenv("AURORA_ALLOW_PAID_INFERENCE", "true")
    engine = VideoEngine()

    output = engine._build_hf_video("sunset", {"allow_paid_inference": True})
    assert output is not None
    try:
        assert output.suffix == ".mp4"
        assert output.stat().st_size == len(media)
        assert calls["client"]["provider"] == "auto"
        assert calls["params"]["model"] == "Wan-AI/Wan2.2-TI2V-5B"
    finally:
        output.unlink(missing_ok=True)


def test_pollinations_video_requires_explicit_paid_approval(monkeypatch):
    monkeypatch.setenv("POLLINATIONS_API_KEY", "test-token")
    monkeypatch.delenv("AURORA_ALLOW_PAID_INFERENCE", raising=False)
    engine = VideoEngine()
    assert engine._build_pollinations_video("sample", {"allow_paid_inference": True}) is None



def test_video_provider_chain_falls_through_to_huggingface(monkeypatch, tmp_path):
    monkeypatch.delenv("AURORA_VIDEO_PROVIDER", raising=False)
    monkeypatch.setenv("AURORA_VIDEO_PROVIDERS", "fal,huggingface_providers,local")
    engine = VideoEngine()
    output = tmp_path / "routed.mp4"
    output.write_bytes(b"validated test fixture")
    calls = []
    monkeypatch.setattr(engine, "_build_fal_video", lambda *args: calls.append("fal") or None)
    monkeypatch.setattr(engine, "_build_hf_video", lambda *args: calls.append("huggingface") or output)

    result = engine.build("test", {"allow_paid_inference": True})
    assert result == output
    assert calls == ["fal", "huggingface"]
    assert engine.last_provider == "huggingface-inference-providers"


def test_hf_zerogpu_video_requires_explicit_enable(monkeypatch):
    monkeypatch.setenv("HF_TOKEN", "test-token")
    monkeypatch.delenv("AURORA_HF_ZEROGPU_ENABLED", raising=False)
    engine = VideoEngine()
    assert engine._build_hf_zerogpu_video("sample", {}) is None


def test_hf_zerogpu_video_generates_and_validates_mp4(monkeypatch, tmp_path):
    calls = {}
    media = bytes([0, 0, 0, 24]) + b"ftyp" + (b"v" * 6000)

    class FakeClient:
        def __init__(self, space, **kwargs):
            calls["space"] = space
            calls["client"] = kwargs

        def predict(self, *args, **kwargs):
            calls["args"] = args
            calls["api"] = kwargs["api_name"]
            output = tmp_path / "generated.mp4"
            output.write_bytes(media)
            return (str(output), "<p>metadata</p>")

    monkeypatch.setitem(sys.modules, "gradio_client", SimpleNamespace(Client=FakeClient))
    monkeypatch.setenv("HF_TOKEN", "test-token")
    monkeypatch.setenv("AURORA_HF_ZEROGPU_ENABLED", "true")
    monkeypatch.delenv("AURORA_HF_ZEROGPU_SPACE", raising=False)
    monkeypatch.delenv("AURORA_HF_ZEROGPU_API", raising=False)
    engine = VideoEngine()
    # This adapter test checks Gradio argument mapping; frame decoding is
    # covered by the dedicated validator tests and requires a real MP4 fixture.
    engine._verify_generative_mp4 = lambda path: None
    output = engine._build_hf_zerogpu_video("sample", {"prompt": "A red kite flying over a beach"})
    try:
        assert output is not None
        assert output.read_bytes() == media
        assert calls["client"] == {"hf_token": "test-token", "verbose": False}
        assert calls["space"] == "Lightricks/LTX-2-3"
        assert calls["api"] == "/generate_video"
        assert calls["args"][1] == "A red kite flying over a beach"
        assert calls["args"][2] == 2.0
        assert calls["args"][3] is True
    finally:
        if output:
            output.unlink(missing_ok=True)
