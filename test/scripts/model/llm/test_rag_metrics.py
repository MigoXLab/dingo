"""
RAG 评估指标测试

测试覆盖所有5个RAG指标的核心功能：
1. Faithfulness (忠实度)
2. Context Precision (上下文精度)
3. Answer Relevancy (答案相关性)
4. Context Recall (上下文召回)
5. Context Relevancy (上下文相关性)

运行方式：
pytest test/scripts/model/llm/test_rag_metrics.py -v
"""

import json
from fractions import Fraction
from itertools import product
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from dingo.config import InputArgs
from dingo.config.input_args import EvaluatorLLMArgs
from dingo.exec import Executor
from dingo.io import Data
from dingo.io.output.eval_detail import TokenUsage
from dingo.model.llm.base import LLMCallResult
from dingo.model.llm.rag import llm_rag_faithfulness as faithfulness_module
from dingo.model.llm.rag.llm_rag_answer_relevancy import LLMRAGAnswerRelevancy
from dingo.model.llm.rag.llm_rag_context_precision import LLMRAGContextPrecision
from dingo.model.llm.rag.llm_rag_context_recall import LLMRAGContextRecall
from dingo.model.llm.rag.llm_rag_context_relevancy import LLMRAGContextRelevancy
from dingo.model.llm.rag.llm_rag_faithfulness import LLMRAGFaithfulness
from dingo.utils.exception import ConvertJsonError


def _faithfulness_reply(verdicts, **fields):
    statements = [{"statement": f"陈述{i}", "reason": "理由", "verdict": v} for i, v in enumerate(verdicts, 1)]
    return json.dumps({"statements": statements, **fields}, ensure_ascii=False)


# 判官没有按格式给出每个陈述的 0/1 结论
UNREADABLE_FAITHFULNESS_REPLIES = {
    "no_statements_key": '{"score": 8}',
    "statements_null": '{"statements": null, "score": 8}',
    "statements_object": '{"statements": {"verdict": 1}, "score": 8}',
    "statement_is_text": '{"statements": ["陈述1"], "score": 8}',
    "verdict_missing": '{"statements": [{"statement": "陈述1", "reason": "理由"}], "score": 8}',
    "verdict_null": _faithfulness_reply([1, None], score=8),
    "verdict_2": _faithfulness_reply([1, 2], score=8),
    "verdict_half": _faithfulness_reply([1, 0.5], score=8),
    "verdict_text": _faithfulness_reply([1, "yes"], score=8),
    "verdict_list": _faithfulness_reply([1, [1]], score=8),
    # 合法的 JSON，但不是对象
    "json_list": '[]',
    "json_null": 'null',
    "json_text": '"ok"',
    "json_number": '8',
    # 没有陈述，判官自己的 score 也不能用
    "fallback_null": '{"statements": [], "score": null}',
    "fallback_text": '{"statements": [], "score": "5"}',
    "fallback_true": '{"statements": [], "score": true}',
    "fallback_nan": '{"statements": [], "score": NaN}',
    "fallback_infinity": '{"statements": [], "score": Infinity}',
    "fallback_85": '{"statements": [], "score": 85}',
    "fallback_just_above_10": '{"statements": [], "score": 10.01}',
    "fallback_negative": '{"statements": [], "score": -1}',
}


