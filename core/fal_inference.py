"""Optional hosted media inference through fal's asynchronous queue API.

The main AURORA service stays lightweight. GPU work runs remotely and results are
downloaded into AURORA's normal artifact pipeline. This adapter is opt-in and
never treats hosted inference as free.
"""
from __future__ import annotations

import errno
import os
import re
import socket
import time
from urllib.parse import urlparse, urlunparse

import requests

_QUEUE_HOST = "queue.fal.run"
_BACKUP_QUEUE_HOST = "queue.falrun.com"
_QUEUE_HOSTS = {_QUEUE_HOST, _BACKUP_QUEUE_HOST}
_MEDIA_SUFFIX = ".fal.media"
_MODEL_RE = re.compile(r"^[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+$")
MAX_IMAGE_BYTES = 20_000_000
MAX_VIDEO_BYTES = 100_000_000


class FalInferenceError(RuntimeError):
    """A hosted inference request failed or returned an unsafe/invalid result."""


def _safe_queue_url(value: str) -> str:
    parsed = urlparse(value)
    try:
        port = parsed.port
    except ValueError as exc:
        raise FalInferenceError("Inference service returned an unexpected URL.") from exc
    if (
        parsed.scheme != "https"
        or (parsed.hostname or "").lower() not in _QUEUE_HOSTS
        or parsed.username
        or parsed.password
        or port not in (None, 443)
    ):
        raise FalInferenceError("Inference service returned an unexpected URL.")
    return value


def _media_url(value: str) -> str:
    parsed = urlparse(value)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not (host == "fal.media" or host.endswith(_MEDIA_SUFFIX) or host == "storage.googleapis.com"):
        raise FalInferenceError("Inference result contained an unsupported media URL.")
    return value


def _is_connection_establishment_error(exc: requests.RequestException) -> bool:
    """Only retry when the gateway connection itself could not be established.

    Do not replay a POST after read timeouts or HTTP responses: the remote service
    may already have accepted the generation request.
    """
    if isinstance(exc, requests.exceptions.ConnectTimeout):
        return True
    if not isinstance(exc, requests.exceptions.ConnectionError):
        return False

    pending = [exc]
    seen = set()
    connection_error_names = {
        "NewConnectionError",
        "NameResolutionError",
        "ConnectTimeoutError",
        "ConnectionRefusedError",
        "gaierror",
    }
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        if type(current).__name__ in connection_error_names:
            return True
        if isinstance(current, OSError) and current.errno in {
            errno.ECONNREFUSED,
            errno.EHOSTUNREACH,
            errno.ENETUNREACH,
            getattr(socket, "EAI_AGAIN", -3),
            getattr(socket, "EAI_NONAME", -2),
        }:
            return True
        for nested in (getattr(current, "__cause__", None), getattr(current, "__context__", None)):
            if isinstance(nested, BaseException):
                pending.append(nested)
        reason = getattr(current, "reason", None)
        if isinstance(reason, BaseException):
            pending.append(reason)
    return False


def _backup_url(value: str) -> str | None:
    parsed = urlparse(value)
    host = (parsed.hostname or "").lower()
    if host == _QUEUE_HOST:
        return urlunparse(parsed._replace(netloc=_BACKUP_QUEUE_HOST))
    if host == _BACKUP_QUEUE_HOST:
        return None
    return None


def _request_with_backup(method: str, url: str, **kwargs) -> requests.Response:
    """Use fal's documented backup queue domain only on connect-phase failures."""
    request_fn = requests.post if method.upper() == "POST" else requests.get
    try:
        return request_fn(url, **kwargs)
    except requests.RequestException as exc:
        alternate = _backup_url(url)
        if not alternate or not _is_connection_establishment_error(exc):
            raise
        log_host = urlparse(url).hostname
        backup_host = urlparse(alternate).hostname
        # Keep credentials and request body unchanged; only the documented host changes.
        try:
            return request_fn(alternate, **kwargs)
        except requests.RequestException as backup_exc:
            raise FalInferenceError(
                f"fal queue connection failed on both {log_host} and {backup_host}."
            ) from backup_exc


def _api_key() -> str:
    return (os.getenv("FAL_API_KEY") or os.getenv("FAL_KEY") or "").strip()


def generate_media(model_id: str, payload: dict, media_kind: str, timeout_seconds: int = 600) -> bytes | None:
    """Submit, poll and download one fal image/video result with strict bounds."""
    token = _api_key()
    if not token:
        return None
    model_id = str(model_id or "").strip().strip("/")
    model_parts = model_id.split("/")
    if (
        not _MODEL_RE.fullmatch(model_id)
        or len(model_id) > 200
        or any(part in {".", ".."} for part in model_parts)
        or any(part.startswith(".") or part.endswith(".") for part in model_parts)
    ):
        raise FalInferenceError("A valid fal model ID must be configured.")
    if media_kind not in {"image", "video"}:
        raise FalInferenceError("Unsupported inference media type.")

    max_bytes = MAX_IMAGE_BYTES if media_kind == "image" else MAX_VIDEO_BYTES
    headers = {"Authorization": f"Key {token}", "Content-Type": "application/json"}
    endpoint = "https://" + _QUEUE_HOST + "/" + "/".join(model_id.split("/"))
    response = _request_with_backup(
        "POST", endpoint, json=payload, headers=headers, timeout=(15, 45), allow_redirects=False
    )
    if response.status_code not in (200, 201, 202):
        raise FalInferenceError(f"Hosted {media_kind} inference submit failed (HTTP {response.status_code}).")
    job = response.json()
    status_url = _safe_queue_url(str(job.get("status_url") or ""))
    result_url = _safe_queue_url(str(job.get("response_url") or ""))
    deadline = time.monotonic() + max(30, min(int(timeout_seconds), 900))

    while True:
        status_response = _request_with_backup(
            "GET", status_url, headers=headers, timeout=(10, 30), allow_redirects=False
        )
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

    result_response = _request_with_backup(
        "GET", result_url, headers=headers, timeout=(10, 45), allow_redirects=False
    )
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
