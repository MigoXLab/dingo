"""A judge score the prompt does not allow must not become a verdict.

Every agent judge is told to return ``"score": <integer 0-10>``. The parser
coerced anything else into a number: a NaN slipped through the clamp as 1.0 and
passed, 85 (a percentage-style answer) was clamped to a pass, and a missing or
non-numeric score became 0.0, an "issue" the agent never earned. Such a response
is an unusable judge output, so it now goes down the existing parse-failure path
(``REVIEW_EXECUTION_ERROR.ConvertJsonError``, n/a) instead of being graded.
"""

import json

import pytest

from dingo.io.input import Data
from dingo.io.output.eval_detail import QualityLabel
from dingo.model.llm.agent_eval.llm_agent_plan_quality import LLMAgentPlanQuality
from dingo.model.llm.agent_eval.llm_agent_task_completion import LLMAgentTaskCompletion
from dingo.utils.exception import ConvertJsonError

ERROR_LABEL = f"{QualityLabel.REVIEW_EXECUTION_ERROR_PREFIX}ConvertJsonError"

# Raw judge outputs (not dicts) so literal NaN / Infinity reach the parser as the
# model would send them.
INVALID_SCORES = {
    "nan_literal": '{"score": NaN, "reason": "r"}',
    "nan_string": '{"score": "nan", "reason": "r"}',
    "inf_string": '{"score": "inf", "reason": "r"}',
    "infinity_literal": '{"score": Infinity, "reason": "r"}',
    "percentage_85": '{"score": 85, "reason": "r"}',
    "just_above_range_11": '{"score": 11, "reason": "r"}',
    "negative_1": '{"score": -1, "reason": "r"}',
    "missing": '{"reason": "r"}',
    "null": '{"score": null, "reason": "r"}',
    "word_eight": '{"score": "eight", "reason": "r"}',
    "bool_true": '{"score": true, "reason": "r"}',
    "list": '{"score": [8], "reason": "r"}',
    "huge_int": '{"score": 1' + "0" * 400 + ', "reason": "r"}',
}


class TestKnownAnswers:
    @pytest.mark.parametrize("raw, expected", [(8, 0.8), (6, 0.6), (10, 1.0), (7.5, 0.75), ("8", 0.8)])
    def test_passing_scores(self, raw, expected):
        res = LLMAgentTaskCompletion.process_response(json.dumps({"score": raw, "reason": "ok"}))
        assert res.score == pytest.approx(expected)
        assert res.verdict == "pass"
        assert res.label == [QualityLabel.QUALITY_GOOD]
        assert res.status is False

    @pytest.mark.parametrize("raw, expected", [(5, 0.5), (0, 0.0)])
    def test_failing_scores(self, raw, expected):
        res = LLMAgentTaskCompletion.process_response(json.dumps({"score": raw, "reason": "no"}))
        assert res.score == pytest.approx(expected)
        assert res.verdict == "issue"
        assert res.label == ["AGENT_QUALITY.LLMAgentTaskCompletion"]
        assert res.status is True

    def test_overall_score_fallback_still_read(self):
        res = LLMAgentTaskCompletion.process_response('{"overall_score": 9, "reason": "ok"}')
        assert res.score == pytest.approx(0.9)
        assert res.verdict == "pass"

    def test_decline_without_score_is_still_a_decline(self):
        res = LLMAgentTaskCompletion.process_response('{"not_applicable": true, "reason": "nothing recorded"}')
        assert res.applicable is False
        assert res.not_applicable_kind == "declined"


class TestInvalidScoreIsNotGraded:
    @pytest.mark.parametrize("response", INVALID_SCORES.values(), ids=INVALID_SCORES.keys())
    def test_process_response_raises(self, response):
        with pytest.raises(ConvertJsonError):
            LLMAgentTaskCompletion.process_response(response)

    @pytest.mark.parametrize("response", INVALID_SCORES.values(), ids=INVALID_SCORES.keys())
    def test_eval_reports_execution_error_not_a_verdict(self, monkeypatch, response):
        calls = []

        def _send(cls, messages):
            calls.append(messages)
            return response

        monkeypatch.setattr(LLMAgentTaskCompletion, "send_messages", classmethod(_send))
        monkeypatch.setattr(LLMAgentTaskCompletion, "create_client", classmethod(lambda cls: None))
        monkeypatch.setattr(LLMAgentTaskCompletion, "client", object())

        res = LLMAgentTaskCompletion.eval(Data(data_id="t", prompt="p", content="c"))

        assert res.label == [ERROR_LABEL]
        assert res.score is None
        assert res.status is False
        assert res.applicable is False
        assert res.not_applicable_kind == "execution_error"
        assert res.effective_verdict == "n/a"
        # A parse failure is not retried: the same judge output would come back.
        assert len(calls) == 1


class TestPlanQualityOverride:
    def test_sentinel_minus_one_is_structural_na(self):
        res = LLMAgentPlanQuality.process_response('{"score": -1, "reason": "no plan"}')
        assert res.applicable is False
        assert res.not_applicable_kind == "structural"
        assert res.score is None

    def test_decline_without_score_is_still_a_decline(self):
        res = LLMAgentPlanQuality.process_response('{"not_applicable": true, "reason": "nothing recorded"}')
        assert res.applicable is False
        assert res.not_applicable_kind == "declined"

    def test_known_answer(self):
        res = LLMAgentPlanQuality.process_response('{"score": 8, "reason": "ok"}')
        assert res.score == pytest.approx(0.8)
        assert res.verdict == "pass"

    @pytest.mark.parametrize("response", [
        '{"score": -7, "reason": "r"}',
        '{"score": "-inf", "reason": "r"}',
        '{"score": NaN, "reason": "r"}',
        '{"score": 85, "reason": "r"}',
        '{"reason": "r"}',
        '{"score": "eight", "reason": "r"}',
        '{"score": true, "reason": "r"}',
    ], ids=["minus_7", "minus_inf", "nan", "85", "missing", "eight", "true"])
    def test_invalid_scores_raise(self, response):
        with pytest.raises(ConvertJsonError):
            LLMAgentPlanQuality.process_response(response)
