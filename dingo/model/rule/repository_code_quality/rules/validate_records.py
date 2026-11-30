#!/usr/bin/env python3
"""Stream validator for code-record JSONL datasets.

Checks implemented:
- G01-01 schema shape and required fields.
- G01-02 sha256(content) identity consistency.
- G03-01 content validity and obvious non-content placeholders/errors.
- G04-01 exact duplicate sha256 detection.
"""

from __future__ import annotations
import argparse
import bz2
import codecs
import collections
import contextlib
import gzip
import hashlib
import json
import os
import re
import shutil
import signal
import sqlite3
import struct
import sys
import tempfile
import threading
import time
import unicodedata
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Iterator, Sequence
from urllib.parse import unquote, urlparse, urlsplit

try:
    import unicodedata2 as unicode_data  # type: ignore[import-not-found]
except ImportError:
    unicode_data = unicodedata

try:
    import regex as unicode_regex  # type: ignore[import-not-found]
except ImportError:
    unicode_regex = None


DEFAULT_SCHEMA: dict[str, Any] = {
    "required_fields": ["track_id", "source", "content", "language"],
    "field_aliases": {
        "sha256": ["dedup_content_sha256"],
    },
    "fields": {
        "track_id": {"types": ["string", "integer"], "non_empty": True},
        "sha256": {"types": ["string"], "non_empty": True, "regex": r"^[0-9a-f]{64}$"},
        "source": {"types": ["string"], "non_empty": True, "regex": r"^(s3://|https?://|file://|/|[A-Za-z0-9_.-]+$)"},
        "content": {"types": ["string"], "non_empty": True},
        "language": {
            "types": ["string"],
            "non_empty": True,
            # 字符集含 ()'* ：go-enry 官方语言名 Graphviz (DOT)、Ren'Py、F*
            # 含这些字符（2026-11-13 5 万抽样 4 条 field_regex_mismatch 根因）
            "regex": r"^[A-Za-z0-9_+#./()'* -]{1,64}$",
        },
    },
    "content": {
        "replacement_char_max_count": 20,
        "replacement_char_max_ratio": 0.01,
        "illegal_control_char_max_count": 0,
        "short_placeholder_max_chars": 32,
        "short_error_max_chars": 128,
        "truncation_detection_enabled": True,
        "syntax_validation_enabled": True,
        "truncation_min_chars": 80,
        "truncation_max_chars": 2_000_000,
        "truncation_tail_bytes": 512,
    },
    "quality": {
        "private_use_comment_max_count": 20,
        "contextual_format_char_max_count": 0,
        "extreme_min_chars": 20,
        "extreme_max_chars": 2_000_000,
        "extreme_max_line_length": 20_000,
        "extreme_avg_line_length": 1_000,
        "low_info_min_chars": 200,
        "low_info_compression_ratio": 0.08,
        "low_info_unique_line_ratio": 0.08,
    },
    "vice": {
        "illegal_content_enabled": True,
        "political_enabled": True,
    },
    "pii_secret": {
        "pii_secret_enabled": True,
        "secret_enabled": True,
        "pii_enabled": True,
        "malware_enabled": True,
        "yara_enabled": True,
        "max_findings_per_kind": 8,
    },
    "language_label": {
        "language_label_enabled": True,
    },
    "license": {
        "license_enabled": True,
        "copyright_enabled": True,
        "banner_enabled": True,
        "confidentiality_enabled": True,
        "boilerplate_enabled": True,
    },
}

ISSUE_GROUP: dict[str, str] = {
    "invalid_json": "G01-01",
    "invalid_utf8": "G01-01",
    "schema_not_object": "G01-01",
    "missing_required": "G01-01",
    "empty_required": "G01-01",
    "field_type_mismatch": "G01-01",
    "field_length_out_of_range": "G01-01",
    "field_regex_mismatch": "G01-01",
    "clean_result_field_type": "G01-01",
    "clean_result_dropped": "G01-01",
    "clean_result_module_missing": "G01-01",
    "clean_result_module_type": "G01-01",
    "byte_length_mismatch": "G01-01",
    "sha256_mismatch": "G01-02",
    "content_empty": "G03-01",
    "invalid_unicode": "G03-01",
    "illegal_control_chars": "G03-01",
    "placeholder_content": "G03-01",
    "error_placeholder_content": "G03-01",
    "syntax_error": "G03-01",
    "truncated_code": "G03-01",
    "sha256_uncomputable": "G01-02",
    "generated_artifact": "G03-02",
    "dependency_build_cache_path": "G03-02",
    "archive_artifact": "G03-02",
    "contextual_character_anomaly": "G03-01",
    "extreme_length": "G03-01",
    "low_information": "G03-02",
    "template_code": "G03-02",
    "duplicate_sha256": "G04-01",
    "normalized_duplicate": "G04-02",
    "near_duplicate": "G04-02",
    "control_character_literal_review": "G03-01",
    "terminal_nul_review": "G03-01",
    "terminal_dos_eof_review": "G03-01",
    "contextual_format_character_review": "G03-01",
    "dependency_build_cache_path_review": "G03-02",
    "generated_artifact_review": "G03-02",
    "template_code_review": "G03-02",
    "syntax_parser_unavailable": "N00-01",
    "syntax_grammar_untrusted": "N00-01",
    "syntax_dialect_ambiguous": "N00-01",
    "hardcoded_secret": "G02-01",
    "credential_assignment_secret": "G02-01",
    "gitleaks_secret_candidate": "G02-01",
    "gitleaks_scan_error": "G02-01",
    "personal_identifier_pii": "G02-02",
    "contact_pii": "G02-02",
    "reportable_ip_pii": "G02-02",
    "malware_candidate": "G02-03",  # 病毒恶意：行为规则候选（模型终判在模型层）
    "clamav_scan_error": "G02-03",  # 扫描执行失败，待补扫；不作为恶意命中交模型
    "malware_signature_hit": "G02-03",  # 病毒恶意：YARA 签名命中（复核级,2026-11-18 降级——随机 2 万复核 FP ~74%,签名是模式匹配不理解上下文,终判交模型层）
    "illegal_content_candidate": "G02-04",  # 黄赌毒：规则提取候选（终判走模型层）
    "political_content_candidate": "G02-05",  # 涉政：规则提取候选（终判走模型层）
    "pii_masking_audit": "G02-02",
    "pii_step1_fail": "G02-02",  # 三步验证：检测不一致（漏掩，2026-11-17 用户拍板升硬失败）
    "pii_step2_fail": "G02-02",  # 三步验证：span 不对齐（掩码错误，硬失败）
    "pii_step3_fail": "G02-02",  # 三步验证：替换文本不正确（掩码错误，硬失败）
    "pii_leak": "G02-02",
    "pii_step1_review": "G02-02",  # 单源电池残余（independent<=3），复核级  # 确定性 FAIL：管线发现+声称掩码+PII 仍在交付 content（双检测器一致）
    "language_label_mismatch": "G01-02",  # v4 fail(A)：确定性解析器/双签名确认语言标签错（2026-11-16 整合语言引擎）
    "language_label_review": "G01-02",  # v4 fail(B)：单源证据怀疑错标，复核
    "secret_leak": "G02-01",  # 确定性 FAIL：厂商强格式密钥（PEM/AKIA/ghp_ 等）——按维度归 Secret，不借道 G03-01
    "license_present": "G02-06",  # 六类头部噪声之一 license：确定性硬失败（1130 版先做）
    "copyright_notice": "G02-06",  # 六类之一 copyright：版权声明/作者署名硬失败（2026-11-16 上线）
    "generated_banner": "G02-06",  # 六类之一 generated_banner：工具生成指纹横幅硬失败（2026-11-16 上线）
    "confidentiality_notice": "G02-06",  # 六类之一 confidentiality：保密/出口管制声明硬失败（2026-11-16 上线）
    "other_boilerplate": "G02-06",  # 六类之一 other_boilerplate：front-matter/MUMPS/modeline 样板硬失败（2026-11-16 上线）
    "license_unresolved": "G02-06",  # 许可证弱信号规则拿不准：边界复核
    "decode_warning_review": "G01-03",
    "text_encoding_review": "G01-03",
    "crawl_date_review": "G01-03",
    "synthetic_mark_review": "G01-03",
    "structured_content_duplicate": "G04-02",
    "stub_document_review": "G03-02",
    "link_farm_review": "G03-02",
    "syntax_cross_version_review": "N00-01",  # grammar 版本缺口是覆盖问题非数据问题（11-13 全量复核裁定出复核池）
    "language_postfix_mismatch_review": "G01-02",
    "structured_content_near_duplicate": "G04-02",
    "fence_duplicate_label_review": "G03-02",
    # G03-03 统计质量信号（2026-11-18 新增，llm-codekit 口径对齐，全确定性硬失败——
    # 用户拍板：只能复核级的宁愿不要，阈值全部收在类别判定域）
    "line_duplication": "G03-03",  # 行重复率：文档内行级冗余（跨记录去重由 G04 负责）
    "char_composition": "G03-03",  # 字符构成比类极端异常：字母/数字/空白/0x词
    "encoded_blob": "G03-03",  # base64/hex 字节串/unicode 转义编码数据块
    "binary_signature": "G03-03",  # 二进制内容：头部魔法数或 NUL 密度
}

# Stable detector family used by post-validation review and overturn-rate reports.
# Keep this separate from control IDs: one detector can support multiple controls.
ISSUE_DETECTOR: dict[str, str] = {
    **{code: "schema_rule" for code in {
        "schema_not_object", "missing_required", "empty_required",
        "field_type_mismatch", "field_length_out_of_range", "field_regex_mismatch",
        "clean_result_missing", "clean_result_field_type", "clean_result_dropped",
        "clean_result_module_missing", "clean_result_module_type",
    }},
    "invalid_json": "json_parser",
    "invalid_utf8": "utf8_decoder",
    "sha256_mismatch": "sha256_rule",
    "sha256_uncomputable": "sha256_rule",
    **{code: "content_rule" for code in {
        "content_empty", "placeholder_content", "error_placeholder_content",
    }},
    **{code: "unicode_rule" for code in {
        "invalid_unicode", "illegal_control_chars", "contextual_character_anomaly",
        "control_character_literal_review", "terminal_nul_review",
        "terminal_dos_eof_review", "contextual_format_character_review",
    }},
    **{code: "tree_sitter" for code in {
        "syntax_error", "truncated_code", "syntax_parser_unavailable",
        "syntax_grammar_untrusted", "syntax_dialect_ambiguous",
    }},
    "generated_artifact": "artifact_rule",
    "generated_artifact_review": "artifact_rule",
    "dependency_build_cache_path": "path_rule",
    "dependency_build_cache_path_review": "path_rule",
    "archive_artifact": "path_rule",
    "extreme_length": "length_rule",
    "low_information": "information_rule",
    "template_code": "template_rule",
    "template_code_review": "template_rule",
    "duplicate_sha256": "sha256_deduplicator",
    "normalized_duplicate": "pygments_tokenizer",
    "near_duplicate": "minhash_jaccard",
    "hardcoded_secret": "secret_rule",
    "credential_assignment_secret": "secret_rule",
    "gitleaks_secret_candidate": "gitleaks_scanner",
    "gitleaks_scan_error": "gitleaks_scanner",
    "personal_identifier_pii": "pii_rule",
    "contact_pii": "pii_rule",
    "reportable_ip_pii": "pii_rule",
    "malware_candidate": "malware_rule",
    "clamav_scan_error": "clamav_scanner",
    "malware_signature_hit": "yara_rule",
    "illegal_content_candidate": "illegal_content_rule",
    "political_content_candidate": "illegal_content_rule",
    "pii_masking_audit": "pii_rule",
    "secret_leak": "secret_rule",
    "pii_step1_fail": "pii_rule",
    "pii_leak": "pii_rule",
    "language_label_mismatch": "language_rule",
    "language_label_review": "language_rule",
    "pii_step2_fail": "pii_rule",
    "pii_step3_fail": "pii_rule",
    "license_present": "license_rule",
    "copyright_notice": "copyright_rule",
    "generated_banner": "header_rule",
    "confidentiality_notice": "header_rule",
    "other_boilerplate": "header_rule",
    "license_unresolved": "license_rule",
    "decode_warning_review": "metadata_rule",
    "text_encoding_review": "metadata_rule",
    "crawl_date_review": "metadata_rule",
    "synthetic_mark_review": "metadata_rule",
    "structured_content_duplicate": "content_hash_deduplicator",
    "stub_document_review": "document_rule",
    "link_farm_review": "document_rule",
    "syntax_cross_version_review": "tree_sitter",
    "language_postfix_mismatch_review": "metadata_rule",
    "structured_content_near_duplicate": "content_hash_deduplicator",
    "fence_duplicate_label_review": "document_rule",
    "line_duplication": "stat_signal_rule",
    "char_composition": "stat_signal_rule",
    "encoded_blob": "stat_signal_rule",
    "binary_signature": "stat_signal_rule",
}

# review 类控制项名下的确定性失败码：维度归属留在自己的控制项（如
# secret_leak 属 G02-01），但记录判失败、控制项可同时展示失败与复核两种计数。
# mixed 控制项名下的【确定性失败码】显式全集（2026-11-16 维度归位后扩面；
# 加新失败码必须登记此处，金名单测试 test_deterministic_fail_code_registry 会拦漏）
CONTROL_DETERMINISTIC_FAIL_CODES = {
    # G01-01 schema
    "invalid_json", "invalid_utf8", "schema_not_object", "missing_required",
    "empty_required", "field_type_mismatch", "field_length_out_of_range",
    "field_regex_mismatch", "clean_result_missing", "clean_result_field_type",
    "clean_result_dropped", "clean_result_module_missing", "clean_result_module_type",
    "byte_length_mismatch",
    # G01-02 身份
    "sha256_mismatch", "sha256_uncomputable", "language_label_mismatch",
    # G02 敏感内容确定性泄漏
    "secret_leak", "pii_leak",
    # G02-02 PII 掩码三步验证（2026-11-17 用户拍板：掩码正确=PASS 不报，
    # 掩码错误（漏掩/span 不对齐/替换破坏上下文）=确定性失败）
    "pii_step1_fail", "pii_step2_fail", "pii_step3_fail",
    # G02-06 头部噪声六类
    "license_present", "copyright_notice", "generated_banner",
    "confidentiality_notice", "other_boilerplate",
    # G03-01 有效性
    "content_empty", "placeholder_content", "error_placeholder_content",
    "invalid_unicode", "illegal_control_chars", "contextual_character_anomaly",
    "syntax_error", "truncated_code", "extreme_length",
    # G03-02 质量
    "generated_artifact", "low_information", "template_code",
    "archive_artifact", "dependency_build_cache_path",
    # G03-03 统计信号（行重复/字符构成/编码块/二进制签名）——全确定性硬失败
    "line_duplication", "char_composition", "encoded_blob", "binary_signature",
    # G04-02 token 重复
    "normalized_duplicate", "near_duplicate",
}
# G02 敏感内容族的默认模型复核排除集（含 G02-03 恶意候选——不进本项目模型复核）
CONTROL_STATUS_KIND = {
    "G01-01": "mixed",  # byte_length_stage 复核码同维度（2026-11-16 维度归位）
    "G01-02": "mixed",
    "G01-03": "review",
    "G02-01": "mixed",  # 维度内混合：secret_leak 硬失败 + Secret 候选复核
    "G02-02": "mixed",  # 维度内混合：pii_leak + 掩码三步验证码（step1/2/3）硬失败 + PII 候选复核
    "G02-03": "review",  # 病毒恶意：YARA 签名+行为候选均复核级,终判在模型层(签名降级,FP ~74%)
    "G02-04": "review",  # 黄赌毒：规则提取候选复核（模型终判在模型层）
    "G02-05": "review",  # 涉政：规则提取候选复核（模型终判在模型层）
    "G02-06": "mixed",
    "G03-01": "mixed",
    "G03-02": "mixed",
    "G03-03": "hard_gate",  # 统计信号（行重复/字符构成/编码块/二进制签名）：全确定性失败（2026-11-18 用户拍板复核级不要）
    "G04-01": "hard_gate",
    "G04-02": "mixed",
    # R00-01 已于 2026-11-16 退役：全部边界复核码按维度归位到各自 G 控制项
    "N00-01": "coverage",
}

# 通用推导：review/mixed 控制项名下的非确定性码即复核码（2026-11-16 起按
# 维度归位后不再维护硬编码控制项集合——加新控制项自动生效）
REVIEW_ISSUE_CODES = {
    code
    for code, control_id in ISSUE_GROUP.items()
    if CONTROL_STATUS_KIND.get(control_id) in {"review", "mixed"}
} - CONTROL_DETERMINISTIC_FAIL_CODES

PII_SECRET_ISSUE_CODES = {
    code for code, control_id in ISSUE_GROUP.items()
    if control_id in {"G02-01", "G02-02", "G02-03", "G02-04", "G02-05"}
}
# G02-06 头部噪声家族（license 先行，后续 copyright/spdx/generated_banner/
# confidentiality/other_boilerplate 同入）：license_present 是失败码，
# license_unresolved 在 R00-01 名下；两者都不进默认模型复核集。
LICENSE_ISSUE_CODES = {"license_present", "license_unresolved", "copyright_notice", "generated_banner", "confidentiality_notice", "other_boilerplate"}
METADATA_REVIEW_ISSUE_CODES = {
    code for code, control_id in ISSUE_GROUP.items() if control_id == "G01-03"
}
# Empirical full-content review on the 40-object v001 run found these hard-fail
# rules materially more prone to contextual/parser false positives. Keep this
# set narrow; deterministic duplicate, path and encoding evidence does not need
# routine model review.
HIGH_FALSE_POSITIVE_REVIEW_CODES = {
    "contextual_character_anomaly",
    "syntax_error",
    "template_code",
}
COVERAGE_ISSUE_CODES = {
    code for code, control_id in ISSUE_GROUP.items() if control_id == "N00-01"
}
# 2026-11-16 起 N00 覆盖码不再进默认模型复核集（占 89% 且无案可审——
# 覆盖声明要的是按语言抽样 fallback，不是逐条裁决；review 工具的覆盖
# schema 通道按需显式选择，不靠默认集）
DEFAULT_MODEL_REVIEW_ISSUE_CODES = (
    REVIEW_ISSUE_CODES | HIGH_FALSE_POSITIVE_REVIEW_CODES
) - PII_SECRET_ISSUE_CODES - LICENSE_ISSUE_CODES
NON_FAILURE_ISSUE_CODES = (
    REVIEW_ISSUE_CODES | COVERAGE_ISSUE_CODES | PII_SECRET_ISSUE_CODES
) - CONTROL_DETERMINISTIC_FAIL_CODES


CONTROL_LABELS = {
    "G01-01": "Schema 与必要字段",
    "G01-02": "内容身份一致性",
    "G03-01": "内容有效性",
    "G03-02": "内容质量异常",
    "G03-03": "统计质量信号（行重复/字符构成/编码块/二进制签名）",
    "G04-01": "Exact 重复",
    "G04-02": "代码 Token 完全重复与近重复",
    "N00-01": "语法检查覆盖",
    "G02-01": "密钥与凭据（Secret，含确定性泄漏）",
    "G02-02": "个人信息与敏感数据（PII，含确定性泄漏）",
    "G02-03": "病毒和恶意内容（签名硬失败 + 行为候选复核）",
    "G02-04": "黄赌毒（规则提取候选复核，终判走模型层）",
    "G02-05": "政治敏感内容（规则提取候选复核，终判走模型层）",
    "G01-03": "元数据完整性（复核）",
    "G02-06": "许可证合规（License 头部噪声硬失败）",
}

PLACEHOLDERS = {
    "",
    "n/a",
    "na",
    "null",
    "none",
    "undefined",
    "nil",
    "empty",
    "-",
    "--",
}

ERROR_PATTERNS = [
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\b(404|403|500|502|503|504)\b",
        r"\bnot\s+found\b",
        r"\baccess\s+denied\b",
        r"\bforbidden\b",
        r"\bunauthorized\b",
        r"\bpermission\s+denied\b",
        r"\brequest\s+failed\b",
        r"\bfetch\s+failed\b",
        r"\bextract(?:ion)?\s+failed\b",
    )
]

MOJIBAKE_PATTERNS = [
    "â€™",
    "â€œ",
    "â€",
    "ðŸ",
    "�",
]

MOJIBAKE_SEQUENCE_PATTERNS = [
    re.compile(r"Ã[\u0080-\u00bf\u2010-\u203a]"),
    re.compile(r"Â[\u0080-\u00bf\u2010-\u203a]"),
]


NON_ASCII_CHAR_RE = re.compile(r"[^\x00-\x7f]")
# 控制字符候选与孤立代理对的预筛：避免对全文做逐字符 Python 循环。
# 范围与原逐字符口径一致：C0（除 \t \n \r）+ C1（U+007F-U+009F）。
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
_SURROGATE_RE = re.compile(r"[\ud800-\udfff]")


def _latin1_roundtrip_repair(content: str) -> str | None:
    """尝试 Latin-1→UTF-8 roundtrip 修复 mojibake；无法无损还原返回 None。

    判定标准：内容含非 ASCII 字符，Latin-1 编码→UTF-8 解码后发生变化，
    且修复结果不含替换符。纯 ASCII / 修复后不变 / 修复产生替换符返回 None。
    """
    if not content or not NON_ASCII_CHAR_RE.search(content):
        return None
    try:
        repaired = content.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return None
    if repaired == content or "\ufffd" in repaired:
        return None
    return repaired


ANSI_CSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
UNICODE_UNASSIGNED_RE = unicode_regex.compile(r"\A\p{Cn}\Z") if unicode_regex else None
CURRENT_UNICODE_ASSIGNMENT_AVAILABLE = UNICODE_UNASSIGNED_RE is not None or unicode_data is not unicodedata

FORM_FEED_LANGUAGES = {
    "c",
    "common lisp",
    "cpp",
    "emacs lisp",
    "fortran",
    "lisp",
    "objective-c",
    "pascal",
    "plaintext",
    "python",
    "roff",
    "scheme",
    "text",
}
FORM_FEED_SUFFIXES = {
    ".c",
    ".cc",
    ".cpp",
    ".el",
    ".f",
    ".f90",
    ".lisp",
    ".man",
    ".md",
    ".pas",
    ".py",
    ".roff",
    ".rst",
    ".scm",
    ".txt",
}
ICON_CONTEXT_TOKENS = {"font", "glyph", "icon", "nerd", "powerbar", "powerline", "statusbar",
                       "status-icons", "icons", "nerd-font", "nerd_font", "emoji"}
# 状态图标配置的典型键名（waybar/polybar/terminal 配置里用 emoji/私用区做 icon）
_STATUS_ICON_CONFIG_RE = re.compile(
    r'"(?:status-icons|icons|format-icons|tooltip-format-icons)"\s*:', re.IGNORECASE
)

GENERATED_PATH_PATTERNS = [
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"(^|/)(target|build|dist|out)/generated",
        r"generated[-_/]sources",
        r"(^|/)(R|BuildConfig)\.java$",
        r"\.(pb|grpc|thrift|avro)\.java$",
    )
]

PATH_FIELDS = ("repo_file_path", "file_name", "original_filename", "content_s3_path")
DEPENDENCY_BUILD_CACHE_DIRS = {
    ".git",
    "__pycache__",
    "node_modules",
    "vendor",
    "third_party",
    "dist",
    "build",
    "target",
    ".next",
    ".nuxt",
}
STRONG_DEPENDENCY_CACHE_DIRS = {
    ".git",
    "__pycache__",
    "node_modules",
    "vendor",
    "third_party",
    ".next",
    ".nuxt",
}
AMBIGUOUS_BUILD_DIRS = {"build", "dist", "target"}
GENERATED_BUILD_PATH_SEGMENTS = {
    "classes",
    "generated",
    "generated-sources",
    "src_managed",
    "tmp",
}
BUILD_SOURCE_FILENAME_RE = re.compile(
    r"^(?:build\.gradle(?:\.kts)?|webpack(?:\.[^.]+)*\.config\.[^.]+|"
    r"documentation\.(?:rb|py)|[^.]*build[^.]*\.(?:rb|py|sh|ps1)|[^.]+\.mk)$",
    re.IGNORECASE,
)
GENERATED_FILENAME_MARKERS = {"generated", "autogenerated", "minified", "bundle", "bundled"}
ARCHIVE_SUFFIXES = (
    ".tar.gz",
    ".tar.bz2",
    ".tar.xz",
    ".tgz",
    ".tbz2",
    ".zip",
    ".tar",
    ".gz",
    ".bz2",
    ".xz",
    ".jar",
    ".rar",
    ".7z",
)

GENERATED_CONTENT_PATTERNS = [
    re.compile(pattern, re.IGNORECASE | re.MULTILINE | re.DOTALL)
    for pattern in (
        r"\bcode\s+generated(?:\s+by\b|[.!]?\s+do\s+not\s+edit\b)",
        r"\bgenerated\s+code\b.{0,160}\bdo\s+not\s+edit\b",
        r"\b(?:this\s+)?(?:file|class|client|script|source|api\s+report|markdown)\s+"
        r"(?:is|was|has\s+been)\s+(?:auto(?:matically)?[- ]?)?generated\b",
        r"<auto-generated\b",
        r"^[ \t]*(?://+|#+|/\*+|\*+|--+|REM\b|<!--)?[^\n]{0,80}@generated\b(?![\w/-])",
        r"\bdo\s+not\s+edit\b.{0,160}\bgenerated\s+by\b",
        r"\bgenerated\s+by\b.{0,160}\bdo\s+not\s+edit\b",
        r"\bgenerated\s+by\s+(?:the\s+)?[^\n]{0,100}"
        r"(?:generator|codegen|protoc|swagger|openapi|doxygen|vivado|pod::man|alembic|xmldocmd)\b",
    )
]

TEMPLATE_CONTENT_PATTERNS = [
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"todo auto-generated method stub",
        r"todo implement (?:this|me)",
        r"notimplemented(?:exception|error)",
    )
]

NON_PRODUCTION_PATH_SEGMENTS = {
    "__tests__",
    "fixture",
    "fixtures",
    "mock",
    "mocks",
    "spec",
    "specs",
    "test",
    "tests",
    "testing",
}
NON_PRODUCTION_FILENAME_RE = re.compile(
    r"(?:^|[._-])(?:test|tests|spec|mock|fake|fixture|contract)(?:[._-]|$)|"
    r"(?:test|tests|spec|mock|fake|fixture|contract)\.(?:java|kt|cs|py|js|ts|tsx)$",
    re.IGNORECASE,
)
ABSTRACT_OR_INTERFACE_RE = re.compile(
    r"\babstract\s+class\b|\b(?:public\s+|protected\s+|private\s+|internal\s+)?interface\s+\w+|"
    r"@abstractmethod\b|\bclass\s+\w+\s*\([^)]*\b(?:ABC|Protocol)\b",
    re.IGNORECASE,
)
EXTENSION_POINT_CLASS_RE = re.compile(
    r"\bclass\s+(?:Base\w*|Abstract\w*|\w*(?:Provider|Adapter|Backend|Plugin|Step))\b",
    re.IGNORECASE,
)
BRACE_METHOD_RE = re.compile(
    r"(?ms)^[ \t]*(?:(?:public|protected|private|internal|static|final|virtual|override|async|"
    r"synchronized|sealed|partial|unsafe|new)\s+)*(?:[\w.$?<>\[\],]+\s+)+(?P<name>\w+)\s*"
    r"\([^;{}]*\)\s*(?:throws\s+[^{]+)?\{(?P<body>[^{}]*)\}",
)
PLACEHOLDER_MARKER_RE = re.compile(
    r"todo\s+(?:auto-generated\s+method\s+stub|implement\s+(?:this|me))",
    re.IGNORECASE,
)
UNCONDITIONAL_NOT_IMPLEMENTED_RE = re.compile(
    r"^throw\s+new\s+(?:System\.)?NotImplementedException\s*\([^;]*\)\s*;?$",
    re.IGNORECASE,
)
PLACEHOLDER_RETURN_RE = re.compile(
    r"^return\s+(?:null|0(?:\.0+)?|false|true|\"\"|''|default(?:\s*\([^)]*\))?)\s*;?$",
    re.IGNORECASE,
)

TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|\d+")
STRUCTURED_CONTENT_LANGUAGES = {
    "asciidoc",
    "bibtex",
    "csv",
    "desktop",
    "dotenv",
    "gettext",
    "gettext catalog",
    "html",
    "ini",
    "json",
    "json with comments",
    "jsonc",
    "markdown",
    "md",
    "mdx",          # 2026-11-17：markdown 超集变体，归文档容器不判语法
    "rmarkdown",    # R+markdown 混合文档容器
    "plaintext",
    "properties",
    "restructuredtext",
    "rst",
    "rtf",
    "shellsession",
    "text",
    "tex",
    "latex",
    "toml",
    "tsv",
    "xml",
    "yaml",
    "yml",
}
STRUCTURED_CONTENT_SUFFIXES = {
    ".adoc",
    ".asciidoc",
    ".bib",
    ".csv",
    ".desktop",
    ".htm",
    ".html",
    ".ini",
    ".json",
    ".jsonc",
    ".md",
    ".markdown",
    ".org",
    ".plist",
    ".po",
    ".pot",
    ".properties",
    ".rst",
    ".rtf",
    ".service",
    ".socket",
    ".text",
    ".tex",
    ".timer",
    ".toml",
    ".tsv",
    ".txt",
    ".xml",
    ".yaml",
    ".yml",
}
STRUCTURED_CONTENT_FILENAMES = {
    "cargo.lock",
    "gemfile.lock",
    "pdm.lock",
    "poetry.lock",
    "yarn.lock",
}
TOKEN_SHINGLE_SIZE = 5
MIN_FINGERPRINT_TOKENS = 30
MIN_FINGERPRINT_SHINGLES = 10
PYGMENTS_LEX_TIMEOUT_SECONDS = 2.0
CODE_KEYWORDS = {
    "abstract",
    "assert",
    "boolean",
    "break",
    "byte",
    "case",
    "catch",
    "char",
    "class",
    "const",
    "continue",
    "default",
    "do",
    "double",
    "else",
    "enum",
    "extends",
    "false",
    "final",
    "finally",
    "float",
    "for",
    "goto",
    "if",
    "implements",
    "import",
    "instanceof",
    "int",
    "interface",
    "long",
    "native",
    "new",
    "null",
    "package",
    "private",
    "protected",
    "public",
    "return",
    "short",
    "static",
    "strictfp",
    "super",
    "switch",
    "synchronized",
    "this",
    "throw",
    "throws",
    "transient",
    "true",
    "try",
    "void",
    "volatile",
    "while",
}


@dataclass
class Issue:
    code: str
    field: str | None = None
    detail: str | None = None


REPORT_EXCERPT_MAX_CHARS = 480
REPORT_EXCERPT_CONTEXT_CHARS = 180
REPORT_SECRET_PATTERNS = (
    (
        re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b"),
        "[REDACTED_EMAIL]",
    ),
    (re.compile(r"AKIA[0-9A-Z]{16}"), "[REDACTED_AWS_ACCESS_KEY]"),
    (
        re.compile(r"(?i)(github_pat_|gh[pousr]_|sk-)[A-Za-z0-9_\-]{12,}"),
        "[REDACTED_TOKEN]",
    ),
    (
        re.compile(
            r"(?i)((?:api[_-]?key|access[_-]?token|secret|password)\s*[:=]\s*)"
            r"([^\s,;]{6,})"
        ),
        r"\1[REDACTED]",
    ),
    (
        re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
        "[REDACTED_JWT]",
    ),
)


def _first_pattern_position(content: str, patterns: Sequence[re.Pattern[str]]) -> int | None:
    positions = [match.start() for pattern in patterns if (match := pattern.search(content))]
    return min(positions) if positions else None


def _issue_excerpt_focus(
    content: str,
    issue: Issue,
    record: dict[str, Any],
) -> tuple[int, int]:
    code = issue.code
    if code == "generated_artifact":
        matches = [match for pattern in GENERATED_CONTENT_PATTERNS if (match := pattern.search(content))]
        if matches:
            match = min(matches, key=lambda item: item.start())
            return match.start(), match.end()
    if code in {"template_code", "template_code_review"}:
        matches = [match for pattern in TEMPLATE_CONTENT_PATTERNS if (match := pattern.search(content))]
        if matches:
            match = min(matches, key=lambda item: item.start())
            return match.start(), match.end()
    if code == "illegal_control_chars":
        literal_positions = control_character_literal_positions(content, record)
        for index, character in enumerate(content):
            codepoint = ord(character)
            if not ((codepoint < 32 and character not in "\t\n\r") or 127 <= codepoint <= 159):
                continue
            if is_allowed_control_character(content, index, record):
                continue
            if index in literal_positions:
                continue
            if character == "\x00" and is_terminal_nul(content, index, record):
                continue
            if character == "\x1a" and is_terminal_dos_eof(content, index):
                continue
            return index, index + 1
    if code == "control_character_literal_review":
        positions = control_character_literal_positions(content, record)
        if positions:
            index = min(positions)
            return index, index + 1
    if code == "terminal_nul_review":
        for index, character in enumerate(content):
            if character == "\x00" and is_terminal_nul(content, index, record):
                return index, index + 1
    if code == "terminal_dos_eof_review":
        for index, character in enumerate(content):
            if character == "\x1a" and is_terminal_dos_eof(content, index):
                return index, index + 1
    if code == "invalid_unicode":
        detail = issue.detail or ""
        if "surrogate=" in detail:
            for index, character in enumerate(content):
                if unicode_category(character) == "Cs":
                    return index, index + 1
        if "replacement=" in detail:
            position = content.find("\ufffd")
            if position >= 0:
                return position, position + 1
        for marker in MOJIBAKE_PATTERNS:
            position = content.find(marker)
            if position >= 0:
                return position, position + len(marker)
        sequence_matches = [
            match
            for pattern in MOJIBAKE_SEQUENCE_PATTERNS
            if (match := pattern.search(content))
        ]
        if sequence_matches:
            match = min(sequence_matches, key=lambda item: item.start())
            return match.start(), match.end()
    if code in {"contextual_character_anomaly", "contextual_format_character_review"}:
        for index, character in enumerate(content):
            category = unicode_category(character)
            if category == "Cf":
                language = record.get("language")
                paths = get_path_values(record)
                if is_expected_script_format_character(content, index, language, paths):
                    continue
                reviewable = is_reviewable_format_character(
                    content,
                    index,
                    language,
                    paths,
                )
                if code == "contextual_character_anomaly" and reviewable:
                    continue
                if code == "contextual_format_character_review" and not reviewable:
                    continue
            if category in {"Cf", "Co", "Cn"}:
                return index, index + 1
    if code == "extreme_length":
        offset = 0
        best_offset = 0
        best_length = -1
        for line in content.splitlines(keepends=True) or [content]:
            if len(line) > best_length:
                best_offset = offset
                best_length = len(line)
            offset += len(line)
        return best_offset, best_offset
    if code == "low_information":
        lines = [line.strip() for line in content.splitlines() if line.strip()]
        if lines:
            repeated, _ = collections.Counter(lines).most_common(1)[0]
            position = max(0, content.find(repeated))
            return position, position + len(repeated)
    if code == "line_duplication":
        from . import quality_signals

        _, _, top_line, _ = quality_signals.line_duplication_ratio(content)
        if top_line:
            position = max(0, content.find(top_line))
            return position, position + len(top_line)
    if code == "encoded_blob":
        from . import quality_signals

        span = quality_signals.first_blob_span(content)
        if span:
            return span[0], min(span[1], span[0] + 200)
    if code == "binary_signature":
        return 0, min(len(content), 32)
    if code in {
        "syntax_error",
        "truncated_code",
        "syntax_parser_unavailable",
    }:
        stripped_length = len(content.rstrip())
        tail_start = content.rfind("\n", 0, max(0, stripped_length - 1))
        anchor = tail_start + 1 if tail_start >= 0 else max(0, stripped_length - 1)
        return anchor, stripped_length
    return 0, 0


