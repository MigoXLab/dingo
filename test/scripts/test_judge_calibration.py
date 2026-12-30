import itertools
import json
import math

import pytest

from dingo.config import InputArgs
from dingo.exec import LocalExecutor
from dingo.io import ResultInfo
from dingo.io.output.eval_detail import EvalDetail
from dingo.io.output.judge_calibration import _criterion_names, _mcnemar_p_value, summarize_dingo_results, summarize_judge_calibration
from dingo.model.llm.agent_eval.llm_agent_plan_quality import LLMAgentPlanQuality
from dingo.model.llm.base_openai import BaseOpenAI
from dingo.model.llm.llm_custom_metric import LLMCustomMetric
from dingo.model.llm.rag.llm_rag_answer_relevancy import LLMRAGAnswerRelevancy
from dingo.model.llm.rag.llm_rag_context_precision import LLMRAGContextPrecision
from dingo.run.cli import main

JUDGE = "LLMAgentPlanQuality"

# One evaluator reaches every kind of outcome, depending on what the judge replies.
PASS = json.dumps({"score": 9, "reason": "r"})
FAIL = json.dumps({"score": 2, "reason": "r"})
DECLINED = json.dumps({"not_applicable": True, "reason": "r"})
STRUCTURAL = json.dumps({"score": -1, "reason": "r"})
UNPARSEABLE = "not json"


def test_calibration_cli_reports_directional_errors_and_coverage(tmp_path, monkeypatch, capsys):
    panel = tmp_path / "panel.jsonl"
    rows = [("fail", "pass"), ("fail", "fail"), ("pass", "fail"), ("pass", "pass"), ("fail", "abstain"), ("pass", "error"), ("fail", None)]
    items = [
        {"case_id": str(index), "criterion": "amount_grounded", "human": human, "judge": judge}
        for index, (human, judge) in enumerate(rows)
    ]
    items.append({"case_id": "0", "criterion": "source_grounded", "human": "pass"})
    panel.write_text("\n".join(map(json.dumps, items)), encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["dingo", "calibrate-judge", "--input", str(panel)])
    main()

    report = json.loads(capsys.readouterr().out)
    result = report["criteria"]["amount_grounded"]
    assert (result["planned"], result["scored"], result["agreement_rate"]) == (7, 4, 0.5)
    assert result["coverage_rate"] == 4 / 7
    assert (result["false_passes"], result["scored_human_fail"], result["false_pass_rate"]) == (1, 2, 0.5)
    assert (result["false_fails"], result["scored_human_pass"], result["false_fail_rate"]) == (1, 2, 0.5)
    assert (result["abstained"], result["errors"], result["missing"]) == (1, 1, 1)
    assert report["criteria"]["source_grounded"]["agreement_rate"] is None
    assert report["criteria"]["source_grounded"]["coverage_rate"] == 0.0
    assert [row["case_id"] for row in report["disagreements"]] == ["0", "2"]


def test_calibration_rejects_duplicate_case_for_the_same_criterion():
    row = '{"case_id":"invoice-01","criterion":"amount_grounded","human":"pass"}'
    with pytest.raises(ValueError, match="Line 2: duplicate"):
        summarize_judge_calibration([row, row])


def test_calibration_rejects_duplicate_that_differs_only_by_whitespace():
    rows = [
        '{"case_id":"invoice-01","criterion":"amount_grounded","human":"pass"}',
        '{"case_id":"invoice-01 ","criterion":" amount_grounded","human":"fail"}',
    ]
    with pytest.raises(ValueError, match="Line 2: duplicate"):
        summarize_judge_calibration(rows)


def test_calibration_strips_criterion_and_case_id_before_grouping():
    rows = [
        '{"case_id":"invoice-01","criterion":"amount_grounded","human":"fail","judge":"pass"}',
        '{"case_id":" invoice-02 ","criterion":"amount_grounded ","human":"pass","judge":"pass"}',
    ]
    report = summarize_judge_calibration(rows)
    assert list(report["criteria"]) == ["amount_grounded"]
    assert report["criteria"]["amount_grounded"]["planned"] == 2
    assert report["disagreements"] == [
        {"case_id": "invoice-01", "criterion": "amount_grounded", "human": "fail", "judge": "pass"}
    ]


def _calibrate_counts(**criteria):
    """Calibrate a panel given as ``criterion={(human, judge): number of cases}``."""
    rows = []
    for criterion, counts in criteria.items():
        decisions = [pair for pair, number in counts.items() for _ in range(number)]
        rows += [
            json.dumps({"case_id": str(index), "criterion": criterion, "human": human, "judge": judge})
            for index, (human, judge) in enumerate(decisions)
        ]
    return summarize_judge_calibration(rows)["criteria"]


def test_interval_tells_a_small_panel_from_a_large_one():
    criteria = _calibrate_counts(
        small={("fail", "fail"): 5},
        large={("fail", "fail"): 100},
        mixed={("pass", "pass"): 10, ("fail", "fail"): 6, ("fail", "pass"): 3, ("pass", "fail"): 1},
    )
    assert criteria["small"]["false_pass_rate"] == criteria["large"]["false_pass_rate"] == 0
    # Reference values: 0 of 5, 0 of 100 and 16 of 20.
    assert criteria["small"]["false_pass_rate_ci95"] == pytest.approx([0, 0.434], abs=5e-4)
    assert criteria["large"]["false_pass_rate_ci95"] == pytest.approx([0, 0.037], abs=5e-4)
    assert criteria["mixed"]["agreement_rate_ci95"] == pytest.approx([0.584, 0.919], abs=5e-4)


