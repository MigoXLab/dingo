"""An evaluator that fails to run must not save its own failure as a finding or as a pass."""

import asyncio
import json

import pytest

from dingo.config import InputArgs
from dingo.config.input_args import EvaluatorLLMArgs
from dingo.exec import LocalExecutor
from dingo.io import Data
from dingo.model.llm.agent.agent_article_fact_checker import ArticleFactChecker
from dingo.model.llm.agent.agent_fact_check import AgentFactCheck
from dingo.model.llm.agent.agent_hallucination import AgentHallucination
from dingo.model.llm.agent.agent_wrapper import AgentWrapper
from dingo.model.llm.agent.base_agent import BaseAgent
from dingo.model.llm.agent.tools.claims_extractor import ClaimsExtractor
from dingo.model.llm.base_openai import BaseOpenAI
from dingo.model.llm.instruction_quality.llm_instruction_clarity import LLMInstructionClarity
from dingo.model.llm.instruction_quality.llm_task_difficulty import LLMTaskDifficulty
from dingo.model.llm.llm_factcheck_public import LLMFactCheckPublic
from dingo.model.llm.llm_hallucination import LLMHallucination
from dingo.model.rule.rule_hallucination_hhem import RuleHallucinationHHEM

DATA = Data(prompt="q", content="Paris is in Italy.")
WITH_CONTEXT = Data(prompt="q", content="Paris is in Italy.", context=["Paris is in France."])
CONFIG = {"key": "k", "api_url": "http://127.0.0.1:1", "model": "m"}
CLAIMS = '["Paris is in Italy."]'


class PlanFails(BaseAgent):
    @classmethod
    def plan_execution(cls, input_data):
        raise KeyError("plan")


class AggregationFails(BaseAgent):
    @classmethod
    def plan_execution(cls, input_data):
        return []

    @classmethod
    def aggregate_results(cls, input_data, results):
        raise IndexError("aggregate")


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """No client, no waiting, and a fresh config on each evaluator."""
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    monkeypatch.setattr(BaseOpenAI, "create_client", classmethod(lambda cls: None))
    for evaluator in (
        LLMFactCheckPublic, LLMTaskDifficulty, LLMInstructionClarity, LLMHallucination,
        AgentFactCheck, AgentHallucination, ArticleFactChecker, PlanFails, AggregationFails,
    ):
        monkeypatch.setattr(evaluator, "dynamic_config", EvaluatorLLMArgs(**CONFIG, agent_config={"save_artifacts": False}))


@pytest.fixture
def replies(monkeypatch):
    """Let the provider answer with the given replies; an exception is raised instead."""
    def use(*queue):
        queue, calls = list(queue), []

        def send(cls, messages):
            calls.append(messages)
            reply = queue.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply

        monkeypatch.setattr(BaseOpenAI, "send_messages", classmethod(send))
        return calls

    return use


def langchain_agent(monkeypatch, invoke):
    """Run AgentFactCheck through the real AgentWrapper with a stub agent."""
    agent = type("StubAgent", (), {"invoke": lambda self, *args: invoke()})()
    monkeypatch.setattr(BaseAgent, "_check_langchain_available", classmethod(lambda cls: True))
    monkeypatch.setattr(BaseAgent, "get_langchain_tools", classmethod(lambda cls: []))
    monkeypatch.setattr(BaseAgent, "get_langchain_llm", classmethod(lambda cls: None))
    monkeypatch.setattr(AgentWrapper, "create_agent", staticmethod(lambda **kwargs: agent))


def raises(error):
    def call(*args, **kwargs):
        raise error
    return call


def assert_execution_error(result, metric, name):
    assert {
        "metric": result.metric, "status": result.status, "applicable": result.applicable,
        "kind": result.not_applicable_kind, "label": result.label, "score": result.score,
    } == {
        "metric": metric, "status": False, "applicable": False,
        "kind": "execution_error", "label": [f"REVIEW_EXECUTION_ERROR.{name}"], "score": None,
    }
    assert result.reason and result.reason[0]


