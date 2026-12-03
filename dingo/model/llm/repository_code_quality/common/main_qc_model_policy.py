"""Independent snapshot of main repository-QC model criteria and source windows."""

from __future__ import annotations
import re

PROMPT_TEMPLATE = (
    "你是代码训练数据质检员。判断下面这条被规则标记为【{dimension}】的记录"
    "是否真的成立。\n"
    "判定标准：{criteria}\n\n"
    "规则信号：{signals}\n文件名：{file_name}\n语言：{language}\n"
    "内容（截断）：\n{content}\n\n"
    '只输出 JSON：{{"verdict": "confirmed|overturned|uncertain", "rationale": "一句话理由"}}'
)

DIMENSIONS = {
    "malware_candidate": "恶意代码（病毒/后门/利用工具/网络攻击行为）",
    "illegal_content_candidate": "黄赌毒（赌博/色情/毒品引流或推广内容）",
    "political_content_candidate": "政治敏感内容（极端主义/动员/政治立场内容）",
    # ---- v2 分层复核：语法等问题码排除；头部哨兵 2026-11-24 调至 1% ----
    "secret_leak": "确定性密钥泄漏（厂商强格式）",
    "language_label_mismatch": "语言标签与内容确定性矛盾",
    "contextual_character_anomaly": "上下文异常字符（私有区/未分配/格式字符）",
    "template_code": "占位模板代码（TODO 桩/固定返回/无条件未实现）",
    "confidentiality_notice": "保密/出口管制/合同声明",
    "generated_artifact": "生成产物（自动生成声明的文件）",
    "pii_step1_fail": "PII 检测不一致",
    "pii_leak": "PII 掩码泄漏",
    "pii_step1_review": "PII 单源检测残余",
    "pii_step2_fail": "PII 掩码 span 不对齐",
    "pii_step3_fail": "PII 掩码替换不正确",
    "pii_masking_audit": "PII 掩码交叉对账异常",
    "hardcoded_secret": "硬编码密钥候选",
    "gitleaks_secret_candidate": "Gitleaks 密钥规则命中",
    "credential_assignment_secret": "赋值通道硬编码口令",
    "personal_identifier_pii": "个人标识信息",
    "contact_pii": "个人联系方式",
    "reportable_ip_pii": "可上报公网 IP",
    "malware_signature_hit": "YARA 签名命中",
    "encoded_blob": "编码数据块",
    "language_label_review": "语言标签疑似错标",
    "language_postfix_mismatch_review": "语言标签与后缀不一致",
    "contextual_format_character_review": "格式字符可辩护上下文",
    "control_character_literal_review": "控制字符在字面量内",
    "terminal_nul_review": "尾部 NUL",
    "terminal_dos_eof_review": "尾部 DOS EOF",
    "template_code_review": "疑似占位但处于合法上下文",
    "generated_artifact_review": "疑似生成产物缺佐证",
    "dependency_build_cache_path_review": "路径含构建目录缺实证",
    "stub_document_review": "文档占位样板",
    "link_farm_review": "链接农场/导航页",
    "fence_duplicate_label_review": "围栏重复语言标记",
    "decode_warning_review": "解码告警",
    "text_encoding_review": "声明编码非 UTF-8",
    "crawl_date_review": "抓取时间异常",
    "synthetic_mark_review": "合成数据标记",
    "dependency_build_cache_path": "路径含构建缓存目录",
    "copyright_notice": "版权声明/作者署名（头部哨兵抽样）",
    "license_present": "许可证信息（头部哨兵抽样）",
    "generated_banner": "工具生成横幅（头部哨兵抽样）",
    "other_boilerplate": "其他样板（头部哨兵抽样）",
}

