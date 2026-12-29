"""Dingo rule adapter for the code_validator record checks.

The vendored battery is kept behind one registered rule so every issue code is
collected before Dingo decides whether the record is good or bad.
"""

from __future__ import annotations
import copy
import json
import logging
import os
from pathlib import Path
from typing import Any

from dingo.io import Data
from dingo.io.input.required_field import RequiredField
from dingo.io.output.eval_detail import EvalDetail
from dingo.model import Model
from dingo.model.rule.base import BaseRule
from dingo.model.rule.repository_code_quality.rules import validate_records as validator

logger = logging.getLogger(__name__)

_structure_checked = False
_syntax_arbiters_ready = False
# 外部扫描器 capability 探测缓存（每进程一次，键 = 工具名 + 可执行文件）。
_scanner_capability_cache: dict[tuple[str, str], dict[str, str]] = {}

# 仲裁解释器（tslp 0.9.x）的默认
# 查找顺序：显式覆盖 → 用户级约定目录 → dingo 源码目录旁的 .arbiter-venv。
_PACK2_PYTHON_CANDIDATES = (
    os.environ.get("DINGO_SYNTAX_PACK2_PYTHON"),
    os.path.expanduser("~/.dingo/arbiter/bin/python"),
    str(Path(__file__).resolve().parents[4] / ".arbiter-venv" / "bin" / "python"),
)


# tslp 1.13 起自带全部文法；0.9.x 缺 blade/gherkin/gradle/lean/less/pug/
# razor/vb 八个文法，映射了但加载不出的语言会被静默降级（实测 2 万条
# 3,048 条 parser_unavailable），所以版本本身是硬门槛。
_MIN_TREE_SITTER_PACK_VERSION = (1, 13)


def _tree_sitter_pack_problems() -> list[str]:
    """探测 tree-sitter-language-pack：导入、版本 ≥1.13、python 文法可用。"""
    try:
        from tree_sitter_language_pack import get_parser
    except ImportError:
        return ["tree-sitter-language-pack missing"]
    try:
        from importlib.metadata import version

        raw = version("tree-sitter-language-pack")
        parts = []
        for piece in raw.strip().split(".")[:2]:
            digits = "".join(char for char in piece if char.isdigit())
            if not digits:
                return [f"tree-sitter-language-pack version unreadable ({raw})"]
            parts.append(int(digits))
        if tuple(parts) < _MIN_TREE_SITTER_PACK_VERSION:
            return [
                f"tree-sitter-language-pack {raw} < 1.13 (eight grammars missing, "
                "syntax checks silently degrade to parser_unavailable)"
            ]
    except Exception:
        pass  # 元数据缺失但包可导入：文法探测兜底
    try:
        if get_parser("python") is None:
            return ["tree-sitter-language-pack lacks the python grammar"]
    except Exception as exc:
        return [f"tree-sitter-language-pack broken ({exc})"]
    return []


def _check_structure_dependencies() -> None:
    """前置探测确定性检查的依赖（每进程一次）。

    硬依赖（yara-python / tree-sitter-language-pack ≥1.13 / Pygments）缺失
    直接报错并附安装命令——宁可启动即失败，不产出残缺结果。可选回退
    （phonenumbers / enry）缺失只汇总一条 WARNING。
    """
    global _structure_checked
    if _structure_checked:
        return
    _structure_checked = True
    from dingo.model.rule.repository_code_quality.rules import malware_rules

    problems = []
    yara = malware_rules.yara_status()
    if yara["status"] != "available":
        problems.append(f"yara-python unavailable ({yara.get('reason', 'unknown')})")
    try:
        import pygments.lexers  # noqa: F401
    except ImportError:
        problems.append("Pygments missing")
    problems.extend(_tree_sitter_pack_problems())
    if problems:
        raise RuntimeError(
            "RuleRepositoryCodeValidator requires: " + "; ".join(problems)
            + ". Install with: pip install 'dingo-python[repository]'"
        )
    optional = []
    try:
        import phonenumbers  # type: ignore  # noqa: F401
    except ImportError:
        optional.append("phonenumbers (international phone PII falls back to regex)")
    try:
        import enry  # type: ignore  # noqa: F401
    except (ImportError, OSError):
        optional.append("enry (language-audit enry fallback off)")
    if optional:
        logger.warning("optional tools missing: %s", "; ".join(optional))


def ensure_scanner_available(name: str, executable: str) -> None:
    """启用外部扫描器时前置探测（fail-fast）：不可用直接报错。"""
    key = (name, executable)
    if key not in _scanner_capability_cache:
        if name == "clamav":
            from .rules.clamav_scan import ClamAVBatchScanner

            scanner_type = ClamAVBatchScanner
        else:
            from .rules.gitleaks_scan import GitleaksBatchScanner

            scanner_type = GitleaksBatchScanner
        _scanner_capability_cache[key] = scanner_type(executable=executable).capability()
    capability = _scanner_capability_cache[key]
    if capability.get("status") != "available":
        hint = (
            "install ClamAV with a current signature database"
            if name == "clamav" else "install gitleaks >= 8.19 with the dir subcommand (GitHub Releases binary)"
        )
        version_info = f", version: {capability['version']}" if capability.get("version") else ""
        raise RuntimeError(
            f"{name} scanner enabled but unavailable "
            f"({capability.get('reason', 'unknown')}{version_info}); {hint}; "
            "see docs/repository_code_quality_environment.md"
        )


