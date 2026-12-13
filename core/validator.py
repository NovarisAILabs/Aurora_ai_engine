"""File integrity verification, output checks, and temp file cleanup."""

from __future__ import annotations

import os
import tempfile
import zipfile
from typing import Any, Dict, List


class ValidationError(RuntimeError):
    """Raised when a generated artifact fails integrity checks."""


class Validator:
    """Verifies every artifact before it leaves the engine."""

    @staticmethod
    def verify_file(path: str, expected_ext: str, min_size_bytes: int = 512) -> int:
        if not os.path.isfile(path):
            raise ValidationError(f"Artifact missing on disk: {path}")
        if not path.lower().endswith(expected_ext.lower()):
            raise ValidationError(f"Artifact has wrong extension, expected {expected_ext}: {path}")
        size = os.path.getsize(path)
        if size < min_size_bytes:
            raise ValidationError(f"Artifact suspiciously small ({size} bytes)")
        if not Validator._signature_ok(path, expected_ext):
            raise ValidationError(f"Artifact signature does not match a valid {expected_ext}")
        return size

    @staticmethod
    def _signature_ok(path: str, expected_ext: str) -> bool:
        with open(path, "rb") as handle:
            head = handle.read(8)
        ext = expected_ext.lower()
        if ext in (".xlsx", ".pptx", ".docx"):
            try:
                with zipfile.ZipFile(path, "r") as archive:
                    names = set(archive.namelist())
                    return "[Content_Types].xml" in names and archive.testzip() is None
            except (OSError, zipfile.BadZipFile):
                return False
        if ext == ".png":
            return head == b"\x89PNG\r\n\x1a\n"
        if ext == ".pdf":
            return head.startswith(b"%PDF-")
        if ext == ".mp4":
            with open(path, "rb") as handle:
                handle.seek(4)
                return handle.read(4) == b"ftyp"
        if ext == ".zip":
            try:
                with zipfile.ZipFile(path, "r") as archive:
                    return bool(archive.namelist()) and archive.testzip() is None
            except (OSError, zipfile.BadZipFile):
                return False
        return True

    @staticmethod
    def check_non_empty(label: str, payload: Any) -> Any:
        if payload is None:
            raise ValidationError(f"Output '{label}' is empty")
        if isinstance(payload, (str, bytes, list, dict)) and len(payload) == 0:
            raise ValidationError(f"Output '{label}' is empty")
        return payload

    @staticmethod
    def clean_temp_files(*paths: str) -> None:
        for path in paths:
            try:
                if path and os.path.isfile(path):
                    os.remove(path)
            except OSError:
                pass

    @classmethod
    def temp_path(cls, suffix: str) -> str:
        fd, path = tempfile.mkstemp(suffix=suffix, prefix="aurora_")
        os.close(fd)
        return path

    @staticmethod
    def build_report(
        engine: str,
        checks: List[str],
        file_size_bytes: int,
        rows_processed: int,
        duration_ms: int,
    ) -> Dict[str, Any]:
        return {
            "engine": engine,
            "checks_performed": checks,
            "validation_passed": True,
            "file_size_bytes": file_size_bytes,
            "rows_processed": rows_processed,
            "duration_ms": duration_ms,
        }
