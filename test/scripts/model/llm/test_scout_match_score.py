"""A scout dimension present but missing its score is unscored, not a zero.

``_calculate_match_score`` read each dimension's score with ``.get("score", 0.0)``.
A dimension object the judge returned WITHOUT a numeric score was therefore
counted as 0.0 while keeping its full weight, dragging the weighted match score
down and demoting qualified targets a tier. The code already meant to skip such
dimensions (``if sub_score is not None``), but the 0.0 default defeated that for
a missing key, and a string score raised ``TypeError`` outright. A dimension
without a usable numeric score is now excluded from the weighted average.

    pytest test/scripts/model/llm/test_scout_match_score.py -v
"""

import pytest

from dingo.model.llm.llm_scout import SCORE_WEIGHTS, TIER_THRESHOLDS, LLMScout

_FOUR_AT_08 = {
    "risk_alignment": {"score": 0.8},
    "career_stage_fit": {"score": 0.8},
    "location_match": {"score": 0.8},
    "financial_health": {"score": 0.8},
}


def _with_skill_match(value):
    """Full breakdown; skill_match's dimension object carries `value` (or none)."""
    sb = dict(_FOUR_AT_08)
    if value is _MISSING:
        sb["skill_match"] = {"matched_skills": [], "reasoning": "present, no score"}
    else:
        sb["skill_match"] = {"score": value}
    return sb


_MISSING = object()


def test_weights_and_thresholds_behind_the_hand_checks():
    # Weights are unequal; skill_match carries 0.40 of 1.00.
    assert SCORE_WEIGHTS["skill_match"] == 0.40
    assert TIER_THRESHOLDS == {"tier1": 0.75, "tier2": 0.50}


class TestWorkedExample:
    def test_unscored_heaviest_dimension_is_excluded(self):
        # Hand check: the four scored dimensions carry weight 0.60 and all score
        # 0.8, so total_score = 0.8 * 0.60 = 0.48.
        # Bug: skill_match counts as 0.0 with weight 0.40 -> 0.48 / 1.00 = 0.48
        #      -> "Not Recommended" (below the 0.50 tier2 line).
        # Fixed: skill_match excluded -> 0.48 / 0.60 = 0.80 -> "Tier 1".
        score, tier = LLMScout._calculate_match_score(_with_skill_match(_MISSING))
        assert score == 0.80
        assert tier == "Tier 1"

    def test_real_zero_still_counts_with_its_weight(self):
        # Control: a genuine skill_match score of 0 is a real signal and must
        # keep its weight -> 0.48 / 1.00 = 0.48 -> "Not Recommended".
        # This kills a truthiness fix (`if not sub_score`) or dropping zeros.
        score, tier = LLMScout._calculate_match_score(_with_skill_match(0.0))
        assert score == 0.48
        assert tier == "Not Recommended"


class TestUsableAndUnusableScores:
    @pytest.mark.parametrize("value", [_MISSING, None, "high", "", float("nan"),
                                       float("inf"), True, False, [0.8], {"x": 1}])
    def test_unusable_score_is_excluded_not_counted_as_zero(self, value):
        # Excluded -> scored on the remaining 0.60 weight -> 0.80 / Tier 1.
        score, tier = LLMScout._calculate_match_score(_with_skill_match(value))
        assert score == 0.80
        assert tier == "Tier 1"

    @pytest.mark.parametrize("value,expected", [(0.8, 0.80), ("0.8", 0.80), (0.0, 0.48)])
    def test_usable_numeric_scores_count(self, value, expected):
        score, _ = LLMScout._calculate_match_score(_with_skill_match(value))
        assert score == expected

    def test_string_score_no_longer_raises(self):
        # Before: "0.8" hit `sub_score * weight` and raised TypeError.
        LLMScout._calculate_match_score(_with_skill_match("0.8"))

    def test_non_dict_dimension_is_excluded(self):
        sb = dict(_FOUR_AT_08)
        sb["skill_match"] = 0.8  # a bare number, not the expected object
        score, tier = LLMScout._calculate_match_score(sb)
        assert score == 0.80 and tier == "Tier 1"

    def test_all_dimensions_unscored_falls_back_to_half(self):
        score, tier = LLMScout._calculate_match_score({"skill_match": {}})
        assert score == 0.5 and tier == "Tier 2"


class TestEndToEnd:
    def _company(self, skill_value):
        return {
            "name": "ACME",
            "financial_status": "expansion",
            "financial_evidence": {"source_quotes": ["扩招"], "confidence": 0.9,
                                   "conflicting_signals": None},
            "scoring_breakdown": _with_skill_match(skill_value),
        }

    def test_process_keeps_qualified_target_in_tier1(self):
        out = LLMScout._process_scout_result({"target_companies": [self._company(_MISSING)]})
        company = out["target_companies"][0]
        # Bug: this qualified target was demoted to match 0.48 / "Not Recommended"
        # and dropped out of the Tier 1/2 report; fixed it stays Tier 1.
        assert company["match_score"] == 0.80
        assert company["tier"] == "Tier 1"

    def test_process_keeps_real_zero_demotion(self):
        out = LLMScout._process_scout_result({"target_companies": [self._company(0.0)]})
        company = out["target_companies"][0]
        assert company["match_score"] == 0.48
        assert company["tier"] == "Not Recommended"
