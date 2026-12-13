"""AURORA AI Planner — converts natural-language prompts into rich engine
blueprints, with ordered multi-provider failover (Groq -> Gemini -> Pollinations).

Each provider is tried in turn. A 429 (rate limit), timeout, missing key, or
malformed response moves to the next provider instead of failing the request.
"""

import json
import logging
import os
import requests

from core.blueprint_validator import blueprint_issue
from core.router import route_creation

logger = logging.getLogger("aurora.ai_planner")

SYSTEM_INSTRUCTIONS = {
    "spreadsheet": (
        'Return ONLY valid JSON: {"title": "...", "data": {"rows": [{"category": "...", "value": 100}], '
        '"category_key": "category", "value_key": "value", "formulas": {"Growth": "200 - 100"}}}. '
        "Generate realistic, accurate rows and numbers matching the user request."
    ),
    "presentation": (
        'Return ONLY valid JSON: {"title": "...", "data": {"subtitle": "...", "transition": "fade", '
        '"slides": [{"title": "...", "bullets": ["point 1", "point 2", "point 3"], "notes": "...", '
        '"images": [{"prompt": "specific visual asset description", "caption": "short caption"}]}]}}. '
        "Generate 4 to 8 detailed slides. If the user requests pictures or visuals, include one or two specific image prompts on relevant slides. Never invent product facts."
    ),
    "document": (
        'Return ONLY valid JSON: {"title": "...", "data": {"subtitle": "...", '
        '"sections": [{"heading": "...", "paragraphs": ["..."], "bullets": ["..."]}], '
        '"table": {"title": "...", "columns": ["item", "value"], "rows": [{"item": "...", "value": 100}]}, '
        '"value_key": "value"}}.'
    ),
    "design": (
        'Return ONLY valid JSON: {"title": "...", "data": {"kind": "chart", '
        '"rows": [{"category": "...", "value": 100}], "category_key": "category", "value_key": "value"}}.'
    ),
    "video": (
        'Return ONLY valid JSON: {"title": "...", "data": {"voice": "en-US-AriaNeural", '
        '"scenes": [{"prompt": "detailed visual image prompt", "narration": "spoken voiceover sentence"}]}}. '
        "Generate 3 engaging scenes."
    ),
    "code": (
        'Return ONLY valid JSON: {"title": "...", "data": {"files": [{"path": "index.html", "content": "..."}], '
        '"readme": "How to run this project"}}. Generate complete, working source files.'
    ),
}

# Confirm this model name against the current Gemini model list — Google retires
# model IDs over time.
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")

PROVIDERS = ("groq", "gemini", "pollinations")