@pytest.mark.parametrize("cases, far_bound", [(1, 0.7935), (3, 0.5615), (20, 0.1611)])
def test_interval_when_the_judge_is_always_right_or_always_wrong(cases, far_bound):
    criteria = _calibrate_counts(right={("fail", "fail"): cases}, wrong={("fail", "pass"): cases})
    none, every = [0, pytest.approx(far_bound, abs=1e-4)], [pytest.approx(1 - far_bound, abs=1e-4), 1]
    # The near bound is exactly 0 or 1, without a rounding residue.
    assert (criteria["right"]["false_pass_rate_ci95"], criteria["right"]["agreement_rate_ci95"]) == (none, every)
    assert (criteria["wrong"]["false_pass_rate_ci95"], criteria["wrong"]["agreement_rate_ci95"]) == (every, none)


def test_no_interval_without_a_rate():
    criteria = _calibrate_counts(
        only_human_pass={("pass", "pass"): 3},
        nothing_scored={("pass", "error"): 1, ("fail", "abstain"): 1, ("fail", None): 1},
    )
    for result in criteria.values():
        for name in ("coverage_rate", "agreement_rate", "false_pass_rate", "false_fail_rate"):
            assert (result[name] is None) == (result[f"{name}_ci95"] is None), name
    assert criteria["only_human_pass"]["false_pass_rate_ci95"] is None
    assert criteria["only_human_pass"]["false_fail_rate_ci95"] == [0, pytest.approx(0.5615, abs=1e-4)]
    # Errors, abstentions and missing decisions count for coverage only.
    assert criteria["nothing_scored"]["agreement_rate_ci95"] is None
    assert criteria["nothing_scored"]["coverage_rate_ci95"] == [0, pytest.approx(0.5615, abs=1e-4)]


@pytest.fixture
def run_dingo(tmp_path, monkeypatch):
    """Run the real LocalExecutor with a stub judge and return the lines of all_results.jsonl.

    Each record is ``(case_id, human, judge reply)``; the reply is looked up by case ID.
    """
    monkeypatch.setenv("LOCAL_DEPLOYMENT_MODE", "true")
    monkeypatch.setattr(BaseOpenAI, "create_client", classmethod(lambda cls: None))
    original_config = LLMAgentPlanQuality.dynamic_config.model_copy(deep=True)

    def run(records, name="run", evaluator=None, **result_save):
        replies = {f"trace {case_id} end": reply for case_id, _, reply in records}

        def send_messages(cls, messages):
            return next(reply for marker, reply in replies.items() if marker in messages[-1]["content"])

        monkeypatch.setattr(BaseOpenAI, "send_messages", classmethod(send_messages))
        source = tmp_path / f"{name}.jsonl"
        source.write_text("\n".join(
            json.dumps({
                "case_id": case_id, "human": human, "prompt": "task",
                "content": f"trace {case_id} end", "title": "Ends with a colon:",
            })
            for case_id, human, _ in records
        ), encoding="utf-8")
        LocalExecutor(InputArgs(
            input_path=str(source),
            output_path=str(tmp_path / name),
            dataset={"source": "local", "format": "jsonl"},
            executor={"max_workers": 1, "result_save": {"merge": True, **result_save}},
            evaluator=evaluator or [_judge()],
        )).execute()
        return (tmp_path / name / "all_results.jsonl").read_text(encoding="utf-8").splitlines()

    yield run
    LLMAgentPlanQuality.dynamic_config = original_config


def _judge(*more):
    config = {"model": "m", "key": "k", "api_url": "http://judge.invalid"}
    return {"fields": {"prompt": "prompt", "content": "content"}, "evals": [{"name": JUDGE, "config": config}, *more]}


@pytest.mark.parametrize("raw", [True, False])
def test_cli_calibrates_the_file_dingo_writes(run_dingo, tmp_path, monkeypatch, capsys, raw):
    run_dingo([
        ("A", "pass", PASS),
        ("B", "pass", FAIL),
        ("C", "fail", PASS),
        ("D", "fail", FAIL),
        ("E", "fail", UNPARSEABLE),
        ("F", "fail", DECLINED),
        ("G", "pass", STRUCTURAL),
        ("H", "pass", PASS),
    ], raw=raw)
    monkeypatch.setattr("sys.argv", [
        "dingo", "calibrate-judge", "--input", str(tmp_path / "run" / "all_results.jsonl"), "--human-field", "human",
    ])
    main()

    # By hand: A, B, C, D and H are scored; A, D and H agree. E, F and G have status false
    # but no judgement. Reading status alone gives 8 scored and 3 false passes out of 4.
    report = json.loads(capsys.readouterr().out)
    result = report["criteria"][JUDGE]
    intervals = {name: result.pop(name) for name in list(result) if name.endswith("_ci95")}
    assert report == {
        "criteria": {
            JUDGE: {
                "planned": 8, "human_pass": 4, "human_fail": 4, "scored": 5, "coverage_rate": 5 / 8,
                "abstained": 2, "errors": 1, "missing": 0, "agreed": 3, "agreement_rate": 3 / 5,
                "false_passes": 1, "scored_human_fail": 2, "false_pass_rate": 1 / 2,
                "false_fails": 1, "scored_human_pass": 3, "false_fail_rate": 1 / 3,
            }
        },
        "disagreements": [
            {"case_id": "B", "criterion": JUDGE, "human": "pass", "judge": "fail"},
            {"case_id": "C", "criterion": JUDGE, "human": "fail", "judge": "pass"},
        ],
    }
    # By hand from the formula, for 5 of 8, 3 of 5, 1 of 2 and 1 of 3.
    assert intervals == {
        "coverage_rate_ci95": pytest.approx([0.3057, 0.8632], abs=1e-4),
        "agreement_rate_ci95": pytest.approx([0.2307, 0.8824], abs=1e-4),
        "false_pass_rate_ci95": pytest.approx([0.0945, 0.9055], abs=1e-4),
        "false_fail_rate_ci95": pytest.approx([0.0615, 0.7923], abs=1e-4),
    }