class TestFaithfulnessScoreFromVerdicts:
    """分数由 verdict 计算，不采用判官自己写的总分"""

    @pytest.mark.parametrize("verdicts, reported, expected, failed", [
        ([1, 0, 0], 8, 3.33, True),
        ([1, 1, 1], 2, 10, False),
        ([1, 0], 0, 5, False),  # 刚好达到默认阈值 5
        ([0, 0], 10, 0, True),
    ])
    def test_verdicts_win_over_the_reported_score(self, verdicts, reported, expected, failed):
        result = LLMRAGFaithfulness.process_response(_faithfulness_reply(verdicts, score=reported))

        assert result.score == pytest.approx(expected, abs=0.005)
        assert result.status is failed
        assert f"分数: {expected:.2f}/10" in result.reason[0]
        assert f"共提取{len(verdicts)}个陈述，其中{sum(verdicts)}个忠实于上下文" in result.reason[0]

    @pytest.mark.parametrize("fields", [{}, {"score": None}, {"score": "abc"}, {"score": float("nan")}])
    def test_the_reported_score_is_not_needed(self, fields):
        result = LLMRAGFaithfulness.process_response(_faithfulness_reply([1, 1, 1], **fields))

        assert result.score == 10
        assert result.status is False

    def test_every_combination_of_up_to_six_verdicts(self):
        for size in range(1, 7):
            for verdicts in product((0, 1), repeat=size):
                result = LLMRAGFaithfulness.process_response(_faithfulness_reply(verdicts, score=7))

                exact = Fraction(verdicts.count(1), size) * 10
                assert result.score == pytest.approx(float(exact)), verdicts
                assert result.status is (exact < 5), verdicts

    def test_configured_threshold_uses_the_counted_score(self, monkeypatch):
        monkeypatch.setattr(LLMRAGFaithfulness, "dynamic_config", EvaluatorLLMArgs(threshold=7))

        assert LLMRAGFaithfulness.process_response(_faithfulness_reply([1, 1, 0], score=9)).status is True
        assert LLMRAGFaithfulness.process_response(_faithfulness_reply([1] * 7 + [0] * 3, score=1)).status is False

    @pytest.mark.parametrize("yes, no", [("1", "0"), (True, False), (1.0, 0.0), ("true", "False")])
    def test_unambiguous_verdict_spellings(self, yes, no):
        result = LLMRAGFaithfulness.process_response(_faithfulness_reply([yes, no, no, no], score=9))

        assert result.score == 2.5
        assert "1. [忠实]" in result.reason[0]
        assert "2. [不忠实]" in result.reason[0]

    @pytest.mark.parametrize("response", UNREADABLE_FAITHFULNESS_REPLIES.values(), ids=UNREADABLE_FAITHFULNESS_REPLIES.keys())
    def test_unreadable_verdicts_are_an_execution_error(self, monkeypatch, response):
        with pytest.raises(ConvertJsonError):
            LLMRAGFaithfulness.process_response(response)

        calls = []
        monkeypatch.setattr(LLMRAGFaithfulness, "send_messages", classmethod(lambda cls, messages: calls.append(messages) or response))
        monkeypatch.setattr(LLMRAGFaithfulness, "client", object())
        result = LLMRAGFaithfulness.eval(Data(data_id="t", prompt="问题", content="答案", context=["上下文"]))

        assert result.label == ["REVIEW_EXECUTION_ERROR.ConvertJsonError"]
        assert result.score is None
        assert result.effective_verdict == "n/a"
        assert len(calls) == 1  # 格式错误不重试

    @pytest.mark.parametrize("score, failed", [(0, True), (4.99, True), (5, False), (10, False)])
    def test_without_statements_a_valid_score_is_kept(self, score, failed):
        result = LLMRAGFaithfulness.process_response(json.dumps({"statements": [], "score": score}))

        assert result.score == score
        assert result.status is failed

    def test_only_a_real_disagreement_is_logged(self, monkeypatch):
        warnings = []
        monkeypatch.setattr(faithfulness_module.log, "warning", lambda msg, *a, **k: warnings.append(msg))

        for reported in (6.67, 6.7, 6.6):  # 2/3 的常见舍入写法
            LLMRAGFaithfulness.process_response(_faithfulness_reply([1, 1, 0], score=reported))
        LLMRAGFaithfulness.process_response(_faithfulness_reply([1, 1, 0]))
        LLMRAGFaithfulness.process_response(_faithfulness_reply([1, 1, 0], score=True))  # 布尔值不是分数
        assert warnings == []

        LLMRAGFaithfulness.process_response(_faithfulness_reply([1, 0, 0], score=8))
        assert len(warnings) == 1
        assert "score 8" in warnings[0] and "1/3" in warnings[0]


