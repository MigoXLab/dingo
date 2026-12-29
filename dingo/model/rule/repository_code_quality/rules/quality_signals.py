"""G03-03 统计质量信号（行重复率 / 字符构成比 / 编码数据块 / 二进制签名）。

全部为**确定性硬失败**（2026-11-18 用户拍板：只能复核级的宁愿不要——
本组信号全部收在"类别判定"域，阈值取类极端值，正常代码不可能命中）。

口径来源与偏差说明（对齐 llm-codekit opc 质量信号电池，按质检侧收紧）：

- 行重复率 ``line_duplication``：对齐 ``qsc_code_frac_lines_dupe_lines``。
  每个非空行去掉全部内部空白后归一化，长度 <=1 或恰为 ``},`` 的行不计入
  （llm-codekit 同款排除），比值 = 重复行（出现 >=2 次）的全部拷贝数 /
  有效行总数。阈值 >=0.80：llm 清洗侧 0.70 即 drop，正常代码在 0.4 以下；
  极端档（unique<0.08）仍由 G03-02 low_information 覆盖（调用方抑制重复报告）。
- 字符构成比 ``char_composition``：分母统一取 content 全长，任一越界即失败。
  阈值全部取类极端值：正常代码不可能 5 个字符里才 1 个字母（alphabet<0.20）、
  1/3 以上是数字（digital>0.35）、2/3 以上是空白（whitespace>0.65）、
  60% 以上是 0x 十六进制字面量（hex_words>0.60，寄存器表头文件实测 ~0.45
  不触发、字节转储 ~0.7 触发）。alphabet 用 Unicode 字母类（CJK 计入，
  中文文档不误伤）。digital 只数 ASCII 数字。替换符检测不在此处——
  G03-01 invalid_unicode（>20 个或 >1%）已硬失败覆盖，不重复设卡。
- 编码数据块 ``encoded_blob``：对齐 ``qsc_code_cate_encoded_data`` 的三条
  模式（base64 长串 / 0x.. 字节序列 / \\uXXXX 连串），命中 = 任一单段匹配
  超 1024 字符，或匹配字符总量占全文 > 0.5。锁文件式 sha512（每段 ~95
  字符、占比 <50%）实测不触发。
- 二进制签名 ``binary_signature``：content 头部魔法数（PNG/GIF/JPEG/PDF/
  ELF/MZ/ZIP/gzip/SQLite/class 等）或 NUL 密度 >1%（git 同款判定思想）。
  类别判定零误报：MZ 两字符易与正文碰撞，需前 512 字符内出现 NUL 佐证。

阈值全部可经 cfg 覆盖（键名 ``stat_*``），默认值见 ``_DEFAULTS``。
"""

from __future__ import annotations
import re
from collections import Counter
from typing import Mapping

_DEFAULTS = {
    "stat_min_chars": 200,
    # 行重复率
    "stat_dup_min_lines": 20,
    "stat_dup_line_ratio": 0.80,
    # 字符构成比（分母 = content 全长，类极端阈值，命中即失败）
    "stat_alphabet_min": 0.20,
    "stat_digital_max": 0.35,
    "stat_whitespace_max": 0.65,
    "stat_hex_words_max": 0.60,
    # 编码数据块
    "stat_blob_single_run": 1024,
    "stat_blob_fraction": 0.50,
    # 二进制签名
    "stat_binary_nul_ratio": 0.01,
}

# Base64 的 '=' 只允许出现在末尾；换行分隔匹配，避免把多行 key=value
# 配置文件串成一个假编码块。折行的真实 Base64 仍按各行累计匹配占比。
_BLOB_BASE64_RE = re.compile(r"[A-Za-z0-9+/]{64,}={0,2}")
_BLOB_HEXBYTES_RE = re.compile(r"(?:\b(?:0x|\\x)?[0-9a-fA-F]{2}(?:,|\b\s*)){8,}")
_BLOB_UNICODE_RE = re.compile(r"(?:\\u[0-9a-fA-F]{4}){8,}")

# Unicode 字母类（\w 去数字去下划线，CJK 计入）——re 的 C 引擎跑，避免逐字符 Python 循环
_LETTER_RE = re.compile(r"[^\W\d_]", re.UNICODE)
_DIGIT_RE = re.compile(r"[0-9]")
_WHITESPACE_RE = re.compile(r"\s")
_HEX_WORD_RE = re.compile(r"\b0[xX][0-9a-fA-F]+\b")