def sanitize_report_excerpt(value: str) -> str:
    """Make a bounded excerpt readable in an internal QC report.

    控制字符仍转义为 \\uXXXX（否则片段不可读），但不再做密钥遮盖——
    内部质检需要看到原文才能判断问题。外部发布时由调用方自行脱敏。
    """
    visible: list[str] = []
    for character in value:
        code = ord(character)
        category = unicode_category(character)
        if character == "\t":
            visible.append("    ")
        elif character in "\n\r":
            visible.append("\n" if character == "\n" else "")
        elif code < 32 or 127 <= code <= 159 or category in {"Cf", "Co", "Cn", "Cs"}:
            visible.append(f"\\u{code:04X}")
        else:
            visible.append(character)
    return "".join(visible).strip("\n")


def build_issue_excerpts(
    record: dict[str, Any],
    issues: Sequence[Issue],
    schema: dict[str, Any],
    *,
    max_chars: int = REPORT_EXCERPT_MAX_CHARS,
    context_chars: int = REPORT_EXCERPT_CONTEXT_CHARS,
) -> dict[str, str]:
    """Return one bounded, issue-focused content excerpt per issue code."""

    if max_chars <= 0:
        return {}
    content = get_field(record, "content", schema)
    if not isinstance(content, str):
        return {}
    excerpts: dict[str, str] = {}
    for issue in issues:
        if issue.code in excerpts:
            continue
        if not content:
            excerpts[issue.code] = "[content 为空]"
            continue
        if issue.field not in {None, "content"}:
            continue
        anchor, focus_end = _issue_excerpt_focus(content, issue, record)
        start = max(0, anchor - max(0, context_chars))
        end = min(len(content), start + max_chars)
        if end - start < max_chars and start:
            start = max(0, end - max_chars)
        raw_excerpt = content[start:end]
        relative_anchor = max(0, min(len(raw_excerpt), anchor - start))
        relative_focus_end = max(relative_anchor, min(len(raw_excerpt), focus_end - start))
        if relative_focus_end > relative_anchor:
            raw_excerpt = (
                raw_excerpt[:relative_anchor]
                + "<<<"
                + raw_excerpt[relative_anchor:relative_focus_end]
                + ">>>"
                + raw_excerpt[relative_focus_end:]
            )
        excerpt = sanitize_report_excerpt(raw_excerpt)
        if not excerpt:
            excerpt = "[内容仅包含不可展示字符]"
        line_number = content.count("\n", 0, start) + 1
        focus_line_number = content.count("\n", 0, anchor) + 1
        prefix = "...\n" if start else ""
        suffix = "\n..." if end < len(content) else ""
        detail = issue.detail or ""
        if issue.code == "generated_artifact" and "evidence=generated_path" in detail:
            location = "内容片段（路径命中的辅助佐证，不存在内容命中行）"
        elif issue.code == "generated_artifact" and "evidence=metadata" in detail:
            location = "内容片段（元数据命中的辅助佐证，不存在内容命中行）"
        else:
            location = f"片段起始行 L{line_number}；命中行 L{focus_line_number}"
            if relative_focus_end > relative_anchor:
                location += "；<<< >>> 标记命中位置"
        excerpts[issue.code] = f"{location}\n{prefix}{excerpt}{suffix}"
    return excerpts


@dataclass
class ObjectStats:
    records: int = 0
    failed_records: int = 0
    pass_records: int = 0
    invalid_json_lines: int = 0
    duplicate_candidate_records: int = 0
    normalized_duplicate_candidate_records: int = 0
    review_records: int = 0
    coverage_records: int = 0
    issue_counts: collections.Counter[str] = field(default_factory=collections.Counter)
    issue_record_counts: collections.Counter[str] = field(default_factory=collections.Counter)
    review_issue_counts: collections.Counter[str] = field(default_factory=collections.Counter)
    review_issue_record_counts: collections.Counter[str] = field(default_factory=collections.Counter)
    coverage_issue_counts: collections.Counter[str] = field(default_factory=collections.Counter)
    coverage_issue_record_counts: collections.Counter[str] = field(default_factory=collections.Counter)
    group_counts: collections.Counter[str] = field(default_factory=collections.Counter)
    group_record_counts: collections.Counter[str] = field(default_factory=collections.Counter)
    review_group_record_counts: collections.Counter[str] = field(default_factory=collections.Counter)
    affected_group_record_counts: collections.Counter[str] = field(default_factory=collections.Counter)
    elapsed_seconds: float = 0.0
    status: str = "PASS"

    def as_report(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "records": self.records,
            "failed_records": self.failed_records,
            "pass_records": self.pass_records,
            "failed_rate": rate(self.failed_records, self.records),
            "pass_rate": rate(self.pass_records, self.records),
            "invalid_json_lines": self.invalid_json_lines,
            "duplicate_candidate_records": self.duplicate_candidate_records,
            "normalized_duplicate_candidate_records": self.normalized_duplicate_candidate_records,
            "review_records": self.review_records,
            "coverage_records": self.coverage_records,
            "elapsed_seconds": round(self.elapsed_seconds, 3),
            "records_per_second": round(self.records / self.elapsed_seconds, 2) if self.elapsed_seconds > 0 else self.records,
            "issue_counts": dict(self.issue_counts),
            "issue_record_counts": dict(self.issue_record_counts),
            "review_issue_counts": dict(self.review_issue_counts),
            "review_issue_record_counts": dict(self.review_issue_record_counts),
            "coverage_issue_counts": dict(self.coverage_issue_counts),
            "coverage_issue_record_counts": dict(self.coverage_issue_record_counts),
            "group_counts": dict(self.group_counts),
            "group_record_counts": dict(self.group_record_counts),
            "review_group_record_counts": dict(self.review_group_record_counts),
            "affected_group_record_counts": dict(self.affected_group_record_counts),
        }


@dataclass
class Stats:
    records: int = 0
    failed_records: int = 0
    invalid_json_lines: int = 0
    duplicate_candidate_records: int = 0
    normalized_duplicate_candidate_records: int = 0
    issue_counts: collections.Counter[str] = field(default_factory=collections.Counter)
    issue_record_counts: collections.Counter[str] = field(default_factory=collections.Counter)
    review_issue_counts: collections.Counter[str] = field(default_factory=collections.Counter)
    review_issue_record_counts: collections.Counter[str] = field(default_factory=collections.Counter)
    review_records: int = 0
    coverage_records: int = 0
    coverage_issue_counts: collections.Counter[str] = field(default_factory=collections.Counter)
    coverage_issue_record_counts: collections.Counter[str] = field(default_factory=collections.Counter)
    group_counts: collections.Counter[str] = field(default_factory=collections.Counter)
    group_record_counts: collections.Counter[str] = field(default_factory=collections.Counter)
    review_group_record_counts: collections.Counter[str] = field(default_factory=collections.Counter)
    affected_group_record_counts: collections.Counter[str] = field(default_factory=collections.Counter)
    examples: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    object_stats: dict[str, ObjectStats] = field(default_factory=dict)
    normalized_groups: dict[str, dict[str, Any]] = field(default_factory=dict)
    template_duplicate_groups: dict[str, dict[str, Any]] = field(default_factory=dict)
    structured_duplicate_groups: dict[str, dict[str, Any]] = field(default_factory=dict)

    def add_record_result(
        self,
        ref: str,
        object_uri: str,
        issues: list[Issue],
        example_limit: int,
        *,
        duplicate_candidate: bool = False,
        normalized_duplicate_candidate: bool = False,
    ) -> None:
        object_stat = self.object_stats.setdefault(object_uri, ObjectStats())
        object_stat.records += 1
        if duplicate_candidate:
            self.duplicate_candidate_records += 1
            object_stat.duplicate_candidate_records += 1
        if normalized_duplicate_candidate:
            self.normalized_duplicate_candidate_records += 1
            object_stat.normalized_duplicate_candidate_records += 1
        failure_issues = [issue for issue in issues if issue.code not in NON_FAILURE_ISSUE_CODES]
        review_issues = [issue for issue in issues if issue.code in REVIEW_ISSUE_CODES]
        coverage_issues = [issue for issue in issues if issue.code in COVERAGE_ISSUE_CODES]
        if not failure_issues:
            object_stat.pass_records += 1
        else:
            self.failed_records += 1
            object_stat.failed_records += 1
        if any(issue.code == "invalid_json" for issue in failure_issues):
            object_stat.invalid_json_lines += 1
        record_issue_codes = {issue.code for issue in failure_issues}
        record_group_ids = {ISSUE_GROUP.get(code, "UNKNOWN") for code in record_issue_codes}
        for code in record_issue_codes:
            self.issue_record_counts[code] += 1
            object_stat.issue_record_counts[code] += 1
        for group_id in record_group_ids:
            self.group_record_counts[group_id] += 1
            object_stat.group_record_counts[group_id] += 1
        for issue in failure_issues:
            self.issue_counts[issue.code] += 1
            object_stat.issue_counts[issue.code] += 1
            self.group_counts[ISSUE_GROUP.get(issue.code, "UNKNOWN")] += 1
            object_stat.group_counts[ISSUE_GROUP.get(issue.code, "UNKNOWN")] += 1
            bucket = self.examples.setdefault(issue.code, [])
            if len(bucket) < example_limit:
                item = {"ref": ref}
                if issue.field:
                    item["field"] = issue.field
                if issue.detail:
                    item["detail"] = issue.detail
                bucket.append(item)
        review_codes = {issue.code for issue in review_issues}
        review_group_ids = {ISSUE_GROUP.get(code, "UNKNOWN") for code in review_codes}
        for group_id in review_group_ids:
            self.review_group_record_counts[group_id] += 1
            object_stat.review_group_record_counts[group_id] += 1
        for group_id in record_group_ids | review_group_ids:
            self.affected_group_record_counts[group_id] += 1
            object_stat.affected_group_record_counts[group_id] += 1
        if review_codes:
            self.review_records += 1
            object_stat.review_records += 1
        for code in review_codes:
            self.review_issue_record_counts[code] += 1
            object_stat.review_issue_record_counts[code] += 1
        for issue in review_issues:
            self.review_issue_counts[issue.code] += 1
            object_stat.review_issue_counts[issue.code] += 1
            bucket = self.examples.setdefault(issue.code, [])
            if len(bucket) < example_limit:
                item = {"ref": ref}
                if issue.field:
                    item["field"] = issue.field
                if issue.detail:
                    item["detail"] = issue.detail
                bucket.append(item)
        coverage_codes = {issue.code for issue in coverage_issues}
        if coverage_codes:
            self.coverage_records += 1
            object_stat.coverage_records += 1
        for code in coverage_codes:
            self.coverage_issue_record_counts[code] += 1
            object_stat.coverage_issue_record_counts[code] += 1
        for issue in coverage_issues:
            self.coverage_issue_counts[issue.code] += 1
            object_stat.coverage_issue_counts[issue.code] += 1
            bucket = self.examples.setdefault(issue.code, [])
            if len(bucket) < example_limit:
                item = {"ref": ref}
                if issue.field:
                    item["field"] = issue.field
                if issue.detail:
                    item["detail"] = issue.detail
                bucket.append(item)


@dataclass
class PendingRecord:
    ref: str
    object_uri: str
    record: dict[str, Any] | None
    issues: list[Issue]
    sha_hex: str | None = None
    normalized_hash: str | None = None
    structured_hash: str | None = None
    structured_shingles: tuple[int, ...] = ()
    template_skeleton_hash: str | None = None
    near_language: str | None = None
    near_token_count: int = 0
    near_shingles: tuple[int, ...] = ()
    duplicate_candidate: bool = False
    normalized_duplicate_candidate: bool = False
    clamav_content: bytes | None = None
    gitleaks_content: bytes | None = None


@dataclass
class InputLine:
    ref: str
    line: str
    object_uri: str
    line_no: int
    invalid_utf8: bool = False


@dataclass
class S3Options:
    endpoint_url: str | None = None
    region: str = "us-east-1"
    access_key: str | None = None
    secret_key: str | None = None
    session_token: str | None = None


class DuplicateTracker:
    def __init__(
        self,
        mode: str,
        db_path: Path | None,
        commit_interval: int,
        first_ref_limit: int,
        *,
        table_name: str = "hashes",
        connection: sqlite3.Connection | None = None,
        always_return_first_ref: bool = False,
    ) -> None:
        self.mode = mode
        self.db_path = db_path
        self.commit_interval = commit_interval
        self.first_ref_limit = first_ref_limit
        self.table_name = table_name
        self.seen: dict[bytes, str] = {}
        self.always_return_first_ref = always_return_first_ref
        self.conn: sqlite3.Connection | None = connection
        self.owns_connection = connection is None
        self.pending = 0
        self.unique_count = 0
        self.duplicate_count = 0
        self.duplicate_first_refs_returned = 0
        if mode == "sqlite":
            if db_path is None:
                raise ValueError("--dupe-db is required when --duplicate-mode=sqlite")
            if self.conn is None:
                db_path.parent.mkdir(parents=True, exist_ok=True)
                self.conn = sqlite3.connect(str(db_path))
                self.conn.execute("PRAGMA journal_mode=WAL")
                self.conn.execute("PRAGMA synchronous=OFF")
                self.conn.execute("PRAGMA temp_store=MEMORY")
                self.conn.execute("PRAGMA cache_size=-200000")
            self.conn.execute(
                f"CREATE TABLE IF NOT EXISTS {self.table_name} "
                "(sha BLOB PRIMARY KEY, first_ref TEXT NOT NULL) WITHOUT ROWID"
            )
            self.unique_count = int(
                self.conn.execute(f"SELECT COUNT(*) FROM {self.table_name}").fetchone()[0]
            )

    def check_many(self, entries: Sequence[tuple[int, str, str]]) -> dict[int, tuple[bool, str | None]]:
        """Return duplicate decisions for (record_index, sha_hex, ref) entries."""
        if self.mode == "none":
            return {}
        if self.mode == "memory":
            return self._check_many_memory(entries)
        return self._check_many_sqlite(entries)

    def _check_many_memory(self, entries: Sequence[tuple[int, str, str]]) -> dict[int, tuple[bool, str | None]]:
        decisions: dict[int, tuple[bool, str | None]] = {}
        for index, sha_hex, _ref in entries:
            sha = bytes.fromhex(sha_hex)
            if sha in self.seen:
                self.duplicate_count += 1
                decisions[index] = (True, self.seen[sha] if self.always_return_first_ref else None)
                continue
            self.seen[sha] = _ref
            self.unique_count += 1
        return decisions

    def _check_many_sqlite(self, entries: Sequence[tuple[int, str, str]]) -> dict[int, tuple[bool, str | None]]:
        assert self.conn is not None
        if not entries:
            return {}

        converted = [(index, bytes.fromhex(sha_hex), ref) for index, sha_hex, ref in entries]
        unique_shas = list({sha for _index, sha, _ref in converted})
        existing: dict[bytes, str | None] = {}
        for chunk in chunked(unique_shas, 900):
            placeholders = ",".join("?" for _ in chunk)
            rows = self.conn.execute(
                f"SELECT sha, first_ref FROM {self.table_name} WHERE sha IN ({placeholders})",
                list(chunk),
            ).fetchall()
            for sha, first_ref in rows:
                existing[sha] = first_ref if self.always_return_first_ref or self._should_return_first_ref() else None

        decisions: dict[int, tuple[bool, str | None]] = {}
        first_in_batch: dict[bytes, str] = {}
        inserts: list[tuple[bytes, str]] = []
        for index, sha, ref in converted:
            if sha in existing:
                decisions[index] = (True, existing[sha])
                self.duplicate_count += 1
                continue
            if sha in first_in_batch:
                decisions[index] = (
                    True,
                    first_in_batch[sha]
                    if self.always_return_first_ref or self._should_return_first_ref()
                    else None,
                )
                self.duplicate_count += 1
                continue
            first_in_batch[sha] = ref
            inserts.append((sha, ref))

        if inserts:
            self.conn.executemany(f"INSERT OR IGNORE INTO {self.table_name}(sha, first_ref) VALUES (?, ?)", inserts)
            self.unique_count += len(inserts)
            self.pending += len(inserts)
        return decisions

    def _should_return_first_ref(self) -> bool:
        if self.first_ref_limit < 0:
            return True
        if self.duplicate_first_refs_returned >= self.first_ref_limit:
            return False
        self.duplicate_first_refs_returned += 1
        return True

    def commit(self) -> None:
        if self.conn is not None:
            self.conn.commit()
            self.pending = 0

    def rollback(self) -> None:
        if self.conn is not None:
            self.conn.rollback()
            self.pending = 0

    def close(self, *, commit: bool = True) -> None:
        if self.conn is not None and self.owns_connection:
            if commit:
                self.commit()
            self.conn.close()


@dataclass(frozen=True)
class NearDuplicateMatch:
    group_id: str
    first_ref: str
    similarity: float


def minhash_signature(shingles: Sequence[int], num_perm: int = 128) -> tuple[int, ...]:
    maximum = (1 << 64) - 1
    try:
        import numpy as np  # type: ignore[import-not-found]
    except ImportError:
        np = None
    if np is not None:
        signature = np.full(num_perm, maximum, dtype=np.uint64)
        indexes = np.arange(1, num_perm + 1, dtype=np.uint64)
        offsets = np.arange(num_perm, dtype=np.uint64) * np.uint64(0x9E3779B97F4A7C15)
        for start in range(0, len(shingles), 4096):
            values = np.asarray(shingles[start : start + 4096], dtype=np.uint64)
            secondary = ((values >> np.uint64(33)) | (values << np.uint64(31))) | np.uint64(1)
            candidates = (
                values[:, None]
                + secondary[:, None] * indexes[None, :]
                + offsets[None, :]
            )
            signature = np.minimum(signature, candidates.min(axis=0))
        return tuple(int(value) for value in signature)

    signature = [maximum] * num_perm
    for value in shingles:
        secondary = ((value >> 33) | (value << 31)) & maximum
        secondary |= 1
        for index in range(num_perm):
            candidate = (value + (index + 1) * secondary + index * 0x9E3779B97F4A7C15) & maximum
            if candidate < signature[index]:
                signature[index] = candidate
    return tuple(signature)


def minhash_band_keys(signature: Sequence[int], rows_per_band: int = 4) -> list[tuple[int, bytes]]:
    keys: list[tuple[int, bytes]] = []
    for band, start in enumerate(range(0, len(signature), rows_per_band)):
        values = signature[start : start + rows_per_band]
        if len(values) < rows_per_band:
            break
        packed = struct.pack(f">{rows_per_band}Q", *values)
        keys.append((band, hashlib.blake2b(packed, digest_size=8).digest()))
    return keys


def encode_shingles(shingles: Sequence[int]) -> bytes:
    return zlib.compress(struct.pack(f">{len(shingles)}Q", *shingles), level=1)


def decode_shingles(payload: bytes) -> tuple[int, ...]:
    raw = zlib.decompress(payload)
    return struct.unpack(f">{len(raw) // 8}Q", raw)


def shingle_jaccard(left: Sequence[int], right: Sequence[int]) -> float:
    left_set = set(left)
    right_set = set(right)
    union = len(left_set | right_set)
    return len(left_set & right_set) / union if union else 0.0


class NearDuplicateTracker:
    def __init__(self, mode: str, connection: sqlite3.Connection | None, threshold: float = 0.9) -> None:
        self.mode = mode
        self.conn = connection
        self.threshold = threshold
        self.memory_records: dict[int, tuple[str, int, tuple[int, ...], str, str]] = {}
        self.memory_bands: dict[tuple[str, int, bytes], set[int]] = collections.defaultdict(set)
        self.next_memory_id = 1
        self.groups: dict[str, dict[str, Any]] = {}
        self.candidate_count = 0
        self.duplicate_count = 0
        if mode == "sqlite":
            if connection is None:
                raise ValueError("near duplicate sqlite mode requires a shared connection")
            connection.execute(
                "CREATE TABLE IF NOT EXISTS near_representatives ("
                "id INTEGER PRIMARY KEY, language TEXT NOT NULL, token_count INTEGER NOT NULL, "
                "shingles BLOB NOT NULL, ref TEXT NOT NULL, group_id TEXT NOT NULL, "
                "is_retained INTEGER NOT NULL DEFAULT 1)"
            )
            representative_columns = {
                str(row[1])
                for row in connection.execute(
                    "PRAGMA table_info(near_representatives)"
                ).fetchall()
            }
            if "is_retained" not in representative_columns:
                connection.execute(
                    "ALTER TABLE near_representatives "
                    "ADD COLUMN is_retained INTEGER NOT NULL DEFAULT 0"
                )
                # Historical versions indexed failed members as bridge records.
                # The first row in each group is the actual retained representative.
                connection.execute(
                    "UPDATE near_representatives SET is_retained=1 "
                    "WHERE id IN ("
                    "SELECT MIN(id) FROM near_representatives GROUP BY group_id"
                    ")"
                )
            connection.execute(
                "CREATE TABLE IF NOT EXISTS near_bands ("
                "language TEXT NOT NULL, band INTEGER NOT NULL, band_hash BLOB NOT NULL, "
                "record_id INTEGER NOT NULL, PRIMARY KEY(language, band, band_hash, record_id))"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS near_bands_lookup ON near_bands(language, band, band_hash)"
            )

    def check(self, fingerprint: CodeFingerprint, ref: str) -> NearDuplicateMatch | None:
        if self.mode == "none":
            return None
        self.candidate_count += 1
        signature = minhash_signature(fingerprint.shingles)
        bands = minhash_band_keys(signature)
        candidates = self._candidate_records(fingerprint.language, bands)
        best: tuple[float, str, str] | None = None
        for token_count, shingles, first_ref, group_id in candidates:
            ratio = min(token_count, fingerprint.token_count) / max(token_count, fingerprint.token_count)
            if ratio < 0.8:
                continue
            similarity = shingle_jaccard(shingles, fingerprint.shingles)
            if similarity >= self.threshold and (best is None or similarity > best[0]):
                best = (similarity, first_ref, group_id)
        if best is not None:
            similarity, first_ref, group_id = best
            self.duplicate_count += 1
            group = self.groups.setdefault(
                group_id,
                {
                    "group_id": group_id,
                    "kind": "near_duplicate_direct_star",
                    "language": fingerprint.language,
                    "group_size": 1,
                    "first_ref": first_ref,
                    "samples": [first_ref],
                    "min_similarity": 1.0,
                    "max_similarity": 1.0,
                },
            )
            first_match = group["group_size"] == 1
            group["group_size"] += 1
            group["min_similarity"] = (
                similarity if first_match else min(group["min_similarity"], similarity)
            )
            group["max_similarity"] = (
                similarity if first_match else max(group["max_similarity"], similarity)
            )
            if len(group["samples"]) < 3:
                group["samples"].append(ref)
            return NearDuplicateMatch(group_id, first_ref, similarity)

        group_id = "near:" + hashlib.sha256(
            (fingerprint.language + ":" + fingerprint.normalized_hash).encode("ascii")
        ).hexdigest()[:16]
        self.groups[group_id] = {
            "group_id": group_id,
            "kind": "near_duplicate_direct_star",
            "language": fingerprint.language,
            "group_size": 1,
            "first_ref": ref,
            "samples": [ref],
            "min_similarity": 1.0,
            "max_similarity": 1.0,
        }
        self._insert_representative(fingerprint, ref, group_id, bands)
        return None

    def _candidate_records(
        self, language: str, bands: Sequence[tuple[int, bytes]]
    ) -> list[tuple[int, tuple[int, ...], str, str]]:
        ids: set[int] = set()
        if self.mode == "memory":
            for band, key in bands:
                ids.update(self.memory_bands.get((language, band, key), ()))
            return [
                (
                    self.memory_records[item][1],
                    self.memory_records[item][2],
                    self.memory_records[item][3],
                    self.memory_records[item][4],
                )
                for item in sorted(ids)
            ]
        if self.mode != "sqlite" or self.conn is None:
            return []
        for band, key in bands:
            rows = self.conn.execute(
                "SELECT b.record_id FROM near_bands b "
                "JOIN near_representatives r ON r.id=b.record_id "
                "WHERE b.language=? AND b.band=? AND b.band_hash=? "
                "AND r.is_retained=1",
                (language, band, key),
            ).fetchall()
            ids.update(int(row[0]) for row in rows)
        if not ids:
            return []
        rows = []
        for selected_ids in chunked(sorted(ids), 900):
            placeholders = ",".join("?" for _ in selected_ids)
            rows.extend(self.conn.execute(
                f"SELECT id, token_count, shingles, ref, group_id FROM near_representatives "
                f"WHERE is_retained=1 AND id IN ({placeholders})",
                selected_ids,
            ).fetchall())
        rows.sort(key=lambda row: row[0])
        return [(int(count), decode_shingles(payload), ref, group_id) for _, count, payload, ref, group_id in rows]

    def _insert_representative(
        self, fingerprint: CodeFingerprint, ref: str, group_id: str, bands: Sequence[tuple[int, bytes]]
    ) -> None:
        if self.mode == "memory":
            record_id = self.next_memory_id
            self.next_memory_id += 1
            self.memory_records[record_id] = (
                fingerprint.language,
                fingerprint.token_count,
                fingerprint.shingles,
                ref,
                group_id,
            )
            for band, key in bands:
                self.memory_bands[(fingerprint.language, band, key)].add(record_id)
            return
        if self.mode != "sqlite" or self.conn is None:
            return
        cursor = self.conn.execute(
            "INSERT INTO near_representatives("
            "language, token_count, shingles, ref, group_id, is_retained"
            ") VALUES (?, ?, ?, ?, ?, 1)",
            (fingerprint.language, fingerprint.token_count, encode_shingles(fingerprint.shingles), ref, group_id),
        )
        record_id = int(cursor.lastrowid)
        self.conn.executemany(
            "INSERT INTO near_bands(language, band, band_hash, record_id) VALUES (?, ?, ?, ?)",
            [(fingerprint.language, band, key, record_id) for band, key in bands],
        )

    def report_groups(self, limit: int = 20) -> list[dict[str, Any]]:
        groups = [dict(item) for item in self.groups.values() if item["group_size"] > 1]
        groups.sort(key=lambda item: (-item["group_size"], item["group_id"]))
        for item in groups:
            item["min_similarity"] = round(float(item["min_similarity"]), 4)
            item["max_similarity"] = round(float(item["max_similarity"]), 4)
        return groups[:limit]

    def report_group_count(self) -> int:
        return sum(1 for item in self.groups.values() if item["group_size"] > 1)


def open_text(path: str) -> contextlib.AbstractContextManager[Any]:
    if path == "-":
        return contextlib.nullcontext(sys.stdin)
    if path.endswith(".gz"):
        return gzip.open(path, "rt", encoding="utf-8", errors="replace")
    if path.endswith(".bz2"):
        return bz2.open(path, "rt", encoding="utf-8", errors="replace")
    return open(path, "rt", encoding="utf-8", errors="replace")


def open_binary_input(path: str) -> contextlib.AbstractContextManager[Any]:
    # 按魔数而非扩展名识别压缩格式；被改名的 .gz/.bz2 也能正确解压。
    @contextlib.contextmanager
    def _managed() -> Iterator[Any]:
        with open(path, "rb") as raw:
            magic = raw.read(2)
            raw.seek(0)
            if magic == b"\x1f\x8b":
                with gzip.GzipFile(fileobj=raw, mode="rb") as fh:
                    yield fh
            elif magic == b"BZ":
                with bz2.BZ2File(raw, mode="rb") as fh:
                    yield fh
            else:
                yield raw

    return _managed()


def decode_utf8_line(raw: bytes) -> tuple[str, bool]:
    try:
        return raw.decode("utf-8"), False
    except UnicodeDecodeError:
        return raw.decode("utf-8", errors="replace"), True


def iter_input_lines(paths: Iterable[str], checkpoint: "Checkpoint | None" = None, s3_options: S3Options | None = None) -> Iterator[InputLine]:
    for path in paths:
        if is_s3_uri(path):
            yield from iter_s3_input_lines(path, checkpoint, s3_options or S3Options())
            continue
        object_uri = path
        identity = None if path == "-" else local_input_identity(path)
        if checkpoint:
            checkpoint.observe_identity(object_uri, identity)
        if checkpoint and checkpoint.is_completed(object_uri, identity):
            print(f"skip_completed={object_uri}", file=sys.stderr)
            continue
        if path == "-":
            for line_no, line in enumerate(sys.stdin, 1):
                if line.strip():
                    yield InputLine(f"{path}:{line_no}", line, object_uri, line_no)
            continue
        with open_binary_input(path) as fh:
            for line_no, raw in enumerate(iter_binary_lines(fh), 1):
                line, invalid_utf8 = decode_utf8_line(raw)
                if line.strip():
                    yield InputLine(
                        f"{path}:{line_no}", line, object_uri, line_no, invalid_utf8
                    )


def is_s3_uri(uri: str) -> bool:
    return uri.startswith("s3://")


def local_input_identity(path: str) -> dict[str, Any]:
    info = Path(path).stat()
    return {"size": info.st_size, "mtime_ns": info.st_mtime_ns}


def s3_input_identity(obj: dict[str, Any]) -> dict[str, Any]:
    identity = {
        "size": int(obj.get("Size", 0)),
        "etag": str(obj.get("ETag") or ""),
        "last_modified": str(obj.get("LastModified") or ""),
    }
    if not identity["etag"] and not identity["last_modified"]:
        raise RuntimeError(f"S3 object has no ETag or LastModified for safe resume: {obj.get('Key')}")
    return identity


def parse_s3_uri(uri: str) -> tuple[str, str]:
    parsed = urlparse(uri)
    if parsed.scheme != "s3" or not parsed.netloc:
        raise ValueError(f"invalid S3 URI: {uri}")
    return parsed.netloc, parsed.path.lstrip("/")


def s3_object_uri(bucket: str, key: str) -> str:
    return f"s3://{bucket}/{key}"


def load_s3_options(config_path: str | None, profile_name: str | None, endpoint_url: str | None, region: str | None) -> S3Options:
    profile: dict[str, Any] = {}
    if config_path and profile_name:
        with open(config_path, "r", encoding="utf-8") as fh:
            text = fh.read()
        try:
            import yaml  # type: ignore[import-not-found]
            raw = yaml.safe_load(text)
        except ImportError:
            raw = json.loads(text)
        profiles = raw.get("profiles", raw) if isinstance(raw, dict) else {}
        if isinstance(raw, dict) and isinstance(raw.get("s3"), dict):
            profiles = raw["s3"].get("profiles", profiles)
        candidate = profiles.get(profile_name) if isinstance(profiles, dict) else None
        if not isinstance(candidate, dict):
            raise ValueError(f"S3 profile not found: {profile_name}")
        profile = candidate
    return S3Options(
        endpoint_url=endpoint_url or profile.get("endpoint_url") or profile.get("endpoint"),
        region=region or profile.get("region") or os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "us-east-1",
        access_key=profile.get("access_key") or profile.get("aws_access_key_id"),
        secret_key=profile.get("secret_key") or profile.get("aws_secret_access_key"),
        session_token=profile.get("session_token") or profile.get("aws_session_token"),
    )


_S3_CLIENT_CACHE: dict[tuple[str | None, str, str | None, str | None, str | None], Any] = {}


def make_s3_client(options: S3Options | None = None) -> Any:
    options = options or S3Options()
    cache_key = (
        options.endpoint_url,
        options.region,
        options.access_key,
        options.secret_key,
        options.session_token,
    )
    if cache_key in _S3_CLIENT_CACHE:
        return _S3_CLIENT_CACHE[cache_key]
    client = _build_s3_client(options)
    _S3_CLIENT_CACHE[cache_key] = client
    return client


def _build_s3_client(options: S3Options) -> Any:
    try:
        import boto3  # type: ignore[import-not-found]
        kwargs: dict[str, Any] = {"region_name": options.region}
        if options.endpoint_url:
            kwargs["endpoint_url"] = options.endpoint_url
        if options.access_key:
            kwargs["aws_access_key_id"] = options.access_key
        if options.secret_key:
            kwargs["aws_secret_access_key"] = options.secret_key
        if options.session_token:
            kwargs["aws_session_token"] = options.session_token
        return boto3.client("s3", **kwargs)
    except ImportError:
        try:
            import pyarrow.fs as pafs  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError("S3 input requires boto3 or pyarrow in the active Python environment") from exc
        return PyArrowS3Client(pafs, options)