class TestFaithfulness:
    """测试忠实度评估"""

    def test_process_response_high_score(self):
        """测试高分响应（通过）"""
        response = '''{
            "statements": [
                {"statement": "Python是一种编程语言", "reason": "上下文支持", "verdict": 1}
            ],
            "score": 9
        }'''

        result = LLMRAGFaithfulness.process_response(response)

        assert result.score == 10  # 1/1 * 10，不采用判官写的 9
        assert result.status is False  # False = good/pass
        assert any("QUALITY_GOOD" in label for label in result.label)
        assert any("FAITHFULNESS_PASS" in label for label in result.label)
        assert result.metric == "LLMRAGFaithfulness"

    def test_process_response_low_score(self):
        """测试低分响应（未通过）"""
        response = '''{
            "statements": [
                {"statement": "不支持的陈述", "reason": "上下文不支持", "verdict": 0}
            ],
            "score": 3
        }'''

        result = LLMRAGFaithfulness.process_response(response)

        assert result.score == 0  # 0/1 * 10，不采用判官写的 3
        assert result.status is True  # True = bad/fail
        assert any("QUALITY_BAD" in label for label in result.label)
        assert result.metric == "LLMRAGFaithfulness"

    def test_process_response_with_markdown(self):
        """测试带markdown标记的响应"""
        response = '''```json
{
    "statements": [{"statement": "测试", "reason": "测试", "verdict": 1}],
    "score": 8
}
```'''

        result = LLMRAGFaithfulness.process_response(response)

        assert result.score == 10  # 1/1 * 10，不采用判官写的 8
        assert result.status is False  # False = good/pass

    def test_process_response_no_statements(self):
        """测试没有陈述的响应"""
        response = '''{
            "statements": [],
            "score": 5
        }'''

        result = LLMRAGFaithfulness.process_response(response)

        assert result.score == 5
        assert result.status is False  # 5分刚好达到阈值


class TestContextPrecision:
    """测试上下文精度评估"""

    def test_process_response_high_precision(self):
        """测试高精度响应（所有上下文都相关）"""
        # Context Precision 需要一个响应列表，每个响应对应一个上下文
        responses = [
            '{"verdict": true, "reason": "上下文1相关"}',
            '{"verdict": true, "reason": "上下文2相关"}',
            '{"verdict": true, "reason": "上下文3相关"}'
        ]

        result = LLMRAGContextPrecision.process_response(responses)

        assert result.score == 10  # 所有都相关，平均精度为1，转换为10分
        assert result.status is False  # False = good/pass
        assert any("QUALITY_GOOD" in label for label in result.label)
        assert any("PRECISION_PASS" in label for label in result.label)

    def test_process_response_low_precision(self):
        """测试低精度响应（部分上下文不相关）"""
        responses = [
            '{"verdict": false, "reason": "上下文1不相关"}',
            '{"verdict": false, "reason": "上下文2不相关"}',
            '{"verdict": true, "reason": "上下文3相关"}'
        ]

        result = LLMRAGContextPrecision.process_response(responses)

        # 平均精度较低，分数应该低于5
        assert result.score < 5
        assert result.status is True  # True = bad/fail
        assert any("QUALITY_BAD" in label for label in result.label)


