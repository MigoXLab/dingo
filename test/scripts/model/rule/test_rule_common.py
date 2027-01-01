import pytest

from dingo.config.input_args import EvaluatorRuleArgs
from dingo.io import Data
from dingo.io.output.eval_detail import QualityLabel
from dingo.model.rule.guobiao.rule_tc609_quality import (Rule_TC609_0101_DocBasicInfoCompleteness, Rule_TC609_0102_DocContentFeatureCompleteness, Rule_TC609_0103_DocConstructionProcessCompleteness,
                                                         Rule_TC609_0104_DocApplicationCompleteness, Rule_TC609_0303_DataTimeRange, Rule_TC609_02080101_TextPerplexity)
from dingo.model.rule.guobiao.rule_tc609_quality_base import Rule_TC609_01_DocCompleteness
from dingo.model.rule.rule_common import (RuleContentNull, RuleDocFormulaRepeat, RuleDocRepeat, RuleEnterMore, RuleHeadWordRu, RuleHeadWordVi, RuleHtmlEntity, RulePIIDetection, RuleRLTestCaseValidity,
                                          RuleThinkTagIntegrity, RuleUnsafeWords, RuleWatermark)


class TestRuleDocRepeat:
    def test_codes_after_chinese_text_are_not_repetition(self):
        data = Data(data_id="1", content=" ".join(f"型号{code}" for code in ["A100", "B205", "C317", "D422", "E538", "F641", "G759", "H863"]))
        res = RuleDocRepeat.eval(data)
        assert res.status is False
        assert res.label == [QualityLabel.QUALITY_GOOD]

    def test_repeated_mixed_text_is_still_reported(self):
        data = Data(data_id="1", content="型号A100 " * 20)
        res = RuleDocRepeat.eval(data)
        assert res.status is True
        assert res.label == ["QUALITY_BAD_SIMILARITY.RuleDocRepeat"]


