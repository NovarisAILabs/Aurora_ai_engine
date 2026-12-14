from pathlib import Path

import pytest

from core.object_storage import S3ArtifactStore


class FakeS3:
    def __init__(self):
        self.uploads = []

    def upload_file(self, path, bucket, key, ExtraArgs):
        self.uploads.append((path, bucket, key, ExtraArgs))

    def download_file(self, bucket, key, destination):
        Path(destination).write_bytes(b"shared-artifact")

    def delete_object(self, **kwargs):
        self.deleted = kwargs


def test_s3_artifact_keys_are_tenant_and_job_scoped(tmp_path):
    store = S3ArtifactStore.__new__(S3ArtifactStore)
    store.bucket = "aurora-test"
    store.prefix = "aurora-artifacts"
    store.client = FakeS3()
    source = tmp_path / "deck.pptx"
    source.write_bytes(b"presentation")
    record = store.upload_file(
        source, tenant_id="tenant-digest", job_id="job-123",
        filename="../../deck.pptx",
        content_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
    )
    assert record["key"] == "aurora-artifacts/tenant-digest/job-123/deck.pptx"
    assert store.client.uploads[0][3]["ContentType"].endswith("presentationml.presentation")


def test_s3_artifact_key_rejects_path_traversal():
    store = S3ArtifactStore.__new__(S3ArtifactStore)
    store.prefix = "aurora-artifacts"
    with pytest.raises(ValueError):
        store._validate_key("aurora-artifacts/tenant/../secrets.txt")
    with pytest.raises(ValueError):
        store._validate_key("other-bucket/tenant/file.txt")


def test_s3_download_uses_validated_managed_key(tmp_path):
    store = S3ArtifactStore.__new__(S3ArtifactStore)
    store.bucket = "aurora-test"
    store.prefix = "aurora-artifacts"
    store.client = FakeS3()
    target = store.download_file("aurora-artifacts/t/job/a.txt", tmp_path / "out" / "a.txt")
    assert target.read_bytes() == b"shared-artifact"
