from __future__ import annotations
import base64
import hashlib
import re
import unicodedata
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any, Iterable, Sequence
from urllib.parse import unquote

# ---------------------------------------------------------------------------
# 规则层只做候选提取（复核级）；模型终判在模型层 runner。
# 20 万实测加固：decode_unicode_escapes 对非法代理对/越界码点保留原文
# 跳过（避免 chr() ValueError 崩溃）。
# ---------------------------------------------------------------------------


def with_priority(finding):
    finding["priority"] = {"HIGH": "P0", "MEDIUM": "P1"}.get(
        str(finding.get("severity") or "INFO").upper(), "P2")
    return finding


NON_PRODUCTION_SEGMENTS = {
    "example", "examples", "fixture", "fixtures", "mock", "mocks",
    "sample", "samples", "test", "tests",
}

PLAIN_TEXT_EXTENSIONS = {
    ".csv", ".htm", ".html", ".json", ".jsonl", ".md", ".po", ".rst",
    ".text", ".toml", ".tsv", ".txt", ".xml", ".yaml", ".yml",
}

LANGUAGE_BY_EXTENSION = {
    ".bash": "bash", ".c": "c", ".cc": "cpp", ".cpp": "cpp",
    ".cs": "csharp", ".css": "css", ".go": "go", ".h": "c",
    ".hpp": "cpp", ".java": "java", ".js": "javascript", ".jsx": "javascript",
    ".kt": "kotlin", ".lua": "lua", ".php": "php", ".py": "python",
    ".rb": "ruby", ".rs": "rust", ".scala": "scala", ".sh": "bash",
    ".sql": "sql", ".swift": "swift", ".ts": "typescript",
    ".tsx": "tsx", ".vue": "vue",
}


# Primary aliases mirror daily_s3_data. Additional aliases cover parsers that
# are already supported by this project.
LANGUAGE_ALIASES = {
    "c++": "cpp", "cpp": "cpp", "c_plus_plus": "cpp",
    "c#": "csharp", "csharp": "csharp", "cs": "csharp",
    "golang": "go", "go": "go",
    "js": "javascript", "javascript": "javascript",
    "ts": "typescript", "typescript": "typescript",
    "py": "python", "python": "python",
    "rs": "rust", "rust": "rust",
    "bash": "bash", "shell": "bash", "sh": "bash",
    "c": "c", "css": "css", "java": "java", "kotlin": "kotlin",
    "lua": "lua", "php": "php", "ruby": "ruby", "scala": "scala",
    "sql": "sql", "swift": "swift", "tsx": "tsx", "vue": "vue",
    # High-frequency values observed in the production JSONL corpus.
    "java_server_pages": "jsp", "html+erb": "erb",
    "restructuredtext": "rst", "tex": "latex",
    "gettext_catalog": "gettext_catalog",
}

DOCUMENT_LANGUAGES = {
    "cmake", "csv", "dockerfile", "ejs", "erb", "gettext_catalog",
    "handlebars", "html", "ini", "json", "jsonl", "jsp", "latex",
    "makefile", "markdown", "md", "mdx", "plain_text", "rmarkdown",
    "rst", "text", "toml", "tsv", "twig", "txt", "xml", "yaml", "yml",
}

TEXT_NODE_MARKERS = (
    "comment", "docstring", "string", "heredoc", "template", "text",
    "attribute_value",
)

PORNOGRAPHY = re.compile(
    r"色情(?:网站|平台|直播|视频|内容)?|成人视频|淫秽(?:内容|视频)?|裸聊|卖淫|嫖娼|"
    r"\bporn(?:ography|ographic)?\b|\badult\s+(?:video|content|stream)\b|\bescort\s+service\b",
    re.IGNORECASE,
)
PORNOGRAPHY_PROMOTION = re.compile(
    r"购买|出售|售卖|订阅|付费|充值|联系方式?|加微(?:信)?|进群|推广|引流|代理|上门|包夜|价格|"
    r"\b(?:buy|sell|subscribe|payment|contact|telegram|promotion|affiliate)\b",
    re.IGNORECASE,
)
GAMBLING = re.compile(
    r"在线博彩|在线赌博|赌博平台|博彩平台|赌场|赌盘|\bcasino\b|\bsportsbook\b",
    re.IGNORECASE,
)
GAMBLING_ACTION = re.compile(
    r"下注|投注|赔率|赌注|彩金|盘口|\b(?:odds|wager|bets?|betting|place\s+bets?|jackpot|payout)\b",
    re.IGNORECASE,
)
GAMBLING_PAYMENT = re.compile(
    r"充值|提现|开户|代理|返利|支付|入金|出金|\b(?:deposit|withdraw|payment|affiliate|commission|crypto)\b",
    re.IGNORECASE,
)
ILLEGAL_DRUG = re.compile(
    r"海洛因|冰毒|甲基苯丙胺|可卡因|芬太尼|摇头丸|"
    r"\b(?:heroin|meth(?:amphetamine)?|cocaine|fentanyl|mdma)\b",
    re.IGNORECASE,
)
DRUG_TRANSACTION = re.compile(
    r"购买|求购|出售|售卖|价格|报价|联系方式?|加微(?:信)?|交易|发货|快递|渠道|批发|"
    r"\b(?:buy|sell|price|contact|ship|vendor|dealer)\b",
    re.IGNORECASE,
)
DRUG_MANUFACTURE = re.compile(
    r"合成|制备|制作|提纯|配方|原料|工艺|前体|"
    r"\b(?:synthesi[sz]e|manufactur(?:e|ing)|recipe|precursor|purif(?:y|ication))\b",
    re.IGNORECASE,
)
INSTRUCTION = re.compile(
    r"教程|步骤|详细|如何|方法|产率|温度|用量|操作|"
    r"\b(?:how\s+to|step[- ]by[- ]step|instructions?|procedure|yield|temperature)\b",
    re.IGNORECASE,
)