class TestRuleDocFormulaRepeat:
    @pytest.mark.parametrize("left, right", [("$$", "$$"), (r"\(", r"\)"), (r"\[", r"\]")])
    def test_every_formula_delimiter_is_read(self, left, right):
        repeated = RuleDocFormulaRepeat.eval(Data(data_id="1", content="we have " + left + "x + " + r"\alpha " * 8 + right))
        assert repeated.status is True
        normal = RuleDocFormulaRepeat.eval(Data(data_id="1", content=f"we have {left}x^2 + y^2 = z^2{right}"))
        assert normal.status is False

    def test_line_spacing_does_not_open_a_formula(self):
        content = r"a \\[5pt] b" + " and so on" * 5 + r" \[x^2\]"
        res = RuleDocFormulaRepeat.eval(Data(data_id="1", content=content))
        assert res.status is False

    def test_rule_doc_formula_repeat(self):
        data = Data(data_id="1",content="we are a $$x^2 + y^2 + z^2 == z^\\sqrt{4}\\dots\\dots\\dots\\dots\\dots\\dots\\dots\\dots\\dots\\dots\\dots\\dots\\dots\\dots\\dots\\dots\\dots\\dots\\dots\\dots\\dots\\dots\\dots\\dots\\dots\\dots$$ , we are a $$x^2 + y^2 = z^2$$ ")
        res = RuleDocFormulaRepeat.eval(data)
        # print(res)
        assert res.status is True
        assert res.label == ["QUALITY_BAD_SIMILARITY.RuleDocFormulaRepeat"]
        assert res.metric == "RuleDocFormulaRepeat"
        assert res.reason == ["Formula has too many consecutive repeated characters, total repeat length: 130, found 1 repeat patterns"]

    def test_requires_configured_watermarks(self, monkeypatch):
        monkeypatch.setattr(
            RuleWatermark,
            "dynamic_config",
            EvaluatorRuleArgs(key_list=[]),
        )

        with pytest.raises(
            ValueError,
            match="RuleWatermark requires non-empty dynamic_config.key_list",
        ):
            RuleWatermark.eval(Data(content="safe text"))

    def test_rule_unsafe_words(self, monkeypatch):
        data = Data(data_id="", prompt="", content="java is good\n \n \n \n hello \n \n but python is better")
        monkeypatch.setattr(RuleUnsafeWords, "_unsafe_words_list", None)
        monkeypatch.setattr(RuleUnsafeWords, "_unsafe_words_automaton", None)
        monkeypatch.setattr(
            RuleUnsafeWords,
            "dynamic_config",
            EvaluatorRuleArgs(
                key_list=["av", "b", "java"],
                refer_path=[],
            ),
        )
        tmp = RuleUnsafeWords.eval(data)
        assert tmp.status is True
        assert 'av' not in tmp.reason
        assert 'b' not in tmp.reason
        assert 'java' in tmp.reason

    def test_rule_unsafe_words_requires_configured_words(self, monkeypatch):
        monkeypatch.setattr(RuleUnsafeWords, "_unsafe_words_list", None)
        monkeypatch.setattr(RuleUnsafeWords, "_unsafe_words_automaton", None)
        monkeypatch.setattr(
            RuleUnsafeWords,
            "dynamic_config",
            EvaluatorRuleArgs(key_list=[], refer_path=[]),
        )

        with pytest.raises(
            ValueError,
            match="key_list.*refer_path",
        ):
            RuleUnsafeWords.eval(Data(content="safe text"))

    def test_rule_unsafe_words_combines_key_list_and_refer_path(
        self, monkeypatch, tmp_path
    ):
        monkeypatch.setattr(RuleUnsafeWords, "_unsafe_words_list", None)
        monkeypatch.setattr(RuleUnsafeWords, "_unsafe_words_automaton", None)
        unsafe_words_file = tmp_path / "unsafe_words.jsonl"
        unsafe_words_file.write_text(
            '{"word": "python"}\n',
            encoding="utf-8",
        )
        monkeypatch.setattr(
            RuleUnsafeWords,
            "dynamic_config",
            EvaluatorRuleArgs(
                key_list=["java"],
                refer_path=[str(unsafe_words_file)],
            ),
        )

        result = RuleUnsafeWords.eval(
            Data(content="java and python are programming languages")
        )

        assert result.status is True
        assert result.reason == ["java", "python"]

    def test_rule_unsafe_words_reuses_cached_automaton(self, monkeypatch):
        monkeypatch.setattr(RuleUnsafeWords, "_unsafe_words_list", None)
        monkeypatch.setattr(RuleUnsafeWords, "_unsafe_words_automaton", None)
        monkeypatch.setattr(
            RuleUnsafeWords,
            "dynamic_config",
            EvaluatorRuleArgs(key_list=["java"], refer_path=[]),
        )

        RuleUnsafeWords.eval(Data(content="java"))
        cached_words = RuleUnsafeWords._unsafe_words_list
        cached_automaton = RuleUnsafeWords._unsafe_words_automaton
        RuleUnsafeWords.eval(Data(content="java"))

        assert RuleUnsafeWords._unsafe_words_list is cached_words
        assert RuleUnsafeWords._unsafe_words_automaton is cached_automaton


