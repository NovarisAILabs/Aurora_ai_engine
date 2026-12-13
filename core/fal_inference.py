"""Optional hosted media inference through fal's asynchronous queue API.

The main AURORA service stays lightweight. GPU work runs remotely and results are
downloaded into AURORA's normal artifact pipeline. This adapter is opt-in and
never treats hosted inference as free.
"""
from __future__ import annotations

import os
import re
import time
from urllib.parse import urlparse

import requests

_QUEUE_HOST = "queue.fal.run"
_MEDIA_SUFFIX = ".fal.media"
_MODEL_RE = re.compile(r"^[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+$")
MAX_IMAGE_BYTES = 20_000_000
MAX_VIDEO_BYTES = 100_000_000


class FalInferenceError(RuntimeError):
    """A hosted inference request failed or returned an unsafe/invalid result."""


def _safe_url(value: str, allowed_host: str) -> str:
    parsed = urlparse(value)
    if parsed.scheme != "https" or parsed.hostname != allowed_host:
        raise FalInferenceError("Inference service returned an unexpected URL.")
    return value


def _media_url(value: str) -> str:
    parsed = urlparse(value)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not (host == "fal.media" or host.endswith(_MEDIA_SUFFIX) or host == "storage.googleapis.com"):
        raise FalInferenceError("Inference result contained an unsupported media URL.")
    return value


def _api_key() -> str:
    return (os.getenv("FAL_API_KEY") or os.getenv("FAL_KEY") or "").strip()


def generate_media(model_id: str, payload: dict, media_kind: str, timeout_seconds: int = 600) -> bytes | None:
    """Submit, poll and download one fal image/video result with strict bounds."""
    token = _api_key()
    if not token:
        return None
    model_id = str(model_id or "").strip().strip("/")
    if not _MODEL_RE.fullmatch(model_id) or len(model_id) > 200:
        raise FalInferenceError("A valid fal model ID must be configured.")
    if media_kind not in {"image", "video"}:
        raise FalInferenceError("Unsupported inference media type.")

    max_bytes = MAX_IMAGE_BYTES if media_kind == "image" else MAX_VIDEO_BYTES
    headers = {"Authorization": f"Key {token}", "Content-Type": "application/json"}
    endpoint = "https://queue.fal.run/" + "/".join(model_id.split("/"))
    response = requests.post(endpoint, json=payload, headers=headers, timeout=(15, 45), allow_redirects=False)
    if response.status_code not in (200, 201, 202):
        raise FalInferenceError(f"Hosted {media_kind} inference submit failed (HTTP {response.status_code}).")
    job = response.json()
    status_url = _safe_url(str(job.get("status_url") or ""), _QUEUE_HOST)
    result_url = _safe_url(str(job.get("response_url") or ""), _QUEUE_HOST)
    deadline = time.monotonic() + max(30, min(int(timeout_seconds), 900))

    while True:
        status_response = requests.get(status_url, headers=headers, timeout=(10, 30), allow_redirects=False)
        if status_response.status_code != 200:
            raise FalInferenceError(f"Hosted {media_kind} inference status failed (HTTP {status_response.status_code}).")
        status = status_response.json()
        state = status.get("status")
        if state == "COMPLETED":
            if status.get("error"):
                raise FalInferenceError("Hosted inference reported a generation error.")
            break
        if state in {"FAILED", "CANCELLED"}:
            raise FalInferenceError("Hosted inference job did not complete successfully.")
        if state not in {"IN_QUEUE", "IN_PROGRESS"}:
            raise FalInferenceError("Hosted inference returned an unknown job state.")
        if time.monotonic() >= deadline:
            raise FalInferenceError("Hosted inference timed out while waiting in the queue.")
        time.sleep(2.0)

    result_response = requests.get(result_url, headers=headers, timeout=(10, 45), allow_redirects=False)
    if result_response.status_code != 200:
        raise FalInferenceError(f"Hosted {media_kind} result fetch failed (HTTP {result_response.status_code}).")
    result = result_response.json()

    media = None
    if media_kind == "image":
        images = result.get("images") if isinstance(result, dict) else None
        if isinstance(images, list) and images and isinstance(images[0], dict):
            media = images[0].get("url")
        if not media and isinstance(result, dict) and isinstance(result.get("image"), dict):
            media = result["image"].get("url")
    else:
        video = result.get("video") if isinstance(result, dict) else None
        if isinstance(video, dict):
            media = video.get("url")
        elif isinstance(video, str):
            media = video
        media = media or (result.get("video_url") if isinstance(result, dict) else None)

    if not isinstance(media, str) or not media:
        raise FalInferenceError(f"Hosted inference returned no {media_kind} URL.")
    media_url = _media_url(media)
    download = requests.get(media_url, stream=True, timeout=(15, 90), allow_redirects=False)
    if download.status_code != 200:
        raise FalInferenceError(f"Hosted media download failed (HTTP {download.status_code}).")
    content_type = download.headers.get("Content-Type", "").lower()
    expected = "image/" if media_kind == "image" else "video/"
    if expected not in content_type:
        download.close()
        raise FalInferenceError(f"Hosted provider returned a non-{media_kind} file.")
    chunks = []
    total = 0
    try:
        for chunk in download.iter_content(chunk_size=256 * 1024):
            if not chunk:
                continue
            total += len(chunk)
            if total > max_bytes:
                raise FalInferenceError(f"Hosted {media_kind} output exceeded the {max_bytes // 1_000_000} MB limit.")
            chunks.append(chunk)
    finally:
        download.close()
    if total < 512:
        raise FalInferenceError(f"Hosted {media_kind} output was empty or incomplete.")
    return b"".join(chunks)
