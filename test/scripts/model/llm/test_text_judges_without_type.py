"""LLMTextRepeat and LLMTextChaos ask the model for a score and a reason only."""

import json

import pytest

from dingo.model.llm.llm_text_chaos import LLMTextChaos
from dingo.model.llm.text_quality.llm_text_repeat import LLMTextRepeat

JUDGES = [LLMTextChaos, LLMTextRepeat]


@pytest.mark.parametrize("judge", JUDGES)
@pytest.mark.parametrize("extra", [{}, {"type": "Similarity"}])
def test_bad_label_names_the_evaluator(judge, extra):
    result = judge.process_response(json.dumps({"score": 0, "reason": "found", **extra}))
    assert result.status is True
    assert result.label == [f"QUALITY_BAD.{judge.__name__}"]
    assert result.reason == ["found"]


@pytest.mark.parametrize("judge", JUDGES)
def test_type_and_name_from_the_reply_are_kept(judge):
    reply = {"score": 0, "type": "Similarity", "name": "Error_Duplicate", "reason": "found"}
    result = judge.process_response(json.dumps(reply))
    assert result.status is True
    assert result.label == ["Similarity.Error_Duplicate"]
