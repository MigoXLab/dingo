"""LLMAgentQueryDifficulty labels difficulty; it must never turn a label into a quality issue."""

import json
from test.scripts.agent_eval_test_utils import labeling_output

import pytest

from dingo.io import Data
from dingo.model import Model
from dingo.model.llm.agent_eval import llm_agent_query_difficulty as difficulty_module
from dingo.model.llm.agent_eval.llm_agent_query_difficulty import QUERY_DIFFICULTY_PROMPT, LLMAgentQueryDifficulty
from dingo.model.llm.base_openai import BaseOpenAI
from dingo.utils.exception import ConvertJsonError


def _response(label, **annotation_overrides):
    return json.dumps(labeling_output(label, **annotation_overrides), ensure_ascii=False)


def test_not_hard_is_a_label_and_never_an_issue():
    res = LLMAgentQueryDifficulty.process_response(_response("not_hard"))
    assert res.metric == "LLMAgentQueryDifficulty"
    assert res.status is False
    assert res.verdict == "pass"
    assert res.applicable is True
    assert res.effective_verdict == "pass"
    assert res.label == ["AGENT_QUERY_DIFFICULTY.NOT_HARD"]


def test_hard_is_a_label_and_never_an_issue():
    res = LLMAgentQueryDifficulty.process_response(_response("hard"))
    assert res.status is False
    assert res.effective_verdict == "pass"
    assert res.label == ["AGENT_QUERY_DIFFICULTY.HARD"]


@pytest.mark.parametrize("raw, expected", [
    ("hard", "AGENT_QUERY_DIFFICULTY.HARD"),
    ("HARD", "AGENT_QUERY_DIFFICULTY.HARD"),
    (" Not_Hard ", "AGENT_QUERY_DIFFICULTY.NOT_HARD"),
    ("not hard", "AGENT_QUERY_DIFFICULTY.NOT_HARD"),
    ("NOT-HARD", "AGENT_QUERY_DIFFICULTY.NOT_HARD"),
    ("Undeterminable", "AGENT_QUERY_DIFFICULTY.UNDETERMINABLE"),
])
def test_label_matching_ignores_case_separators_and_padding(raw, expected):
    assert LLMAgentQueryDifficulty.process_response(_response(raw)).label == [expected]


@pytest.mark.parametrize("label", ["medium", "", "hard | not_hard | undeterminable", None])
def test_unknown_label_is_an_execution_error_not_a_verdict(label):
    with pytest.raises(ConvertJsonError):
        LLMAgentQueryDifficulty.process_response(_response(label))


@pytest.mark.parametrize("body", ["[]", '"text"', '{"annotation": "hard"}', "not json at all"])
def test_output_without_an_annotation_object_is_an_execution_error(body):
    with pytest.raises(ConvertJsonError):
        LLMAgentQueryDifficulty.process_response(body)


def test_json_inside_a_fence_with_prose_around_it_is_parsed():
    res = LLMAgentQueryDifficulty.process_response(
        "标注如下：\n```json\n" + _response("hard") + "\n```\n以上。")
    assert res.label == ["AGENT_QUERY_DIFFICULTY.HARD"]


def test_the_whole_labeling_output_is_kept_in_reason():
    output = labeling_output("not_hard")
    res = LLMAgentQueryDifficulty.process_response(json.dumps(output, ensure_ascii=False))
    assert res.reason[0] == output["annotation"]["reason"]
    assert json.loads(res.reason[1]) == output


def test_reason_slots_keep_their_positions_when_the_reason_text_is_missing():
    res = LLMAgentQueryDifficulty.process_response(_response("hard", reason=""))
    assert res.reason[0] == ""
    assert json.loads(res.reason[1])["annotation"]["label"] == "hard"


