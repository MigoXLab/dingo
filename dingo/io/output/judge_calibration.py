"""Summarize paired human and judge labels from a frozen review panel."""

import json
import math
from collections import Counter
from collections.abc import Iterable, Iterator

from dingo.io.output.eval_detail import QualityLabel

HUMAN_LABELS = ("pass", "fail")
JUDGE_LABELS = (*HUMAN_LABELS, "abstain", "error", "missing")
Z_95 = 1.959963984540054  # two-sided 95% point of the standard normal distribution

# Before these evaluators marked an execution_error, they saved their own failure as an
# issue. The metric is part of the key because other evaluators can choose any label.
LEGACY_EXECUTION_ERRORS = {
    ("LLMRAGAnswerRelevancy", "QUALITY_BAD.ANSWER_RELEVANCY_ERROR"),
    ("LLMRAGContextPrecision", "QUALITY_BAD.REQUEST_FAILED"),
    ("LLMFactCheckPublic", "QUALITY_BAD_FACTUALITY.FACTUALITY_CHECK_ERROR"),
    ("LLMTaskDifficulty", "QUALITY_BAD.TASK_DIFFICULTY_ERROR"),
    ("LLMInstructionClarity", "QUALITY_BAD.INSTRUCTION_CLARITY_ERROR"),
    ("LLMPerspective", "QUALITY_BAD.API_LOSS"),
    ("RuleHallucinationHHEM", "QUALITY_BAD_HALLUCINATION.MINICHECK_ERROR"),
    ("AgentFactCheck", "QUALITY_BAD_AGENT_ERROR"),
    ("AgentFactCheck", "QUALITY_BAD_DEPENDENCY_MISSING"),
    ("AgentFactCheck", "QUALITY_BAD_LANGCHAIN_NOT_INSTALLED"),
    ("AgentHallucination", "QUALITY_BAD_AGENT_ERROR"),
    ("AgentHallucination", "QUALITY_BAD_DELEGATION_ERROR"),
    ("ArticleFactChecker", "QUALITY_BAD_AGENT_ERROR"),
    ("ArticleFactChecker", "QUALITY_BAD_AGENT_OVERALL_TIMEOUT"),
}


def summarize_judge_calibration(lines: Iterable[str], baseline: Iterable[str] | None = None) -> dict:
    """Read JSONL with one row per planned case and criterion.

    ``baseline`` holds the decisions of an older judge on the same cases, to compare with.
    """
    return _report(_read_panel(lines), None if baseline is None else _read_panel(baseline))


def summarize_dingo_results(
    lines: Iterable[str], human_field: str, case_id_field: str = "case_id", baseline: Iterable[str] | None = None,
) -> dict:
    """Read the ``all_results.jsonl`` that LocalExecutor writes with ``result_save.merge``.

    ``human_field`` and ``case_id_field`` name fields of the evaluated input records.
    ``baseline`` is the same kind of file from an older judge, to compare with.
    """
    report = _report(
        _panel_from_dingo_results(lines, human_field, case_id_field),
        None if baseline is None else _panel_from_dingo_results(baseline, human_field, case_id_field),
    )
    names = _criterion_names(report["criteria"])

    def rename(part: dict, rows: str) -> dict:
        return {
            "criteria": dict(sorted((names[criterion], summary) for criterion, summary in part["criteria"].items())),
            rows: [{**row, "criterion": names[row["criterion"]]} for row in part[rows]],
        }

    renamed = rename(report, "disagreements")
    if baseline is not None:
        renamed["comparison"] = rename(report["comparison"], "changes")
    return renamed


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


def _read_panel(lines: Iterable[str]) -> Iterator[tuple[int, dict]]:
    for line_number, row in _read_rows(lines):
        case, criterion = row.get("case_id"), row.get("criterion")
        if not isinstance(case, str) or not case.strip() or not isinstance(criterion, str) or not criterion.strip():
            raise ValueError(f"Line {line_number}: case_id and criterion must be nonempty strings")
        yield line_number, {**row, "case_id": case.strip(), "criterion": criterion.strip()}


