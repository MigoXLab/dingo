"""V3 pipeline: the code_validator main-QC decision policy and its rule adapter."""

from types import SimpleNamespace

import pytest

from dingo.config.input_args import EvaluatorLLMArgs
from dingo.io import Data
from dingo.io.output.eval_detail import EvalDetail
from dingo.model.llm.repository_code_quality.common.llm_repository_candidate_review import LLMRepositoryCandidateReview
from dingo.model.llm.repository_code_quality.common.main_qc_model_policy import DIMENSIONS
from dingo.model.llm.repository_code_quality.common.rules_similarity import RepositoryDuplicateIndex
from dingo.model.llm.repository_code_quality.llm_repository_code_quality_pipeline_v3 import EXCLUDED_CODES, REVIEWABLE_CODES, LLMRepositoryCodeQualityPipelineV3, _replay_findings, _review_selected
from dingo.model.rule.repository_code_quality import rule_code_validator as adapter
from dingo.model.rule.repository_code_quality.rule_code_validator import RuleRepositoryCodeValidator


@pytest.fixture(autouse=True)
def _reset_scanner_capability_cache():
    """每个用例后清 capability 缓存。

    ensure_scanner_available 会把探测结果（含打桩的 unavailable）留在模块级
    缓存里，monkeypatch 只还原方法不还原缓存内容；不清会把假结果泄漏给
    同进程里后续走真实探测的用例。
    """
    yield
    adapter._scanner_capability_cache.clear()


def _mock_scanner_capability(monkeypatch, adapter, *scanner_classes):
    """capability 探测打桩可用并清缓存,让扫描流测试不依赖宿主二进制。"""
    for scanner_class in scanner_classes:
        monkeypatch.setattr(scanner_class, "capability",
                            lambda self: {"status": "available", "version": "test"})
    adapter._scanner_capability_cache.clear()


def test_replay_releases_hard_failure_only_when_overturned():
    labels = ["CodeValidator.secret_leak", "CodeValidator.contact_pii"]
    reasons = ["[fail] secret", "[review] contact"]
    assert _replay_findings(labels, reasons, {}) == (True, False, False)
    assert _replay_findings(labels, reasons, {"secret_leak": "overturned"}) == (False, True, False)
    assert _replay_findings(labels, reasons, {"secret_leak": "overturned", "contact_pii": "confirmed"}) == (True, False, False)


def test_coverage_remains_separate_from_disposition():
    assert _replay_findings(["CodeValidator.syntax_parser_unavailable"],
                            ["[not_evaluated] parser missing"], {}) == (False, False, True)


def test_clean_rule_result_stays_pass():
    assert _replay_findings(["QUALITY_GOOD"],
                            ["All code_validator record checks passed."], {}) == (False, False, False)


def test_candidate_selection_is_stable_and_excludes_mechanical_codes():
    assert REVIEWABLE_CODES == set(DIMENSIONS) - EXCLUDED_CODES
    assert not _review_selected("record-1", "syntax_error", 1)
    assert not _review_selected("record-1", "byte_length_mismatch", 1)
    assert _review_selected("record-1", "malware_candidate", 0)
    assert _review_selected("record-1", "copyright_notice", 1)
    assert not _review_selected("record-1", "copyright_notice", 0)


def test_pipeline_registered():
    from dingo.model import Model

    Model.load_model()
    assert Model.llm_name_map["LLMRepositoryCodeQualityPipelineV3"] is LLMRepositoryCodeQualityPipelineV3


def test_candidate_prompt_uses_main_qc_criteria_and_evidence_window():
    messages = LLMRepositoryCandidateReview.build_messages(Data(
        content="a" * 7000,
        language="Python",
        file_meta={"file_name": "example.py"},
        repository_review_code="secret_leak",
        repository_review_evidence="[fail] content: leaked credential",
    ))
    assert len(messages) == 1 and messages[0]["role"] == "user"
    prompt = messages[0]["content"]
    assert "真实特权凭据" in prompt
    assert "规则信号：leaked credential" in prompt
    assert "文件名：example.py" in prompt
    assert "a" * 6000 in prompt
    assert "a" * 6001 not in prompt


