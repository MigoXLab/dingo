import json
import math
from types import SimpleNamespace

from dingo.io.input import Data
from dingo.model.llm.llm_search_result_relevance import (LLMSearchResultRelevance, OpenEvalSummary, RelevanceGrade, _extract_result_dois, _grade_doi_result, _normalize_doi, _parse_grade_response,
                                                         aggregate_grades, is_doi_query)


def test_normalize_doi_variants():
    assert _normalize_doi("10.1016/j.ijbiomac.2025.143529") == "10.1016/j.ijbiomac.2025.143529"
    assert _normalize_doi("https://doi.org/10.1038/NCOMMS7112") == "10.1038/ncomms7112"
    assert _normalize_doi(":10.1111/jipb.70096") == "10.1111/jipb.70096"
    assert _normalize_doi("PBPK review") == ""
    assert is_doi_query("10.1016/j.ijbiomac.2025.143529")
    assert not is_doi_query("PBPK review")


def test_extract_result_dois_from_supported_fields():
    result = {
        "doi": "https://doi.org/10.1000/ABC",
        "unique_id": "paper:10.2000/xyz",
        "locations": [{"url": "https://doi.org/10.3000/location"}],
    }
    assert _extract_result_dois(result) == [
        "10.1000/abc",
        "10.2000/xyz",
        "10.3000/location",
    ]


def test_extract_result_dois_ignores_non_list_locations():
    assert _extract_result_dois({"locations": True}) == []
    assert _extract_result_dois({"locations": 1}) == []
    assert _extract_result_dois({"locations": {"url": "https://doi.org/10.1000/test"}}) == []


def test_doi_query_uses_exact_match():
    matched = _grade_doi_result(
        "10.1016/j.ijbiomac.2025.143529",
        {"doi": "https://doi.org/10.1016/j.ijbiomac.2025.143529"},
    )
    mismatched = _grade_doi_result(
        "10.1016/j.ijbiomac.2025.143529",
        {"doi": "https://doi.org/10.3390/plants14152362"},
    )

    assert matched is not None and matched.score == 1.0
    assert mismatched is not None and mismatched.score == 0.0
    assert "DOI mismatch" in mismatched.reasoning


def test_non_doi_query_falls_back_to_llm():
    assert _grade_doi_result("PBPK相关综述", {"doi": "10.1000/test"}) is None


def test_agentic_relevance_uses_query_relevance_only(monkeypatch):
    grader = SimpleNamespace(
        grade=lambda **_: RelevanceGrade(
            score=0.4,
            query_relevance=0.9,
            result_quality=0.2,
            confidence=0.8,
        )
    )
    monkeypatch.setattr(
        LLMSearchResultRelevance,
        "_build_from_config",
        classmethod(lambda cls: grader),
    )

    detail = LLMSearchResultRelevance.eval(
        Data(
            query="中文查询",
            search_result={
                "_eval_profile": "agentic",
                "title": "相关标题",
                "chunk": "相关证据",
            },
        )
    )

    assert detail.score == 0.9
    assert detail.reason[0]["judge_overall_score"] == 0.4
    assert detail.reason[0]["score_basis"] == "query_relevance"


def test_meta_and_agentic_select_different_relevance_evidence():
    from dingo.model.llm.llm_search_result_relevance import LLMSearchResultRelevance
    result = {"abstract": "paper abstract", "chunk": "retrieved evidence"}
    assert LLMSearchResultRelevance._extract_abstract(result) == "paper abstract"
    result["_eval_profile"] = "agentic"
    assert LLMSearchResultRelevance._extract_abstract(result) == "retrieved evidence"


# --- A judge reply parsed as a dict but carrying no usable score is unusable, not 0 ---
#
# `_grade_from_dict` defaulted a missing "score" to 0.0, so a reply that parsed
# as JSON but carried no usable number was recorded as the worst relevance grade
# and counted in the open-eval mean, while a non-dict reply and a no-number
# lenient reply were (correctly) flagged as errors. A NaN score slipped through
# the clamp as a perfect 1.0. Following the lenient parser, a reply is usable
# when either "score" or "query_relevance" is a number (query_relevance standing
# in for a missing score); otherwise it now returns an error grade -- the same
# channel the file already uses -- so it is retried and excluded from the mean.

# Values that are NOT a usable number.
_NOT_A_NUMBER = [None, "nan", float("nan"), "inf", float("inf"), float("-inf"),
                 "", "high", "0.8 or 0.9", True, False, [0.9], {"value": 0.9}]
# Usable numbers (numeric strings included): (raw input, parsed float, clamped grade).
_USABLE_SCORES = [
    (0.0, 0.0, 0.0), (0.9, 0.9, 0.9), (1.0, 1.0, 1.0),
    ("0", 0.0, 0.0), ("0.75", 0.75, 0.75), ("1", 1.0, 1.0),
    (2.0, 2.0, 1.0),       # out of range is still a number -> clamped, not rejected
    (-0.5, -0.5, 0.0),
]