def _panel_from_dingo_results(lines: Iterable[str], human_field: str, case_id_field: str) -> Iterator[tuple[int, dict]]:
    """Yield one panel row per record and criterion, which is a ``(metric, field_key)`` pair.

    The whole file is read first: a metric that a record lacks is only known from the
    other records.
    """
    records = []
    criteria = {}  # a dict keeps the order in which the file names them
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
            criteria.setdefault(metric, set()).add(field_key)
        records.append((line_number, case.strip(), human, decisions))

    if records and not criteria:
        raise ValueError("No evaluation results found in eval_details")
    for line_number, case, human, decisions in records:
        for metric, field_keys in criteria.items():
            for field_key in sorted(field_keys):
                criterion = (metric, field_key)
                yield line_number, {"case_id": case, "criterion": criterion, "human": human, "judge": decisions.get(criterion, "missing")}


def _criterion_names(criteria: Iterable[tuple[str, str]]) -> dict[tuple[str, str], str]:
    """Give every ``(metric, field_key)`` pair its own name in the report.

    The name is the metric, or ``metric[field_key]`` if the metric ran on several fields.
    Pairs that would share a name are all written as the JSON array of the pair, which no
    other pair can produce. A metric can be named like such an array, so this repeats
    until all names differ. Only the set of pairs matters, not the order of the rows.
    """
    criteria = set(criteria)
    fields_per_metric = Counter(metric for metric, _ in criteria)
    names = {
        (metric, field_key): metric if fields_per_metric[metric] == 1 else f"{metric}[{field_key}]"
        for metric, field_key in criteria
    }
    written_in_full = set()
    while True:
        uses = Counter(names.values())
        colliding = {pair for pair, name in names.items() if uses[name] > 1} - written_in_full
        if not colliding:
            return names
        names.update((pair, json.dumps(pair, ensure_ascii=False)) for pair in colliding)
        written_in_full |= colliding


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


def _report(rows: Iterable[tuple[int, dict]], baseline: Iterable[tuple[int, dict]] | None) -> dict:
    if baseline is None:
        return _summarize_panel(rows)
    rows = list(rows)
    report = _summarize_panel(rows)
    try:
        baseline = list(baseline)
        _summarize_panel(baseline)  # the same checks as for the new judge
    except ValueError as error:
        raise ValueError(f"Baseline: {error}") from error
    return {**report, "comparison": _compare(baseline, rows)}


def _summarize_panel(rows: Iterable[tuple[int, dict]]) -> dict:
    """Count by criterion, which can be any hashable value."""
    counts_by_criterion = {}
    seen = set()
    disagreements = []
    for line_number, row in rows:
        case, criterion = row["case_id"], row["criterion"]
        human, judge = row.get("human"), row.get("judge")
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
        "coverage_rate_ci95": _wilson_interval(scored, planned),
        "abstained": counts["pass", "abstain"] + counts["fail", "abstain"],
        "errors": counts["pass", "error"] + counts["fail", "error"],
        "missing": counts["pass", "missing"] + counts["fail", "missing"],
        "agreed": agreed,
        "agreement_rate": agreed / scored if scored else None,
        "agreement_rate_ci95": _wilson_interval(agreed, scored),
        "false_passes": false_passes,
        "scored_human_fail": scored_human_fail,
        "false_pass_rate": false_passes / scored_human_fail if scored_human_fail else None,
        "false_pass_rate_ci95": _wilson_interval(false_passes, scored_human_fail),
        "false_fails": false_fails,
        "scored_human_pass": scored_human_pass,
        "false_fail_rate": false_fails / scored_human_pass if scored_human_pass else None,
        "false_fail_rate_ci95": _wilson_interval(false_fails, scored_human_pass),
    }


def _wilson_interval(count: int, total: int) -> list[float] | None:
    """Return the 95% Wilson score interval for ``count`` out of ``total``, or None without cases."""
    if not total:
        return None
    # The upper bound is the lower bound of the opposite outcome. This keeps 0 and 1 exact.
    return [_wilson_lower(count, total), 1 - _wilson_lower(total - count, total)]


