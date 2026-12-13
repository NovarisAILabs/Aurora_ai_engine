"""Deterministic business KPI analysis from user-supplied data only."""
from __future__ import annotations

import math
from typing import Any


def analyze_metrics(metrics: list[dict[str, Any]]) -> dict[str, Any]:
    if not metrics or len(metrics) > 500:
        raise ValueError("Provide between 1 and 500 metric records.")
    output = []
    for index, item in enumerate(metrics):
        if not isinstance(item, dict) or not str(item.get("name") or "").strip():
            raise ValueError(f"Metric record {index + 1} requires a name.")
        name = str(item["name"]).strip()[:120]
        current = float(item.get("current"))
        previous = float(item.get("previous")) if item.get("previous") is not None else None
        if not math.isfinite(current) or (previous is not None and not math.isfinite(previous)):
            raise ValueError("Metric values must be finite numbers.")
        change = current - previous if previous is not None else None
        pct = (change / abs(previous) * 100) if previous not in (None, 0) else None
        output.append({
            "name": name, "current": current, "previous": previous,
            "absolute_change": change,
            "percentage_change": round(pct, 4) if pct is not None else None,
            "interpretation": "increase" if change is not None and change > 0 else "decrease" if change is not None and change < 0 else "unchanged" if change is not None else "baseline_only",
        })
    return {
        "metrics": output, "count": len(output),
        "data_source": "caller_supplied",
        "limitations": ["No business data is fetched or invented.", "Percentage change is undefined when the previous value is zero or absent.", "An increase is not automatically good; interpret each KPI in its business context."],
    }
