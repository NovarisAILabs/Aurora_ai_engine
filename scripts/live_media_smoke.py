#!/usr/bin/env python3
"""Exercise AURORA's live media-reference API without paid inference.

Checks image upload, metadata inspection, invalid-reference rejection, the
image-to-image paid-inference gate, and local image-to-video MP4 rendering.
Uses only the Python standard library so CI does not need extra packages.
"""
from __future__ import annotations

import argparse
import json
import struct
import sys
import time
import urllib.error
import urllib.request
import zlib
from typing import Any


def png_fixture(width: int = 96, height: int = 64) -> bytes:
    """Build a small valid RGB PNG without Pillow or external dependencies."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        payload = kind + data
        return struct.pack(">I", len(data)) + payload + struct.pack(">I", zlib.crc32(payload) & 0xFFFFFFFF)

    rows = []
    for y in range(height):
        row = bytearray([0])
        for x in range(width):
            row.extend(((x * 3) % 256, (y * 4) % 256, ((x + y) * 2) % 256))
        rows.append(bytes(row))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(b"".join(rows)))
        + chunk(b"IEND", b"")
    )


def multipart(fields: dict[str, str], file_field: tuple[str, str, str, bytes] | None = None) -> tuple[bytes, str]:
    boundary = "----AURORA-Media-Smoke-Boundary"
    pieces: list[bytes] = []
    for name, value in fields.items():
        pieces.extend([
            f"--{boundary}\r\n".encode(),
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode(),
            value.encode("utf-8"),
            b"\r\n",
        ])
    if file_field:
        name, filename, content_type, content = file_field
        pieces.extend([
            f"--{boundary}\r\n".encode(),
            f'Content-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'.encode(),
            f"Content-Type: {content_type}\r\n\r\n".encode(),
            content,
            b"\r\n",
        ])
    pieces.append(f"--{boundary}--\r\n".encode())
    return b"".join(pieces), f"multipart/form-data; boundary={boundary}"


class Client:
    def __init__(self, base_url: str, timeout: int, api_key: str = ""):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.headers = {"User-Agent": "AURORA-live-media-smoke/1.0"}
        if api_key:
            self.headers["X-API-Key"] = api_key

    def request(self, path: str, body: bytes | None = None, content_type: str | None = None):
        headers = dict(self.headers)
        if content_type:
            headers["Content-Type"] = content_type
        req = urllib.request.Request(self.base_url + path, data=body, headers=headers, method="POST" if body is not None else "GET")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as response:
                return response.status, response.headers, response.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.headers, exc.read(4000)
        except urllib.error.URLError as exc:
            raise RuntimeError(f"{path}: connection failed: {exc.reason}") from exc


def expect(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def run(base_url: str, timeout: int, api_key: str) -> int:
    client = Client(base_url, timeout, api_key)
    checks: list[tuple[str, Any]] = []

    def check(name: str, fn) -> None:
        started = time.monotonic()
        try:
            detail = fn()
            checks.append((name, True))
            print(f"[PASS] {name} ({int((time.monotonic() - started) * 1000)} ms) — {detail}")
        except Exception as exc:
            checks.append((name, False))
            print(f"[FAIL] {name} — {exc}", file=sys.stderr)

    state: dict[str, Any] = {}

    def health():
        status, _, raw = client.request("/health")
        expect(status == 200, f"health returned HTTP {status}")
        data = json.loads(raw.decode("utf-8"))
        expect(data.get("status") == "ok", f"service health is {data.get('status')!r}")
        state["auth_required"] = bool(data.get("auth_required"))
        if state["auth_required"] and not api_key:
            raise RuntimeError("AURORA requires an API key; add GitHub Actions secret AURORA_API_KEY.")
        return f"service {data.get('version', 'unknown')}, auth_required={state['auth_required']}"

    check("health and API configuration", health)
    if not checks[-1][1]:
        print("\nMedia validation stopped because service health/configuration failed.", file=sys.stderr)
        return 2

    png = png_fixture()

    def upload():
        body, ctype = multipart({}, ("file", "aurora-media-smoke.png", "image/png", png))
        status, _, raw = client.request("/api/v1/media/upload", body, ctype)
        expect(status == 200, f"upload returned HTTP {status}: {raw[:500].decode('utf-8', 'replace')}")
        data = json.loads(raw.decode("utf-8"))
        ref = data.get("media_ref", "")
        expect(len(ref) == 32 and all(c in "0123456789abcdef" for c in ref), "upload did not return a valid opaque media_ref")
        expect(data.get("kind") == "image", f"expected image kind, got {data.get('kind')!r}")
        expect(data.get("size_bytes") == len(png), "reported upload size does not match bytes sent")
        state["media_ref"] = ref
        return f"image reference created ({len(png)} bytes)"

    check("image upload and opaque reference", upload)

    def inspect():
        expect("media_ref" in state, "skipped because upload failed")
        body, ctype = multipart({"media_ref": state["media_ref"], "allow_paid_inference": "false"})
        status, _, raw = client.request("/api/v1/media/inspect", body, ctype)
        expect(status == 200, f"inspect returned HTTP {status}: {raw[:500].decode('utf-8', 'replace')}")
        data = json.loads(raw.decode("utf-8"))
        expect(data.get("kind") == "image", "inspection returned the wrong media kind")
        expect((data.get("width"), data.get("height")) == (96, 64), "image dimensions were not inspected correctly")
        expect(data.get("analysis_level") == "metadata", "non-paid inspection should remain metadata-only")
        expect("description" not in data, "metadata-only inspection unexpectedly returned model-generated description")
        return f"{data['width']}x{data['height']}, metadata-only"

    check("image metadata inspection (no paid inference)", inspect)

    def invalid_ref():
        body, ctype = multipart({"media_ref": "0" * 32, "allow_paid_inference": "false"})
        status, _, raw = client.request("/api/v1/media/inspect", body, ctype)
        expect(status == 422, f"invalid reference should return HTTP 422, got {status}: {raw[:300]!r}")
        return "invalid/unknown reference rejected"

    check("invalid media-reference rejection", invalid_ref)

    def paid_gate():
        expect("media_ref" in state, "skipped because upload failed")
        body, ctype = multipart({
            "media_ref": state["media_ref"],
            "prompt": "A gentle watercolor treatment",
            "allow_paid_inference": "false",
        })
        status, _, raw = client.request("/api/v1/media/image-to-image", body, ctype)
        expect(status == 403, f"unapproved image-to-image should return HTTP 403, got {status}: {raw[:400]!r}")
        return "hosted image transformation correctly blocked without approval"

    check("image-to-image paid-inference safety gate", paid_gate)

    def image_to_video():
        expect("media_ref" in state, "skipped because upload failed")
        body, ctype = multipart({
            "media_ref": state["media_ref"],
            "prompt": "AURORA local motion smoke test",
            "duration": "2",
        })
        status, headers, raw = client.request("/api/v1/media/image-to-video", body, ctype)
        expect(status == 200, f"image-to-video returned HTTP {status}: {raw[:600].decode('utf-8', 'replace')}")
        expect(headers.get("X-Aurora-Engine") == "image-to-video", "missing image-to-video engine response header")
        expect(len(raw) >= 5000 and len(raw) > 8 and raw[4:8] == b"ftyp", "response is not a valid MP4 container")
        expect(headers.get("X-Aurora-Provider") == "local-motion", "expected local-motion provider; no hosted inference should be used")
        return f"valid local MP4 ({len(raw):,} bytes)"

    check("local image-to-video rendering", image_to_video)

    passed = sum(1 for _, ok in checks if ok)
    print(f"\nMedia result: {passed}/{len(checks)} checks passed.")
    return 0 if passed == len(checks) else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="https://aurora-ai-engine.onrender.com")
    parser.add_argument("--timeout", type=int, default=900)
    parser.add_argument("--api-key", default="")
    args = parser.parse_args()
    return run(args.base_url, args.timeout, args.api_key)


if __name__ == "__main__":
    raise SystemExit(main())
