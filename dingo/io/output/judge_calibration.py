"""Summarize paired human and judge labels from a frozen review panel."""

import json
from collections import Counter
from collections.abc import Iterable, Iterator

from dingo.io.output.eval_detail import QualityLabel

HUMAN_LABELS = ("pass", "fail")
JUDGE_LABELS = (*HUMAN_LABELS, "abstain", "error", "missing")

# Before these evaluators marked an execution_error, they saved their own failure as an
# issue. The metric is part of the key because other evaluators can choose any label.
LEGACY_EXECUTION_ERRORS = {
    ("LLMRAGAnswerRelevancy", "QUALITY_BAD.ANSWER_RELEVANCY_ERROR"),
    ("LLMRAGContextPrecision", "QUALITY_BAD.REQUEST_FAILED"),
}


def summarize_judge_calibration(lines: Iterable[str]) -> dict:
    """Read JSONL with one row per planned case and criterion."""
    return _summarize_panel(_read_rows(lines))


def summarize_dingo_results(lines: Iterable[str], human_field: str, case_id_field: str = "case_id") -> dict:
    """Read the ``all_results.jsonl`` that LocalExecutor writes with ``result_save.merge``.

    ``human_field`` and ``case_id_field`` name fields of the evaluated input records.
    """
    return _summarize_panel(_panel_from_dingo_results(lines, human_field, case_id_field))


def _read_rows(lines: Iterable[str]) -> Iterator[tuple[int, dict]]:
    for line_number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as error:
            raise ValueError(f"Line {line_number}: invalid JSON") from error
        if not isinstance(row, dict):
            raise ValueError(f"Line {line_number}: expected an object")
        yield line_number, row


def _panel_from_dingo_results(lines: Iterable[str], human_field: str, case_id_field: str) -> Iterator[tuple[int, dict]]:
    """Yield one panel row per record and criterion.

    The whole file is read first: a metric needs its field key in the criterion name
    if any record ran it on a second field, and a metric that a record lacks is only
    known from the other records.
    """
    records = []
    field_keys_by_metric = {}
    for line_number, row in _read_rows(lines):
        source, eval_details = _split_dingo_row(line_number, row)
        human = _input_field(line_number, source, human_field)
        if human not in HUMAN_LABELS:
            raise ValueError(f"Line {line_number}: field '{human_field}' must be \"pass\" or \"fail\"")
        case = _input_field(line_number, source, case_id_field)
        if isinstance(case, int) and not isinstance(case, bool):
            case = str(case)
        if not isinstance(case, str) or not case.strip():
            raise ValueError(f"Line {line_number}: field '{case_id_field}' must be a nonempty string or an integer")

        decisions = {}
        for field_key, metric, decision in _judge_decisions(line_number, eval_details):
            if (metric, field_key) in decisions:
                raise ValueError(f"Line {line_number}: metric '{metric}' has more than one result under eval_details['{field_key}']")
            decisions[metric, field_key] = decision
            field_keys_by_metric.setdefault(metric, set()).add(field_key)
        records.append((line_number, case, human, decisions))

    if records and not field_keys_by_metric:
        raise ValueError("No evaluation results found in eval_details")
    for line_number, case, human, decisions in records:
        for metric, field_keys in field_keys_by_metric.items():
            for field_key in sorted(field_keys):
                criterion = metric if len(field_keys) == 1 else f"{metric}[{field_key}]"
                judge = decisions.get((metric, field_key), "missing")
                yield line_number, {"case_id": case, "criterion": criterion, "human": human, "judge": judge}


def _split_dingo_row(line_number: int, row: dict) -> tuple[dict, dict]:
    """Return the input record and eval_details for either ``result_save.raw`` setting."""
    if "dingo_result" in row:  # raw: true
        source, result, path = row, row["dingo_result"], "dingo_result.eval_details"
    elif "eval_details" in row:  # raw: false
        source, result, path = row.get("raw_data"), row, "eval_details"
        if not isinstance(source, dict):
            raise ValueError(f"Line {line_number}: missing field 'raw_data'")
    else:
        raise ValueError(f"Line {line_number}: missing field 'dingo_result' or 'eval_details'; expected a row of all_results.jsonl")
    eval_details = result.get("eval_details") if isinstance(result, dict) else None
    if not isinstance(eval_details, dict):
        raise ValueError(f"Line {line_number}: missing field '{path}'")
    return source, eval_details


def _input_field(line_number: int, source: dict, name: str):
    if source.get(name) is None:
        raise ValueError(f"Line {line_number}: missing field '{name}' in the input record")
    return source[name]


def _judge_decisions(line_number: int, eval_details: dict) -> Iterator[tuple[str, str, str]]:
    for field_key, details in eval_details.items():
        where = f"eval_details['{field_key}']"
        if not isinstance(details, list) or not all(isinstance(detail, dict) for detail in details):
            raise ValueError(f"Line {line_number}: {where} must be a list of objects")
        for detail in details:
            metric = detail.get("metric")
            if not isinstance(metric, str) or not metric.strip():
                raise ValueError(f"Line {line_number}: missing field 'metric' in {where}")
            # Without `applicable` a failed judge call cannot be told from a pass.
            for name in ("status", "applicable"):
                if not isinstance(detail.get(name), bool):
                    raise ValueError(f"Line {line_number}: missing field '{name}' in {where} for metric '{metric}'")
            metric = metric.strip()
            yield field_key, metric, _judge_decision(metric, detail)


def _judge_decision(metric: str, detail: dict) -> str:
    """Map one saved EvalDetail to a judge label.

    ``status`` comes last: a failed evaluation is saved with ``status`` false by most
    evaluators and true by some, and neither value is a judgement.
    """
    labels = detail.get("label")
    if isinstance(labels, list) and any((metric, str(label)) in LEGACY_EXECUTION_ERRORS for label in labels):
        return "error"
    execution_failed = isinstance(labels, list) and any(
        str(label).startswith(QualityLabel.REVIEW_EXECUTION_ERROR_PREFIX) for label in labels
    )
    if not detail["applicable"]:
        kind = detail.get("not_applicable_kind")
        if kind == "execution_error" or (kind is None and execution_failed):
            return "error"
        return "abstain"  # declined, structural, or no reason recorded: no judgement was made
    if detail["status"]:
        return "fail"
    if execution_failed:
        return "error"  # nothing found, but part of the evaluation did not run
    if detail.get("verdict") == "warning":
        return "abstain"  # left for human review
    return "pass"


def _summarize_panel(rows: Iterable[tuple[int, dict]]) -> dict:
    counts_by_criterion = {}
    seen = set()
    disagreements = []
    for line_number, row in rows:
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