class TestContextRecall:
    """测试上下文召回评估"""

    def test_process_response_high_recall(self):
        """测试高召回率响应（所有陈述都能归因）"""
        response = '''{
            "classifications": [
                {"statement": "陈述1", "reason": "可归因", "attributed": 1},
                {"statement": "陈述2", "reason": "可归因", "attributed": 1},
                {"statement": "陈述3", "reason": "可归因", "attributed": 1}
            ]
        }'''

        result = LLMRAGContextRecall.process_response(response)

        assert result.score == 10  # 3/3 * 10 = 10
        assert result.status is False  # False = good/pass
        assert any("RECALL_PASS" in label for label in result.label)

    def test_process_response_low_recall(self):
        """测试低召回率响应（大部分陈述不能归因）"""
        response = '''{
            "classifications": [
                {"statement": "陈述1", "reason": "不可归因", "attributed": 0},
                {"statement": "陈述2", "reason": "不可归因", "attributed": 0},
                {"statement": "陈述3", "reason": "可归因", "attributed": 1}
            ]
        }'''

        result = LLMRAGContextRecall.process_response(response)

        assert round(result.score, 1) == 3.3  # 1/3 * 10 = 3.33
        assert result.status is True  # True = bad/fail
        assert any("QUALITY_BAD" in label for label in result.label)


def _judge(monkeypatch, metric, reply_for):
    """用 reply_for(提示词) 代替判官，每次调用计 15 个 token；返回调用记录"""
    calls = []

    def send(cls, messages):
        calls.append(messages[0]["content"])
        return LLMCallResult(content=reply_for(calls[-1]), usage=TokenUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15))

    monkeypatch.setattr(metric, "send_messages", classmethod(send))
    monkeypatch.setattr(metric, "client", object())
    monkeypatch.setattr(metric, "dynamic_config", EvaluatorLLMArgs())
    return calls


def _recall_reply(values):
    return json.dumps({"classifications": [{"statement": f"陈述{i}", "reason": "理由", "attributed": v} for i, v in enumerate(values, 1)]})


NOT_AN_OBJECT = ['null', '"ok"', '8', 'true', 'Sorry, I cannot judge this.']
NOT_A_VERDICT = [None, 2, -1, 0.5, "yes", "", "1.5", [1], {"value": 1}]
UNREADABLE_REPLIES = [
    *[(LLMRAGContextPrecision, reply) for reply in [
        *NOT_AN_OBJECT, '{}', '[]', '["true"]', '[null]', '[{"verdict": true}, {"reason": "r"}]',
        *[json.dumps({"verdict": v}) for v in NOT_A_VERDICT],
        *[json.dumps([{"verdict": True}, {"verdict": True}, {"verdict": v}]) for v in NOT_A_VERDICT],
    ]],
    *[(LLMRAGContextRecall, reply) for reply in [
        *NOT_AN_OBJECT, '{}', '[]', '{"classifications": null}', '{"classifications": {"attributed": 1}}',
        '{"classifications": ["1"]}', '{"classifications": [{"statement": "s"}]}',
        *[_recall_reply([1, 1, v]) for v in NOT_A_VERDICT],
    ]],
    *[(LLMRAGContextRelevancy, reply) for reply in [
        *NOT_AN_OBJECT, '{}', '[]', '[{"rating": 2}]',
        *[json.dumps({"rating": v}) for v in [None, 3, 5, 85, -1, 0.5, 1.5, float("nan"), True, False, "high", "3", "", [2]]],
    ]],
]