def test_pipeline_replays_overturn_and_escalation_without_extra_rules(monkeypatch):
    calls = []

    def rule_eval(cls, data):
        return EvalDetail(metric="RuleRepositoryCodeValidator", status=True,
                          label=["CodeValidator.secret_leak", "CodeValidator.contact_pii"],
                          reason=["[fail] example credential", "[review] contact candidate"])

    def model_eval(cls, data):
        calls.append(data.repository_review_code)
        if data.repository_review_code == "secret_leak":
            return EvalDetail(metric=cls.__name__, status=False, verdict="pass", reason=["fixture"])
        return EvalDetail(metric=cls.__name__, status=True, verdict="issue", reason=["fixture"])

    monkeypatch.setattr(RuleRepositoryCodeValidator, "eval", classmethod(rule_eval))
    monkeypatch.setattr(LLMRepositoryCandidateReview, "eval", classmethod(model_eval))
    monkeypatch.setattr(LLMRepositoryCodeQualityPipelineV3, "dynamic_config", EvaluatorLLMArgs(
        key="test-key", api_url="http://localhost", model="test-model",
        clamav_enabled=False, gitleaks_enabled=False,
    ))
    result = LLMRepositoryCodeQualityPipelineV3.eval(Data(
        track_id="x", source="file://x", content="code", language="Python"))
    assert calls == ["secret_leak", "contact_pii"]
    assert result.status and result.statistics["failed_records"] == 1
    assert result.statistics["model_overturned"] == 1
    assert result.statistics["model_confirmed"] == 1
    assert all(label.startswith("CodeValidator.") for label in result.label)


def test_structured_exact_duplicate_stays_review_even_for_readme():
    body = "# Project Alpha\n" + "".join(f"feature {i} works here\n" for i in range(25))
    index = RepositoryDuplicateIndex()
    record = {"source": "file://example", "content": body, "language": "Markdown",
              "file_meta": {"file_name": "README.md"}}
    assert index.annotate(Data(track_id="first", **record), "first") == []
    findings = index.annotate(Data(track_id="second", **record), "second")
    structured = [item for item in findings if item["code"] == "structured_content_duplicate"]
    assert len(structured) == 1
    assert structured[0]["disposition"] == "review"


def test_rule_adapter_scans_in_business_layer(monkeypatch):
    from dingo.config.input_args import EvaluatorRuleArgs
    from dingo.model.rule.repository_code_quality import rule_code_validator as adapter
    from dingo.model.rule.repository_code_quality.rules.clamav_scan import ClamAVBatchScanner
    from dingo.model.rule.repository_code_quality.rules.gitleaks_scan import GitleaksBatchScanner

    calls = []

    def clamav_scan(self, contents, names):
        calls.append(("clamav", len(contents), names[0]))
        return [SimpleNamespace(status="hit", signature="Test.Signature", reason=None)]

    def gitleaks_scan(self, contents, names):
        calls.append(("gitleaks", len(contents), names[0]))
        return [SimpleNamespace(status="hit", rules=("test-rule",), reason=None)]

    monkeypatch.setattr(adapter, "record_issues", lambda record: [])
    monkeypatch.setattr(ClamAVBatchScanner, "scan_many", clamav_scan)
    monkeypatch.setattr(GitleaksBatchScanner, "scan_many", gitleaks_scan)
    _mock_scanner_capability(monkeypatch, adapter, ClamAVBatchScanner, GitleaksBatchScanner)
    monkeypatch.setattr(RuleRepositoryCodeValidator, "dynamic_config", EvaluatorRuleArgs(
        clamav_enabled=True, gitleaks_enabled=True,
    ))
    result = RuleRepositoryCodeValidator.eval(Data(
        track_id="x", source="file://x", content="code", language="Python",
        file_meta={"file_name": "sample.py"},
    ))
    assert calls == [("clamav", 1, "sample.py"), ("gitleaks", 1, "sample.py")]
    assert "CodeValidator.malware_candidate" in result.label
    assert "CodeValidator.gitleaks_secret_candidate" in result.label


