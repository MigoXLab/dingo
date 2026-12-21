"""Summarize paired human and judge labels from a frozen review panel."""

import json
from collections import Counter
from collections.abc import Iterable

HUMAN_LABELS = ("pass", "fail")
JUDGE_LABELS = (*HUMAN_LABELS, "abstain", "error", "missing")


def summarize_judge_calibration(lines: Iterable[str]) -> dict:
    """Read JSONL with one row per planned case and criterion."""
    counts_by_criterion = {}
    seen = set()
    disagreements = []
    for line_number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as error:
            raise ValueError(f"Line {line_number}: invalid JSON") from error
        if not isinstance(row, dict):
            raise ValueError(f"Line {line_number}: expected an object")
        case, criterion = row.get("case_id"), row.get("criterion")
        human, judge = row.get("human"), row.get("judge")
        if not isinstance(case, str) or not case.strip() or not isinstance(criterion, str) or not criterion.strip():
            raise ValueError(f"Line {line_number}: case_id and criterion must be nonempty strings")
        case, criterion = case.strip(), criterion.strip()
        if human not in HUMAN_LABELS or (judge is not None and judge not in JUDGE_LABELS):
            raise ValueError(f"Line {line_number}: invalid human or judge decision")
        key = (criterion, case)
        if key in seen:
            raise ValueError(f"Line {line_number}: duplicate case_id and criterion")
        seen.add(key)

        judge = "missing" if judge is None else judge
        counts = counts_by_criterion.setdefault(criterion, Counter())
        counts[human, judge] += 1
        if judge in HUMAN_LABELS and human != judge:
            disagreements.append({"case_id": case, "criterion": criterion, "human": human, "judge": judge})

    if not seen:
        raise ValueError("The calibration panel has no cases")

    return {
        "criteria": {name: _summary(counts) for name, counts in sorted(counts_by_criterion.items())},
        "disagreements": disagreements,
    }


def _summary(counts: Counter) -> dict:
    false_passes = counts["fail", "pass"]
    false_fails = counts["pass", "fail"]
    agreed = counts["pass", "pass"] + counts["fail", "fail"]
    scored = agreed + false_passes + false_fails
    scored_human_fail = counts["fail", "fail"] + false_passes
    scored_human_pass = counts["pass", "pass"] + false_fails
    planned = sum(counts.values())
    return {
        "planned": planned,
        "human_pass": sum(counts["pass", label] for label in JUDGE_LABELS),
        "human_fail": sum(counts["fail", label] for label in JUDGE_LABELS),
        "scored": scored,
        "coverage_rate": scored / planned,
        "abstained": counts["pass", "abstain"] + counts["fail", "abstain"],
        "errors": counts["pass", "error"] + counts["fail", "error"],
        "missing": counts["pass", "missing"] + counts["fail", "missing"],
        "agreed": agreed,
        "agreement_rate": agreed / scored if scored else None,
        "false_passes": false_passes,
        "scored_human_fail": scored_human_fail,
        "false_pass_rate": false_passes / scored_human_fail if scored_human_fail else None,
        "false_fails": false_fails,
        "scored_human_pass": scored_human_pass,
        "false_fail_rate": false_fails / scored_human_pass if scored_human_pass else None,
    }
