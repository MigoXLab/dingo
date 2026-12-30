"""
对比评估器读取判官分数的测试：读不出来的分数是执行错误，不是"两者相当"

pytest test/scripts/model/llm/test_compare_scores.py -v
"""

import json

import pytest

from dingo.config import InputArgs
from dingo.exec import Executor
from dingo.io import Data
from dingo.io.output.eval_detail import TokenUsage
from dingo.model.llm.base import LLMCallResult
from dingo.model.llm.compare.llm_code_compare import LLMCodeCompare
from dingo.model.llm.compare.llm_html_extract_compare import LLMHtmlExtractCompare
from dingo.model.llm.compare.llm_html_extract_compare_en import LLMHtmlExtractCompareEn
from dingo.model.llm.compare.llm_html_extract_compare_v3 import LLMHtmlExtractCompareV3
from dingo.model.llm.compare.llm_math_compare import LLMMathCompare
from dingo.model.llm.compare.llm_table_compare import LLMTableCompare
from dingo.utils.exception import ConvertJsonError

# 每个评估器在 score 为 0、1、2 时的标签
LABELS = {
    LLMCodeCompare: ["TOOL_EQUAL.code", "TOOL_ONE_BETTER.code", "TOOL_TWO_BETTER.code"],
    LLMMathCompare: ["TOOL_EQUAL.math", "TOOL_ONE_BETTER.math", "TOOL_TWO_BETTER.math"],
    LLMTableCompare: ["TOOL_EQUAL.table", "TOOL_ONE_BETTER.table", "TOOL_TWO_BETTER.table"],
    LLMHtmlExtractCompare: ["TOOL_EQUAL.table", "TOOL_ONE_BETTER.table", "TOOL_TWO_BETTER.table"],
    LLMHtmlExtractCompareEn: ["TOOL_EQUAL.table", "TOOL_ONE_BETTER.table", "TOOL_TWO_BETTER.table"],
    LLMHtmlExtractCompareV3: ["EXTRACTION_EQUAL", "PROMPT_BETTER", "CONTENT_BETTER"],
}
EVALUATORS = list(LABELS)
NAMES = [cls.__name__ for cls in EVALUATORS]
MISSING = object()

READABLE = [
    (0, 0), (1, 1), (2, 2),
    (0.0, 0), (1.0, 1), (2.0, 2),
    ("0", 0), ("1", 1), ("2", 2),
    (" 1 ", 1), ("2.0", 2),
]
OUT_OF_RANGE = [3, -1, 12, "3", "-1", True, False]
NOT_A_NUMBER = [MISSING, None, "", "A", "1 or 2", "nan", 1.5, "1.5", float("nan"), [1], {"value": 1}]


def reply(score):
    fields = {"name": "table", "reason": "r"}
    if score is not MISSING:
        fields = {"score": score, **fields}
    return json.dumps(fields)


def show(value):
    return "missing" if value is MISSING else repr(value)


def stand_in_judge(monkeypatch, cls, replies):
    """判官按顺序给出 replies，返回收到的请求列表"""
    requests = []
    left = iter(replies)

    def send_messages(messages):
        requests.append(messages)
        usage = TokenUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15)
        return LLMCallResult(content=next(left), usage=usage)

    monkeypatch.setattr(cls, "client", object())
    monkeypatch.setattr(cls, "dynamic_config", cls.dynamic_config)  # 测试后恢复
    monkeypatch.setattr(cls, "send_messages", send_messages)
    monkeypatch.setattr("dingo.model.llm.base_openai.time.sleep", lambda seconds: None)
    return requests


def page(i=1):
    return {
        "id": str(i), "prompt": "text A", "content": "text B", "reference": "text B",
        "raw_data": {"llm-webkit_content": "text A", "trafilatura_content": "text B"},
    }


