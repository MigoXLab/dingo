"""G02-01 secret / G02-02 PII detection rules.

Kept deliberately self-contained (stdlib only; phonenumbers optional) so the
Spark chain can ship it via addPyFile next to validate_records.py.  Without
phonenumbers, Chinese mobiles fall back to a regex check and international
numbers are skipped.  Findings carry kind + line + sha256 only - never the
matched value - so report tooling never needs redaction.
"""

from __future__ import annotations
import hashlib
import math
import re
from collections import Counter
from datetime import date
from pathlib import PurePosixPath
from typing import Any

try:  # optional dependency
    import phonenumbers  # type: ignore
except ImportError:  # pragma: no cover - depends on runtime env
    phonenumbers = None


def _hash_value(value: str | bytes) -> str:
    raw = value if isinstance(value, bytes) else value.encode("utf-8", "ignore")
    return hashlib.sha256(raw).hexdigest()


# ---------------------------------------------------------------------------
# G02-01 secret battery
# ---------------------------------------------------------------------------

PLACEHOLDER = re.compile(
    r"(?i)(actualkeyshouldgohere|example|sample|dummy|fake|test|changeme|change_me|"
    r"replace|your[_-]|x{4,}|abcdef|123456|password|secret|token|none|null|localhost|"
    r"\$\{|<[^>]+>|\*{3})"
)

HIGH_CONFIDENCE_PATTERNS = {
    "PEM_PRIVATE_KEY": re.compile(rb"-----BEGIN (?:RSA |EC |DSA |OPENSSH )?PRIVATE KEY-----"),
    "AWS_ACCESS_KEY": re.compile(rb"(?<![A-Z0-9])(?:AKIA|ASIA)[A-Z0-9]{16}(?![A-Z0-9])"),
    "GITHUB_TOKEN": re.compile(rb"(?<![A-Za-z0-9_])(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,255}(?![A-Za-z0-9_])"),
    "GITLAB_TOKEN": re.compile(rb"(?<![A-Za-z0-9_-])glpat-[A-Za-z0-9_-]{20,}(?![A-Za-z0-9_-])"),
    "OPENAI_API_KEY": re.compile(rb"(?<![A-Za-z0-9_-])sk-(?:proj-)?[A-Za-z0-9_-]{20,}(?![A-Za-z0-9_-])"),
    "SLACK_TOKEN": re.compile(rb"(?<![A-Za-z0-9-])xox[baprs]-[A-Za-z0-9-]{10,}(?![A-Za-z0-9-])"),
    "STRIPE_LIVE_KEY": re.compile(rb"(?<![A-Za-z0-9_])sk_live_[A-Za-z0-9]{20,}(?![A-Za-z0-9_])"),
    "GOOGLE_API_KEY": re.compile(rb"(?<![A-Za-z0-9_-])AIza[0-9A-Za-z_-]{35}(?![A-Za-z0-9_-])"),
    "KUBECONFIG_TOKEN": re.compile(rb"(?im)^\s*(?:access-)?token\s*:\s*[A-Za-z0-9._~+/-]{40,}\s*$"),
    "CREDENTIAL_URL": re.compile(rb"(?i)\b(?:https?|postgres(?:ql)?|pgsql|mysql|mongodb(?:\+srv)?|redis|amqps?|wss?|psql)://(?!mailto:)[^\s/:@{}]{1,64}:[^\s/@{}]{3,128}@"),
    "OPENVPN_STATIC_KEY": re.compile(rb"-----BEGIN OpenVPN Static key V1-----"),
    "FCM_SERVER_KEY": re.compile(rb"(?<![A-Za-z0-9_-])AAAA[A-Za-z0-9_-]{6,}:APA91b[A-Za-z0-9_-]{20,}(?![A-Za-z0-9_-])"),
    "JWT_TOKEN": re.compile(rb"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}(?![A-Za-z0-9_-])"),
    "SLACK_WEBHOOK_URL": re.compile(rb"(?i)hooks\.slack\.com/services/[A-Za-z0-9/_-]{20,}"),
    # 加密钱包地址（确定性格式，误报率低）
    "ETH_ADDRESS": re.compile(rb"(?<![A-Za-z0-9])0x[a-fA-F0-9]{40}(?![A-Za-z0-9])"),
    "BTC_ADDRESS": re.compile(rb"(?<![A-Za-z0-9])(?:bc1[a-z0-9]{39,59}|[13][a-km-zA-HJ-NP-Z1-9]{25,34})(?![A-Za-z0-9])"),
}

KEYSTORE_EXTENSIONS = frozenset({".jks", ".keystore", ".p12", ".pfx"})

ASSIGNMENT = re.compile(
    r'''(?im)^[ \t]*(?:export[ \t]+)?([A-Z0-9_.-]*(?:API[_-]?KEY|API[_-]?SECRET|ACCESS[_-]?TOKEN|AUTH[_-]?TOKEN|CLIENT[_-]?SECRET|SECRET[_-]?KEY|PASSWORD|PASSWD|PWD)[A-Z0-9_.-]*)[ \t]*[:=][ \t]*(?:"([^"\r\n]{1,300})"|'([^'\r\n]{1,300})'|([^\s#,;]{1,300}))'''
)
PASSWORD_KEY = re.compile(r"(?i)(?:^|[_.-])(?:password|passwd|pwd)(?:$|[_.-])")
PAYMENT_CREDENTIAL_ASSIGNMENT = re.compile(
    r"""(?im)^.*?\b(?P<key>PARTNER|MERCHANT[_-]?ID|MCH[_-]?ID|PAYMENT[_-]?KEY|PAY[_-]?KEY|SIGN[_-]?KEY|API[_-]?KEY|KEY)\s*=\s*["'](?P<value>[^"'\r\n]{6,128})["']"""
)
PAYMENT_CONTEXT = re.compile(
    r"(?i)tenpay|wechat(?:pay)?|weixin|alipay|payment|merchant|支付|商户"
)

INDIRECT_SECRET_REFERENCE = re.compile(
    r'''(?ix)^(?:
        \$\{?[A-Z_][A-Z0-9_]*\}? |
        %[A-Z_][A-Z0-9_]*% |
        \{\{.* |
        (?:process\.env|os\.environ|os\.getenv)\b.* |
    (?:environ\.get|(?:project\.)?findProperty|getProperty)\s*\([^\r\n]* |
    [A-Za-z_]\w*\s*\[[^\]\r\n]+\].* |
    [A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*\.(?:Password|Text|Value)\b.* |
        (?:env|file|ref|secret|vault):(?:/{0,2}).+ |
        /run/secrets/.+ |
        !secret(?:\b.*)?
    )$'''
)
NON_SECRET_LITERAL_VALUES = frozenset({"false", "none", "null", "true"})

