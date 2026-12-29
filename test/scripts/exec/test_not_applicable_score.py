"""Records that no evaluator could judge must not count toward the summary score.

A failed judge call comes back as ``applicable=False`` (``not_applicable_kind``
``"execution_error"``). ``EvalDetail.applicable`` says such results leave the
aggregate denominator, so ``score`` is taken over applicable records only.
``num_good`` keeps counting them, as before, and ``num_not_applicable`` says how
many there were.
"""
import json
from unittest.mock import MagicMock

import pytest

import dingo.model.llm.base_openai as base_openai
from dingo.config import InputArgs
from dingo.exec import LocalExecutor
from dingo.exec.spark import SparkExecutor
from dingo.io import ResultInfo, SummaryModel
from dingo.io.output.eval_detail import EvalDetail
from dingo.model.llm.base_openai import BaseOpenAI
from dingo.model.llm.text_quality.llm_text_quality_v5 import LLMTextQualityV5

JUDGE = "LLMTextQualityV5"
JUDGE_CONFIG = {"model": "test-model", "key": "test-key", "api_url": "http://judge.invalid"}

# What the mocked judge answers for each record: "broken" is not JSON, so the
# call ends as REVIEW_EXECUTION_ERROR with applicable=False.
GOOD = json.dumps({"score": 1, "type": "QUALITY_GOOD", "name": "None", "reason": "fine"})
ISSUE = json.dumps({
    "score": 0, "type": "QUALITY_BAD_EFFECTIVENESS",
    "name": "Error_Garbled_Characters", "reason": "garbled",
})
BROKEN = "not json at all"

# (judge answers, total, num_good, num_bad, num_not_applicable, score)
# Expected scores are worked out by hand: applicable good / applicable total * 100.
CASES = {
    # no applicable record left: 0 / 0 -> 0.0 (was 100.0)
    "broken,broken": ([BROKEN, BROKEN], 2, 2, 0, 2, 0.0),
    # 0 good of 1 applicable -> 0.0 (was 50.0)
    "broken,issue": ([BROKEN, ISSUE], 2, 1, 1, 1, 0.0),
    # 1 good of 1 applicable -> 100.0 (unchanged, but now with one N/A)
    "broken,good": ([BROKEN, GOOD], 2, 2, 0, 1, 100.0),
    # controls with no N/A: unchanged
    "good,good,good": ([GOOD, GOOD, GOOD], 3, 3, 0, 0, 100.0),
    "issue,good": ([ISSUE, GOOD], 2, 1, 1, 0, 50.0),
    # 2 good of 3 applicable -> 66.67. Old denominator gives 75.0,
    # counting the N/A record as bad gives 50.0.
    "good,good,issue,broken": ([GOOD, GOOD, ISSUE, BROKEN], 4, 3, 1, 1, 66.67),
}

RESULT_SAVE = {
    # default result_save keeps no details for records without an issue
    "default": {},
    "merge_all_labels": {"merge": True, "all_labels": True, "good": True},
}


@pytest.fixture(autouse=True)
def restore_judge_config():
    """The executors write the judge config onto the class; put it back after each test."""
    original = LLMTextQualityV5.dynamic_config.model_copy(deep=True)
    yield
    LLMTextQualityV5.dynamic_config = original