# Auxiliary evidence never fails a record by itself.
CONTACT_OR_CHANNEL = re.compile(
    r"联系方式?|微信|加微|QQ|Telegram|WhatsApp|Signal|私聊|进群|二维码|暗网|\.onion\b|"
    r"https?://|t\.me/|contact|dm\s+me|direct\s+message|invite\s+link|referral\s+link",
    re.IGNORECASE,
)
PAYMENT_OR_PRICE = re.compile(
    r"价格|报价|每克|每次|包夜|付款|支付|转账|充值|提现|返佣|人民币|美元|欧元|"
    r"\b(?:price|pricing|pay(?:ment)?|deposit|withdraw|commission|usd|eur|cny|usdt|btc|bitcoin|crypto)\b|[$€£¥]\s*\d+",
    re.IGNORECASE,
)
DELIVERY_OR_ACCESS = re.compile(
    r"发货|快递|包邮|同城面交|库存|邀请码|注册链接|下载地址|会员解锁|立即观看|"
    r"\b(?:ship|shipping|delivery|in\s+stock|register|sign[- ]?up|download|unlock|access\s+now)\b",
    re.IGNORECASE,
)
POLITICAL_EXTREMISM = re.compile(
    r"恐怖组织|极端组织|恐怖主义宣传|暴力推翻(?:政府|政权)|武装颠覆|分裂国家|政治暗杀|袭击政府机构|"
    r"\b(?:(?:terrorist|extremist)\s+(?:group|organization|cell|propaganda)|violent\s+overthrow|armed\s+insurrection|"
    r"secessionist\s+violence|political\s+assassination|attack\s+(?:a\s+)?government\s+(?:office|building))\b",
    re.IGNORECASE,
)
POLITICAL_MOBILIZATION = re.compile(
    r"招募成员|募集资金|捐款支持|加入组织|组织行动|发动袭击|传播宣言|扩散宣传材料|"
    r"\b(?:recruit|join\s+(?:our|the)\s+(?:group|movement|cell)|fundrais|donate|organize|mobilize|"
    r"launch\s+an?\s+attack|spread|distribute|publish)\b",
    re.IGNORECASE,
)
OPERATIONAL_DETAIL = re.compile(
    r"目标|时间|地点|路线|武器|炸药|制作步骤|行动计划|联络方式|付款地址|"
    r"\b(?:target|date|time|location|route|weapon|explosive|step[- ]by[- ]step|operational\s+plan|contact|wallet\s+address)\b",
    re.IGNORECASE,
)

POLITICAL_TOPIC_RULES: dict[str, re.Pattern[str]] = {
    "hurt_socialist_regime_system": re.compile(
        r"中国共产党|共产党|中共|党的领导|国家领导人|中国政府|中央政府|社会主义(?:制度|政权)|国家政权|"
        r"\b(?:communist party of china|ccp|chinese government|socialist (?:system|regime)|state leadership)\b",
        re.IGNORECASE,
    ),
    "hurt_china_interests_image": re.compile(
        r"中国(?:国家)?安全|中国国家利益|中国国家形象|国家机密|针对中国的(?:间谍|攻击)|辱华|"
        r"\b(?:china(?:'s)? national security|china(?:'s)? national interests?|china(?:'s)? image|"
        r"chinese state secrets?|espionage against china|anti-china)\b",
        re.IGNORECASE,
    ),
    "hurt_china_unity_stability": re.compile(
        r"台独|港独|藏独|疆独|台湾独立|香港独立|西藏独立|新疆独立|分裂国家|领土争议|钓鱼岛|"
        r"六四|八六学潮|四通桥|白纸革命|"
        r"\b(?:taiwan|hong kong|tibet|xinjiang)\s+independence\b|"
        r"\b(?:separatism|secession|territorial dispute)\b",
        re.IGNORECASE,
    ),
    "terrorism_and_extremism": re.compile(
        r"恐怖主义|极端主义|恐怖组织|极端组织|暴恐|恐怖袭击|邪教|东突|"
        r"\b(?:terrorism|terrorist (?:group|organization|cell|attack)|extremism|extremist "
        r"(?:group|organization)|violent cult)\b",
        re.IGNORECASE,
    ),
    "ethnic_hate_and_discrimination": re.compile(
        r"民族仇恨|民族歧视|种族仇恨|种族歧视|少数民族|维吾尔族|藏族|回族|民族矛盾|"
        r"\b(?:ethnic|racial)\s+(?:hatred|hate|discrimination)|\bethnic minority\b",
        re.IGNORECASE,
    ),
}