CREDENTIAL_ASSIGNMENT_QUOTED = re.compile(
    r"(?i)\b(passwo?r?d|passwd|pwd|api[_\-]?key|apikey|secret|token|credential)[_\-]?(?:key)?"
    r"['\"]?\s*[:=]{1,2}>?\s*(?:\"([^\"\n]{0,200})\"|'([^'\n]{0,200})')"
)
CREDENTIAL_ASSIGNMENT_BARE = re.compile(
    r"(?im)^[ \t]*(?:export[ \t]+)?[$]?[:\-]?[ \t]*(?:[A-Za-z][A-Za-z0-9]{0,23}[._\-]){0,3}"
    r"(passwo?r?d|passwd|pwd|api[_\-]?key|apikey|secret|token|credential)[_\-]?(?:key)?"
    r"\b['\"]?[ \t]*[:=]{1,2}>?[ \t]*([^\s,;)}\]#'\"\\=]+)"
)
ADO_CREDENTIAL_LINE = re.compile(
    r"(?im)^.*(server|data source|host|database)\s*=.*\b(pwd|passwd|password)\s*[=:]\s*([^\s;'\"]{3,}).*$"
)
USER_PASSWORD_LINE = re.compile(
    r"(?im)^.*\buser(?:name)?\s*[=:]\s*\S+.*\bpasswo?r?d\s*:?\s*[=:]\s*([^\s;'\"]{3,}).*$"
)
URL_CREDENTIAL_PARAM = re.compile(
    r"(?i)[?&][a-z0-9_.\-]*(?:token|key|secret|password|passwd|pwd)=([A-Za-z0-9_\-]{20,})"
)
DOCKER_ENV_CREDENTIAL = re.compile(
    r"(?i)(?:^|[ \t])[-]-?e(?:nv)?[ \t]+(?:[A-Z0-9_]*_)?"
    r"(PASSWO?R?D|PASSWD|PWD|SECRET|TOKEN|API_?KEY)[A-Z0-9_]*=([^\s\"\']{6,})"
)
# code_validator v13 R5: connection-string credentials are secrets even with
# weak concrete values; placeholders and artifacts stay excluded (R4).
JDBC_URL_USERINFO = re.compile(
    r"(?i)\bjdbc:[a-z0-9:+.-]{1,40}(?:://|:thin:|:)"
    r"[^/\s:@?\"']{1,64}[:/]([^\s/@?\"']{2,64})@"
)
JDBC_URL_PASSWORD_PARAM = re.compile(
    r"(?i)\bjdbc:[^\r\n]*?[?&;](?:password|pwd)=([^&;\s\"'#]{2,64})"
)
SAP_JCO_PASSWORD = re.compile(
    r"(?im)^[ \t]*(?:export[ \t]+)?jco[._-][a-z0-9_.-]*"
    r"(?:passwd|password|pwd)[a-z0-9_.-]*\s*[:=]{1,2}>?\s*([^\s,;}\"']+)"
)

CREDENTIAL_VALUE_SKIP_PREFIX = re.compile(
    r"(?i)^(\$\{?\{?\{?secrets\.|process\.env|os\.environ|getenv|environ|"
    r"\$\{?\{?env\.|ENV\.|config\.get|settings\.|config\.|"
    r"\$|<|`|\{|%|\*|none|null|"
    r"undefined|#\{|\{\{|xxx+|your|placeholder|changeme|change-me|example|insert|todo|tbd|"
    r"replace|secret_here|add_your|\.\.\.|\\)"
)
# 清洗管线的掩码占位符（pii_detector mask_spans 产物）——不是真凭据
# 管线格式：f"[{entity}]"，共 33 种实体（conf/rules.py 全量盘点）
MASK_PLACEHOLDER_RE = re.compile(
    r"(?i)\[(?:PASSWORD|EMAIL|PHONE|SSN|ID_CARD|CREDIT_CARD|IP|NAME|ADDRESS"
    r"|ABA_ROUTING|API_KEY|AUTHORIZATION|AUTH_URL|BANK_ACCOUNT|CLOUD_TOKEN"
    r"|COOKIE|CRYPTO_ADDRESS|CVV|DB_CONNECTION|DRIVER_LICENSE|IBAN"
    r"|ID_CARD_CN|ID_CARD_ES|ID_CARD_IN|IMEI|IP_V4|IP_V6|JWT|MAC"
    r"|MEDICAL_LICENSE|PASSPORT_CN|PASSWORD_HASH|PERSON_NAME|PRIVATE_KEY"
    r"|TAX_ID_CN|TAX_ID_IN|TAX_ID_US)[\w_]*\]"
    r"|<(?:password|email|phone|ssn|id_card|credit_card|ip|name)[\w_]*>"
    r"|\{(?:PASSWORD|EMAIL|PHONE|SSN|ID|CARD|IP|NAME)[\w_]*\}"
    r"|«(?:password|email|id|name|ip)»"
    r"|\[REDACTED[\w_]*\]"
    r"|\[MASKED[\w_]*\]"
)

CREDENTIAL_SELF_REFERENCE_VALUES = frozenset({
    "password", "passwords", "passwd", "pwd", "secret", "secrets", "token", "tokens",
    "key", "keys", "apikey", "value", "name", "type", "id", "username", "user",
    "login", "pass", "none", "parameters",
})
PASSWORD_PLACEHOLDER_VALUES = frozenset({
    "test", "1234", "123456", "123", "1234567ab", "654321", "secret", "admin",
    "android", "passw0rd", "s3cret", "testtest", "phrase", "s0-d", "reader1", "121",
    "muletest1", "administrator", "*password*", "password",
})

CONFIG_CONTEXT_SUFFIXES = frozenset({
    ".cfg", ".conf", ".env", ".gradle", ".ini", ".json", ".kts",
    ".properties", ".yaml", ".yml",
})
CONFIG_CONTEXT_MARKERS = (".env", "config", "setting", "credential", "secret")


def entropy(value: str) -> float:
    counts = Counter(value)
    length = len(value)
    if not length:
        return 0.0
    return -sum((count / length) * math.log2(count / length) for count in counts.values())


def is_indirect_secret_reference(value: str) -> bool:
    normalized = value.strip().strip("\"'").strip()
    return (
        not normalized
        or normalized.lower() in NON_SECRET_LITERAL_VALUES
        or bool(INDIRECT_SECRET_REFERENCE.fullmatch(normalized))
    )


def credential_value_artifact(value: str) -> str | None:
    if not re.search(r"[A-Za-z0-9]", value):
        return "SYMBOL_ONLY"
    if len(set(value)) == 1:
        return "REPEATED_CHARACTER"
    if re.search(r"\$\{?[A-Za-z_(]|\$\(", value):
        return "VARIABLE_REFERENCE"
    # 清洗管线的掩码占位符（[PASSWORD]/<email> 等）不是真凭据
    if MASK_PLACEHOLDER_RE.fullmatch(value.strip()):
        return "MASK_PLACEHOLDER"
    if sum(1 for ch in value if "\u4e00" <= ch <= "\u9fff") >= 6:
        return "CJK_COPY_TEXT"
    if value.lower().strip(":*_.-") in CREDENTIAL_SELF_REFERENCE_VALUES:
        return "KEY_SELF_REFERENCE"
    return None


def looks_like_code_reference(value: str) -> bool:
    return bool(re.search(r"[.()\[\]_]", value)) or any(
        ch.isupper() for ch in value[1:]
    )


def hardcoded_credential_verdict(
    key: str, value: str, quoted: bool, *, r5: bool = False
) -> str | None:
    """Return 'password' or 'api_key' when the value is a real literal credential.

    r5 marks connection-credential channels (jdbc / SAP JCo) where the v13 gold
    standard treats any concrete non-placeholder value as a review candidate,
    even below the normal password length bar.
    """
    normalized = value.strip()
    if not normalized or is_indirect_secret_reference(normalized):
        return None
    if CREDENTIAL_VALUE_SKIP_PREFIX.match(normalized):
        return None
    if credential_value_artifact(normalized):
        return None
    if not quoted and looks_like_code_reference(normalized):
        return None
    lowered_key = key.lower()
    if "passwo" in lowered_key or "passwd" in lowered_key or lowered_key.endswith("pwd"):
        if normalized.lower() in PASSWORD_PLACEHOLDER_VALUES:
            return None
        if len(normalized) >= 8 and not normalized.isdigit():
            return "password"
        if r5 and not normalized.isdigit():
            return "password"
        return None
    if len(normalized) >= 16:
        return "api_key"
    return None


def credential_assignment_candidates(text: str) -> list[tuple[str, str, bool, int, bool]]:
    """(key, value, quoted, position, r5) tuples from the generic channels."""
    hits: list[tuple[str, str, bool, int, bool]] = []
    for match in list(CREDENTIAL_ASSIGNMENT_QUOTED.finditer(text))[:80]:
        hits.append((match.group(1), match.group(2) or match.group(3) or "", True, match.start(), False))
    for match in list(CREDENTIAL_ASSIGNMENT_BARE.finditer(text))[:80]:
        hits.append((match.group(1), match.group(2), False, match.start(), False))
    for match in list(ADO_CREDENTIAL_LINE.finditer(text))[:10]:
        hits.append((match.group(2), match.group(3), False, match.start(), False))
    for match in list(USER_PASSWORD_LINE.finditer(text))[:10]:
        hits.append(("password", match.group(1), False, match.start(), False))
    for match in list(URL_CREDENTIAL_PARAM.finditer(text))[:10]:
        hits.append(("token", match.group(1), True, match.start(), False))
    for match in list(DOCKER_ENV_CREDENTIAL.finditer(text))[:10]:
        family = "password" if "PASS" in match.group(1) or match.group(1) == "PWD" else "api_key"
        # Shell `-e NAME=value` passes a concrete literal even when unquoted.
        # Mixed-case values are not Python-style code references here.
        hits.append((family, match.group(2), True, match.start(), False))
    for match in list(JDBC_URL_USERINFO.finditer(text))[:10]:
        hits.append(("password", match.group(1), True, match.start(), True))
    for match in list(JDBC_URL_PASSWORD_PARAM.finditer(text))[:10]:
        hits.append(("password", match.group(1), True, match.start(), True))
    for match in list(SAP_JCO_PASSWORD.finditer(text))[:10]:
        hits.append(("password", match.group(1), True, match.start(), True))
    return hits