def _raw_reply(**fields):
    """JSON text; emits NaN/Infinity literally as a model would (json.dumps can't)."""
    parts = []
    for key, value in fields.items():
        if isinstance(value, float) and math.isnan(value):
            parts.append('"%s": NaN' % key)
        elif isinstance(value, float) and math.isinf(value):
            parts.append('"%s": %s' % (key, "Infinity" if value > 0 else "-Infinity"))
        else:
            parts.append('"%s": %s' % (key, json.dumps(value)))
    return "{" + ", ".join(parts) + "}"


def test_read_number_rejects_non_numbers():
    from dingo.model.llm.llm_search_result_relevance import _read_number
    for value in _NOT_A_NUMBER:
        assert _read_number(value) is None, value


def test_read_number_accepts_numbers_and_numeric_strings():
    from dingo.model.llm.llm_search_result_relevance import _read_number
    for value, parsed, _clamped in _USABLE_SCORES:
        assert _read_number(value) == parsed  # unclamped


def test_dict_with_no_usable_number_is_an_error_grade():
    # Neither score nor query_relevance usable -> error, not a graded 0.0.
    assert _parse_grade_response(_raw_reply(reasoning="r")).error          # both absent
    for value in _NOT_A_NUMBER:
        grade = _parse_grade_response(_raw_reply(score=value, query_relevance=value, reasoning="r"))
        assert grade.error, value
        assert grade.score == 0.0


def test_nan_score_is_not_a_perfect_grade():
    # Regression: NaN used to clamp to 1.0 (a perfect relevance score).
    grade = _parse_grade_response('{"score": NaN, "reasoning": "r"}')
    assert grade.error
    assert grade.score == 0.0


def test_query_relevance_stands_in_for_a_missing_score():
    # The agentic profile reads query_relevance; a reply with query_relevance and
    # no overall score is usable, exactly as the lenient parser treats it.
    grade = _parse_grade_response(json.dumps({"query_relevance": 0.9, "reasoning": "r"}))
    assert not grade.error
    assert grade.score == 0.9
    assert grade.query_relevance == 0.9


def test_real_zero_is_still_a_graded_zero_not_an_error():
    # Control: a genuine 0.0 verdict is a grade, not a parse error. A truthiness
    # fix (`if not score`) would wrongly flag this.
    grade = _parse_grade_response(json.dumps({"score": 0.0, "reasoning": "irrelevant"}))
    assert not grade.error
    assert grade.score == 0.0


def test_usable_scores_are_graded_and_clamped():
    for value, _parsed, clamped in _USABLE_SCORES:
        grade = _parse_grade_response(json.dumps({"score": value, "reasoning": "r"}))
        assert not grade.error, value
        assert grade.score == clamped


def test_scoreless_reply_is_excluded_from_the_mean_and_counted_as_error():
    good = _parse_grade_response(json.dumps({"score": 0.9, "reasoning": "r"}))
    scoreless = _parse_grade_response(_raw_reply(reasoning="r"))
    summary = aggregate_grades([good, scoreless])
    assert isinstance(summary, OpenEvalSummary)
    # Hand check: with the bug the scoreless 0.0 dragged the mean to 0.45 and
    # error_count stayed 0. Now only the real grade counts.
    assert summary.mean_score == 0.9
    assert summary.error_count == 1
    assert summary.graded_pairs == 2


def _eval_with_reply(monkeypatch, reply_text, profile):
    """Drive LLMSearchResultRelevance.eval with a grader that parses `reply_text`,
    exercising the real _parse_grade_response + eval path without a network call."""
    grader = SimpleNamespace(grade=lambda **_: _parse_grade_response(reply_text))
    monkeypatch.setattr(
        LLMSearchResultRelevance, "_build_from_config", classmethod(lambda cls: grader)
    )
    result = {"title": "t", "chunk": "c"}
    if profile == "agentic":
        result["_eval_profile"] = "agentic"
    return LLMSearchResultRelevance.eval(Data(query="q", search_result=result))


def test_eval_agentic_uses_query_relevance_when_score_absent(monkeypatch):
    detail = _eval_with_reply(
        monkeypatch, json.dumps({"query_relevance": 0.9, "reasoning": "r"}), "agentic"
    )
    assert detail.score == 0.9
    assert "Relevance.Error_Parse" not in detail.label


def test_eval_flags_unusable_reply_as_parse_error(monkeypatch):
    detail = _eval_with_reply(monkeypatch, _raw_reply(reasoning="r"), "meta")
    assert "Relevance.Error_Parse" in detail.label
    assert detail.status is True