@pytest.mark.parametrize("reason_text", ["no_request", " no request ", "NO-REQUEST"])
def test_pure_callback_is_a_structural_na(reason_text):
    output = labeling_output(
        "undeterminable", undeterminable_reason=reason_text, difficulty_sources=[])
    output["scoring_matrix"] = {
        "E": None, "T_num": None, "R": None, "weighted_score": None, "anti_fp_check": "",
    }
    res = LLMAgentQueryDifficulty.process_response(json.dumps(output))
    assert res.status is False
    assert res.effective_verdict == "n/a"
    assert res.applicable is False
    assert res.not_applicable_kind == "structural"
    assert res.not_applicable_code == "no_request"
    assert res.score is None
    assert res.label == ["AGENT_QUERY_DIFFICULTY.UNDETERMINABLE"]


def test_any_other_undeterminable_reason_is_a_declined_na():
    res = LLMAgentQueryDifficulty.process_response(
        _response("undeterminable", undeterminable_reason="query_truncated"))
    assert res.status is False
    assert res.effective_verdict == "n/a"
    assert res.applicable is False
    assert res.not_applicable_kind == "declined"
    assert res.not_applicable_code == "undeterminable"
    assert res.score is None


def test_score_is_the_normalized_weighted_score():
    # 13.0 / 21.5 = 0.6046…
    assert LLMAgentQueryDifficulty.process_response(_response("not_hard")).score == 0.6047


def test_a_scoring_matrix_at_its_ceiling_reads_as_one():
    # 三轴取满：3.0*3 + 2.0*4 + 1.5*3 = 21.5
    assert LLMAgentQueryDifficulty._difficulty_score({"weighted_score": 21.5}) == 1.0
    assert LLMAgentQueryDifficulty._difficulty_score({"E": 3, "T_num": 4, "R": 3}) == 1.0


@pytest.mark.parametrize("weighted_score, expected", [
    (30.0, 1.0),    # 超出加权上限，截到 1
    (-3.0, 0.0),
    ("18", 0.8372),  # 18 / 21.5
    ("abc", None),
    (None, None),
])
def test_score_clamps_and_gives_up_when_the_weighted_score_is_unusable(weighted_score, expected):
    assert LLMAgentQueryDifficulty._difficulty_score({"weighted_score": weighted_score}) == expected


@pytest.mark.parametrize("matrix, expected", [
    ({"E": 3, "T_num": 3, "R": 2}, 0.8372),    # 3*3 + 2*3 + 1.5*2 = 18.0
    ({"E": 3, "T_num": 4, "R": 3}, 1.0),       # 21.5 / 21.5，上限
    ({"weighted_score": "NaN", "E": 3, "T_num": 3, "R": 2}, 0.8372),
    ({"weighted_score": float("inf"), "E": 3, "T_num": 3, "R": 2}, 0.8372),
    ({"E": 3, "T_num": 3, "R": 9}, None),     # R 越界，不重算
    ({"E": None, "T_num": None, "R": None}, None),
])
def test_score_is_recomputed_from_the_axes_only_when_they_are_in_range(matrix, expected):
    assert LLMAgentQueryDifficulty._difficulty_score(matrix) == expected


# 三轴齐全且在范围内时，分数按 prompt 的公式由三轴算出，判官写的 weighted_score 不算数。
@pytest.mark.parametrize("matrix, expected", [
    ({"E": 3, "T_num": 4, "R": 3, "weighted_score": 5}, 1.0),         # 9 + 8 + 4.5 = 21.5，判官写成 5
    ({"E": 1, "T_num": 1, "R": 1, "weighted_score": 21.5}, 0.3023),    # 3 + 2 + 1.5 = 6.5，判官写成满分
    ({"E": 1, "T_num": 2, "R": 3, "weighted_score": 20}, 0.5349),      # 3 + 4 + 4.5 = 11.5，三轴各不相同，权重错位会变
    ({"E": 2, "T_num": 2, "R": 2, "weighted_score": 13.0}, 0.6047),    # 两者一致
    ({"E": 2, "T_num": 2, "R": 2, "weighted_score": "13"}, 0.6047),
])
def test_axes_decide_the_score_when_the_weighted_score_disagrees(matrix, expected):
    assert LLMAgentQueryDifficulty._difficulty_score(matrix) == expected