class TestUnreadableReplies:
    """读不出结论的回复是执行错误，不是通过也不是失败"""

    @pytest.mark.parametrize("metric, reply", UNREADABLE_REPLIES)
    def test_an_unreadable_reply_is_an_execution_error(self, monkeypatch, metric, reply):
        calls = _judge(monkeypatch, metric, lambda prompt: reply)

        result = metric.eval(Data(data_id="t", prompt="问题", content="答案", context=["上下文"]))

        assert result.label == ["REVIEW_EXECUTION_ERROR.ConvertJsonError"]
        assert result.score is None
        assert result.status is False
        assert result.effective_verdict == "n/a"
        assert result.not_applicable_kind == "execution_error"
        assert result.usage.total_tokens == 15
        assert len(calls) == 1  # 格式错误不重试

    def test_one_unreadable_context_leaves_the_whole_answer_unscored(self, monkeypatch):
        _judge(monkeypatch, LLMRAGContextPrecision, lambda prompt: '{"verdict": null}' if "BAD" in prompt else '{"verdict": true}')

        result = LLMRAGContextPrecision.eval(Data(data_id="t", prompt="问题", content="答案", context=["C1", "BAD", "C3"]))

        assert result.label == ["REVIEW_EXECUTION_ERROR.ConvertJsonError"]
        assert result.score is None
        assert result.usage.total_tokens == 45

    def test_tokens_are_kept_when_a_later_request_fails(self, monkeypatch):
        def reply_for(prompt):
            if "BAD" in prompt:
                raise ConnectionError("boom")
            return '{"verdict": true}'

        _judge(monkeypatch, LLMRAGContextPrecision, reply_for)
        monkeypatch.setattr("dingo.model.llm.rag.llm_rag_context_precision.time.sleep", lambda seconds: None)

        result = LLMRAGContextPrecision.eval(Data(data_id="t", prompt="问题", content="答案", context=["C1", "BAD"]))

        assert result.label == ["REVIEW_EXECUTION_ERROR.ConnectionError"]
        assert result.usage.total_tokens == 15

    @pytest.mark.parametrize("metric, good", [
        (LLMRAGContextPrecision, '{"verdict": true, "reason": "相关"}'),
        (LLMRAGContextRecall, _recall_reply([1])),
        (LLMRAGContextRelevancy, '{"rating": 2}'),
    ])
    def test_the_run_goes_on_after_a_reply_that_is_not_json(self, monkeypatch, tmp_path, metric, good):
        monkeypatch.setenv("LOCAL_DEPLOYMENT_MODE", "true")
        _judge(monkeypatch, metric, lambda prompt: "Sorry" if "BADQ" in prompt else good)
        path = tmp_path / "in.jsonl"
        path.write_text("".join(json.dumps({"q": q, "a": "answer", "c": ["c1"]}) + "\n" for q in ("BADQ", "GOODQ")))

        summary = Executor.exec_map["local"](InputArgs(**{
            "input_path": str(path),
            "output_path": str(tmp_path / "out"),
            "dataset": {"source": "local", "format": "jsonl"},
            "executor": {"max_workers": 1, "result_save": {"bad": True, "good": True, "all_labels": True}},
            "evaluator": [{
                "fields": {"prompt": "q", "content": "a", "context": "c"},
                "evals": [{"name": metric.__name__, "config": {"model": "m", "key": "k", "api_url": "http://127.0.0.1:9"}}],
            }],
        })).execute()

        assert (summary.total, summary.num_good, summary.num_bad) == (2, 2, 0)
        assert summary.num_not_applicable == 1
        assert summary.score == 100
        assert summary.to_dict()["metrics_score"]["q,a,c"]["stats"][metric.__name__]["score_average"] == 10