@pytest.mark.parametrize("queue, name", [
    ([TimeoutError("timed out")], "TimeoutError"),
    (["not json"], "ValueError"),
    ([CLAIMS, TimeoutError("timed out")], "TimeoutError"),
    ([CLAIMS, "not json"], "ValueError"),
    ([CLAIMS, "[]"], "ValueError"),  # claims found, but no verdict on any of them
])
def test_fact_check_public(replies, queue, name):
    replies(*queue)
    assert_execution_error(LLMFactCheckPublic.eval(DATA), "LLMFactCheckPublic", name)


@pytest.mark.parametrize("evaluator, score_field", [(LLMTaskDifficulty, "difficulty_score"), (LLMInstructionClarity, "score")])
@pytest.mark.parametrize("reply", ["not json", "[8]", '{"%s": "eight"}'])
def test_unusable_reply_in_instruction_quality(replies, evaluator, score_field, reply):
    calls = replies(reply.replace("%s", score_field))
    assert_execution_error(evaluator.eval(DATA), evaluator.__name__, "ConvertJsonError")
    assert len(calls) == 1  # an unusable reply is not asked for again, as before


def test_hhem_inference_failure(monkeypatch):
    monkeypatch.setattr(RuleHallucinationHHEM, "load_model", classmethod(lambda cls: None))
    monkeypatch.setattr(RuleHallucinationHHEM, "_support_prob", classmethod(raises(RuntimeError("out of memory"))))
    assert_execution_error(RuleHallucinationHHEM.eval(WITH_CONTEXT), "RuleHallucinationHHEM", "RuntimeError")


@pytest.mark.parametrize("agent, name", [(PlanFails, "KeyError"), (AggregationFails, "IndexError")])
def test_custom_agent_without_langchain(agent, name):
    assert_execution_error(agent.eval(DATA), agent.__name__, name)


def test_agent_fact_check_without_langchain_installed(monkeypatch):
    monkeypatch.setattr(BaseAgent, "_check_langchain_available", classmethod(lambda cls: False))
    assert_execution_error(AgentFactCheck.eval(DATA), "AgentFactCheck", "DEPENDENCY_MISSING")


@pytest.mark.parametrize("error", [ImportError("langchain_openai"), ValueError("no key")])
def test_agent_fact_check_setup_failure(monkeypatch, error):
    langchain_agent(monkeypatch, invoke=lambda: None)
    monkeypatch.setattr(BaseAgent, "get_langchain_llm", classmethod(raises(error)))
    assert_execution_error(AgentFactCheck.eval(DATA), "AgentFactCheck", type(error).__name__)


def test_agent_fact_check_provider_timeout(monkeypatch):
    langchain_agent(monkeypatch, invoke=raises(TimeoutError("timed out")))
    assert_execution_error(AgentFactCheck.eval(DATA), "AgentFactCheck", "TimeoutError")


def test_agent_fact_check_empty_output(monkeypatch):
    langchain_agent(monkeypatch, invoke=lambda: {"messages": []})
    assert_execution_error(AgentFactCheck.eval(DATA), "AgentFactCheck", "AGENT_ERROR")


# Before, a failed claim extraction was saved as QUALITY_GOOD, "no factual claims".
@pytest.mark.parametrize("reply, name", [
    (TimeoutError("timed out"), "TimeoutError"),
    ("not json", "ConvertJsonError"),
    ('{"claims": "Paris"}', "ConvertJsonError"),
])
def test_agent_hallucination_claim_extraction(replies, reply, name):
    replies(reply)
    assert_execution_error(AgentHallucination.eval(DATA), "AgentHallucination", name)


FAILED = {"success": False, "error": "rate limit"}
EMPTY = {"success": True, "answer": "", "results": []}


@pytest.mark.parametrize("searches", [[FAILED, FAILED], [FAILED, EMPTY]])
def test_agent_hallucination_failed_search(replies, monkeypatch, searches):
    replies('{"claims": ["a", "b"]}')
    monkeypatch.setattr(AgentHallucination, "execute_tool", classmethod(lambda cls, name, query: searches["ab".index(query)]))
    assert_execution_error(AgentHallucination.eval(DATA), "AgentHallucination", "NO_WEB_CONTEXT")