class PyArrowS3Client:
    def __init__(self, pafs: Any, options: S3Options) -> None:
        self.pafs = pafs
        region = options.region
        kwargs: dict[str, Any] = {"region": region}
        if options.endpoint_url:
            parsed = urlparse(options.endpoint_url if "://" in options.endpoint_url else f"https://{options.endpoint_url}")
            kwargs["endpoint_override"] = parsed.netloc + parsed.path
            if parsed.scheme == "http":
                kwargs["scheme"] = "http"
        if options.access_key:
            kwargs["access_key"] = options.access_key
        if options.secret_key:
            kwargs["secret_key"] = options.secret_key
        if options.session_token:
            kwargs["session_token"] = options.session_token
        try:
            self.fs = pafs.S3FileSystem(**kwargs, connect_timeout=10, request_timeout=120)
        except TypeError:
            self.fs = pafs.S3FileSystem(**kwargs)

    def head_object(self, Bucket: str, Key: str) -> dict[str, Any]:
        info = self.fs.get_file_info([f"{Bucket}/{Key}"])[0]
        if info.type != self.pafs.FileType.File:
            raise FileNotFoundError(f"s3://{Bucket}/{Key}")
        return {"ContentLength": info.size, "ETag": None, "LastModified": info.mtime}

    def iter_objects(self, Bucket: str, Prefix: str) -> Iterator[dict[str, Any]]:
        selector = self.pafs.FileSelector(f"{Bucket}/{Prefix}", recursive=True)
        for info in self.fs.get_file_info(selector):
            if info.type != self.pafs.FileType.File:
                continue
            key = info.path.split("/", 1)[1] if "/" in info.path else info.path
            yield {"Bucket": Bucket, "Key": key, "Size": int(info.size), "ETag": None, "LastModified": info.mtime}

    def open_text(self, Bucket: str, Key: str) -> contextlib.AbstractContextManager[Any]:
        stream = self.fs.open_input_stream(f"{Bucket}/{Key}")
        if Key.endswith(".gz"):
            raw: Any = gzip.GzipFile(fileobj=stream, mode="rb")
        elif Key.endswith(".bz2"):
            raw = bz2.BZ2File(stream, mode="rb")
        else:
            raw = stream
        return contextlib.closing(codecs.getreader("utf-8")(raw, errors="replace"))

    def open_binary(self, Bucket: str, Key: str) -> contextlib.AbstractContextManager[Any]:
        return contextlib.closing(self.fs.open_input_stream(f"{Bucket}/{Key}"))


def list_s3_objects(client: Any, uri: str) -> Iterator[dict[str, Any]]:
    bucket, key = parse_s3_uri(uri)
    if hasattr(client, "iter_objects"):
        if not uri.endswith("/"):
            try:
                head = client.head_object(Bucket=bucket, Key=key)
                yield {"Bucket": bucket, "Key": key, "Size": int(head.get("ContentLength", 0)), "ETag": head.get("ETag"), "LastModified": head.get("LastModified")}
                return
            except Exception:
                pass
        yield from client.iter_objects(Bucket=bucket, Prefix=key)
        return
    if not uri.endswith("/"):
        try:
            head = client.head_object(Bucket=bucket, Key=key)
            yield {"Bucket": bucket, "Key": key, "Size": int(head.get("ContentLength", 0)), "ETag": head.get("ETag"), "LastModified": head.get("LastModified")}
            return
        except Exception:
            pass
    paginator = client.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket, Prefix=key):
        for obj in page.get("Contents", []):
            obj_key = obj.get("Key")
            if not obj_key or obj_key.endswith("/"):
                continue
            yield {
                "Bucket": bucket,
                "Key": obj_key,
                "Size": int(obj.get("Size", 0)),
                "ETag": obj.get("ETag"),
                "LastModified": obj.get("LastModified"),
            }


def open_s3_text(client: Any, bucket: str, key: str) -> contextlib.AbstractContextManager[Any]:
    if hasattr(client, "open_text"):
        return client.open_text(Bucket=bucket, Key=key)
    body = client.get_object(Bucket=bucket, Key=key)["Body"]
    if key.endswith(".gz"):
        raw: Any = gzip.GzipFile(fileobj=body, mode="rb")
    elif key.endswith(".bz2"):
        raw = bz2.BZ2File(body, mode="rb")
    else:
        raw = body
    return contextlib.closing(codecs.getreader("utf-8")(raw, errors="replace"))


def open_s3_binary(client: Any, bucket: str, key: str) -> contextlib.AbstractContextManager[Any]:
    if hasattr(client, "open_binary"):
        return client.open_binary(Bucket=bucket, Key=key)
    body = client.get_object(Bucket=bucket, Key=key)["Body"]
    return contextlib.closing(body)


def iter_binary_lines(stream: Any, chunk_size: int = 1024 * 1024) -> Iterator[bytes]:
    pending = b""
    while True:
        chunk = stream.read(chunk_size)
        if not chunk:
            if pending:
                yield pending
            return
        if not isinstance(chunk, bytes):
            raise TypeError("S3 binary stream returned non-bytes data")
        pending += chunk
        while True:
            newline = pending.find(b"\n")
            if newline < 0:
                break
            end = newline + 1
            yield pending[:end]
            pending = pending[end:]


def iter_s3_input_lines(uri: str, checkpoint: "Checkpoint | None" = None, s3_options: S3Options | None = None) -> Iterator[InputLine]:
    client = make_s3_client(s3_options)
    object_count = 0
    for obj in list_s3_objects(client, uri):
        object_count += 1
        bucket = obj["Bucket"]
        key = obj["Key"]
        object_uri = s3_object_uri(bucket, key)
        print(f"s3_object={object_count} uri={object_uri} size={obj.get('Size', 0)}", file=sys.stderr)
        identity = s3_input_identity(obj) if checkpoint and checkpoint.path else None
        if checkpoint:
            checkpoint.observe_identity(object_uri, identity)
        if checkpoint and checkpoint.is_completed(object_uri, identity):
            print(f"skip_completed={object_uri}", file=sys.stderr)
            continue
        byte_offset = 0
        with open_s3_binary(client, bucket, key) as source_fh:
            if key.endswith(".gz"):
                binary_fh: Any = gzip.GzipFile(fileobj=source_fh, mode="rb")
            elif key.endswith(".bz2"):
                binary_fh = bz2.BZ2File(source_fh, mode="rb")
            else:
                binary_fh = source_fh
            for line_no, raw in enumerate(iter_binary_lines(binary_fh), 1):
                byte_length = len(raw)
                line, invalid_utf8 = decode_utf8_line(raw)
                if line.strip():
                    ref = (
                        f"{object_uri}:{line_no}"
                        if key.endswith((".gz", ".bz2"))
                        else f"{object_uri}?bytes={byte_offset},{byte_length}"
                    )
                    yield InputLine(ref, line, object_uri, line_no, invalid_utf8)
                byte_offset += byte_length
    print(f"s3_objects={object_count} uri={uri}", file=sys.stderr)


def chunked(items: Sequence[Any], size: int) -> Iterator[Sequence[Any]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


def load_schema(path: str | None) -> dict[str, Any]:
    if not path:
        return DEFAULT_SCHEMA
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def get_field(record: dict[str, Any], field_name: str, schema: dict[str, Any]) -> Any:
    if field_name in record:
        return record[field_name]
    for alias in schema.get("field_aliases", {}).get(field_name, []):
        if alias in record:
            return record[alias]
    return None


def type_names(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, str):
        return "string"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, dict):
        return "object"
    if isinstance(value, list):
        return "array"
    return type(value).__name__


def matches_schema_type(value: Any, allowed_type_names: list[str]) -> bool:
    actual = type_names(value)
    if actual in allowed_type_names:
        return True
    if actual == "integer" and "number" in allowed_type_names:
        return True
    return False


def is_empty(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


# G01-01 扩展：清洗管线 clean_result 结构校验。
# 12 个模块在所有数据源之间结构完全一致（实测 github/stack/nemotron/gitee 四源同构），
# 可做严格校验。file_meta / repo_meta 因源而异，不做 schema 校验（G01-03 元数据
# 完整性只做可选字段对账）。
CLEAN_RESULT_MODULES = frozenset({
    "language_detector", "rule_filter", "syntax_detector",
    "completeness_detector", "fence_label_modifier", "pii_detector",
    "gambling_detector", "political_detector", "porn_detector",
    "quality_classifier", "unsafe_word_filter", "vulnerability_detector",
})
# 每模块必须有的 module_result 键（实测四源一致的稳定子集）
CLEAN_RESULT_MODULE_REQUIRED_KEYS: dict[str, tuple[str, ...]] = {
    "language_detector": ("doc_type",),
    "rule_filter": ("effective",),
    "syntax_detector": ("parseable",),
    "pii_detector": ("pii_found", "masked_count"),
    "gambling_detector": ("is_remained",),
    "political_detector": ("political_prob", "is_remained"),
    "porn_detector": ("porn_en",),
    "unsafe_word_filter": ("hit_unsafe_words",),
    "vulnerability_detector": ("safe",),
}


def validate_clean_result_schema(record: dict[str, Any], schema: dict[str, Any]) -> list[Issue]:
    """G01-01 扩展：clean_result 的 12 模块结构齐全性与类型正确性。

    只在 clean_result 字段存在时校验——不是所有数据集都走清洗管线。
    """
    clean_result = record.get("clean_result")
    if clean_result is None:
        return []  # 没有 clean_result 的数据集不判

    # stage-mode: 输入是清洗管线的中间阶段输出（如 gambling_detect 阶段目录）而非
    # 最终交付——module_result 深层字段（doc_type 等）由后续阶段补写，drop=True 的
    # 命中记录也按设计保留在该阶段输出中，两者都不判。
    stage_mode = bool(schema.get("_stage_mode"))

    issues: list[Issue] = []
    if not isinstance(clean_result.get("drop"), bool):
        issues.append(Issue("clean_result_field_type", "clean_result.drop", f"got {type_names(clean_result.get('drop'))}, want bool"))
    if not isinstance(clean_result.get("modify"), bool):
        issues.append(Issue("clean_result_field_type", "clean_result.modify", f"got {type_names(clean_result.get('modify'))}, want bool"))
    if clean_result.get("drop") is True and not stage_mode:
        issues.append(Issue("clean_result_dropped", "clean_result.drop", "drop=True 的记录不应出现在交付中"))

    for module_name in sorted(CLEAN_RESULT_MODULES):
        module = clean_result.get(module_name)
        if module is None:
            # fence_label_modifier 只挂 nemotron 合成流，缺失不报
            if module_name == "fence_label_modifier":
                continue
            # completeness_detector 和 quality_classifier 是 stub，暂不强制
            if module_name in ("completeness_detector", "quality_classifier"):
                continue
            issues.append(Issue("clean_result_module_missing", module_name, f"{module_name} 模块缺失"))
            continue
        if not isinstance(module, dict):
            issues.append(Issue("clean_result_module_type", module_name, f"got {type_names(module)}, want object"))
            continue
        module_result = module.get("module_result")
        if not isinstance(module_result, dict):
            issues.append(Issue("clean_result_module_missing", module_name, f"{module_name}.module_result 缺失或不是对象"))
            continue
        if stage_mode:
            continue
        for key in CLEAN_RESULT_MODULE_REQUIRED_KEYS.get(module_name, ()):
            if key not in module_result:
                issues.append(Issue("clean_result_module_missing", module_name, f"{module_name}.module_result.{key} 缺失"))

    return issues


def validate_schema(record: Any, schema: dict[str, Any]) -> list[Issue]:
    issues: list[Issue] = []
    if not isinstance(record, dict):
        return [Issue("schema_not_object", detail=f"got {type_names(record)}")]

    fields = schema.get("fields", {})
    required = schema.get("required_fields", [])
    aliases = schema.get("field_aliases", {})
    empty_required_fields: set[str] = set()
    for name in required:
        has_value = name in record or any(alias in record for alias in aliases.get(name, []))
        value = get_field(record, name, schema)
        if not has_value:
            issues.append(Issue("missing_required", name))
        elif is_empty(value):
            issues.append(Issue("empty_required", name))
            empty_required_fields.add(name)

    for name, rules in fields.items():
        value = get_field(record, name, schema)
        if value is None and name not in record and not any(alias in record for alias in aliases.get(name, [])):
            continue
        allowed_type_names = rules.get("types")
        if allowed_type_names:
            if not matches_schema_type(value, allowed_type_names):
                issues.append(Issue("field_type_mismatch", name, f"got {type_names(value)}, want {allowed_type_names}"))
                continue
        if rules.get("non_empty") and is_empty(value) and name not in empty_required_fields:
            issues.append(Issue("empty_required", name))
        if isinstance(value, str) and "min_length" in rules and len(value) < int(rules["min_length"]):
            issues.append(Issue("field_length_out_of_range", name, f"length={len(value)}, min={rules['min_length']}"))
        if isinstance(value, str) and "max_length" in rules and len(value) > int(rules["max_length"]):
            issues.append(Issue("field_length_out_of_range", name, f"length={len(value)}, max={rules['max_length']}"))
        if isinstance(value, str) and rules.get("regex") and not re.search(rules["regex"], value):
            issues.append(Issue("field_regex_mismatch", name, rules["regex"]))
    return issues


LANGUAGE_EQUIVALENTS = {
    "c++": "cpp",
    "c plus plus": "cpp",
    "c#": "csharp",
    "c sharp": "csharp",
    "f sharp": "f#",
    "fsharp": "f#",
    "objective c": "objective-c",
    "objective c++": "objective-c++",
    "objectivec": "objective-c",
    "objc": "objective-c",
    # 语言引擎（src/tools/language_audit，989 金标调校）的别名表合并
    # （2026-11-16 整合；11-05 引擎修复的 clarity/fish/objective-c 系等）
    "js": "javascript",
    "ts": "typescript",
    "py": "python",
    "rb": "ruby",
    "rs": "rust",
    "golang": "go",
    "bash": "shell",
    "shell script": "shell",
    "md": "markdown",
    "cplusplus": "cpp",
    "obj-c": "objective-c",
    "objc++": "objective-c++",
    "objective-cpp": "objective-c++",
}

# Exact labels observed in the 552-directory the_stack_v2 inventory whose
# names match tree-sitter-language-pack grammars. This is intentionally an
# allowlist: unsupported labels become coverage gaps instead of being routed
# through a coincidentally similar parser.
TREE_SITTER_DIRECT_LANGUAGES = frozenset(
    """
    actionscript ada agda apex astro bibtex bitbake c cairo clojure
    cmake cpp csharp css cuda d dart elixir elm erlang fennel fish
    fortran gleam glsl gn go graphql groovy hack haskell haxe hcl hlsl html
    ini janet java javascript json jsonnet julia kotlin llvm lua markdown
    matlab mermaid meson netlinx nim ninja nix ocaml org pascal perl php pony
    powershell prisma puppet purescript python r racket ruby rust scala scheme
    scss smali sparql squirrel starlark svelte swift tcl thrift toml tsx
    twig typescript verilog vhdl vue xcompose xml yaml zig
    arduino capnp csv doxygen gitcommit latex properties rst tsv v wgsl
    commonlisp vim
    al applescript awk brightscript cobol crystal cue cython dhall eiffel
    editorconfig firrtl fluent forth gap hoon hocon http idl idris luau
    mojo motoko odin openscad plantuml promela prolog reason rescript roc
    haml liquid sas slim slint smalltalk snakemake sourcepawn stan templ turtle typst vala
    wdl xquery
    """.split()
)

# Parser mappings are syntax capabilities, not language-family merges. For
# example, TSX and TypeScript stay distinct, as do SystemVerilog and Verilog.
TREE_SITTER_PARSER_CAPABILITIES: dict[str, tuple[str, ...]] = {
    language: (language,) for language in TREE_SITTER_DIRECT_LANGUAGES
}
TREE_SITTER_PARSER_CAPABILITIES.update(
    {
        "bash": ("bash",),
        "cap'n proto": ("capnp",),
        "common lisp": ("commonlisp",),
        "emacs lisp": ("elisp",),
        # 2026-11-23 全量对账收录（1.23.1 实测可用；语言标签 != grammar 名）
        "systemverilog": ("verilog",),
        "dockerfile": ("dockerfile",),
        "clarity": ("clarity",),
        "gradle kotlin dsl": ("gradle",),
        "lean 4": ("lean",),
        "qml": ("qmljs",),
        "sass": ("scss",),
        "visual basic 6.0": ("vb",),
        # 2026-11-23 对账：数据中实际出现的短名标签（enry 长名映射的别名）
        "elisp": ("elisp",),
        "gomod": ("gomod",),
        "rego": ("rego",),
        "proto": ("proto",),
        "vb": ("vb",),
        "wat": ("wat", "wast"),
        "gitattributes": ("gitattributes",),
        "gitignore": ("gitignore",),
        "linkerscript": ("linkerscript",),
        "diff": ("diff",),
        "f#": ("fsharp",),
        "formatted": ("fortran",),
        "fortran free form": ("fortran",),
        "gd": ("gdscript",),
        "gdscript": ("gdscript",),
        "git attributes": ("gitattributes",),
        "go module": ("gomod",),
        "golang": ("go",),
        "ignore list": ("gitignore",),
        "javascript jsx": ("javascript",),
        "jsx": ("javascript",),
        "linker script": ("linkerscript",),
        "makefile": ("make",),
        "objective-c": ("objc",),
        # Objective-C++ is not safely parseable as plain C++. If the Objective-C
        # grammar is absent, report a coverage gap instead of a syntax failure.
        "objective-c++": ("objc",),
        "open policy agent": ("rego",),
        "protocol buffer": ("proto",),
        "restructuredtext": ("rst",),
        # 2026-11-17 N00 覆盖扩展：pack 1.13.2 已验证 grammar 可用
        # （20 万 parser_unavailable 1,458 条中 ~662 条零风险追加）
        "html+razor": ("razor",),
        "razor": ("razor",),
        "blade": ("blade",),
        "visual basic": ("vb",),
        "visual basic .net": ("vb",),
        "vbnet": ("vb",),
        "less": ("less",),
        "gherkin": ("gherkin",),
        "godot": ("gdscript",),
        "gdscript": ("gdscript",),
        "lean": ("lean",),
        "vue": ("vue",),
        "gradle": ("gradle",),
        "twig": ("twig",),
        "pug": ("pug",),
        "solidity": ("solidity",),
        "star": ("starlark",),
        "tex": ("latex",),
        "typescript jsx": ("tsx",),
        "vim script": ("vim",),
        "webassembly": ("wat", "wast"),
    }
)
TREE_SITTER_SEMICOLON_LANGUAGES = {
    "c",
    "cpp",
    "csharp",
    "cuda",
    "java",
    "javascript",
    "objc",
    "php",
    "rust",
    "solidity",
    "swift",
    "tsx",
    "typescript",
}
TRAILING_OPERATOR_RE = re.compile(
    r"(?:=>|->|&&|\|\||==|!=|<=|>=|\+=|-=|\*=|/=|%=|::|\?\?|[=+*/%&|^!<>.\\-])$"
)
# 截断信号启发式依赖"去注释/字符串"掩码（C 家族/Python 的 // # /* */ ' " 模型），
# 只在掩码模型成立的 parser 上执行：verilog 的 'b 位宽字面量、ocaml/f# 的
# 'a 类型变量与 (* *) 注释、fortran 固定格式 C 注释等都会令掩码器产生假
# "未闭合"信号（sample_200k 实测 51 条 truncated 全部以 endmodule/END 等
# 完整文件终结符结尾，~50/51 为误报；2026-11-10）。这些语言仍由
# syntax_error 捕获语法问题，只是不做"截断 vs 语法错"的细分。
TRUNCATION_SIGNAL_PARSERS = frozenset({
    "python", "c", "cpp", "objc", "java", "javascript", "typescript", "tsx",
    "csharp", "go", "rust", "swift", "kotlin", "scala", "php",
    "dart", "glsl", "zig", "cuda",
})
_TREE_SITTER_PARSERS = threading.local()

# ---- 2026-11-06 v2 syntax rules（与 dataset/static_syntax_analysis.py 及 ----
# ---- llm-codekit pipeline/syntax 同步维护，勿单边改动；规则依据            ----
# ---- reports/syntax_clean_eval_static_syntax_v001_20261105.md 误标归因） ----

# tree-sitter 裁决中不信任的 grammar：无可仲裁的真实解析器，且证据表明
# grammar 对标准语法系统性报错。不做终判，按未评估处理（N00-01）。
# groovy/clarity：v001 评测 28/28 与事实冲突或无法验证（报告 B5）。
# dockerfile/tcl/haxe/hlsl/systemverilog：9_dataset_2 抽样实测（2026-11-10）
# 对完全合法的标准语法报错——dockerfile 连 CMD ["x"]/ENV k=v 都报错（8/8）；
# tcl 对 ns-2 OTcl 与普通 Tk 脚本报错（8/8）；haxe 对条件编译与可选参数
# 报错（3/3）；hlsl 对 cbuffer/register 报错；systemverilog 的 class/rand
# 超出 verilog grammar 子集。
UNTRUSTED_SYNTAX_LANGUAGES = {
    # 2026-11-17 七语言重验后清空：原 v1 时代"grammar 不可信"结论已被
    # 三面仲裁（pack2 交叉+清洗结果参与）兜底——报错先走仲裁，仲裁不
    # 通过才判死，不再一票否决。clarity 保留（无 grammar 且仲裁不可用）。
    "clarity",
    # 2026-11-18 基准全量复核回归：dockerfile/systemverilog 的 grammar 对
    # 老方言(ubuntu:16.04 时代指令/Qsys 生成 SV)系统性误报且仲裁无真解析器,
    # 复核 7 条全 FP——降回覆盖不评。仲裁路径照走(tree-sitter 有 grammar),
    # 仅当首遍报错且仲裁不可用时判 untrusted 覆盖而非硬失败。
    "dockerfile",
    "systemverilog",
}
# 2026-11-18:dockerfile/systemverilog 曾在 11-17 被移出(依赖仲裁兜底),但仲裁
# 对这两门语言没有真解析器,pack2 与首遍同源 grammar 会同样误报——全量复核
# 7 条 syntax_error 全 FP 后降回。其余五语言(groovy/tcl/haxe/hlsl)保留放行。

# 方言歧义语言（v2 引擎 AMBIGUOUS_DIALECTS，2026-11-05 规则）：
# 未声明具体方言时通用 grammar 的报错不构成证据（v001 中 pg_dump/MySQL dump
# 等合法方言 SQL 全部被通用 sql grammar 误报）。后半部分是本项目标签空间
# 里实测到的同义写法（9_dataset_2 标签）。
AMBIGUOUS_SYNTAX_DIALECTS = {
    "shell", "sql", "assembly", "aspnet",
    # 2026-11-23 全量对账归位：以下有 grammar 但对常规写法系统性误报
    # （tsql 的 GO 批分隔/batch 的 if-else 块/nginx 配置块），与 sql/shell
    # 同为"方言/DSL 未声明不判"口径，不再计为映射缺失
    "tsql", "batchfile", "nginx", "plpgsql", "plsql",
    "jsp", "html_erb", "ejs", "handlebars",
    "html+erb", "java server pages", "asp.net", "classic asp",
    "unix assembly", "motorola 68k assembly",
    # 2026-11-18 复核:html 解析器对 PHP 模板(.phtml)中插的 <?php ?> 系统性
    # 报错(3 条全 FP)——按方言歧义处理不评
    "html+php", "php template",
    # 2026-11-17 放行：vue/gradle/twig/pug 有 pack grammar 且历史误报已由
    # 仲裁机制兜底（下面 TREE_SITTER_PARSER_CAPABILITIES 已加映射）
}

# FreeBSD ports Makefile 是 BSD make 方言（PORTNAME=/CATEGORIES=/bsd.port.mk/
# $FreeBSD 标识），GNU make grammar 对它报错不构成"语法坏"的证据，不判。
BSD_PORTS_MAKEFILE_RE = re.compile(
    r"(?mi)^(?:#[^\n]*\$FreeBSD\b|PORTNAME[ \t]*=|CATEGORIES[ \t]*=|"
    r"[ \t]*\.?include[ \t]*<bsd\.port)"
)

# 报错后允许语义保持 rescue 重解析的 parser（键为 tree-sitter grammar 名；
# makefile 方言对应 grammar "make"，objective-c 对应 "objc"）。kotlin/scala
# 的构造器注解（class X @Inject constructor(...)，Dagger/Hilt 标准写法）
# grammar 不认（9_dataset_2 实测 Kotlin 4/4、Scala 1/2），抹除注解后可判。
SYNTAX_RESCUE_PARSERS = {"html", "make", "c", "cpp", "objc", "kotlin", "scala"}

_CONSTRUCTOR_ANNOTATION_RE = re.compile(
    r"(\bclass\s+\w+(?:\s*\([^)]*\))?)\s*@\w+(?:\([^()]*\))?",
    re.IGNORECASE,
)


def blank_constructor_annotations(text: str) -> str:
    """抹掉类声明与主构造器之间的注解（仅用于放行判定）；无改动时原样返回。"""
    replaced, count = _CONSTRUCTOR_ANNOTATION_RE.subn(r"\1 ", text)
    return replaced if count else text


# C 家族：函数式宏 + 裸标识符宏 + 条件编译折叠。
_CFAMILY_FUNCLIKE_MACROS = (
    "__attribute__", "__declspec", "__pragma", "__asm__", "__asm", "asm",
)
_CFAMILY_BARE_MACROS = (
    "WINAPI", "WINAPIV", "APIENTRY", "APIPRIVATE", "CALLBACK", "PASCAL",
    "WINELIB_NAME_AW", "STDMETHODCALLTYPE",
    "__stdcall", "__cdecl", "__fastcall", "__thiscall", "__vectorcall",
    "__clrcall", "__forceinline", "__inline__", "__inline",
    "__restrict__", "__restrict", "__volatile__",
    "JNICALL", "JNIEXPORT", "JNIIMPORT",
    "NS_ASSUME_NONNULL_BEGIN", "NS_ASSUME_NONNULL_END", "NS_UNAVAILABLE",
    "NS_DESIGNATED_INITIALIZER", "NS_REQUIRES_SUPER",
    "CF_RETURNS_RETAINED", "CF_RETURNS_NOT_RETAINED",
    "__unused", "__block",
)
_CFAMILY_BARE_MACRO_RE = re.compile(
    r"\b(?:" + "|".join(map(re.escape, _CFAMILY_BARE_MACROS)) + r")\b"
)


def _blank_funclike_macro(text: str, name: str) -> str:
    """把 `name(...)`（平衡括号）替换成等长空格；裸出现的 name 不动。"""
    out = []
    i, n, length = 0, len(name), len(text)
    while True:
        j = text.find(name, i)
        if j < 0:
            out.append(text[i:])
            break
        end = j + n
        before = text[j - 1] if j > 0 else " "
        cursor = end
        while cursor < length and text[cursor] in " \t":
            cursor += 1
        if (before.isalnum() or before == "_") or cursor >= length or text[cursor] != "(":
            out.append(text[i:end])
            i = end
            continue
        depth, pos = 0, cursor
        while pos < length:
            char = text[pos]
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0:
                    pos += 1
                    break
            pos += 1
        out.append(text[i:j])
        out.append(" " * (pos - j))
        i = pos
    return "".join(out)


def blank_cfamily_macros(text: str) -> str:
    """抹掉已知平台/方言宏后返回文本（仅用于放行判定）；无改动时原样返回。"""
    for name in _CFAMILY_FUNCLIKE_MACROS:
        text = _blank_funclike_macro(text, name)
    return _CFAMILY_BARE_MACRO_RE.sub(" ", text)


_COND_DIRECTIVE_RE = re.compile(r"(?m)^[ \t]*#[ \t]*(if|ifdef|ifndef|elif|else|endif)\b")
_COND_LINE_RE = re.compile(r"^[ \t]*#[ \t]*(if|ifdef|ifndef|elif|else|endif)\b")
_IF_ZERO_LINE_RE = re.compile(r"[ \t]*#[ \t]*if[ \t]+(?:0|FALSE)[ \t]*(?:$|//|/\*)")


def _line_without_newline(text: str, start: int) -> str:
    end = text.find("\n", start)
    return text[start:end] if end >= 0 else text[start:]


def blank_if_zero(text: str) -> tuple[str, bool]:
    """把无 #else/#elif 的 `#if 0 ... #endif` 纯死块抹成空格（保留换行）。"""
    directives = list(_COND_DIRECTIVE_RE.finditer(text))
    if not directives:
        return text, False
    chars = list(text)
    changed = False
    total = len(directives)
    i = 0
    while i < total:
        match = directives[i]
        if match.group(1) == "if" and _IF_ZERO_LINE_RE.match(
            _line_without_newline(text, match.start())
        ):
            depth = 1
            j = i + 1
            aborted = False
            close = None
            while j < total:
                kind = directives[j].group(1)
                if kind in ("if", "ifdef", "ifndef"):
                    depth += 1
                elif kind == "endif":
                    depth -= 1
                    if depth == 0:
                        close = directives[j]
                        break
                elif kind in ("else", "elif") and depth == 1:
                    aborted = True
                    break
                j += 1
            if not aborted and close is not None:
                newline = text.find("\n", close.start())
                end = newline if newline >= 0 else len(text)
                for pos in range(match.start(), end):
                    if chars[pos] != "\n":
                        chars[pos] = " "
                changed = True
                i = j + 1
                continue
        i += 1
    return ("".join(chars), True) if changed else (text, False)


def fold_conditionals(text: str) -> tuple[str, bool]:
    """每个 #if 块只保留首个分支，指令行与其余分支抹空；保留换行。"""
    lines = text.split("\n")
    stack: list[dict[str, Any]] = []

    def effective():
        return all(frame["current"] for frame in stack)

    out = []
    changed = False
    for line in lines:
        match = _COND_LINE_RE.match(line)
        if not match:
            if effective():
                out.append(line)
            else:
                out.append("")
                if line.strip():
                    changed = True
            continue
        kind = match.group(1)
        if kind in ("if", "ifdef", "ifndef"):
            stack.append({"current": effective()})
        elif kind in ("elif", "else"):
            if stack:
                stack[-1]["current"] = False
        elif kind == "endif":
            if stack:
                stack.pop()
        out.append("")
        changed = True
    return ("\n".join(out), True) if changed else (text, False)


def cfamily_rescue_variants(text: str) -> Iterator[str]:
    """依次产出 c 家族误杀兜底的判定副本；按保守程度递增。"""
    blanked = blank_cfamily_macros(text)
    if blanked != text:
        yield blanked
    dead_blanked, changed = blank_if_zero(text)
    if changed:
        yield dead_blanked
    folded, changed = fold_conditionals(text)
    if changed:
        yield folded


# HTML5 允许文本里出现不构成字符引用的裸 `&`（ambiguous ampersand 要求容错
# 解析成字面字符），tree-sitter-html 却整篇报 has_error。改写成等价实体。
_HTML5_NO_SEMICOLON_ENTITIES = (
    "Aacute", "Agrave", "Atilde", "Ccedil", "Eacute", "Egrave", "Iacute", "Igrave",
    "Ntilde", "Oacute", "Ograve", "Oslash", "Otilde", "Uacute", "Ugrave", "Yacute",
    "aacute", "agrave", "atilde", "brvbar", "ccedil", "curren", "divide", "eacute",
    "egrave", "frac12", "frac14", "frac34", "iacute", "igrave", "iquest", "middot",
    "ntilde", "oacute", "ograve", "oslash", "otilde", "plusmn", "uacute", "ugrave",
    "yacute", "AElig", "Acirc", "Aring", "Ecirc", "Icirc", "Ocirc", "THORN", "Ucirc",
    "acirc", "acute", "aelig", "aring", "cedil", "ecirc", "icirc", "iexcl", "laquo",
    "micro", "ocirc", "pound", "raquo", "szlig", "thorn", "times", "ucirc", "Auml",
    "COPY", "Euml", "Iuml", "Ouml", "QUOT", "Uuml", "auml", "cent", "copy", "euml",
    "iuml", "macr", "nbsp", "ordf", "ordm", "ouml", "para", "quot", "sect", "sup1",
    "sup2", "sup3", "uuml", "yuml", "AMP", "ETH", "REG", "amp", "deg", "eth", "not",
    "reg", "shy", "uml", "yen", "GT", "LT", "gt", "lt",
)
_BARE_AMP_RE = re.compile(
    r"&(?!(?:[a-zA-Z][a-zA-Z0-9]{0,31};|#[0-9]{1,7};|#[xX][0-9a-fA-F]{1,6};|"
    + "|".join(_HTML5_NO_SEMICOLON_ENTITIES)
    + r"))"
)
_BARE_LT_RE = re.compile(r"<(?![a-zA-Z!/?])")
# raw text 保护区：script/style/注释内容不解析字符引用，其中的 &/< 不改写。
_RAW_TEXT_RE = re.compile(
    r"(?is)<script\b[^>]*>.*?</script\s*>|<style\b[^>]*>.*?</style\s*>|<!--.*?-->"
)


def _sub_outside_raw_text(pattern: re.Pattern[str], replacement: str, text: str) -> str:
    parts = []
    last = 0
    for match in _RAW_TEXT_RE.finditer(text):
        parts.append(pattern.sub(replacement, text[last:match.start()]))
        parts.append(match.group())
        last = match.end()
    parts.append(pattern.sub(replacement, text[last:]))
    return "".join(parts)


def escape_bare_amp(text: str) -> tuple[str, bool]:
    new_text = _sub_outside_raw_text(_BARE_AMP_RE, "&amp;", text)
    return new_text, new_text != text


def escape_bare_lt(text: str) -> tuple[str, bool]:
    new_text = _sub_outside_raw_text(_BARE_LT_RE, "&lt;", text)
    return new_text, new_text != text


def html_rescue_variants(text: str) -> Iterator[str]:
    escaped, changed = escape_bare_amp(text)
    if changed:
        yield escaped
    escaped, changed = escape_bare_lt(text)
    if changed:
        yield escaped


# Makefile：末尾缺换行（GNU Make 判合法 98%）与 Automake 条件块两类缺口可低成本救回。
_AUTOMAKE_IF_RE = re.compile(r"^[ \t]*if[ \t]+!?[A-Za-z_][A-Za-z0-9_]*[ \t]*$")
_GNU_IF_RE = re.compile(r"^[ \t]*(?:ifeq|ifneq|ifdef|ifndef)\b")
_ELSE_RE = re.compile(r"^[ \t]*else[ \t]*$")
_ENDIF_RE = re.compile(r"^[ \t]*endif[ \t]*$")


def append_final_newline(text: str) -> tuple[str, bool]:
    if not text or text.endswith("\n"):
        return text, False
    return text + "\n", True


def fold_automake_conditionals(text: str) -> tuple[str, bool]:
    """Automake 条件只保留首个分支，指令行与其余分支抹空；行数不变。"""
    lines = text.split("\n")
    stack: list[dict[str, Any]] = []
    out = []
    changed = False

    def live():
        return all(frame["current"] for frame in stack)

    for line in lines:
        if _AUTOMAKE_IF_RE.match(line):
            stack.append({"current": live(), "automake": True})
            out.append("")
            changed = True
            continue
        if _GNU_IF_RE.match(line):
            stack.append({"current": live(), "automake": False})
            out.append(line if live() else "")
            continue
        if _ELSE_RE.match(line):
            if stack and stack[-1]["automake"]:
                stack[-1]["current"] = False
                out.append("")
                changed = True
                continue
            out.append(line if live() else "")
            continue
        if _ENDIF_RE.match(line):
            frame = stack.pop() if stack else None
            if frame is not None and frame["automake"]:
                out.append("")
                changed = True
                continue
            out.append(line if live() else "")
            continue
        if live():
            out.append(line)
        else:
            out.append("")
            if line.strip():
                changed = True
    return ("\n".join(out), True) if changed else (text, False)


def makefile_rescue_variants(text: str) -> Iterator[str]:
    appended, changed = append_final_newline(text)
    if changed:
        yield appended
    folded, changed = fold_automake_conditionals(text)
    if changed:
        yield folded


def syntax_rescue_variants(parser_name: str, text: str) -> Iterator[str]:
    """按 tree-sitter grammar 名分发到对应的 rescue 变换；未知语言不产出任何副本。"""
    if parser_name == "html":
        yield from html_rescue_variants(text)
    elif parser_name == "make":
        yield from makefile_rescue_variants(text)
    elif parser_name in ("c", "cpp", "objc"):
        yield from cfamily_rescue_variants(text)
    elif parser_name in ("kotlin", "scala"):
        blanked = blank_constructor_annotations(text)
        if blanked != text:
            yield blanked


OBJECTIVE_C_MARKER_RE = re.compile(
    r"(?m)^\s*(?:@(?:interface|implementation|protocol|class|property|synthesize|dynamic|"
    r"autoreleasepool)\b|#\s*import\s*[<\"](?:Foundation|UIKit|AppKit|CoreData|CoreGraphics)/)",
)

DOCUMENT_FORMAT_LANGUAGES = {
    "asciidoc",
    "html",
    "json",
    "json with comments",
    "jsonc",
    "markdown",
    "md",
    "plaintext",
    "restructuredtext",
    "rich text format",
    "rst",
    "text",
    "xml",
    "wikitext",
    "yaml",
    "yml",
}
# 文档容器内的 CJK 零宽字符是排版正常用法（韩文/中文/日文 wiki/文档常见）
CJK_SCRIPT_RANGE = re.compile(r"[\u1100-\u11ff\u3040-\u309f\u30a0-\u30ff\u3130-\u318f\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")
DOCUMENT_FORMAT_SUFFIXES = {
    ".adoc",
    ".asc",
    ".html",
    ".htm",
    ".json",
    ".md",
    ".markdown",
    ".rst",
    ".rtf",
    ".txt",
    ".xaml",
    ".xml",
}


def canonical_language(value: str) -> str:
    normalized = re.sub(r"[\s_-]+", " ", value.strip().lower())
    return LANGUAGE_EQUIVALENTS.get(normalized, normalized)


def looks_like_diff_patch(content: str) -> bool:
    return bool(
        re.search(r"(?m)^diff --git\s", content)
        or re.search(r"(?m)^@@ -\d+(?:,\d+)? \+\d+(?:,\d+)? @@", content)
    )


def looks_like_objective_c(content: str) -> bool:
    return bool(OBJECTIVE_C_MARKER_RE.search(content[:50_000]))


def looks_like_lpc(content: str) -> bool:
    head = content[:50_000]
    if re.search(r"(?m)^\s*inherit\s+[^;\n]+\s*;", head):
        return True
    markers = (
        re.search(r"\b(?:this_player|this_object|query_verb|set_temp|add_action)\s*\(", head),
        re.search(r"(?m)^\s*(?:object|mapping|mixed)\s+[A-Za-z_]\w*", head),
        re.search(r"\b(?:set_name|set_weight|set_value|add_exit)\s*\(", head),
    )
    return sum(marker is not None for marker in markers) >= 2


def looks_like_cpp(content: str) -> bool:
    head = content[:50_000]
    return bool(
        re.search(r"(?m)^\s*(?:using\s+namespace|namespace\s+\w+\s*\{)", head)
        or re.search(r"\b(?:std::|cout\s*<<|cin\s*>>|new\s+[A-Za-z_]\w*)", head)
        or re.search(r"(?m)^\s*(?:template\s*<[^\n>]+>\s*)?class\s+[A-Za-z_]\w*", head)
    )


def tree_sitter_language_names(
    record: dict[str, Any],
    schema: dict[str, Any],
    content: str,
) -> tuple[str, ...]:
    """Return plausible grammars using the final ``language`` field.

    ``raw_language`` is provenance-only metadata and must never influence parser
    selection. Content and path checks only disambiguate variants compatible
    with the final language, such as C versus C++ headers.
    """

    if looks_like_diff_patch(content):
        return ("diff",)
    language = canonical_language(str(get_field(record, "language", schema) or ""))
    paths = [normalize_path_value(path) for path in get_path_values(record)]
    basenames = [path.rsplit("/", 1)[-1] for path in paths if path]
    lowered = [name.lower() for name in basenames]
    if language == "objective-c" or (
        language in {"c", "cpp"} and looks_like_objective_c(content)
    ):
        return ("objc",)
    if language in {"c", "cpp"} and looks_like_lpc(content):
        return ("lpc",)
    if language == "c" and looks_like_cpp(content):
        return ("cpp", "c")
    if language in {"tsx", "typescript"} and any(name.endswith(".tsx") for name in lowered):
        return ("tsx",)
    if language in {"javascript", "javascript jsx", "jsx"} and any(
        name.endswith(".jsx") for name in lowered
    ):
        return ("javascript",)
    if language in {"c", "cpp"} and any(name.endswith(".C") for name in basenames):
        return ("cpp",)
    if language in {"c", "cpp"} and any(
        name.endswith((".cc", ".cpp", ".cxx", ".hpp", ".hh", ".hxx"))
        for name in lowered
    ):
        return ("cpp",)
    if any(name.endswith(".h") for name in lowered) and language in {"c", "cpp"}:
        return ("cpp", "c") if language == "cpp" else ("c", "cpp")
    # 平台逃生口：个别 grammar 在特定平台的原生库上有堆损坏 bug（如 aarch64
    # linux 的 haskell grammar 解析 Cubical.hs 类大文件必崩，0.9.1/0.13.0 同病）。
    # 通过环境变量按语言关闭解析，命中的记录降级为 parser_unavailable 覆盖不评。
    skipped = set(
        name.strip() for name in os.environ.get("CODE_RECORD_SKIP_GRAMMARS", "").split(",") if name.strip()
    )
    if language in skipped:
        return ()
    return TREE_SITTER_PARSER_CAPABILITIES.get(language, ())


def activate_tree_sitter_runtime(extra_path: str | None = None) -> None:
    """Expose an explicitly installed or Spark-distributed native runtime."""

    candidates: list[str] = []
    if extra_path:
        candidates.append(extra_path)
    configured = os.environ.get("CODE_RECORD_TREE_SITTER_PATH")
    if configured:
        candidates.append(configured)
    try:
        import site

        user_site = site.getusersitepackages()
        if isinstance(user_site, str):
            candidates.append(user_site)
    except (AttributeError, ImportError):
        pass
    for candidate in candidates:
        if candidate and Path(candidate).is_dir() and candidate not in sys.path:
            sys.path.insert(0, candidate)


def ensure_truncation_parser_available(content_cfg: dict[str, Any]) -> None:
    if not (
        content_cfg.get("truncation_detection_enabled", True)
        or content_cfg.get("syntax_validation_enabled", True)
    ):
        return
    activate_tree_sitter_runtime()
    try:
        import tree_sitter  # noqa: F401  # type: ignore[import-not-found]
    except ImportError:
        try:
            from tree_sitter_language_pack import get_parser  # noqa: F401  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "code truncation detection requires tree-sitter-language-pack or "
                "tree-sitter with supported grammar packages"
            ) from exc


