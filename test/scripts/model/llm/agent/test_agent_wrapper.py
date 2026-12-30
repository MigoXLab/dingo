"""Tests for how AgentWrapper reads tool calls from agent messages."""

import sys
from types import ModuleType, SimpleNamespace

import pytest

from dingo.model.llm.agent.agent_wrapper import AgentWrapper


class AIMessage(SimpleNamespace):
    """Stands in for langchain_core.messages.AIMessage, which CI does not install."""


class ToolMessage(SimpleNamespace):
    """Stands in for langchain_core.messages.ToolMessage."""


@pytest.fixture(autouse=True)
def langchain_messages(monkeypatch):
    messages = ModuleType("langchain_core.messages")
    messages.AIMessage, messages.ToolMessage = AIMessage, ToolMessage
    monkeypatch.setitem(sys.modules, "langchain_core", ModuleType("langchain_core"))
    monkeypatch.setitem(sys.modules, "langchain_core.messages", messages)


def _call(name, call_id):
    return {"name": name, "args": {"query": name}, "id": call_id}


def _observations(messages):
    return [(call["tool"], call["observation"]) for call in AgentWrapper._extract_tool_calls(messages)]


def test_parallel_tool_calls_get_their_own_results():
    messages = [
        AIMessage(tool_calls=[_call("tavily_search", "a"), _call("arxiv_search", "b")]),
        ToolMessage(content="web result", tool_call_id="a"),
        ToolMessage(content="paper result", tool_call_id="b"),
    ]
    expected = [("tavily_search", "web result"), ("arxiv_search", "paper result")]

    assert _observations(messages) == expected
    assert _observations([messages[0], messages[2], messages[1]]) == expected


def test_parallel_call_without_a_response_does_not_take_another_result():
    messages = [
        AIMessage(tool_calls=[_call("tavily_search", "a"), _call("arxiv_search", "b")]),
        ToolMessage(content="web result", tool_call_id="a"),
    ]

    assert _observations(messages) == [("tavily_search", "web result"), ("arxiv_search", "")]


def test_ids_reused_in_a_later_turn_keep_the_results_apart():
    messages = [
        AIMessage(tool_calls=[_call("tavily_search", "call_0")]),
        ToolMessage(content="first", tool_call_id="call_0"),
        AIMessage(tool_calls=[_call("tavily_search", "call_0")]),
        ToolMessage(content="second", tool_call_id="call_0"),
    ]

    assert _observations(messages) == [("tavily_search", "first"), ("tavily_search", "second")]


@pytest.mark.parametrize(
    ("call", "response"),
    [
        (_call("tavily_search", None), ToolMessage(content="web result", tool_call_id="a")),
        (_call("tavily_search", "a"), ToolMessage(content="web result", tool_call_id="")),
        ({"name": "tavily_search", "args": {}}, ToolMessage(content="web result", tool_call_id="a")),
    ],
)
def test_missing_ids_fall_back_to_the_next_message(call, response):
    assert _observations([AIMessage(tool_calls=[call]), response]) == [("tavily_search", "web result")]


def test_call_without_a_response_has_no_observation():
    messages = [AIMessage(tool_calls=[_call("tavily_search", "a")]), AIMessage(tool_calls=[], content="done")]

    assert _observations(messages) == [("tavily_search", "")]