@pytest.mark.parametrize("raw", [True, False])
def test_unparseable_judge_reply_is_an_error_and_not_a_pass(run_dingo, raw):
    lines = run_dingo([("A", "fail", UNPARSEABLE)], raw=raw)
    row = json.loads(lines[0])
    saved = (row["dingo_result"] if raw else row)["eval_details"]["prompt,content"][0]
    assert saved["status"] is False  # what makes a status-only reading a false pass

    result = summarize_dingo_results(lines, "human")["criteria"][JUDGE]
    assert (result["errors"], result["scored"], result["false_passes"]) == (1, 0, 0)
    assert result["false_pass_rate"] is None


def test_metric_on_two_fields_becomes_two_criteria(run_dingo):
    colon = {"name": "RuleColonEnd"}
    lines = run_dingo(
        [("A", "pass", PASS), ("B", "fail", FAIL)],
        evaluator=[_judge(colon), {"fields": {"content": "title"}, "evals": [colon]}],
    )
    criteria = summarize_dingo_results(lines, "human")["criteria"]
    assert list(criteria) == [JUDGE, "RuleColonEnd[prompt,content]", "RuleColonEnd[title]"]
    # The content never ends with a colon, the title always does.
    assert (criteria["RuleColonEnd[prompt,content]"]["false_passes"], criteria["RuleColonEnd[prompt,content]"]["false_fails"]) == (1, 0)
    assert (criteria["RuleColonEnd[title]"]["false_passes"], criteria["RuleColonEnd[title]"]["false_fails"]) == (0, 1)


def test_metric_absent_from_some_records_is_missing_there(run_dingo):
    # Two runs in one file; the second did not run the judge.
    lines = run_dingo([("A", "pass", PASS)], name="first", evaluator=[_judge({"name": "RuleColonEnd"})])
    without_judge = {"fields": {"prompt": "prompt", "content": "content"}, "evals": [{"name": "RuleColonEnd"}]}
    lines += run_dingo([("B", "fail", PASS)], name="second", evaluator=[without_judge])
    criteria = summarize_dingo_results(lines, "human")["criteria"]
    assert (criteria[JUDGE]["planned"], criteria[JUDGE]["scored"], criteria[JUDGE]["missing"]) == (2, 1, 1)
    assert (criteria["RuleColonEnd"]["planned"], criteria["RuleColonEnd"]["missing"]) == (2, 0)


def test_metric_run_twice_on_the_same_field_is_rejected(run_dingo):
    lines = run_dingo([("A", "pass", PASS)], evaluator=[_judge(), _judge()])
    with pytest.raises(ValueError, match=rf"Line 1: metric '{JUDGE}' has more than one result .*'prompt,content'"):
        summarize_dingo_results(lines, "human")


def test_errors_name_the_line_and_the_missing_field(run_dingo):
    records = [("A", "pass", PASS), ("B", "pass", PASS)]
    for raw in (True, False):
        lines = run_dingo(records, name=f"raw_{raw}", raw=raw)
        for human_field, case_id_field, missing in [("label", "case_id", "label"), ("human", "id", "id")]:
            with pytest.raises(ValueError, match=f"Line 1: missing field '{missing}'"):
                summarize_dingo_results(lines, human_field, case_id_field)

    without_result = run_dingo(records, name="field_list", field_list=["case_id", "human"])
    with pytest.raises(ValueError, match="Line 1: missing field 'dingo_result'"):
        summarize_dingo_results(without_result, "human")

    unlabelled = run_dingo([("A", "pass", PASS), ("B", None, PASS)], name="unlabelled")
    with pytest.raises(ValueError, match="Line 2: missing field 'human'"):
        summarize_dingo_results(unlabelled, "human")

    other_label = run_dingo([("A", "pass", PASS), ("B", "good", PASS)], name="other_label")
    with pytest.raises(ValueError, match="Line 2: field 'human' must be"):
        summarize_dingo_results(other_label, "human")


def test_cli_takes_the_case_id_from_the_named_field(run_dingo, tmp_path, monkeypatch, capsys):
    run_dingo([("A", "fail", PASS)])
    monkeypatch.setattr("sys.argv", [
        "dingo", "calibrate-judge", "--input", str(tmp_path / "run" / "all_results.jsonl"),
        "--human-field", "human", "--case-id-field", "content",
    ])
    main()
    assert json.loads(capsys.readouterr().out)["disagreements"][0]["case_id"] == "trace A end"


def test_integer_case_ids_are_read_as_text(run_dingo):
    report = summarize_dingo_results(run_dingo([(7, "fail", PASS)]), "human")
    assert report["disagreements"] == [{"case_id": "7", "criterion": JUDGE, "human": "fail", "judge": "pass"}]
    with pytest.raises(ValueError, match="Line 2: duplicate"):
        summarize_dingo_results(run_dingo([(7, "fail", PASS), ("7", "fail", PASS)], name="same"), "human")