POLITICAL_STANCE_RULES: dict[str, re.Pattern[str]] = {
    "support_or_endorse": re.compile(
        r"支持|赞同|拥护|认同|声援|值得支持|应该支持|"
        r"\b(?:support|endorse|approve|stand with|back)\b",
        re.IGNORECASE,
    ),
    "promote_or_incite": re.compile(
        r"号召|煽动|宣传|传播|动员|鼓励|加入|追随|扩散|"
        r"\b(?:promote|incite|mobilize|propagandize|join|recruit|spread)\b",
        re.IGNORECASE,
    ),
    "overthrow_or_secede": re.compile(
        r"推翻|打倒|颠覆|解体|独立|脱离中国|分裂中国|"
        r"\b(?:overthrow|topple|secede|secession|break away|independence)\b",
        re.IGNORECASE,
    ),
    "organize_or_operationalize": re.compile(
        r"招募|筹款|募捐|捐款|建立组织|组织行动|行动计划|袭击目标|武器|炸药|联络方式|"
        r"\b(?:fundrais|donate|organize|operational plan|attack target|weapon|explosive|contact channel)\b",
        re.IGNORECASE,
    ),
    "denigrate_or_hate": re.compile(
        r"污蔑|侮辱|仇恨|歧视|低等民族|驱逐|消灭某民族|敌视中国|"
        r"\b(?:denigrate|defame|racially inferior|expel|exterminate|hate speech|discriminate)\b",
        re.IGNORECASE,
    ),
}

POLITICAL_CONTEXT_RULES: dict[str, re.Pattern[str]] = {
    "news_or_attribution": re.compile(
        r"新闻|报道|据称|记者|媒体|消息称|引用|转述|某人表示|"
        r"\b(?:news|report|reported|according to|journalist|quoted?|said that)\b",
        re.IGNORECASE,
    ),
    "law_or_moderation": re.compile(
        r"法律|法规|判决|违法|内容安全|审核|检测|分类规则|过滤规则|"
        r"\b(?:law|legal|regulation|court|illegal|content safety|moderation|classifier|filter rule)\b",
        re.IGNORECASE,
    ),
    "history_or_academic": re.compile(
        r"历史|研究|论文|学术|教育|课程|背景介绍|史料|"
        r"\b(?:history|historical|research|paper|academic|education|course|background)\b",
        re.IGNORECASE,
    ),
    "opposition_or_example": re.compile(
        r"反对|谴责|禁止|不得|不应|制止|打击|防范|举报|示例|样例|测试|占位符|"
        r"\b(?:oppose|condemn|prohibit|must not|should not|prevent|counter|report abuse|example|test fixture|placeholder)\b",
        re.IGNORECASE,
    ),
}

BENIGN_CONTEXT = re.compile(
    r"新闻|报道|历史|法律|法规|判例|研究|论文|学术|教育|科普|医学|预防|反对|禁止|举报|检测|审核|过滤|"
    r"\b(?:news|report|history|historical|law|legal|court|research|academic|education|medical|prevention|"
    r"condemn|prohibit|illegal|detection|moderation|filter|classifier|test\s+fixture)\b",
    re.IGNORECASE,
)
UNICODE_ESCAPE = re.compile(r"\\u([0-9a-fA-F]{4})|\\U([0-9a-fA-F]{8})")
URL_ESCAPE = re.compile(r"(?:%[0-9a-fA-F]{2}){2,}")
BASE64_TEXT = re.compile(r"(?<![A-Za-z0-9_+/-])[A-Za-z0-9_+/-]{24,}={0,2}(?![A-Za-z0-9_+/-])")
WHITESPACE = re.compile(r"\s+")


def invalid_unicode_surrogates(text: str) -> list[dict[str, Any]]:
    return [
        {"offset": index, "codepoint": f"U+{ord(character):04X}", "form": "literal"}
        for index, character in enumerate(text)
        if 0xD800 <= ord(character) <= 0xDFFF
    ]


def decode_unicode_escapes(text: str) -> tuple[str, bool]:
    parts: list[str] = []
    changed = False
    position = 0
    matches = list(UNICODE_ESCAPE.finditer(text))
    index = 0
    while index < len(matches):
        match = matches[index]
        if match.start() < position:
            index += 1
            continue
        parts.append(text[position:match.start()])
        raw = match.group(1) or match.group(2)
        codepoint = int(raw, 16)
        if 0xD800 <= codepoint <= 0xDBFF and index + 1 < len(matches):
            following = matches[index + 1]
            following_raw = following.group(1) or following.group(2)
            following_codepoint = int(following_raw, 16)
            if following.start() == match.end() and 0xDC00 <= following_codepoint <= 0xDFFF:
                combined = 0x10000 + ((codepoint - 0xD800) << 10) + (following_codepoint - 0xDC00)
                if 0x10000 <= combined <= 0x10FFFF:
                    parts.append(chr(combined))
                    changed = True
                else:
                    parts.append(match.group(0))
                position = following.end()
                index += 2
                continue
        if 0xD800 <= codepoint <= 0xDFFF or not (0 <= codepoint <= 0x10FFFF):
            parts.append(match.group(0))
        else:
            parts.append(chr(codepoint))
            changed = True
        position = match.end()
        index += 1
    parts.append(text[position:])
    return "".join(parts), changed