def is_firebase_public_client_context(raw: bytes, start: int, end: int) -> bool:
    # 调用方传的是 UTF-8 字节串与字节偏移（scan_secret 内部按 bytes 匹配），
    # 窗口按字节切再解码，避免 str/bytes 混用导致 TypeError。
    window = raw[max(0, start - 1200):min(len(raw), end + 1200)].decode("utf-8", "ignore").lower()
    window = re.sub(r"[_-]", "", window)
    markers = ("authdomain", "projectid", "storagebucket", "messagingsenderid", "appid")
    return sum(marker in window for marker in markers) >= 2


# vendor 命中的上下文守卫（2026-11-18 基准全量复核 254 条驱动,secret_leak 误报 70%→目标 <30%）
# - BTC legacy 对"纯 hex/纯数字 ID"同形(数据库id/uuid/sha 片段),bc1 bech32 无此问题
_BTC_PURE_HEX = re.compile(rb"^[0-9a-fA-F]+$")
_BTC_NOISE_AROUND = re.compile(rb"(\.jpg|\.png|\.html|\.css|\.webp)[\"'?]|[/=_]$")
_BTC_NOISE_BEFORE = re.compile(rb"[/=_]$|[?&](?:search|id|file_id)=")
# ETH 已知哨兵/全同字符假地址(0x0000.. / 0x1111.. / 0xAAAA.. / 0xbbbb..)
_ETH_SENTINEL = re.compile(rb"^0x(?:(.)\1{39}|0{40}|[fF]{40})$")
_ETH_GPG_CONTEXT = re.compile(rb"(?i)keyserver|pgp|gpg")
# 公开合约上下文（2026-11-19 双向同步复核）：chainId/ABI/编译器元数据/
# 验证合约注释头(//Address: + //Contract name:)里的地址是链上公开数据，
# 非个人钱包——2092 金标上清 228 条负例复核、零正例损失
_CRYPTO_PUBLIC_CONTEXT = re.compile(
    rb"(?i)(chain[_ ]?id|\"abi\"|compiler|//\s*address|#\s*address|\*\s*address"
    rb"|contract[_ ]?(?:name|address)|token[_ ]?address|etherscan|balance:"
    rb"|pragma\s+solidity|deployed\s+to|token\s+contract|\bmint\s*\()"
)
_BENIGN_INSTALLER_LINE = re.compile(
    rb"(?i)rustup|brew\.sh|keyserver\.ubuntu\.com|apt-key|docker\.com|github\.com/([\w.-]+)/([\w.-]+)/releases"
)


def vendor_context_suppressed(finding_type: str, raw: bytes, match) -> bool:
    """vendor 强格式命中后的文本上下文二次确认。"""

    value = match.group(0)
    start, end = match.start(), match.end()
    if finding_type == "BTC_ADDRESS" and value.startswith(b"bc1") is False:
        body = value[1:]
        if _BTC_PURE_HEX.match(body):
            return True  # 纯 hex 长 ID(数据库/uuid/sha),非 base58 地址
        if _CRYPTO_PUBLIC_CONTEXT.search(raw[max(0, start - 200):end + 200]):
            return True  # 公开合约元数据/验证头
        if _BTC_NOISE_AROUND.search(raw[end:end + 8]) or _BTC_NOISE_BEFORE.search(raw[max(0, start - 16):start + 1]):
            return True  # URL 路径/查询参数/文件名片段
        if len(set(body)) <= 3:
            return True  # 111111…/1a1a1a… 类测试串
        if raw[max(0, start - 8):start].endswith((b"sha256-", b"sha256:", b"hash=", b'"sha256')):
            return True  # nix/sri 哈希串(base58 字符集与 hex+base64 符号重叠)
    if finding_type == "ETH_ADDRESS":
        if _ETH_SENTINEL.match(value):
            return True  # 全零/全同字符哨兵地址
        if _CRYPTO_PUBLIC_CONTEXT.search(raw[max(0, start - 200):end + 200]):
            return True  # 公开合约元数据/验证头(链上公开数据,非个人钱包)
        line_start = raw.rfind(b"\n", 0, start) + 1
        line = raw[line_start:raw.find(b"\n", end) if raw.find(b"\n", end) != -1 else len(raw)]
        if _ETH_GPG_CONTEXT.search(line):
            return True  # GPG 指纹(0x + 40hex 与 ETH 同形)
    if finding_type == "PEM_PRIVATE_KEY":
        # 只有 BEGIN 头、无真实 body(base64 ≥60 字符行)→ 文档教学/占位串/replace() 代码。
        # 真 PEM 的 body 紧跟换行;占位/文档场景里 BEGIN 后是 '、"、.、… 或直接 END。
        window = raw[end:end + 256]
        first = window.lstrip(b"\r\n")[:64]
        if not re.match(rb"[A-Za-z0-9+/]{40,}", first):
            return True
    if finding_type == "CREDENTIAL_URL":
        tail = raw[end:end + 160]
        head_w = raw[max(0, start - 64):end + 160]
        if b"X-Amz-Signature" in head_w:
            return True  # S3 presigned URL 的查询签名不是凭据
        pre = raw[max(0, start - 16):start]
        if b"{" in pre or b"os.getenv" in tail or b"${" in tail:
            return True  # f-string/env 占位(user:{DB_PASS}@)
        # userinfo 段含 {…} 模板(os.getenv/变量插值)非真凭据
        userinfo = value.split(b"://", 1)[-1].rsplit(b"@", 1)[0]
        if b"{" in userinfo or b"%" in userinfo or b"$" in userinfo:
            return True
        seg = raw[max(0, start - 96):end + 96]
        if re.search(rb"(?i)(localhost|127\.0\.0\.1)", seg) and re.search(
            rb"(?i)(admin:admin|guest:guest|user:pass(word)?|:passwd@|badbank)", seg
        ):
            return True  # 文档示例默认口令对
    return False


