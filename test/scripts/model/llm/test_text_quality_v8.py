import json

from dingo.model import Model
from dingo.model.llm.text_quality.llm_text_quality_v8 import LLMTextQualityV8


def test_v8_is_registered_with_garbled_character_guardrails():
    prompt = LLMTextQualityV8.prompt

    assert Model.get_llm_name_map()["LLMTextQualityV8"] is LLMTextQualityV8
    assert "strictly greater than 1%" in prompt
    assert "garbled_character_rate" in prompt
    assert "numerator, denominator, and percentage" in prompt
    assert "Awkward Wording Is Not Garbled" in prompt
    assert "Intact Web Extraction Noise" in prompt


def test_v8_response_uses_v8_metric_name():
    response = json.dumps([
        {
            "score": 0,
            "type": "Effectiveness",
            "name": "Garbled_Characters",
            "reason": "Confirmed corruption exceeds the threshold",
        }
    ])

    result = LLMTextQualityV8.process_response(response)

    assert result.metric == "LLMTextQualityV8"
    assert result.status is True
    assert result.label == ["Effectiveness.Garbled_Characters"]


CONSOLIDATED_LABELS = [
    "Formula_Missing",
    "Formula_Token_Corruption",
    "Formula_Structure_Corruption",
    "Formula_Extra_Content",
    "Table_Missing",
    "Table_Token_Corruption",
    "Table_Structure_Corruption",
    "Table_Extra_Content",
    "Code_Missing",
    "Code_Token_Corruption",
    "Code_Structure_Corruption",
    "Code_Extra_Content",
]

OBSOLETE_LABELS = [
    "Formula_Partial_Loss",
    "Formula_Unparseable",
    "Formula_Layout_Corruption",
    "Table_Unparseable",
    "Table_Partial_Loss",
    "Table_Cell_Corruption",
    "Table_Header_Corruption",
    "Table_Layout_Corruption",
    "Code_Unparseable",
    "Code_Partial_Loss",
    "Code_Layout_Corruption",
]


def test_v8_prompt_uses_consolidated_completeness_labels():
    prompt = LLMTextQualityV8.prompt

    for label in CONSOLIDATED_LABELS:
        assert f"**{label}**" in prompt
        assert f"`0 / Completeness / {label}`" in prompt
        assert f'"{label}": 0' in prompt

    for label in OBSOLETE_LABELS:
        assert label not in prompt


def test_v8_statistics_fields_match_consolidated_labels():
    expected = {
        "formula_count",
        "table_count",
        "code_count",
        "error_formula_count",
        "error_table_count",
        "error_code_count",
        *CONSOLIDATED_LABELS,
    }

    assert set(LLMTextQualityV8._statistics_fields) == expected


def test_v8_missing_label_absorbs_partial_loss():
    prompt = LLMTextQualityV8.prompt

    assert "or a meaningful component of a surviving formula" in prompt
    assert "or a meaningful portion of rows, columns, cells" in prompt
    assert "or a meaningful function, statement, declaration" in prompt
    assert "present, partially-lost structure" in prompt


def test_v8_response_accepts_consolidated_label():
    statistics = {key: 0 for key in LLMTextQualityV8._statistics_fields}
    statistics.update(
        {"table_count": 1, "error_table_count": 1, "Table_Structure_Corruption": 1}
    )
    response = json.dumps(
        {
            "statistics": statistics,
            "findings": [
                {
                    "score": 0,
                    "type": "Completeness",
                    "name": "Table_Structure_Corruption",
                    "reason": "The header is isolated from the flattened body",
                }
            ],
        }
    )

    result = LLMTextQualityV8.process_response(response)

    assert result.label == ["Completeness.Table_Structure_Corruption"]
    assert result.statistics["Table_Structure_Corruption"] == 1


def test_v8_response_rejects_obsolete_statistics_field():
    response = json.dumps(
        {
            "statistics": {"Table_Cell_Corruption": 1},
            "findings": [
                {
                    "score": 0,
                    "type": "Completeness",
                    "name": "Table_Token_Corruption",
                    "reason": "A cell unit is OCR-corrupted",
                }
            ],
        }
    )

    try:
        LLMTextQualityV8.process_response(response)
    except ValueError as exc:
        assert "unsupported fields" in str(exc)
    else:
        raise AssertionError("obsolete statistics field should be rejected")
