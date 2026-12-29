"""A judge reply without a readable score is an execution error, not a verdict.

pytest test/scripts/model/llm/test_judge_without_score.py -v
"""

import json

import pytest

from dingo.config import InputArgs
from dingo.exec import Executor
from dingo.io import Data
from dingo.io.output.eval_detail import TokenUsage
from dingo.model.llm.base import LLMCallResult
from dingo.model.llm.llm_ai_smell import LLMAISmell
from dingo.model.llm.meta_rater.llm_meta_rater_cleanliness import LLMMetaRaterCleanliness
from dingo.model.llm.meta_rater.llm_meta_rater_professionalism import LLMMetaRaterProfessionalism
from dingo.model.llm.meta_rater.llm_meta_rater_readability import LLMMetaRaterReadability
from dingo.model.llm.meta_rater.llm_meta_rater_reasoning import LLMMetaRaterReasoning
from dingo.model.llm.text_quality.llm_text_quality_v3 import LLMTextQualityV3

META_RATERS = [LLMMetaRaterCleanliness, LLMMetaRaterProfessionalism, LLMMetaRaterReadability, LLMMetaRaterReasoning]
JUDGES = [LLMAISmell, LLMTextQualityV3, *META_RATERS]
MISSING = object()

# Unreadable for every judge, whatever its scale.
UNREADABLE = [
    MISSING, None, "", "abc", "8/10", "true", True, False, [1], {"value": 1},
    float("nan"), "nan", float("inf"), "inf", 10**400, -1, "-1", -0.1, 10.1, 11, 85, "85",
]


def show(value):
    return "missing" if value is MISSING else repr(value)[:20]


def reply(cls, score, bad=False):
    if cls is LLMAISmell:
        # The five part scores are there; only the total decides.
        parts = {"correct_nonsense": 9, "infinite_mirror": 8, "rainbow_fart": 7, "detail_vacuum": 10, "adjective_violence": 9}
        fields, name = {"dimensions": parts, "evidence": {}, "verdict": "v"}, "total_score"
    elif cls is LLMTextQualityV3:
        kind, error = ("Similarity", "Error_Duplicate_Content") if bad else ("Good", "None")
        fields, name = {"type": [kind], "name": [error], "reason": ["r"]}, "score"
    else:
        fields, name = {"reason": "r"}, "score"
    if score is not MISSING:
        fields[name] = score
    return json.dumps(fields)


def stand_in_judge(monkeypatch, cls, replies):
    """The judge gives these replies in order; returns the requests it receives."""
    requests = []
    left = iter(replies)

    def send_messages(messages):
        requests.append(messages)
        usage = TokenUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15)
        return LLMCallResult(content=next(left), usage=usage)

    monkeypatch.setattr(cls, "client", object())
    monkeypatch.setattr(cls, "dynamic_config", cls.dynamic_config)  # restored after the test
    monkeypatch.setattr(cls, "send_messages", send_messages)
    monkeypatch.setattr("dingo.model.llm.base_openai.time.sleep", lambda seconds: None)
    return requests


def assert_execution_error(monkeypatch, cls, score):
    # Only one reply: asking the judge again would fail.
    requests = stand_in_judge(monkeypatch, cls, [reply(cls, score)])
    result = cls.eval(Data(content="text"))
    assert result.label == ["REVIEW_EXECUTION_ERROR.ConvertJsonError"]
    assert result.status is False
    assert result.applicable is False
    assert result.not_applicable_kind == "execution_error"
    assert result.score is None
    assert result.usage.total_tokens == 15
    assert len(requests) == 1


@pytest.mark.parametrize("cls", JUDGES, ids=lambda cls: cls.__name__)
@pytest.mark.parametrize("score", UNREADABLE, ids=show)
def test_unreadable_score_is_an_execution_error(monkeypatch, cls, score):
    assert_execution_error(monkeypatch, cls, score)


@pytest.mark.parametrize("cls, score", [
    *[(cls, score) for cls in META_RATERS for score in (5.1, 6, "6", 8, 10)],
    *[(LLMTextQualityV3, score) for score in (0.5, "0.5", 2, "2", 5)],
], ids=lambda value: getattr(value, "__name__", None) or show(value))
def test_score_outside_the_scale_of_this_judge(monkeypatch, cls, score):
    assert_execution_error(monkeypatch, cls, score)