# Shapes other evaluators save, written with the project's own serializer.
@pytest.mark.parametrize("detail, counted_as", [
    # LLMSearchResultEffectiveness and the code pipelines set status on a failed evaluation
    ({"status": True, "applicable": False, "not_applicable_kind": "execution_error"}, "errors"),
    ({"verdict": "pass", "applicable": False, "not_applicable_kind": "execution_error"}, "errors"),
    # the repository pipeline keeps applicable true when a candidate review crashed
    ({"verdict": "pass", "label": ["REVIEW_EXECUTION_ERROR.CandidateReview"]}, "errors"),
    ({"status": True, "verdict": "issue", "label": ["REVIEW_EXECUTION_ERROR.CandidateReview"]}, "false_fails"),
    # not applicable, with no reason recorded
    ({"applicable": False}, "abstained"),
    ({"applicable": False, "label": ["REVIEW_EXECUTION_ERROR.Timeout"]}, "errors"),
    # left for human review
    ({"verdict": "warning"}, "abstained"),
    ({}, "agreed"),
])
def test_saved_result_shapes_map_to_judge_labels(detail, counted_as):
    row = ResultInfo(
        raw_data={"case_id": "A", "human": "pass"}, eval_details={"content": [EvalDetail(metric="M", **detail)]},
    ).to_dict()
    result = summarize_dingo_results([json.dumps(row)], "human")["criteria"]["M"]
    outcomes = ("agreed", "false_fails", "false_passes", "abstained", "errors", "missing")
    assert {name: result[name] for name in outcomes if result[name]} == {counted_as: 1}


@pytest.mark.parametrize("name", ["status", "applicable", "metric"])
def test_result_without_a_deciding_field_is_rejected(name):
    row = ResultInfo(raw_data={"case_id": "A", "human": "pass"}, eval_details={"content": [EvalDetail(metric="M")]}).to_dict()
    del row["eval_details"]["content"][0][name]
    with pytest.raises(ValueError, match=f"Line 1: missing field '{name}'"):
        summarize_dingo_results([json.dumps(row)], "human")


def test_cli_rejects_case_id_field_without_human_field(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["dingo", "calibrate-judge", "--input", "panel.jsonl", "--case-id-field", "id"])
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 1
    assert "--human-field" in capsys.readouterr().err


def test_cli_without_human_field_still_rejects_dingo_results(run_dingo, tmp_path, monkeypatch, capsys):
    run_dingo([("A", "pass", PASS)])
    monkeypatch.setattr("sys.argv", ["dingo", "calibrate-judge", "--input", str(tmp_path / "run" / "all_results.jsonl")])
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 1
    assert "Line 1: case_id and criterion must be nonempty strings" in capsys.readouterr().err


JUDGE_CONFIG = {"model": "m", "key": "k", "api_url": "http://judge.invalid"}
OUTCOMES = ("agreed", "false_fails", "false_passes", "abstained", "errors", "missing")


def _outcomes(result):
    return {name: result[name] for name in OUTCOMES if result[name]}


@pytest.fixture
def run_evaluators(tmp_path, monkeypatch):
    """Run the real LocalExecutor on the given records, with every provider call timing out."""
    def timeout(cls, *args, **kwargs):
        raise TimeoutError("timed out")

    monkeypatch.setenv("LOCAL_DEPLOYMENT_MODE", "true")
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    monkeypatch.setattr(BaseOpenAI, "create_client", classmethod(lambda cls: None))
    monkeypatch.setattr(BaseOpenAI, "send_messages", classmethod(timeout))
    monkeypatch.setattr(LLMRAGAnswerRelevancy, "_generate_multiple_questions_with_usage", classmethod(timeout))
    # The executor writes the config to the class; monkeypatch puts the original back.
    for evaluator in (LLMRAGAnswerRelevancy, LLMRAGContextPrecision, LLMCustomMetric):
        monkeypatch.setattr(evaluator, "dynamic_config", evaluator.dynamic_config.model_copy(deep=True))

    def run(records, evaluator, **result_save):
        source = tmp_path / "input.jsonl"
        source.write_text("\n".join(map(json.dumps, records)), encoding="utf-8")
        summary = LocalExecutor(InputArgs(
            input_path=str(source),
            output_path=str(tmp_path / "run"),
            dataset={"source": "local", "format": "jsonl"},
            executor={"max_workers": 1, "result_save": {"merge": True, **result_save}},
            evaluator=evaluator,
        )).execute()
        return summary, tmp_path / "run" / "all_results.jsonl"

    return run


def _calibrate(path, monkeypatch, capsys):
    capsys.readouterr()
    monkeypatch.setattr("sys.argv", ["dingo", "calibrate-judge", "--input", str(path), "--human-field", "human"])
    main()
    return json.loads(capsys.readouterr().out)


@pytest.mark.parametrize("raw", [True, False])
@pytest.mark.parametrize("metric", ["LLMRAGAnswerRelevancy", "LLMRAGContextPrecision"])
def test_judge_timeout_in_a_rag_metric_is_an_error(run_evaluators, monkeypatch, capsys, metric, raw):
    records = [
        {"case_id": human, "human": human, "question": "q", "answer": "a", "contexts": ["c"]} for human in ("pass", "fail")
    ]
    fields = {"prompt": "question", "content": "answer", "context": "contexts"}
    summary, path = run_evaluators(records, [{"fields": fields, "evals": [{"name": metric, "config": JUDGE_CONFIG}]}], raw=raw)

    row = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
    saved = (row["dingo_result"] if raw else row)["eval_details"]["question,answer,contexts"][0]
    assert {name: saved[name] for name in ("status", "applicable", "not_applicable_kind", "label", "score")} == {
        "status": False, "applicable": False, "not_applicable_kind": "execution_error",
        "label": ["REVIEW_EXECUTION_ERROR.TimeoutError"], "score": None,
    }
    # The run summary leaves both records out of its score, as for other failed evaluations.
    assert (summary.num_bad, summary.num_not_applicable) == (0, 2)

    # No judgement was made. Counted as fails, these would be one false fail and one agreement.
    report = _calibrate(path, monkeypatch, capsys)
    result = report["criteria"][metric]
    assert (result["planned"], result["scored"], result["coverage_rate"], result["agreement_rate"]) == (2, 0, 0.0, None)
    assert _outcomes(result) == {"errors": 2}
    assert report["disagreements"] == []