def ensure_syntax_arbiters() -> None:
    """Enable every syntax-arbitration tool by default, once per process.

    Real parsers (swift/clang/gfortran/iverilog/glslangValidator) and the
    pack2 cross-version interpreter are both wired in when available; any
    missing tool only degrades syntax verdicts back to single-parser mode
    instead of failing the run — but the degradation is announced upfront
    in one aggregated WARNING, not discovered in per-record results.
    """
    global _syntax_arbiters_ready
    if _syntax_arbiters_ready:
        return
    _syntax_arbiters_ready = True
    real = validator.RealParserArbiter()
    all_names = ("swift", "c", "cpp", "fortran", "verilog", "glsl")
    supported = [name for name in all_names if real.supports(name)]
    if supported:
        validator._SYNTAX_REAL_ARBITER = real
    missing = [name for name in all_names if name not in supported]
    if missing:
        # B 档降级要汇总说清：哪些语言只剩单源、结果里会看到什么。
        logger.warning(
            "syntax real-parser arbiters missing for %s (install swiftc/clang/gfortran/"
            "iverilog/glslangValidator as needed): those languages lose dual-source "
            "confirmation and fall back to single-source review",
            ", ".join(missing),
        )
    elif supported:
        logger.info("syntax real-parser arbiters ready: %s", ", ".join(supported))
    pack2_ready = False
    for candidate in _PACK2_PYTHON_CANDIDATES:
        if not candidate or not os.path.isfile(candidate):
            continue
        try:
            validator._SYNTAX_CROSS_CHECKER = validator.SyntaxCrossChecker(candidate)
            pack2_ready = True
            break
        except Exception as exc:  # probe 失败/包缺失：降级单面，不阻断
            logger.warning("syntax pack2 arbiter unavailable at %s: %s", candidate, exc)
    if not pack2_ready:
        logger.warning(
            "syntax cross-version arbiter unavailable (no candidate venv among %s): "
            "first-pass syntax errors will stand as failures without cross-check",
            " or ".join(candidate for candidate in _PACK2_PYTHON_CANDIDATES if candidate),
        )


def _default_schema() -> dict[str, Any]:
    """Strict main-QC schema; dependencies are preflighted separately."""
    schema_path = Path(__file__).resolve().parent / "rules" / "config" / "strict_schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    for key in ("language_label", "license", "pii_secret", "vice"):
        schema[key] = copy.deepcopy(validator.DEFAULT_SCHEMA[key])
    return schema


def record_issues(record: dict[str, Any], schema: dict[str, Any] | None = None) -> list[validator.Issue]:
    _check_structure_dependencies()
    ensure_syntax_arbiters()
    schema = schema or _default_schema()
    issues = validator.validate_schema(record, schema)
    issues.extend(validator.validate_clean_result_schema(record, schema))
    issues.extend(validator.validate_sha256(record, schema))
    issues.extend(validator.validate_content(record, schema.get("content", validator.DEFAULT_SCHEMA["content"]), schema))
    issues.extend(validator.validate_quality(record, schema.get("quality", validator.DEFAULT_SCHEMA["quality"]), schema))
    issues.extend(validator.validate_pii_secret(record, schema.get("pii_secret", validator.DEFAULT_SCHEMA["pii_secret"]), schema))
    issues.extend(validator.validate_license(record, schema.get("license", validator.DEFAULT_SCHEMA["license"]), schema))
    issues.extend(validator.validate_language_label(record, schema.get("language_label", validator.DEFAULT_SCHEMA["language_label"]), schema))
    issues.extend(validator.validate_illegal_content(record, schema.get("vice", validator.DEFAULT_SCHEMA["vice"]), schema))
    issues.extend(validator.validate_metadata(record, schema))
    issues.extend(validator.validate_language_postfix_consistency(record, schema))
    issues.extend(validator.validate_document_quality(record, schema))
    issues.extend(validator.validate_fence_duplicate_label(record, schema))
    return issues


def issue_disposition(code: str) -> str:
    if code in {"clamav_scan_error", "gitleaks_scan_error"}:
        return "not_evaluated"
    if code in validator.COVERAGE_ISSUE_CODES:
        return "not_evaluated"
    if code in validator.NON_FAILURE_ISSUE_CODES:
        return "review"
    return "fail"