class TestPlainSpellingsCount:
    """意思明确的写法照常计分"""

    @pytest.mark.parametrize("yes, no", [(True, False), (1, 0), ("1", "0"), ("true", "false"), ("True", "FALSE"), (1.0, 0.0)])
    def test_verdicts(self, yes, no):
        def precision(*values):
            return LLMRAGContextPrecision.process_response([json.dumps({"verdict": v, "reason": "r"}) for v in values])

        assert (precision(no, no).score, precision(no, no).status) == (0, True)
        assert (precision(no, yes).score, precision(no, yes).status) == (5, False)
        assert precision(yes, no, yes).score == 8.33  # (1/1 + 2/3) / 2
        assert "上下文1: 不相关" in precision(no, yes).reason[0]

        # 同一个上下文的多次评估：多数决定，平票算不相关
        votes = [json.dumps([{"verdict": v, "reason": None} for v in values]) for values in ([no, no, yes], [yes, no, yes], [yes, no])]
        assert LLMRAGContextPrecision.process_response(votes).score == 5

        recall = LLMRAGContextRecall.process_response(_recall_reply([yes, no, no, no]))
        assert (recall.score, recall.status) == (2.5, True)
        assert "陈述1: 陈述1\n状态: 可归因于上下文" in recall.reason[0]
        assert "其中 1 个可归因于上下文，3 个不可归因于上下文" in recall.reason[0]
        assert LLMRAGContextRecall.process_response(_recall_reply([yes, yes, yes])).score == 10

    @pytest.mark.parametrize("rating, score, failed, reason", [
        ("0", 0, True, "不包含任何"), ("1", 5, False, "部分包含"), ("2", 10, False, "上下文包含"), (2.0, 10, False, "上下文包含"),
    ])
    def test_ratings(self, rating, score, failed, reason):
        result = LLMRAGContextRelevancy.process_response(json.dumps({"rating": rating}))

        assert (result.score, result.status) == (score, failed)
        assert reason in result.reason[0]

    def test_an_empty_classifications_list_scores_zero(self):
        result = LLMRAGContextRecall.process_response('{"classifications": []}')

        assert (result.score, result.status) == (0, True)


def _question(mark, question="问题"):
    return json.dumps({"question": question, "noncommittal": mark}, ensure_ascii=False)


# 与 "问题" 的余弦相似度依次为 1、0.6、0
EMBEDDINGS = {"问题": [1, 0], "相近": [3, 4], "无关": [0, 1]}


@pytest.fixture
def relevancy(monkeypatch):
    """用给定的回复代替判官，用 EMBEDDINGS 代替 Embedding 服务；返回 (EvalDetail, 判官调用次数, Embedding 调用次数)"""
    def create(model, input):
        embedded.append(input)
        texts = [input] if isinstance(input, str) else input
        return SimpleNamespace(data=[SimpleNamespace(embedding=EMBEDDINGS[text]) for text in texts])

    embedded = []
    client = SimpleNamespace(embeddings=SimpleNamespace(create=create))
    monkeypatch.setattr(LLMRAGAnswerRelevancy, "embedding_model", {"model_name": "e", "client": client})
    monkeypatch.setattr(LLMRAGAnswerRelevancy, "strictness", 3)

    def run(*replies, **config):
        embedded.clear()
        left = iter(replies)
        calls = _judge(monkeypatch, LLMRAGAnswerRelevancy, lambda prompt: next(left))
        monkeypatch.setattr(LLMRAGAnswerRelevancy, "dynamic_config", EvaluatorLLMArgs(**config))
        result = LLMRAGAnswerRelevancy.eval(Data(data_id="t", prompt="问题", content="答案"))
        return result, len(calls), len(embedded)

    return run