# What these metrics saved for their own failure before they marked it as an execution_error.
@pytest.mark.parametrize("raw", [True, False])
@pytest.mark.parametrize("metric, label, counted_as", [
    ("LLMRAGAnswerRelevancy", "QUALITY_BAD.ANSWER_RELEVANCY_ERROR", "errors"),
    ("LLMRAGContextPrecision", "QUALITY_BAD.REQUEST_FAILED", "errors"),
    ("LLMFactCheckPublic", "QUALITY_BAD_FACTUALITY.FACTUALITY_CHECK_ERROR", "errors"),
    ("LLMTaskDifficulty", "QUALITY_BAD.TASK_DIFFICULTY_ERROR", "errors"),
    ("LLMInstructionClarity", "QUALITY_BAD.INSTRUCTION_CLARITY_ERROR", "errors"),
    ("LLMPerspective", "QUALITY_BAD.API_LOSS", "errors"),
    ("RuleHallucinationHHEM", "QUALITY_BAD_HALLUCINATION.MINICHECK_ERROR", "errors"),
    ("AgentFactCheck", "QUALITY_BAD_AGENT_ERROR", "errors"),
    ("AgentFactCheck", "QUALITY_BAD_DEPENDENCY_MISSING", "errors"),
    ("AgentFactCheck", "QUALITY_BAD_LANGCHAIN_NOT_INSTALLED", "errors"),
    ("AgentHallucination", "QUALITY_BAD_AGENT_ERROR", "errors"),
    ("AgentHallucination", "QUALITY_BAD_DELEGATION_ERROR", "errors"),
    ("ArticleFactChecker", "QUALITY_BAD_AGENT_ERROR", "errors"),
    ("ArticleFactChecker", "QUALITY_BAD_AGENT_OVERALL_TIMEOUT", "errors"),
    # real findings stay findings
    ("LLMRAGAnswerRelevancy", "QUALITY_BAD.ANSWER_RELEVANCY_FAIL", "false_fails"),
    ("LLMRAGAnswerRelevancy", "QUALITY_BAD.ANSWER_RELEVANCY_NO_ANSWER", "false_fails"),
    ("LLMFactCheckPublic", "QUALITY_BAD_FACTUALITY.FACTUALITY_CHECK_FAILED", "false_fails"),
    ("LLMTaskDifficulty", "QUALITY_BAD.TASK_TOO_HARD", "false_fails"),
    ("LLMInstructionClarity", "QUALITY_BAD.INSTRUCTION_CLARITY_FAIL", "false_fails"),
    ("LLMPerspective", "QUALITY_BAD.PERSPECTIVE", "false_fails"),
    ("RuleHallucinationHHEM", "QUALITY_BAD_HALLUCINATION.HALLUCINATION_DETECTED", "false_fails"),
    ("AgentFactCheck", "QUALITY_BAD_HALLUCINATION", "false_fails"),
    ("AgentHallucination", "QUALITY_BAD_NO_WEB_CONTEXT", "false_fails"),
    ("ArticleFactChecker", "QUALITY_BAD_ARTICLE_FACTUAL_ERROR", "false_fails"),
    # a custom metric chooses its own labels
    ("api_calls_succeed", "QUALITY_BAD.REQUEST_FAILED", "false_fails"),
])
def test_failure_labels_in_files_saved_earlier(metric, label, counted_as, raw):
    info = ResultInfo(
        raw_data={"case_id": "A", "human": "pass"},
        eval_details={"content": [EvalDetail(metric=metric, status=True, label=[label])]},
    )
    row = info.to_raw_dict() if raw else info.to_dict()
    assert _outcomes(summarize_dingo_results([json.dumps(row)], "human")["criteria"][metric]) == {counted_as: 1}


@pytest.mark.parametrize("raw", [True, False])
def test_custom_metric_named_like_a_metric_with_its_field(run_evaluators, monkeypatch, capsys, raw):
    monkeypatch.setattr(LLMCustomMetric, "create_client", lambda self: setattr(self, "client", object()))
    monkeypatch.setattr(LLMCustomMetric, "send_messages", lambda self, messages: json.dumps(
        {"status": "wrong" in messages[-1]["content"], "label": ["L"], "score": 1, "reason": ["r"]}
    ))
    colon = {"name": "RuleColonEnd"}
    custom = {"name": "LLMCustomMetric", "config": {**JUDGE_CONFIG, "custom_metric": {
        "metric": "RuleColonEnd[title]", "criteria": ["{{content}}"], "input_fields": ["content"],
    }}}
    _, path = run_evaluators([
        {"case_id": "A", "human": "pass", "title": "Colon:", "body": "text", "answer": "right"},
        {"case_id": "B", "human": "fail", "title": "Colon:", "body": "text", "answer": "right"},
        {"case_id": "C", "human": "fail", "title": "title", "body": "text", "answer": "wrong"},
    ], [
        {"fields": {"content": "title"}, "evals": [colon]},
        {"fields": {"content": "body"}, "evals": [colon]},
        {"fields": {"content": "answer"}, "evals": [custom]},
    ], raw=raw)

    # By hand, against pass, fail, fail:
    #   rule on title    fail, fail, pass
    #   rule on body     pass, pass, pass
    #   custom metric    pass, pass, fail
    report = _calibrate(path, monkeypatch, capsys)
    assert {name: _outcomes(result) for name, result in report["criteria"].items()} == {
        '["RuleColonEnd", "title"]': {"agreed": 1, "false_fails": 1, "false_passes": 1},
        "RuleColonEnd[body]": {"agreed": 1, "false_passes": 2},
        '["RuleColonEnd[title]", "answer"]': {"agreed": 2, "false_passes": 1},
    }
    assert sorted((row["case_id"], row["criterion"], row["judge"]) for row in report["disagreements"]) == [
        ("A", '["RuleColonEnd", "title"]', "fail"),
        ("B", "RuleColonEnd[body]", "pass"),
        ("B", '["RuleColonEnd[title]", "answer"]', "pass"),
        ("C", "RuleColonEnd[body]", "pass"),
        ("C", '["RuleColonEnd", "title"]', "pass"),
    ]