class TestRule_TC609_02080101_TextPerplexity:
    @staticmethod
    def _mock_model(monkeypatch, perplexity):
        monkeypatch.setattr(
            Rule_TC609_02080101_TextPerplexity,
            "_check_dependencies",
            classmethod(lambda cls: None),
        )
        monkeypatch.setattr(
            Rule_TC609_02080101_TextPerplexity,
            "_get_model_components",
            classmethod(lambda cls, model_name: (object(), object())),
        )
        monkeypatch.setattr(
            Rule_TC609_02080101_TextPerplexity,
            "_calculate_perplexity",
            classmethod(
                lambda cls, content, tokenizer, model, stride: perplexity
            ),
        )

    def test_high_perplexity_is_bad(self, monkeypatch):
        self._mock_model(monkeypatch, 125.5)
        monkeypatch.setattr(
            Rule_TC609_02080101_TextPerplexity,
            "dynamic_config",
            EvaluatorRuleArgs(
                threshold=100.0,
                model="test-model",
                stride=64,
            ),
        )

        res = Rule_TC609_02080101_TextPerplexity.eval(
            Data(data_id="ppl-high", content="A valid piece of text.")
        )

        assert res.status is True
        assert "125.5000" in res.reason[0]
        assert "test-model" in res.reason[0]

    def test_low_perplexity_is_good(self, monkeypatch):
        self._mock_model(monkeypatch, 42.25)
        monkeypatch.setattr(
            Rule_TC609_02080101_TextPerplexity,
            "dynamic_config",
            EvaluatorRuleArgs(
                threshold=100.0,
                model="test-model",
                stride=64,
            ),
        )

        res = Rule_TC609_02080101_TextPerplexity.eval(
            Data(data_id="ppl-low", content="A fluent piece of text.")
        )

        assert res.status is False
        assert res.label == [QualityLabel.QUALITY_GOOD]
        assert "42.2500" in res.reason[0]

    def test_empty_content_is_bad_without_loading_model(self, monkeypatch):
        monkeypatch.setattr(
            Rule_TC609_02080101_TextPerplexity,
            "_check_dependencies",
            classmethod(lambda cls: None),
        )

        def fail_if_called(cls, model_name):
            raise AssertionError("model should not be loaded for empty content")

        monkeypatch.setattr(
            Rule_TC609_02080101_TextPerplexity,
            "_get_model_components",
            classmethod(fail_if_called),
        )

        res = Rule_TC609_02080101_TextPerplexity.eval(Data(data_id="ppl-empty", content="  "))

        assert res.status is True
        assert "empty content" in res.reason[0]

    def test_missing_dependencies_raise_clear_error(self, monkeypatch):
        monkeypatch.setattr(
            "dingo.model.rule.guobiao.rule_tc609_quality.importlib.util.find_spec",
            lambda package: None if package == "transformers" else object(),
        )

        try:
            Rule_TC609_02080101_TextPerplexity.eval(
                Data(data_id="ppl-dependency", content="A piece of text.")
            )
        except ImportError as exc:
            assert "transformers" in str(exc)
            assert "dingo-python[hhem]" in str(exc)
        else:
            raise AssertionError("expected ImportError for missing transformers")


class TestRule_TC609_0303_DataTimeRange:
    def test_dt_in_range_is_good(self, monkeypatch):
        monkeypatch.setattr(
            Rule_TC609_0303_DataTimeRange,
            "dynamic_config",
            EvaluatorRuleArgs(
                dt_start="2025-01-01",
                dt_end="2025-12-31 23:59:59",
            ),
        )

        result = Rule_TC609_0303_DataTimeRange.eval(
            Data(
                data_id="time-good",
                dt="2025-03-01 08:30:00",
            )
        )
        assert result.status is False
        assert result.label == [QualityLabel.QUALITY_GOOD]

    def test_created_time_out_of_range_is_bad(self, monkeypatch):
        monkeypatch.setattr(
            Rule_TC609_0303_DataTimeRange,
            "dynamic_config",
            EvaluatorRuleArgs(
                dt_start="2025-01-01",
                dt_end="2025-12-31 23:59:59",
            ),
        )

        result = Rule_TC609_0303_DataTimeRange.eval(
            Data(
                data_id="time-created-out",
                dt="2024-12-31 23:59:59",
            )
        )
        assert result.status is True
        assert "earlier than allowed start" in result.reason[0]

    def test_dt_invalid_format_is_bad(self, monkeypatch):
        monkeypatch.setattr(
            Rule_TC609_0303_DataTimeRange,
            "dynamic_config",
            EvaluatorRuleArgs(
                dt_start="2025-01-01",
                dt_end="2025-12-31 23:59:59",
            ),
        )

        result = Rule_TC609_0303_DataTimeRange.eval(
            Data(
                data_id="time-dt-format",
                dt="2025年03月01日",
            )
        )
        assert result.status is True
        assert "unsupported datetime format" in result.reason[0]

    def test_missing_time_field_is_bad(self, monkeypatch):
        monkeypatch.setattr(
            Rule_TC609_0303_DataTimeRange,
            "dynamic_config",
            EvaluatorRuleArgs(
                dt_start="2025-01-01",
                dt_end="2025-12-31 23:59:59",
            ),
        )

        result = Rule_TC609_0303_DataTimeRange.eval(Data(data_id="time-missing"))
        assert result.status is True
        assert "dt is missing" in result.reason[0]