class TestAnswerRelevancy:
    """测试 Answer Relevancy 指标"""

    @pytest.mark.parametrize("no", [0, False, 0.0, "0", "false", "False"])
    def test_a_committed_answer_is_scored_by_similarity(self, relevancy, no):
        result, _, _ = relevancy(*[_question(no)] * 3)

        assert (result.score, result.status) == (10, False)
        assert result.label == ["QUALITY_GOOD.ANSWER_RELEVANCY_PASS"]
        assert "(不置可否的回答)" not in result.reason[0]
        assert "是否所有回答都不置可否: 否" in result.reason[0]
        assert result.usage.total_tokens == 45

        result, _, _ = relevancy(_question(no), _question(no, "相近"), _question(no, "无关"))
        assert result.score == pytest.approx(5.33, abs=0.005)  # (1 + 0.6 + 0) / 3

        result, _, _ = relevancy(_question(no, "相近"), _question(no, "无关"), _question(no, "无关"))
        assert result.score == pytest.approx(2)  # 明确但答非所问
        assert result.label == ["QUALITY_BAD.ANSWER_RELEVANCY_FAIL"]

    @pytest.mark.parametrize("yes", [1, True, 1.0, "1", "true", "True"])
    def test_an_evasive_answer_scores_zero(self, relevancy, yes):
        result, _, _ = relevancy(*[_question(yes)] * 3)

        assert (result.score, result.status) == (0, True)
        assert result.label == ["QUALITY_BAD.ANSWER_RELEVANCY_FAIL"]
        assert result.reason[0].count("(不置可否的回答)") == 3
        assert "是否所有回答都不置可否: 是" in result.reason[0]

    @pytest.mark.parametrize("yes, no", [(1, 0), (True, False), ("1", "0"), ("true", "false")])
    def test_one_evasive_reply_of_three_keeps_the_score(self, relevancy, yes, no):
        result, _, _ = relevancy(_question(no), _question(yes), _question(no))

        assert (result.score, result.status) == (10, False)
        assert result.reason[0].count("(不置可否的回答)") == 1
        assert "生成的问题2: 问题(不置可否的回答)" in result.reason[0]

    @pytest.mark.parametrize("position", [0, 1, 2])
    @pytest.mark.parametrize("reply", [
        '{}', '[]', 'null', '"ok"', '8', '{"question": "问题"}', '{"noncommittal": 0}',
        *[_question(mark) for mark in (None, 2, -1, 0.5, "yes", "", [1], {"value": 0})],
        *[_question(0, question) for question in ("", "  ", None, 5, ["问题"])],
    ])
    def test_one_unreadable_reply_is_an_execution_error(self, relevancy, reply, position):
        replies = [_question(0)] * 3
        replies[position] = reply
        result, _, embedded = relevancy(*replies)

        assert result.label == ["REVIEW_EXECUTION_ERROR.ConvertJsonError"]
        assert result.score is None
        assert result.status is False
        assert result.effective_verdict == "n/a"
        assert result.not_applicable_kind == "execution_error"
        assert f"item {position + 1} has no" in result.reason[0]
        assert result.usage.total_tokens == 45
        assert embedded == 0

    @pytest.mark.parametrize("reply", ['{}', '{"noncommittal": 0}', _question("0", "")])
    def test_no_question_at_all_is_not_a_bad_answer(self, relevancy, reply):
        result, _, _ = relevancy(reply, reply, reply)

        assert result.label == ["REVIEW_EXECUTION_ERROR.ConvertJsonError"]
        assert result.score is None

    @pytest.mark.parametrize("replies", [['{"noncommittal": 1}'] * 3, [_question("1"), _question("1", ""), _question("1")]])
    def test_an_evasive_answer_needs_no_question(self, relevancy, replies):
        result, _, embedded = relevancy(*replies)

        assert (result.score, result.status) == (0, True)
        assert result.label == ["QUALITY_BAD.ANSWER_RELEVANCY_FAIL"]
        assert embedded == 0

    def test_strictness_counts_from_the_first_record_and_does_not_stay(self, relevancy):
        replies = [_question(0)] * 6

        assert [relevancy(*replies, **config)[1] for config in ({"strictness": 5}, {"strictness": 5}, {}, {"strictness": 1})] == [5, 5, 3, 1]


class TestContextRelevancy:
    """测试上下文相关性评估"""

    def test_process_response_high_relevancy(self):
        """测试高相关性响应"""
        response = '''{
            "rating": 2
        }'''

        result = LLMRAGContextRelevancy.process_response(response)

        assert result.score == 10.0  # rating 2 -> score 10
        assert result.status is False  # False = good/pass
        assert any("QUALITY_GOOD" in label for label in result.label)

    def test_process_response_medium_relevancy(self):
        """测试中等相关性响应"""
        response = '''{
            "rating": 1
        }'''

        result = LLMRAGContextRelevancy.process_response(response)

        assert result.score == 5.0  # rating 1 -> score 5
        assert result.status is False  # 5分达到阈值

    def test_process_response_low_relevancy(self):
        """测试低相关性响应"""
        response = '''{
            "rating": 0
        }'''

        result = LLMRAGContextRelevancy.process_response(response)

        assert result.score == 0.0  # rating 0 -> score 0
        assert result.status is True  # True = bad/fail
        assert any("QUALITY_BAD" in label for label in result.label)