def test_agent_hallucination_delegation_failure(monkeypatch):
    monkeypatch.setattr(LLMHallucination, "eval", classmethod(raises(TypeError("bad input"))))
    assert_execution_error(AgentHallucination.eval(WITH_CONTEXT), "AgentHallucination", "TypeError")


def test_article_fact_checker_claim_extraction_failure(monkeypatch):
    monkeypatch.setattr(ClaimsExtractor, "config", ClaimsExtractor.config)
    monkeypatch.setattr(ClaimsExtractor, "execute", classmethod(lambda cls, text: {"success": False, "error": "Request timed out"}))
    assert_execution_error(ArticleFactChecker.eval(DATA), "ArticleFactChecker", "AGENT_ERROR")


def test_article_fact_checker_overall_timeout(monkeypatch):
    async def slow(cls, *args):
        await asyncio.sleep(30)

    monkeypatch.setattr(ArticleFactChecker, "_async_eval", classmethod(slow))
    monkeypatch.setattr(ArticleFactChecker, "_get_overall_timeout", classmethod(lambda cls: 0.01))
    assert_execution_error(ArticleFactChecker.eval(DATA), "ArticleFactChecker", "AGENT_OVERALL_TIMEOUT")


# --- Real findings keep their status, label and score ---


@pytest.mark.parametrize("verdicts, status, label", [
    (["true"], False, "QUALITY_GOOD.FACTUALITY_CHECK_PASSED"),
    (["false"], True, "QUALITY_BAD_FACTUALITY.FACTUALITY_CHECK_FAILED"),
    (["unsure"], True, "QUALITY_BAD_FACTUALITY.FACTUALITY_CHECK_FAILED"),
])
def test_fact_check_public_verdicts(replies, verdicts, status, label):
    replies(CLAIMS, json.dumps([{"claim": "c", "answer": answer} for answer in verdicts]))
    result = LLMFactCheckPublic.eval(DATA)
    assert (result.status, result.applicable, result.label) == (status, True, [label])


def test_fact_check_public_without_claims_still_passes(replies):
    replies("[]")
    result = LLMFactCheckPublic.eval(DATA)
    assert (result.status, result.applicable, result.reason) == (False, True, ["No factual claims found"])


@pytest.mark.parametrize("evaluator, reply, config, expected", [
    (LLMInstructionClarity, {"score": 8}, {}, (False, 8.0, "QUALITY_GOOD.INSTRUCTION_CLARITY_PASS")),
    (LLMInstructionClarity, {"score": 0}, {}, (True, 0.0, "QUALITY_BAD.INSTRUCTION_CLARITY_FAIL")),
    (LLMTaskDifficulty, {"difficulty_score": 5, "difficulty_level": "Medium"}, {}, (False, 5.0, "TASK_DIFFICULTY.MEDIUM")),
    (LLMTaskDifficulty, {"difficulty_score": 2}, {"min_difficulty": 3}, (True, 2.0, "QUALITY_BAD.TASK_TOO_EASY")),
])
def test_instruction_quality_verdicts(replies, monkeypatch, evaluator, reply, config, expected):
    monkeypatch.setattr(evaluator, "dynamic_config", EvaluatorLLMArgs(**CONFIG, **config))
    replies(json.dumps(reply))
    result = evaluator.eval(DATA)
    assert (result.status, result.score, *result.label) == expected
    assert result.applicable is True


@pytest.mark.parametrize("support, status, label", [
    (0.9, False, "QUALITY_GOOD.NO_HALLUCINATION"),
    (0.1, True, "QUALITY_BAD_HALLUCINATION.HALLUCINATION_DETECTED"),
])
def test_hhem_verdicts(monkeypatch, support, status, label):
    monkeypatch.setattr(RuleHallucinationHHEM, "load_model", classmethod(lambda cls: None))
    monkeypatch.setattr(RuleHallucinationHHEM, "_support_prob", classmethod(lambda cls, context, claim: support))
    result = RuleHallucinationHHEM.eval(WITH_CONTEXT)
    assert (result.status, result.applicable, result.label) == (status, True, [label])
    assert result.score == pytest.approx(1 - support)