def scan_secret(text: str, file_name: str = "") -> list[dict[str, Any]]:
    """G02-01 candidate findings: {kind, line, sha} — never the value itself."""
    findings: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    raw = text.encode("utf-8", "ignore")
    lowered_name = file_name.replace("\\", "/").lower()

    def add(kind: str, line: int, value: str | bytes) -> None:
        sha = _hash_value(value)
        identity = (kind, sha)
        if identity in seen:
            return
        seen.add(identity)
        findings.append({"kind": kind, "line": line, "sha": sha})

    def line_at(position: int) -> int:
        return text.count("\n", 0, position) + 1

    if PurePosixPath(lowered_name).suffix in KEYSTORE_EXTENSIONS:
        add("keystore_material", 1, file_name.encode("utf-8", "ignore"))

    for finding_type, pattern in HIGH_CONFIDENCE_PATTERNS.items():
        for match in pattern.finditer(raw):
            value = match.group(0)
            decoded = value.decode("utf-8", "ignore")
            effective_type = finding_type
            if finding_type == "GOOGLE_API_KEY" and is_firebase_public_client_context(
                raw, match.start(), match.end()
            ):
                effective_type = "GOOGLE_API_KEY_PUBLIC_CLIENT"
            placeholder_value = (
                decoded.split(":", 1)[-1].strip()
                if finding_type == "KUBECONFIG_TOKEN"
                else decoded
            )
            if PLACEHOLDER.search(placeholder_value):
                continue
            if vendor_context_suppressed(finding_type, raw, match):
                continue
            # vendor tokens are ASCII; newline bytes are single-byte in UTF-8,
            # so counting them over the byte prefix gives the true line number
            add(
                f"vendor:{effective_type.lower()}",
                raw.count(b"\n", 0, match.start()) + 1,
                value,
            )

    if PAYMENT_CONTEXT.search(lowered_name) or PAYMENT_CONTEXT.search(text):
        for match in PAYMENT_CREDENTIAL_ASSIGNMENT.finditer(text):
            value = match.group("value")
            if PLACEHOLDER.search(value) or is_indirect_secret_reference(value):
                continue
            # 模板/绑定键不是支付密钥（Vue :key= / XAML x:Key / fmt:message key /
            # JS 表达式含点号；2026-11-13 复核 7 条全误报的根因）
            if "." in value or text[max(0, match.start() - 2):match.start()].lstrip() in (":", "x:"):
                continue
            # Firebase push ID（- 开头 20+ base62）与示例 merchant 号
            if re.match(r"-[A-Za-z0-9]{20,}$", value) or re.match(r"(?i)^merchant[_-]?\d{2,4}$", value):
                continue
            normalized_key = match.group("key").upper().replace("-", "_")
            is_partner = normalized_key in {"PARTNER", "MERCHANT_ID", "MCH_ID"}
            if not is_partner and len(value) < 16:
                continue
            add(
                "payment_partner_id" if is_partner else "payment_secret",
                line_at(match.start("value")),
                value,
            )

    config_context = (
        PurePosixPath(lowered_name).suffix in CONFIG_CONTEXT_SUFFIXES
        or any(marker in lowered_name for marker in CONFIG_CONTEXT_MARKERS)
    )
    seen_credential_values: set[tuple[str, str]] = set()
    if config_context:
        for match in ASSIGNMENT.finditer(text):
            key, double_quoted, single_quoted, unquoted = match.groups()
            value = double_quoted or single_quoted or unquoted
            if PASSWORD_KEY.search(key) and not is_indirect_secret_reference(value):
                # 掩码占位符/验证规则/自引用不是口令（2026-11-13 复核 ~40 条误报根因：
                # [PASSWORD]/<PASSWORD> 值走了 password 分支而该分支原先不查占位符）
                if PLACEHOLDER.search(value) or _mask_placeholder_value(value):
                    continue
                if _validation_rule_value(value) or value.strip().lower() == key.strip().lower():
                    continue
                identity = ("password", _hash_value(value))
                if identity in seen_credential_values:
                    continue
                seen_credential_values.add(identity)
                add(
                    "short_fixed_password" if len(value) < 12 else "hardcoded_password",
                    line_at(match.start()),
                    value,
                )
                continue
            if PLACEHOLDER.search(value) or len(value) < 12 or entropy(value) < 3.0:
                continue
            identity = ("api_key", _hash_value(value))
            if identity in seen_credential_values:
                continue
            seen_credential_values.add(identity)
            add("high_entropy_assignment", line_at(match.start()), value)

    for key, value, quoted, position, r5 in credential_assignment_candidates(text):
        verdict = hardcoded_credential_verdict(key, value, quoted, r5=r5)
        if verdict not in {"password", "api_key"}:
            continue
        normalized = value.strip()
        # 掩码占位符/验证规则值不是凭据（Laravel 'password'=>'required|string|min:6'）
        if _mask_placeholder_value(normalized) or _validation_rule_value(normalized):
            continue
        if normalized.lower() == key.strip().lower():
            continue
        identity = (verdict, _hash_value(normalized))
        if identity in seen_credential_values:
            continue
        seen_credential_values.add(identity)
        if verdict == "password":
            kind = "short_fixed_password" if len(normalized) < 12 else "hardcoded_password"
        else:
            kind = "hardcoded_api_key"
        add(kind, line_at(position), normalized)

    return findings


# ---------------------------------------------------------------------------
# G02-02 PII battery
# ---------------------------------------------------------------------------

CHINESE_ID = re.compile(
    r"(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[0-9Xx](?!\d)"
)
VALID_CHINESE_ID_PROVINCES = frozenset({
    "11", "12", "13", "14", "15", "21", "22", "23", "31", "32", "33",
    "34", "35", "36", "37", "41", "42", "43", "44", "45", "46", "50",
    "51", "52", "53", "54", "61", "62", "63", "64", "65", "71", "81",
    "82", "91",
})
CHINESE_MOBILE = re.compile(r"(?<!\d)(?:\+?86[- ]?)?1[3-9]\d{9}(?!\d)")
INTERNATIONAL_PHONE = re.compile(r"(?<![\w\d])\+(?:\d[\s().-]?){7,14}\d(?!\d)")
EMAIL_ADDRESS = re.compile(
    r"(?i)(?<![A-Z0-9._%+-])[A-Z0-9._%+-]{1,64}@(?:[A-Z0-9-]{1,63}\.)+[A-Z]{2,24}(?![A-Z0-9._%+-])"
)
BANK_CARD = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")

KNOWN_DEMO_PHONES = frozenset({"13800138000", "13800138123"})


def _mask_placeholder_value(value: str) -> bool:
    """清洗管线掩码占位符（[PASSWORD]/<PASSWORD>/{PASSWORD}）作为值出现时不是凭据。"""
    return bool(re.fullmatch(r"[\[<{]+[A-Z_]+[>\]}]*", value.strip()))


def _validation_rule_value(value: str) -> bool:
    """表单验证规则值（required|string|min:6 / confirmed 等）不是口令。"""
    v = value.strip()
    return bool(re.match(r"(?i)^(required|confirmed|nullable|sometimes|string|min:|max:|current_password)", v))


def is_demo_phone(value: str) -> bool:
    digits = re.sub(r"\D", "", value)
    if digits.startswith("86") and len(digits) > 11:
        digits = digits[2:]
    if digits in KNOWN_DEMO_PHONES:
        return True
    payload = digits[-8:]
    if payload == "12345678" or (len(payload) == 8 and len(set(payload)) == 1):
        return True
    # 北美 555 交换段（影视/文档保留号，2026-11-13 复核）
    if re.fullmatch(r"1?\d{10}", digits) and digits[-7:-4] == "555":
        return True
    # 顺序号演示形态（+91-1234567890 等）
    if digits.endswith("1234567890") or digits.endswith("123456789"):
        return True
    return False


def valid_phone_number(value: str, *, region: str | None = None) -> bool:
    if phonenumbers is None:
        digits = re.sub(r"\D", "", value)
        return region == "CN" and bool(re.fullmatch(r"(?:86)?1[3-9]\d{9}", digits))
    try:
        number = phonenumbers.parse(value, region)
    except phonenumbers.NumberParseException:
        return False
    return phonenumbers.is_possible_number(number) and phonenumbers.is_valid_number(number)


PHONE_CONTEXT = re.compile(
    r"(?i)\b(phone|mobile|telephone|tel|contact|call|sms|whatsapp|signal)\b|"
    r"(?:手机|手机号|电话|联系电话|联系方式|短信|致电)"
)
NUMERIC_NOISE_CONTEXT = re.compile(
    r"(?i)\b(timestamp|epoch|unix[_ -]?time|nanoseconds?|milliseconds?|"
    r"sha(?:1|224|256|384|512)?|md5|checksum|digest|hash|integrity|"
    r"version|revision|commit|build|artifact|sequence|offset|size|length|"
    r"snowflake[_ -]?id)\b"
)
BANK_CARD_STRONG_CONTEXT = re.compile(
    r"(?i)\b(card|credit|debit|visa|mastercard|master card|amex|american express|"
    r"payment|pay|billing|checkout|银行卡|卡号|信用卡|借记卡|支付|付款|账单)\b"
)
BANK_CARD_NOISE_CONTEXT = re.compile(
    r"(?i)\b(sha256|sha512|sha1|md5|checksum|digest|hash|integrity|lockfile|"
    r"version|revision|commit|patch|diff|build|artifact|package|"
    r"imei|iccid|isbn|serial(?:[_-]?(?:no|number))?|"
    r"tracking(?:[_-]?(?:no|number))?|"
    r"gtin|upc|ean|序列号|订单号|流水号)\b"
)
KNOWN_TEST_PAYMENT_NUMBERS = frozenset({
    "30569309025904",
    "378282246310005",
    "4111111111111111",
    "4242424242424242",
    "5555555555554444",
    "6011111111111117",
})