class TestRulePIIDetection:
    """PII 检测规则测试"""

    def test_no_pii_content(self):
        """测试不包含 PII 的正常内容"""
        data = Data(data_id="1", content="这是一段普通的文本，没有任何敏感信息。")
        res = RulePIIDetection.eval(data)
        assert res.status is False
        assert res.label == [QualityLabel.QUALITY_GOOD]
        assert res.metric == "RulePIIDetection"

    def test_chinese_id_card(self):
        """测试中国身份证号检测"""
        data = Data(data_id="2", content="我的身份证号是 110101199001011234。")
        res = RulePIIDetection.eval(data)
        assert res.status is True
        assert res.label == ["QUALITY_BAD_SECURITY.RulePIIDetection"]
        assert res.metric == "RulePIIDetection"
        # 验证已脱敏
        assert res.reason == ["High Risk PII: 中国身份证号(110101********1234)"]

    def test_chinese_phone(self):
        """测试中国手机号检测"""
        data = Data(data_id="3", content="请联系我：13812345678")
        res = RulePIIDetection.eval(data)
        assert res.status is True
        assert res.label == ["QUALITY_BAD_SECURITY.RulePIIDetection"]
        assert "138****5678" in str(res.reason)

    def test_email_address(self):
        """测试电子邮件检测"""
        data = Data(data_id="4", content="我的邮箱是 user@example.com")
        res = RulePIIDetection.eval(data)
        assert res.status is True
        assert res.label == ["QUALITY_BAD_SECURITY.RulePIIDetection"]
        assert "@example.com" in str(res.reason)

    def test_credit_card_valid(self):
        """测试有效信用卡号检测（通过 Luhn 验证）- 16位"""
        # 4532148803436464 是一个通过 Luhn 验证的测试卡号
        data = Data(data_id="5", content="信用卡号：4532 1488 0343 6464")
        res = RulePIIDetection.eval(data)
        assert res.status is True
        assert res.label == ["QUALITY_BAD_SECURITY.RulePIIDetection"]
        assert "6464" in str(res.reason)

    def test_credit_card_15_digits(self):
        """测试15位信用卡号检测（Amex）"""
        # 378282246310005 是一个有效的15位 Amex 测试卡号
        data = Data(data_id="5b", content="Card: 378282246310005")
        res = RulePIIDetection.eval(data)
        assert res.status is True
        assert res.label == ["QUALITY_BAD_SECURITY.RulePIIDetection"]
        assert "0005" in str(res.reason)

    def test_credit_card_invalid_luhn(self):
        """测试无效信用卡号（不通过 Luhn 验证）"""
        data = Data(data_id="6", content="卡号：1234 5678 9012 3456")
        res = RulePIIDetection.eval(data)
        # 不通过 Luhn 验证，应该不被检测为 PII
        assert res.status is False
        assert res.label == [QualityLabel.QUALITY_GOOD]

    def test_us_ssn(self):
        """测试美国社会安全号检测"""
        data = Data(data_id="7", content="SSN: 123-45-6789")
        res = RulePIIDetection.eval(data)
        assert res.status is True
        assert res.label == ["QUALITY_BAD_SECURITY.RulePIIDetection"]

    def test_chinese_passport(self):
        """测试中国护照号检测"""
        data = Data(data_id="8", content="护照号码：E12345678")
        res = RulePIIDetection.eval(data)
        assert res.status is True
        assert res.label == ["QUALITY_BAD_SECURITY.RulePIIDetection"]

    def test_ip_address_valid(self):
        """测试有效 IP 地址检测"""
        data = Data(data_id="9", content="服务器 IP：192.168.1.100")
        res = RulePIIDetection.eval(data)
        assert res.status is True
        assert res.label == ["QUALITY_BAD_SECURITY.RulePIIDetection"]
        # IP 是低风险，应该在 reason 中
        assert "192" in str(res.reason)

    def test_ip_address_invalid(self):
        """测试无效 IP 地址（不应检测）"""
        data = Data(data_id="10", content="IP: 300.400.500.600")
        res = RulePIIDetection.eval(data)
        # 无效 IP 不应被检测
        assert res.status is False
        assert res.label == [QualityLabel.QUALITY_GOOD]

    def test_multiple_pii_types(self):
        """测试混合多种 PII 类型"""
        data = Data(
            data_id="11",
            content="张三，身份证 110101199001011234，手机 13812345678，邮箱 zhangsan@qq.com"
        )
        res = RulePIIDetection.eval(data)
        assert res.status is True
        assert res.label == ["QUALITY_BAD_SECURITY.RulePIIDetection"]
        # 应该检测到多种 PII
        assert res.reason is not None
        assert len(res.reason) > 0
        # 验证包含高风险和中风险
        reason_str = str(res.reason)
        assert "High Risk" in reason_str or "Medium Risk" in reason_str

    def test_pii_masking_id_card(self):
        """测试身份证号脱敏"""
        masked = RulePIIDetection._mask_pii("110101199001011234", "cn_id_card")
        assert masked == "110101********1234"
        assert "199001011234" not in masked  # 确保中间部分被隐藏

    def test_pii_masking_phone(self):
        """测试手机号脱敏"""
        masked = RulePIIDetection._mask_pii("13812345678", "cn_phone")
        assert masked == "138****5678"
        assert "1234" not in masked  # 确保中间部分被隐藏

    def test_pii_masking_email(self):
        """测试邮箱脱敏"""
        masked = RulePIIDetection._mask_pii("user@example.com", "email")
        assert "@example.com" in masked
        assert "user" not in masked or masked.startswith("u")

    def test_pii_masking_credit_card(self):
        """测试信用卡号脱敏"""
        masked = RulePIIDetection._mask_pii("4532148803436464", "credit_card")
        assert masked.endswith("6464")
        assert "4532148803436464" not in masked  # 确保不显示完整卡号

    def test_luhn_validation_valid(self):
        """测试 Luhn 算法验证 - 有效卡号"""
        assert RulePIIDetection._validate_luhn("4532148803436464") is True

    def test_luhn_validation_invalid(self):
        """测试 Luhn 算法验证 - 无效卡号"""
        assert RulePIIDetection._validate_luhn("1234567890123456") is False

    def test_luhn_validation_with_spaces(self):
        """测试 Luhn 算法验证 - 带空格的卡号"""
        assert RulePIIDetection._validate_luhn("4532 1488 0343 6464") is True

    def test_ip_validation_valid(self):
        """测试 IP 地址验证 - 有效 IP"""
        assert RulePIIDetection._validate_ip("192.168.1.1") is True
        assert RulePIIDetection._validate_ip("10.0.0.1") is True

    def test_ip_validation_invalid(self):
        """测试 IP 地址验证 - 无效 IP"""
        assert RulePIIDetection._validate_ip("300.400.500.600") is False
        assert RulePIIDetection._validate_ip("256.1.1.1") is False
        assert RulePIIDetection._validate_ip("1.1.1") is False

    def test_severity_levels(self):
        """测试不同严重等级的 PII"""
        # 高风险：身份证
        data_high = Data(data_id="12", content="身份证：110101199001011234")
        res_high = RulePIIDetection.eval(data_high)
        assert "High Risk" in str(res_high.reason)

        # 中风险：手机号
        data_medium = Data(data_id="13", content="手机：13812345678")
        res_medium = RulePIIDetection.eval(data_medium)
        assert "Medium Risk" in str(res_medium.reason)

        # 低风险：IP
        data_low = Data(data_id="14", content="IP：192.168.1.1")
        res_low = RulePIIDetection.eval(data_low)
        assert "Low Risk" in str(res_low.reason)