def scanner_issues(record: dict[str, Any], config) -> list[validator.Issue]:
    """Optional content scanners, configured through Dingo evaluator extras."""
    content = record.get("content")
    if not isinstance(content, str) or not content:
        return []
    from .rules.clamav_scan import ClamAVBatchScanner
    from .rules.gitleaks_scan import GitleaksBatchScanner

    issues = []
    metric = getattr(config, "repository_scan_metric", "RuleRepositoryCodeValidator")
    scan_results = record.get("repository_scan_results")
    batch_results = scan_results.get(metric, {}) if isinstance(scan_results, dict) else {}
    for name, scanner_type in (("clamav", ClamAVBatchScanner), ("gitleaks", GitleaksBatchScanner)):
        if not getattr(config, f"{name}_enabled", False):
            continue
        timeout = getattr(config, f"{name}_timeout", 600 if name == "clamav" else 300)
        if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout < 1:
            raise ValueError(f"{name}_timeout must be a positive integer")
        if name in batch_results:
            result = batch_results[name]
            status = result["status"]
            signature = result.get("signature")
            rules = result.get("rules", ())
            reason = result.get("reason")
        else:
            executable = getattr(config, f"{name}_executable", "clamscan" if name == "clamav" else "gitleaks")
            ensure_scanner_available(name, executable)
            scanner = scanner_type(
                executable=executable,
                timeout=timeout,
            )
            file_meta = record.get("file_meta")
            file_name = record.get("file_name") or (file_meta.get("file_name") if isinstance(file_meta, dict) else None)
            scanned = scanner.scan_many([content.encode("utf-8", errors="replace")], [file_name])[0]
            status, signature, rules, reason = scanned.status, getattr(scanned, "signature", None), getattr(scanned, "rules", ()), scanned.reason
        if status == "hit":
            code = "malware_candidate" if name == "clamav" else "gitleaks_secret_candidate"
            detail = f"clamav={signature}" if name == "clamav" else "gitleaks=" + "/".join(rules[:8])
            issues.append(validator.Issue(code, "content", detail))
        elif status == "error":
            issues.append(validator.Issue(f"{name}_scan_error", "content", reason))
    return issues


@Model.rule_register("QUALITY_BAD_REPOSITORY_CODE_VALIDATOR", ["repository_code"])
class RuleRepositoryCodeValidator(BaseRule):
    """Run all per-record code_validator controls with their original issue codes."""

    _required_fields = [RequiredField.TRACK_ID, RequiredField.SOURCE, RequiredField.CONTENT, RequiredField.LANGUAGE]

    @classmethod
    def eval(cls, input_data: Data) -> EvalDetail:
        # 环境前置探测上提到 eval 入口：即使记录本身 invalid_json 走不到
        # 确定性检查，硬依赖缺失也要在首条记录处报错，不拖到整跑结束。
        _check_structure_dependencies()
        ensure_syntax_arbiters()
        input_issues = getattr(input_data, "repository_input_issues", None) or []
        issues = [] if any(item["code"] in {"invalid_json", "schema_not_object"} for item in input_issues) else record_issues(input_data.to_dict())
        for scanned in scanner_issues(input_data.to_dict(), cls.dynamic_config):
            existing = next((issue for issue in issues if issue.code == scanned.code), None)
            if existing is None:
                issues.append(scanned)
            else:
                existing.detail = f"{existing.detail or ''}; {scanned.detail}"
        labels = [f"CodeValidator.{issue.code}" for issue in issues]
        dispositions = [issue_disposition(issue.code) for issue in issues]
        reasons = [
            f"[{dispositions[index]}] {issue.field or 'record'}: {issue.detail or issue.code}"
            for index, issue in enumerate(issues)
        ]
        for finding in input_issues:
            labels.append(f"CodeValidator.{finding['code']}")
            reasons.append(f"[fail] {finding['reason']}")
            dispositions.append("fail")
        for finding in getattr(input_data, "repository_duplicate_findings", None) or []:
            code = finding.get("code") or {
                "Similarity.Normalized_Token_Duplicate": "normalized_duplicate",
                "Similarity.Token_Shingle_Near_Duplicate": "near_duplicate",
            }.get(finding.get("label"))
            if code is None:
                # Unknown finding shape: surface it for review instead of
                # crashing the whole evaluation run.
                labels.append(str(finding.get("label") or "Similarity.Unknown_Duplicate"))
                reasons.append(f"[review] unresolved duplicate finding: {finding.get('reason', finding)}")
                dispositions.append("review")
                continue
            # Document duplicates carry their tiered disposition from the
            # converter (pass = boilerplate/popular-template exemption).
            disposition = finding.get("disposition") or issue_disposition(code)
            labels.append(str(finding.get("label") or f"CodeValidator.{code}"))
            reasons.append(f"[{disposition}] {finding.get('reason', code)}")
            dispositions.append(disposition)
        failed = "fail" in dispositions
        reviewed = "review" in dispositions
        return EvalDetail(
            metric=cls.__name__,
            status=failed,
            verdict="issue" if failed else "warning" if reviewed else "pass",
            score=0 if failed else 1,
            label=labels or ["QUALITY_GOOD"],
            reason=reasons or ["All code_validator record checks passed."],
            statistics={
                "failed_records": int(failed),
                "review_records": int(reviewed),
                "coverage_gap_records": int("not_evaluated" in dispositions),
            },
        )