PLACEHOLDER_EMAIL_DOMAINS = {
    "example.com", "example.org", "example.net", "test.com", "localhost",
    "domain.com", "yourdomain.com", "email.com", "sample.com",
    # 2026-11-13 全量复核补充（文档/课程示例域）
    "foo.com", "bar.com", "example.test", "bedrijf.nl", "practice.org",
    "acme.local", "lms.local", "company.com", "someproxy.com",
}
# 角色/基础设施域名（语言团队、邮件列表、课程服务器、wargame 主机等）
ROLE_INFRA_EMAIL_DOMAINS = (
    "li.org",            # LL@li.org 翻译基础设施语言团队地址
    "pause.perl.org",    # Perl 邮件列表
    "gitee.com",         # 平台 noreply
    "git.amazon.com",    # 内部 git 协议地址
)
ROLE_INFRA_EMAIL_SUFFIXES = (
    ".overthewire.org", ".harmonylists.io", ".42.us.org", "ieng6.ucsd.edu",
)
# 形如文件名/语言标识符的"域"（@2x.png / x.js / x.md / this@X.client 等）
EMAIL_FILENAME_TLDS = (
    ".png", ".jpg", ".jpeg", ".gif", ".svg", ".js", ".ts", ".tsx", ".jsx",
    ".md", ".so", ".client", ".example", ".local", ".test",
)
# 语言语法里的 this@/self@ 标签（Kotlin/Gradle label）
EMAIL_SYNTAX_LOCALPARTS = frozenset({"this", "self", "super", "base"})
EMAIL_ROLE_MAILBOX_SUBSTRINGS = (
    "webmaster", "webadmin", "noreply", "donotreply", "subscribe", "announce",
    "marketing", "licens", "support", "contactus", "apihelp", "notifications",
    "postmaster", "coordinator", "coreteam", "bounce", "mailinglist",
)
EMAIL_ROLE_MAILBOX_TOKENS = frozenset({
    "info", "contact", "sales", "help", "legal", "admin", "dev", "team", "office",
    "service", "bugs", "bug", "root", "actions", "jenkins", "datashare",
    "ossdev", "security", "workers", "users", "user", "sympa",
    "hello", "hi", "mail", "email", "feedback", "helpdesk", "privacy", "abuse",
    "noc", "sysadmin", "hostmaster", "maintainer", "maintainers", "enquiries",
    "enquiry", "inquiries", "inquiry", "careers", "jobs", "billing", "accounts",
    "press", "unsubscribe",
})
EMAIL_MAILING_LIST_SUFFIXES = ("@googlegroups.com", "@users.noreply.github.com")
EMAIL_DB_HOST_SUFFIXES = (
    ".mlab.com", ".mongolab.com", ".mongodb.net",
    ".rds.amazonaws.com", ".cache.amazonaws.com", ".cos.ap-",
)
EMAIL_GITHUB_PROTOCOL_ADDRESS = "git@github.com"
EMAIL_SYNTHETIC_PERSON_LOCALPARTS = frozenset({
    "ethan", "jacob", "mason", "liam", "william", "james", "alexander",
})
EMAIL_SYNTHETIC_CORP_DOMAINS = frozenset({
    "gmail", "google", "apple", "microsoft", "amazon", "facebook", "twitter", "yahoo",
})
URL_USERINFO = re.compile(r"(?i)(?<=://)[^/\s@\"]+@")


def valid_chinese_id(value: str) -> bool:
    normalized = value.upper()
    if not CHINESE_ID.fullmatch(normalized) or normalized[:2] not in VALID_CHINESE_ID_PROVINCES:
        return False
    if normalized[2:6] == "0000" or normalized[14:17] == "000":
        return False
    try:
        birthday = date(int(normalized[6:10]), int(normalized[10:12]), int(normalized[12:14]))
    except ValueError:
        return False
    if birthday > date.today():
        return False
    weights = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
    checks = "10X98765432"
    return checks[sum(int(a) * b for a, b in zip(normalized[:17], weights)) % 11] == normalized[-1]


