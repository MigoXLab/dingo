"""The metric averages in the summary must cover every record, whatever result_save keeps."""
import json
from unittest.mock import MagicMock

import pytest

from dingo.config import InputArgs
from dingo.exec import LocalExecutor
from dingo.exec.spark import SparkExecutor
from dingo.io.output.eval_detail import EvalDetail
from dingo.model.llm.rag.llm_rag_answer_relevancy import LLMRAGAnswerRelevancy
from dingo.model.llm.rag.llm_rag_faithfulness import LLMRAGFaithfulness

JUDGES = [LLMRAGFaithfulness, LLMRAGAnswerRelevancy]
# One record per row. Below 5 is an issue, so the last record is bad because of its
# faithfulness only, and the one before it has no relevancy score.
SCORES = [
    {"LLMRAGFaithfulness": 9.0, "LLMRAGAnswerRelevancy": 6.0},
    {"LLMRAGFaithfulness": 8.0, "LLMRAGAnswerRelevancy": None},
    {"LLMRAGFaithfulness": 1.0, "LLMRAGAnswerRelevancy": 10.0},
]
# (average, count, min, max), worked out by hand
EXPECTED = {
    "LLMRAGFaithfulness": (6.0, 3, 1.0, 9.0),
    "LLMRAGAnswerRelevancy": (8.0, 2, 6.0, 10.0),
}


@pytest.fixture(autouse=True)
def judges(monkeypatch):
    """Judges that read their score from the record."""
    def judge(cls, data):
        score = json.loads(data.content)[cls.__name__]
        return EvalDetail(metric=cls.__name__, score=score, status=score is not None and score < 5)

    for cls in JUDGES:
        monkeypatch.setattr(cls, "eval", classmethod(judge))


def _args(result_save, **kwargs):
    return InputArgs(
        executor={"max_workers": 1, "result_save": result_save},
        evaluator=[{
            "fields": {"content": "content"},
            "evals": [{"name": cls.__name__} for cls in JUDGES],
        }],
        **kwargs,
    )


def _records():
    return [{"content": json.dumps(scores)} for scores in SCORES]


def _stats(summary):
    return {
        metric: (stats["score_average"], stats["score_count"], stats["score_min"], stats["score_max"])
        for metric, stats in summary.metrics_score_stats["content"].items()
    }


@pytest.mark.parametrize("result_save", [
    {},
    {"good": True},
    {"bad": False},
    {"good": True, "all_labels": True},
    {"merge": True},
])
def test_local_averages_do_not_depend_on_result_save(tmp_path, result_save):
    input_path = tmp_path / "input.jsonl"
    input_path.write_text("\n".join(json.dumps(r) for r in _records()) + "\n", encoding="utf-8")

    summary = LocalExecutor(_args(
        result_save,
        input_path=str(input_path),
        output_path=str(tmp_path / "out"),
        dataset={"source": "local", "format": "jsonl"},
    )).execute()

    assert (summary.num_good, summary.num_bad) == (2, 1)
    assert _stats(summary) == EXPECTED


class _ListRDD(list):
    """Enough of an RDD for SparkExecutor.execute, backed by a list."""

    def count(self):
        return len(self)

    def map(self, func):
        return _ListRDD(func(item) for item in self)

    def filter(self, func):
        return _ListRDD(item for item in self if func(item))

    def persist(self):
        return self

    def aggregate(self, zero, seq_op, comb_op):
        for item in self:
            zero = seq_op(zero, item)
        return zero


class _Row(dict):
    def asDict(self):
        return dict(self)


@pytest.mark.parametrize("result_save", [{}, {"good": True}, {"good": True, "all_labels": True}])
def test_spark_averages_do_not_depend_on_result_save(result_save):
    executor = SparkExecutor(input_args=_args(result_save))
    executor.initialize_spark = MagicMock(return_value=(MagicMock(), MagicMock()))
    executor.load_data = MagicMock(return_value=_ListRDD(_Row(r) for r in _records()))

    assert _stats(executor.execute()) == EXPECTED
