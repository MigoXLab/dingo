"""
英文 HTML 提取对比：判官收到网页和两份提取结果，且不沿用中文版的客户端

pytest test/scripts/model/llm/test_llm_html_extract_compare_en.py -v
"""

import pytest

from dingo.config.input_args import EvaluatorLLMArgs
from dingo.io import Data
from dingo.model.llm.compare.llm_html_extract_compare import LLMHtmlExtractCompare
from dingo.model.llm.compare.llm_html_extract_compare_en import LLMHtmlExtractCompareEn

HTML = "<table><tr><td>{price}</td></tr></table>"


@pytest.mark.parametrize("fields", [
    {"raw_data": {"magic_md": "text of A {1}", "content": "text of B"}},
    {"prompt": "text of A {1}", "reference": "text of B"},
])
def test_judge_receives_the_page_and_both_extractions(fields):
    (message,) = LLMHtmlExtractCompareEn.build_messages(Data(data_id="1", content=HTML, **fields))
    request = message["content"]
    assert message["role"] == "user"
    page, tool_a, tool_b = (request.index(text) for text in (HTML, "text of A {1}", "text of B"))
    assert request.index("### Original HTML Code:") < page < request.index("### Tool A's Extracted Markdown:") < tool_a
    assert tool_a < request.index("### Tool B's Extracted Markdown:") < tool_b
    assert '{\n    "score": [0|1|2],' in request
    assert "你" not in request


def test_missing_extraction_names_this_evaluator():
    with pytest.raises(ValueError, match="^LLMHtmlExtractCompareEn requires Tool A and Tool B"):
        LLMHtmlExtractCompareEn.build_messages(Data(data_id="1", content=HTML, prompt="text of A"))


def test_each_language_uses_its_own_client(monkeypatch):
    zh, en = LLMHtmlExtractCompare, LLMHtmlExtractCompareEn
    monkeypatch.setattr(zh, "client", None)
    monkeypatch.setattr(zh, "dynamic_config", EvaluatorLLMArgs(key="k", api_url="http://zh.test/v1", model="m"))
    zh.create_client()
    assert en.client is None

    monkeypatch.setattr(en, "client", None)  # 测试后恢复
    monkeypatch.setattr(en, "dynamic_config", EvaluatorLLMArgs(key="k", api_url="http://en.test/v1", model="m"))
    en.create_client()
    assert "en.test" in str(en.client.base_url)
    assert "zh.test" in str(zh.client.base_url)
