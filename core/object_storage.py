"""S3-compatible artifact storage (AWS S3, Cloudflare R2, MinIO).

The boto3 dependency is loaded lazily. Credentials are read from environment
variables and are never logged or returned in API payloads.
"""
from __future__ import annotations

import mimetypes
import os
import re
from pathlib import Path
from typing import BinaryIO


class S3ArtifactStore:
    def __init__(
        self, *, bucket: str, endpoint_url: str | None = None,
        access_key_id: str, secret_access_key: str, region: str = "auto",
        prefix: str = "aurora-artifacts",
    ) -> None:
        if not bucket or not access_key_id or not secret_access_key:
            raise ValueError("Object storage bucket and credentials are required.")
        try:
            import boto3
            from botocore.config import Config
        except ImportError as exc:
            raise RuntimeError("S3-compatible storage requires boto3.") from exc
        self.bucket = bucket
        self.prefix = self._segment(prefix)
        self.client = boto3.client(
            "s3", endpoint_url=endpoint_url or None,
            aws_access_key_id=access_key_id,
            aws_secret_access_key=secret_access_key,
            region_name=region or "auto",
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
        )

    @staticmethod
    def _segment(value: str) -> str:
        clean = re.sub(r"[^A-Za-z0-9._-]", "-", str(value)).strip(".-")
        if not clean or clean in {".", ".."}:
            raise ValueError("Invalid object storage key segment.")
        return clean[:160]

    def key_for(self, tenant_id: str, job_id: str, filename: str) -> str:
        tenant = self._segment(tenant_id)
        job = self._segment(job_id)
        name = self._segment(Path(filename).name)
        return f"{self.prefix}/{tenant}/{job}/{name}"

    def upload_file(
        self, path: str | Path, *, tenant_id: str, job_id: str,
        filename: str | None = None, content_type: str | None = None,
    ) -> dict[str, str | int]:
        source = Path(path)
        if not source.is_file():
            raise FileNotFoundError("Artifact file is not available for upload.")
        name = Path(filename or source.name).name
        key = self.key_for(tenant_id, job_id, name)
        media_type = content_type or mimetypes.guess_type(name)[0] or "application/octet-stream"
        self.client.upload_file(
            str(source), self.bucket, key,
            ExtraArgs={"ContentType": media_type, "Metadata": {"aurora-job-id": self._segment(job_id)}},
        )
        return {"bucket": self.bucket, "key": key, "filename": name,
                "media_type": media_type, "size_bytes": source.stat().st_size}

    def download_file(self, key: str, destination: str | Path) -> Path:
        safe_key = self._validate_key(key)
        target = Path(destination)
        target.parent.mkdir(parents=True, exist_ok=True)
        self.client.download_file(self.bucket, safe_key, str(target))
        return target

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=self._validate_key(key))

    def _validate_key(self, key: str) -> str:
        value = str(key)
        if not value.startswith(self.prefix + "/") or "\\" in value or any(p in {"", ".", ".."} for p in value.split("/")):
            raise ValueError("Artifact key is outside the managed AURORA prefix.")
        return value

    @classmethod
    def from_env(cls) -> "S3ArtifactStore":
        return cls(
            bucket=os.getenv("AURORA_OBJECT_STORAGE_BUCKET", ""),
            endpoint_url=os.getenv("AURORA_OBJECT_STORAGE_ENDPOINT"),
            access_key_id=os.getenv("AURORA_OBJECT_STORAGE_ACCESS_KEY_ID", ""),
            secret_access_key=os.getenv("AURORA_OBJECT_STORAGE_SECRET_ACCESS_KEY", ""),
            region=os.getenv("AURORA_OBJECT_STORAGE_REGION", "auto"),
            prefix=os.getenv("AURORA_OBJECT_STORAGE_PREFIX", "aurora-artifacts"),
        )
