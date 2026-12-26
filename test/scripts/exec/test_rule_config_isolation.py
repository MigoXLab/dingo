import json
import sys
from types import ModuleType

import pytest

from dingo.config import InputArgs
from dingo.config.input_args import EvaluatorRuleArgs
from dingo.exec import Executor
from dingo.exec.local import LocalExecutor
from dingo.io import Data
from dingo.model import Model
from dingo.model.rule.base import BaseRule
from dingo.model.rule.rule_common import RuleContentShort, RuleUnsafeWords
from dingo.model.rule.rule_hallucination_hhem import RuleHallucinationHHEM

TEXT = "one two three four five six"
STRICT = {"name": "RuleContentShort", "config": {"threshold": 1000}}
PLAIN = {"name": "RuleContentShort"}
SHORT_LABEL = "QUALITY_BAD_EFFECTIVENESS.RuleContentShort"


@pytest.fixture(autouse=True)
def load_models():
    Model.load_model()


def _input_args(path, evaluator, max_workers=1):
    return InputArgs(**{
        "input_path": str(path),
        "dataset": {"source": "local", "format": "jsonl"},
        "executor": {
            "max_workers": max_workers,
            "result_save": {"bad": False, "good": False},
        },
        "evaluator": evaluator,
    })


@pytest.mark.parametrize("local_deployment", ["true", "false"])
@pytest.mark.parametrize("max_workers", [1, 4])
def test_config_applies_only_to_its_own_evaluator(
    tmp_path, monkeypatch, local_deployment, max_workers
):
    monkeypatch.setenv("LOCAL_DEPLOYMENT_MODE", local_deployment)
    path = tmp_path / "data.jsonl"
    path.write_text(
        "".join(json.dumps({"a": TEXT, "b": TEXT}) + "\n" for _ in range(6)),
        encoding="utf-8",
    )
    input_args = _input_args(path, [
        {"fields": {"content": "a"}, "evals": [STRICT]},
        {"fields": {"content": "b"}, "evals": [PLAIN]},
    ], max_workers)

    summary = Executor.exec_map["local"](input_args).execute()

    assert summary.type_count["a"] == {SHORT_LABEL: 6}
    assert not summary.type_count.get("b")


def _evaluate(executor_cls, evals, content):
    evaluator = [{"fields": {"content": "a"}, "evals": evals}]
    input_args = _input_args("unused.jsonl", evaluator)
    input_args.executor.result_save.all_labels = True
    configs = input_args.evaluator[0].evals
    args = ({"content": "a"}, "rule", {"content": content}, configs)
    if executor_cls is LocalExecutor:
        result = executor_cls(input_args).evaluate_single_data("1", *args)
    else:
        result = executor_cls(input_args).evaluate_item(*args)
    return result.eval_details["a"]


def _executors():
    yield LocalExecutor
    try:
        from dingo.exec.spark import SparkExecutor
    except ImportError:
        return
    yield SparkExecutor


@pytest.mark.parametrize("executor_cls", list(_executors()))
def test_executors_do_not_change_the_registered_rule(executor_cls):
    default = RuleContentShort.dynamic_config.model_copy(deep=True)

    details = _evaluate(executor_cls, [STRICT, PLAIN], TEXT)

    assert [detail.status for detail in details] == [True, False]
    assert [detail.metric for detail in details] == ["RuleContentShort"] * 2
    assert RuleContentShort.dynamic_config == default


def test_unsafe_words_are_not_shared_between_configs():
    pytest.importorskip("ahocorasick")

    details = _evaluate(LocalExecutor, [
        {"name": "RuleUnsafeWords", "config": {"key_list": ["apple"]}},
        {"name": "RuleUnsafeWords", "config": {"key_list": ["banana"]}},
    ], "apple and banana")

    assert [detail.reason for detail in details] == [["apple"], ["banana"]]
    assert RuleUnsafeWords._unsafe_words_list is None


def test_configured_rule_keeps_lazily_loaded_state():
    class LoadingRule(BaseRule):
        dynamic_config = EvaluatorRuleArgs(threshold=1)
        resource = None
        loads = []

        @classmethod
        def eval(cls, input_data):
            if cls.resource is None:
                cls.loads.append(cls.dynamic_config.threshold)
                cls.resource = object()

    for threshold in (2, 3, 2, 3):
        rule = Model.get_configured_rule(LoadingRule, EvaluatorRuleArgs(threshold=threshold))
        rule.eval(Data())

    assert LoadingRule.loads == [2, 3]
    assert Model.get_configured_rule(LoadingRule, None) is LoadingRule


def test_configured_rule_follows_a_changed_default():
    class DefaultRule(BaseRule):
        dynamic_config = EvaluatorRuleArgs(threshold=1, pattern="old")

    config = EvaluatorRuleArgs(threshold=2)
    assert Model.get_configured_rule(DefaultRule, config).dynamic_config.pattern == "old"

    DefaultRule.dynamic_config = EvaluatorRuleArgs(threshold=1, pattern="new")

    configured = Model.get_configured_rule(DefaultRule, config)
    assert configured.dynamic_config.pattern == "new"
    assert configured.dynamic_config.threshold == 2


def test_hhem_model_is_loaded_once_for_all_configs(monkeypatch):
    loads = []

    class Pretrained:
        @classmethod
        def from_pretrained(cls, *args, **kwargs):
            loads.append(args)
            return cls()

        def eval(self):
            return self

    transformers = ModuleType("transformers")
    transformers.AutoModelForSeq2SeqLM = Pretrained
    transformers.AutoTokenizer = Pretrained
    monkeypatch.setitem(sys.modules, "transformers", transformers)
    monkeypatch.setattr(RuleHallucinationHHEM, "model", None)
    monkeypatch.setattr(RuleHallucinationHHEM, "tokenizer", None)

    for threshold in (0.2, 0.8):
        Model.get_configured_rule(
            RuleHallucinationHHEM, EvaluatorRuleArgs(threshold=threshold)
        ).load_model()

    assert len(loads) == 2  # one model and one tokenizer