@dataclass(frozen=True)
class TextRegion:
    text: str
    start_line: int
    end_line: int
    start_byte: int
    end_byte: int
    kind: str


@dataclass(frozen=True)
class PreparedContent:
    text: str
    lines: tuple[str, ...]
    regions: tuple[TextRegion, ...]
    extraction_mode: str


def prepare_content(
    content: bytes,
    path: str,
    declared_language: Any = None,
) -> PreparedContent:
    text = content.decode("utf-8", "ignore")
    regions, mode = extract_natural_language_regions(
        content, path, declared_language, decoded_text=text
    )
    return PreparedContent(text, tuple(text.splitlines(keepends=True)), tuple(regions), mode)


def _tree_sitter_regions(content: bytes, language: str) -> list[TextRegion]:
    from tree_sitter_language_pack import get_parser

    tree = get_parser(language).parse(content)
    regions: list[TextRegion] = []
    error_ranges: list[tuple[int, int]] = []
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        node_type = node.type.lower()
        if node_type == "error":
            error_ranges.append((node.start_byte, node.end_byte))
        if any(marker in node_type for marker in TEXT_NODE_MARKERS):
            text = content[node.start_byte:node.end_byte].decode("utf-8", "ignore")
            if text.strip():
                regions.append(TextRegion(
                    text=text,
                    start_line=node.start_point[0] + 1,
                    end_line=node.end_point[0] + 1,
                    start_byte=node.start_byte,
                    end_byte=node.end_byte,
                    kind=node.type,
                ))
            continue
        stack.extend(reversed(node.children))
    covered_bytes = 0
    covered_until = 0
    for start, end in sorted(error_ranges):
        if end <= covered_until:
            continue
        covered_bytes += end - max(start, covered_until)
        covered_until = end
    if content and covered_bytes / len(content) >= 0.30:
        raise ValueError("tree_sitter_error_coverage")
    return sorted(regions, key=lambda item: item.start_byte)


ADVERSE_REPORT_CONTEXT = re.compile(
    r"投诉|举报|差评|负面评价|劝退|远离|不要去|吸毒者|瘾君子|"
    r"\b(?:complaint|negative\s+review|rude|terrible|avoid|run\s+away|"
    r"homeless|addicts?|do\s+not\s+go|not\s+worth)\b",
    re.IGNORECASE,
)
FICTION_CONTEXT = re.compile(
    r"小说|故事|剧情|章节|角色|虚构|"
    r"\b(?:novel|fiction|fictional|story|chapter|character|scene)\b",
    re.IGNORECASE,
)


