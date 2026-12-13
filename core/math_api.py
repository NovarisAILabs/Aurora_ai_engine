"""Reusable deterministic math API operations."""
from __future__ import annotations

from typing import Any
from pydantic import BaseModel, Field
from core.math_engine import MathEngine


class MathSummaryRequest(BaseModel):
    values: list[float] = Field(min_length=1, max_length=10000)


class MathFormulaRequest(BaseModel):
    expression: str = Field(min_length=1, max_length=400)


def summarize_values(values: list[float]) -> dict[str, Any]:
    return MathEngine.summarize([float(value) for value in values])


def evaluate_expression(expression: str) -> float:
    return MathEngine.evaluate_formula(expression)