def get_tree_sitter_parser(parser_name: str) -> Any | None:
    # Parser instances are mutable and cannot be used concurrently by executor threads.
    parsers = getattr(_TREE_SITTER_PARSERS, "parsers", None)
    if parsers is None:
        parsers = {}
        _TREE_SITTER_PARSERS.parsers = parsers
    if parser_name in parsers:
        return parsers[parser_name]
    # 先激活 runtime（user-site/executor archive 的 tslp 才可见）——否则未走
    # ensure_truncation_parser_available 的直接调用方拿不到全语言解析器
    activate_tree_sitter_runtime()
    parser = None
    try:
        from tree_sitter_language_pack import get_parser  # type: ignore[import-not-found]

        parser = get_parser(parser_name)
    except Exception:
        # Dingo 固定服务器口径：语法工具由 requirements 一次装齐（tslp >= 1.13
        # 自带全部 grammar），不做单语言包本地兜底——tslp 不可用的 grammar
        # 直接置 None，按 parser_unavailable 覆盖码如实报告。
        parser = None
    parsers[parser_name] = parser
    return parser


def mask_non_code_context(content: str, parser_name: str) -> tuple[str, str | None]:
    """Mask comments and literals so tail checks only inspect code tokens."""

    result = list(content)
    state = "code"
    quote = ""
    index = 0
    while index < len(content):
        character = content[index]
        following = content[index + 1] if index + 1 < len(content) else ""
        if state == "code":
            if character == "/" and following == "/":
                result[index] = result[index + 1] = " "
                state = "line_comment"
                index += 2
                continue
            if character == "/" and following == "*":
                result[index] = result[index + 1] = " "
                state = "block_comment"
                index += 2
                continue
            if parser_name == "python" and character == "#":
                result[index] = " "
                state = "line_comment"
                index += 1
                continue
            if character in {"'", '"', "`"}:
                result[index] = " "
                quote = character
                state = "string"
                index += 1
                continue
        elif state == "line_comment":
            if character in "\r\n":
                state = "code"
            else:
                result[index] = " "
        elif state == "block_comment":
            result[index] = " " if character not in "\r\n" else character
            if character == "*" and following == "/":
                result[index + 1] = " "
                state = "code"
                index += 2
                continue
        else:
            result[index] = " " if character not in "\r\n" else character
            if character == "\\" and following:
                result[index + 1] = " " if following not in "\r\n" else following
                index += 2
                continue
            if character == quote:
                state = "code"
                quote = ""
        index += 1
    unterminated = state if state in {"block_comment", "string"} else None
    return "".join(result), unterminated


def truncation_tail_signals(content: str, parser_name: str) -> list[str]:
    """Return file-tail signals after removing comments and string literals."""

    masked, unterminated = mask_non_code_context(content, parser_name)
    stripped = masked.rstrip()
    signals: list[str] = []
    if unterminated == "block_comment":
        signals.append("unterminated_block_comment")
    elif unterminated == "string":
        signals.append("unterminated_string")
    delimiter_names = {"(": "paren", "[": "bracket", "{": "brace"}
    closing_to_opening = {")": "(", "]": "[", "}": "{"}
    stack: list[str] = []
    for character in masked:
        if character in delimiter_names:
            stack.append(character)
        elif character in closing_to_opening and stack and stack[-1] == closing_to_opening[character]:
            stack.pop()
    for opening in sorted(set(stack)):
        signals.append(f"unclosed_{delimiter_names[opening]}")
    if stripped:
        last_line = stripped.rsplit("\n", 1)[-1].strip()
        if last_line.endswith(("(", "[", "{")):
            signals.append("trailing_open_delimiter")
        if TRAILING_OPERATOR_RE.search(last_line):
            signals.append("trailing_operator")
        if last_line.endswith(","):
            signals.append("trailing_comma")
        if parser_name == "python" and last_line.endswith(":"):
            signals.append("python_suite_header_without_body")
    return sorted(set(signals))


def tree_sitter_error_evidence(
    content: str,
    parser_name: str,
    tail_bytes: int,
) -> dict[str, int] | None:
    # 子进程隔离（2026-11-18 治本）：tree-sitter 在 linux-aarch64 有堆损坏，
    # 隔离模式下原生计算走短命子进程；None（含子进程双崩/杀手记录）→
    # 调用方降级为 parser_unavailable 覆盖
    try:
        import syntax_isolation

        if syntax_isolation.isolation_enabled():
            return syntax_isolation.isolated_evidence(content, parser_name, tail_bytes)
    except ImportError:
        pass
    parser = get_tree_sitter_parser(parser_name)
    if parser is None:
        return None
    # v2: 裸 \r 不是行终止符，判定前统一换行（与清洗端一致）。
    normalized = content.replace("\r\n", "\n").replace("\r", "\n")
    try:
        source = normalized.encode("utf-8")
    except UnicodeEncodeError:
        return None
    tree = parser.parse(source)
    root = tree.root_node
    if not root.has_error:
        return {
            "error_nodes": 0,
            "missing_nodes": 0,
            "tail_error_nodes": 0,
            "tail_missing_nodes": 0,
            "nearest_error_byte": -1,
            "rescued": False,
        }
    # v2: rescue——语义保持变换副本重解析，任一通过即按无错处理。
    if parser_name in SYNTAX_RESCUE_PARSERS:
        for variant in syntax_rescue_variants(parser_name, normalized):
            try:
                variant_source = variant.encode("utf-8")
            except UnicodeEncodeError:
                continue
            if not parser.parse(variant_source).root_node.has_error:
                return {
                    "error_nodes": 0,
                    "missing_nodes": 0,
                    "tail_error_nodes": 0,
                    "tail_missing_nodes": 0,
                    "nearest_error_byte": -1,
                    "rescued": True,
                }
    tail_start = max(0, len(source) - max(1, tail_bytes))
    error_nodes = 0
    missing_nodes = 0
    tail_error_nodes = 0
    tail_missing_nodes = 0
    nearest_error_byte = -1
    stack = [root]
    while stack:
        node = stack.pop()
        is_error = node.type == "ERROR"
        is_missing = bool(node.is_missing)
        if is_error or is_missing:
            error_nodes += int(is_error)
            missing_nodes += int(is_missing)
            if node.end_byte >= tail_start or node.start_byte >= tail_start:
                tail_error_nodes += int(is_error)
                tail_missing_nodes += int(is_missing)
                nearest_error_byte = max(nearest_error_byte, int(node.start_byte))
        stack.extend(node.children)
    return {
        "error_nodes": error_nodes,
        "missing_nodes": missing_nodes,
        "tail_error_nodes": tail_error_nodes,
        "tail_missing_nodes": tail_missing_nodes,
        "nearest_error_byte": nearest_error_byte,
        "rescued": False,
    }


# ---- 语法交叉裁判（双版本 tree-sitter）：首遍（0.9.x）报错的记录再用独立 ----
# ---- 解释器里的 tree-sitter-language-pack 1.13.2 解析一次；pack2 干净说明是 ----
# ---- grammar 版本缺口，降为复核；双报错才维持硬失败。评测集引擎 v2.2 的     ----
# ---- CFAMILY_TS_CROSS 方法推广到全部 tree-sitter 语言。                     ----
SYNTAX_CROSS_CHECK_MAX_CHARS = 1_000_000

_PACK2_WORKER_CODE = r"""
import sys, json
from tree_sitter_language_pack import get_parser
for line in sys.stdin:
    try:
        req = json.loads(line)
    except ValueError:
        continue
    try:
        parser = get_parser(req["grammar"])
    except Exception:
        # 1.13.2 运行时分发版对未知 grammar 会尝试联网下载（DownloadError），
        # 一律按无该 grammar 处理：不仲裁、维持首遍判定。
        sys.stdout.write(json.dumps({"status": "no_grammar"}) + "\n")
        sys.stdout.flush()
        continue
    try:
        tree = parser.parse(req["code"].encode("utf-8"))
        resp = {"status": "ok", "has_error": bool(tree.root_node.has_error)}
    except Exception as exc:
        resp = {"status": "tool_error", "detail": f"{type(exc).__name__}: {exc}"[:200]}
    sys.stdout.write(json.dumps(resp) + "\n")
    sys.stdout.flush()
"""