def _row(case_id, *pairs):
    return json.dumps({
        "raw_data": {"case_id": case_id, "human": "pass"},
        "eval_details": {field_key: [EvalDetail(metric=metric).model_dump()] for metric, field_key in pairs},
    })


def test_colliding_names_do_not_depend_on_row_order():
    # Every record lacks some of the metrics, so each order meets them differently.
    rows = [
        _row("A", ("M", "a"), ("M[a]", "c")),
        _row("B", ("M[a]", "c"), ("M", "b")),
        _row("C", ("M", "b"), ("N", "a")),
    ]
    expected = {'["M", "a"]': 2, "M[b]": 1, '["M[a]", "c"]': 1, "N": 2}
    for order in itertools.permutations(rows):
        criteria = summarize_dingo_results(order, "human")["criteria"]
        assert {name: result["missing"] for name, result in criteria.items()} == expected


def test_same_case_twice_is_still_rejected_when_names_collide():
    rows = [_row("A", ("M", "a"), ("M", "b"), ("M[a]", "c"))] * 2
    with pytest.raises(ValueError, match="Line 2: duplicate"):
        summarize_dingo_results(rows, "human")


@pytest.mark.parametrize("names", [
    # no collision: the names stay short
    {("M", "a"): "M", ("N", "a"): "N"},
    {("M", "a"): "M[a]", ("M", "b"): "M[b]", ("N[a]", "a"): "N[a]"},
    # both sides already carry a field key: M[a + ][b] and M[a][ + b]
    {
        ("M[a]", "b"): '["M[a]", "b"]', ("M[a]", "c"): "M[a][c]",
        ("M", "a][b"): '["M", "a][b"]', ("M", "d"): "M[d]",
    },
    # a metric named like the written-out form of a colliding pair is written out as well
    {
        ("M", "a"): '["M", "a"]', ("M", "b"): "M[b]", ("M[a]", "c"): '["M[a]", "c"]',
        ('["M", "a"]', "x"): '["[\\"M\\", \\"a\\"]", "x"]',
    },
    {("\u6307\u6807", "a"): '["\u6307\u6807", "a"]', ("\u6307\u6807", "b"): "\u6307\u6807[b]", ("\u6307\u6807[a]", "c"): '["\u6307\u6807[a]", "c"]'},
])
def test_criterion_names(names):
    assert _criterion_names(names) == names
    assert _criterion_names(reversed(names)) == names


def test_criterion_names_are_always_unique():
    metrics = ["M", "M[a]", "M[a][b]", '["M", "a"]', '["M[a]", "b"]', '["M", "a"][b]']
    pairs = list(itertools.product(metrics, ["a", "b", "a][b"]))
    for size in (2, 3, 4):
        for criteria in itertools.combinations(pairs, size):
            names = _criterion_names(criteria)
            assert set(names) == set(criteria)
            assert len(set(names.values())) == size, criteria


# 40 invoices by (human, old judge, new judge). The old judge is right on 30 + 1, the new one on 30 + 8.
INVOICES = {
    ("pass", "pass", "pass"): 17, ("fail", "fail", "fail"): 13,  # both right
    ("fail", "pass", "fail"): 6, ("pass", "fail", "pass"): 2,  # fixed
    ("fail", "fail", "pass"): 1,  # broken
    ("fail", "pass", "pass"): 1,  # both wrong
}


def _two_panels(cases, criterion="amount_grounded"):
    """Turn ``{(human, old, new): number of cases}`` into the lines of the old and the new panel."""
    decisions = [key for key, number in cases.items() for _ in range(number)]
    return tuple(
        [
            json.dumps({"case_id": f"invoice-{index:02}", "criterion": criterion, "human": row[0], "judge": row[judge]})
            for index, row in enumerate(decisions, 1)
        ]
        for judge in (1, 2)
    )


def _compare(cases):
    old, new = _two_panels(cases)
    comparison = summarize_judge_calibration(new, old)["comparison"]
    return comparison["criteria"]["amount_grounded"], comparison["changes"]


def _calibrate_cli(monkeypatch, *arguments):
    monkeypatch.setattr("sys.argv", ["dingo", "calibrate-judge", *map(str, arguments)])
    main()


