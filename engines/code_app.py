"""Safe project packaging engine for generated source files.

This engine deliberately does not execute generated code. It validates paths,
limits archive size, and produces a downloadable ZIP for review or deployment
in a separately isolated environment.
"""
from __future__ import annotations

import ast
import json
import os
import re
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

from core.validator import ValidationError
from core.media_assets import build_image_asset, normalize_image_specs


class CodeAppEngine:
    extension = ".zip"
    MAX_FILES = 80
    MAX_FILE_BYTES = 256_000
    MAX_TOTAL_BYTES = 2_000_000
    MAX_PATH_CHARS = 180

    @staticmethod
    def _safe_path(raw: Any) -> str:
        if not isinstance(raw, str) or not raw.strip():
            raise ValidationError("Every generated file needs a non-empty path.")
        value = raw.replace("\\", "/").strip()
        path = PurePosixPath(value)
        if (not path.parts or str(path) == "." or path.is_absolute() or any(part in ("", ".", "..") for part in path.parts)
                or re.match(r"^[A-Za-z]:", value) or ":" in value or chr(0) in value
                or any(ord(char) < 32 for char in value) or len(value) > CodeAppEngine.MAX_PATH_CHARS):
            raise ValidationError(f"Unsafe project path: {value[:80]}")
        if any(part in {".git", ".ssh", ".aws", ".env"} for part in path.parts):
            raise ValidationError("Generated project may not write into sensitive metadata folders.")
        return str(path)

    @staticmethod
    def _validate_source(path: str, content: str) -> None:
        suffix = PurePosixPath(path).suffix.lower()
        try:
            if suffix == ".py":
                ast.parse(content, filename=path)
            elif suffix == ".json":
                parsed = json.loads(content)
                if PurePosixPath(path).name == "package.json" and not isinstance(parsed, dict):
                    raise ValidationError("package.json must contain a JSON object.")
        except SyntaxError as exc:
            raise ValidationError(f"Python syntax error in {path} at line {exc.lineno or 1}.") from exc
        except json.JSONDecodeError as exc:
            raise ValidationError(f"Invalid JSON in {path} at line {exc.lineno}.") from exc

    def build(self, title: str, data: dict, theme: dict | None = None) -> Path:
        files = data.get("files")
        if not isinstance(files, list) or not files:
            raise ValidationError("Code projects require a non-empty 'files' list.")
        if len(files) > self.MAX_FILES:
            raise ValidationError(f"Project exceeds the {self.MAX_FILES}-file limit.")

        normalized: dict[str, str] = {}
        binary_files: dict[str, bytes] = {}
        total = 0
        for item in files:
            if not isinstance(item, dict):
                raise ValidationError("Each project file must be an object with path and content.")
            path = self._safe_path(item.get("path"))
            content = item.get("content")
            if not isinstance(content, str):
                raise ValidationError(f"File content must be text: {path}")
            self._validate_source(path, content)
            encoded = content.encode("utf-8")
            if len(encoded) > self.MAX_FILE_BYTES:
                raise ValidationError(f"Project file is too large: {path}")
            if path in normalized:
                raise ValidationError(f"Duplicate project path: {path}")
            normalized[path] = content
            total += len(encoded)
        if total > self.MAX_TOTAL_BYTES:
            raise ValidationError("Project exceeds the total uncompressed size limit.")

        readme = data.get("readme")
        if isinstance(readme, str) and readme.strip() and "README.md" not in normalized:
            normalized["README.md"] = readme[: self.MAX_FILE_BYTES]
            total += len(normalized["README.md"].encode("utf-8"))
        if total > self.MAX_TOTAL_BYTES:
            raise ValidationError("Project exceeds the total uncompressed size limit.")

        # Generated visuals can be bundled into the project as normal image assets.
        for idx, visual_spec in enumerate(normalize_image_specs(data.get("images"))):
            raw_path = visual_spec.get("path") if isinstance(visual_spec, dict) else None
            image_name = self._safe_path(raw_path or f"assets/aurora-image-{idx + 1}.png")
            if not image_name.lower().endswith(".png"):
                raise ValidationError("Generated project image paths must end in .png.")
            if image_name in normalized or image_name in binary_files:
                raise ValidationError(f"Duplicate project path: {image_name}")
            visual_path = build_image_asset(visual_spec, f"{title}_project_image_{idx + 1}", 768, 768, seed=500 + idx, allow_paid_inference=bool(data.get("allow_paid_inference", False)))
            try:
                image_bytes = visual_path.read_bytes()
            finally:
                visual_path.unlink(missing_ok=True)
            if len(image_bytes) > self.MAX_FILE_BYTES:
                raise ValidationError(f"Generated project image is too large: {image_name}")
            binary_files[image_name] = image_bytes
            total += len(image_bytes)
            if total > self.MAX_TOTAL_BYTES:
                raise ValidationError("Project exceeds the total uncompressed size limit.")

        if not any(name in normalized for name in ("index.html", "README.md", "package.json", "pyproject.toml")):
            normalized["README.md"] = (
                f"# {title}\n\nGenerated project source. Review the files before running.\n"
            )

        fd, name = tempfile.mkstemp(prefix="aurora_project_", suffix=self.extension)
        os.close(fd)
        path = Path(name)
        try:
            with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                for filename, content in normalized.items():
                    archive.writestr(filename, content)
                for filename, content in binary_files.items():
                    archive.writestr(filename, content)
            with zipfile.ZipFile(path, "r") as archive:
                bad = archive.testzip()
                if bad:
                    raise ValidationError(f"Project archive failed integrity validation: {bad}")
                if len(archive.namelist()) != len(normalized) + len(binary_files):
                    raise ValidationError("Project archive contains unexpected duplicate entries.")
            return path
        except Exception:
            path.unlink(missing_ok=True)
            raise