def test_repository_dataset_stages_one_scan_for_a_batch(monkeypatch):
    from dingo.config import InputArgs
    from dingo.config.input_args import EvaluatorRuleArgs
    from dingo.data.dataset.repository_code_scan import RepositoryCodeScanMixin
    from dingo.model.rule.repository_code_quality import rule_code_validator as adapter
    from dingo.model.rule.repository_code_quality.rules.clamav_scan import ClamAVBatchScanner
    from dingo.model.rule.repository_code_quality.rules.gitleaks_scan import GitleaksBatchScanner

    calls = []

    def scan(name, status):
        def _run(self, contents, names):
            calls.append((name, len(contents)))
            return [SimpleNamespace(status=status, signature=None, rules=(), reason=None)
                    for _ in contents]
        return _run

    monkeypatch.setattr(ClamAVBatchScanner, "scan_many", scan("clamav", "clean"))
    monkeypatch.setattr(GitleaksBatchScanner, "scan_many", scan("gitleaks", "clean"))
    monkeypatch.setattr(adapter, "record_issues", lambda record: [])
    _mock_scanner_capability(monkeypatch, adapter, ClamAVBatchScanner, GitleaksBatchScanner)
    config = EvaluatorRuleArgs(clamav_enabled=True, gitleaks_enabled=True)
    args = InputArgs(evaluator=[{"fields": {}, "evals": [{
        "name": "RuleRepositoryCodeValidator", "config": config.model_dump(),
    }]}])
    records = [Data(track_id=str(index), source="file://x", content="code", language="Python")
               for index in range(2)]
    RepositoryCodeScanMixin._scan_batch(SimpleNamespace(input_args=args), records)
    monkeypatch.setattr(RuleRepositoryCodeValidator, "dynamic_config", config)
    for record in records:
        RuleRepositoryCodeValidator.eval(record)
    assert calls == [("clamav", 2), ("gitleaks", 2)]


def test_main_pipeline_reuses_business_dataset_scan(monkeypatch):
    from dingo.config import InputArgs
    from dingo.data.dataset.repository_code_scan import RepositoryCodeScanMixin
    from dingo.model.rule.repository_code_quality import rule_code_validator as adapter
    from dingo.model.rule.repository_code_quality.rules.clamav_scan import ClamAVBatchScanner
    from dingo.model.rule.repository_code_quality.rules.gitleaks_scan import GitleaksBatchScanner

    calls = []

    def scan(name):
        def _run(self, contents, names):
            calls.append(name)
            return [SimpleNamespace(status="clean", signature=None, rules=(), reason=None)
                    for _ in contents]
        return _run

    monkeypatch.setattr(ClamAVBatchScanner, "scan_many", scan("clamav"))
    monkeypatch.setattr(GitleaksBatchScanner, "scan_many", scan("gitleaks"))
    monkeypatch.setattr(adapter, "record_issues", lambda record: [])
    _mock_scanner_capability(monkeypatch, adapter, ClamAVBatchScanner, GitleaksBatchScanner)
    config = EvaluatorLLMArgs(key="test", api_url="http://localhost", model="test",
                              clamav_enabled=True, gitleaks_enabled=True)
    args = InputArgs(evaluator=[{"fields": {}, "evals": [{
        "name": "LLMRepositoryCodeQualityPipelineV3", "config": config.model_dump(),
    }]}])
    record = Data(track_id="x", source="file://x", content="code", language="Python")
    RepositoryCodeScanMixin._scan_batch(SimpleNamespace(input_args=args), [record])
    monkeypatch.setattr(LLMRepositoryCodeQualityPipelineV3, "dynamic_config", config)
    result = LLMRepositoryCodeQualityPipelineV3.eval(record)
    assert calls == ["clamav", "gitleaks"]
    assert result.verdict == "pass"