def test_hhem_missing_context_is_still_an_issue():
    result = RuleHallucinationHHEM.eval(DATA)
    assert (result.status, result.applicable, result.label) == (True, True, ["QUALITY_BAD_HALLUCINATION.MISSING_CONTEXT"])


@pytest.mark.parametrize("answer, status, label", [("NO", False, "QUALITY_GOOD"), ("YES", True, "QUALITY_BAD_HALLUCINATION")])
def test_agent_fact_check_verdicts(monkeypatch, answer, status, label):
    message = type("AIMessage", (), {"content": f"HALLUCINATION_DETECTED: {answer}"})()
    langchain_agent(monkeypatch, invoke=lambda: {"messages": [message]})
    result = AgentFactCheck.eval(DATA)
    assert (result.status, result.applicable, result.label) == (status, True, [label])


@pytest.mark.parametrize("reply", ['{"claims": []}', "[]"])
def test_agent_hallucination_without_claims_still_passes(replies, reply):
    replies(reply)
    result = AgentHallucination.eval(DATA)
    assert (result.status, result.applicable, result.label) == (False, True, ["QUALITY_GOOD"])


# The prompt asks for "ONLY a JSON array", so the claims can also come without the "claims" key.
@pytest.mark.parametrize("reply", ['{"claims": ["a", "b"]}', '["a", "b"]'])
def test_agent_hallucination_searches_that_find_nothing_are_still_an_issue(replies, monkeypatch, reply):
    replies(reply)
    monkeypatch.setattr(AgentHallucination, "execute_tool", classmethod(lambda cls, name, query: EMPTY))
    result = AgentHallucination.eval(DATA)
    assert (result.status, result.applicable, result.label) == (True, True, ["QUALITY_BAD_NO_WEB_CONTEXT"])


# --- What an ordinary run reports ---


@pytest.mark.parametrize("result_save, saved_files", [
    ({}, []),
    ({"good": True}, ["QUALITY_GOOD/INSTRUCTION_CLARITY_PASS.jsonl", "REVIEW_EXECUTION_ERROR/ConvertJsonError.jsonl"]),
])
def test_run_with_one_scored_and_one_failed_record(replies, monkeypatch, tmp_path, result_save, saved_files):
    monkeypatch.setenv("LOCAL_DEPLOYMENT_MODE", "true")
    monkeypatch.setattr(BaseOpenAI, "send_messages", classmethod(
        lambda cls, messages: '{"score": 8}' if "good record" in str(messages) else "not json"
    ))
    source = tmp_path / "input.jsonl"
    source.write_text('{"content": "good record"}\n{"content": "other"}\n', encoding="utf-8")
    summary = LocalExecutor(InputArgs(
        input_path=str(source),
        output_path=str(tmp_path / "run"),
        dataset={"source": "local", "format": "jsonl"},
        executor={"max_workers": 1, "result_save": result_save},
        evaluator=[{"fields": {"content": "content"}, "evals": [{"name": "LLMInstructionClarity", "config": CONFIG}]}],
    )).execute()

    # By hand: one record judged, with 8 of 10 points, and it passed. The other has no judgement.
    # As an issue with score 0 it gave a summary score of 50 and an average of (8 + 0) / 2 = 4.
    assert (summary.score, summary.num_good, summary.num_bad, summary.num_not_applicable) == (100.0, 2, 0, 1)
    if result_save:  # scores are only collected from the results that are saved
        assert summary.metrics_score_stats["content"]["LLMInstructionClarity"]["score_average"] == 8.0
    field_dir = tmp_path / "run" / "content"
    assert sorted(str(path.relative_to(field_dir)) for path in field_dir.rglob("*.jsonl")) == saved_files