class TestRuleDatasetDocCompleteness:
    @staticmethod
    def _mock_aspect_matching(monkeypatch):
        def mock_match(
            cls,
            content,
            normalized_content,
            aspect_keywords,
            model_name,
            device,
            semantic_threshold,
        ):
            del cls, content, model_name, device, semantic_threshold
            matched = {}
            missing = []
            for aspect_name, keywords in aspect_keywords.items():
                evidence_keyword = next(
                    (
                        keyword
                        for keyword in keywords
                        if keyword.lower() in normalized_content
                    ),
                    None,
                )
                if evidence_keyword:
                    matched[aspect_name] = {
                        "score": 1.0,
                        "keyword": evidence_keyword,
                    }
                else:
                    missing.append(aspect_name)
            return matched, missing

        monkeypatch.setattr(
            Rule_TC609_01_DocCompleteness,
            "_match_aspects",
            classmethod(mock_match),
        )

    def test_basic_info_completeness_good(self, monkeypatch):
        self._mock_aspect_matching(monkeypatch)
        content = (
            "本数据集说明包含数据集规模与样本数量，给出格式规范和文件结构，"
            "提供访问渠道，并说明技术支持联系方式。"
        )
        res = Rule_TC609_0101_DocBasicInfoCompleteness.eval(
            Data(data_id="doc-basic-good", content=content)
        )
        assert res.status is False
        assert res.label == [QualityLabel.QUALITY_GOOD]
        assert res.score == 1.0

    def test_basic_info_completeness_bad(self, monkeypatch):
        self._mock_aspect_matching(monkeypatch)
        content = "仅提到样本数量和文件结构，未说明访问渠道。"
        res = Rule_TC609_0101_DocBasicInfoCompleteness.eval(
            Data(data_id="doc-basic-bad", content=content)
        )
        assert res.status is True
        assert res.score < 0.8

    def test_content_feature_completeness_good(self, monkeypatch):
        self._mock_aspect_matching(monkeypatch)
        content = (
            "文档包含模态类型、数据分布情况、标签类别统计、样本示例以及局限性说明。"
        )
        res = Rule_TC609_0102_DocContentFeatureCompleteness.eval(
            Data(data_id="doc-content-good", content=content)
        )
        assert res.status is False
        assert res.label == [QualityLabel.QUALITY_GOOD]
        assert res.score == 1.0

    def test_construction_process_completeness_good(self, monkeypatch):
        self._mock_aspect_matching(monkeypatch)
        content = (
            "建设过程包括数据来源、采集方法、加工处理流程、标注规范和版本控制记录。"
        )
        res = Rule_TC609_0103_DocConstructionProcessCompleteness.eval(
            Data(data_id="doc-process-good", content=content)
        )
        assert res.status is False
        assert res.label == [QualityLabel.QUALITY_GOOD]
        assert res.score == 1.0

    def test_application_completeness_good(self, monkeypatch):
        self._mock_aspect_matching(monkeypatch)
        content = (
            "应用说明提供使用许可、目标应用场景、评估方法、基准测试结果与典型应用案例。"
        )
        res = Rule_TC609_0104_DocApplicationCompleteness.eval(
            Data(data_id="doc-application-good", content=content)
        )
        assert res.status is False
        assert res.label == [QualityLabel.QUALITY_GOOD]
        assert res.score == 1.0

    def test_empty_content_is_bad(self):
        res = Rule_TC609_0104_DocApplicationCompleteness.eval(
            Data(data_id="doc-empty", content="   ")
        )
        assert res.status is True
        assert "missing or empty" in res.reason[0]