def _wilson_lower(count: int, total: int) -> float:
    margin = Z_95 * math.sqrt(count * (total - count) / total + Z_95 ** 2 / 4)
    return (count + Z_95 ** 2 / 2 - margin) / (total + Z_95 ** 2)


def _compare(old_rows: list[tuple[int, dict]], new_rows: list[tuple[int, dict]]) -> dict:
    """Compare two judges on the same cases, criteria and human labels. Any difference in those is refused."""
    old_by_key = {(row["criterion"], row["case_id"]): row for _, row in old_rows}
    new_keys = {(row["criterion"], row["case_id"]) for _, row in new_rows}
    counts_by_criterion = {}
    changes = []
    for line_number, row in new_rows:
        case, criterion, human, new = row["case_id"], row["criterion"], row["human"], row.get("judge")
        baseline = old_by_key.get((criterion, case))
        if baseline is None:
            raise ValueError(f"Line {line_number}: {_describe(row)} is not in the baseline")
        if baseline["human"] != human:
            raise ValueError(f"Line {line_number}: {_describe(row)} has the human label '{human}', but '{baseline['human']}' in the baseline")
        old = baseline.get("judge")
        # True if the judge agrees with the human label, None if it made no judgement
        old_right, new_right = (judge == human if judge in HUMAN_LABELS else None for judge in (old, new))
        counts_by_criterion.setdefault(criterion, Counter())[human, old_right, new_right] += 1
        if {old_right, new_right} == {True, False}:
            change = "fixed" if new_right else "broken"
            changes.append({"case_id": case, "criterion": criterion, "human": human, "old": old, "new": new, "change": change})
    for line_number, row in old_rows:
        if (row["criterion"], row["case_id"]) not in new_keys:
            raise ValueError(f"Baseline: Line {line_number}: {_describe(row)} is not in the new results")
    return {
        "criteria": {name: _comparison(counts) for name, counts in sorted(counts_by_criterion.items())},
        "changes": changes,
    }


def _describe(row: dict) -> str:
    criterion = row["criterion"]
    if not isinstance(criterion, str):
        criterion = "{}[{}]".format(*criterion)
    return f"case '{row['case_id']}', criterion '{criterion}'"


def _comparison(counts: Counter) -> dict:
    def total(old_right: bool | None, new_right: bool | None) -> int:
        return sum(counts[human, old_right, new_right] for human in HUMAN_LABELS)

    both_right, both_wrong = total(True, True), total(False, False)
    fixed, broken = total(False, True), total(True, False)
    p_value = _mcnemar_p_value(fixed, broken)
    if p_value >= 0.05:
        result = "no difference shown"
    else:
        result = f"new judge agrees {'more' if fixed > broken else 'less'} often on the cases both scored"
    return {
        "planned": sum(counts.values()),
        "scored_by_both": both_right + both_wrong + fixed + broken,
        "scored_by_old_only": total(True, None) + total(False, None),
        "scored_by_new_only": total(None, True) + total(None, False),
        "scored_by_neither": total(None, None),
        # The rest counts only cases that both judges scored.
        "old_agreed": both_right + broken,
        "new_agreed": both_right + fixed,
        "fixed": fixed,
        "fixed_false_passes": counts["fail", False, True],
        "fixed_false_fails": counts["pass", False, True],
        "broken": broken,
        "added_false_passes": counts["fail", True, False],
        "added_false_fails": counts["pass", True, False],
        "p_value": p_value,
        "result": result,
    }


def _mcnemar_p_value(fixed: int, broken: int) -> float:
    """Return the two-sided exact McNemar p value.

    This is the chance of a split at least this uneven if every changed case were as
    likely to be fixed as broken.
    """
    changed = fixed + broken
    ways = tail = 1
    for index in range(min(fixed, broken)):
        ways = ways * (changed - index) // (index + 1)
        tail += ways
    # Whole numbers up to this single division, so many cases neither overflow nor round.
    return min(1.0, 2 * tail / 2 ** changed)