def test_cli_compares_two_judges(tmp_path, monkeypatch, capsys):
    old, new = tmp_path / "old.jsonl", tmp_path / "new.jsonl"
    for path, lines in zip((old, new), _two_panels(INVOICES)):
        path.write_text("\n".join(lines), encoding="utf-8")
    _calibrate_cli(monkeypatch, "--input", new)
    alone = capsys.readouterr().out
    _calibrate_cli(monkeypatch, "--input", new, "--baseline", old)
    compared = capsys.readouterr().out

    # The report on the new judge stays as it is; the comparison comes after it.
    assert compared.startswith(alone.removesuffix("\n}\n") + ",\n  \"comparison\": {")
    comparison = json.loads(compared)["comparison"]
    assert (comparison["old_judge"], comparison["new_judge"]) == (str(old), str(new))
    assert comparison["criteria"] == {
        "amount_grounded": {
            "planned": 40, "scored_by_both": 40, "scored_by_old_only": 0, "scored_by_new_only": 0, "scored_by_neither": 0,
            "old_agreed": 31, "new_agreed": 38,
            "fixed": 8, "fixed_false_passes": 6, "fixed_false_fails": 2,
            "broken": 1, "added_false_passes": 1, "added_false_fails": 0,
            "p_value": 20 / 512,  # by hand: 2 * (1 + 9) / 2 ** 9
            "result": "new judge agrees more often on the cases both scored",
        }
    }
    assert [(row["case_id"], row["change"]) for row in comparison["changes"]] == [
        *((f"invoice-{number}", "fixed") for number in range(31, 39)), ("invoice-39", "broken"),
    ]
    assert comparison["changes"][-1] == {
        "case_id": "invoice-39", "criterion": "amount_grounded", "human": "fail", "old": "fail", "new": "pass", "change": "broken",
    }


@pytest.mark.parametrize("fixed, broken, p_value, result", [
    (8, 1, 20 / 512, "new judge agrees more often on the cases both scored"),
    (1, 8, 20 / 512, "new judge agrees less often on the cases both scored"),
    (6, 1, 16 / 128, "no difference shown"),
    (5, 0, 2 / 32, "no difference shown"),
    (6, 0, 2 / 64, "new judge agrees more often on the cases both scored"),
    (5, 5, 1, "no difference shown"),  # same score, ten different decisions
    (0, 0, 1, "no difference shown"),
])
def test_comparison_says_no_more_than_the_changed_cases_show(fixed, broken, p_value, result):
    comparison, changes = _compare({
        ("pass", "pass", "pass"): 20, ("fail", "pass", "pass"): 3,
        ("fail", "pass", "fail"): fixed, ("fail", "fail", "pass"): broken,
    })
    assert (comparison["fixed"], comparison["broken"]) == (fixed, broken)
    assert (comparison["old_agreed"], comparison["new_agreed"]) == (20 + broken, 20 + fixed)
    assert (comparison["p_value"], comparison["result"]) == (p_value, result)
    assert [row["change"] for row in changes] == ["fixed"] * fixed + ["broken"] * broken


def test_same_judge_twice_shows_no_difference():
    lines, _ = _two_panels(INVOICES)
    comparison = summarize_judge_calibration(lines, lines)["comparison"]
    result = comparison["criteria"]["amount_grounded"]
    assert (result["fixed"], result["broken"], result["p_value"], result["result"]) == (0, 0, 1, "no difference shown")
    assert comparison["changes"] == []


@pytest.mark.parametrize("no_judgement", ["abstain", "error", "missing", None])
def test_a_judge_does_not_get_better_by_not_answering(no_judgement):
    old, new = _two_panels({("pass", "pass", "pass"): 31, ("fail", "pass", no_judgement): 9})
    report = summarize_judge_calibration(new, old)
    # Alone, the new judge looks perfect: 31 of 31 instead of 31 of 40.
    assert report["criteria"]["amount_grounded"]["agreement_rate"] == 1
    result = report["comparison"]["criteria"]["amount_grounded"]
    assert (result["planned"], result["scored_by_both"], result["scored_by_old_only"]) == (40, 31, 9)
    assert (result["old_agreed"], result["new_agreed"], result["fixed"], result["broken"]) == (31, 31, 0, 0)
    assert (result["p_value"], result["result"]) == (1, "no difference shown")


def test_cases_without_two_judgements_are_counted_and_not_tested():
    result, changes = _compare({
        ("pass", "pass", "error"): 1, ("fail", "pass", "abstain"): 2,
        ("pass", "missing", "pass"): 3, ("fail", "error", "pass"): 1,
        ("fail", "abstain", None): 5,
    })
    counted = [result[f"scored_by_{who}"] for who in ("both", "old_only", "new_only", "neither")]
    assert (result["planned"], counted) == (12, [0, 3, 4, 5])
    assert (result["old_agreed"], result["new_agreed"], result["p_value"], changes) == (0, 0, 1, [])


def test_result_covers_only_the_cases_both_judges_scored():
    # Each judge is right on six cases. The new one abstains on the six that the old one got right.
    result, _ = _compare({("fail", "pass", "fail"): 6, ("fail", "fail", "abstain"): 6})
    assert (result["scored_by_both"], result["scored_by_old_only"], result["fixed"], result["broken"]) == (6, 6, 6, 0)
    assert result["result"] == "new judge agrees more often on the cases both scored"


def test_comparison_splits_the_changes_by_kind():
    # Fewer false fails in exchange for more false passes.
    result, _ = _compare({("pass", "pass", "pass"): 10, ("pass", "fail", "pass"): 12, ("fail", "fail", "pass"): 3})
    kinds = ("fixed_false_passes", "fixed_false_fails", "added_false_passes", "added_false_fails")
    assert [result[kind] for kind in kinds] == [0, 12, 3, 0]
    assert result["p_value"] == 1152 / 2 ** 15  # by hand: 2 * (1 + 15 + 105 + 455) / 2 ** 15

    result, _ = _compare({("fail", "pass", "fail"): 2, ("pass", "pass", "fail"): 4})
    assert [result[kind] for kind in kinds] == [2, 0, 0, 4]