# 三轴用不了时才退回 weighted_score。
@pytest.mark.parametrize("matrix, expected", [
    ({"E": 3, "T_num": 3, "R": 9, "weighted_score": 18}, 0.8372),       # R 越界
    ({"E": 3, "T_num": 3, "weighted_score": 18}, 0.8372),               # 缺 R
    ({"E": True, "T_num": 3, "R": 2, "weighted_score": 18}, 0.8372),    # 布尔值不算数字
    ({"E": "x", "T_num": 3, "R": 2, "weighted_score": "abc"}, None),
])
def test_weighted_score_is_only_a_fallback_when_the_axes_are_unusable(matrix, expected):
    assert LLMAgentQueryDifficulty._difficulty_score(matrix) == expected


def test_process_response_scores_from_the_axes():
    data = labeling_output("hard")
    data["scoring_matrix"].update({"E": 3, "T_num": 4, "R": 3, "weighted_score": 5})
    res = LLMAgentQueryDifficulty.process_response(json.dumps(data, ensure_ascii=False))
    assert res.score == 1.0
    assert json.loads(res.reason[1])["scoring_matrix"]["weighted_score"] == 5  # 判官原值仍留在 reason[1]


def test_a_disagreeing_weighted_score_is_logged(monkeypatch):
    warnings = []
    monkeypatch.setattr(difficulty_module.log, "warning", lambda msg, *a, **k: warnings.append(msg))
    LLMAgentQueryDifficulty._difficulty_score({"E": 2, "T_num": 2, "R": 2, "weighted_score": 13})
    assert warnings == []
    LLMAgentQueryDifficulty._difficulty_score({"E": 1, "T_num": 1, "R": 1, "weighted_score": 21.5})
    assert len(warnings) == 1 and "21.5" in warnings[0]


def test_score_is_none_without_a_scoring_matrix():
    assert LLMAgentQueryDifficulty._difficulty_score(None) is None
    assert LLMAgentQueryDifficulty._difficulty_score("not a dict") is None


def test_messages_carry_the_prompt_and_the_session_but_no_empty_task():
    session = json.dumps([{"role": "user", "content": "复现 ResNet 并报告指标"}], ensure_ascii=False)
    for data in (Data(prompt="", content=session), Data(content=session)):
        message = LLMAgentQueryDifficulty.build_messages(data)[0]["content"]
        assert message.startswith(QUERY_DIFFICULTY_PROMPT)
        assert session in message
        assert "## 任务目标" not in message


def test_eval_turns_invalid_judge_json_into_execution_error_without_retrying(monkeypatch):
    calls = 0

    def send(cls, messages):
        nonlocal calls
        calls += 1
        return '{"annotation": {"label": "medium"}}'

    monkeypatch.setattr(BaseOpenAI, "create_client", classmethod(lambda cls: None))
    monkeypatch.setattr(BaseOpenAI, "send_messages", classmethod(send))

    res = LLMAgentQueryDifficulty.eval(Data(content="用户：帮我写一个排序脚本"))
    assert calls == 1
    assert res.status is False
    assert res.applicable is False
    assert res.effective_verdict == "n/a"
    assert res.not_applicable_kind == "execution_error"
    assert res.label == ["REVIEW_EXECUTION_ERROR.ConvertJsonError"]


def test_messages_name_the_task_when_one_is_given():
    with_task = LLMAgentQueryDifficulty.build_messages(Data(prompt="复现实验", content="会话"))[0]["content"]
    assert "## 任务目标\n复现实验" in with_task


def test_is_selectable_as_a_trace_level_agent_metric():
    Model.load_model()
    assert Model.llm_name_map["LLMAgentQueryDifficulty"] is LLMAgentQueryDifficulty
    assert LLMAgentQueryDifficulty.input_data_type == "trace_summary"
    assert LLMAgentQueryDifficulty.eval_layer