def test_scanner_enabled_but_unavailable_fails_fast(monkeypatch):
    """扫描器启用但 capability 探测不可用 → 启动即报错,不产出覆盖标签。"""
    import pytest

    from dingo.config import InputArgs
    from dingo.data.dataset.repository_code_scan import RepositoryCodeScanMixin
    from dingo.model.rule.repository_code_quality import rule_code_validator as adapter
    from dingo.model.rule.repository_code_quality.rules.clamav_scan import ClamAVBatchScanner
    from dingo.model.rule.repository_code_quality.rules.gitleaks_scan import GitleaksBatchScanner

    monkeypatch.setattr(ClamAVBatchScanner, "capability",
                        lambda self: {"status": "unavailable", "reason": "executable missing"})
    monkeypatch.setattr(GitleaksBatchScanner, "capability",
                        lambda self: {"status": "unavailable", "reason": "executable missing"})
    adapter._scanner_capability_cache.clear()
    config = EvaluatorLLMArgs(key="test", api_url="http://localhost", model="test",
                              clamav_enabled=True, gitleaks_enabled=True)
    args = InputArgs(evaluator=[{"fields": {}, "evals": [{
        "name": "LLMRepositoryCodeQualityPipelineV3", "config": config.model_dump(),
    }]}])
    record = Data(track_id="x", source="file://x", content="code", language="Python")
    with pytest.raises(RuntimeError, match="clamav scanner enabled but unavailable"):
        RepositoryCodeScanMixin._scan_batch(SimpleNamespace(input_args=args), [record])


def test_structure_dependency_missing_fails_fast(monkeypatch):
    """yara 引擎缺失 → record_issues 启动即报错并附安装命令。"""
    import pytest

    from dingo.model.rule.repository_code_quality import rule_code_validator as adapter
    from dingo.model.rule.repository_code_quality.rules import malware_rules

    monkeypatch.setattr(adapter, "_structure_checked", False)
    monkeypatch.setattr(malware_rules, "yara_status",
                        lambda: {"status": "error", "reason": "no yara module", "rules_path": ""})
    with pytest.raises(RuntimeError, match="dingo-python\\[repository\\]"):
        adapter.record_issues({"data_id": "1", "content": "x = 1\n", "language": "python"})


def test_tree_sitter_pack_version_gate_fails_fast(monkeypatch):
    """tslp < 1.13（0.9.x 缺八个文法）→ 启动即报错,不放行静默降级。"""
    import importlib.metadata

    import pytest

    from dingo.model.rule.repository_code_quality import rule_code_validator as adapter

    real_version = importlib.metadata.version

    def fake_version(name):
        if name == "tree-sitter-language-pack":
            return "0.9.1"
        return real_version(name)

    monkeypatch.setattr(adapter, "_structure_checked", False)
    monkeypatch.setattr(importlib.metadata, "version", fake_version)
    with pytest.raises(RuntimeError, match="0\\.9\\.1 < 1\\.13"):
        adapter._check_structure_dependencies()


def test_preflight_runs_at_rule_eval_entry_even_for_invalid_json(monkeypatch):
    """eval 入口先做环境探测：invalid_json 记录走不到确定性检查也要报错。"""
    import pytest

    from dingo.model.rule.repository_code_quality import rule_code_validator as adapter
    from dingo.model.rule.repository_code_quality.rules import malware_rules

    monkeypatch.setattr(adapter, "_structure_checked", False)
    monkeypatch.setattr(malware_rules, "yara_status",
                        lambda: {"status": "error", "reason": "no yara module", "rules_path": ""})
    record = Data(track_id="x", source="file://x", content="not json", language="Python",
                  repository_input_issues=[{"code": "invalid_json", "reason": "bad json"}])
    with pytest.raises(RuntimeError, match="yara-python unavailable"):
        RuleRepositoryCodeValidator.eval(record)


def test_partial_real_parser_loss_warns_with_language_names(monkeypatch, caplog):
    """B 档部分缺失 → 一条 WARNING 点名失去双源确认的语言与后果。"""
    import logging

    from dingo.model.rule.repository_code_quality.rules import validate_records as validator

    monkeypatch.setattr(adapter, "_syntax_arbiters_ready", False)
    # 注册还原点：ensure_syntax_arbiters 会写这两个模块级仲裁器。
    monkeypatch.setattr(validator, "_SYNTAX_REAL_ARBITER", validator._SYNTAX_REAL_ARBITER)
    monkeypatch.setattr(validator, "_SYNTAX_CROSS_CHECKER", validator._SYNTAX_CROSS_CHECKER)
    monkeypatch.setattr(validator.RealParserArbiter, "supports",
                        lambda self, name: name in {"swift", "c", "cpp"})
    with caplog.at_level(logging.WARNING, logger=adapter.logger.name):
        adapter.ensure_syntax_arbiters()
    message = " ".join(record.message for record in caplog.records)
    assert "fortran, verilog, glsl" in message
    assert "single-source review" in message
