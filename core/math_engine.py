"""Deterministic calculations, data aggregation, and safe formula evaluation."""

from __future__ import annotations

import ast
import math
import operator
import statistics
from typing import Any, Dict, Iterable, List, Tuple

_ALLOWED_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.FloorDiv: operator.floordiv,
}

_ALLOWED_UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


class FormulaError(ValueError):
    """Raised when a formula is not a safe arithmetic expression."""


class MathEngine:
    """Pure, deterministic numerical helpers used by every specialist engine."""

    @staticmethod
    def extract_numbers(rows: Iterable[Dict[str, Any]], key: str) -> List[float]:
        values: List[float] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            raw = row.get(key)
            if isinstance(raw, bool) or raw is None:
                continue
            try:
                values.append(float(raw))
            except (TypeError, ValueError):
                continue
        return values

    @staticmethod
    def summarize(values: List[float]) -> Dict[str, float]:
        if not values:
            return {
                "count": 0,
                "sum": 0.0,
                "mean": 0.0,
                "min": 0.0,
                "max": 0.0,
                "median": 0.0,
                "std_dev": 0.0,
            }
        return {
            "count": len(values),
            "sum": round(sum(values), 4),
            "mean": round(statistics.fmean(values), 4),
            "min": round(min(values), 4),
            "max": round(max(values), 4),
            "median": round(statistics.median(values), 4),
            "std_dev": round(statistics.pstdev(values), 4),
        }

    @staticmethod
    def group_and_total(
        rows: Iterable[Dict[str, Any]], key: str, value_key: str
    ) -> Tuple[List[str], List[float]]:
        totals: Dict[str, float] = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            label = str(row.get(key, "Unspecified"))
            raw = row.get(value_key)
            if isinstance(raw, bool) or raw is None:
                continue
            try:
                totals[label] = totals.get(label, 0.0) + float(raw)
            except (TypeError, ValueError):
                continue
        labels = sorted(totals.keys())
        return labels, [round(totals[label], 4) for label in labels]

    @staticmethod
    def percentages(values: List[float]) -> List[float]:
        total = sum(values)
        if total == 0:
            return [0.0 for _ in values]
        return [round(v / total * 100, 2) for v in values]

    @staticmethod
    def evaluate_formula(expression: str) -> float:
        """Evaluate a numeric-only arithmetic expression with AST whitelisting."""
        try:
            tree = ast.parse(expression, mode="eval")
        except SyntaxError as exc:
            raise FormulaError(f"Invalid formula: {expression!r}") from exc

        nodes = list(ast.walk(tree))
        if len(nodes) > 64:
            raise FormulaError("Formula is too complex (maximum 64 syntax nodes).")

        def depth(node: ast.AST) -> int:
            children = list(ast.iter_child_nodes(node))
            return 1 + max((depth(child) for child in children), default=0)

        if depth(tree) > 16:
            raise FormulaError("Formula is too deeply nested (maximum depth 16).")

        def bounded(value: float) -> float:
            try:
                numeric = float(value)
            except (OverflowError, TypeError, ValueError) as exc:
                raise FormulaError("Formula result is outside the supported numeric range.") from exc
            if not math.isfinite(numeric) or abs(numeric) > 1e15:
                raise FormulaError("Formula result is outside the supported numeric range.")
            return numeric

        def visit(node: ast.AST) -> float:
            if isinstance(node, ast.Expression):
                return visit(node.body)
            if isinstance(node, ast.Constant) and type(node.value) in (int, float):
                return bounded(node.value)
            if isinstance(node, ast.BinOp) and type(node.op) in _ALLOWED_BIN_OPS:
                left, right = visit(node.left), visit(node.right)
                if isinstance(node.op, ast.Pow) and abs(right) > 12:
                    raise FormulaError("Exponent magnitude is limited to 12.")
                try:
                    return bounded(_ALLOWED_BIN_OPS[type(node.op)](left, right))
                except (ArithmeticError, OverflowError) as exc:
                    raise FormulaError("Formula arithmetic is outside the supported range.") from exc
            if isinstance(node, ast.UnaryOp) and type(node.op) in _ALLOWED_UNARY_OPS:
                return bounded(_ALLOWED_UNARY_OPS[type(node.op)](visit(node.operand)))
            raise FormulaError(f"Unsupported element in formula: {expression!r}")

        return visit(tree)
