"""Tests for the multi_turn_dialog converter."""

import pytest

from dingo.config import InputArgs
from dingo.data.converter import BaseConverter


def convert(messages):
    input_args = InputArgs(
        input_path="unused.jsonl",
        dataset={"format": "multi_turn_dialog"},
        executor={"multi_turn_mode": "all"},
        evaluator=[{"fields": {"content": "messages"}, "evals": []}],
    )
    convertor = BaseConverter.converters["multi_turn_dialog"].convertor(input_args)
    return next(convertor({"messages": messages})).messages


@pytest.mark.parametrize(
    "messages",
    [
        [
            {"role": "user", "content": "Hi"},
            {"role": "assistant", "content": "Hello"},
            {"role": "user", "content": "Bye"},
            {"role": "assistant", "content": "Ciao"},
        ],
        [{"user": "Hi", "bot": "Hello"}, {"user": "Bye", "bot": "Ciao"}],
    ],
    ids=["role_content", "user_bot"],
)
def test_both_formats_give_the_same_dialog(messages):
    assert convert(messages) == (
        "user: Hi\n\nassistant: Hello\n\nuser: Bye\n\nassistant: Ciao"
    )


def test_unanswered_message_has_no_empty_reply():
    messages = [
        {"role": "user", "content": "Hi"},
        {"role": "user", "content": "Anyone there?"},
    ]
    assert convert(messages) == "user: Hi\n\nuser: Anyone there?"


def test_empty_message_is_kept():
    messages = [
        {"role": "user", "content": "Hi"},
        {"role": "assistant", "content": ""},
    ]
    assert convert(messages) == "user: Hi\n\nassistant: "
