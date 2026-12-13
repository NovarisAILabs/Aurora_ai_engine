"""Deterministic education helpers that structure supplied learning material."""
from __future__ import annotations

import re
from typing import Any


def build_lesson(topic: str, level: str = "beginner", objectives: list[str] | None = None, source_material: str = "") -> dict[str, Any]:
    topic = re.sub(r"\s+", " ", str(topic or "")).strip()
    if not topic or len(topic) > 240:
        raise ValueError("A lesson topic of 1-240 characters is required.")
    level = str(level or "beginner").lower()
    if level not in {"beginner", "intermediate", "advanced"}:
        raise ValueError("level must be beginner, intermediate or advanced.")
    goals = [str(x).strip()[:240] for x in (objectives or []) if str(x).strip()][:8]
    if not goals:
        goals = [f"Explain the core ideas of {topic}", f"Apply {topic} to a practical example", f"Check understanding of {topic}"]
    material = re.sub(r"\s+", " ", str(source_material or "")).strip()[:12000]
    chunks = [x.strip() for x in re.split(r"(?<=[.!?])\s+", material) if x.strip()]
    key_points = chunks[:6] if chunks else [
        f"Define {topic} and explain why it matters.",
        f"Identify the main concepts and vocabulary used in {topic}.",
        f"Work through a simple example involving {topic}.",
        f"Apply the idea to a realistic situation and explain the result.",
    ]
    return {
        "topic": topic, "level": level, "objectives": goals,
        "lesson_outline": [
            {"stage": "Connect", "minutes": 5, "activity": f"Introduce {topic} with a question or familiar example."},
            {"stage": "Explain", "minutes": 12, "activity": "Teach the key ideas using clear definitions and worked examples.", "key_points": key_points},
            {"stage": "Practice", "minutes": 10, "activity": "Guide learners through a worked task, then let them try a similar task."},
            {"stage": "Check understanding", "minutes": 8, "activity": "Use retrieval questions and ask learners to explain their reasoning."},
            {"stage": "Reflect", "minutes": 5, "activity": "Summarise what was learned and identify the next practice step."},
        ],
        "source_material_used": bool(material),
        "limitations": ["This is a structured lesson scaffold, not a verified subject-matter answer key.", "When source material is supplied, key points are extracted from that text rather than independently researched."],
    }


def build_quiz(topic: str, source_material: str = "", question_count: int = 5) -> dict[str, Any]:
    topic = re.sub(r"\s+", " ", str(topic or "")).strip()
    if not topic or len(topic) > 240:
        raise ValueError("A quiz topic of 1-240 characters is required.")
    if not 1 <= int(question_count) <= 20:
        raise ValueError("question_count must be between 1 and 20.")
    sentences = [x.strip() for x in re.split(r"(?<=[.!?])\s+", str(source_material or "")) if len(x.strip()) >= 20]
    questions = []
    for index in range(int(question_count)):
        if index < len(sentences):
            statement = sentences[index][:400]
            questions.append({"number": index + 1, "type": "short_answer", "question": f"Explain the meaning or importance of this statement: {statement}", "answer_guidance": "Use the supplied statement and explain it in your own words."})
        else:
            questions.append({"number": index + 1, "type": "reflection", "question": f"Describe one important concept about {topic} and give an example.", "answer_guidance": "Answers depend on the lesson material; review for accuracy and understanding."})
    return {"topic": topic, "question_count": len(questions), "questions": questions, "answer_key_status": "No factual answer key is fabricated; questions are source-grounded prompts or reflection questions."}
