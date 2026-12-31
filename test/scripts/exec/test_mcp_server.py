import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

from dingo.exec import Executor
from dingo.model.llm.text_quality.llm_text_repeat import LLMTextRepeat

# mcp_server.py is a standalone script, not part of the installed package.
_spec = importlib.util.spec_from_file_location("mcp_server", Path(__file__).resolve().parents[3] / "mcp_server.py")
mcp_server = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mcp_server)


@pytest.fixture
def run_llm(tmp_path, monkeypatch):
    """Run an LLM evaluation through a fake executor and return the evaluators it was given."""
    seen = {}

    class FakeExecutor:
        def __init__(self, input_args):
            seen["evals"] = input_args.evaluator[0].evals

        def execute(self):
            return SimpleNamespace(output_path=str(tmp_path))

    monkeypatch.setitem(Executor.exec_map, "local", FakeExecutor)
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    path = tmp_path / "in.jsonl"
    path.write_text('{"content": "hello"}\n', encoding="utf-8")

    def run(name, **kwargs):
        kwargs["output_dir"] = str(tmp_path / "out")
        mcp_server._run_dingo_evaluation_internal(str(path), "llm", name, kwargs)
        return seen["evals"]

    return run


# LLMKeywordMatcher has no prompt attribute and builds its messages itself
@pytest.mark.parametrize("name", ["LLMTextRepeat", "LLMKeywordMatcher"])
def test_llm_evaluation_uses_the_named_llm(run_llm, name):
    evals = run_llm(name)
    assert [item.name for item in evals] == [name]
    assert evals[0].config.key == "test-key"


def test_llm_evaluation_without_any_config_uses_the_named_llm(run_llm, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY")
    assert [item.name for item in run_llm("LLMKeywordMatcher")] == ["LLMKeywordMatcher"]


def test_llm_evaluation_uses_names_in_prompt_list(run_llm):
    config = {"prompt_list": ["LLMTextRepeat"], "llm_config": {"LLMTextRepeat": {"key": "my-key"}}}
    evals = run_llm("", custom_config=config)
    assert [(item.name, item.config.key) for item in evals] == [("LLMTextRepeat", "my-key")]


def test_llm_given_by_name_and_by_prompt_runs_once(run_llm):
    evals = run_llm("LLMTextRepeat", custom_config={"prompt_list": [LLMTextRepeat.prompt]})
    assert [item.name for item in evals] == ["LLMTextRepeat"]


@pytest.mark.parametrize(
    "config",
    [
        "examples/mcp/config_api_llm.json",
        "examples/mcp/config_self_deployed_llm.json",
        '{"prompt_list": ["LLMTextRepeat"], "llm_config": {"LLMTextRepeat": {"key": "enter your key"}}}',
    ],
)
def test_llm_evaluation_accepts_a_config_path_or_json_string(run_llm, config):
    evals = run_llm("", custom_config=config)
    assert [item.name for item in evals] == ["LLMTextRepeat"]
    assert evals[0].config.key.startswith("enter your key")


def test_llm_evaluation_without_a_known_llm_is_an_error(run_llm):
    with pytest.raises(ValueError, match="No LLM evaluator found for \\['PromptRepeat'\\]"):
        run_llm("", custom_config={"prompt_list": ["PromptRepeat"]})


def test_empty_entries_in_prompt_list_are_skipped(run_llm):
    evals = run_llm("", custom_config={"prompt_list": [None, "LLMTextRepeat"]})
    assert [item.name for item in evals] == ["LLMTextRepeat"]
    with pytest.raises(ValueError, match="No LLM evaluator found"):
        run_llm("", custom_config={"prompt_list": [None]})