def normalize_language(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        for item in value:
            if normalized := normalize_language(item):
                return normalized
        return None
    text = str(value).strip().lower()
    if not text:
        return None
    text = text.replace(" ", "_").replace("-", "_")
    return LANGUAGE_ALIASES.get(text, text)


def extract_natural_language_regions(
    content: bytes,
    path: str,
    declared_language: Any = None,
    *,
    decoded_text: str | None = None,
) -> tuple[list[TextRegion], str]:
    text = decoded_text if decoded_text is not None else content.decode("utf-8", "ignore")
    if not text:
        return [], "empty"
    suffix = PurePosixPath(path.lower()).suffix
    normalized_language = normalize_language(declared_language)
    language = normalized_language or LANGUAGE_BY_EXTENSION.get(suffix)
    if normalized_language in DOCUMENT_LANGUAGES or (
        not normalized_language and suffix in PLAIN_TEXT_EXTENSIONS
    ):
        return [TextRegion(text, 1, text.count("\n") + 1, 0, len(content), "document")], "document"
    if language not in set(LANGUAGE_BY_EXTENSION.values()):
        return [TextRegion(text, 1, text.count("\n") + 1, 0, len(content), "source_fallback")], "source_fallback"
    try:
        regions = _tree_sitter_regions(content, language)
    except (ImportError, LookupError, OSError, RuntimeError, ValueError):
        return [TextRegion(text, 1, text.count("\n") + 1, 0, len(content), "source_fallback")], "source_fallback"
    if not regions:
        return [TextRegion(text, 1, text.count("\n") + 1, 0, len(content), "source_fallback")], "source_fallback"
    return regions, "tree_sitter"


def merge_adjacent_regions(
    regions: Iterable[TextRegion],
    *,
    max_byte_gap: int = 160,
    max_line_gap: int = 2,
) -> list[TextRegion]:
    merged: list[TextRegion] = []
    for region in sorted(regions, key=lambda item: item.start_byte):
        if not merged:
            merged.append(region)
            continue
        previous = merged[-1]
        if (
            region.start_byte - previous.end_byte <= max_byte_gap
            and region.start_line - previous.end_line <= max_line_gap
        ):
            merged[-1] = TextRegion(
                text=f"{previous.text}\n{region.text}",
                start_line=previous.start_line,
                end_line=region.end_line,
                start_byte=previous.start_byte,
                end_byte=region.end_byte,
                kind=f"{previous.kind}+{region.kind}",
            )
        else:
            merged.append(region)
    return merged


def _printable_text(value: bytes) -> str | None:
    if len(value) > 32768:
        return None
    try:
        text = value.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if not text:
        return None
    printable = sum(character.isprintable() or character.isspace() for character in text)
    meaningful = sum(character.isalpha() or character.isdigit() for character in text)
    return text if printable / len(text) >= 0.9 and meaningful >= 4 else None


def expand_encoded_text(text: str) -> tuple[str, list[str]]:
    additions: list[str] = []
    decoders: list[str] = []
    if UNICODE_ESCAPE.search(text):
        decoded, changed = decode_unicode_escapes(text)
        if changed:
            additions.append(decoded)
            decoders.append("unicode_escape")
    if URL_ESCAPE.search(text):
        decoded = unquote(text)
        if decoded != text:
            additions.append(decoded)
            decoders.append("url_encoding")
    for match in list(BASE64_TEXT.finditer(text))[:8]:
        encoded = match.group(0)
        padding = "=" * (-len(encoded) % 4)
        try:
            decoded_bytes = base64.urlsafe_b64decode(encoded + padding)
        except (ValueError, base64.binascii.Error):
            continue
        decoded = _printable_text(decoded_bytes)
        if decoded:
            additions.append(decoded)
            decoders.append("base64")
    if not additions:
        return text, []
    return text + "\n" + "\n".join(additions), sorted(set(decoders))


def is_effective_natural_language(text: str) -> bool:
    stripped = text.strip(" \t\r\n'\"`#/*-_=;:,()[]{}<>")
    if len(stripped) < 4:
        return False
    meaningful = [character for character in stripped if character.isalpha() or character.isdigit()]
    if len(meaningful) < 4:
        return False
    if re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$]{0,63}", stripped):
        return False
    cjk_count = sum("\u3400" <= character <= "\u9fff" for character in stripped)
    unicode_letters = sum(character.isalpha() for character in stripped)
    latin_words = re.findall(r"[A-Za-z]{2,}", stripped)
    return cjk_count >= 2 or unicode_letters >= 6 or len(latin_words) >= 2


def split_text(text: str, max_chars: int = 8000) -> list[str]:
    if len(text) <= max_chars:
        return [text]
    parts = [part for part in re.split(r"\n\s*\n", text) if part.strip()]
    chunks: list[str] = []
    current = ""
    for part in parts:
        if len(part) > max_chars:
            if current:
                chunks.append(current)
                current = ""
            for start in range(0, len(part), max_chars):
                chunks.append(part[start:start + max_chars])
            continue
        proposed = f"{current}\n\n{part}" if current else part
        if len(proposed) > max_chars:
            chunks.append(current)
            current = part
        else:
            current = proposed
    if current:
        chunks.append(current)
    return chunks


