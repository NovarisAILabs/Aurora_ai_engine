from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import os
import tempfile

from aurora_creation_engine import AuroraClient, AuroraAPIError


def test_sdk_artifact_parses_filename_and_headers():
    class Response:
        content = b"file"
        headers = {"Content-Disposition": 'attachment; filename="project.zip"', "Content-Type": "application/zip"}
    artifact = AuroraClient._artifact(Response())
    assert artifact.filename == "project.zip"
    assert artifact.content == b"file"
    assert artifact.media_type == "application/zip"