@pytest.mark.parametrize("cls", EVALUATORS, ids=NAMES)
class TestScore:
    @pytest.mark.parametrize("score, meaning", READABLE, ids=[show(s) for s, _ in READABLE])
    def test_readable_score(self, cls, score, meaning):
        result = cls.process_response(reply(score))
        assert result.label == [LABELS[cls][meaning]]
        assert result.status is (meaning != 1)
        # 保存的原因仍是判官自己写的内容
        saved = json.loads(result.reason[0])["score"]
        assert saved == score and type(saved) is type(score)

    @pytest.mark.parametrize("score", OUT_OF_RANGE, ids=show)
    def test_score_out_of_range_is_refused(self, cls, score):
        with pytest.raises(ConvertJsonError, match=f"{cls.__name__} .*'score'"):
            cls.process_response(reply(score))

    @pytest.mark.parametrize("score", OUT_OF_RANGE + NOT_A_NUMBER, ids=show)
    def test_refused_reply_is_an_execution_error(self, cls, score, monkeypatch):
        # 只有一条回复：再问一次判官就会失败
        requests = stand_in_judge(monkeypatch, cls, [reply(score)])
        result = cls.eval(Data(**page()))
        assert result.label[0] in (
            "REVIEW_EXECUTION_ERROR.ConvertJsonError", "REVIEW_EXECUTION_ERROR.ValidationError",
        )
        assert result.status is False
        assert result.applicable is False
        assert result.not_applicable_kind == "execution_error"
        assert result.usage.total_tokens == 15
        assert len(requests) == 1


@pytest.mark.parametrize("cls, key, label", [
    (LLMCodeCompare, "no_code", "NO_CODE.code"),
    (LLMMathCompare, "no_formula", "NO_FORMULA.math"),
    (LLMTableCompare, "no_table", "NO_TABLE.table"),
])
def test_page_without_elements_needs_no_score(cls, key, label):
    result = cls.process_response(json.dumps({key: True}))
    assert result.label == [label]
    assert result.status is False


@pytest.mark.parametrize("cls", [LLMCodeCompare, LLMMathCompare, LLMTableCompare])
def test_ten_pages_one_without_a_score(cls, monkeypatch, tmp_path):
    """工具A在十页上都更好：两个分数写成文本，一个缺失"""
    monkeypatch.setenv("LOCAL_DEPLOYMENT_MODE", "true")
    scores = [1, "1", 1, 1, MISSING, 1, "1", 1, 1, 1]
    requests = stand_in_judge(monkeypatch, cls, [reply(s) for s in scores])
    pages = tmp_path / "pages.jsonl"
    pages.write_text("".join(json.dumps(page(i)) + "\n" for i in range(1, 11)), encoding="utf-8")

    summary = Executor.exec_map["local"](InputArgs(**{
        "input_path": str(pages),
        "output_path": str(tmp_path / "out"),
        "dataset": {"source": "local", "format": "jsonl"},
        "executor": {
            "max_workers": 1, "batch_size": 1,
            "result_save": {"bad": True, "good": True, "merge": True},
        },
        "evaluator": [{
            "fields": {"content": "content", "raw_data": "raw_data"},
            "evals": [{"name": cls.__name__, "config": {"model": "m", "key": "k", "api_url": "u"}}],
        }],
    })).execute()

    assert len(requests) == 10
    (counts,) = summary.type_count.values()
    assert counts == {LABELS[cls][1]: 9, "REVIEW_EXECUTION_ERROR.ConvertJsonError": 1}
    assert (summary.total, summary.num_bad, summary.num_not_applicable) == (10, 0, 1)
    assert summary.score == 100.0
    assert list(summary.execution_errors.values()) == [{cls.__name__: 1}]

    (saved,) = (tmp_path / "out").rglob("all_results.jsonl")
    rows = [json.loads(line) for line in saved.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 10
    assert "REVIEW_EXECUTION_ERROR.ConvertJsonError" in json.dumps(rows[4])
    assert sum("REVIEW_EXECUTION_ERROR" in json.dumps(row) for row in rows) == 1
