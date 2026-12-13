"""Regression tests for planner failover and safe Code/App packaging."""
import zipfile

import pytest

from core import ai_planner
from core.validator import ValidationError, Validator
from engines.code_app import CodeAppEngine


def test_planner_fails_over_after_malformed_provider(monkeypatch):
    monkeypatch.setattr(ai_planner, "_call_groq", lambda *args: "not json")
    monkeypatch.setattr(ai_planner, "_call_gemini", lambda *args: '{"title":"Valid","data":{"rows":[{"category":"A","value":1}]}}')
    monkeypatch.setattr(ai_planner, "_call_pollinations_text", lambda *args: None)
    result = ai_planner.plan_blueprint("spreadsheet", "make a sheet")
    assert result["title"] == "Valid"
    assert result["engine_type"] == "spreadsheet"


def test_planner_rejects_non_object_json():
    assert ai_planner._parse_json('["not", "an", "object"]') is None


def test_code_engine_packages_project_without_executing(tmp_path, monkeypatch):
    engine = CodeAppEngine()
    path = engine.build("Starter App", {
        "files": [
            {"path": "index.html", "content": "<h1>Hello</h1>"},
            {"path": "assets/app.css", "content": "body { margin: 0; }"},
        ],
        "readme": "Review before running.",
    })
    try:
        assert path.suffix == ".zip"
        with zipfile.ZipFile(path) as archive:
            assert set(archive.namelist()) == {"index.html", "assets/app.css", "README.md"}
            assert archive.testzip() is None
        assert Validator.verify_file(str(path), ".zip", min_size_bytes=1) >= 1
    finally:
        path.unlink(missing_ok=True)


@pytest.mark.parametrize("unsafe", ["../outside.txt", "/etc/passwd", "C:\\Windows\\system.ini", ".git/config"])
def test_code_engine_rejects_unsafe_paths(unsafe):
    with pytest.raises(ValidationError):
        CodeAppEngine().build("Unsafe", {"files": [{"path": unsafe, "content": "x"}]})


def test_code_engine_rejects_duplicate_paths():
    with pytest.raises(ValidationError, match="Duplicate"):
        CodeAppEngine().build("Duplicate", {"files": [
            {"path": "index.html", "content": "one"},
            {"path": "index.html", "content": "two"},
        ]})


def test_code_engine_rejects_oversized_project():
    with pytest.raises(ValidationError, match="too large"):
        CodeAppEngine().build("Large", {"files": [
            {"path": "large.txt", "content": "x" * (CodeAppEngine.MAX_FILE_BYTES + 1)}
        ]})

    
def test_formula_engine_limits_exponents_and_expression_size():
    from core.math_engine import FormulaError, MathEngine
    with pytest.raises(FormulaError, match="Exponent"):
        MathEngine.evaluate_formula("2 ** 100")
    with pytest.raises(FormulaError, match="complex"):
        MathEngine.evaluate_formula("+".join(["1"] * 40))
    with pytest.raises(FormulaError):
        MathEngine.evaluate_formula("9" * 400)


def test_spreadsheet_formula_like_text_is_escaped(tmp_path):
    from openpyxl import load_workbook
    from engines.spreadsheet import SpreadsheetEngine
    path = SpreadsheetEngine().build("=HYPERLINK(1)", {
        "rows": [{"category": "=HYPERLINK('https://bad.example')", "value": 4}],
        "category_key": "category",
        "value_key": "value",
    }, None)
    try:
        workbook = load_workbook(path, data_only=False)
        sheet = workbook["Data"]
        assert sheet["A1"].data_type == "s"
        assert sheet["A3"].data_type == "s"
        assert sheet["A3"].value.startswith("'=")
    finally:
        import os
        os.unlink(path)


def test_code_engine_rejects_invalid_python_without_running_it():
    with pytest.raises(ValidationError, match="Python syntax"):
        CodeAppEngine().build("Broken", {"files": [{"path": "app.py", "content": "def broken(:\n pass"}]})


def test_code_engine_rejects_invalid_json():
    with pytest.raises(ValidationError, match="Invalid JSON"):
        CodeAppEngine().build("Broken", {"files": [{"path": "package.json", "content": "{bad json"}]})


def test_code_planner_uses_local_school_template_when_all_providers_fail(monkeypatch):
    monkeypatch.setattr(ai_planner, "_call_groq", lambda *args: None)
    monkeypatch.setattr(ai_planner, "_call_gemini", lambda *args: None)
    monkeypatch.setattr(ai_planner, "_call_pollinations_text", lambda *args: None)
    result = ai_planner.plan_blueprint("code", "Create a Python school management app with students, teachers, attendance and grades")
    assert result["planning_provider"] == "local-template"
    paths = {item["path"] for item in result["data"]["files"]}
    assert {"app.py", "tests/test_app.py", "requirements.txt"} <= paths
    source = next(item["content"] for item in result["data"]["files"] if item["path"] == "app.py")
    import ast
    ast.parse(source)


def test_image_provider_order_always_includes_free_fallback(monkeypatch):
    from engines.image import ImageEngine
    monkeypatch.setenv("AURORA_IMAGE_PROVIDERS", "fal,huggingface_providers")
    order = ImageEngine()._provider_order()
    assert order[:2] == ["fal", "huggingface_providers"]
    assert order[-1] == "pollinations"