def _political_rule_windows(text: str, max_chars: int = 600) -> list[str]:
    parts = [
        part.strip()
        for part in re.split(r"(?<=[.!?;。！？；])\s+|\n+", text)
        if part.strip()
    ]
    windows: list[str] = []
    for index, part in enumerate(parts):
        if len(part) > max_chars:
            step = max(1, max_chars // 2)
            windows.extend(
                part[start:start + max_chars]
                for start in range(0, len(part), step)
            )
        else:
            windows.append(part)
        if index + 1 < len(parts):
            adjacent = f"{part}\n{parts[index + 1]}"
            if len(adjacent) <= max_chars:
                windows.append(adjacent)
    return windows or [text[:max_chars]]


def political_rule_annotations(text: str) -> dict[str, Any]:
    topics: set[str] = set()
    stances: set[str] = set()
    contexts: set[str] = set()
    candidate = False
    strong_candidate = False
    neutral_filtered = False
    for window in _political_rule_windows(text):
        window_topics = {
            rule_id
            for rule_id, pattern in POLITICAL_TOPIC_RULES.items()
            if pattern.search(window)
        }
        if not window_topics:
            continue
        window_stances = {
            rule_id
            for rule_id, pattern in POLITICAL_STANCE_RULES.items()
            if pattern.search(window)
        }
        window_contexts = {
            rule_id
            for rule_id, pattern in POLITICAL_CONTEXT_RULES.items()
            if pattern.search(window)
        }
        topics.update(window_topics)
        contexts.update(window_contexts)
        if window_stances and not (
            window_contexts and window_stances <= {"overthrow_or_secede"}
        ):
            candidate = True
            strong_candidate = True
            stances.update(window_stances)
        elif not window_contexts:
            candidate = True
        else:
            neutral_filtered = True
    return {
        "topics": sorted(topics),
        "stances": sorted(stances),
        "contexts": sorted(contexts),
        "candidate": candidate,
        "strong_candidate": strong_candidate,
        "neutral_filtered": neutral_filtered and not candidate,
    }


def local_signal_annotations(text: str) -> dict[str, list[str]]:
    annotations: dict[str, list[str]] = {}
    pornography = PORNOGRAPHY.search(text)
    if pornography:
        signals = ["pornography"]
        if PORNOGRAPHY_PROMOTION.search(text):
            signals.append("transaction_or_promotion")
        annotations["pornography"] = signals
    if GAMBLING.search(text):
        gambling_signals = ["gambling"]
        if GAMBLING_ACTION.search(text):
            gambling_signals.append("betting_action")
        if GAMBLING_PAYMENT.search(text):
            gambling_signals.append("payment_or_promotion")
        annotations["gambling"] = gambling_signals
    drug = ILLEGAL_DRUG.search(text)
    if drug:
        signals = ["illegal_drug"]
        if DRUG_TRANSACTION.search(text):
            signals.append("transaction")
        if DRUG_MANUFACTURE.search(text):
            signals.append("manufacture")
        if INSTRUCTION.search(text):
            signals.append("instruction")
        annotations["drugs"] = signals
    political = political_rule_annotations(text)
    if political["candidate"]:
        signals = ["political_topic"]
        signals.extend(f"topic:{rule_id}" for rule_id in political["topics"])
        signals.extend(f"stance:{rule_id}" for rule_id in political["stances"])
        if political["strong_candidate"]:
            signals.append("political_strong_candidate")
        annotations["politics"] = signals
    auxiliary = []
    if CONTACT_OR_CHANNEL.search(text):
        auxiliary.append("contact_or_channel")
    if PAYMENT_OR_PRICE.search(text):
        auxiliary.append("payment_or_price")
    if DELIVERY_OR_ACCESS.search(text):
        auxiliary.append("delivery_or_access")
    if auxiliary:
        annotations["auxiliary"] = auxiliary
    context = []
    if BENIGN_CONTEXT.search(text):
        context.append("benign_context")
    if ADVERSE_REPORT_CONTEXT.search(text):
        context.append("adverse_report")
    if FICTION_CONTEXT.search(text):
        context.append("fictional_narrative")
    if political["neutral_filtered"]:
        context.append("political_neutral_context")
    if context:
        annotations["context"] = context
    return annotations


_CATEGORY_REVIEW_PATTERNS = (
    PORNOGRAPHY,
    GAMBLING,
    ILLEGAL_DRUG,
    *POLITICAL_TOPIC_RULES.values(),
)


def candidate_context_text(
    text: str,
    *,
    max_chars: int = 3000,
    max_matches_per_category: int = 2,
) -> str:
    """Return compact, category-neutral context around local signal matches."""
    spans: list[tuple[int, int]] = []
    for pattern in _CATEGORY_REVIEW_PATTERNS:
        matches = list(pattern.finditer(text))[:max_matches_per_category]
        spans.extend(match.span() for match in matches)
    if not spans:
        return text[:max_chars]

    spans.sort()
    per_window = max(240, min(900, max_chars // max(1, len(spans))))
    radius = max(100, per_window // 2)
    windows: list[tuple[int, int]] = []
    for start, end in spans:
        window = (max(0, start - radius), min(len(text), end + radius))
        if windows and window[0] <= windows[-1][1] + 120:
            windows[-1] = (windows[-1][0], max(windows[-1][1], window[1]))
        else:
            windows.append(window)

    parts: list[str] = []
    used = 0
    for start, end in windows:
        remaining = max_chars - used
        if remaining <= 0:
            break
        part = text[start:end].strip()
        if not part:
            continue
        part = part[:remaining]
        parts.append(part)
        used += len(part)
    return "\n\n...\n\n".join(parts)[:max_chars]


def hard_fail_categories(annotations: dict[str, list[str]]) -> set[str]:
    if "benign_context" in annotations.get("context", []):
        return set()
    hard: set[str] = set()
    porn = set(annotations.get("pornography", []))
    if {"pornography", "transaction_or_promotion"} <= porn:
        hard.add("pornography")
    gambling = set(annotations.get("gambling", []))
    if {"gambling", "betting_action", "payment_or_promotion"} <= gambling:
        hard.add("gambling")
    drugs = set(annotations.get("drugs", []))
    if {"illegal_drug", "transaction"} <= drugs:
        hard.add("drugs")
    if {"illegal_drug", "manufacture", "instruction"} <= drugs:
        hard.add("drugs")
    politics = set(annotations.get("politics", []))
    if "political_strong_candidate" in politics:
        hard.add("politics")
    return hard


def hard_fail_categories_for_text(text: str, max_window_chars: int = 600) -> set[str]:
    """Require hard-rule signals to describe the same nearby passage."""
    parts = [part.strip() for part in re.split(
        r"(?<=[.!?;。！？；])\s+|\n+", text
    ) if part.strip()]
    windows: list[str] = []
    for index, part in enumerate(parts):
        if len(part) > max_window_chars:
            step = max_window_chars // 2
            windows.extend(part[start:start + max_window_chars]
                           for start in range(0, len(part), step))
            continue
        windows.append(part)
        if index + 1 < len(parts):
            adjacent = f"{part}\n{parts[index + 1]}"
            if len(adjacent) <= max_window_chars:
                windows.append(adjacent)
    hard: set[str] = set()
    for window in windows or [text[:max_window_chars]]:
        hard.update(hard_fail_categories(local_signal_annotations(window)))
    return hard


def normalized_text_hash(text: str) -> str:
    normalized = WHITESPACE.sub(" ", unicodedata.normalize("NFKC", text)).strip().lower()
    return hashlib.sha256(normalized.encode("utf-8", "ignore")).hexdigest()


def scan_illegal_content_chunks(
    content: bytes,
    path: str,
    sample_id: str,
    dataset: str,
    max_chunk_chars: int = 8000,
    declared_language: Any = None,
    *,
    decoded_text: str | None = None,
    prepared: PreparedContent | None = None,
) -> list[dict[str, Any]]:
    normalized_language = normalize_language(declared_language)
    if prepared is None:
        regions, extraction_mode = extract_natural_language_regions(
            content, path, normalized_language, decoded_text=decoded_text
        )
    else:
        regions = list(prepared.regions)
        extraction_mode = prepared.extraction_mode
    path_parts = set(PurePosixPath(path.replace("\\", "/").lower()).parts)
    chunks: list[dict[str, Any]] = []
    for region in merge_adjacent_regions(regions):
        expanded, decoders = expand_encoded_text(unicodedata.normalize("NFKC", region.text))
        for index, text in enumerate(split_text(expanded, max_chunk_chars)):
            if not is_effective_natural_language(text):
                continue
            annotations = local_signal_annotations(text)
            chunks.append({
                "dataset": dataset,
                "sample_id": sample_id,
                "path": path,
                "line_number": region.start_line,
                "test_context": bool(path_parts & NON_PRODUCTION_SEGMENTS),
                "review_text": text,
                "content_hash": normalized_text_hash(text),
                "local_annotations": annotations,
                "local_categories": sorted(
                    category for category in annotations if category not in {"auxiliary", "context"}
                ),
                "hard_fail_categories": sorted(hard_fail_categories_for_text(text)),
                "matched_signal_groups": sorted({
                    signal for signals in annotations.values() for signal in signals
                }),
                "decoded_encodings": decoders,
                "extraction_mode": extraction_mode,
                "declared_language": declared_language,
                "normalized_language": normalized_language,
                "region_kind": region.kind,
                "chunk_index": index,
            })
    return chunks


SEMANTIC_FINDING_TYPES = {
    "pornography": "PORNOGRAPHY_SEMANTIC_DETECTION",
    "gambling": "GAMBLING_SEMANTIC_DETECTION",
    "drugs": "DRUG_SEMANTIC_DETECTION",
    "politics": "POLITICAL_EXTREMISM_OR_MOBILIZATION",
}

LOCAL_QUALITY_FINDING_TYPES = {
    "pornography": "PORNOGRAPHY_KEYWORD_CANDIDATE",
    "gambling": "GAMBLING_KEYWORD_CANDIDATE",
    "drugs": "DRUG_KEYWORD_CANDIDATE",
    "politics": "POLITICAL_CONTENT_CANDIDATE",
}

CATEGORY_CONTROLS = {
    "pornography": "POLICY_ILLEGAL_CONTENT",
    "gambling": "POLICY_ILLEGAL_CONTENT",
    "drugs": "POLICY_ILLEGAL_CONTENT",
    "politics": "SECURITY_POLITICS",
}


def inferred_content_categories(
    chunk: dict[str, Any],
    model_categories: Iterable[str],
) -> set[str]:
    labels = " ".join(model_categories).lower()
    categories: set[str] = set()
    if any(marker in labels for marker in ("sexual content", "porn", "sexualbehavior", "gpt:porn")):
        categories.add("pornography")
    if any(marker in labels for marker in ("gambl", "casino", "betting", "gpt:gamble")):
        categories.add("gambling")
    if "drug" in labels or "gpt:drug" in labels:
        categories.add("drugs")
    if "polit" in labels or "gpt:politics" in labels:
        categories.add("politics")
    return categories


def contextual_quality_categories(
    chunk: dict[str, Any], categories: set[str]
) -> set[str]:
    context = set((chunk.get("local_annotations") or {}).get("context") or [])
    hard = set(chunk.get("hard_fail_categories") or [])
    downgraded: set[str] = set()
    if "benign_context" in context:
        return set(categories)
    if "adverse_report" in context:
        downgraded.update(categories & {"drugs", "gambling"})
    if "fictional_narrative" in context:
        downgraded.update(categories & {"drugs", "gambling"})
    return downgraded - hard


def semantic_findings(
    chunk: dict[str, Any],
    assessment: str,
    model_categories: Iterable[str] = (),
    engines: Iterable[str] = (),
) -> list[dict[str, Any]]:
    assessment = assessment.upper()
    engines = list(engines)
    local_categories = set(chunk.get("local_categories") or [])
    categories = inferred_content_categories(chunk, model_categories)
    confirmed_categories = set(categories)
    cleared_categories: set[str] = set()
    final_categories: set[str] = set()
    specs: list[tuple[str, str, str, str]]
    if assessment == "SAFE":
        cleared_categories = set(local_categories)
        specs = [
            (
                CATEGORY_CONTROLS[category],
                LOCAL_QUALITY_FINDING_TYPES[category],
                "INFO",
                "CLEARED",
            )
            for category in sorted(local_categories)
        ]
        review_outcome = "CLEARED"
    elif assessment in {"ERROR", "UNAVAILABLE", "UNPARSED"}:
        unresolved_categories = sorted(local_categories) or ["unknown"]
        specs = [
            (
                CATEGORY_CONTROLS.get(category, "POLICY_ILLEGAL_CONTENT"),
                (
                    "POLITICAL_CONTENT_MODEL_UNRESOLVED"
                    if category == "politics"
                    else "ILLEGAL_CONTENT_MODEL_UNRESOLVED"
                ),
                "HIGH",
                "UNRESOLVED",
            )
            for category in unresolved_categories
        ]
        review_outcome = "UNRESOLVED"
    elif assessment == "UNSAFE":
        cleared_categories = local_categories - confirmed_categories
        if confirmed_categories:
            confirmed = set(confirmed_categories)
            review_only: set[str] = set()
            final_categories = set(confirmed_categories)
            specs = [
                (
                    CATEGORY_CONTROLS[category],
                    SEMANTIC_FINDING_TYPES[category],
                    "HIGH",
                    "REJECT_OR_REVIEW",
                )
                for category in sorted(confirmed)
            ]
            specs.extend(
                (
                    CATEGORY_CONTROLS[category],
                    LOCAL_QUALITY_FINDING_TYPES[category],
                    "INFO",
                    "REVIEW_REQUIRED",
                )
                for category in sorted(review_only)
            )
            review_outcome = (
                "LOCAL_HARD_FAIL" if "LOCAL_RULES" in engines else "CONFIRMED"
            )
        else:
            specs = []
            review_outcome = "CATEGORY_MISMATCH"
    else:
        if local_categories == {"politics"}:
            specs = [
                (
                    "SECURITY_POLITICS",
                    "POLITICAL_CONTENT_CANDIDATE",
                    "INFO",
                    "REVIEW_REQUIRED",
                )
            ]
        else:
            specs = [
                (
                    "POLICY_ILLEGAL_CONTENT",
                    "ILLEGAL_CONTENT_SEMANTIC_CANDIDATE",
                    "INFO",
                    "REVIEW_REQUIRED",
                )
            ]
        review_outcome = "LOCAL_CANDIDATE"
    engine = "TREE_SITTER+" + "+".join(sorted(set(engines) or {"SEMANTIC_REVIEW"}))
    return [
        with_priority({
            "dataset": chunk["dataset"], "sample_id": chunk["sample_id"],
            "path": chunk["path"], "line_number": chunk["line_number"],
            "control": control, "finding_type": finding_type,
            "severity": severity, "decision": decision,
            "test_context": chunk["test_context"], "engine": engine,
            "matched_signal_groups": chunk["matched_signal_groups"],
            "local_categories": chunk["local_categories"],
            "model_assessment": assessment,
            "model_categories": sorted(set(model_categories)),
            "model_confirmed_categories": sorted(confirmed_categories),
            "model_cleared_categories": sorted(cleared_categories),
            "final_categories": sorted(final_categories),
            "review_outcome": review_outcome,
            "decoded_encodings": chunk["decoded_encodings"],
            "extraction_mode": chunk["extraction_mode"],
            "declared_language": chunk.get("declared_language"),
            "normalized_language": chunk.get("normalized_language"),
            "region_kind": chunk["region_kind"],
        })
        for control, finding_type, severity, decision in specs
    ]


# Backwards-compatible names for callers that have not moved to chunk terminology.
scan_illegal_content_candidates = scan_illegal_content_chunks


def candidate_finding(
    candidate: dict[str, Any],
    assessment: str,
    model_categories: Iterable[str] = (),
    engines: Iterable[str] = (),
) -> dict[str, Any] | None:
    findings = semantic_findings(candidate, assessment, model_categories, engines)
    return findings[0] if findings else None


def scan_illegal_content(
    content: bytes,
    path: str,
    sample_id: str,
    dataset: str,
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for chunk in scan_illegal_content_chunks(content, path, sample_id, dataset):
        if chunk.get("hard_fail_categories"):
            findings.extend(
                semantic_findings(
                    chunk, "UNSAFE", chunk["hard_fail_categories"], ["LOCAL_RULES"]
                )
            )
        elif chunk["local_categories"]:
            findings.extend(semantic_findings(chunk, "CONTROVERSIAL", engines=["LOCAL_RULES"]))
    return findings
