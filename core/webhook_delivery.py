"""Durable, signed webhook delivery for preconfigured tenant endpoints.

Destinations are deployment-controlled: clients cannot submit callback URLs.
All targets must use HTTPS and match an explicit hostname allowlist.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import threading
from dataclasses import dataclass
from urllib.parse import urlsplit

import requests

log = logging.getLogger("aurora.webhooks")


@dataclass(frozen=True)
class WebhookTarget:
    url: str
    secret: str


def _load_targets() -> dict[str, WebhookTarget]:
    raw = os.getenv("AURORA_WEBHOOKS_JSON", "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            raise ValueError("must be a JSON object keyed by authenticated tenant identity")
        allowed = {item.strip().lower() for item in os.getenv("AURORA_WEBHOOK_ALLOWED_HOSTS", "").split(",") if item.strip()}
        if not allowed:
            raise ValueError("AURORA_WEBHOOK_ALLOWED_HOSTS must explicitly allow webhook hosts")
        targets = {}
        for principal, config in parsed.items():
            if not isinstance(config, dict):
                raise ValueError("each webhook config must contain url and secret")
            url = str(config.get("url", "")).strip()
            secret = str(config.get("secret", ""))
            parts = urlsplit(url)
            host = (parts.hostname or "").lower()
            if parts.scheme != "https" or not host or parts.username or parts.password or parts.fragment:
                raise ValueError("webhook URLs must be HTTPS URLs without credentials or fragments")
            if parts.port not in (None, 443):
                raise ValueError("webhook URLs must use the standard HTTPS port")
            if host not in allowed:
                raise ValueError(f"webhook host '{host}' is not in AURORA_WEBHOOK_ALLOWED_HOSTS")
            if not secret or len(secret) < 32:
                raise ValueError("webhook signing secrets must contain at least 32 characters")
            targets[hashlib.sha256(str(principal).encode("utf-8")).hexdigest()] = WebhookTarget(url, secret)
        return targets
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise RuntimeError("Invalid AURORA_WEBHOOKS_JSON / AURORA_WEBHOOK_ALLOWED_HOSTS configuration.") from exc


class WebhookDispatcher:
    """Poll the SQLite outbox and deliver at-least-once signed events with retries."""

    def __init__(self, store, poll_seconds: float = 1.0, max_attempts: int = 8) -> None:
        self.store = store
        self.targets = _load_targets()
        self.poll_seconds = max(0.2, float(poll_seconds))
        self.max_attempts = max(1, int(max_attempts))
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="aurora-webhook-outbox", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                worked = self.dispatch_once()
            except Exception:
                log.exception("Webhook outbox poll failed")
                worked = False
            if not worked:
                self._stop.wait(self.poll_seconds)

    def dispatch_once(self) -> bool:
        item = self.store.claim_webhook()
        if item is None:
            return False
        target = self.targets.get(item["owner_digest"])
        if target is None:
            self.store.webhook_skipped(item["delivery_id"], "No webhook endpoint is configured for this tenant.")
            return True
        body = json.dumps(item["payload"], ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        signature = hmac.new(target.secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "AURORA-Creation-Engine/1.10",
            "X-Aurora-Event": item["event_type"],
            "X-Aurora-Delivery": item["delivery_id"],
            "X-Aurora-Attempt": str(item["attempts"]),
            "X-Aurora-Signature": "sha256=" + signature,
        }
        try:
            response = requests.post(
                target.url, data=body, headers=headers, timeout=(3.05, 10),
                allow_redirects=False,
            )
            if 200 <= response.status_code < 300:
                self.store.webhook_delivered(item["delivery_id"], response.status_code)
            else:
                self.store.webhook_retry(
                    item["delivery_id"], item["attempts"],
                    f"Webhook endpoint returned HTTP {response.status_code}.",
                    response.status_code, self.max_attempts,
                )
        except requests.RequestException as exc:
            self.store.webhook_retry(
                item["delivery_id"], item["attempts"],
                f"Webhook request failed ({type(exc).__name__}).",
                None, self.max_attempts,
            )
        return True