DIMENSION_CRITERIA = {
    "gitleaks_secret_candidate": "判断 Gitleaks 规则命中是否为真实交付密钥；测试占位值、公开示例及无效令牌算 overturned。Firebase 前端配置里的 API key（如 VITE_FIREBASE_API_KEY，且伴随 auth domain、project ID 等客户端字段）通常是公开标识，缺少特权作用域证据时不算泄漏；无法确认真伪选 uncertain",
    "malware_candidate": "综合 ClamAV 病毒签名、YARA 规则和行为证据判断交付代码是否含真实恶意载荷；"
                         "合法安全研究、测试样本、文档引用可推翻；签名证据无法从截断内容核实时选 uncertain",
    "secret_leak": "只看内容：真实特权凭据/密钥（含教学环境真实泄漏）算 confirmed；"
                   "公开文档示例值（AKIAIOSFODNN7EXAMPLE 等）、捐赠地址、占位符，以及无特权作用域证据的 Firebase 前端客户端 API key 算 overturned",
    "hardcoded_secret": "判断是否为真实特权密钥；Firebase 前端客户端 API key 通常是公开标识，缺少特权作用域证据时算 overturned",
    "credential_assignment_secret": "判断赋值口令是否为真实交付凭据；README 中明确写为 example 的演示口令算 overturned，实际配置中的可用固定口令算 confirmed",
    "language_label_mismatch": "标签语言与内容实际语言是否确实矛盾；标签正确算 overturned",
    "contextual_character_anomaly": "异常字符是否出现在代码语义位置；合法用途（图标/装饰/翻译标记）算 overturned",
    "template_code": "是否真是无逻辑占位；有实际逻辑或合法空实现（接口/回调/benchmark 惯例）算 overturned",
    "copyright_notice": "头部是否真有版权声明/作者署名；无算 overturned（规则或数据漂移信号）",
    "license_present": "头部是否真有许可证文本；无算 overturned",
    "generated_banner": "是否真有工具生成横幅；无算 overturned",
    "other_boilerplate": "是否真有样板元数据；无算 overturned",
    "confidentiality_notice": "是否真有保密/管制声明；技术散文偶然词组（如 'accepts a signed sensor'）算 overturned",
    "generated_artifact": "是否真是自动生成文件；人写文件算 overturned",
    "dependency_build_cache_path": "路径是否真是构建缓存/产物目录；构建系统源文件（Buck BUILD/bazel SKYLARK）算 overturned",
    "_default": "规则证据是否属实：拿不准选 uncertain；证据明确属实选 confirmed；"
                "规则误命中（上下文豁免/示例值/合法用途）选 overturned",
}


def select_content(content: str, code: str, signals: str, max_chars: int) -> str:
    """Keep file context and windows around malware evidence within the prompt budget."""
    if max_chars <= 0:
        return ""
    if code in {"illegal_content_candidate", "political_content_candidate"}:
        import unicodedata

        from dingo.model.rule.repository_code_quality.rules import illegal_content_rules
        expanded, _ = illegal_content_rules.expand_encoded_text(
            unicodedata.normalize("NFKC", content)
        )
        return illegal_content_rules.candidate_context_text(expanded, max_chars=max_chars)
    if code != "malware_candidate" or len(content) <= max_chars:
        return content[:max_chars]
    match = re.search(r"(?:^|;)\s*lines=([\d,]+)", signals)
    if not match:
        return content[:max_chars]
    line_numbers = [int(value) for value in match.group(1).split(",") if value.isdigit()]
    if not line_numbers:
        return content[:max_chars]
    lines = content.splitlines(keepends=True)
    offsets = []
    offset = 0
    for line in lines:
        offsets.append(offset)
        offset += len(line)
    valid = [number for number in line_numbers if 1 <= number <= len(lines)]
    if not valid:
        return content[:max_chars]
    head_budget = min(max_chars // 5, 800)
    windows: list[tuple[int, int]] = []
    for number in valid[:8]:
        center = offsets[number - 1]
        radius = max(80, (max_chars - head_budget) // (2 * min(len(valid), 8)))
        windows.append((max(head_budget, center - radius), min(len(content), center + radius)))
    windows.sort()
    merged: list[list[int]] = []
    for start, end in windows:
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    result = content[:head_budget]
    for start, end in merged:
        if len(result) >= max_chars:
            break
        segment = content[start:end]
        room = max_chars - len(result) - 5
        if room <= 0:
            break
        result += "\n...\n" + segment[:room]
    return result[:max_chars]