# 二进制魔法数（content 已解码为 str，转义形式 \u0089 等解码后即真实字符）
_BINARY_MAGIC_PREFIXES = (
    "\x89PNG",  # PNG
    "GIF87a", "GIF89a",  # GIF
    "\xff\xd8\xff",  # JPEG
    "%PDF-",  # PDF
    "\x7fELF",  # ELF
    "MZ",  # PE/EXE（两字符易碰撞，需 NUL 佐证，见 _MZ_CORROBORATE）
    "PK\x03\x04", "PK\x05\x06", "PK\x07\x08",  # zip/jar/docx
    "\x1f\x8b",  # gzip
    "BZh",  # bzip2
    "Rar!\x1a\x07",  # RAR
    "7z\xbc\xaf\x27\x1c",  # 7z
    "\xfd7zXZ",  # XZ
    "\x00asm",  # WASM
    "OggS",  # OGG
    "RIFF",  # WAV/AVI/WEBP
    "SQLite format 3\x00",  # SQLite
    "\xca\xfe\xba\xbe",  # Java class / Mach-O fat
    "\xfe\xed\xfa\xce", "\xcf\xfa\xed\xfe",  # Mach-O
    "ustar",  # tar
    "\x00\x00\x01\x00",  # ICO
    "ID3",  # MP3
)
_MZ_CORROBORATE_WINDOW = 512


def _cfg_float(cfg: Mapping[str, object] | None, key: str) -> float:
    source = cfg or {}
    try:
        return float(source.get(key, _DEFAULTS[key]))
    except (TypeError, ValueError):
        return float(_DEFAULTS[key])


def _cfg_int(cfg: Mapping[str, object] | None, key: str) -> int:
    source = cfg or {}
    try:
        return int(source.get(key, _DEFAULTS[key]))
    except (TypeError, ValueError):
        return int(_DEFAULTS[key])


def line_duplication_ratio(
    content: str,
) -> tuple[float | None, int, str | None, int]:
    """返回 (重复行占比, 有效行数, 最高频行, 最高频次数)。

    有效行 = 去内部空白后长度 >=2 且不为 ``},`` 的非空行；占比按
    llm-codekit 口径 = 重复行（出现 >=2 次）的全部拷贝 / 有效行总数。
    无有效行时占比为 None。
    """
    counts: Counter[str] = Counter()
    for raw_line in content.splitlines():
        normalized = "".join(raw_line.split())
        if len(normalized) <= 1 or normalized == "},":
            continue
        counts[normalized] += 1
    valid_lines = sum(counts.values())
    if valid_lines == 0:
        return None, 0, None, 0
    repeated_copies = sum(count for count in counts.values() if count >= 2)
    top_line, top_count = counts.most_common(1)[0]
    return repeated_copies / valid_lines, valid_lines, top_line, top_count


def char_composition_ratios(content: str) -> dict[str, float]:
    """字符构成比，分母统一为 content 全长。"""
    total = len(content)
    if total == 0:
        return {
            "alphabet": 0.0,
            "digital": 0.0,
            "whitespace": 0.0,
            "hex_words": 0.0,
        }
    letters = len(_LETTER_RE.findall(content))
    digits = len(_DIGIT_RE.findall(content))
    spaces = len(_WHITESPACE_RE.findall(content))
    hex_word_chars = sum(len(match) for match in _HEX_WORD_RE.findall(content))
    return {
        "alphabet": letters / total,
        "digital": digits / total,
        "whitespace": spaces / total,
        "hex_words": hex_word_chars / total,
    }


def encoded_blob_assessment(content: str) -> dict[str, object]:
    """编码数据块评估：单段超长或总量占比过高即命中。"""
    total = len(content)
    if total == 0:
        return {"longest_run": 0, "fraction": 0.0, "kind": None}
    longest_run = 0
    matched = 0
    hit_kind: str | None = None
    for kind, pattern in (
        ("base64", _BLOB_BASE64_RE),
        ("hex_bytes", _BLOB_HEXBYTES_RE),
        ("unicode_escapes", _BLOB_UNICODE_RE),
    ):
        for match in pattern.finditer(content):
            length = match.end() - match.start()
            matched += length
            if length > longest_run:
                longest_run = length
                hit_kind = kind
    return {
        "longest_run": longest_run,
        "fraction": matched / total,
        "kind": hit_kind,
    }


