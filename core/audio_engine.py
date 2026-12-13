"""Standalone speech synthesis using the existing Edge TTS dependency."""
from __future__ import annotations

import asyncio
import os
import tempfile
from pathlib import Path

import edge_tts

from core.validator import ValidationError


ALLOWED_VOICE_PATTERN = __import__("re").compile(r"^[A-Za-z]{2,3}-[A-Za-z]{2,4}-[A-Za-z0-9]{2,20}$")


def synthesize_speech(text: str, voice: str = "en-US-AriaNeural", rate: str = "+0%") -> Path:
    value = str(text or "").strip()
    if not value or len(value) > 5000:
        raise ValidationError("Speech text must contain 1-5000 characters.")
    if not ALLOWED_VOICE_PATTERN.fullmatch(str(voice or "")):
        raise ValidationError("Voice must be a locale voice identifier such as en-US-AriaNeural.")
    if not __import__("re").fullmatch(r"[+-]?(?:[0-9]|[1-9][0-9]|100)%", str(rate)):
        raise ValidationError("Speech rate must be a percentage between -100% and +100%.")
    handle = tempfile.NamedTemporaryFile(prefix="aurora-speech-", suffix=".mp3", delete=False)
    path = Path(handle.name)
    handle.close()
    try:
        async def render() -> None:
            communicate = edge_tts.Communicate(value, voice, rate=rate)
            await communicate.save(str(path))
        asyncio.run(render())
        if not path.is_file() or path.stat().st_size < 256:
            raise ValidationError("Speech provider returned an empty audio file.")
        return path
    except Exception as exc:
        path.unlink(missing_ok=True)
        if isinstance(exc, ValidationError):
            raise
        raise ValidationError("Speech synthesis is temporarily unavailable from the configured voice service.") from exc