class TestIntegration:
    """集成测试（使用 mock）"""

    @patch('dingo.model.llm.base_openai.BaseOpenAI.send_messages')
    @patch('dingo.model.llm.base_openai.BaseOpenAI.create_client')
    def test_faithfulness_end_to_end(self, mock_create_client, mock_send_messages):
        """测试忠实度端到端评估"""
        # Mock 客户端创建
        mock_create_client.return_value = None
        # Mock LLM 响应 - 使用正确的格式
        mock_send_messages.return_value = '''{
            "statements": [
                {"statement": "Python是一种编程语言", "reason": "上下文支持", "verdict": 1}
            ],
            "score": 8
        }'''

        data = Data(
            data_id="test_integration",
            prompt="Python是什么？",
            content="Python是一种编程语言。",
            context=["Python是由Guido创建的编程语言。"]
        )

        result = LLMRAGFaithfulness.eval(data)

        assert result.score == 10  # 1/1 * 10，不采用判官写的 8
        assert result.status is False  # False = good/pass
        assert mock_send_messages.called

    @patch('dingo.model.llm.base_openai.BaseOpenAI.send_messages')
    @patch('dingo.model.llm.base_openai.BaseOpenAI.create_client')
    def test_context_relevancy_end_to_end(self, mock_create_client, mock_send_messages):
        """测试上下文相关性端到端评估"""
        # Mock 客户端创建
        mock_create_client.return_value = None
        # Mock LLM 响应 - 使用正确的格式
        mock_send_messages.return_value = '{"rating": 1}'  # rating 1 -> score 5

        data = Data(
            data_id="test_integration_3",
            prompt="深度学习的应用？",
            context=[
                "深度学习用于图像识别。",
                "区块链是分布式技术。"
            ]
        )

        result = LLMRAGContextRelevancy.eval(data)

        assert result.score == 5.0  # rating 1 映射到 5.0
        assert result.status is False  # False = good/pass (阈值是5，5>=5)
        assert mock_send_messages.called


class TestEdgeCases:
    """边界情况测试"""

    def test_empty_context_list(self):
        """测试空上下文列表"""
        data = Data(
            data_id="test_edge_1",
            prompt="测试问题",
            content="测试答案",
            context=[]
        )

        # 空上下文应该抛出异常或返回错误
        with pytest.raises((ValueError, AttributeError, Exception)):
            LLMRAGFaithfulness.build_messages(data)

    def test_invalid_json_response(self):
        """测试无效的JSON响应"""
        invalid_response = "这不是JSON格式"

        with pytest.raises(Exception):  # ConvertJsonError
            LLMRAGFaithfulness.process_response(invalid_response)

    def test_missing_score_in_response(self):
        """测试响应中缺少score字段（会使用默认值0）"""
        response = '''{
            "statements": []
        }'''

        result = LLMRAGFaithfulness.process_response(response)

        # 当缺少 score 字段时，会使用默认分数 0
        assert result.score == 0
        assert result.status is True  # True = bad/fail (因为分数为0)

    def test_context_relevancy_invalid_rating(self):
        """测试无效的rating值"""
        response = '''{
            "rating": 5
        }'''

        # rating 只能是 0、1 或 2；(5/2)*10 = 25 超出了 0-10 的范围
        with pytest.raises(ConvertJsonError):
            LLMRAGContextRelevancy.process_response(response)


# 使用 pytest 命令运行测试，而不是直接运行此文件
# pytest test/scripts/model/llm/test_rag_metrics.py -v
