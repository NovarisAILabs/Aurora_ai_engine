from __future__ import annotations

import hashlib
import io
import zipfile

import pytest

from scripts.live_smoke import validate_artifact


OFFICE_FILES = {
    "docx": {
        "[Content_Types].xml": b"<Types/>",
        "word/document.xml": b"<document/>",
    },
    "xlsx": {
        "[Content_Types].xml": b"<Types/>",
        "xl/workbook.xml": b"<workbook/>",
        "xl/worksheets/sheet1.xml": b"<worksheet/>",
    },
    "pptx": {
        "[Content_Types].xml": b"<Types/>",
        "ppt/presentation.xml": b"<presentation/>",
        "ppt/slides/slide1.xml": b"<slide/>",
    },
}


def package(files: dict[str, bytes]) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, body in files.items():
            archive.writestr(name, body)
    return output.getvalue()


@pytest.mark.parametrize("kind", ["docx", "xlsx", "pptx"])
def test_office_artifacts_require_expected_package_parts_and_valid_xml(kind: str) -> None:
    files = dict(OFFICE_FILES[kind])
    # Ensure the fixture also passes the production minimum-size boundary.
    files["padding.txt"] = b"".join(hashlib.sha256(str(i).encode()).digest() for i in range(48))
    validate_artifact(kind, package(files))


@pytest.mark.parametrize("kind", ["docx", "xlsx", "pptx"])
def test_office_artifacts_reject_generic_zip(kind: str) -> None:
    with pytest.raises(ValueError, match="missing required entries"):
        validate_artifact(kind, package({"readme.txt": b"not an office document", "padding.txt": b"".join(hashlib.sha256(str(i).encode()).digest() for i in range(48))}))


def test_office_artifacts_reject_malformed_required_xml() -> None:
    files = dict(OFFICE_FILES["docx"])
    files["word/document.xml"] = b"<document>"
    files["padding.txt"] = b"".join(hashlib.sha256(str(i).encode()).digest() for i in range(48))
    with pytest.raises(ValueError, match="invalid XML"):
        validate_artifact("docx", package(files))


def test_code_zip_still_accepts_valid_source_package() -> None:
    validate_artifact("zip", package({"index.html": b"<h1>AURORA</h1>"}))


def test_zip_rejects_corrupt_container() -> None:
    with pytest.raises(ValueError, match="readable ZIP"):
        validate_artifact("zip", b"PK\\x03\\x04" + b"x" * 100)