@pytest.mark.parametrize("total, shown, normalized, flagged", [
    (0, 0, 0.0, False), (0.0, 0, 0.0, False), ("0", 0, 0.0, False),
    (5, 5, 0.5, False), (5.9, 5, 0.59, False), ("5.9", 5, 0.59, False),
    (6, 6, 0.6, True), ("6", 6, 0.6, True), ("8", 8, 0.8, True), (" 8.0 ", 8, 0.8, True),
    (10, 10, 1.0, True),
])
def test_ai_smell_total(total, shown, normalized, flagged):
    result = LLMAISmell.process_response(reply(LLMAISmell, total))
    assert result.status is flagged
    assert result.label == ["AI_SMELL_DETECTED" if flagged else "AI_SMELL_CLEAN"]
    assert result.score == normalized
    assert result.reason[0].splitlines()[0] == f"🤖 AI味总分：{shown}/10"


@pytest.mark.parametrize("cls", META_RATERS, ids=lambda cls: cls.__name__)
@pytest.mark.parametrize("score, shown, high", [
    (0, "0", False), (0.0, "0.0", False), (1, "1", False), (2, "2", False), (2.9, "2.9", False),
    (3, "3", True), (3.0, "3.0", True), (3.5, "3.5", True), (5, "5", True),
    ("0", "0", False), ("2", "2", False), ("3", "3", True), ("5", "5", True),
])
def test_meta_rater_score(cls, score, shown, high):
    result = cls.process_response(reply(cls, score))
    assert result.status is not high
    assert result.label == [f"{cls.__name__}.{'HighQuality' if high else 'LowQuality'}"]
    assert result.reason == [f"Score: {shown}/5. r"]


@pytest.mark.parametrize("score, good", [
    (0, False), (0.0, False), ("0", False), (1, True), (1.0, True), ("1", True), (" 1 ", True),
])
def test_text_quality_v3_score(score, good):
    result = LLMTextQualityV3.process_response(reply(LLMTextQualityV3, score, bad=not good))
    assert result.status is not good
    assert result.label == ["QUALITY_GOOD" if good else "Similarity.Error_Duplicate_Content"]
    assert result.reason == ["r"]


@pytest.mark.parametrize("cls, good, bad, good_label, bad_label", [
    (LLMAISmell, 2, 8, "AI_SMELL_CLEAN", "AI_SMELL_DETECTED"),
    (LLMTextQualityV3, 1, 0, "QUALITY_GOOD", "Similarity.Error_Duplicate_Content"),
    *[(cls, 4, 1, f"{cls.__name__}.HighQuality", f"{cls.__name__}.LowQuality") for cls in META_RATERS],
], ids=lambda value: getattr(value, "__name__", None))
def test_run_with_one_reply_without_a_score(monkeypatch, tmp_path, cls, good, bad, good_label, bad_label):
    """Four documents: two good, one bad, one without a score. 2 of the 3 judged are good."""
    monkeypatch.setenv("LOCAL_DEPLOYMENT_MODE", "true")
    replies = [reply(cls, good), reply(cls, MISSING), reply(cls, bad, bad=True), reply(cls, good)]
    requests = stand_in_judge(monkeypatch, cls, replies)
    documents = tmp_path / "documents.jsonl"
    documents.write_text("".join(json.dumps({"content": f"text {i}"}) + "\n" for i in range(4)), encoding="utf-8")

    summary = Executor.exec_map["local"](InputArgs(**{
        "input_path": str(documents),
        "output_path": str(tmp_path / "out"),
        "dataset": {"source": "local", "format": "jsonl"},
        "executor": {"max_workers": 1, "batch_size": 1, "result_save": {"bad": True, "good": True}},
        "evaluator": [{
            "fields": {"content": "content"},
            "evals": [{"name": cls.__name__, "config": {"model": "m", "key": "k", "api_url": "u"}}],
        }],
    })).execute()

    assert len(requests) == 4
    assert summary.type_count == {"content": {good_label: 2, bad_label: 1, "REVIEW_EXECUTION_ERROR.ConvertJsonError": 1}}
    assert (summary.total, summary.num_bad, summary.num_not_applicable) == (4, 1, 1)
    assert summary.score == 66.67
    assert summary.execution_errors == {"content": {cls.__name__: 1}}
