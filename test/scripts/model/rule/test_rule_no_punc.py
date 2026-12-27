import pytest

from dingo.io import Data
from dingo.model.rule.rule_common import RuleNoPunc

ARABIC = "ذهب الولد إلى المدرسة صباحا"
KOREAN = "오늘은 날씨가 정말 좋습니다"


@pytest.mark.parametrize(
    ("sentence", "mark"),
    [
        ("The boy went to school", ","),
        (ARABIC, "،"),
        (ARABIC, "؛"),
        (ARABIC, "؟"),
        (KOREAN, "。"),
        (KOREAN, "，"),
        (KOREAN, "、"),
    ],
)
def test_punctuated_paragraph_is_accepted(sentence, mark):
    res = RuleNoPunc.eval(Data(data_id="1", content=f"{sentence}{mark} " * 40))
    assert res.status is False


@pytest.mark.parametrize("sentence", ["The boy went to school", ARABIC, KOREAN])
def test_paragraph_without_punctuation_is_reported(sentence):
    res = RuleNoPunc.eval(Data(data_id="1", content=f"{sentence} " * 40))
    assert res.status is True
    assert res.label == ["QUALITY_BAD_FLUENCY.RuleNoPunc"]
