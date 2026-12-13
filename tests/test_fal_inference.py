"""Tests for the optional remote fal queue adapter."""
import pytest

from core.fal_inference import FalInferenceError, generate_media


class FakeResponse:
    def __init__(self, status_code=200, payload=None, headers=None, chunks=None):
        self.status_code = status_code
        self._payload = payload or {}
        self.headers = headers or {}
        self._chunks = chunks or []

    def json(self):
        return self._payload

    def iter_content(self, chunk_size=0):
        yield from self._chunks

    def close(self):
        pass


def test_fal_provider_is_disabled_without_key(monkeypatch):
    monkeypatch.delenv("FAL_API_KEY", raising=False)
    monkeypatch.delenv("FAL_KEY", raising=False)
    assert generate_media("fal-ai/flux-1/schnell", {"prompt": "test"}, "image") is None


def test_fal_rejects_untrusted_queue_url(monkeypatch):
    monkeypatch.setenv("FAL_API_KEY", "test-key")

    def fake_post(*args, **kwargs):
        return FakeResponse(payload={
            "status_url": "https://example.com/status",
            "response_url": "https://queue.fal.run/result",
        })

    monkeypatch.setattr("core.fal_inference.requests.post", fake_post)
    with pytest.raises(FalInferenceError, match="unexpected URL"):
        generate_media("fal-ai/flux-1/schnell", {"prompt": "test"}, "image")


def test_fal_queue_downloads_image_result(monkeypatch):
    monkeypatch.setenv("FAL_API_KEY", "test-key")
    media_bytes = b"x" * 700

    def fake_post(*args, **kwargs):
        assert args[0] == "https://queue.fal.run/fal-ai/flux-1/schnell"
        assert kwargs["headers"]["Authorization"] == "Key test-key"
        return FakeResponse(payload={
            "status_url": "https://queue.fal.run/fal-ai/flux/requests/id/status",
            "response_url": "https://queue.fal.run/fal-ai/flux/requests/id",
        })

    def fake_get(url, **kwargs):
        if url.endswith("/status"):
            return FakeResponse(payload={"status": "COMPLETED"})
        if url.endswith("/requests/id"):
            return FakeResponse(payload={"images": [{"url": "https://v3.fal.media/files/result.png"}]})
        return FakeResponse(
            headers={"Content-Type": "image/png"},
            chunks=[media_bytes],
        )

    monkeypatch.setattr("core.fal_inference.requests.post", fake_post)
    monkeypatch.setattr("core.fal_inference.requests.get", fake_get)
    assert generate_media("fal-ai/flux-1/schnell", {"prompt": "test"}, "image") == media_bytes


def test_fal_rejects_invalid_model_identifier(monkeypatch):
    monkeypatch.setenv("FAL_API_KEY", "test-key")
    with pytest.raises(FalInferenceError, match="valid fal model ID"):
        generate_media("../untrusted/model", {"prompt": "test"}, "image")



def test_fal_rejects_untrusted_media_host(monkeypatch):
    monkeypatch.setenv("FAL_API_KEY", "test-key")

    def fake_post(*args, **kwargs):
        return FakeResponse(payload={
            "status_url": "https://queue.fal.run/model/requests/id/status",
            "response_url": "https://queue.fal.run/model/requests/id",
        })

    def fake_get(url, **kwargs):
        if url.endswith("/status"):
            return FakeResponse(payload={"status": "COMPLETED"})
        if url.endswith("/requests/id"):
            return FakeResponse(payload={"images": [{"url": "https://attacker.invalid/image.png"}]})
        raise AssertionError("Untrusted media host must not be fetched")

    monkeypatch.setattr("core.fal_inference.requests.post", fake_post)
    monkeypatch.setattr("core.fal_inference.requests.get", fake_get)
    with pytest.raises(FalInferenceError, match="unsupported media URL"):
        generate_media("fal-ai/flux-1/schnell", {"prompt": "test"}, "image")


def test_fal_handles_failed_queue_state(monkeypatch):
    monkeypatch.setenv("FAL_API_KEY", "test-key")
    monkeypatch.setattr(
        "core.fal_inference.requests.post",
        lambda *args, **kwargs: FakeResponse(payload={
            "status_url": "https://queue.fal.run/model/requests/id/status",
            "response_url": "https://queue.fal.run/model/requests/id",
        }),
    )
    monkeypatch.setattr(
        "core.fal_inference.requests.get",
        lambda *args, **kwargs: FakeResponse(payload={"status": "FAILED"}),
    )
    with pytest.raises(FalInferenceError, match="did not complete"):
        generate_media("fal-ai/flux-1/schnell", {"prompt": "test"}, "image")