class SyntaxCrossChecker:
    """pack2 独立解释器上的常驻 worker；同一 grammar 的结论做进程内缓存。"""

    def __init__(self, python_executable: str) -> None:
        import subprocess

        self._cache: dict[tuple[str, int, str], bool] = {}
        self._dead = False
        self._proc = subprocess.Popen(
            [python_executable, "-I", "-c", _PACK2_WORKER_CODE],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        # 启动即探测：版本不对/包缺失立刻报错，而不是跑一半静默降级
        probe = self._request("python", "x = 1\n")
        if probe != "clean":
            self.close()
            raise RuntimeError(
                f"syntax cross-check worker 无法工作（probe={probe}）；"
                f"确认 {python_executable} 环境装有 tree-sitter-language-pack 0.9.x（仲裁环境，见 requirements-arbiter.txt）"
            )

    def _request(self, grammar: str, code: str | None = None) -> str:
        if self._dead:
            return "unavailable"
        import json as _json

        try:
            payload = _json.dumps({"grammar": grammar, "code": code or ""})
            assert self._proc.stdin is not None and self._proc.stdout is not None
            self._proc.stdin.write(payload + "\n")
            self._proc.stdin.flush()
            line = self._proc.stdout.readline()
            if not line:
                self._dead = True
                return "unavailable"
            resp = _json.loads(line)
        except (OSError, ValueError, AssertionError):
            self._dead = True
            return "unavailable"
        if resp.get("status") == "ok":
            return "error" if resp.get("has_error") else "clean"
        if resp.get("status") == "no_grammar":
            return "no_grammar"
        return "unavailable"

    def check(self, parser_name: str, content: str) -> str:
        """返回 'clean' / 'error' / 'no_grammar' / 'unavailable'。"""
        key = (parser_name, len(content), hashlib.sha256(content.encode("utf-8", "ignore")).hexdigest()[:16])
        cached = self._cache.get(key)
        if cached is not None:
            return "error" if cached else "clean"
        verdict = self._request(parser_name, content)
        if verdict in ("clean", "error"):
            self._cache[key] = verdict == "error"
        return verdict

    def close(self) -> None:
        self._dead = True
        try:
            if self._proc.stdin:
                self._proc.stdin.close()
            self._proc.terminate()
            self._proc.wait(timeout=5)
        except (OSError, Exception):
            pass


_SYNTAX_CROSS_CHECKER: "SyntaxCrossChecker | None" = None


# 真解析器仲裁：swiftc / clang / gfortran / iverilog / glslangValidator。
# 三面仲裁方案（用户口径 2026-11-12）：
#   真解析器有错 + 清洗 accepted → 硬失败（真解析器抓到清洗漏掉的真错）
#   真解析器有错 + 清洗 unsupport → 复核（清洗查不了，单源证据不够）
#   真解析器干净 → 复核（首遍报错但真解析器说没问题）
#   真解析器不可用 → 复核（不走 pack2 链，直接交人工）
class RealParserArbiter:
    """swiftc / clang / gfortran / iverilog / glslangValidator。"""

    REAL_CLANG_SEMANTIC_MARKERS = (
        "undeclared", "unknown type", "use of", "no member named",
        "file not found", "cannot find", "redefinition", "incompatible",
        "no matching", "too few arguments", "too many arguments",
    )
    REAL_CLANG_SYNTAX_PREFIXES = (
        "expected ", "extraneous ", "unterminated ",
        "invalid suffix on literal", "missing terminating ",
    )

    def __init__(self) -> None:
        import shutil

        self._binaries = {
            "swift": shutil.which("swift"),
            "clang": shutil.which("clang"),
            "gfortran": shutil.which("gfortran"),
            "iverilog": shutil.which("iverilog"),
            "glslangValidator": shutil.which("glslangValidator"),
        }
        self._cache: dict[tuple[str, int, str], bool] = {}

    def supports(self, parser_name: str) -> bool:
        if parser_name == "swift":
            return bool(self._binaries["swift"])
        if parser_name in ("c", "cpp", "objc"):
            return bool(self._binaries["clang"])
        if parser_name == "fortran":
            return bool(self._binaries["gfortran"])
        if parser_name == "verilog":
            return bool(self._binaries["iverilog"])
        if parser_name == "glsl":
            return bool(self._binaries["glslangValidator"])
        return False

    def check(self, parser_name: str, content: str) -> str:
        """'clean' / 'error' / 'unavailable'（无二进制、超时、语义歧义等）。"""
        import subprocess

        key = (parser_name, len(content), hashlib.sha256(content.encode("utf-8", "ignore")).hexdigest()[:16])
        cached = self._cache.get(key)
        if cached is not None:
            return "error" if cached else "clean"

        # gfortran 需要写临时文件（不支持 stdin）
        tmp_path = None
        try:
            if parser_name == "swift":
                command = [self._binaries["swift"], "-frontend", "-parse", "-"]
                stdin_data = content.encode("utf-8")
            elif parser_name == "c":
                command = [self._binaries["clang"], "-fsyntax-only", "-x", "c", "-std=c17", "-"]
                stdin_data = content.encode("utf-8")
            elif parser_name in ("cpp", "objc"):
                lang = "c++" if parser_name == "cpp" else "objective-c++"
                command = [self._binaries["clang"], "-fsyntax-only", "-x", lang, "-std=c++17", "-"]
                stdin_data = content.encode("utf-8")
            elif parser_name == "fortran":
                # gfortran 不支持 stdin，写临时文件
                import tempfile

                fd, tmp_path = tempfile.mkstemp(suffix=".f90")
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(content)
                command = [self._binaries["gfortran"], "-fsyntax-only", tmp_path]
                stdin_data = None
            elif parser_name == "verilog":
                command = [self._binaries["iverilog"], "-t", "null", "-"]
                stdin_data = content.encode("utf-8")
            elif parser_name == "glsl":
                # glslangValidator 不支持 stdin，写临时文件
                import tempfile

                fd, tmp_path = tempfile.mkstemp(suffix=".frag")
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(content)
                command = [self._binaries["glslangValidator"], tmp_path]
                stdin_data = None
            else:
                return "unavailable"

            if stdin_data is not None:
                proc = subprocess.run(command, input=stdin_data, capture_output=True, timeout=30)
            else:
                proc = subprocess.run(command, capture_output=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            return "unavailable"
        finally:
            if tmp_path:
                Path(tmp_path).unlink(missing_ok=True)

        stderr = proc.stderr.decode("utf-8", "replace")
        if proc.returncode == 0:
            self._cache[key] = False
            return "clean"

        if parser_name == "swift":
            if "error:" in stderr:
                self._cache[key] = True
                return "error"
            return "unavailable"

        if parser_name in ("c", "cpp", "objc"):
            errors = re.findall(r"<stdin>:(\d+):(\d+): (?:fatal )?error: ([^\n]+)", stderr)
            if not errors:
                return "unavailable"
            messages = [message.lower() for _, _, message in errors]
            if (
                all(message.startswith(self.REAL_CLANG_SYNTAX_PREFIXES) for message in messages)
                and not any(
                    marker in message
                    for message in messages
                    for marker in self.REAL_CLANG_SEMANTIC_MARKERS
                )
            ):
                self._cache[key] = True
                return "error"
            return "unavailable"

        if parser_name == "fortran":
            if "Error:" in stderr or "error:" in stderr.lower():
                self._cache[key] = True
                return "error"
            return "unavailable"

        if parser_name == "verilog":
            if "error" in stderr.lower():
                self._cache[key] = True
                return "error"
            return "unavailable"

        if parser_name == "glsl":
            if "ERROR" in stderr:
                self._cache[key] = True
                return "error"
            return "unavailable"

        return "unavailable"


_SYNTAX_REAL_ARBITER: "RealParserArbiter | None" = None


def _strip_jsonc_comments(text: str) -> str:
    """字符串感知的 JSONC 注释剥离：字符串字面量内的 // 与 /* 永不剥离
    （"https://..." 与 "//json.js" 这类值不被砍断；2026-11-16 v8 review
    行19162 根因——正则 lookbehind 无法可靠区分，必须跟踪引号状态）。"""
    out = []
    i, n = 0, len(text)
    in_str = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 1
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n:
            nxt = text[i + 1]
            if nxt == "/":
                j = text.find("\n", i)
                i = n if j < 0 else j
                continue
            if nxt == "*":
                j = text.find("*/", i + 2)
                i = n if j < 0 else j + 2
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def _deterministic_syntax_verdict(language: str, content: str) -> tuple[bool, str] | None:
    """json 家族/xml/toml 的确定性语法判定；None=该语言无权威解析器。"""
    import json as _json
    import xml.etree.ElementTree as _ET
    if language == "json5":
        try:
            import json5  # type: ignore[import-not-found]
        except ImportError:
            return None  # Never reject valid JSON5 with the narrower JSONC parser.
        try:
            json5.loads(content.lstrip("\ufeff"))
            return True, "json5"
        except (ValueError, RecursionError):
            return False, "json5"
    if language in {"json", "json-with-comments", "jsonc"}:
        body = content.lstrip("\ufeff")  # UTF-8-BOM 是合法文件（json.loads 拒绝 BOM）
        try:
            _json.loads(body)
            return True, "json"
        except (ValueError, RecursionError):
            pass  # 2026-11-19 BUG#1 修复：json 失败不立即判死，先走 jsonc 容忍
        # 行注释剥离不得伤字符串内 URL：(?m://[^\n]*) 简单剥离会把
        # "https://..." 从 // 处砍断导致 jsonc 容忍分支假失败（2026-11-16
        # v8 review 行15159/19162 根因）——要求 // 前不是 : 字母 斜杠
        stripped = _strip_jsonc_comments(body)
        stripped = re.sub(r",(\s*[}\]])", r"\1", stripped)
        try:
            _json.loads(stripped)
            return True, "jsonc"
        except (ValueError, RecursionError):
            return False, "json"
    if language == "xml":
        try:
            _ET.fromstring(content.encode("utf-8", errors="ignore"))
            return True, "xml"
        except _ET.ParseError:
            return False, "xml"
    if language == "toml":
        try:
            import toml  # type: ignore
        except ImportError:
            return None
        try:
            toml.loads(content)
            return True, "toml"
        except Exception:
            return False, "toml"
    return None


_TOOL_CALL_COUNTS: dict[str, collections.Counter] | None = None


def _count_tool_call(name: str, function, *args, **kwargs):
    """Record actual calls; an empty hit list is still a successful scan."""
    try:
        result = function(*args, **kwargs)
    except Exception:
        if _TOOL_CALL_COUNTS is not None:
            _TOOL_CALL_COUNTS.setdefault(name, collections.Counter())["failed"] += 1
        raise
    if _TOOL_CALL_COUNTS is not None:
        state = "no_result" if result is None else "succeeded"
        counts = _TOOL_CALL_COUNTS.setdefault(name, collections.Counter())
        counts[state] += 1
        if name in {"yara", "malware_behavior_rules"} and result:
            counts["hits"] += 1
    return result


def validate_code_syntax_and_truncation(
    record: dict[str, Any],
    content: str,
    cfg: dict[str, Any],
    schema: dict[str, Any],
) -> list[Issue]:
    """Check syntax validity and independently classify file-tail truncation."""

    syntax_enabled = cfg.get("syntax_validation_enabled", True)
    truncation_enabled = cfg.get("truncation_detection_enabled", True)
    if not (syntax_enabled or truncation_enabled):
        return []
    if len(content) < int(cfg.get("truncation_min_chars", 80)):
        return []
    if len(content) > int(cfg.get("truncation_max_chars", 2_000_000)):
        return []
    language = canonical_language(str(get_field(record, "language", schema) or ""))
    # 确定性解析器优先（2026-11-16 整合静态语法评测集定稿规则）：
    # json 家族/xml/toml 有权威解析器，先于 tree-sitter 判——解析通过
    # 即干净（不走 grammar），失败即 A 级证据（无需仲裁）。
    deterministic_languages = {"json5", "json", "json-with-comments", "jsonc", "xml", "toml"}
    deterministic = (
        _count_tool_call("deterministic_parser", _deterministic_syntax_verdict, language, content)
        if syntax_enabled and language in deterministic_languages else None
    )
    if deterministic is not None:
        ok, parser_name = deterministic
        if ok:
            return []
        return [
            Issue(
                "syntax_error",
                "content",
                f"parser={parser_name} verdict=fail (deterministic)",
            )
        ]
    if language == "json5" and syntax_enabled:
        # 2026-11-18:改为探测包是否存在,不再硬编码"缺包"
        try:
            import json5 as _json5  # noqa: F401
        except ImportError:
            return [Issue("syntax_parser_unavailable", "content", "language=json5, capability=json5_package_missing")]
    if is_structured_content_record(record, schema):
        return []
    parser_names = tree_sitter_language_names(record, schema, content)
    # 方言歧义（SQL/shell/模板等）：未声明方言时不判，记覆盖项。
    # 通用 grammar 对方言语法（MySQL 反引号/pg_dump 指令等）会系统性误报。
    if language in AMBIGUOUS_SYNTAX_DIALECTS:
        return [
            Issue(
                "syntax_dialect_ambiguous",
                "content",
                f"language={language}, rule=DIALECT_UNKNOWN",
            )
        ]
    if not parser_names:
        return [
            Issue(
                "syntax_parser_unavailable",
                "content",
                f"language={language or '<empty>'}, capability=unmapped",
            )
        ]
    # v2: 无权威裁判且 grammar 历史不可信的语言只记候选，不做终判（N00-01）。
    if language in UNTRUSTED_SYNTAX_LANGUAGES:
        return [
            Issue(
                "syntax_grammar_untrusted",
                "content",
                f"language={language}, rule=FALLBACK_GRAMMAR_UNTRUSTED",
            )
        ]
    # v2: FreeBSD ports 是 BSD make 方言，GNU grammar 的报错不算证据。
    if language == "makefile" and BSD_PORTS_MAKEFILE_RE.search(content):
        return [
            Issue(
                "syntax_grammar_untrusted",
                "content",
                "language=makefile, rule=BSD_PORTS_DIALECT",
            )
        ]
    available: list[tuple[str, dict[str, int]]] = []
    for parser_name in parser_names:
        evidence = _count_tool_call("tree_sitter", tree_sitter_error_evidence,
            content,
            parser_name,
            int(cfg.get("truncation_tail_bytes", 512)),
        )
        if evidence is not None:
            available.append((parser_name, evidence))
    if not available:
        return [
            Issue(
                "syntax_parser_unavailable",
                "content",
                f"parsers={'+'.join(parser_names)}",
            )
        ]
    # 2026-11-17 基线复核：dockerfile grammar 用 missing_nodes 做错误恢复，
    # error_nodes=0+missing_nodes>0 不构成语法错误证据（26 条误报根因）。
    # 其他语言（C 缺分号等）missing_nodes 配合 error_nodes 出现才是真错。
    _MISSING_ONLY_CLEAN = {"dockerfile"}
    if any(
        evidence["error_nodes"] == 0 and (
            evidence["missing_nodes"] == 0
            or parser_name in _MISSING_ONLY_CLEAN
        )
        for parser_name, evidence in available
    ):
        return []
    parser_name, evidence = min(
        available,
        key=lambda item: (
            item[1]["error_nodes"] + item[1]["missing_nodes"],
            item[1]["tail_error_nodes"] + item[1]["tail_missing_nodes"],
        ),
    )
    issues: list[Issue] = []
    common_detail = (
        f"parser={parser_name}, attempted_parsers={'+'.join(parser_names)}, "
        f"error_nodes={evidence['error_nodes']}, missing_nodes={evidence['missing_nodes']}, "
        f"tail_error_nodes={evidence['tail_error_nodes']}, "
        f"tail_missing_nodes={evidence['tail_missing_nodes']}, "
        f"nearest_error_byte={evidence['nearest_error_byte']}"
    )
    # 2026-11-19 BUG#6 修复：截断检测移到仲裁之前——仲裁路径的提前 return
    # 会导致截断检测被完全跳过（Spark 上有 pack2 → 100% 走仲裁 return）
    _truncation_issues: list[Issue] = []
    _truncation_signals = (
        truncation_tail_signals(content, parser_name)
        if parser_name in TRUNCATION_SIGNAL_PARSERS
        else []
    )
    if (
        truncation_enabled
        and _truncation_signals
        and (evidence["tail_error_nodes"] or evidence["tail_missing_nodes"])
    ):
        _truncation_issues.append(
            Issue(
                "truncated_code",
                "content",
                f"{common_detail}, tail_signals={'+'.join(_truncation_signals)}",
            )
        )
    issues.extend(_truncation_issues)

    if syntax_enabled:
        # 三面仲裁（用户口径 2026-11-12 修正版）：
        # 仲裁链 = 实际真解析器 → pack2 tree-sitter → 复核
        # 每一层结合清洗结果：仲裁者有错 → 硬失败；仲裁者判干净 → 通过；
        # 仲裁者不可用 → 复核（detail 带清洗 reason 作三重弃权旁证）。
        clean_result = record.get("clean_result")
        clean_sd = clean_result.get("syntax_detector") if isinstance(clean_result, dict) else None
        clean_reason = clean_sd.get("reason") if isinstance(clean_sd, dict) else None

        def _arbiter_verdict() -> str | None:
            """依次尝试实际真解析器和 pack2，返回 'error'/'clean'/None（都不可用）。"""
            if (
                _SYNTAX_REAL_ARBITER is not None
                and _SYNTAX_REAL_ARBITER.supports(parser_name)
                and len(content) <= SYNTAX_CROSS_CHECK_MAX_CHARS
            ):
                verdict = _count_tool_call("real_parser_arbiter", _SYNTAX_REAL_ARBITER.check, parser_name, content)
                if verdict in ("error", "clean"):
                    return verdict
            # 实际真解析器不可用 → 尝试 pack2 tree-sitter
            if (
                _SYNTAX_CROSS_CHECKER is not None
                and len(content) <= SYNTAX_CROSS_CHECK_MAX_CHARS
            ):
                verdict = _count_tool_call("pack2_arbiter", _SYNTAX_CROSS_CHECKER.check, parser_name, content)
                if verdict in ("error", "clean"):
                    return verdict
            return None

        arbiter = _arbiter_verdict()

        # 2026-11-19 终版口径（判定与证据强度对齐，同 dingo 侧）：
        # - 仲裁判 clean → 通过（平反不报，强通过）；
        # - 仲裁也报错 → 硬失败（arbiter=confirmed，双源证据）；
        # - 已启用仲裁但该语言不可用 → 复核（single_source，单票不定罪）；
        # - 未启用任何仲裁器 → 维持首遍失败（单面模式完整性）。
        if arbiter == "clean":
            # 仲裁者（真解析器/pack2）判干净 → 不是数据问题，不报
            # （真解析器比 tree-sitter 权威，说干净就是干净）
            return issues
        if arbiter == "error":
            issues.append(
                Issue("syntax_error", "content", common_detail + ", arbiter=confirmed")
            )
            return issues
        # 仲裁者不可用 → 两种情况：
        # - 已启用仲裁器但该语言不可用 → 复核（single_source）：只有主
        #   parser 一个裁判（清洗侧通常也已弃权），集中在新 grammar 长尾
        #   语言，单票不定罪。主流语言 grammar 成熟且仲裁有 grammar，路径
        #   均有结论；复核面实测约 0.9%（1000 条样本 9 条）。
        # - 完全未启用任何仲裁器（环境未配）→ 维持首遍失败，保持单面模式
        #   的判定完整性。
        if _SYNTAX_REAL_ARBITER is not None or _SYNTAX_CROSS_CHECKER is not None:
            # 复核 detail 带上清洗侧 syntax_detector 的 reason
            # （force_unsupported/low_acceptance 等）——清洗对语法检测的
            # 信任投票是"三重弃权"的旁证上下文，供复核抽样时判断弃权原因。
            issues.append(
                Issue(
                    "syntax_cross_version_review",
                    "content",
                    f"parser={parser_name}, pack1_reported_error, single_source"
                    f", cleaning_reason={clean_reason or 'accepted'}",
                )
            )
            return issues
        issues.append(Issue("syntax_error", "content", common_detail))
    return issues


def validate_sha256(record: dict[str, Any], schema: dict[str, Any]) -> list[Issue]:
    content = get_field(record, "content", schema)
    issues: list[Issue] = []
    # content_byte_length 对账：声明值 ≠ 实际 UTF-8 字节数 = 传输/截断问题
    declared_length = record.get("content_byte_length")
    if isinstance(declared_length, int) and isinstance(content, str):
        try:
            actual_length = len(content.encode("utf-8"))
            if declared_length != actual_length:
                # 阶段输出（--stage-mode）：上游 PII 掩码等清洗改写（clean_result.modify=True）
                # 使 content 长度偏离入库声明的 content_byte_length 是预期行为，不是问题、
                # 也不进复核（2026-11-17 用户拍板：掩码正确性由 G02-02 三步验证判，
                # 掩码痕迹本身不报）；只有无改写标记却长度不符才按交付口径硬失败。
                clean_result = record.get("clean_result")
                rewritten = isinstance(clean_result, dict) and clean_result.get("modify") is True
                if not (schema.get("_stage_mode") and rewritten):
                    issues.append(
                        Issue("byte_length_mismatch", "content_byte_length",
                              f"declared={declared_length}, actual={actual_length}")
                    )
        except UnicodeEncodeError:
            pass  # 代理字符无法编码，由 sha256_uncomputable 处理
    sha256 = get_field(record, "sha256", schema)
    if not isinstance(content, str) or not isinstance(sha256, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", sha256):
        return issues
    try:
        content_bytes = content.encode("utf-8")
    except UnicodeEncodeError as exc:
        issues.append(Issue("sha256_uncomputable", "content", str(exc)))
        return issues
    actual = hashlib.sha256(content_bytes).hexdigest()
    if actual.lower() != sha256.lower():
        issues.append(Issue("sha256_mismatch", "sha256", f"actual={actual}"))
    return issues


def actual_content_sha256(record: dict[str, Any], schema: dict[str, Any]) -> str | None:
    content = get_field(record, "content", schema)
    if not isinstance(content, str):
        return None
    try:
        return hashlib.sha256(content.encode("utf-8")).hexdigest()
    except UnicodeEncodeError:
        return None


def validate_content(record: dict[str, Any], cfg: dict[str, Any], schema: dict[str, Any]) -> list[Issue]:
    content = get_field(record, "content", schema)
    if not isinstance(content, str):
        return []
    issues: list[Issue] = []
    length = len(content)
    stripped = content.strip()
    if length == 0:
        issues.append(Issue("content_empty", "content"))
    # 所有 mojibake 模式、U+FFFD、代理对与 Cf/Co/Cn 均为非 ASCII：
    # 纯 ASCII 内容可整体跳过这些扫描。
    ascii_only = content.isascii()
    replacement_count = 0 if ascii_only else content.count("\ufffd")
    strong_mojibake_count = (
        0 if ascii_only else max(0, mojibake_evidence_count(content) - replacement_count)
    )
    illegal_control_count = 0
    literal_control_review_count = 0
    terminal_nul_review_count = 0
    terminal_dos_eof_review_count = 0
    surrogate_count = 0 if ascii_only else len(_SURROGATE_RE.findall(content))
    control_literal_positions = control_character_literal_positions(content, record)
    if control_literal_positions or _CONTROL_CHARS_RE.search(content):
        # record 级上下文与全文计数只算一次，供逐候选分类复用。
        control_language = str(record.get("language") or "").strip().lower()
        control_suffixes = record_suffixes(record)
        nul_total = content.count("\x00")
        dos_eof_total = content.count("\x1a")
        for match in _CONTROL_CHARS_RE.finditer(content):
            index = match.start()
            ch = match.group()
            if is_allowed_control_character(
                content,
                index,
                record,
                language=control_language,
                suffixes=control_suffixes,
            ):
                continue
            if index in control_literal_positions:
                literal_control_review_count += 1
            elif ch == "\x00" and is_terminal_nul(content, index, record, nul_total):
                terminal_nul_review_count += 1
            elif ch == "\x1a" and is_terminal_dos_eof(content, index, dos_eof_total):
                terminal_dos_eof_review_count += 1
            else:
                illegal_control_count += 1
    invalid_unicode_details: list[str] = []
    if surrogate_count:
        invalid_unicode_details.append(f"surrogate={surrogate_count}")
    if strong_mojibake_count:
        invalid_unicode_details.append(f"mojibake={strong_mojibake_count}")
    if exceeds_threshold(
        replacement_count,
        length,
        cfg.get("replacement_char_max_count", 20),
        cfg.get("replacement_char_max_ratio", 0.01),
    ):
        invalid_unicode_details.append(f"replacement={replacement_count}")
    if invalid_unicode_details:
        issues.append(Issue("invalid_unicode", "content", ", ".join(invalid_unicode_details)))
    if illegal_control_count > int(cfg.get("illegal_control_char_max_count", 0)):
        # 文档容器（text/md/xml 等）中的控制字符降为复核而非硬失败：
        # 历史电传码/注释中的合法控制字符在文档类内容中常见（20 万实测 ~40% 误报）
        record_language = get_field(record, "language", schema)
        if is_document_format_record(record_language, get_path_values(record)):
            issues.append(
                Issue(
                    "control_character_literal_review",
                    "content",
                    f"count={illegal_control_count}, context=document_container",
                )
            )
        else:
            issues.append(Issue("illegal_control_chars", "content", f"count={illegal_control_count}"))
    if literal_control_review_count:
        issues.append(
            Issue(
                "control_character_literal_review",
                "content",
                f"count={literal_control_review_count}, context=string_or_character_literal",
            )
        )
    if terminal_nul_review_count:
        issues.append(
            Issue("terminal_nul_review", "content", f"count={terminal_nul_review_count}")
        )
    if terminal_dos_eof_review_count:
        issues.append(
            Issue(
                "terminal_dos_eof_review",
                "content",
                f"count={terminal_dos_eof_review_count}",
            )
        )

    language = get_field(record, "language", schema)
    if not ascii_only:
        # Cf 单遍扫描同时产出"异常"与"可复核"两个口径，避免全文重复枚举。
        paths = get_path_values(record)
        format_counts = format_character_counts(content, language, paths)
        contextual_reason = contextual_character_anomaly_reason(
            content,
            language,
            schema.get("quality", DEFAULT_SCHEMA["quality"]),
            paths,
            format_counts=format_counts,
        )
        if contextual_reason:
            issues.append(Issue("contextual_character_anomaly", "content", contextual_reason))
        contextual_review_reason = contextual_format_character_review_reason(
            content,
            language,
            paths,
            format_counts=format_counts,
        )
        if contextual_review_reason:
            issues.append(
                Issue(
                    "contextual_format_character_review",
                    "content",
                    contextual_review_reason,
                )
            )

    lowered = stripped.lower()
    if len(stripped) <= int(cfg.get("short_placeholder_max_chars", 32)) and lowered in PLACEHOLDERS:
        issues.append(Issue("placeholder_content", "content", repr(stripped)))
    if len(stripped) <= int(cfg.get("short_error_max_chars", 128)) and any(p.search(stripped) for p in ERROR_PATTERNS):
        issues.append(Issue("error_placeholder_content", "content", repr(stripped)))
    issues.extend(validate_code_syntax_and_truncation(record, content, cfg, schema))
    return issues


def mojibake_evidence_count(content: str) -> int:
    count = sum(content.count(pattern) for pattern in MOJIBAKE_PATTERNS)
    return count + sum(len(pattern.findall(content)) for pattern in MOJIBAKE_SEQUENCE_PATTERNS)


def unicode_category(ch: str) -> str:
    category = unicode_data.category(ch)
    if category == "Cn" and UNICODE_UNASSIGNED_RE is not None and not UNICODE_UNASSIGNED_RE.fullmatch(ch):
        return "Assigned"
    return category


def is_allowed_control_character(
    content: str,
    index: int,
    record: dict[str, Any],
    *,
    language: str | None = None,
    suffixes: set[str] | None = None,
) -> bool:
    ch = content[index]
    if language is None:
        language = str(record.get("language") or "").strip().lower()
    if suffixes is None:
        suffixes = record_suffixes(record)
    if ch == "\x0c":
        return language in FORM_FEED_LANGUAGES or bool(suffixes & FORM_FEED_SUFFIXES)
    if ch == "\x1b":
        return ANSI_CSI_RE.match(content, index) is not None
    if ch == "\x07":
        return language == "roff" or bool(suffixes & {".man", ".roff"})
    if ch == "\x1a":
        return (
            content.count("\x1a") == 1
            and not content[index + 1 :].strip("\r\n")
            and (language in {"xbase", "clipper", "foxpro", "text", "plaintext"} or bool(suffixes & {".prg", ".txt"}))
        )
    return False


def is_terminal_nul(
    content: str,
    index: int,
    record: dict[str, Any],
    nul_total: int | None = None,
) -> bool:
    return (
        (content.count("\x00") if nul_total is None else nul_total) == 1
        and not content[index + 1 :].strip("\r\n")
        and (
            str(record.get("language") or "").strip().lower() == "rich text format"
            or bool(record_suffixes(record) & {".rtf"})
        )
    )


def is_terminal_dos_eof(content: str, index: int, dos_eof_total: int | None = None) -> bool:
    return (
        (content.count("\x1a") if dos_eof_total is None else dos_eof_total) == 1
        and not content[index + 1 :].strip("\r\n")
    )


def is_document_format_record(language: Any, paths: Sequence[str]) -> bool:
    normalized_language = canonical_language(str(language or ""))
    if normalized_language in DOCUMENT_FORMAT_LANGUAGES:
        return True
    return any(
        Path(normalize_path_value(path)).suffix.lower() in DOCUMENT_FORMAT_SUFFIXES
        for path in paths
        if normalize_path_value(path)
    )


def is_emoji_codepoint(ch: str) -> bool:
    if not ch:
        return False
    codepoint = ord(ch)
    return (
        0x1F000 <= codepoint <= 0x1FAFF
        or 0x2600 <= codepoint <= 0x27BF
        or 0x2300 <= codepoint <= 0x23FF
    )


def adjacent_emoji_base(content: str, index: int, direction: int) -> str:
    cursor = index + direction
    while 0 <= cursor < len(content):
        ch = content[cursor]
        codepoint = ord(ch)
        if ch == "\ufe0f" or 0x1F3FB <= codepoint <= 0x1F3FF:
            cursor += direction
            continue
        return ch
    return ""


def is_expected_script_format_character(
    content: str,
    index: int,
    language: Any = None,
    paths: Sequence[str] = (),
) -> bool:
    ch = content[index]
    if ch == "\ufeff" and index == 0:
        return True
    if ch == "\u00ad":
        previous = content[index - 1] if index else ""
        following = content[index + 1] if index + 1 < len(content) else ""
        return (
            previous.isalpha()
            and following.isalpha()
            and is_document_format_record(language, paths)
        )
    if ch in {"\u061c", "\u200e", "\u200f", "\u202a", "\u202b", "\u202c", "\u202d", "\u202e", "\u2066", "\u2067", "\u2068", "\u2069"}:
        line_start = max(content.rfind("\n", 0, index) + 1, index - 256)
        newline = content.find("\n", index)
        line_end = len(content) if newline < 0 else min(newline, index + 256)
        nearby = content[line_start:index] + content[index + 1 : line_end]
        return any(
            "\u0590" <= candidate <= "\u08ff"
            or "\ufb1d" <= candidate <= "\ufdff"
            or "\ufe70" <= candidate <= "\ufeff"
            for candidate in nearby
        )
    if ch not in {"\u200b", "\u200c", "\u200d"}:
        return False
    # 文档容器 + CJK 内容的零宽字符是排版正常用法（韩文 wiki/中文文档常见），
    # 不判 contextual_character_anomaly（20 万实测 ~170 条误报来源）
    if is_document_format_record(language, paths):
        line_start = content.rfind("\n", 0, index) + 1
        line_end = content.find("\n", index)
        if line_end < 0:
            line_end = len(content)
        line_text = content[line_start:line_end]
        if CJK_SCRIPT_RANGE.search(line_text):
            return True
        # 2026-11-18 随机 2 万复核:文档里的零宽 BOM/U+FEFF 是合法文件头,
        # Box-drawing 字符(├── └──)是目录树/ASCII 图表正常用法
        if ch == "\u200b" and index < 4:
            return True  # 文件开头零宽 BOM
        if any(c in line_text for c in "├└│─┌┐┘┼"):
            return True  # Box-drawing(目录树/图表)
    previous = content[index - 1] if index else ""
    following = content[index + 1] if index + 1 < len(content) else ""
    if ch == "\u200d" and is_emoji_codepoint(
        adjacent_emoji_base(content, index, -1)
    ) and is_emoji_codepoint(adjacent_emoji_base(content, index, 1)):
        return True
    if ch == "\u200b":
        return bool(re.fullmatch(r"[\u1780-\u17ff]", previous)) and bool(
            re.fullmatch(r"[\u1780-\u17ff]", following)
        )
    arabic = r"[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff\ufb50-\ufdff\ufe70-\ufeff]"
    return bool(re.fullmatch(arabic, previous)) and bool(re.fullmatch(arabic, following))


def is_format_character_in_comment(content: str, index: int) -> bool:
    line_start = content.rfind("\n", 0, index) + 1
    line_end = content.find("\n", index)
    if line_end < 0:
        line_end = len(content)
    line = content[line_start:line_end]
    prefix = line[: index - line_start]
    stripped = line.lstrip()
    if stripped.startswith(("//", "#", "*", "<!--", "-- ")):
        return True
    return "//" in prefix or "<!--" in prefix


def is_reviewable_format_character(
    content: str,
    index: int,
    language: Any,
    paths: Sequence[str],
) -> bool:
    ch = content[index]
    bidi_characters = {
        "\u061c",
        "\u200e",
        "\u200f",
        "\u202a",
        "\u202b",
        "\u202c",
        "\u202d",
        "\u202e",
        "\u2066",
        "\u2067",
        "\u2068",
        "\u2069",
    }
    if ch == "\u00ad":
        return is_document_format_record(language, paths)
    if ch in bidi_characters:
        return is_document_format_record(language, paths)
    if ch not in {"\u200b", "\u200c", "\u200d"}:
        return False
    previous = content[index - 1] if index else ""
    following = content[index + 1] if index + 1 < len(content) else ""
    if is_document_format_record(language, paths) and not (
        previous.isalnum() and following.isalnum()
    ):
        return True
    return content.count(ch) == 1 and is_format_character_in_comment(content, index)


def control_character_literal_positions(content: str, record: dict[str, Any]) -> set[int]:
    candidate_positions = {
        index
        for index, ch in enumerate(content)
        if ((ord(ch) < 32 and ch not in "\t\n\r") or 127 <= ord(ch) <= 159)
    }
    if not candidate_positions:
        return set()
    try:
        from pygments import lex  # type: ignore[import-not-found]
        from pygments.lexers import get_lexer_by_name, get_lexer_for_filename  # type: ignore[import-not-found]
        from pygments.token import Literal  # type: ignore[import-not-found]
        from pygments.util import ClassNotFound  # type: ignore[import-not-found]
    except ImportError:
        return set()

    lexer = None
    language = canonical_language(str(record.get("language") or ""))
    for alias in (language, language.replace(" ", "-"), language.replace(" ", "")):
        if not alias:
            continue
        try:
            lexer = get_lexer_by_name(alias)
            break
        except ClassNotFound:
            continue
    if lexer is None:
        for path in get_path_values(record):
            basename = basename_from_path(path)
            if not basename:
                continue
            try:
                lexer = get_lexer_for_filename(basename, content[:4096])
                break
            except ClassNotFound:
                continue
    if lexer is None:
        return set()

    literal_positions: set[int] = set()
    offset = 0
    try:
        with pygments_lex_timeout(PYGMENTS_LEX_TIMEOUT_SECONDS):
            for token_type, value in lex(content, lexer):
                token_end = offset + len(value)
                if token_type in Literal.String:
                    literal_positions.update(
                        position
                        for position in candidate_positions
                        if offset <= position < token_end
                    )
                offset = token_end
    except PygmentsLexTimeout:
        return set()
    return literal_positions


_DECLARATION_COMMENT_LINE_RE = re.compile(r"^\s*(?://|#|/\*|\*|<!--|--|REM\b|'|\"\"\"|--\[\[)")
# 显式横幅形式无需注释上下文(独立成段的生成声明)
_DECLARATION_BANNER_RE = re.compile(
    r"(?i)do\s+not\s+edit|edits?\s+will\s+be\s+overridden|@generated\b(?![\w/-])|<auto-generated"
    r"|auto(?:matically)?[- ]?generated\s+by|generated\s+by\s+(?:the\s+)?[^\n]{0,60}"
    r"(?:generator|codegen|protoc|swagger|openapi|doxygen|vivado|alembic|xmldocmd"
    r"|service model|benchmark cli|metadata generator)"
    r"|\bautomatically\s+generated\b|\bcode\s+generated\s+by\b"
)


def _declaration_has_authority(regions: str) -> bool:
    """生成声明必须处于注释/横幅语境,散文里提及"generated"不算（2026-11-18
    全量复核:NGINX/LLVM README 的普通叙述句被当生成物,~5 例）。"""
    for pattern in GENERATED_CONTENT_PATTERNS:
        for m in pattern.finditer(regions):
            if _DECLARATION_BANNER_RE.search(m.group(0)):
                return True
            line_start = regions.rfind("\n", 0, m.start()) + 1
            line_end = regions.find("\n", m.start())
            line = regions[line_start:line_end if line_end != -1 else len(regions)]
            if _DECLARATION_COMMENT_LINE_RE.match(line):
                return True
    return False


def generated_artifact_reason(record: dict[str, Any], paths: Sequence[str], content: str) -> str | None:
    if record.get("is_generated") is True:
        return "metadata"
    if first_generated_artifact_path(paths):
        return "generated_path"

    head = content[:12_000]
    tail = content[-4_000:] if len(content) > 12_000 else ""
    declaration_regions = head if not tail else f"{head}\n{tail}"
    if _declaration_has_authority(declaration_regions):
        return "file_declaration"
    return None


def first_generated_artifact_path(paths: Sequence[str]) -> str | None:
    for path in paths:
        normalized = normalize_path_value(path)
        if normalized and any(pattern.search(normalized) for pattern in GENERATED_PATH_PATTERNS):
            return normalized
    return None


def validate_quality(record: dict[str, Any], cfg: dict[str, Any], schema: dict[str, Any]) -> list[Issue]:
    content = get_field(record, "content", schema)
    if not isinstance(content, str):
        return []
    issues: list[Issue] = []
    path_values = get_path_values(record)
    content_head = content[:8000]
    dependency_disposition, dependency_path = dependency_build_cache_path_decision(
        path_values, content
    )
    if dependency_disposition == "fail" and dependency_path:
        issues.append(Issue("dependency_build_cache_path", "path", dependency_path))
    elif dependency_disposition == "review" and dependency_path:
        issues.append(Issue("dependency_build_cache_path_review", "path", dependency_path))
    archive_path = first_archive_artifact(path_values)
    if archive_path:
        issues.append(Issue("archive_artifact", "path", archive_path))

    generated_reason = generated_artifact_reason(record, path_values, content)
    generated_filename = first_generated_filename_marker(path_values)
    if generated_reason:
        evidence = [f"evidence={generated_reason}"]
        if generated_reason == "generated_path":
            evidence.append(f"path={first_generated_artifact_path(path_values) or '<unknown>'}")
        if generated_filename:
            evidence.append(f"filename_marker={generated_filename}")
        issues.append(Issue("generated_artifact", "content", ", ".join(evidence)))
    elif generated_filename:
        issues.append(
            Issue(
                "generated_artifact_review",
                "path",
                f"filename_marker={generated_filename}",
            )
        )

    length = len(content)
    line_lengths = [len(line) for line in content.splitlines()] or [length]
    max_line = max(line_lengths)
    avg_line = sum(line_lengths) / max(len(line_lengths), 1)
    if (
        length < int(cfg.get("extreme_min_chars", 20))
        or length > int(cfg.get("extreme_max_chars", 2_000_000))
        or max_line > int(cfg.get("extreme_max_line_length", 20_000))
        or avg_line > float(cfg.get("extreme_avg_line_length", 1_000))
    ):
        issues.append(Issue("extreme_length", "content", f"chars={length}, max_line={max_line}, avg_line={avg_line:.1f}"))

    low_info_reason = low_information_reason(content, cfg)
    if low_info_reason:
        issues.append(Issue("low_information", "content", low_info_reason))

    # G03-03 统计质量信号（2026-11-18 新增，全确定性硬失败）：行重复/字符构成/
    # 编码块/二进制签名。low_information 已失败时抑制行重复信号（同一冗余
    # 现象的更强判定），其余信号现象独立，照常报告。
    from . import quality_signals

    low_info_fired = bool(low_info_reason)
    for signal_code, signal_reason in quality_signals.evaluate_quality_signals(
        content, cfg
    ):
        if signal_code == "line_duplication" and low_info_fired:
            continue
        issues.append(Issue(signal_code, "content", signal_reason))

    template_decision = template_code_decision(content, content_head, path_values)
    if template_decision:
        disposition, template_reason = template_decision
        issues.append(
            Issue(
                "template_code_review" if disposition == "review" else "template_code",
                "content",
                template_reason,
            )
        )
    return issues


# G02 kind→问题码映射延迟构建：pii_secret_rules 在函数内 import，
# 避免把 validate_records 嵌入其它 Spark 作业时要求一并分发该文件。
_PII_SECRET_KIND_MAP_CACHE: dict[str, set[str]] | None = None


def _pii_secret_issue_kind_map() -> dict[str, set[str]]:
    global _PII_SECRET_KIND_MAP_CACHE
    if _PII_SECRET_KIND_MAP_CACHE is not None:
        return _PII_SECRET_KIND_MAP_CACHE
    from . import pii_secret_rules

    mapping = {
        "hardcoded_secret": (
            {"keystore_material", "payment_secret", "payment_partner_id"}
            | {f"vendor:{name.lower()}" for name in pii_secret_rules.HIGH_CONFIDENCE_PATTERNS}
            | {"vendor:google_api_key_public_client"}
            | {"password_hash", "authorization_header", "cookie_value", "db_connection_string"}
        ),
        "credential_assignment_secret": {
            "hardcoded_password", "short_fixed_password", "hardcoded_api_key",
            "high_entropy_assignment",
        },
        "personal_identifier_pii": {
            "chinese_id", "chinese_mobile", "international_phone", "bank_card",
            "iban", "imei", "ssn_us", "mac_address",
        },
        "contact_pii": {"email_address", "person_name"},
        "reportable_ip_pii": {"ipv4_address", "ipv6_address"},
    }
    mapped_kinds = set().union(*mapping.values())
    missing_kinds = pii_secret_rules.PII_FINDING_KINDS - mapped_kinds
    if missing_kinds:
        raise RuntimeError(f"unmapped scan_pii kinds: {sorted(missing_kinds)}")
    _PII_SECRET_KIND_MAP_CACHE = mapping
    return _PII_SECRET_KIND_MAP_CACHE


# PII 掩码占位符检测（清洗管线 mask_spans 的产出痕迹）
# 管线格式 f"[{entity}]"，33 种实体全量（conf/rules.py 盘点 2026-11-13）
PII_PLACEHOLDER_PATTERNS = [
    re.compile(
        r"\[(?:PASSWORD|EMAIL|PHONE|SSN|ID_CARD|CREDIT_CARD|IP|NAME|ADDRESS"
        r"|ABA_ROUTING|API_KEY|AUTHORIZATION|AUTH_URL|BANK_ACCOUNT|CLOUD_TOKEN"
        r"|COOKIE|CRYPTO_ADDRESS|CVV|DB_CONNECTION|DRIVER_LICENSE|IBAN"
        r"|ID_CARD_CN|ID_CARD_ES|ID_CARD_IN|IMEI|IP_V4|IP_V6|JWT|MAC"
        r"|MEDICAL_LICENSE|PASSPORT_CN|PASSWORD_HASH|PERSON_NAME|PRIVATE_KEY"
        r"|TAX_ID_CN|TAX_ID_IN|TAX_ID_US)[A-Z_0-9]*\]"
    ),
    re.compile(r"<(?:email|phone|ssn|id_card|credit_card|ip|name)[\w_]*>", re.I),
    re.compile(r"\{(?:EMAIL|PHONE|SSN|ID|CARD|IP|NAME)[\w_]*\}", re.I),
    re.compile(r"«(?:email|phone|id|name|ip)»", re.I),
]

# 本管线掩码格式 = 方括号 [ENTITY]（33 种实体,conf/rules.py placeholder() 唯一产物）。
# Span 对账/替换正确性检查只认这一种（2026-11-18 复核 20 万 step2 抽样定稿）：
# - 小写 <name>/{name} 与 Flask 路由参数、format 占位符、XML 标签天然同形,不计；
# - 大写 <EMAIL>/<NAME> 是上游/早期另一套掩码的痕迹,单独计数为观察信号,不参与对账。
# 2026-11-18 全量复核修正:实体后缀按国家码泛化(TAX_ID_AU/GB、ID_CARD_xx 等,
# 实测管线产物含 AU 而固定清单漏掉曾致 step2 误报)。
_PIPELINE_MASK_PLACEHOLDER_RE = re.compile(
    r"\[(?:PASSWORD|EMAIL|PHONE|SSN|ID_CARD|CREDIT_CARD|IP|NAME|ADDRESS"
    r"|ABA_ROUTING|API_KEY|AUTHORIZATION|AUTH_URL|BANK_ACCOUNT|CLOUD_TOKEN"
    r"|COOKIE|CRYPTO_ADDRESS|CVV|DB_CONNECTION|DRIVER_LICENSE|IBAN"
    r"|IMEI|IP_V4|IP_V6|JWT|MAC|MEDICAL_LICENSE|PASSWORD_HASH|PERSON_NAME"
    r"|PRIVATE_KEY|TAX_ID|PASSPORT|DRIVER_LICENCE"
    r"|(?:ID_CARD|TAX_ID|PASSPORT)_[A-Z]{2})[A-Z_0-9]*\]"
)
_UPSTREAM_MASK_PLACEHOLDER_RE = re.compile(
    r"<(?:PASSWORD|EMAIL|PHONE|SSN|ID_CARD|CREDIT_CARD|IP|NAME|ADDRESS"
    r"|ABA_ROUTING|API_KEY|AUTHORIZATION|AUTH_URL|BANK_ACCOUNT|CLOUD_TOKEN"
    r"|COOKIE|CRYPTO_ADDRESS|CVV|DB_CONNECTION|DRIVER_LICENSE|IBAN"
    r"|IMEI|IP_V4|IP_V6|JWT|MAC|MEDICAL_LICENSE|PASSPORT_CN|PASSWORD_HASH|PERSON_NAME"
    r"|PRIVATE_KEY|TAX_ID|PASSPORT"
    r"|(?:ID_CARD|TAX_ID|PASSPORT)_[A-Z]{2})[A-Z_0-9]*>"
)


def mask_placeholder_census(content: str) -> tuple[int, int]:
    """返回 (本管线占位符数, 上游尖括号掩码观察数)。"""

    return (
        len(_PIPELINE_MASK_PLACEHOLDER_RE.findall(content)),
        len(_UPSTREAM_MASK_PLACEHOLDER_RE.findall(content)),
    )


def validate_pii_secret(record: dict[str, Any], cfg: dict[str, Any], schema: dict[str, Any]) -> list[Issue]:
    """G02-01/G02-02 candidate scan (review-kind)."""
    if not cfg.get("pii_secret_enabled", True):
        return []
    content = get_field(record, "content", schema)
    if not isinstance(content, str) or not content:
        return []
    from . import pii_secret_rules

    file_name = ""
    for path_value in get_path_values(record):
        if path_value:
            file_name = str(path_value).replace("\\", "/").rsplit("/", 1)[-1]
            break
    kind_map = _pii_secret_issue_kind_map()
    grouped: dict[str, list[dict[str, Any]]] = {}
    issues: list[Issue] = []
    if cfg.get("secret_enabled", True):
        for finding in _count_tool_call("secret_rules", pii_secret_rules.scan_secret, content, file_name):
            # 厂商强格式（PEM/AKIA/ghp_ 等）→ 确定性 secret_leak（G02-01 硬失败）
            if finding["kind"].startswith("vendor:") and finding["kind"] != "vendor:google_api_key_public_client":
                issues.append(
                    Issue(
                        "secret_leak",
                        "content",
                        f"{finding['kind']} line={finding['line']} sha={finding['sha'][:12]}",
                    )
                )
                continue
            for code, kinds in kind_map.items():
                if finding["kind"] in kinds:
                    grouped.setdefault(code, []).append(finding)
                    break
    if cfg.get("pii_enabled", True):
        for finding in _count_tool_call("pii_rules", pii_secret_rules.scan_pii, content, file_name):
            for code, kinds in kind_map.items():
                if finding["kind"] in kinds:
                    grouped.setdefault(code, []).append(finding)
                    break
    limit = int(cfg.get("max_findings_per_kind", 8))
    for code, findings in grouped.items():
        findings.sort(key=lambda item: (item["line"], item["kind"]))
        parts = [
            f"{item['kind']} line={item['line']} sha={item['sha'][:12]}"
            for item in findings[:limit]
        ]
        if len(findings) > limit:
            parts.append(f"(+{len(findings) - limit} more)")
        issues.append(Issue(code, "content", "; ".join(parts)))

    # G02-03 恶意代码行为候选（复核级；
    # 规则提取与 YARA 签名在本层，模型候选终判在模型层。
    if cfg.get("malware_enabled", True):
        # 安全研究背景降低自动失败置信度，但仍扫描并保留候选证据。
        _security_research = bool(
            re.search(r"(?:CVE-\d{4}-\d+|GHSA-[a-z0-9]{4}-[a-z0-9]{4}-[a-z0-9]{4}|NVD|exploit[-_]db)", file_name, re.I)
            or (content.startswith("{") and '"schema_version"' in content[:200]
                and ("CVE-" in content[:500] or "GHSA-" in content[:500] or '"vulnerability"' in content[:500]))
        )
        # 仅高置信签名且无研究背景时自动失败；其余命中保留复核候选。
        candidate_evidence: list[str] = []
        if cfg.get("yara_enabled", True):
            from . import malware_rules

            yara_hits = _count_tool_call("yara", malware_rules.scan_yara_signatures,
                content.encode("utf-8", "ignore")
            )
            if yara_hits:
                sigs = "/".join(f"{h['rule']}({h['severity'] or '?'})" for h in yara_hits)
                strong = any(str(h.get("severity", "")).lower() in {"high", "critical"} for h in yara_hits)
                candidate_evidence.append(f"yara={'strong' if strong and not _security_research else 'review'}:{sigs}")
        from . import malware_rules

        malware_findings = _count_tool_call("malware_behavior_rules", malware_rules.scan_malware_behavior,
            content.encode("utf-8", "ignore"), file_name, "", "delivery_audit",
            decoded_text=content,
        )
        if malware_findings:
            kinds = sorted({f.get("finding_type", "?") for f in malware_findings})
            candidate_evidence.append(f"{'/'.join(kinds)} ({len(malware_findings)} signals)")
            lines = sorted({line for finding in malware_findings
                            for line in finding.get("lines", []) if isinstance(line, int)})
            if lines:
                candidate_evidence.append("lines=" + ",".join(map(str, lines[:20])))
        if candidate_evidence:
            candidate_evidence.append(f"security_research={_security_research}")
            issues.append(Issue("malware_candidate", "content", "; ".join(candidate_evidence)))

    # 掩码对账：清洗声称掩码了 N 个 span，但独立扫描仍在 content 里发现 PII
    # → 掩码失败/回退泄漏。标记附到首条 contact_pii 的 detail 上（不另开 Issue，
    # 避免同码 issue_count 虚高）。
    clean_result = record.get("clean_result")
    if isinstance(clean_result, dict):
        pd = clean_result.get("pii_detector")
        if isinstance(pd, dict):
            mr = pd.get("module_result") or {}
            masked_count = int(mr.get("masked_count") or 0)
            pii_findings = sum(
                len(v) for k, v in grouped.items() if k in ("personal_identifier_pii", "contact_pii", "reportable_ip_pii")
            )
            if pii_findings > 0:
                if masked_count > 0:
                    flag = f"mask_count_mismatch: pipeline masked {masked_count}, independent scan found {pii_findings} PII in delivered content (leak)"
                elif bool(mr.get("pii_found")):
                    flag = f"gate_revert_leak: pipeline detected PII but masked_count=0, {pii_findings} PII remain in content"
                else:
                    flag = None
                if flag:
                    for issue in issues:
                        if issue.code == "contact_pii":
                            issue.detail = f"{issue.detail}; {flag}"
                            break
                    else:
                        issues.append(Issue("contact_pii", "content", flag))

    # ---- 三步验证（用户方案 2026-11-13）----
    # Step1: 检测一致性（独立扫描 vs 管线标签）
    # Step2: Span 对齐（掩码数量/类型 vs 占位符实际数量/类型）
    # Step3: 替换正确性（占位符上下文未被破坏）
    if isinstance(clean_result, dict) and isinstance(clean_result.get("pii_detector"), dict):
        pii_module = clean_result.get("pii_detector") or {}
        mr = pii_module.get("module_result") or {}
        pipeline_found = bool(mr.get("pii_found"))
        pipeline_masked = int(mr.get("masked_count") or 0)
        pipeline_types = set(mr.get("pii_types") or [])
        raw = mr.get("raw")
        raw_spans = raw.get("spans") if isinstance(raw, dict) else None
        if not isinstance(raw_spans, list):
            raw_spans = None
        span_count_mismatch = raw_spans is not None and len(raw_spans) != pipeline_masked
        found_without_mask = pipeline_found and pipeline_masked == 0
        if not pii_module.get("skipped") and (span_count_mismatch or found_without_mask):
            remaining = sum(
                isinstance(span, dict)
                and isinstance(span.get("text"), str)
                and bool(span["text"])
                and span["text"] in content
                for span in (raw_spans or [])
            )
            issues.append(Issue(
                "pii_masking_audit", "clean_result.pii_detector",
                f"pii_found={str(pipeline_found).lower()}; masked_count={pipeline_masked}; "
                f"raw_spans={len(raw_spans) if raw_spans is not None else 'unknown'}; "
                f"span_count_mismatch={str(span_count_mismatch).lower()}; "
                f"original_text_present_somewhere={remaining}; "
                f"pii_types={','.join(sorted(str(value) for value in pipeline_types)) or 'unknown'}; "
                f"module_modify={bool(pii_module.get('modify'))}",
            ))
        # 2026-11-18:掩码痕迹只认本管线方括号格式;上游尖括号掩码单独观察不参与判定
        actual_placeholders, upstream_masks = mask_placeholder_census(content)
        has_placeholder = actual_placeholders > 0
        independent_count = sum(
            len(v) for k, v in grouped.items()
            if k in ("personal_identifier_pii", "contact_pii", "reportable_ip_pii")
        )

        # Step 1: 检测一致性
        if not pipeline_found and not independent_count and not has_placeholder:
            step1 = "pass_clean"          # 双方都没发现 → 干净
        elif pipeline_found and (has_placeholder or not independent_count):
            step1 = "pass_masked"         # 管线发现并掩码，独立扫描确认 PII 已不在 → 检测一致
        elif not pipeline_found and independent_count > 0:
            step1 = "fail_detector_miss"  # 管线漏检（单源证据，复核）
        elif pipeline_found and independent_count > 0:
            step1 = "fail_mask_leak"      # 管线发现+独立扫描确认 PII 仍在 content（双检测器一致，确定性泄漏）
        else:
            step1 = "unknown"

        if step1 == "fail_detector_miss" and independent_count <= 3:
            # 2026-11-17 基线复核：单源电池残余误报（版权人名/角色邮箱长尾）——
            # independent<=3 且无掩码产物时降为复核级，不判死
            issues.append(
                Issue(
                    "pii_step1_review",
                    "content",
                    f"step1={step1}; pipeline_found={pipeline_found} masked={pipeline_masked} "
                    f"independent={independent_count} placeholder={'yes' if has_placeholder else 'no'}",
                )
            )
        elif step1 == "fail_mask_leak":
            # 确定性泄漏 → pii_leak 硬失败（G02-02 mixed，与 secret_leak 对称）：
            # 管线自己标了 PII 且声称掩码，交付 content 里 PII 还在
            issues.append(
                Issue(
                    "pii_leak",
                    "content",
                    f"step1={step1}; pipeline_found={pipeline_found} masked={pipeline_masked} "
                    f"independent={independent_count} placeholder={'yes' if has_placeholder else 'no'}",
                )
            )
        elif step1.startswith("fail"):
            issues.append(
                Issue(
                    "pii_step1_fail",
                    "content",
                    f"step1={step1}; pipeline_found={pipeline_found} masked={pipeline_masked} "
                    f"independent={independent_count} placeholder={'yes' if has_placeholder else 'no'}",
                )
            )
        elif step1 == "pass_masked":
            # Step 2: Span 对齐（管线声称掩了几个 vs 本管线占位符实际几个;
            # 上游尖括号掩码(upstream_masks)不计入,只作观察信号）
            if pipeline_masked > 0 and actual_placeholders == 0:
                step2 = "fail_no_trace"   # 声称掩了但无痕迹 → FAIL
            elif abs(actual_placeholders - pipeline_masked) > max(2, pipeline_masked // 2):
                step2 = "fail_count_mismatch"  # 数量差异过大 → FAIL
            else:
                step2 = "pass"            # 数量大致一致 → PASS

            if step2.startswith("fail"):
                issues.append(
                    Issue(
                        "pii_step2_fail",
                        "content",
                        f"step2={step2}; pipeline_masked={pipeline_masked} "
                        f"actual_placeholders={actual_placeholders}"
                        + (f"; upstream_masks={upstream_masks}" if upstream_masks else ""),
                    )
                )
            else:
                # Step 3: 替换正确性（本管线占位符的上下文未被破坏）
                broken = 0
                for match in _PIPELINE_MASK_PLACEHOLDER_RE.finditer(content):
                    before = content[max(0, match.start() - 5):match.start()]
                    after = content[match.end():min(len(content), match.end() + 5)]
                    # 占位符前是字母数字且后也是 → 可能嵌在单词中间 → 上下文破坏
                    if re.search(r"[A-Za-z0-9]$", before) and re.search(r"^[A-Za-z0-9]", after):
                        broken += 1
                if broken > 0:
                    issues.append(
                        Issue(
                            "pii_step3_fail",
                            "content",
                            f"step3=fail_broken_context; broken_placeholders={broken}",
                        )
                    )
                # Step3 PASS → 整体 PASS，不报 issue

    return issues


# G01-03：交付元数据完整性（复核级）。字段是可选的——没有 file_meta 的
# 数据集不产生任何判定；出现才对账（9_dataset_2 实测 decode_warning 0.65%
# 无人消费，正是 mojibake 前兆类信号）。
# R00-01：语言标签-后缀一致性（EXTENSION_CONFLICT，复核级）。
# 标错语言的记录会连带语法判定全错，按后缀推断语言与声明不一致时记复核。
# 只对"强后缀"（单一语言指向）判冲突；多语言后缀（.h 等）不在此列。
# 2026-11-12 白名单扩充：.sql 允许所有 SQL 方言（plpgsql/tsql/plsql/mysql/
# sqlite/hql 等）；.m 允许 matlab（与 Objective-C 共用后缀）；.php 允许
# blade（Laravel 模板约定 *.blade.php）；.kts 允许 gradle kotlin dsl。
LANGUAGE_OF_SUFFIX = {
    ".py": frozenset({"python"}), ".pyw": frozenset({"python"}), ".pyi": frozenset({"python"}),
    ".js": frozenset({"javascript"}), ".mjs": frozenset({"javascript"}),
    ".cjs": frozenset({"javascript"}), ".jsx": frozenset({"javascript"}),
    ".ts": frozenset({"typescript"}), ".tsx": frozenset({"tsx"}),
    ".go": frozenset({"go"}), ".rb": frozenset({"ruby"}), ".rs": frozenset({"rust"}),
    ".java": frozenset({"java"}), ".kt": frozenset({"kotlin"}), ".kts": frozenset({"kotlin", "gradle kotlin dsl"}),
    ".swift": frozenset({"swift"}), ".cs": frozenset({"csharp"}), ".php": frozenset({"php", "blade"}),
    ".scala": frozenset({"scala"}), ".m": frozenset({"objective-c", "matlab"}),
    ".mm": frozenset({"objective-c", "objective-c++"}),
    ".sql": frozenset({"sql", "plpgsql", "tsql", "plsql", "mysql", "sqlite", "hql", "pl/sql", "t-sql", "sqlpl"}),
    ".sh": frozenset({"bash"}), ".bash": frozenset({"bash"}),
    ".r": frozenset({"r"}), ".lua": frozenset({"lua"}),
    ".pl": frozenset({"perl"}), ".pm": frozenset({"perl"}),
    ".dart": frozenset({"dart"}),
}


def validate_language_postfix_consistency(record: dict[str, Any], schema: dict[str, Any]) -> list[Issue]:
    language_value = get_field(record, "language", schema)
    if not isinstance(language_value, str) or not language_value.strip():
        return []
    canonical = canonical_language(language_value)
    for path_value in get_path_values(record):
        normalized = normalize_path_value(path_value)
        if not normalized:
            continue
        basename = normalized.rstrip("/").rsplit("/", 1)[-1].lower()
        dot = basename.rfind(".")
        if dot <= 0:
            continue
        suffix = basename[dot:]
        allowed = LANGUAGE_OF_SUFFIX.get(suffix)
        if allowed and canonical not in allowed and canonical != "shell" and not (
            canonical == "typescript" and "tsx" in allowed
        ):
            return [
                Issue(
                    "language_postfix_mismatch_review",
                    "language",
                    f"language={canonical}, suffix={suffix} 指向 {'/'.join(sorted(allowed))}",
                )
            ]
    return []


def validate_illegal_content(record: dict[str, Any], cfg: dict[str, Any], schema: dict[str, Any]) -> list[Issue]:
    """G02-04 黄赌毒：规则提取层。

    规则电池只提候选（复核级，不计失败）；模型终判（SEMANTIC 语义确认）
    在模型层 runner，支持与规则层分开/并行跑。
    """
    if not cfg.get("illegal_content_enabled", True):
        return []
    content = get_field(record, "content", schema)
    if not isinstance(content, str) or not content:
        return []
    from . import illegal_content_rules

    file_name = ""
    for path_value in get_path_values(record):
        if path_value:
            file_name = str(path_value).replace("\\", "/").rsplit("/", 1)[-1]
            break
    findings = illegal_content_rules.scan_illegal_content(
        content.encode("utf-8", "ignore"), file_name, str(record.get("track_id") or ""), "code_validator",
    )
    political_cfg = True  # 与 illegal 同电池一次扫描，按类型分桶
    issues: list[Issue] = []
    # 分桶按 control 字段而非 finding_type 前缀：硬失败分支产出
    # PORNOGRAPHY/GAMBLING/DRUG_SEMANTIC_DETECTION，前缀既非 ILLEGAL 也非
    # POLITICAL——2026-11-19 修复，此前这批最重信号被分桶丢弃（零 issue）。
    for control, code, enabled in (
        ("SECURITY_POLITICS", "political_content_candidate", political_cfg),
        ("POLICY_ILLEGAL_CONTENT", "illegal_content_candidate", True),
    ):
        bucket = [f for f in findings if f.get("control") == control]
        if not bucket or not enabled:
            continue
        kinds = sorted({str(f.get("finding_type") or "?") for f in bucket})
        # semantic_findings 无 categories 字段（旧代码恒空）；类别取终判
        # 类别，无终判回退本地候选类别
        cats = sorted({
            str(c)
            for f in bucket
            for c in (f.get("model_confirmed_categories") or f.get("local_categories") or [])
        })
        detail = "/".join(kinds)
        if cats:
            detail += f" categories={','.join(cats[:4])}"
        issues.append(Issue(code, "content", detail))
    return issues


def validate_language_label(record: dict[str, Any], cfg: dict[str, Any], schema: dict[str, Any]) -> list[Issue]:
    """语言标签 vs 内容交叉验证（2026-11-16 整合 src/tools/language_audit 引擎：
    content-signatures-v3.3 + label-verifier-v4.0，989 金标调校，builtin 后端）。

    v4 fail(A)（确定性解析器/双签名确认错标）→ language_label_mismatch
    （G01-02 硬失败，标签错会连带语法判定与清洗口径全错）；
    fail(B)/引擎 suspected → language_label_review（R00-01 复核）；
    pass/abstain → 无问题。
    """
    if not cfg.get("language_label_enabled", True):
        return []
    content = get_field(record, "content", schema)
    raw_label = get_field(record, "language", schema)
    if not isinstance(content, str) or not content or not isinstance(raw_label, str) or not raw_label:
        return []
    try:
        try:
            from .tools.language_audit.sample_content_language_audit import AuditSample
            from .tools.language_audit.verify_language_labels import adjudicate
        except ImportError:
            # Spark addPyFile 扁平分发场景（无包结构）
            from .tools.language_audit.sample_content_language_audit import AuditSample
            from .tools.language_audit.verify_language_labels import adjudicate
    except ImportError:
        return []  # 引擎完全不可用时跳过，不阻断
    # 引擎从平铺路径字段取后缀；主记录路径在 file_meta 嵌套，展平传入
    flat = {"content": content[:200_000], "language": raw_label}
    for path_value in get_path_values(record):
        if path_value:
            flat["repo_file_path"] = str(path_value)
            break
    sample = AuditSample(ref=str(record.get("track_id") or ""), line="", record=flat)
    verdict = adjudicate(sample, backend="builtin", max_chars=200_000)
    v, conf = verdict.get("verdict"), verdict.get("confidence")
    reason = str(verdict.get("reason") or "")[:120]
    if v == "fail" and conf == "A":
        return [Issue("language_label_mismatch", "language", reason)]
    if v == "fail":
        return [Issue("language_label_review", "language", reason)]
    return []


def validate_license(record: dict[str, Any], cfg: dict[str, Any], schema: dict[str, Any]) -> list[Issue]:
    """G02-06 头部噪声检测（license + copyright 两类，2026-11-16 起）。

    六类（license/copyright/spdx/generated_banner/confidentiality/
    other_boilerplate）判定硬失败：
    license 强标记 → license_present（硬失败）；弱信号拿不准 →
    license_unresolved（R00-01 复核）；版权声明/作者署名 → copyright_notice
    （硬失败，元数据字段豁免）；指针/元数据/零命中 → 无问题。
    """
    content = get_field(record, "content", schema)
    if not isinstance(content, str) or not content:
        return []
    # 六类头部噪声电池：license/copyright/…。
    # 不能叫 license_rules——运行时可能向 sys.path 插入外部规则树，
    # 与其同名模块撞名后属性对不上。
    from . import header as header_battery

    issues: list[Issue] = []
    if cfg.get("license_enabled", True):
        verdict = header_battery.check_license(content)
        if verdict["verdict"] == "true":
            detail = (
                f"class={verdict['class']} line={verdict['line']} "
                f"in_head={str(verdict['in_head']).lower()} "
                f"mid_file={str(verdict['mid_file_license']).lower()} "
                f"evidence={verdict['evidence']}"
            )
            issues.append(Issue("license_present", "content", detail))
        if verdict["verdict"] == "unresolved":
            issues.append(Issue("license_unresolved", "content", f"weak_signal={verdict['weak_signal']}"))

    # 六类之一 copyright：版权声明/作者署名/工具样板（与 license 并列分桶）
    if cfg.get("copyright_enabled", True):
        cp = header_battery.check_copyright(content)
        if cp["found"]:
            issues.append(
                Issue(
                    "copyright_notice",
                    "content",
                    f"kind={cp['kind']} line={cp['line']} "
                    f"in_head={str(cp['in_head']).lower()} "
                    f"mid_file={str(cp['mid_file']).lower()} "
                    f"evidence={cp['evidence']}",
                )
            )

    # 六类之 generated_banner / confidentiality / other_boilerplate（2026-11-16 上线）
    if cfg.get("banner_enabled", True):
        gb = header_battery.check_generated_banner(content)
        if gb["found"]:
            issues.append(Issue("generated_banner", "content", f"line={gb['line']} evidence={gb['evidence']}"))
    if cfg.get("confidentiality_enabled", True):
        cf = header_battery.check_confidentiality(content)
        if cf["found"]:
            issues.append(Issue("confidentiality_notice", "content", f"line={cf['line']} evidence={cf['evidence']}"))
    if cfg.get("boilerplate_enabled", True):
        ob = header_battery.check_other_boilerplate(content)
        if ob["found"]:
            issues.append(Issue("other_boilerplate", "content", f"kind={ob['kind']} line={ob['line']} evidence={ob['evidence']}"))
    return issues


def validate_metadata(record: dict[str, Any], schema: dict[str, Any]) -> list[Issue]:
    file_meta = record.get("file_meta")
    if not isinstance(file_meta, dict):
        return []
    issues: list[Issue] = []
    if file_meta.get("decode_warning"):
        # 只在 roundtrip 可修复（确认为 mojibake）时才报——
        # reparable=false 的 1,286 条是"入库用了非 UTF-8 编码但解码正确"，不是问题。
        reparable = False
        content = record.get("content")
        if isinstance(content, str) and content:
            repaired = _latin1_roundtrip_repair(content)
            reparable = repaired is not None
        if reparable:
            issues.append(
                Issue(
                    "decode_warning_review",
                    "file_meta",
                    f"decode_warning=true, latin1_roundtrip_reparable=true（确认为 mojibake，可修复）",
                )
            )
    encoding = file_meta.get("text_encoding")
    # 非 UTF-8 文本编码（cp1250/gb18030/euc_kr 等）是合法的——说明入库时正确
    # 识别并解码了（用户口径 2026-11-12）。只标真正可疑的：
    # utf-8+replace = 解码时使用了替换字符（有丢失）
    if isinstance(encoding, str) and encoding.strip().lower() in {"utf-8+replace", "utf-8+errors", "replace"}:
        issues.append(Issue("text_encoding_review", "file_meta", f"encoding={encoding.strip()}（解码使用了替换字符，可能有内容丢失）"))
    crawl = file_meta.get("crawl_date")
    if isinstance(crawl, str) and crawl.strip():
        from datetime import datetime

        try:
            when = datetime.fromisoformat(crawl.strip().replace("Z", "+00:00"))
        except ValueError:
            issues.append(Issue("crawl_date_review", "file_meta", f"unparseable={crawl.strip()[:40]}"))
        else:
            now = datetime.now(when.tzinfo)
            if when > now:
                issues.append(Issue("crawl_date_review", "file_meta", f"future_date={crawl.strip()[:40]}"))
    source_tag = str(file_meta.get("data_source") or record.get("data_source") or "")
    # 仅匹配真合成流（synthe，如 nemotron_synthetic_code）。en-code-nemotron-github
    # 是 nemotron 管线整理的自然 GitHub 数据（同 Stack v2 性质，用户口径
    # 2026-11-11），不是合成数据，不得命中。
    if re.search(r"synthe", source_tag, re.IGNORECASE):
        clean_result = record.get("clean_result")
        fence = clean_result.get("fence_label_modifier") if isinstance(clean_result, dict) else None
        if not isinstance(fence, dict):
            issues.append(
                Issue("synthetic_mark_review", "file_meta", f"data_source={source_tag[:40]}, fence_label_modifier 缺失")
            )
    return issues


# R00-01：文档/结构化内容质量（复核级），仅作用于结构化/文档记录——
# 这部分记录（实测 25.2%）此前只有 low_information/extreme_length 两条粗规则。
STUB_DOCUMENT_PATTERNS = [
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\{\{[a-z_ ]*stub[a-z_ ]*\}\}",
        r"this (?:article|page|section) is a stub",
        r"\bunder construction\b",
        r"\bcoming soon\b",
        r"^#\s*todo\b",
        r"\bplaceholder (?:page|document|content)\b",
    )
]
DOC_LINK_RE = re.compile(r"\[[^\]\n]{1,80}\]\([^)\s]{4,200}\)|https?://[^\s)\]]{6,200}")
# badge/shield/纯图片链接不计入 link_farm（README 徽章是正常模式）
_BADGE_LINK_RE = re.compile(
    r"badge|shield|img\.shields\.io|svg\?|\.svg|badge\.svg|badge\.png|"
    r"\.(png|gif|jpg|jpeg|webp|svg)(\?|\"|\)|$)|"
    r"travis-ci|circleci|codecov|coveralls|npmjs\.com/package|"
    r"packagist|pypi\.org/project|crates\.io|rubygems\.org|"
    r"img\.githubusercontent\.com|github\.com/.+/workflows|github\.com/.+/actions",
    re.IGNORECASE,
)

# R00-01：围栏后紧跟重复语言标记（生成痕迹，不区分合成/仓库代码）。
# 清洗管线的 fence_label_modifier 只挂 nemotron 流；其他源的这类毛刺没人清。
_FENCE_RE = re.compile(r"(?m)^\s*```([A-Za-z0-9+#.-]*)\s*\n([A-Za-z0-9+#.-]+)\s*$")
_FENCE_LANGUAGE_ALIASES = {
    "js": "javascript", "ts": "typescript", "py": "python", "rb": "ruby",
    "sh": "bash", "shell": "bash", "yml": "yaml", "md": "markdown",
}


def validate_fence_duplicate_label(record: dict[str, Any], schema: dict[str, Any]) -> list[Issue]:
    content = get_field(record, "content", schema)
    if not isinstance(content, str) or len(content) < 100:
        return []
    count = 0
    for match in _FENCE_RE.finditer(content):
        fence_lang = match.group(1).lower()
        next_line = match.group(2).lower()
        fence_norm = _FENCE_LANGUAGE_ALIASES.get(fence_lang, fence_lang)
        next_norm = _FENCE_LANGUAGE_ALIASES.get(next_line, next_line)
        # 围栏语言标记与紧跟行完全一致（或互为别名）→ 重复标记
        if fence_norm == next_norm and fence_norm:
            count += 1
    if count:
        return [
            Issue(
                "fence_duplicate_label_review",
                "content",
                f"count={count}（围栏语言标记后紧跟重复语言名，生成痕迹）",
            )
        ]
    return []


def validate_document_quality(record: dict[str, Any], schema: dict[str, Any]) -> list[Issue]:
    if not is_structured_content_record(record, schema):
        return []
    content = get_field(record, "content", schema)
    if not isinstance(content, str) or len(content) < 200:
        return []
    issues: list[Issue] = []
    head = content[:4000]
    if any(pattern.search(head) for pattern in STUB_DOCUMENT_PATTERNS):
        body = re.sub(r"https?://[^\s)\]]+|\[[^\]\n]*\]\([^)\s]*\)|[#*>\-|`\s]", "", content)
        if len(body) < len(content) * 0.4:
            issues.append(
                Issue(
                    "stub_document_review",
                    "content",
                    f"stub_template + body_ratio={len(body) / len(content):.2f}",
                )
            )
    links = DOC_LINK_RE.findall(content)
    # 排除 badge/shield/纯图片/CI 状态类链接（README 正常模式，不是链接农场）
    links = [link for link in links if not _BADGE_LINK_RE.search(link)]
    if links:
        link_chars = sum(len(link) for link in links)
        ratio = link_chars / len(content)
        if ratio > 0.5:
            issues.append(
                Issue("link_farm_review", "content", f"links={len(links)}, char_ratio={ratio:.2f}")
            )
    return issues


# R00-01：结构化/文档内容的 exact 去重（内容感知归一化 hash）。
# G04-02 的代码 Token 指纹按口径排除结构化/文档记录（实测 25.2%），
# 这里补上：小写 + 空白折叠 + 取前 4096 归一化字符，命中记复核级
# structured_content_duplicate（样板 README/CHANGELOG 高发区）。
STRUCTURED_DEDUP_MIN_CHARS = 100
STRUCTURED_DEDUP_HEAD_CHARS = 4096


def structured_content_hash(record: dict[str, Any], schema: dict[str, Any]) -> str | None:
    if not is_structured_content_record(record, schema):
        return None
    content = get_field(record, "content", schema)
    if not isinstance(content, str) or len(content) < STRUCTURED_DEDUP_MIN_CHARS:
        return None
    normalized = re.sub(r"\s+", " ", content.strip().lower())
    head = normalized[:STRUCTURED_DEDUP_HEAD_CHARS]
    return hashlib.sha256(head.encode("utf-8")).hexdigest()


# R00-01：文档近重复（规范化 word 5-gram shingle + MinHash 复用 G04-02 基建）。
# exact hash 抓不住"改个版本号的 README"；word 级 shingle 对文档类最自然。
STRUCTURED_NEAR_SHINGLE_WORDS = 5
STRUCTURED_NEAR_MIN_SHINGLES = 10


def structured_content_shingles(record: dict[str, Any], schema: dict[str, Any]) -> tuple[int, ...] | None:
    if not is_structured_content_record(record, schema):
        return None
    content = get_field(record, "content", schema)
    if not isinstance(content, str) or len(content) < STRUCTURED_DEDUP_MIN_CHARS:
        return None
    words = re.findall(r"[a-z0-9]+", content.lower())
    if len(words) < STRUCTURED_NEAR_MIN_SHINGLES + STRUCTURED_NEAR_SHINGLE_WORDS - 1:
        return None
    hashes = set()
    for index in range(len(words) - STRUCTURED_NEAR_SHINGLE_WORDS + 1):
        shingle = " ".join(words[index : index + STRUCTURED_NEAR_SHINGLE_WORDS])
        hashes.add(
            int.from_bytes(
                hashlib.blake2b(shingle.encode("utf-8"), digest_size=8).digest(), "big"
            )
        )
    if len(hashes) < STRUCTURED_NEAR_MIN_SHINGLES:
        return None
    return tuple(sorted(hashes))


def get_path_values(record: dict[str, Any]) -> list[str]:
    values: list[str] = []
    for field_name in PATH_FIELDS:
        value = record.get(field_name)
        if value:
            values.append(str(value))
    # 部分交付（如 9_dataset_2）把路径字段嵌在 file_meta 子对象里；
    # 不读它会令 .h/.f 等后缀消歧与全部路径规则对这类数据失效。
    file_meta = record.get("file_meta")
    if isinstance(file_meta, dict):
        for field_name in PATH_FIELDS:
            value = file_meta.get(field_name)
            if value:
                values.append(str(value))
    return values


def normalize_path_value(path: str) -> str:
    clean = path.replace("\\", "/").strip()
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", clean):
        parsed = urlsplit(clean)
        clean = unquote(parsed.path)
        if parsed.scheme.lower() == "s3":
            clean = clean.lstrip("/")
    return clean.strip("/")


def path_segments(path: str) -> list[str]:
    normalized = normalize_path_value(path).lower()
    return [segment for segment in normalized.split("/") if segment]


def basename_from_path(path: str) -> str:
    normalized = normalize_path_value(path)
    if not normalized:
        return ""
    return normalized.rstrip("/").rsplit("/", 1)[-1]


def first_dependency_build_cache_path(paths: list[str]) -> str | None:
    disposition, path = dependency_build_cache_path_decision(paths, "")
    return path if disposition == "fail" else None


def dependency_build_cache_path_decision(
    paths: Sequence[str], content: str
) -> tuple[str | None, str | None]:
    review_path: str | None = None
    for path in paths:
        segments = path_segments(path)
        if any(segment in STRONG_DEPENDENCY_CACHE_DIRS for segment in segments):
            return "fail", path
        ambiguous_indexes = [
            index for index, segment in enumerate(segments) if segment in AMBIGUOUS_BUILD_DIRS
        ]
        if not ambiguous_indexes:
            continue
        basename = basename_from_path(path)
        if is_nonproduction_code_path([path]) or BUILD_SOURCE_FILENAME_RE.fullmatch(basename):
            continue
        generated_path_evidence = any(
            segment in GENERATED_BUILD_PATH_SEGMENTS
            for index in ambiguous_indexes
            for segment in segments[index + 1 :]
        )
        if (
            generated_path_evidence
            or filename_has_generated_marker(basename)
            or generated_artifact_reason({}, [path], content) is not None
        ):
            return "fail", path
        review_path = review_path or path
    return ("review", review_path) if review_path else (None, None)


def first_archive_artifact(paths: list[str]) -> str | None:
    for path in paths:
        basename = basename_from_path(path).lower()
        if basename.endswith(ARCHIVE_SUFFIXES):
            return path
    return None


def first_generated_filename_marker(paths: list[str]) -> str | None:
    for path in paths:
        basename = basename_from_path(path)
        if filename_has_generated_marker(basename):
            return path
    return None


def filename_has_generated_marker(filename: str) -> bool:
    if not filename:
        return False
    lower = filename.lower()
    for suffix in ARCHIVE_SUFFIXES:
        if lower.endswith(suffix):
            lower = lower[: -len(suffix)]
            break
    else:
        lower = re.sub(r"\.[^.]+$", "", lower)
    tokens = [token for token in re.split(r"[^a-z0-9]+", lower) if token]
    return any(token in GENERATED_FILENAME_MARKERS for token in tokens)


def abap_comment_start(line: str) -> int | None:
    """Return the start of an ABAP comment, keeping string literals executable."""
    if line.startswith("*"):
        return 0

    delimiter: str | None = None
    index = 0
    while index < len(line):
        ch = line[index]
        if delimiter:
            if delimiter == "|" and ch == "\\":
                index += 2
                continue
            if ch == delimiter:
                if delimiter in {"'", "`"} and index + 1 < len(line) and line[index + 1] == delimiter:
                    index += 2
                    continue
                delimiter = None
        elif ch in {"'", "`", "|"}:
            delimiter = ch
        elif ch == '"':
            return index
        index += 1
    return None


def format_character_counts(
    content: str,
    language: Any,
    paths: Sequence[str],
) -> tuple[int, int]:
    """单遍扫描非 ASCII Cf 字符，返回 (unexpected, reviewable) 两个计数。

    unexpected = 非预期且不可复核（contextual_character_anomaly 依据）；
    reviewable = 非预期但落在文档边界/注释上下文（format_character_review 依据）。
    """
    unexpected = 0
    reviewable = 0
    for match in NON_ASCII_CHAR_RE.finditer(content):
        if unicode_category(match.group()) != "Cf":
            continue
        index = match.start()
        if is_expected_script_format_character(content, index, language, paths):
            continue
        if is_reviewable_format_character(content, index, language, paths):
            reviewable += 1
        else:
            unexpected += 1
    return unexpected, reviewable


def contextual_character_counts(
    content: str,
    language: Any,
    paths: Sequence[str] = (),
    format_counts: tuple[int, int] | None = None,
) -> tuple[int, int, int, int]:
    is_abap = isinstance(language, str) and language.strip().lower() == "abap"
    private_non_comment = 0
    private_in_comments = 0
    unassigned_count = 0
    private_positions: list[int] = []

    for match in NON_ASCII_CHAR_RE.finditer(content):
        category = unicode_category(match.group())
        if category == "Co":
            private_positions.append(match.start())
        elif category == "Cn":
            unassigned_count += 1

    if not is_abap:
        private_non_comment = len(private_positions)
    else:
        cached_line_start = -1
        cached_line_end = -1
        cached_comment_start: int | None = None
        for position in private_positions:
            if not (cached_line_start <= position < cached_line_end):
                cached_line_start = content.rfind("\n", 0, position) + 1
                newline = content.find("\n", position)
                cached_line_end = len(content) if newline < 0 else newline + 1
                cached_comment_start = abap_comment_start(content[cached_line_start:cached_line_end])
            relative_position = position - cached_line_start
            if cached_comment_start is not None and relative_position >= cached_comment_start:
                private_in_comments += 1
            else:
                private_non_comment += 1
    if format_counts is None:
        format_counts = format_character_counts(content, language, paths)
    unexpected_format_count = format_counts[0]
    return private_non_comment, private_in_comments, unassigned_count, unexpected_format_count


def contextual_format_character_review_reason(
    content: str,
    language: Any,
    paths: Sequence[str],
    format_counts: tuple[int, int] | None = None,
) -> str | None:
    if format_counts is None:
        format_counts = format_character_counts(content, language, paths)
    count = format_counts[1]
    return f"count={count}, context=document_boundary_or_comment" if count else None


def private_use_is_expected(content: str, paths: Sequence[str]) -> bool:
    normalized_paths = " ".join(normalize_path_value(path).lower() for path in paths)
    # 状态图标配置文件（waybar/polybar 等）里私用区/emoji 是正常 icon 用法
    if _STATUS_ICON_CONFIG_RE.search(content):
        return True
    # 2026-11-18 随机 2 万复核:文档类容器(md/html/txt)中 ≤5 个私用区字符
    # 通常是 UI emoji/icon 装饰(👟🔤🏆)。代码文件(.py/.cs 等)不适用——
    # ABAP 等语言的 SAP 符号需要按原有规则管。
    pua_count = sum(1 for c in content if 0xE000 <= ord(c) <= 0xF8FF)
    if 0 < pua_count <= 5 and is_document_format_record(None, paths):
        return True
    # 文档容器且总量可控(≤20)也是正常(icon 配置文档)
    if pua_count <= 20 and is_document_format_record(None, paths):
        return True
    if not any(token in normalized_paths for token in ICON_CONTEXT_TOKENS):
        return False
    lowered = content.lower()
    return any(token in lowered for token in ICON_CONTEXT_TOKENS)


def contextual_character_anomaly_reason(
    content: str,
    language: Any,
    cfg: dict[str, Any],
    paths: Sequence[str] = (),
    format_counts: tuple[int, int] | None = None,
) -> str | None:
    private_non_comment, private_in_comments, unassigned_count, unexpected_format_count = contextual_character_counts(
        content, language, paths, format_counts=format_counts
    )
    comment_limit = int(cfg.get("private_use_comment_max_count", 20))
    format_limit = int(cfg.get("contextual_format_char_max_count", 0))
    private_use_count = private_non_comment + private_in_comments
    expected_private_use = private_use_count > 0 and private_use_is_expected(content, paths)
    is_abap = isinstance(language, str) and language.strip().lower() == "abap"
    private_use_fails = not expected_private_use and (
        private_non_comment > 0
        or (is_abap and private_in_comments > comment_limit)
        or (not is_abap and private_in_comments > 0)
    )
    unassigned_fails = unassigned_count > 0 and (
        CURRENT_UNICODE_ASSIGNMENT_AVAILABLE
        or private_use_fails
    )
    format_fails = unexpected_format_count > format_limit
    anomaly_count = (
        (private_use_count if private_use_fails else 0)
        + (unassigned_count if unassigned_fails else 0)
        + (unexpected_format_count if format_fails else 0)
    )
    if not anomaly_count:
        return None

    details = [
        f"count={anomaly_count}",
        f"format={unexpected_format_count if format_fails else 0}",
        f"private_use_non_comment={private_non_comment}",
        f"private_use_comment={private_in_comments}",
        f"unassigned={unassigned_count if unassigned_fails else 0}",
    ]
    if unassigned_count and not unassigned_fails:
        details.append(f"unassigned_observed={unassigned_count}")
    if expected_private_use:
        details.append("private_use_context=icon_or_font")
    if private_in_comments > comment_limit:
        details.append(f"private_use_comment_limit={comment_limit}")
    return ", ".join(details)


def low_information_reason(content: str, cfg: dict[str, Any]) -> str | None:
    if len(content) < int(cfg.get("low_info_min_chars", 200)):
        return None
    reasons: list[str] = []
    encoded = content.encode("utf-8", errors="ignore")
    if encoded:
        compression_ratio = len(zlib.compress(encoded, level=1)) / max(len(encoded), 1)
        compression_threshold = float(cfg.get("low_info_compression_ratio", 0.08))
        if compression_ratio < compression_threshold:
            reasons.append(
                f"compression_ratio={compression_ratio:.4f}, "
                f"threshold<{compression_threshold:.4f}, bytes={len(encoded)}"
            )
    lines = [line.strip() for line in content.splitlines() if line.strip()]
    if len(lines) >= 20:
        unique_line_ratio = len(set(lines)) / len(lines)
        unique_line_threshold = float(cfg.get("low_info_unique_line_ratio", 0.08))
        if unique_line_ratio < unique_line_threshold:
            reasons.append(
                f"unique_line_ratio={unique_line_ratio:.4f}, "
                f"threshold<{unique_line_threshold:.4f}, "
                f"unique_lines={len(set(lines))}, non_empty_lines={len(lines)}"
            )
    return "; ".join(reasons) or None


def is_nonproduction_code_path(paths: Sequence[str]) -> bool:
    for path in paths:
        normalized = normalize_path_value(path).lower()
        if not normalized:
            continue
        parts = [part for part in normalized.split("/") if part]
        if any(part in NON_PRODUCTION_PATH_SEGMENTS for part in parts[:-1]):
            return True
        if parts and NON_PRODUCTION_FILENAME_RE.search(parts[-1]):
            return True
    return False


def strip_method_comments(body: str) -> str:
    without_blocks = re.sub(r"/\*.*?\*/", " ", body, flags=re.DOTALL)
    without_lines = re.sub(r"(?m)//.*$|^\s*#.*$", " ", without_blocks)
    return re.sub(r"\s+", " ", without_lines).strip()


def python_classes_with_local_subclasses(content: str) -> set[str]:
    bases: set[str] = set()
    for match in re.finditer(r"(?m)^\s*class\s+\w+\s*\((?P<bases>[^)]*)\)\s*:", content):
        for base in match.group("bases").split(","):
            name = re.sub(r"\[.*", "", base).strip().rsplit(".", 1)[-1]
            if name:
                bases.add(name)
    return bases


def iter_python_method_bodies(content: str) -> Iterator[tuple[str, str]]:
    lines = content.splitlines()
    class_stack: list[tuple[int, str]] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        stripped = line.lstrip()
        indent = len(line) - len(stripped)
        class_match = re.match(r"class\s+(\w+)", stripped)
        if class_match:
            class_stack = [item for item in class_stack if item[0] < indent]
            class_stack.append((indent, class_match.group(1)))
        if class_stack and indent > class_stack[-1][0] and re.match(r"(?:async\s+)?def\s+\w+\s*\(", stripped):
            body_lines: list[str] = []
            index += 1
            while index < len(lines):
                candidate = lines[index]
                candidate_stripped = candidate.lstrip()
                candidate_indent = len(candidate) - len(candidate_stripped)
                if candidate_stripped and candidate_indent <= indent:
                    break
                body_lines.append(candidate)
                index += 1
            yield class_stack[-1][1], "\n".join(body_lines)
            continue
        index += 1


def template_review_context(content_head: str, method_name: str) -> str | None:
    lowered_name = method_name.lower()
    if ABSTRACT_OR_INTERFACE_RE.search(content_head):
        return "abstract_or_interface_contract"
    if EXTENSION_POINT_CLASS_RE.search(content_head):
        return "extension_point_class"
    # override/接口实现方法中的 NotImplementedException 是合法契约实现，
    # 不是占位实现（20 万实测 ~40% 误报来源）
    if re.search(
        r"(?im)^\s*(?:public|protected|internal|virtual)?\s*override\s+"
        r"[\w<>\[\],.?]+\s+\w+\s*\(",
        content_head,
    ):
        return "override_implementation"
    if re.search(
        r"(?im)^\s*(?:public|protected|internal)\s+(?:override\s+)?[\w<>\[\],.?]+\s+\w+\s*\([^)]*\)\s*(?:\{|;)",
        content_head,
    ) and re.search(r"\b(?:implements\s+\w+|:\s*I[A-Z]\w+)", content_head):
        return "interface_implementation"
    if lowered_name in {"convertback", "writejson"} and re.search(
        r"\b(?:IValueConverter|JsonConverter|CanWrite\s*(?:=>|\{[^}]*return)\s*false)\b",
        content_head,
        re.IGNORECASE | re.DOTALL,
    ):
        return "one_way_converter"
    if re.fullmatch(
        r"(?:window(?:opened|closing|closed|iconified|deiconified|activated|deactivated)|"
        r"on(?:progresschanged|starttrackingtouch|stoptrackingtouch|cancel|complete)|"
        r"before|after)",
        lowered_name,
    ):
        return "optional_callback"
    return None


def template_code_decision(
    content: str, content_head: str, paths: Sequence[str] = ()
) -> tuple[str, str] | None:
    if is_nonproduction_code_path(paths):
        return None
    if not any(pattern.search(content_head) for pattern in TEMPLATE_CONTENT_PATTERNS):
        return None

    for match in BRACE_METHOD_RE.finditer(content[:50_000]):
        method_name = match.group("name")
        body = match.group("body")
        executable = strip_method_comments(body)
        reason = None
        if UNCONDITIONAL_NOT_IMPLEMENTED_RE.fullmatch(executable):
            reason = "unconditional_not_implemented"
        elif PLACEHOLDER_MARKER_RE.search(body):
            if not executable:
                reason = "empty_method_with_placeholder"
            elif PLACEHOLDER_RETURN_RE.fullmatch(executable):
                reason = "placeholder_return"
        if reason:
            review_context = template_review_context(content_head, method_name)
            if review_context:
                return "review", f"{reason}, context={review_context}, method={method_name}"
            return "fail", reason

    python_content = content[:50_000]
    local_python_bases = python_classes_with_local_subclasses(python_content)
    for class_name, body in iter_python_method_bodies(python_content):
        if class_name in local_python_bases:
            continue
        executable = strip_method_comments(body)
        extension_contract = bool(
            re.fullmatch(
                r"(?:Base|Abstract)\w*|\w*(?:Provider|Adapter|Backend|Plugin|Step)",
                class_name,
                re.IGNORECASE,
            )
        )
        if re.fullmatch(r"raise\s+NotImplementedError(?:\s*\([^\n]*\))?", executable, re.IGNORECASE):
            if ABSTRACT_OR_INTERFACE_RE.search(content_head) or extension_contract:
                return (
                    "review",
                    f"unconditional_not_implemented, context=abstract_python_contract, class={class_name}",
                )
            return "fail", "unconditional_not_implemented"
        if PLACEHOLDER_MARKER_RE.search(body) and re.fullmatch(
            r"(?:pass|return\s+(?:None|0|False|True|\"\"|''))", executable, re.IGNORECASE
        ):
            if ABSTRACT_OR_INTERFACE_RE.search(content_head) or extension_contract:
                return (
                    "review",
                    f"placeholder_return, context=abstract_python_contract, class={class_name}",
                )
            return "fail", "placeholder_return"
    return None


def template_code_reason(content: str, content_head: str, paths: Sequence[str] = ()) -> str | None:
    decision = template_code_decision(content, content_head, paths)
    if decision and decision[0] == "fail":
        return decision[1]
    return None


@dataclass(frozen=True)
class CodeFingerprint:
    language: str
    token_count: int
    normalized_hash: str
    shingles: tuple[int, ...]
    template_skeleton_hash: str | None = None


def record_suffixes(record: dict[str, Any]) -> set[str]:
    return {
        Path(normalize_path_value(path)).suffix.lower()
        for path in get_path_values(record)
        if normalize_path_value(path)
    }


def is_structured_content_record(record: dict[str, Any], schema: dict[str, Any]) -> bool:
    language = get_field(record, "language", schema)
    canonical = canonical_language(str(language or ""))
    basenames = {
        normalize_path_value(path).rsplit("/", 1)[-1].lower()
        for path in get_path_values(record)
        if normalize_path_value(path)
    }
    special_filename = any(
        name in STRUCTURED_CONTENT_FILENAMES or name == ".env" or name.startswith(".env.")
        for name in basenames
    )
    return (
        canonical in STRUCTURED_CONTENT_LANGUAGES
        or bool(record_suffixes(record) & STRUCTURED_CONTENT_SUFFIXES)
        or special_filename
    )


def fallback_code_token_views(content: str) -> tuple[list[str], list[str]]:
    raw_tokens = re.findall(
        r"[A-Za-z_][A-Za-z0-9_]*|\d+(?:\.\d+)?|(?:==|!=|<=|>=|=>|->|::|&&|\|\|)|[^\s]",
        content,
    )
    normalized: list[str] = []
    skeleton: list[str] = []
    for token in raw_tokens:
        lowered = token.lower()
        if re.fullmatch(r"\d+(?:\.\d+)?", token):
            # Literal values and callable/type names can change program behaviour.
            # Preserve them so a shared framework skeleton is not enough to make
            # two records a hard duplicate.
            normalized.append(f"NUM:{token}")
            skeleton.append("NUM")
        elif re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", token):
            normalized.append(lowered if lowered in CODE_KEYWORDS else f"NAME:{token}")
            skeleton.append(lowered if lowered in CODE_KEYWORDS else "ID")
        else:
            normalized.append(token)
            skeleton.append(token)
    return normalized, skeleton


def fallback_code_tokens(content: str) -> list[str]:
    return fallback_code_token_views(content)[0]


class PygmentsLexTimeout(TimeoutError):
    pass


@contextlib.contextmanager
def pygments_lex_timeout(seconds: float) -> Iterator[None]:
    if (
        seconds <= 0
        or not hasattr(signal, "SIGALRM")
        or threading.current_thread() is not threading.main_thread()
    ):
        yield
        return

    started = time.monotonic()
    previous_handler = signal.getsignal(signal.SIGALRM)
    previous_timer = signal.getitimer(signal.ITIMER_REAL)

    def raise_timeout(_signum: int, _frame: Any) -> None:
        raise PygmentsLexTimeout("Pygments tokenization timed out")

    signal.signal(signal.SIGALRM, raise_timeout)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous_handler)
        if previous_timer[0] > 0:
            elapsed = time.monotonic() - started
            signal.setitimer(
                signal.ITIMER_REAL,
                max(0.000001, previous_timer[0] - elapsed),
                previous_timer[1],
            )


def language_aware_code_token_views(
    content: str,
    language: str,
    paths: Sequence[str],
) -> tuple[list[str], list[str]]:
    try:
        from pygments import lex  # type: ignore[import-not-found]
        from pygments.lexers import get_lexer_by_name, get_lexer_for_filename  # type: ignore[import-not-found]
        from pygments.token import Comment, Keyword, Literal, Name, Text  # type: ignore[import-not-found]
        from pygments.util import ClassNotFound  # type: ignore[import-not-found]
    except ImportError:
        return fallback_code_token_views(content)

    lexer = None
    aliases = [language, language.replace(" ", "-"), language.replace(" ", "")]
    for alias in aliases:
        try:
            lexer = get_lexer_by_name(alias)
            break
        except ClassNotFound:
            continue
    if lexer is None:
        for path in paths:
            basename = normalize_path_value(path).rsplit("/", 1)[-1]
            if not basename:
                continue
            try:
                lexer = get_lexer_for_filename(basename, content[:4096])
                break
            except ClassNotFound:
                continue
    if lexer is None:
        return fallback_code_token_views(content)

    normalized: list[str] = []
    skeleton: list[str] = []
    try:
        with pygments_lex_timeout(PYGMENTS_LEX_TIMEOUT_SECONDS):
            for token_type, value in lex(content, lexer):
                if token_type in Comment or (token_type in Text and not value.strip()):
                    continue
                if token_type in Name.Variable or token_type in Name.Class:
                    normalized.append("ID")
                elif token_type in Literal.String:
                    normalized.append(f"STR:{value}")
                elif token_type in Literal.Number:
                    normalized.append(f"NUM:{value}")
                elif token_type in Name:
                    normalized.append(f"NAME:{value}")
                elif token_type in Keyword:
                    normalized.extend(part.lower() for part in value.split() if part)
                else:
                    normalized.extend(part for part in value.split() if part)
                if token_type in Name:
                    skeleton.append("ID")
                elif token_type in Literal.String:
                    skeleton.append("STR")
                elif token_type in Literal.Number:
                    skeleton.append("NUM")
                elif token_type in Keyword:
                    skeleton.extend(part.lower() for part in value.split() if part)
                else:
                    skeleton.extend(part for part in value.split() if part)
    except PygmentsLexTimeout:
        return fallback_code_token_views(content)
    return normalized, skeleton


def language_aware_code_tokens(content: str, language: str, paths: Sequence[str]) -> list[str]:
    return language_aware_code_token_views(content, language, paths)[0]


def code_fingerprint(
    record: dict[str, Any],
    schema: dict[str, Any],
    *,
    comprehensive: bool = False,
) -> CodeFingerprint | None:
    content = get_field(record, "content", schema)
    if not isinstance(content, str):
        return None
    # G04-02 is a code-token duplicate control. Structured data and documents
    # need content-type-specific semantics and must not use code normalization.
    if is_structured_content_record(record, schema):
        return None
    if not comprehensive and len(content) < 200:
        return None
    language = canonical_language(str(get_field(record, "language", schema) or ""))
    tokens, skeleton_tokens = language_aware_code_token_views(
        content,
        language,
        get_path_values(record),
    )
    minimum_tokens = TOKEN_SHINGLE_SIZE if comprehensive else MIN_FINGERPRINT_TOKENS
    if len(tokens) < minimum_tokens:
        return None
    normalized = "\x1f".join(tokens)
    normalized_hash = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    template_skeleton_hash = hashlib.sha256(
        "\x1f".join(skeleton_tokens).encode("utf-8")
    ).hexdigest()
    shingle_hashes = {
        int.from_bytes(
            hashlib.blake2b("\x1f".join(tokens[index : index + TOKEN_SHINGLE_SIZE]).encode("utf-8"), digest_size=8).digest(),
            "big",
        )
        for index in range(len(tokens) - TOKEN_SHINGLE_SIZE + 1)
    }
    minimum_shingles = 1 if comprehensive else MIN_FINGERPRINT_SHINGLES
    if len(shingle_hashes) < minimum_shingles:
        return None
    return CodeFingerprint(
        language,
        len(tokens),
        normalized_hash,
        tuple(sorted(shingle_hashes)),
        template_skeleton_hash,
    )


def normalized_content_hash(record: dict[str, Any], schema: dict[str, Any]) -> str | None:
    fingerprint = code_fingerprint(record, schema)
    return fingerprint.normalized_hash if fingerprint else None


def normalize_code_skeleton(content: str) -> str:
    return " ".join(fallback_code_tokens(content)).lower()


def exceeds_threshold(count: int, total: int, max_count: int, max_ratio: float) -> bool:
    if count <= 0:
        return False
    ratio = count / max(total, 1)
    return count > int(max_count) or ratio > float(max_ratio)


def check_min_free_space(path: Path, min_free_gb: float) -> dict[str, Any]:
    target = path if path.exists() and path.is_dir() else path.parent
    target.mkdir(parents=True, exist_ok=True)
    usage = shutil.disk_usage(target)
    free_gb = usage.free / (1024**3)
    result = {
        "path": str(target),
        "free_gb": round(free_gb, 3),
        "min_free_gb": min_free_gb,
        "ok": free_gb >= min_free_gb,
    }
    if min_free_gb > 0 and free_gb < min_free_gb:
        raise RuntimeError(f"free space too low for {target}: {free_gb:.3f} GiB < required {min_free_gb:.3f} GiB")
    return result


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    with tmp_path.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, sort_keys=True)
        fh.write("\n")
    os.replace(tmp_path, path)


def _run_manifest_config(args: argparse.Namespace, schema: dict[str, Any]) -> dict[str, Any]:
    from pathlib import Path as _P
    fingerprints = []
    for item in args.inputs:
        s = str(item)
        if s.startswith("s3://"):
            fingerprints.append({"path": s, "size": None})
        else:
            local = _P(s)
            fingerprints.append({"path": s, "size": local.stat().st_size if local.exists() else None})
    return {
        "inputs": [str(item) for item in args.inputs],
        "input_fingerprints": fingerprints,
        "schema_sha256": hashlib.sha256(
            json.dumps(schema, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest(),
        "duplicate_mode": str(args.duplicate_mode),
        "normalized_duplicate": bool(args.normalized_duplicate),
        "near_duplicate_threshold": float(args.near_duplicate_threshold),
    }


def prepare_guarded_run(
    args: argparse.Namespace,
    schema: dict[str, Any],
    dupe_db: Path | None,
) -> bool:
    manifest_value = getattr(args, "run_manifest", None)
    if not manifest_value:
        return False
    manifest_path = Path(manifest_value)
    resume = bool(getattr(args, "resume", False))
    config = _run_manifest_config(args, schema)
    if resume:
        if "-" in args.inputs:
            raise RuntimeError("stdin input cannot be resumed safely")
        if args.duplicate_mode == "memory":
            raise RuntimeError("memory duplicate mode cannot be resumed safely")
        if not manifest_path.exists():
            raise RuntimeError(f"run manifest does not exist for resume: {manifest_path}")
        with manifest_path.open("r", encoding="utf-8") as fh:
            existing = json.load(fh)
        if not isinstance(existing, dict) or existing.get("config") != config:
            raise RuntimeError("resume configuration does not match the run manifest")
        return True

    artifact_values = [
        getattr(args, "report_json", None),
        getattr(args, "issues_jsonl", None),
        getattr(args, "checkpoint_json", None),
        manifest_value,
        str(dupe_db) if dupe_db else None,
    ]
    existing_paths = [Path(value) for value in artifact_values if value and Path(value).exists()]
    if existing_paths:
        raise RuntimeError(
            "run artifacts already exist; use --resume only for the same interrupted run: "
            + ", ".join(str(path) for path in existing_paths)
        )
    _atomic_write_json(
        manifest_path,
        {
            "version": 1,
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "config": config,
        },
    )
    return False


class Checkpoint:
    def __init__(self, path: str | None) -> None:
        self.path = Path(path) if path else None
        self.data: dict[str, Any] = {
            "version": 1,
            "completed_objects": {},
        }
        self.observed_identities: dict[str, dict[str, Any] | None] = {}
        if self.path and self.path.exists():
            with self.path.open("r", encoding="utf-8") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, dict):
                self.data.update(loaded)
            self.data.setdefault("completed_objects", {})

    def observe_identity(self, object_uri: str, identity: dict[str, Any] | None) -> None:
        self.observed_identities[object_uri] = identity

    def is_completed(self, object_uri: str, identity: dict[str, Any] | None = None) -> bool:
        item = self.data.get("completed_objects", {}).get(object_uri)
        if item is None:
            return False
        saved = item.get("input_identity") if isinstance(item, dict) else None
        if saved is None or identity is None or saved != identity:
            raise RuntimeError(f"completed input changed or lacks identity; cannot resume safely: {object_uri}")
        return True

    def mark_completed(
        self,
        object_uri: str,
        object_stat: ObjectStats | None,
        *,
        issues_committed_bytes: int | None = None,
    ) -> None:
        if not self.path:
            return
        completed = self.data.setdefault("completed_objects", {})
        completed[object_uri] = {
            "completed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "stats": object_stat.as_report() if object_stat else {},
            "input_identity": self.observed_identities.get(object_uri),
        }
        if issues_committed_bytes is not None:
            self.data["issues_committed_bytes"] = int(issues_committed_bytes)
        self._write()

    def _write(self) -> None:
        assert self.path is not None
        _atomic_write_json(self.path, self.data)


def validate_paths(args: argparse.Namespace) -> dict[str, Any]:
    global _TOOL_CALL_COUNTS
    _TOOL_CALL_COUNTS = {}
    schema = load_schema(args.schema)
    clamav_scanner = None
    clamav_status: dict[str, str] = {"status": "disabled"}
    if getattr(args, "clamav", False):
        from clamav_scan import ClamAVBatchScanner

        clamav_scanner = ClamAVBatchScanner(
            getattr(args, "clamav_executable", "clamscan"),
            timeout=getattr(args, "clamav_timeout", 600),
        )
        clamav_status = clamav_scanner.capability()
    args._clamav_scanner = clamav_scanner
    gitleaks_scanner = None
    gitleaks_status: dict[str, str] = {"status": "disabled"}
    if getattr(args, "gitleaks", False):
        from gitleaks_scan import GitleaksBatchScanner

        gitleaks_scanner = GitleaksBatchScanner(
            getattr(args, "gitleaks_executable", "gitleaks"),
            timeout=getattr(args, "gitleaks_timeout", 300),
        )
        gitleaks_status = gitleaks_scanner.capability()
    args._gitleaks_scanner = gitleaks_scanner
    yara_cfg = schema.get("pii_secret", DEFAULT_SCHEMA["pii_secret"])
    yara_status: dict[str, str] = {"status": "disabled"}
    if yara_cfg.get("pii_secret_enabled", True) and yara_cfg.get("malware_enabled", True) and yara_cfg.get("yara_enabled", True):
        from . import malware_rules
        malware_rules.require_yara_rules()
        yara_status = {
            "status": "available",
            "rules_sha256": hashlib.sha256(Path(malware_rules.yara_rules_path()).read_bytes()).hexdigest(),
        }
    if getattr(args, "stage_mode", False):
        schema["_stage_mode"] = True
    ensure_truncation_parser_available(schema.get("content", DEFAULT_SCHEMA["content"]))
    stats = Stats()
    dupe_db = Path(args.dupe_db) if args.dupe_db else None
    if args.duplicate_mode == "sqlite" and dupe_db is None:
        report_base = Path(args.report_json).with_suffix("") if args.report_json else Path("record_validation_report")
        dupe_db = report_base.with_suffix(".dupes.sqlite")
    guarded_resume = prepare_guarded_run(args, schema, dupe_db)
    checkpoint = Checkpoint(args.checkpoint_json)
    s3_options = load_s3_options(args.s3_config, args.s3_profile, args.s3_endpoint_url, args.s3_region)
    start = time.time()
    current_object_uri: str | None = None
    current_object_start = start
    disk_check = None
    if dupe_db is not None:
        disk_check = check_min_free_space(dupe_db, args.min_free_gb)
    tracker = DuplicateTracker(args.duplicate_mode, dupe_db, args.commit_interval, args.duplicate_first_ref_limit)
    normalized_tracker = DuplicateTracker(
        args.duplicate_mode if args.normalized_duplicate else "none",
        dupe_db,
        args.commit_interval,
        args.duplicate_first_ref_limit,
        table_name="normalized_hashes",
        connection=tracker.conn if args.duplicate_mode == "sqlite" else None,
        always_return_first_ref=True,
    )
    template_skeleton_tracker = DuplicateTracker(
        args.duplicate_mode if args.normalized_duplicate else "none",
        dupe_db,
        args.commit_interval,
        args.duplicate_first_ref_limit,
        table_name="template_skeleton_hashes",
        connection=tracker.conn if args.duplicate_mode == "sqlite" else None,
        always_return_first_ref=True,
    )
    structured_tracker = DuplicateTracker(
        args.duplicate_mode if args.normalized_duplicate else "none",
        dupe_db,
        args.commit_interval,
        args.duplicate_first_ref_limit,
        table_name="structured_content_hashes",
        connection=tracker.conn if args.duplicate_mode == "sqlite" else None,
        always_return_first_ref=True,
    )
    near_tracker = NearDuplicateTracker(
        args.duplicate_mode if args.normalized_duplicate else "none",
        tracker.conn if args.duplicate_mode == "sqlite" else None,
        args.near_duplicate_threshold,
    )
    details_fh = None
    global _SYNTAX_CROSS_CHECKER, _SYNTAX_REAL_ARBITER
    # 2026-11-19 起默认全接仲裁工具，零参数：
    # - 真解析器（swiftc/clang/...）自动探测，本机有二进制即启用；
    # - pack2 交叉裁判自动发现（候选顺序：--syntax-pack2-python 显式覆盖 →
    #   ~/.dingo/arbiter/bin/python → 本仓库旁 .arbiter-venv），
    #   任一候选 probe 失败继续尝试下一个；
    #   全部不可用时语法判定退回单面，不阻断任务。
    arbiter = RealParserArbiter()
    _SYNTAX_REAL_ARBITER = arbiter if any(arbiter.supports(p) for p in ("swift", "c", "cpp")) else None
    pack2_candidates = [
        getattr(args, "syntax_pack2_python", None),
        os.path.expanduser("~/.dingo/arbiter/bin/python"),
        str(Path(__file__).resolve().parents[1] / ".arbiter-venv" / "bin" / "python"),
    ]
    for candidate in pack2_candidates:
        if not candidate or not os.path.isfile(candidate):
            continue
        try:
            _SYNTAX_CROSS_CHECKER = SyntaxCrossChecker(candidate)
            break
        except Exception as exc:
            print(f"pack2 arbiter 候选不可用 {candidate}: {exc}", file=sys.stderr)
    if args.issues_jsonl:
        issues_path = Path(args.issues_jsonl)
        issues_path.parent.mkdir(parents=True, exist_ok=True)
        if guarded_resume:
            committed_bytes = int(checkpoint.data.get("issues_committed_bytes", 0))
            if issues_path.exists():
                with issues_path.open("r+b") as binary_fh:
                    binary_fh.truncate(committed_bytes)
            elif committed_bytes:
                raise RuntimeError(
                    "checkpoint references committed issues bytes but issues-jsonl is missing"
                )
            details_fh = issues_path.open("a", encoding="utf-8")
        else:
            details_fh = issues_path.open("w", encoding="utf-8")
    pending_records: list[PendingRecord] = []
    completed_successfully = False
    try:
        for input_line in iter_input_lines(args.inputs, checkpoint, s3_options):
            if current_object_uri is None:
                current_object_uri = input_line.object_uri
                current_object_start = time.time()
            elif input_line.object_uri != current_object_uri:
                flush_pending_records(
                    pending_records,
                    tracker,
                    normalized_tracker,
                    template_skeleton_tracker,
                    structured_tracker,
                    near_tracker,
                    stats,
                    details_fh,
                    args,
                )
                finalize_object(
                    stats,
                    current_object_uri,
                    current_object_start,
                    checkpoint,
                    tracker,
                    normalized_tracker,
                    template_skeleton_tracker,
                    structured_tracker,
                    details_fh,
                )
                current_object_uri = input_line.object_uri
                current_object_start = time.time()

            stats.records += 1
            input_issues = (
                [Issue("invalid_utf8", detail="JSONL line contains invalid UTF-8 bytes")]
                if input_line.invalid_utf8
                else []
            )
            try:
                record = json.loads(input_line.line)
            except json.JSONDecodeError as exc:
                stats.invalid_json_lines += 1
                if clamav_scanner is not None:
                    _TOOL_CALL_COUNTS.setdefault("clamav", collections.Counter())["skipped"] += 1
                if gitleaks_scanner is not None:
                    _TOOL_CALL_COUNTS.setdefault("gitleaks", collections.Counter())["skipped"] += 1
                issues = input_issues + [Issue("invalid_json", detail=str(exc))]
                stats.add_record_result(input_line.ref, input_line.object_uri, issues, args.example_limit)
                write_detail(details_fh, input_line.ref, None, issues)
                continue

            issues = input_issues + validate_schema(record, schema)
            if isinstance(record, dict):
                issues.extend(validate_clean_result_schema(record, schema))
            sha_hex = None
            fingerprint = None
            if isinstance(record, dict):
                issues.extend(validate_sha256(record, schema))
                issues.extend(validate_content(record, schema.get("content", DEFAULT_SCHEMA["content"]), schema))
                issues.extend(validate_quality(record, schema.get("quality", DEFAULT_SCHEMA["quality"]), schema))
                issues.extend(validate_pii_secret(record, schema.get("pii_secret", DEFAULT_SCHEMA["pii_secret"]), schema))
                issues.extend(validate_license(record, schema.get("license", DEFAULT_SCHEMA["license"]), schema))
                issues.extend(validate_language_label(record, schema.get("language_label", DEFAULT_SCHEMA["language_label"]), schema))
                issues.extend(validate_illegal_content(record, schema.get("vice", DEFAULT_SCHEMA["vice"]), schema))
                issues.extend(validate_metadata(record, schema))
                issues.extend(validate_language_postfix_consistency(record, schema))
                issues.extend(validate_document_quality(record, schema))
                issues.extend(validate_fence_duplicate_label(record, schema))
                sha_hex = actual_content_sha256(record, schema)
                if args.normalized_duplicate:
                    # comprehensive 与 Spark 同口径：覆盖短代码（<200 字符），
                    # 最低 Token/shingle 门槛降为 5/1。
                    fingerprint = code_fingerprint(record, schema, comprehensive=True)
            clamav_content = None
            if (clamav_scanner is not None or gitleaks_scanner is not None) and isinstance(record, dict):
                raw_content = get_field(record, "content", schema)
                if isinstance(raw_content, str) and raw_content:
                    try:
                        clamav_content = raw_content.encode("utf-8")
                    except UnicodeEncodeError:
                        pass  # invalid Unicode is already a separate data issue
            structured_hash = (
                structured_content_hash(record, schema)
                if isinstance(record, dict) and args.normalized_duplicate
                else None
            )
            structured_shingles = (
                structured_content_shingles(record, schema)
                if isinstance(record, dict) and args.normalized_duplicate
                else ()
            )
            # 近重跳过 exact 命中的判断在批处理阶段（structured_exact_indexes）；
            # 这里不能再用 structured_hash is None 做门槛——它只在"非结构化/<100
            # 字符"时为 None，而这两类记录的 shingles 同样为空，条件恒空转导致
            # structured_content_near_duplicate 从不触发（2026-11-18 修复）。
            if isinstance(record, dict):
                # write_detail 只读 track_id/sha256；批内驻留完整 content 会把
                # duplicate_batch_size 条记录的正文同时钉在内存里。
                # 但在丢弃 content 前先预计算脱敏片段，供渲染器直接消费。
                issue_excerpts = build_issue_excerpts(record, issues, schema)
                detail_record = {
                    "track_id": record.get("track_id"),
                    "sha256": record.get("sha256"),
                    "language": record.get("language"),
                    "file_name": (record.get("file_meta") or {}).get("file_name")
                    or basename_from_path(
                        str(get_path_values(record)[0]) if get_path_values(record) else ""
                    ),
                    "excerpts": issue_excerpts,
                }
            else:
                detail_record = None
            pending_records.append(
                PendingRecord(
                    ref=input_line.ref,
                    object_uri=input_line.object_uri,
                    record=detail_record,
                    issues=issues,
                    sha_hex=sha_hex,
                    normalized_hash=fingerprint.normalized_hash if fingerprint else None,
                    structured_hash=structured_hash,
                    structured_shingles=structured_shingles,
                    template_skeleton_hash=(
                        fingerprint.template_skeleton_hash if fingerprint else None
                    ),
                    near_language=fingerprint.language if fingerprint else None,
                    near_token_count=fingerprint.token_count if fingerprint else 0,
                    near_shingles=fingerprint.shingles if fingerprint else (),
                    duplicate_candidate=sha_hex is not None,
                    normalized_duplicate_candidate=fingerprint is not None,
                    clamav_content=clamav_content,
                    gitleaks_content=clamav_content,
                )
            )
            batch_limit = min(
                args.duplicate_batch_size,
                getattr(args, "clamav_batch_size", 256) if clamav_scanner else args.duplicate_batch_size,
                getattr(args, "gitleaks_batch_size", 256) if gitleaks_scanner else args.duplicate_batch_size,
            )
            if len(pending_records) >= batch_limit:
                flush_pending_records(
                    pending_records,
                    tracker,
                    normalized_tracker,
                    template_skeleton_tracker,
                    structured_tracker,
                    near_tracker,
                    stats,
                    details_fh,
                    args,
                )
            if args.progress_every and stats.records % args.progress_every == 0:
                elapsed = max(time.time() - start, 0.001)
                print(f"processed={stats.records} rate={stats.records / elapsed:.1f}/s failed={stats.failed_records}", file=sys.stderr)
        flush_pending_records(
            pending_records,
            tracker,
            normalized_tracker,
            template_skeleton_tracker,
            structured_tracker,
            near_tracker,
            stats,
            details_fh,
            args,
        )
        if current_object_uri is not None:
            finalize_object(
                stats,
                current_object_uri,
                current_object_start,
                checkpoint,
                tracker,
                normalized_tracker,
                template_skeleton_tracker,
                structured_tracker,
                details_fh,
            )
        completed_successfully = True
    finally:
        if completed_successfully:
            flush_pending_records(
                pending_records,
                tracker,
                normalized_tracker,
                template_skeleton_tracker,
                structured_tracker,
                near_tracker,
                stats,
                details_fh,
                args,
            )
            tracker.close()
            normalized_tracker.close()
            template_skeleton_tracker.close()
            structured_tracker.close()
        else:
            pending_records.clear()
            tracker.rollback()
            normalized_tracker.rollback()
            template_skeleton_tracker.rollback()
            structured_tracker.rollback()
            tracker.close(commit=False)
            normalized_tracker.close(commit=False)
            template_skeleton_tracker.close(commit=False)
            structured_tracker.close(commit=False)
        if details_fh is not None:
            details_fh.close()
        if _SYNTAX_CROSS_CHECKER is not None:
            _SYNTAX_CROSS_CHECKER.close()
            _SYNTAX_CROSS_CHECKER = None
        _SYNTAX_REAL_ARBITER = None

    checkpoint_merged_objects = merge_checkpoint_object_stats(stats, checkpoint)
    elapsed = time.time() - start
    not_applicable_controls = set()
    if args.duplicate_mode == "none" or stats.duplicate_candidate_records == 0:
        not_applicable_controls.add("G04-01")
    if (
        args.duplicate_mode == "none"
        or not args.normalized_duplicate
        or stats.normalized_duplicate_candidate_records == 0
    ):
        not_applicable_controls.add("G04-02")
    controls = build_control_statuses(stats, not_applicable_controls)
    summary_status = build_summary_status(stats, controls)
    result = {
        "summary": {
            "status": "FAIL" if stats.records == 0 and not args.allow_empty_input else summary_status,
            "records": stats.records,
            "failed_records": stats.failed_records,
            "pass_records": stats.records - stats.failed_records,
            "failed_rate": rate(stats.failed_records, stats.records),
            "pass_rate": rate(stats.records - stats.failed_records, stats.records),
            "invalid_json_lines": stats.invalid_json_lines,
            "review_records": stats.review_records,
            "syntax_not_evaluated_records": stats.coverage_records,
            "empty_input": stats.records == 0,
            "elapsed_seconds": round(elapsed, 3),
            "records_per_second": round(stats.records / elapsed, 2) if elapsed > 0 else stats.records,
        },
        "issue_counts": dict(stats.issue_counts),
        "issue_record_counts": dict(stats.issue_record_counts),
        "review_issue_counts": dict(stats.review_issue_counts),
        "review_issue_record_counts": dict(stats.review_issue_record_counts),
        "review_records": stats.review_records,
        "coverage_issue_counts": dict(stats.coverage_issue_counts),
        "coverage_issue_record_counts": dict(stats.coverage_issue_record_counts),
        "issue_stats": build_issue_stats(stats),
        "group_counts": dict(stats.group_counts),
        "group_record_counts": dict(stats.group_record_counts),
        "controls": controls,
        "examples": stats.examples,
        "object_stats": {object_uri: object_stat.as_report() for object_uri, object_stat in stats.object_stats.items()},
        "checkpoint": {
            "path": str(checkpoint.path) if checkpoint.path else None,
            "completed_objects": len(checkpoint.data.get("completed_objects", {})),
            "merged_completed_objects": checkpoint_merged_objects,
        },
        "resource_checks": {
            "duplicate_db_disk": disk_check,
            "yara": yara_status,
            "clamav": clamav_status,
            "gitleaks": gitleaks_status,
            "syntax_environment": syntax_environment_signature(),
        },
        "tool_call_counts": {name: dict(counts) for name, counts in _TOOL_CALL_COUNTS.items()},
        "duplicate_stats": {
            "mode": args.duplicate_mode,
            "db_path": str(dupe_db) if dupe_db else None,
            "pygments_version": _pygments_version(),
            "exact_hash_source": "actual_content_sha256",
            "unique_sha256": tracker.unique_count,
            "duplicate_sha256": tracker.duplicate_count,
            "candidate_sha256_records": stats.duplicate_candidate_records,
            "batch_size": args.duplicate_batch_size,
            "commit_interval": args.commit_interval,
            "normalized_duplicate_enabled": args.normalized_duplicate and args.duplicate_mode != "none",
            "unique_normalized_hash": normalized_tracker.unique_count,
            "duplicate_normalized_hash": normalized_tracker.duplicate_count,
            "unique_template_skeleton_hash": template_skeleton_tracker.unique_count,
            "template_skeleton_scope": "diagnostic_only_no_issue_no_review",
            "template_skeleton_match_records": template_skeleton_tracker.duplicate_count,
            "template_skeleton_group_count": len(stats.template_duplicate_groups),
            "structured_duplicate_records": structured_tracker.duplicate_count,
            "structured_duplicate_group_count": len(stats.structured_duplicate_groups),
            "structured_duplicate_groups": sorted(
                stats.structured_duplicate_groups.values(),
                key=lambda item: (-int(item["group_size"]), item["group_id"]),
            )[:20],
            "near_duplicate_records": near_tracker.duplicate_count,
            "near_duplicate_threshold": args.near_duplicate_threshold,
            "near_duplicate_component_mode": "streaming_direct_representatives",
            "near_duplicate_grouping_invariant": (
                "every_rejected_record_directly_matches_retained_representative"
            ),
            "candidate_normalized_records": stats.normalized_duplicate_candidate_records,
            "normalized_group_count": len(stats.normalized_groups),
            "near_duplicate_group_count": near_tracker.report_group_count(),
            "normalized_groups": sorted(
                stats.normalized_groups.values(),
                key=lambda item: (-int(item["group_size"]), item["group_id"]),
            )[:20],
            "template_duplicate_groups": sorted(
                stats.template_duplicate_groups.values(),
                key=lambda item: (-int(item["group_size"]), item["group_id"]),
            )[:20],
            "near_duplicate_groups": near_tracker.report_groups(),
        },
        "schema": {
            "path": args.schema,
            "required_fields": schema.get("required_fields", []),
        },
        "s3": {
            "endpoint_url_configured": bool(s3_options.endpoint_url),
            "region": s3_options.region,
            "profile": args.s3_profile,
        },
    }
    _TOOL_CALL_COUNTS = None
    return result


def finalize_object(
    stats: Stats,
    object_uri: str,
    object_start: float,
    checkpoint: Checkpoint,
    tracker: DuplicateTracker,
    normalized_tracker: DuplicateTracker,
    template_skeleton_tracker: DuplicateTracker,
    structured_tracker: DuplicateTracker,
    details_fh: Any,
) -> None:
    object_stat = stats.object_stats.setdefault(object_uri, ObjectStats())
    object_stat.elapsed_seconds += max(time.time() - object_start, 0.0)
    object_stat.status = "FAIL" if object_stat.failed_records else "PASS"
    tracker.commit()
    normalized_tracker.commit()
    template_skeleton_tracker.commit()
    structured_tracker.commit()
    issues_committed_bytes = None
    if details_fh is not None:
        details_fh.flush()
        issues_committed_bytes = details_fh.tell()
    checkpoint.mark_completed(
        object_uri,
        object_stat,
        issues_committed_bytes=issues_committed_bytes,
    )


def merge_checkpoint_object_stats(stats: Stats, checkpoint: Checkpoint) -> int:
    merged = 0
    for object_uri, item in checkpoint.data.get("completed_objects", {}).items():
        if object_uri in stats.object_stats:
            continue
        raw = item.get("stats") if isinstance(item, dict) else None
        if not isinstance(raw, dict):
            continue
        object_stat = object_stat_from_report(raw)
        stats.object_stats[object_uri] = object_stat
        stats.records += object_stat.records
        stats.failed_records += object_stat.failed_records
        stats.invalid_json_lines += object_stat.invalid_json_lines
        stats.duplicate_candidate_records += object_stat.duplicate_candidate_records
        stats.normalized_duplicate_candidate_records += object_stat.normalized_duplicate_candidate_records
        stats.issue_counts.update(object_stat.issue_counts)
        stats.issue_record_counts.update(object_stat.issue_record_counts)
        stats.review_issue_counts.update(object_stat.review_issue_counts)
        stats.review_issue_record_counts.update(object_stat.review_issue_record_counts)
        stats.review_records += object_stat.review_records
        stats.coverage_issue_counts.update(object_stat.coverage_issue_counts)
        stats.coverage_issue_record_counts.update(object_stat.coverage_issue_record_counts)
        stats.coverage_records += object_stat.coverage_records
        stats.group_counts.update(object_stat.group_counts)
        stats.group_record_counts.update(object_stat.group_record_counts)
        stats.review_group_record_counts.update(object_stat.review_group_record_counts)
        stats.affected_group_record_counts.update(object_stat.affected_group_record_counts)
        merged += 1
    return merged


def object_stat_from_report(raw: dict[str, Any]) -> ObjectStats:
    object_stat = ObjectStats(
        records=int(raw.get("records", 0)),
        failed_records=int(raw.get("failed_records", 0)),
        pass_records=int(raw.get("pass_records", 0)),
        invalid_json_lines=int(raw.get("invalid_json_lines", 0)),
        duplicate_candidate_records=int(raw.get("duplicate_candidate_records", raw.get("records", 0))),
        normalized_duplicate_candidate_records=int(raw.get("normalized_duplicate_candidate_records", 0)),
        review_records=int(raw.get("review_records", 0)),
        coverage_records=int(raw.get("coverage_records", 0)),
        elapsed_seconds=float(raw.get("elapsed_seconds", 0.0)),
        status=str(raw.get("status", "PASS")),
    )
    object_stat.issue_counts.update({str(k): int(v) for k, v in raw.get("issue_counts", {}).items()})
    object_stat.issue_record_counts.update({str(k): int(v) for k, v in raw.get("issue_record_counts", {}).items()})
    object_stat.review_issue_counts.update(
        {str(k): int(v) for k, v in raw.get("review_issue_counts", {}).items()}
    )
    object_stat.review_issue_record_counts.update(
        {str(k): int(v) for k, v in raw.get("review_issue_record_counts", {}).items()}
    )
    object_stat.coverage_issue_counts.update(
        {str(k): int(v) for k, v in raw.get("coverage_issue_counts", {}).items()}
    )
    object_stat.coverage_issue_record_counts.update(
        {str(k): int(v) for k, v in raw.get("coverage_issue_record_counts", {}).items()}
    )
    object_stat.group_counts.update({str(k): int(v) for k, v in raw.get("group_counts", {}).items()})
    object_stat.group_record_counts.update({str(k): int(v) for k, v in raw.get("group_record_counts", {}).items()})
    object_stat.review_group_record_counts.update({str(k): int(v) for k, v in raw.get("review_group_record_counts", {}).items()})
    object_stat.affected_group_record_counts.update({str(k): int(v) for k, v in raw.get("affected_group_record_counts", {}).items()})
    return object_stat


def flush_pending_records(
    pending_records: list[PendingRecord],
    tracker: DuplicateTracker,
    normalized_tracker: DuplicateTracker,
    template_skeleton_tracker: DuplicateTracker,
    structured_tracker: DuplicateTracker,
    near_tracker: NearDuplicateTracker,
    stats: Stats,
    details_fh: Any,
    args: argparse.Namespace,
) -> None:
    if not pending_records:
        return
    clamav_scanner = getattr(args, "_clamav_scanner", None)
    if clamav_scanner is not None:
        results = clamav_scanner.scan_many(
            [item.clamav_content for item in pending_records],
            [item.record.get("file_name") if item.record else None for item in pending_records],
        )
        counts = _TOOL_CALL_COUNTS.setdefault("clamav", collections.Counter()) if _TOOL_CALL_COUNTS is not None else None
        for item, result in zip(pending_records, results):
            if counts is not None:
                counts[{"clean": "succeeded", "hit": "succeeded", "error": "failed", "skipped": "skipped"}[result.status]] += 1
                if result.status == "hit":
                    counts["hits"] += 1
            if result.status == "hit":
                signal = f"clamav={result.signature}"
                existing = next((issue for issue in item.issues if issue.code == "malware_candidate"), None)
                if existing is None:
                    item.issues.append(Issue("malware_candidate", "content", signal))
                else:
                    existing.detail = f"{signal}; {existing.detail or ''}".rstrip("; ")
            elif result.status == "error":
                item.issues.append(Issue("clamav_scan_error", "content", result.reason))
            item.clamav_content = None
    gitleaks_scanner = getattr(args, "_gitleaks_scanner", None)
    if gitleaks_scanner is not None:
        results = gitleaks_scanner.scan_many(
            [item.gitleaks_content for item in pending_records],
            [item.record.get("file_name") if item.record else None for item in pending_records],
        )
        counts = _TOOL_CALL_COUNTS.setdefault("gitleaks", collections.Counter()) if _TOOL_CALL_COUNTS is not None else None
        for item, result in zip(pending_records, results):
            if counts is not None:
                counts[{"clean": "succeeded", "hit": "succeeded", "error": "failed", "skipped": "skipped"}[result.status]] += 1
                if result.status == "hit":
                    counts["hits"] += 1
            if result.status == "hit":
                item.issues.append(Issue("gitleaks_secret_candidate", "content",
                                         "gitleaks=" + "/".join(result.rules[:8])))
            elif result.status == "error":
                item.issues.append(Issue("gitleaks_scan_error", "content", result.reason))
            item.gitleaks_content = None
    duplicate_entries = [
        (index, item.sha_hex, item.ref)
        for index, item in enumerate(pending_records)
        if item.sha_hex is not None
    ]
    duplicate_decisions = tracker.check_many(duplicate_entries)
    for index, (duplicate, first_ref) in duplicate_decisions.items():
        if duplicate:
            detail = f"first_seen={first_ref}" if first_ref else None
            pending_records[index].issues.append(Issue("duplicate_sha256", "sha256", detail))

    normalized_entries = [
        (index, item.normalized_hash, item.ref)
        for index, item in enumerate(pending_records)
        if item.normalized_hash is not None
    ]
    normalized_decisions = normalized_tracker.check_many(normalized_entries)
    for index, (duplicate, first_ref) in normalized_decisions.items():
        if duplicate:
            normalized_hash = pending_records[index].normalized_hash
            assert normalized_hash is not None
            group_id = f"normalized:{normalized_hash[:16]}"
            group = stats.normalized_groups.setdefault(
                group_id,
                {
                    "group_id": group_id,
                    "kind": "normalized_exact",
                    "language": pending_records[index].near_language,
                    "group_size": 1,
                    "first_ref": first_ref,
                    "samples": [first_ref] if first_ref else [],
                },
            )
            group["group_size"] += 1
            if len(group["samples"]) < 3:
                group["samples"].append(pending_records[index].ref)
            detail = f"group_id={group_id}; first_seen={first_ref}" if first_ref else f"group_id={group_id}"
            pending_records[index].issues.append(Issue("normalized_duplicate", "content", detail))

    normalized_duplicate_indexes = {
        index for index, (duplicate, _first_ref) in normalized_decisions.items() if duplicate
    }
    template_entries = [
        (index, item.template_skeleton_hash, item.ref)
        for index, item in enumerate(pending_records)
        if item.template_skeleton_hash is not None
    ]
    template_decisions = template_skeleton_tracker.check_many(template_entries)
    for index, (duplicate, first_ref) in template_decisions.items():
        if not duplicate or index in normalized_duplicate_indexes:
            continue
        skeleton_hash = pending_records[index].template_skeleton_hash
        assert skeleton_hash is not None
        group_id = f"template:{skeleton_hash[:16]}"
        group = stats.template_duplicate_groups.setdefault(
            group_id,
            {
                "group_id": group_id,
                "kind": "template_skeleton_review",
                "language": pending_records[index].near_language,
                "group_size": 1,
                "first_ref": first_ref,
                "samples": [first_ref] if first_ref else [],
            },
        )
        group["group_size"] += 1
        if len(group["samples"]) < 3:
            group["samples"].append(pending_records[index].ref)
        # A shared all-placeholder skeleton is diagnostic evidence only.  It is
        # not a duplicate decision: identifiers and literal values retained by
        # the normalized fingerprint can materially change program behaviour.
        # Keep the group for aggregate observability, but do not emit an issue
        # or place the record into an unresolved review state.
    structured_entries = [
        (index, item.structured_hash, item.ref)
        for index, item in enumerate(pending_records)
        if item.structured_hash is not None
    ]
    structured_decisions = structured_tracker.check_many(structured_entries)
    for index, (duplicate, first_ref) in structured_decisions.items():
        if not duplicate:
            continue
        structured_hash_value = pending_records[index].structured_hash
        assert structured_hash_value is not None
        group_id = f"structured:{structured_hash_value[:16]}"
        group = stats.structured_duplicate_groups.setdefault(
            group_id,
            {
                "group_id": group_id,
                "kind": "structured_content_exact",
                "group_size": 1,
                "first_ref": first_ref,
                "samples": [first_ref] if first_ref else [],
            },
        )
        group["group_size"] += 1
        if len(group["samples"]) < 3:
            group["samples"].append(pending_records[index].ref)
        detail = f"group_id={group_id}; first_seen={first_ref}" if first_ref else f"group_id={group_id}"
        pending_records[index].issues.append(Issue("structured_content_duplicate", "content", detail))
    # 文档近重复：word 5-gram shingle + MinHash 召回 + 精确 Jaccard（复用
    # NearDuplicateTracker，语言固定 "structured"）。exact 命中的跳过。
    structured_exact_indexes = {
        index for index, (duplicate, _) in structured_decisions.items() if duplicate
    }
    for index, item in enumerate(pending_records):
        if (
            index in structured_exact_indexes
            or not item.structured_shingles
        ):
            continue
        # normalized_hash 用 shingle 自身的确定性 hash，而非 structured_hash
        # （structured_hash 为 None 时 "" 会让不同文档被误判为同组代表）
        shingle_fallback = hashlib.sha256(
            b"".join(struct.pack(">Q", s) for s in item.structured_shingles[:8])
        ).hexdigest()
        fingerprint = CodeFingerprint(
            "structured",
            len(item.structured_shingles),
            shingle_fallback,
            item.structured_shingles,
        )
        match = near_tracker.check(fingerprint, item.ref)
        if match is not None:
            pending_records[index].issues.append(
                Issue(
                    "structured_content_near_duplicate",
                    "content",
                    f"similarity={match.similarity:.4f}; first_seen={match.first_ref}",
                )
            )
    for index, item in enumerate(pending_records):
        if (
            index in normalized_duplicate_indexes
            or item.near_language is None
            or item.normalized_hash is None
            or not item.near_shingles
        ):
            continue
        fingerprint = CodeFingerprint(
            item.near_language,
            item.near_token_count,
            item.normalized_hash,
            item.near_shingles,
        )
        match = near_tracker.check(fingerprint, item.ref)
        if match is not None:
            item.issues.append(
                Issue(
                    "near_duplicate",
                    "content",
                    f"group_id={match.group_id}; similarity={match.similarity:.4f}; first_seen={match.first_ref}",
                )
            )

    for item in pending_records:
        stats.add_record_result(
            item.ref,
            item.object_uri,
            item.issues,
            args.example_limit,
            duplicate_candidate=item.duplicate_candidate,
            normalized_duplicate_candidate=item.normalized_duplicate_candidate,
        )
        write_detail(details_fh, item.ref, item.record, item.issues)
    pending_records.clear()


def rate(count: int, total: int) -> float:
    if total <= 0:
        return 0.0
    return round(count / total, 6)


def _pygments_version() -> str | None:
    """Pygments 版本钉扎：G04-02 的 Token 归一化依赖具体版本，报告记录以保证可复现。"""
    try:
        from importlib.metadata import version  # type: ignore[import-not-found]

        return version("Pygments")
    except Exception:
        return None


def syntax_environment_signature() -> dict[str, Any]:
    """语法检查运行环境签名（2026-11-18）：能力表 vs 实际语法包的自检。

    历史教训：TREE_SITTER_PARSER_CAPABILITIES 按 1.13.x 校准，而各运行环境主
    语法包（Mac 0.9.1 / pod 0.13.0）缺 blade/gherkin/gradle/lean/less/pug/
    razor/vb 八个 grammar——映射了但加载不出的语言被静默降级为
    parser_unavailable（20 万实测 3,048 条/1.5%）。签名进报告让任何环境
    漂移一眼可见，避免"修过的口径换环境又复发"。
    """
    import shutil as _shutil

    activate_tree_sitter_runtime()
    signature: dict[str, Any] = {
        "pack_versions": {},
        "json5_package": False,
        "toml_package": False,
        "arbiter_binaries": {},
        "unloadable_grammars": [],
    }
    for pkg in ("tree-sitter-language-pack", "tree-sitter"):
        try:
            import importlib.metadata as _md

            signature["pack_versions"][pkg] = _md.version(pkg)
        except Exception:
            signature["pack_versions"][pkg] = "MISSING"
    try:
        import importlib.util as _uu

        signature["json5_package"] = _uu.find_spec("json5") is not None
        signature["toml_package"] = _uu.find_spec("toml") is not None
    except Exception:
        pass
    for binary in ("swiftc", "clang", "gfortran", "iverilog", "glslangValidator"):
        signature["arbiter_binaries"][binary] = bool(_shutil.which(binary))
    try:
        from tree_sitter_language_pack import get_parser

        bad = []
        for grammar in sorted(set(sum(TREE_SITTER_PARSER_CAPABILITIES.values(), ()))):
            try:
                get_parser(grammar)
            except Exception:
                bad.append(grammar)
        signature["unloadable_grammars"] = bad
        if bad:
            print(
                f"WARNING: {len(bad)} grammars mapped in capabilities but unloadable in this "
                f"environment: {','.join(bad)} — these languages degrade to parser_unavailable",
                file=sys.stderr,
            )
    except Exception as exc:
        signature["unloadable_grammars"] = [f"probe_failed:{type(exc).__name__}"]
    return signature


def build_issue_stats(stats: Stats) -> dict[str, dict[str, Any]]:
    issue_stats: dict[str, dict[str, Any]] = {}
    all_codes = (
        set(stats.issue_counts)
        | set(stats.review_issue_counts)
        | set(stats.coverage_issue_counts)
    )
    for code in sorted(all_codes):
        is_review = code in REVIEW_ISSUE_CODES
        is_coverage = code in COVERAGE_ISSUE_CODES
        counts = (
            stats.review_issue_counts
            if is_review
            else stats.coverage_issue_counts
            if is_coverage
            else stats.issue_counts
        )
        record_counts = (
            stats.review_issue_record_counts
            if is_review
            else stats.coverage_issue_record_counts
            if is_coverage
            else stats.issue_record_counts
        )
        affected_records = int(record_counts.get(code, 0))
        issue_stats[code] = {
            "group": ISSUE_GROUP.get(code, "UNKNOWN"),
            "affected_records": affected_records,
            "affected_rate": rate(affected_records, stats.records),
            "issue_count": int(counts[code]),
            "disposition": "review" if is_review else "not_evaluated" if is_coverage else "fail",
        }
    return issue_stats


def build_control_statuses(stats: Stats, not_applicable_controls: set[str] | None = None) -> dict[str, dict[str, Any]]:
    not_applicable_controls = not_applicable_controls or set()
    controls: dict[str, dict[str, Any]] = {}
    for control_id, kind in CONTROL_STATUS_KIND.items():
        mixed_fail_affected = 0
        if kind == "review":
            review_codes = {
                code for code, group_id in ISSUE_GROUP.items() if group_id == control_id
            }
            issue_count = sum(stats.review_issue_counts.get(code, 0) for code in review_codes)
            # 各 review 控制项只统计自己名下问题码影响的记录数，
            # 不共用全局 review_records（否则所有复核控制项显示同一个数）
            affected_records = int(stats.review_group_record_counts.get(control_id, 0))
        elif kind == "coverage":
            coverage_codes = {
                code for code, group_id in ISSUE_GROUP.items() if group_id == control_id
            }
            issue_count = sum(stats.coverage_issue_counts.get(code, 0) for code in coverage_codes)
            affected_records = stats.coverage_records
        elif kind == "mixed":
            # 维度内混合：确定性失败码（如 secret_leak）硬失败 +
            # 同维度候选码复核，分别计数、状态取更重者
            all_codes = {
                code for code, group_id in ISSUE_GROUP.items() if group_id == control_id
            }
            fail_codes = {code for code in all_codes if code not in NON_FAILURE_ISSUE_CODES}
            review_codes = all_codes - fail_codes
            issue_count = sum(stats.issue_counts.get(code, 0) for code in fail_codes) + sum(
                stats.review_issue_counts.get(code, 0) for code in review_codes
            )
            # 失败侧用 group_record_counts（add_record_result 按记录组集合
            # 计数，天然去重）——按码求和会把 copyright+license 双码记录计 2
            # 次（2026-11-16 v8 review：G02-06 显示 11,341 vs 实际 ~7,900）
            mixed_fail_affected = int(stats.group_record_counts.get(control_id, 0))
            affected_records = int(stats.affected_group_record_counts.get(control_id, 0))
        else:
            issue_count = int(stats.group_counts.get(control_id, 0))
            affected_records = int(stats.group_record_counts.get(control_id, 0))
        passed_records = max(stats.records - affected_records, 0)
        if stats.records == 0 or control_id in not_applicable_controls:
            status = "NOT_APPLICABLE"
            passed_records = 0
        elif kind == "review":
            status = "REVIEW" if affected_records else "PASS"
        elif kind == "coverage":
            status = "PARTIAL" if affected_records else "COVERED"
        elif kind == "mixed":
            if mixed_fail_affected:
                status = "FAIL"
            elif affected_records:
                status = "REVIEW"
            else:
                status = "PASS"
        elif affected_records == 0:
            status = "VALID" if kind == "quality" else "PASS"
        else:
            status = "UNAVAILABLE" if kind == "quality" else "FAIL"
        if kind == "external":
            # 外部承担的维度（G02-04/05 → 外部模型链）：显式 NOT_APPLICABLE 占位
            controls[control_id] = {
                "label": CONTROL_LABELS[control_id],
                "status": "NOT_APPLICABLE",
                "status_kind": kind,
                "total_records": stats.records,
                "passed_records": 0, "affected_records": 0, "failed_records": 0,
                "review_records": 0, "pass_rate": 0.0, "affected_rate": 0.0,
                "fail_rate": 0.0, "issue_count": 0, "issue_breakdown": {},
            }
            continue
        if kind == "coverage":
            breakdown_source = set(stats.coverage_issue_counts)
        elif kind == "mixed":
            breakdown_source = set(stats.issue_counts) | set(stats.review_issue_counts)
        elif kind == "review":
            breakdown_source = set(stats.review_issue_counts)
        else:
            breakdown_source = set(stats.issue_counts)
        issue_breakdown = {
            code: {
                "affected_records": int(
                    (
                        stats.review_issue_record_counts
                        if kind == "review"
                        or (kind == "mixed" and code in REVIEW_ISSUE_CODES)
                        else stats.coverage_issue_record_counts
                        if kind == "coverage"
                        else stats.issue_record_counts
                    ).get(code, 0)
                ),
                "affected_rate": rate(
                    int((
                        stats.review_issue_record_counts
                        if kind == "review"
                        or (kind == "mixed" and code in REVIEW_ISSUE_CODES)
                        else stats.coverage_issue_record_counts
                        if kind == "coverage"
                        else stats.issue_record_counts
                    ).get(code, 0)),
                    stats.records,
                ),
                "issue_count": int(
                    (
                        stats.review_issue_counts
                        if kind == "review"
                        or (kind == "mixed" and code in REVIEW_ISSUE_CODES)
                        else stats.coverage_issue_counts
                        if kind == "coverage"
                        else stats.issue_counts
                    ).get(code, 0)
                ),
            }
            for code in sorted(breakdown_source)
            if ISSUE_GROUP.get(code, "UNKNOWN") == control_id
        }
        controls[control_id] = {
            "label": CONTROL_LABELS[control_id],
            "status": status,
            "status_kind": kind,
            "total_records": stats.records,
            "passed_records": passed_records,
            "affected_records": affected_records,
            "failed_records": (
                mixed_fail_affected
                if kind == "mixed"
                else 0
                if kind in {"review", "coverage"}
                else affected_records
            ),
            "review_records": (
                int(stats.review_group_record_counts.get(control_id, 0))
                if kind == "mixed"
                else affected_records
                if kind == "review"
                else 0
            ),
            "pass_rate": rate(passed_records, stats.records),
            "affected_rate": rate(affected_records, stats.records),
            "fail_rate": (
                rate(mixed_fail_affected, stats.records)
                if kind == "mixed"
                else 0.0
                if kind in {"review", "coverage"}
                else rate(affected_records, stats.records)
            ),
            "issue_count": issue_count,
            "issue_breakdown": issue_breakdown,
        }
    return controls


def build_summary_status(stats: Stats, controls: dict[str, dict[str, Any]]) -> str:
    if stats.records == 0:
        return "NOT_APPLICABLE"
    if any(item["status"] == "FAIL" for item in controls.values()):
        return "FAIL"
    if any(item["status"] == "UNAVAILABLE" for item in controls.values()):
        return "UNAVAILABLE"
    return "PASS"


def write_detail(fh: Any, ref: str, record: dict[str, Any] | None, issues: list[Issue]) -> None:
    if fh is None or not issues:
        return
    item: dict[str, Any] = {
        "ref": ref,
        "track_id": record.get("track_id") if record else None,
        "sha256": record.get("sha256") if record else None,
        "language": record.get("language") if record else None,
        "file_name": record.get("file_name") if record else None,
        "excerpts": record.get("excerpts") if record else None,
        "issues": [
            {
                **issue.__dict__,
                "disposition": (
                    "review"
                    if issue.code in REVIEW_ISSUE_CODES
                    else "not_evaluated"
                    if issue.code in COVERAGE_ISSUE_CODES
                    else "fail"
                ),
            }
            for issue in issues
        ],
    }
    fh.write(json.dumps(item, ensure_ascii=False, separators=(",", ":")) + "\n")


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Validate code-record JSONL files for G01/G03/G04 checks.")
    parser.add_argument("inputs", nargs="+", help="Input JSONL paths, .jsonl.gz/.bz2 paths, s3:// files/prefixes, or '-' for stdin.")
    parser.add_argument("--schema", help="Schema JSON path. Uses built-in default when omitted.")
    parser.add_argument("--clamav", action="store_true", help="Scan delivered content with ClamAV in batches.")
    parser.add_argument("--clamav-executable", default="clamscan", help="ClamAV CLI path or command name.")
    parser.add_argument("--clamav-batch-size", type=int, default=256, help="Records per ClamAV process (default 256).")
    parser.add_argument("--clamav-timeout", type=int, default=600, help="ClamAV batch timeout in seconds.")
    parser.add_argument("--gitleaks", action="store_true", help="Scan delivered content with Gitleaks in batches.")
    parser.add_argument("--gitleaks-executable", default="gitleaks", help="Gitleaks CLI path or command name.")
    parser.add_argument("--gitleaks-batch-size", type=int, default=256, help="Records per Gitleaks process (default 256).")
    parser.add_argument("--gitleaks-timeout", type=int, default=300, help="Gitleaks batch timeout in seconds.")
    parser.add_argument("--s3-config", help="Optional YAML/JSON file containing S3 profiles.")
    parser.add_argument("--s3-profile", help="S3 profile name to load from --s3-config.")
    parser.add_argument("--s3-endpoint-url", help="Override S3-compatible endpoint URL.")
    parser.add_argument("--s3-region", help="Override S3 region. Defaults to profile/env/us-east-1.")
    parser.add_argument("--report-json", default="record_validation_report.json", help="Summary report path.")
    parser.add_argument("--issues-jsonl", help="Optional per-failed-record issue details JSONL path.")
    parser.add_argument("--checkpoint-json", help="Checkpoint file for object-level resume. Completed files/S3 objects are skipped on rerun.")
    parser.add_argument(
        "--run-manifest",
        help="Guarded-run manifest used to reject accidental reruns and verify resume settings.",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Resume the same interrupted guarded run described by --run-manifest.",
    )
    parser.add_argument("--duplicate-mode", choices=["sqlite", "memory", "none"], default="sqlite")
    parser.add_argument("--dupe-db", help="SQLite state DB for full exact duplicate scan.")
    parser.add_argument("--min-free-gb", type=float, default=0.0, help="Require this much free space on the duplicate DB filesystem before scanning.")
    parser.add_argument("--duplicate-batch-size", type=int, default=50000, help="Records to buffer before a batched exact-duplicate check.")
    parser.add_argument("--duplicate-first-ref-limit", type=int, default=20, help="Maximum duplicate examples that include first_seen detail; -1 means unlimited.")
    parser.add_argument("--no-normalized-duplicate", dest="normalized_duplicate", action="store_false", help="Disable G04-02 normalized content duplicate detection.")
    parser.set_defaults(normalized_duplicate=True)
    parser.add_argument(
        "--near-duplicate-threshold",
        type=float,
        default=0.9,
        help="Hard-fail G04-02 Jaccard threshold for language-aware token shingles.",
    )
    parser.add_argument("--commit-interval", type=int, default=200000)
    parser.add_argument(
        "--syntax-pack2-python",
        default=None,
        help=(
            "pack2 仲裁解释器路径（其环境装有 tree-sitter-language-pack 0.9.x，"
            "见 requirements-arbiter.txt）。2026-11-19 起交叉裁判默认自动启用"
            "（候选：~/.dingo/arbiter、仓库旁 .arbiter-venv），"
            "本参数仅作显式覆盖。口径：首遍报错的记录用仲裁复判，仲裁判干净即通过，"
            "仲裁也报错硬失败（arbiter=confirmed），仲裁不可用维持失败（single_source）。"
        ),
    )
    parser.add_argument("--example-limit", type=int, default=20)
    parser.add_argument("--progress-every", type=int, default=100000)
    parser.add_argument("--allow-empty-input", action="store_true", help="Allow a run that processes zero records to report NOT_APPLICABLE instead of FAIL.")
    parser.add_argument("--stage-mode", action="store_true", help="Input is a mid-pipeline stage output (e.g. gambling_detect dirs): keep clean_result checks at module-presence level and allow drop=True records.")
    parser.add_argument("--fail-on-issues", action="store_true", help="Exit 2 when any issue is found.")
    args = parser.parse_args(argv)
    if args.resume and not args.run_manifest:
        parser.error("--resume requires --run-manifest")
    if not 0 < args.near_duplicate_threshold <= 1:
        parser.error("--near-duplicate-threshold must be in (0, 1]")
    if min(args.clamav_batch_size, args.clamav_timeout, args.gitleaks_batch_size,
           args.gitleaks_timeout) < 1:
        parser.error("scanner batch sizes and timeouts must be positive")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    report = validate_paths(args)
    report_path = Path(args.report_json)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_fd, tmp_name = tempfile.mkstemp(prefix=report_path.name, dir=str(report_path.parent))
    with os.fdopen(tmp_fd, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp_name, report_path)
    print(json.dumps(report["summary"], ensure_ascii=False, separators=(",", ":")))
    return 2 if args.fail_on_issues and report["summary"]["status"] != "PASS" else 0


if __name__ == "__main__":
    raise SystemExit(main())