@pytest.fixture
def mock_judge(monkeypatch):
    """Answer each record from a list, keyed by the record index in its text."""
    monkeypatch.setenv("LOCAL_DEPLOYMENT_MODE", "true")
    monkeypatch.setattr(base_openai.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(BaseOpenAI, "create_client", classmethod(lambda cls: None))
    answers = []

    def send_messages(cls, messages):
        text = messages[-1]["content"]
        for index, answer in enumerate(answers):
            if f"record-{index} " in text:
                return answer
        raise AssertionError("record id not found in judge prompt")

    monkeypatch.setattr(BaseOpenAI, "send_messages", classmethod(send_messages))
    return answers


def _records(count):
    return [{"content": f"record-{index} some text"} for index in range(count)]


def _evaluator(extra_evals=()):
    return [{
        "fields": {"content": "content"},
        "evals": [{"name": JUDGE, "config": JUDGE_CONFIG}, *extra_evals],
    }]


def _run_local(tmp_path, records, result_save, evaluator):
    input_path = tmp_path / "input.jsonl"
    input_path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
    args = InputArgs(
        input_path=str(input_path),
        output_path=str(tmp_path / "out"),
        dataset={"source": "local", "format": "jsonl"},
        executor={"max_workers": 1, "result_save": result_save},
        evaluator=evaluator,
    )
    return LocalExecutor(args).execute()


def _counts(summary):
    return (
        summary.total, summary.num_good, summary.num_bad,
        summary.num_not_applicable, summary.score,
    )


@pytest.mark.parametrize("save", sorted(RESULT_SAVE))
@pytest.mark.parametrize("case", list(CASES))
def test_local_score_leaves_out_not_applicable_records(tmp_path, mock_judge, case, save):
    answers, *expected = CASES[case]
    mock_judge.extend(answers)

    summary = _run_local(tmp_path, _records(len(answers)), RESULT_SAVE[save], _evaluator())

    assert _counts(summary) == tuple(expected)
    written = json.loads((tmp_path / "out" / "summary.json").read_text(encoding="utf-8"))
    assert written["num_not_applicable"] == expected[3]
    assert written["score"] == expected[4]


def test_local_record_with_one_applicable_evaluation_is_applicable(tmp_path, mock_judge):
    # The judge fails on record 0, but RuleColonEnd still judged it and found
    # nothing, so the record counts as an applicable pass.
    mock_judge.extend([BROKEN, ISSUE])

    summary = _run_local(
        tmp_path, _records(2), {}, _evaluator([{"name": "RuleColonEnd"}]),
    )

    assert _counts(summary) == (2, 1, 1, 0, 50.0)


FIELD = "content"
WITH_RULE = [{"name": "RuleColonEnd"}]


@pytest.mark.parametrize("save", sorted(RESULT_SAVE))
def test_local_counts_execution_errors_per_evaluator(tmp_path, mock_judge, save):
    # The judge fails on records 0 and 2; the rule passes every record. The score and
    # num_not_applicable are those of a run without failures, so only this count tells.
    mock_judge.extend([BROKEN, GOOD, BROKEN])

    summary = _run_local(tmp_path, _records(3), RESULT_SAVE[save], _evaluator(WITH_RULE))

    assert _counts(summary) == (3, 3, 0, 0, 100.0)
    written = json.loads((tmp_path / "out" / "summary.json").read_text(encoding="utf-8"))
    assert written["execution_errors"] == {FIELD: {JUDGE: 2}}


def test_local_without_execution_errors_writes_no_count(tmp_path, mock_judge):
    mock_judge.extend([GOOD, ISSUE])

    assert "execution_errors" not in _run_local(tmp_path, _records(2), {}, _evaluator(WITH_RULE)).to_dict()


def test_local_counts_an_execution_error_beside_an_issue(tmp_path, mock_judge):
    # RuleColonEnd finds an issue, so only its result is saved.
    mock_judge.append(BROKEN)

    summary = _run_local(tmp_path, [{"content": "record-0 ends with:"}], {}, _evaluator(WITH_RULE))

    assert _counts(summary) == (1, 0, 1, 0, 0.0)
    assert summary.execution_errors == {FIELD: {JUDGE: 1}}


def test_local_adds_up_execution_errors_across_batches_threads_and_groups(tmp_path, mock_judge):
    mock_judge.extend([BROKEN, BROKEN, GOOD, BROKEN, BROKEN])
    input_path = tmp_path / "input.jsonl"
    input_path.write_text("\n".join(json.dumps(r) for r in _records(5)) + "\n", encoding="utf-8")

    summary = LocalExecutor(InputArgs(
        input_path=str(input_path), output_path=str(tmp_path / "out"),
        dataset={"source": "local", "format": "jsonl"},
        executor={"max_workers": 4, "batch_size": 2},
        evaluator=_evaluator(WITH_RULE) * 2,  # the same evaluators in two groups
    )).execute()

    # 4 failing records, judged once in each of the 2 groups
    assert summary.execution_errors == {FIELD: {JUDGE: 8}}


def test_only_execution_errors_are_counted():
    info = ResultInfo()
    info.add_execution_errors("f", [
        EvalDetail(metric="a"), EvalDetail(metric="b", status=True),
        EvalDetail(metric="c", applicable=False, not_applicable_kind="structural"),
        EvalDetail(metric="d", applicable=False, not_applicable_kind="declined"),
        EvalDetail(metric="e", applicable=False, not_applicable_kind="execution_error"),
    ])

    assert info.execution_errors == {"f": ["e"]}
    assert "execution_errors" not in info.to_dict()


def test_local_record_without_evaluations_still_counts_as_good(tmp_path):
    summary = _run_local(tmp_path, _records(2), {}, [])

    assert _counts(summary) == (2, 2, 0, 0, 100.0)


class _ListRDD:
    """Enough of an RDD for SparkExecutor.execute, backed by a list."""

    def __init__(self, items):
        self.items = list(items)

    def count(self):
        return len(self.items)

    def map(self, func):
        return _ListRDD(func(item) for item in self.items)

    def filter(self, func):
        return _ListRDD(item for item in self.items if func(item))

    def persist(self):
        return self

    def aggregate(self, zero, seq_op, comb_op):
        acc = zero
        for item in self.items:
            acc = seq_op(acc, item)
        return acc


class _Row(dict):
    def asDict(self):
        return dict(self)


@pytest.mark.parametrize("case", list(CASES))
def test_spark_score_leaves_out_not_applicable_records(mock_judge, case):
    answers, *expected = CASES[case]
    mock_judge.extend(answers)
    args = InputArgs(executor={"result_save": {"bad": True}}, evaluator=_evaluator())
    executor = SparkExecutor(input_args=args)
    executor.initialize_spark = MagicMock(return_value=(MagicMock(), MagicMock()))
    executor.load_data = MagicMock(return_value=_ListRDD(_Row(r) for r in _records(len(answers))))

    summary = executor.execute()

    assert _counts(summary) == tuple(expected)
    assert summary.to_dict()["num_not_applicable"] == expected[3]


def test_spark_counts_execution_errors_per_evaluator(mock_judge):
    mock_judge.extend([BROKEN, GOOD, BROKEN])
    args = InputArgs(executor={"result_save": {"bad": True}}, evaluator=_evaluator(WITH_RULE))
    executor = SparkExecutor(input_args=args)
    executor.initialize_spark = MagicMock(return_value=(MagicMock(), MagicMock()))
    executor.load_data = MagicMock(return_value=_ListRDD(_Row(r) for r in _records(3)))

    summary = executor.execute()

    assert _counts(summary) == (3, 3, 0, 0, 100.0)
    assert summary.to_dict()["execution_errors"] == {FIELD: {JUDGE: 2}}


def test_spark_merges_execution_errors_of_partitions():
    def partition(*rows):
        acc = {"label_counts": {}, "metric_scores": {}}
        for errors in rows:
            acc = SparkExecutor._aggregate_eval_details(acc, {"_execution_errors": errors})
        return acc

    merged = SparkExecutor._merge_eval_details(
        partition({"f": ["a", "b"]}, {"f": ["a"]}), partition({"f": ["a"], "g": ["a"]}, {}),
    )

    assert merged["execution_errors"] == {"f": {"a": 3, "b": 1}, "g": {"a": 1}}


@pytest.mark.parametrize(
    "total, num_good, num_not_applicable, expected",
    [
        (0, 0, 0, 0.0),
        (3, 3, 3, 0.0),
        (4, 3, 1, 66.67),
        (2, 1, 0, 50.0),
    ],
)
def test_summary_score_formula(total, num_good, num_not_applicable, expected):
    summary = SummaryModel(
        total=total, num_good=num_good, num_bad=total - num_good,
        num_not_applicable=num_not_applicable,
    )

    assert summary.calculate_score() == expected


def test_result_info_is_not_applicable_only_without_an_applicable_evaluation():
    na = EvalDetail(metric="m", applicable=False, not_applicable_kind="execution_error")
    ok = EvalDetail(metric="m")
    issue = EvalDetail(metric="m", status=True)

    def record(*details):
        info = ResultInfo(eval_status=any(d.status for d in details))
        info.count_applicability(list(details))
        return info.not_applicable

    assert record(na, na) is True
    assert record(na, ok) is False
    assert record(na, issue) is False
    assert record() is False