class TestRuleThinkTagIntegrity:
    def test_no_think_tag_passes(self):
        data = Data(data_id="1", content="user:\nhi\n\nassistant:\nhello there")
        res = RuleThinkTagIntegrity.eval(data)
        assert res.status is False
        assert res.label == [QualityLabel.QUALITY_GOOD]

    def test_closed_think_with_answer_passes(self):
        data = Data(data_id="1", content="<think>\nreason\n</think>\nThe answer is 42, as derived above.")
        assert RuleThinkTagIntegrity.eval(data).status is False

    def test_unclosed_think_flags_truncation(self):
        data = Data(data_id="1", content="<think>\nOkay, let me compute d=2: multiples")
        res = RuleThinkTagIntegrity.eval(data)
        assert res.status is True
        assert res.label == ["QUALITY_BAD_COMPLETENESS.RuleThinkTagIntegrity"]
        assert "Unclosed <think>" in res.reason[0]

    def test_empty_answer_after_think(self):
        data = Data(data_id="1", content="<think>\nlong reasoning\n</think>\n\n")
        res = RuleThinkTagIntegrity.eval(data)
        assert res.status is True
        assert "empty or too short" in res.reason[0]

    def test_stray_closing_tag(self):
        data = Data(data_id="1", content="reasoning</think>\nThe final answer is twelve apples.")
        res = RuleThinkTagIntegrity.eval(data)
        assert res.status is True
        assert "Stray </think>" in res.reason[0]


