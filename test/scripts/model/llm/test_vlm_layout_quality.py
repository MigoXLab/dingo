from dingo.model.llm.vlm_layout_quality import VLMLayoutQuality


def test_error_types_become_labels():
    result = VLMLayoutQuality.process_response(
        '```json\n{"errors": ['
        '{"error_id": 1, "error_type": "检测遗漏错误", "error_location": "页眉", "suggestion": "添加边界框"}, '
        '{"error_id": 2, "error_type": "检测不准错误", "error_location": "元素8", "suggestion": "调整边界框"}'
        ']}\n```'
    )
    assert result.label == ["检测遗漏错误", "检测不准错误"]


def test_no_errors_gives_no_labels():
    assert VLMLayoutQuality.process_response('{"errors": []}').label == []