def binary_signature_reason(content: str, cfg: Mapping[str, object] | None = None) -> str | None:
    """二进制签名：头部魔法数或 NUL 密度越界。返回证据串或 None。

    MZ 两字符与正文碰撞（如 "MZ is..."），需前 512 字符内出现 NUL 佐证。
    """
    if not content:
        return None
    head = content[:64].lstrip("\ufeff")
    for magic in _BINARY_MAGIC_PREFIXES:
        if head.startswith(magic):
            if magic == "MZ" and "\x00" not in content[:_MZ_CORROBORATE_WINDOW]:
                continue
            return f"magic={magic.encode('unicode_escape').decode('ascii')}"
    nul_ratio = content.count("\x00") / len(content)
    if nul_ratio > _cfg_float(cfg, "stat_binary_nul_ratio"):
        return f"nul_density={nul_ratio:.4f}"
    return None


def first_blob_span(content: str) -> tuple[int, int] | None:
    """返回首个编码数据块匹配的 (start, end)，供报告摘录定位。"""
    best: tuple[int, int] | None = None
    for pattern in (_BLOB_BASE64_RE, _BLOB_HEXBYTES_RE, _BLOB_UNICODE_RE):
        match = pattern.search(content)
        if match and (best is None or match.start() < best[0]):
            best = (match.start(), match.end())
    return best


def evaluate_quality_signals(
    content: str,
    cfg: Mapping[str, object] | None = None,
) -> list[tuple[str, str]]:
    """G03-03 入口：返回 [(问题码, 证据 reason)]，全部确定性失败码。

    问题码：``binary_signature`` / ``line_duplication`` / ``char_composition``
    / ``encoded_blob``。low_information 已失败的记录由调用方抑制行重复信号
    （同一现象的更强判定）。
    """
    findings: list[tuple[str, str]] = []

    signature_reason = binary_signature_reason(content, cfg)
    if signature_reason:
        findings.append(("binary_signature", signature_reason))
        # 已确认二进制，统计信号无增量信息
        return findings

    if len(content) < _cfg_int(cfg, "stat_min_chars"):
        return findings

    ratio, valid_lines, top_line, top_count = line_duplication_ratio(content)
    threshold = _cfg_float(cfg, "stat_dup_line_ratio")
    if (
        ratio is not None
        and valid_lines >= _cfg_int(cfg, "stat_dup_min_lines")
        and ratio >= threshold
    ):
        preview = (top_line or "")[:60]
        findings.append(
            (
                "line_duplication",
                f"dup_line_ratio={ratio:.3f}, valid_lines={valid_lines}, "
                f"threshold>={threshold:.2f}, top_line_x{top_count}='{preview}'",
            )
        )

    ratios = char_composition_ratios(content)
    breaches: list[str] = []
    checks = (
        ("alphabet", "stat_alphabet_min", "lt"),
        ("digital", "stat_digital_max", "gt"),
        ("whitespace", "stat_whitespace_max", "gt"),
        ("hex_words", "stat_hex_words_max", "gt"),
    )
    for name, key, direction in checks:
        limit = _cfg_float(cfg, key)
        value = ratios[name]
        if (direction == "lt" and value < limit) or (direction == "gt" and value > limit):
            breaches.append(f"{name}={value:.3f}({'<' if direction == 'lt' else '>'}{limit:.2f})")
    if breaches:
        findings.append(("char_composition", ", ".join(breaches)))

    blob = encoded_blob_assessment(content)
    single_run_limit = _cfg_int(cfg, "stat_blob_single_run")
    fraction_limit = _cfg_float(cfg, "stat_blob_fraction")
    if blob["longest_run"] > single_run_limit or blob["fraction"] > fraction_limit:
        findings.append(
            (
                "encoded_blob",
                f"kind={blob['kind']}, longest_run={blob['longest_run']}, "
                f"matched_fraction={blob['fraction']:.3f}",
            )
        )
    return findings