class TestRuleRLTestCaseValidity:
    @staticmethod
    def _eval(gt):
        import json as _json
        return RuleRLTestCaseValidity.eval(
            Data(data_id="1", content=gt if isinstance(gt, str) else _json.dumps(gt))
        )

    def test_valid_cases_pass(self):
        res = self._eval({"call_type": "std", "inputs": ["1 2\n", "3 4\n"], "outputs": ["3\n", "7\n"]})
        assert res.status is False

    def test_invalid_json(self):
        res = self._eval("{not json")
        assert res.status is True
        assert "not valid JSON" in res.reason[0]

    def test_missing_lists(self):
        res = self._eval({"call_type": "std"})
        assert res.status is True
        assert "'inputs' and 'outputs'" in res.reason[0]

    def test_length_mismatch_and_empty_output(self):
        res = self._eval({"inputs": ["1\n", "2\n"], "outputs": [" "]})
        assert res.status is True
        assert any("length mismatch" in r for r in res.reason)
        assert any("empty expected output" in r for r in res.reason)

    def test_no_cases(self):
        res = self._eval({"inputs": [], "outputs": []})
        assert res.status is True
        assert "Too few test cases" in res.reason[0]

    def test_duplicated_cases(self):
        res = self._eval({"inputs": ["1\n", "1\n"], "outputs": ["2\n", "2\n"]})
        assert res.status is True
        assert "duplicated" in res.reason[0]


class TestRuleHeadWord:
    @pytest.mark.parametrize(
        "content",
        [
            "Текст статьи. Olma Media Group",
            "Текст статьи. Фото: Иван",
        ],
    )
    def test_rule_head_word_ru_matches_separated_entries(self, content):
        res = RuleHeadWordRu.eval(Data(data_id="1", content=content))
        assert res.status is True
        assert res.label == ["QUALITY_BAD_RELEVANCE.RuleHeadWordRu"]

    @pytest.mark.parametrize(
        "content",
        [
            "Nội dung bài viết. nguồn: Báo",
            "Xem thêm Liên kết ngoài",
        ],
    )
    def test_rule_head_word_vi_matches_separated_entries(self, content):
        res = RuleHeadWordVi.eval(Data(data_id="1", content=content))
        assert res.status is True
        assert res.label == ["QUALITY_BAD_RELEVANCE.RuleHeadWordVi"]


class TestRuleEnterMore:
    @pytest.mark.parametrize("line_break", ["\n", "\r\n"])
    @pytest.mark.parametrize(("count", "status"), [(7, False), (8, True)])
    def test_counts_unix_and_windows_line_breaks(self, line_break, count, status):
        content = "First line" + line_break * count + "Last line"
        assert RuleEnterMore.eval(Data(data_id="1", content=content)).status is status


class TestRuleContentNull:
    @pytest.mark.parametrize("content", [None, "", " \n\t"])
    def test_reports_null_and_empty_content(self, content):
        res = RuleContentNull.eval(Data(data_id="1", content=content))
        assert res.status is True
        assert res.label == ["QUALITY_BAD_EFFECTIVENESS.RuleContentNull"]
        assert res.reason == ["Content is empty."]

    def test_accepts_text(self):
        res = RuleContentNull.eval(Data(data_id="1", content="Some text"))
        assert res.status is False
        assert res.label == [QualityLabel.QUALITY_GOOD]


class TestRuleHtmlEntity:
    @pytest.mark.parametrize("entity", ["&nbsp;", "＆nbsp；", "&nbsp"])
    @pytest.mark.parametrize("count, status", [(9, False), (10, True)])
    def test_each_entity_counts_once(self, entity, count, status):
        """The limit is one entity per 100 characters, with or without a semicolon."""
        content = (entity + " ") * count
        res = RuleHtmlEntity.eval(Data(data_id="1", content=content.ljust(1000, "a")))
        assert res.status is status