def _local_code_blueprint(user_prompt: str) -> dict:
    """Return a reviewable local starter when all hosted planning providers fail."""
    school = any(word in user_prompt.lower() for word in ("school", "student", "teacher", "attendance", "grade"))
    if school:
        title = "School Management Starter"
        app_source = '''"""School management starter using only the Python standard library."""
import argparse
import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).with_name("school.db")

def connect():
    db = sqlite3.connect(DB_PATH)
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript("""
    CREATE TABLE IF NOT EXISTS students(id INTEGER PRIMARY KEY, name TEXT NOT NULL, class_name TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS teachers(id INTEGER PRIMARY KEY, name TEXT NOT NULL, subject TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS subjects(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
    CREATE TABLE IF NOT EXISTS attendance(id INTEGER PRIMARY KEY, student_id INTEGER NOT NULL REFERENCES students(id), day TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('present','absent','late')));
    CREATE TABLE IF NOT EXISTS grades(id INTEGER PRIMARY KEY, student_id INTEGER NOT NULL REFERENCES students(id), subject_id INTEGER NOT NULL REFERENCES subjects(id), score REAL NOT NULL CHECK(score >= 0 AND score <= 100));
    """)
    return db

def add_student(name, class_name):
    if not name.strip() or not class_name.strip(): raise ValueError("Name and class are required")
    with connect() as db: db.execute("INSERT INTO students(name,class_name) VALUES (?,?)", (name.strip(), class_name.strip()))

def add_teacher(name, subject):
    if not name.strip() or not subject.strip(): raise ValueError("Name and subject are required")
    with connect() as db: db.execute("INSERT INTO teachers(name,subject) VALUES (?,?)", (name.strip(), subject.strip()))

def add_subject(name):
    if not name.strip(): raise ValueError("Subject name is required")
    with connect() as db: db.execute("INSERT INTO subjects(name) VALUES (?)", (name.strip(),))

def record_attendance(student_id, day, status):
    if status not in {"present", "absent", "late"}: raise ValueError("Status must be present, absent or late")
    with connect() as db: db.execute("INSERT INTO attendance(student_id,day,status) VALUES (?,?,?)", (student_id, day, status))

def record_grade(student_id, subject_id, score):
    score = float(score)
    if not 0 <= score <= 100: raise ValueError("Score must be between 0 and 100")
    with connect() as db: db.execute("INSERT INTO grades(student_id,subject_id,score) VALUES (?,?,?)", (student_id, subject_id, score))

def report():
    with connect() as db:
        return {
            "students": db.execute("SELECT COUNT(*) FROM students").fetchone()[0],
            "teachers": db.execute("SELECT COUNT(*) FROM teachers").fetchone()[0],
            "subjects": db.execute("SELECT COUNT(*) FROM subjects").fetchone()[0],
            "attendance_records": db.execute("SELECT COUNT(*) FROM attendance").fetchone()[0],
            "average_score": db.execute("SELECT ROUND(AVG(score),2) FROM grades").fetchone()[0] or 0,
        }

def main():
    parser = argparse.ArgumentParser(description="School records starter")
    sub = parser.add_subparsers(dest="command", required=True)
    for command, fields in {"student":("name","class_name"),"teacher":("name","subject"),"subject":("name",)}.items():
        item = sub.add_parser(command)
        for field in fields: item.add_argument(field)
    sub.add_parser("report")
    args = parser.parse_args()
    if args.command == "student": add_student(args.name,args.class_name)
    elif args.command == "teacher": add_teacher(args.name,args.subject)
    elif args.command == "subject": add_subject(args.name)
    else: print(report())

if __name__ == "__main__": main()
'''
        test_source = '''import tempfile
import unittest
from pathlib import Path
import app

class SchoolAppTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        app.DB_PATH = Path(self.tmp.name) / "test.db"
    def tearDown(self): self.tmp.cleanup()
    def test_add_student_and_report(self):
        app.add_student("Ada", "JSS 1")
        self.assertEqual(app.report()["students"], 1)
    def test_grade_validation(self):
        with self.assertRaises(ValueError): app.record_grade(1, 1, 120)
    def test_attendance_validation(self):
        with self.assertRaises(ValueError): app.record_attendance(1, "2026-01-01", "unknown")

if __name__ == "__main__": unittest.main()
'''
        files = [
            {"path": "app.py", "content": app_source},
            {"path": "tests/test_app.py", "content": test_source},
            {"path": "requirements.txt", "content": "# Python standard library only\n"},
        ]
        readme = ("# School Management Starter\n\nA standard-library Python + SQLite starter for student, teacher, subject, attendance, grade and summary-report records.\n\n"
                  "## Run\n\n1. Use Python 3.10 or newer.\n2. Run: python app.py report\n3. Add records with: python app.py student \"Ada\" \"JSS 1\"; python app.py teacher \"Mr Obi\" \"Mathematics\"; python app.py subject \"Mathematics\".\n"
                  "4. Run tests with: python -m unittest discover -s tests\n\n"
                  "This is a starter scaffold, not a hosted school information system. Review and extend it before real deployment.\n")
    else:
        title = "Python Project Starter"
        files = [{"path":"app.py","content":'"""Starter application generated while hosted planning providers are unavailable."""\n\ndef main():\n    print("Project starter. Describe the required modules and extend this entry point.")\n\nif __name__ == "__main__":\n    main()\n'}]
        readme = "# Python Project Starter\n\nA minimal Python starter scaffold. Extend it to match the requested requirements.\n"
    return {"engine_type":"code","title":title,"data":{"files":files,"readme":readme},
            "planning_provider":"local-template","planning_fallback":True}