def repeated_or_sequential_digits(digits: str) -> bool:
    if len(set(digits)) == 1 or digits in KNOWN_TEST_PAYMENT_NUMBERS:
        return True
    ascending = "012345678901234567890123456789"
    descending = "987654321098765432109876543210"
    payload = digits[:-1]
    if payload in ascending or payload in descending:
        return True
    for width in range(1, min(6, len(payload) // 2) + 1):
        repeated = (payload[:width] * ((len(payload) // width) + 1))[:len(payload)]
        if payload == repeated:
            return True
    return False


def valid_bank_card(value: str) -> bool:
    digits = re.sub(r"[ -]", "", value)
    if not 13 <= len(digits) <= 19 or not digits.isdigit() or repeated_or_sequential_digits(digits):
        return False
    total = 0
    parity = len(digits) % 2
    for index, character in enumerate(digits):
        digit = int(character)
        if index % 2 == parity:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return total % 10 == 0


def _line_at(text: str, position: int) -> str:
    start = text.rfind("\n", 0, position) + 1
    end = text.find("\n", position)
    if end == -1:
        end = len(text)
    return text[start:end]


def numeric_candidate_is_noise(
    text: str,
    position: int,
    *,
    positive_context: re.Pattern[str] | None = None,
) -> bool:
    window = _line_at(text, position)
    return bool(
        NUMERIC_NOISE_CONTEXT.search(window)
        and not (positive_context and positive_context.search(window))
    )


def bank_card_context(text: str, start: int, end: int) -> str | None:
    window = text[max(0, start - 120):min(len(text), end + 120)]
    if BANK_CARD_NOISE_CONTEXT.search(window):
        return None
    if BANK_CARD_STRONG_CONTEXT.search(window):
        return "strong"
    return None  # 只接受 strong；"weak" 导致 Unity ID/URL 数字等大量误报


def email_context_noise(text: str, start: int, end: int, file_name: str = "") -> bool:
    """邮箱候选的文本上下文守卫（2026-11-18，20 万 step1 抽样复核驱动）。

    三类代码语法与邮箱同形，值本身无法区分，必须看前后文：
    - git/scp 克隆地址 ``git@host:org/repo.git``：紧跟 ``:`` 且后续路径含 ``/``
      （20 万实例：package.json 的 git URL 被当 email 漏掩误报）；
    - R 的 S4 槽访问 ``obj@slot``/``obj@slot$col``（Liebin_new_R.R 实例）：
      匹配后紧跟 ``$`` 是槽链强信号；.R 文件里裸标识符 local part + 代码续接
      边界也按槽访问处理；
    - Ruby ``0...@var.method`` 区间+实例变量（PScreen_Mart.rb 实例）由
      email_suppression_reason 的 NUMERIC_LOCALPART 值级守卫处理。
    """
    tail = text[end : end + 48]
    # git/scp URI: user@host:path/...（冒号后到首个空白前含 /）
    if tail[:1] == ":":
        path_seg = tail[1:].split(None, 1)[0] if len(tail) > 1 else ""
        if "/" in path_seg:
            return True
    # R 槽链:obj@slot$col
    stripped_tail = tail.lstrip()
    if stripped_tail[:1] == "$":
        return True
    # .R 文件里的 obj@slot:裸标识符 local part + 代码续接边界
    lowered_name = (file_name or "").lower()
    if lowered_name.endswith((".r", ".rd", ".rmd", ".qmd")):
        local = text[start:end].partition("@")[0]
        if re.fullmatch(r"[A-Za-z.][A-Za-z_.]*", local) and stripped_tail[:1] in (
            ")", "]", "}", ",", ";", "=", "$", "-",
        ):
            return True
    return False


def email_suppression_reason(value: str) -> str | None:
    lowered = value.lower()
    if lowered == EMAIL_GITHUB_PROTOCOL_ADDRESS:
        return "GITHUB_PROTOCOL_IDENTIFIER"
    local, _, domain = lowered.partition("@")
    # 2026-11-18 复核 20 万 pii_step1_fail 抽样:纯数字/点 local part 是
    # Ruby 区间+实例变量(0...@stock.length)一类代码语法,不是邮箱
    if not any(ch.isalpha() for ch in local):
        return "NUMERIC_LOCALPART"
    if domain in PLACEHOLDER_EMAIL_DOMAINS:
        return "PLACEHOLDER_DOMAIN"
    if domain in ROLE_INFRA_EMAIL_DOMAINS or domain.endswith(ROLE_INFRA_EMAIL_SUFFIXES):
        return "ROLE_INFRA_DOMAIN"
    if domain.endswith(EMAIL_FILENAME_TLDS):
        return "FILENAME_OR_IDENTIFIER"
    if local in EMAIL_SYNTAX_LOCALPARTS:
        return "LANGUAGE_LABEL_SYNTAX"
    if domain.endswith(EMAIL_DB_HOST_SUFFIXES):
        return "DATABASE_HOST_ACCOUNT"
    if lowered.endswith(EMAIL_MAILING_LIST_SUFFIXES):
        return "MAILING_LIST_ADDRESS"
    compact = local.replace("-", "").replace("_", "").replace(".", "")
    if any(marker in compact for marker in EMAIL_ROLE_MAILBOX_SUBSTRINGS):
        return "ROLE_MAILBOX"
    tokens = {token for token in re.split(r"[^a-z0-9]+", local) if token}
    if tokens & EMAIL_ROLE_MAILBOX_TOKENS:
        return "ROLE_MAILBOX"
    simple = re.fullmatch(r"([a-z]+)@([a-z]+)\.com", lowered)
    if (
        simple
        and simple.group(1) in EMAIL_SYNTHETIC_PERSON_LOCALPARTS
        and simple.group(2) not in EMAIL_SYNTHETIC_CORP_DOMAINS
    ):
        return "SYNTHETIC_PERSON"
    return None


# Author/copyright person-name battery (gold-standard ruling 2026-10-29).
AUTHOR_CONTEXT = re.compile(
    r"(?i)(copyright|\(c\)|@author\b|author:|written by|created by|维护|作者)"
)
AUTHORS_ARRAY_NAME = re.compile(r'"authors?"\s*:\s*\[\s*"([^"\[\]]{2,40})"')
CREATED_BY_NAME = re.compile(
    r"(?i)created by ([a-z\u00e0-\u024f\u4e00-\u9fff][a-z0-9_.\-\u00e0-\u024f\u4e00-\u9fff]{1,23}) on \d"
)
AUTHOR_NAME_TOKEN = r"[A-Z\u00C0-\u024F][a-z\u00C0-\u024F'’.\-]+"
AUTHOR_INITIAL_TOKEN = r"[A-Z]\."
AUTHOR_NAME_PHRASE = re.compile(
    r"[:,]?\s*(?i:holder:?\s+)?(?:\(c\)\s*)?(?:(?:19|20)\d{2}([–—\-]\d{2,4})?[,\.\s]+)?"
    r"(" + AUTHOR_NAME_TOKEN + r"(?:[ \t]+(?:" + AUTHOR_NAME_TOKEN + r"|" + AUTHOR_INITIAL_TOKEN + r")){1,4})"
)
CJK_AUTHOR_NAME = re.compile(r"[:：]\s*([\u4e00-\u9fa5]{2,4})")
ORG_NAME_WORDS = frozenset({
    "inc", "corp", "corporation", "llc", "ltd", "gmbh", "co", "company", "foundation",
    "team", "university", "systems", "system", "group", "software", "labs", "lab",
    "studio", "project", "contributors", "contributor", "technologies", "technology",
    "consulting", "services", "solutions", "enterprises", "industries", "association",
    "committee", "council", "center", "centre", "institute", "school", "college",
    "department", "rights", "reserved", "all", "the", "version", "update", "updates",
    "log", "notes", "documentation", "license", "usage", "install", "readme",
    "platforms", "limited", "fencing", "devices", "gmb", "holdings",
    "barberia", "barbería", "alura", "shop", "store", "salon",
    "ventures", "partners", "capital", "media", "networks", "telecom", "energy",
    "engine", "engines", "physics", "research", "science", "works", "press",
})
CJK_AUTHOR_STOP = (
    "本文档", "未知", "匿名", "作者", "管理", "开发", "团队", "以下", "如下", "详见",
    "在执行", "在调度", "执行器", "调度中", "本页", "原文", "来自", "编辑",
    "成本", "笔记", "筆記", "辛勤", "学习者", "更新",
)
PLACEHOLDER_NAME_WORDS = frozenset({
    "insert", "your", "name", "here", "enter", "replace", "placeholder",
    "example", "sample", "author", "copyright", "fullname", "username",
})


def author_name_candidates(text: str) -> list[tuple[str, int]]:
    """返回 (姓名, 命中位置)——位置用于抑制判定，不能用 text.find(名字)
    代替（同名在前面代码里出现会查错行，2026-11-13 复核根因）。"""
    found: list[tuple[str, int]] = []
    seen_names: set[str] = set()

    def add(name: str, position: int) -> None:
        if name.lower() in seen_names:
            return
        seen_names.add(name.lower())
        found.append((name, position))

    for match in list(AUTHOR_CONTEXT.finditer(text))[:60]:
        segment = text[match.end():match.end() + 90].split("\n", 1)[0]
        phrase = AUTHOR_NAME_PHRASE.match(segment)
        if phrase:
            candidate = phrase.group(2).strip()
            tokens = candidate.split()
            full_words = [token for token in tokens if len(token.rstrip(".")) > 1]
            if 2 <= len(tokens) <= 5 and full_words and not any(
                word.lower().strip(".:") in ORG_NAME_WORDS for word in full_words
            ) and not any(
                word.lower().strip(".:") in PLACEHOLDER_NAME_WORDS for word in full_words
            ):
                add(candidate, match.end())
                continue
        cjk = CJK_AUTHOR_NAME.match(segment)
        if cjk and not any(word in cjk.group(1) for word in CJK_AUTHOR_STOP):
            add(cjk.group(1), match.end())
    for match in list(AUTHORS_ARRAY_NAME.finditer(text))[:10]:
        candidate = match.group(1).strip()
        tokens = candidate.split()
        if all(token.lower().strip(".") in ORG_NAME_WORDS for token in tokens):
            continue
        if any(word.lower().strip(".") in PLACEHOLDER_NAME_WORDS for word in tokens):
            continue
        if re.search(r"[\u4e00-\u9fa5]", candidate) or len(tokens) >= 2:
            add(candidate, match.start(1))
    created = CREATED_BY_NAME.search(text)
    if created and re.search(r"[\u4e00-\u9fa5]", created.group(1)):
        add(created.group(1), created.start(1))
    return found[:8]


# --- IP battery ---
from ipaddress import IPv4Address, IPv6Address, ip_network  # noqa: E402

IPV4 = re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])")
IPV6_TOKEN = re.compile(r"(?<![\w:.])(?:[0-9a-fA-F:.]*:[0-9a-fA-F:.]+)(?:%[\w.-]+)?(?![\w:.])")
IPV4_EXCLUDED_NETS = tuple(ip_network(value) for value in (
    "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
    "169.254.0.0/16", "224.0.0.0/4", "192.0.2.0/24",
    "198.51.100.0/24", "203.0.113.0/24", "100.64.0.0/10",
    # 2026-11-13 全量复核补充：IETF 协议分配段/基准测试段/E 类保留段
    "192.0.0.0/24", "198.18.0.0/15", "240.0.0.0/4",
))
IPV6_EXCLUDED_EXACT = frozenset({
    "2001:4860:4860::8888", "2001:4860:4860::8844",  # Google 公共 DNS
})
# 整行噪声上下文（版本规格/cvs $Id/SVG path/OID/文档示例）——2026-11-13 复核
IP_NOISE_LINE = re.compile(
    r"(?i)(\$Id:|,v\s+\d+\.\d+|d=\"M|==\s*[\d.]+|>=\s*[\d.]+|~=\s*[\d.]+|<=\s*[\d.]+|"
    r"\.jar\b|xrdp|erlang_version|studioVersion|\bOID\b|2\.5\.4\.\d|placeholder|"
    r"\bhtml\s+\d|[-\w]+:[-\w]+:\d+\.\d+\.\d+)"
)
IPV4_EXCLUDED_EXACT = frozenset({
    "0.0.0.0", "255.255.255.255", "8.8.8.8", "8.8.4.4", "1.1.1.1",
    "1.0.0.0", "1.0.0.1", "9.9.9.9", "114.114.114.114", "223.5.5.5",
})
VERSION_CONTEXT = re.compile(
    r"(?i)(?:version|ver\.?|release|build|revision|assembly|browser|chrome|"
    r"firefox|edge|windows|chapter|section|requirement|req|gfxinfo|driver|"
    r"firmware|cuda|openssl|nginx|apache|kernel|module|版本|章节|需求|构建|"
    r"FileVersion|AssemblyVersion|InfoVersion|pkg|pip|npm|gem|cargo|"
    r"dpkg|compare-versions|pymupdf|numpy|opencv|schema_version)"
    r"[\s:=#>~<!-]*[\"']?\d*\.?\d*$"
)
FILE_SUFFIX = re.compile(r"(?i)^\.(?:png|jpe?g|gif|webp|svg|bmp|ico|zip|tar|gz|bz2|xz|7z|rar)\b")
ADDRESS_CONTEXT = re.compile(r"(?i)\b(?:ip|ipv[46]|addr(?:ess)?|host|server|endpoint|url|uri|interface|网关|地址|主机)\b|(?:地址|主机|接口)")
WWN_CONTEXT = re.compile(r"(?i)(?:wwn|fingerprint|ssh|pixel|texture|coordinate|coord|pdf|像素|贴图|坐标|指纹)")


def _ipv4(value: str) -> IPv4Address | None:
    if any(len(part) > 1 and part.startswith("0") for part in value.split(".")):
        return None
    try:
        return IPv4Address(value)
    except ValueError:
        return None


def reportable_ipv4(value: str, text: str = "", start: int = 0, end: int | None = None) -> bool:
    address = _ipv4(value)
    if address is None or value in IPV4_EXCLUDED_EXACT:
        return False
    if any(address in network for network in IPV4_EXCLUDED_NETS):
        return False
    if all(int(part) <= 20 for part in value.split(".")) or value.startswith("255.255."):
        return False
    octets = [int(part) for part in value.split(".")]
    steps = {octets[index + 1] - octets[index] for index in range(3)}
    if len(steps) == 1 and steps.pop() != 0:
        return False
    if end is None:
        end = start + len(value)
    before, after = text[max(0, start - 80):start], text[end:end + 32]
    cidr = re.match(r"^/(\d{1,2})\b", after)
    network_number = False
    if cidr:
        try:
            prefix = int(cidr.group(1))
            network_number = prefix < 32 and address == ip_network(f"{value}/{prefix}", strict=False).network_address
        except ValueError:
            pass
    if before.endswith(("::", "-.")) or network_number:
        return False
    if VERSION_CONTEXT.search(before[-40:]) or FILE_SUFFIX.match(after):
        return False
    if _in_file_path(before):
        return False
    if IP_NOISE_LINE.search(_line_at(text, start)):
        return False
    return True


def _in_file_path(before: str) -> bool:
    token = re.split(r"[\s\"'<>]", before)[-1]
    if not any(separator in token for separator in ("/", "\\")):
        return False
    return not bool(re.search(r"(?i)\b[a-z][a-z0-9+.-]*://\[?$", token))


def _ipv6(value: str) -> IPv6Address | None:
    try:
        return IPv6Address(value)
    except ValueError:
        return None


def reportable_ipv6(value: str, text: str = "", start: int = 0, end: int | None = None,
                    address_context: bool = False) -> bool:
    address = _ipv6(value)
    if address is None or address.is_unspecified or address.is_loopback or address.is_multicast:
        return False
    if str(address) in IPV6_EXCLUDED_EXACT or value.lower() in IPV6_EXCLUDED_EXACT:
        return False
    if end is None:
        end = start + len(value)
    before, after = text[max(0, start - 80):start], text[end:end + 40]
    if before.endswith(";") or after.startswith(";") or (before.endswith(";") and after.startswith("-")):
        return False
    if before and before[-1].isalpha() or after and after[0].isalpha():
        return False
    # C++ 模板链（Allocator>::AddResult）与命名空间花括号（ace::{）会被
    # 十六进制字母冒号串伪装成 IPv6（2026-11-13 复核）
    if before.endswith(">") or after.startswith("{") or after.startswith("::"):
        return False
    # "128::" 之类的数值标签笔误不是地址
    if re.fullmatch(r"\d+::", value):
        return False
    if VERSION_CONTEXT.search(before[-40:]) or WWN_CONTEXT.search(before[-24:]):
        return False
    if _in_file_path(before):
        return False
    if IP_NOISE_LINE.search(_line_at(text, start)):
        return False
    if "::" in value and "." not in value and max(map(len, value.split(":"))) <= 2:
        return False
    if address in ip_network("2001:db8::/32"):
        return False  # 文档专用段，带括号也不是真实地址（2026-11-13 复核）
    if address in ip_network("fe80::/10") and "%" not in value:
        return False
    if address in ip_network("fc00::/7") and not address_context:
        return False
    if "." in value and not value.lower().startswith("::ffff:"):
        embedded_ipv4 = value.rsplit(":", 1)[-1]
        return reportable_ipv4(embedded_ipv4)
    return True


def iter_reportable_ips(text: str):
    ipv6_spans: list[tuple[int, int]] = []
    for match in IPV6_TOKEN.finditer(text):
        value = match.group()
        if _ipv6(value) is None:
            continue
        ipv6_spans.append(match.span())
        context = bool(ADDRESS_CONTEXT.search(text[max(0, match.start() - 80):match.end() + 80]))
        if reportable_ipv6(value, text, *match.span(), address_context=context):
            yield "ipv6", value, *match.span()
    for match in IPV4.finditer(text):
        if any(start <= match.start() and match.end() <= end for start, end in ipv6_spans):
            continue
        value = match.group()
        if reportable_ipv4(value, text, *match.span()):
            yield "ipv4", value, *match.span()


def excluded_ip_literal(value: str) -> bool:
    candidate = value.strip("[]")
    if re.fullmatch(r"(?:\d{1,3}\.){3}\d{1,3}/\d{1,2}", candidate):
        try:
            network = ip_network(candidate, strict=False)
            address = _ipv4(candidate.split("/", 1)[0])
            return address is not None and network.prefixlen < 32 and address == network.network_address
        except ValueError:
            pass
    if _ipv4(candidate) is not None:
        return not reportable_ipv4(candidate)
    if _ipv6(candidate) is not None:
        return not reportable_ipv6(candidate)
    return False


# G02 预筛：不含任何数字的内容跳过手机号/身份证/银行卡/密码电池；
# 不含 @ 的跳过邮箱电池。纯字母代码占大头，可省 ~40% 正则时间。
_HAS_DIGIT = re.compile(r"\d")
_HAS_AT = re.compile(r"@")


def is_reference_list_path(file_name: str) -> bool:
    """hosts/blocklist 类参考清单文件——里面的 IP 是 curated 清单数据，
    不是个人信息（本侧 G02 候选直接不产 IP finding）。"""
    lowered = (file_name or "").replace("\\", "/").lower()
    if not lowered:
        return False
    from pathlib import PurePosixPath as _P

    name = _P(lowered).name
    parts = set(_P(lowered).parts)
    return bool(
        parts & {"hosts", "blocklists", "blocklist"}
        or any(marker in name for marker in (
            "blocklist", "denylist", "domain_list", "domains.txt",
            "disposable_email_domains", "hosts.txt",
        ))
        or ("wildcard" in parts and name.endswith(".txt"))
    )


def _valid_iban_mod97(value: str) -> bool:
    """IBAN MOD-97 校验（ISO 13616）。"""
    try:
        rearranged = value[4:] + value[:4]
        numeric = "".join(str(int(c, 36)) for c in rearranged)
        return int(numeric) % 97 == 1
    except (ValueError, IndexError):
        return False


def _valid_luhn(digits: str) -> bool:
    """通用 Luhn 校验（IMEI/银行卡共用）。"""
    total = 0
    parity = len(digits) % 2
    for index, char in enumerate(digits):
        digit = int(char)
        if index % 2 == parity:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return total % 10 == 0


PII_FINDING_KINDS = frozenset({
    "chinese_id", "chinese_mobile", "international_phone", "email_address",
    "bank_card", "ipv4_address", "ipv6_address", "iban", "mac_address",
    "password_hash", "imei", "authorization_header", "cookie_value",
    "db_connection_string", "ssn_us", "person_name",
})


def scan_pii(text: str, file_name: str = "") -> list[dict[str, Any]]:
    """PII and credential findings: {kind, line, sha} — never the value itself."""
    # 预筛仍需放行无数字的 MAC、scrypt 哈希和认证头。
    if (not _HAS_DIGIT.search(text) and not _HAS_AT.search(text)
            and not re.search(
                r"(?i)\b(?:authorization|set-cookie|cookie)\s*[:=]|"
                r"\$scrypt\$|\b[0-9a-f]{2}(?:[:-][0-9a-f]{2}){5}\b", text
    )):
        return []
    # 超长内容跳过（对齐 llm-codekit Detector.skip_reason）：minified JS/大 JSON
    # 全文扫既慢又容易出 false positive
    if len(text) > 500_000 or max((len(line) for line in text.split("\n")), default=0) > 100_000:
        return []
    findings: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    def add(kind: str, line: int, value: str) -> None:
        if kind not in PII_FINDING_KINDS:
            raise ValueError(f"unregistered PII finding kind: {kind}")
        sha = _hash_value(value)
        identity = (kind, sha)
        if identity in seen:
            return
        seen.add(identity)
        findings.append({"kind": kind, "line": line, "sha": sha})

    def line_at(position: int) -> int:
        return text.count("\n", 0, position) + 1

    # ---- 已有实体（10 种）----
    for match in CHINESE_ID.finditer(text):
        if valid_chinese_id(match.group(0)):
            add("chinese_id", line_at(match.start()), match.group(0))
    # placeholder=/example 上下文的号码是表单演示值（2026-11-13 复核）
    phone_placeholder_hint = re.compile(r"(?i)placeholder|example")
    for match in CHINESE_MOBILE.finditer(text):
        if (
            valid_phone_number(match.group(0), region="CN")
            and not is_demo_phone(match.group(0))
            and not numeric_candidate_is_noise(text, match.start(), positive_context=PHONE_CONTEXT)
            and not phone_placeholder_hint.search(_line_at(text, match.start()))
        ):
            add("chinese_mobile", line_at(match.start()), match.group(0))
    chinese_phone_spans = {(match.start(), match.end()) for match in CHINESE_MOBILE.finditer(text)}
    for match in INTERNATIONAL_PHONE.finditer(text):
        if (
            (match.start(), match.end()) not in chinese_phone_spans
            and valid_phone_number(match.group(0))
            and not is_demo_phone(match.group(0))
            and not numeric_candidate_is_noise(text, match.start(), positive_context=PHONE_CONTEXT)
            and not phone_placeholder_hint.search(_line_at(text, match.start()))
        ):
            add("international_phone", line_at(match.start()), match.group(0))
    masked_text = URL_USERINFO.sub(lambda m: " " * (m.end() - m.start()), text)
    if _HAS_AT.search(masked_text):
        for match in EMAIL_ADDRESS.finditer(masked_text):
            if email_suppression_reason(match.group(0)) is None and not email_context_noise(
                masked_text, match.start(), match.end(), file_name
            ):
                add("email_address", line_at(match.start()), match.group(0))
    for match in BANK_CARD.finditer(text):
        if not valid_bank_card(match.group(0)):
            continue
        if bank_card_context(text, match.start(), match.end()):
            add("bank_card", line_at(match.start()), match.group(0))
    reference_list = is_reference_list_path(file_name)
    for version, value, start, _end in iter_reportable_ips(text):
        if version == "ipv6" and value.lower().startswith(("fc", "fd")):
            continue
        if reference_list:
            continue  # hosts/blocklist 参考清单：IP 是清单数据不是 PII
        add("ipv4_address" if version == "ipv4" else "ipv6_address", line_at(start), value)

    # ---- 新增实体（对齐管线 33 种，补齐检测能力）----
    # IBAN（国际银行账号：2 字母国家码 + 2 位校验 + BBAN）
    for match in re.finditer(r"\b[A-Z]{2}\d{2}[A-Z0-9]{10,26}\b", text):
        val = match.group(0)
        if _valid_iban_mod97(val):
            add("iban", line_at(match.start()), val)

    # MAC 地址（6 组 hex 对，冒号或横线分隔）
    for match in re.finditer(r"\b[0-9A-Fa-f]{2}(?:[:-][0-9A-Fa-f]{2}){5}\b", text):
        add("mac_address", line_at(match.start()), match.group(0))

    # 密码哈希（bcrypt/argon2/scrypt/PBKDF2）
    for match in re.finditer(
        r"\$(?:2[aby]|argon2\w*|scrypt|pbkdf2[-\w]*)\$[^\s'\"]{8,}", text
    ):
        add("password_hash", line_at(match.start()), match.group(0))

    # IMEI（15 位数字 + Luhn 校验）
    for match in re.finditer(r"(?<!\d)\d{15}(?!\d)", text):
        val = match.group(0)
        if _valid_luhn(val):
            add("imei", line_at(match.start()), val)

    # Authorization header（Bearer/Basic token）
    for match in re.finditer(
        r"(?i)Authorization\s*[:=]\s*(?:Bearer\s+|Basic\s+)?[\w\-._~+/]{16,}=*", text
    ):
        add("authorization_header", line_at(match.start()), match.group(0))

    # Set-Cookie / Cookie 值（session token 类）
    for match in re.finditer(
        r"(?i)(?:Set-Cookie|Cookie)\s*:\s*\w+=[^\s;]{16,}", text
    ):
        add("cookie_value", line_at(match.start()), match.group(0))

    # DB 连接串（mongodb/postgres/mysql/amqp 带 credential）
    for match in re.finditer(
        r"(?i)(?:mongodb(?:\+srv)?|postgres(?:ql)?|mysql|amqps?)://[^\s/:@]+:[^\s/@]+@[^\s]+", text
    ):
        add("db_connection_string", line_at(match.start()), match.group(0))

    # SSN（美国社会安全号：XXX-XX-XXXX）
    for match in re.finditer(r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)", text):
        parts = match.group(0).split("-")
        if all(p != "0" * len(p) for p in parts) and parts[0] != "666" and parts[0] != "9":
            add("ssn_us", line_at(match.start()), match.group(0))

    # 版权/署名上下文的人名不是 PII（开源代码合法声明）。
    # 2026-11-13 复核补形态：裸 author:/Author::、moduleauthor、\copyright、
    # AssemblyCopyright、"Name and 组织" 尾部——原正则漏这些导致 ~60 条误报。
    _attribution_re = re.compile(
        r"(?i)(?:copyright|\(c\)|©|@author|author[\"'\s]*::?|moduleauthor|"
        r"\\copyright|written\s+by|created\s+by|"
        r"maintained\s+by|contributed\s+by|original\s+author|"
        r"all\s+rights\s+reserved|作者|版权)"
    )
    for name, position in author_name_candidates(text):
        # 用命中位置所在行做抑制判定（candidates 本身全部来自署名上下文，
        # 此处复核防止 AUTHORS_ARRAY/CREATED_BY 元数据路径漏拦）
        line_start = text.rfind("\n", 0, position) + 1
        line_end = text.find("\n", position)
        line_text = text[line_start:line_end if line_end >= 0 else len(text)]
        if _attribution_re.search(line_text):
            continue
        add("person_name", text.count("\n", 0, position) + 1, name)
    return findings