def test_fal_image_requires_server_and_request_opt_in(monkeypatch):
    from engines.image import ImageEngine

    monkeypatch.setenv("FAL_API_KEY", "test-key")
    monkeypatch.delenv("AURORA_ALLOW_PAID_INFERENCE", raising=False)
    engine = ImageEngine()
    engine._local.allow_paid_inference = True
    assert engine._fetch_fal("a calm landscape", 1024, 1024, 42) is None

    monkeypatch.setenv("AURORA_ALLOW_PAID_INFERENCE", "true")
    engine._local.allow_paid_inference = False
    assert engine._fetch_fal("a calm landscape", 1024, 1024, 42) is None



def test_fal_uses_backup_domain_when_primary_connection_is_refused(monkeypatch):
    import requests

    monkeypatch.setenv("FAL_API_KEY", "test-key")
    media_bytes = b"x" * 700
    submitted = []

    def fake_post(url, **kwargs):
        submitted.append(url)
        if url.startswith("https://queue.fal.run/"):
            raise requests.exceptions.ConnectTimeout("primary gateway unreachable")
        assert url.startswith("https://queue.falrun.com/")
        return FakeResponse(payload={
            "status_url": "https://queue.falrun.com/model/requests/id/status",
            "response_url": "https://queue.falrun.com/model/requests/id",
        })

    def fake_get(url, **kwargs):
        if url.endswith("/status"):
            return FakeResponse(payload={"status": "COMPLETED"})
        if url.endswith("/requests/id"):
            return FakeResponse(payload={"images": [{"url": "https://v3.fal.media/files/result.png"}]})
        return FakeResponse(headers={"Content-Type": "image/png"}, chunks=[media_bytes])

    monkeypatch.setattr("core.fal_inference.requests.post", fake_post)
    monkeypatch.setattr("core.fal_inference.requests.get", fake_get)
    assert generate_media("fal-ai/flux-1/schnell", {"prompt": "test"}, "image") == media_bytes
    assert submitted == [
        "https://queue.fal.run/fal-ai/flux-1/schnell",
        "https://queue.falrun.com/fal-ai/flux-1/schnell",
    ]


def test_fal_status_and_result_urls_switch_to_backup_on_connect_failure(monkeypatch):
    import requests

    monkeypatch.setenv("FAL_API_KEY", "test-key")
    media_bytes = b"x" * 700
    calls = []

    def fake_post(url, **kwargs):
        return FakeResponse(payload={
            "status_url": "https://queue.fal.run/model/requests/id/status",
            "response_url": "https://queue.fal.run/model/requests/id",
        })

    def fake_get(url, **kwargs):
        calls.append(url)
        if url.startswith("https://queue.fal.run/"):
            raise requests.exceptions.ConnectTimeout("primary gateway unreachable")
        if url.endswith("/status"):
            return FakeResponse(payload={"status": "COMPLETED"})
        if url.endswith("/requests/id"):
            return FakeResponse(payload={"images": [{"url": "https://v3.fal.media/files/result.png"}]})
        return FakeResponse(headers={"Content-Type": "image/png"}, chunks=[media_bytes])

    monkeypatch.setattr("core.fal_inference.requests.post", fake_post)
    monkeypatch.setattr("core.fal_inference.requests.get", fake_get)
    assert generate_media("fal-ai/flux-1/schnell", {"prompt": "test"}, "image") == media_bytes
    assert "https://queue.falrun.com/model/requests/id/status" in calls
    assert "https://queue.falrun.com/model/requests/id" in calls


def test_fal_does_not_retry_http_submit_errors_on_backup(monkeypatch):
    monkeypatch.setenv("FAL_API_KEY", "test-key")
    calls = []

    def fake_post(url, **kwargs):
        calls.append(url)
        return FakeResponse(status_code=503)

    monkeypatch.setattr("core.fal_inference.requests.post", fake_post)
    with pytest.raises(FalInferenceError, match="HTTP 503"):
        generate_media("fal-ai/flux-1/schnell", {"prompt": "test"}, "image")
    assert calls == ["https://queue.fal.run/fal-ai/flux-1/schnell"]


def test_fal_rejects_queue_url_with_unexpected_host_or_port():
    from core.fal_inference import _safe_queue_url

    with pytest.raises(FalInferenceError, match="unexpected URL"):
        _safe_queue_url("https://queue.attacker.invalid/model/status")
    with pytest.raises(FalInferenceError, match="unexpected URL"):
        _safe_queue_url("https://queue.fal.run:8443/model/status")