def plan_blueprint(engine_type: str, user_prompt: str) -> dict | None:
    """Return an engine blueprint dict, or None if every provider fails."""
    if engine_type == "image":
        return {"engine_type": "image", "title": user_prompt[:60], "data": {"prompt": user_prompt}}

    sys_prompt = SYSTEM_INSTRUCTIONS.get(engine_type)
    if not sys_prompt:
        logger.warning("No system instructions for engine_type=%r", engine_type)
        return None

    # Validate each provider response before accepting it. A syntactically invalid
    # response must not prevent the next provider from being tried.
    provider_calls = (
        ("groq", _call_groq),
        ("gemini", _call_gemini),
        ("pollinations", _call_pollinations_text),
    )
    for provider_name, call_provider in provider_calls:
        try:
            raw = call_provider(sys_prompt, user_prompt)
        except Exception as exc:  # noqa: BLE001 - one provider must not block the others
            logger.warning("%s provider failed unexpectedly: %s", provider_name, type(exc).__name__)
            continue
        if not raw:
            continue
        parsed = _parse_json(raw)
        if not isinstance(parsed, dict):
            logger.warning("%s returned a non-object or malformed blueprint; failing over", provider_name)
            continue
        if not isinstance(parsed.get("data"), dict):
            logger.warning("%s blueprint has no object-valued data; failing over", provider_name)
            continue
        issue = blueprint_issue(engine_type, parsed["data"])
        if issue:
            logger.warning("%s returned an unusable %s blueprint: %s; failing over", provider_name, engine_type, issue)
            continue
        parsed["engine_type"] = engine_type
        parsed["title"] = str(parsed.get("title") or user_prompt[:120])[:200]
        return parsed

    # Keep creation usable during provider outages with an engine-valid,
    # deterministic local blueprint. The provider is disclosed as local-router.
    # Preserve the richer domain-specific school starter while the generic
    # router handles the remaining code requests.
    if engine_type == "code" and any(word in user_prompt.lower() for word in ("school", "student", "teacher", "attendance", "grade")):
        return _local_code_blueprint(user_prompt)

    fallback = route_creation(engine_type, user_prompt)
    if fallback is not None:
        issue = blueprint_issue(engine_type, fallback.get("data"))
        if issue:
            logger.error("Local router returned invalid %s blueprint: %s", engine_type, issue)
            return None
        logger.warning("Hosted planners unavailable; using local router for %s", engine_type)
        return fallback

    logger.error("All planners failed and no local route exists for engine_type=%r", engine_type)
    return None


def _parse_json(raw: str) -> dict | None:
    """Strict cleanup: strip markdown fences and isolate the JSON object."""
    try:
        cleaned = raw.strip()
        if cleaned.startswith("```"):
            cleaned = cleaned.split("\n", 1)[1]
            cleaned = cleaned.rsplit("```", 1)[0]
        cleaned = cleaned.strip()
        # Trim any prose before/after the JSON object.
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start != -1 and end != -1:
            cleaned = cleaned[start : end + 1]
        parsed = json.loads(cleaned)
        return parsed if isinstance(parsed, dict) else None
    except Exception as exc:
        logger.warning("JSON parse error: %s", exc)
        return None


def _call_groq(sys_prompt: str, user_prompt: str) -> str | None:
    key = os.getenv("GROQ_API_KEY")
    if not key:
        logger.info("Groq skipped: GROQ_API_KEY not set")
        return None
    try:
        r = requests.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json={
                "model": "llama-3.3-70b-versatile",
                "messages": [
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": 0.4,
            },
            timeout=25,
        )
        if r.status_code == 200:
            return r.json()["choices"][0]["message"]["content"]
        logger.warning("Groq returned HTTP %s — failing over", r.status_code)
    except requests.RequestException as exc:
        logger.warning("Groq request error: %s — failing over", exc)
    return None


def _call_gemini(sys_prompt: str, user_prompt: str) -> str | None:
    key = os.getenv("GEMINI_API_KEY")
    if not key:
        logger.info("Gemini skipped: GEMINI_API_KEY not set")
        return None
    try:
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{GEMINI_MODEL}:generateContent?key={key}"
        )
        r = requests.post(
            url,
            json={"contents": [{"parts": [{"text": f"{sys_prompt}\n\nUser Request: {user_prompt}"}]}]},
            timeout=25,
        )
        if r.status_code == 200:
            return r.json()["candidates"][0]["content"]["parts"][0]["text"]
        logger.warning("Gemini returned HTTP %s — failing over", r.status_code)
    except requests.RequestException as exc:
        logger.warning("Gemini request error: %s — failing over", exc)
    except (KeyError, IndexError) as exc:
        logger.warning("Gemini response shape unexpected: %s — failing over", exc)
    return None


def _call_pollinations_text(sys_prompt: str, user_prompt: str) -> str | None:
    """Last-resort provider: no API key required."""
    try:
        r = requests.post(
            "https://text.pollinations.ai/openai",
            json={
                "model": "openai",
                "messages": [
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "response_format": {"type": "json_object"},
            },
            timeout=30,
        )
        if r.status_code == 200 and r.text:
            return r.text
        logger.warning("Pollinations returned HTTP %s", r.status_code)
    except requests.RequestException as exc:
        logger.warning("Pollinations request error: %s", exc)
    return None