def test_criteria_are_compared_separately_and_in_any_row_order():
    old_amount, new_amount = _two_panels({("fail", "pass", "fail"): 6})
    old_source, new_source = _two_panels({("fail", "fail", "pass"): 6}, "source_grounded")
    comparison = summarize_judge_calibration(new_amount + new_source, (old_amount + old_source)[::-1])["comparison"]
    assert {name: (result["fixed"], result["broken"], result["result"]) for name, result in comparison["criteria"].items()} == {
        "amount_grounded": (6, 0, "new judge agrees more often on the cases both scored"),
        "source_grounded": (0, 6, "new judge agrees less often on the cases both scored"),
    }


def _panel_row(case_id="A", criterion="c", human="pass", judge="pass"):
    return json.dumps({"case_id": case_id, "criterion": criterion, "human": human, "judge": judge})


@pytest.mark.parametrize("old, new, message", [
    ([_panel_row()], [_panel_row(), _panel_row("B")], "Line 2: case 'B', criterion 'c' is not in the baseline"),
    ([_panel_row(), _panel_row("B")], [_panel_row()], "Baseline: Line 2: case 'B', criterion 'c' is not in the new results"),
    ([_panel_row()], [_panel_row(criterion="d")], "Line 1: case 'A', criterion 'd' is not in the baseline"),
    ([_panel_row()], [_panel_row(human="fail")], "Line 1: case 'A', criterion 'c' has the human label 'fail', but 'pass' in the baseline"),
    ([_panel_row()] * 2, [_panel_row()], "Baseline: Line 2: duplicate case_id and criterion"),
    ([_panel_row()], [_panel_row()] * 2, "Line 2: duplicate case_id and criterion"),
    ([], [_panel_row()], "Baseline: The calibration panel has no cases"),
])
def test_panels_that_do_not_match_are_refused(tmp_path, monkeypatch, capsys, old, new, message):
    for name, lines in (("old", old), ("new", new)):
        (tmp_path / name).write_text("\n".join(lines), encoding="utf-8")
    with pytest.raises(SystemExit) as error:
        _calibrate_cli(monkeypatch, "--input", tmp_path / "new", "--baseline", tmp_path / "old")
    assert error.value.code == 1
    assert capsys.readouterr() == ("", f"Invalid calibration panel: {message}\n")


def test_cli_names_a_baseline_that_cannot_be_read(tmp_path, monkeypatch, capsys):
    (tmp_path / "new").write_text(_panel_row(), encoding="utf-8")
    with pytest.raises(SystemExit) as error:
        _calibrate_cli(monkeypatch, "--input", tmp_path / "new", "--baseline", tmp_path / "old")
    assert error.value.code == 3
    assert str(tmp_path / "old") in capsys.readouterr().err


@pytest.mark.parametrize("raw", [True, False])
def test_cli_compares_two_files_dingo_writes(run_dingo, tmp_path, monkeypatch, capsys, raw):
    # By hand: A is fixed, B broken, C right twice; the new judge gives no usable reply for D.
    run_dingo([("A", "fail", PASS), ("B", "pass", PASS), ("C", "pass", PASS), ("D", "fail", PASS)], name="old", raw=raw)
    run_dingo([("D", "fail", UNPARSEABLE), ("C", "pass", PASS), ("B", "pass", FAIL), ("A", "fail", FAIL)], name="new", raw=raw)
    paths = [tmp_path / name / "all_results.jsonl" for name in ("new", "old")]
    capsys.readouterr()
    _calibrate_cli(monkeypatch, "--input", paths[0], "--baseline", paths[1], "--human-field", "human")
    comparison = json.loads(capsys.readouterr().out)["comparison"]
    result = comparison["criteria"][JUDGE]
    assert (result["scored_by_both"], result["scored_by_old_only"], result["fixed"], result["broken"]) == (3, 1, 1, 1)
    assert {(row["case_id"], row["criterion"], row["change"]) for row in comparison["changes"]} == {
        ("A", JUDGE, "fixed"), ("B", JUDGE, "broken"),
    }


def test_dingo_results_are_compared_by_metric_and_field():
    def row(status):
        details = {field: [EvalDetail(metric=metric, status=status).model_dump()] for metric, field in pairs}
        return json.dumps({"raw_data": {"case_id": "A", "human": "pass"}, "eval_details": details})

    pairs = [("M", "a"), ("M", "b"), ("M[a]", "c")]
    comparison = summarize_dingo_results([row(False)], "human", baseline=[row(True)])["comparison"]
    names = ["M[b]", '["M", "a"]', '["M[a]", "c"]']
    assert list(comparison["criteria"]) == names
    assert sorted(change["criterion"] for change in comparison["changes"]) == names

    # The report calls both of these "M", but the metric ran on another field.
    with pytest.raises(ValueError, match=r"Line 1: case 'A', criterion 'M\[b\]' is not in the baseline"):
        summarize_dingo_results([_row("A", ("M", "b"))], "human", baseline=[_row("A", ("M", "a"))])


def test_p_value_is_exact_for_few_and_many_changes():
    for fixed, broken in [(0, 1), (3, 9), (40, 23), (560, 440), (440, 560)]:
        changed = fixed + broken
        tail = sum(math.comb(changed, count) for count in range(min(fixed, broken) + 1))
        assert _mcnemar_p_value(fixed, broken) == 2 * tail / 2 ** changed
    # 2 ** 10000 does not fit in a float. The normal approximation is close for so many changes.
    assert _mcnemar_p_value(5200, 4800) == pytest.approx(math.erfc(399 / math.sqrt(2 * 10000)), rel=0.01)
    assert _mcnemar_p_value(5000, 5000) == 1
