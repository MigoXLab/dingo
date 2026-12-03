"""G02-06 header-noise detection battery: license / copyright / authorship.

Six header-noise classes (license / copyright / spdx / generated_banner /
confidentiality / other_boilerplate) all hard-fail under G02-06; license and
copyright (incl. author attribution) shipped as of 2026-11-16, the remaining
classes land here as they are built.

License verdict semantics (file-unit QC, user rulings 2026-11-07/16):
  true        license text present anywhere in the file (18 strong marker
              classes; multi-word phrases tolerate comment line breaks);
              carries class / line / in_head / mid_file observations
  unresolved  no strong marker but a self-contained weak signal remains
              (bare acronym, redistribut stem, @license prose, ...) — rule
              cannot decide, needs human eyes
  false       zero hits, pointer-style signals only (see the LICENSE file,
              license URL, same-license-as), or license/author METADATA
              fields ("license": "MIT", trove License:: classifiers) — only
              concrete license content in the file counts

check_copyright(): copyright notices (marker+year pairs year-range 版权所有
著作权 ARR full-text; bare copyright/©/ARR head-window only, aligned with
the eval set's COPYRIGHT_HEAD caliber) and author attribution (@author,
Author:, Written by, moduleauthor, 作者：). Metadata author keys
("author": "Mike") exempt.

Self-contained (stdlib only) so the Spark chain can ship it via addPyFile
next to validate_records.py and pii_secret_rules.py.
"""

from __future__ import annotations
import re

HEAD_BYTES_DEFAULT = 6144

POS_MARKERS = [
    ("spdx", re.compile(r"SPDX-License-Identifier:", re.I)),
    ("apache", re.compile(r"Licen[cs]ed[^\w]+under[^\w]+the[^\w]+Apache[^\w]+Licen[cs]e", re.I)),
    ("dual", re.compile(r"dual[-\s]licen[cs]ed[^\w]+under|licen[cs]ed[^\w]+under[^\w]+either[^\w]+of", re.I)),
    ("apache_named", re.compile(r"Apache[^\w]+Licen[cs]e\b", re.I)),
    ("mit_grant", re.compile(r"Permission[^\w]+is[^\w]+hereby[^\w]+granted,[^\w]*free[^\w]+of[^\w]+charge,[^\w]*to[^\w]+any[^\w]+person", re.I)),
    ("bsd_grant", re.compile(
        r"Redistribution[^\w]+and[^\w]+use[^\w]+in[^\w]+source[^\w]+and[^\w]+binary[^\w]+forms"
        r"|Use[^\w]+in[^\w]+source[^\w]+and[^\w]+binary[^\w]+forms"
        r"|Redistributions?[^\w]+of[^\w]+source[^\w]+code[^\w]+must[^\w]+retain"
        r"|Redistributions?[^\w]+in[^\w]+binary[^\w]+form[^\w]+must[^\w]+reproduce", re.I)),
    ("gpl", re.compile(r"GNU[^\w]+(?:Affero[^\w]+|Lesser[^\w]+)?General[^\w]+Public[^\w]+Licen[cs]e", re.I)),
    ("mpl", re.compile(r"Mozilla[^\w]+Public[^\w]+Licen[cs]e", re.I)),
    # 连接符要求"非字字符"且排除 URL/JSON/代码结构符（/ " ' < > { } \）：
    # 2026-11-13 复核发现 v1.2 的 [^\w]+ 会把 "v1/public/licenses" API 路径和
    # package.json 里 "access": "public" 换行接 "license" 键桥接成 Public License；
    # 但不能放开成"任意非结构符"——PHP "public function validate_license("
    # 的字母连接符必须继续被 \w 拦住。
    ("public_lic", re.compile(
        r"Public[^\w\"\x27/<>{}\\]{1,40}Licen[cs]e"
        r"|Common[^\w\"\x27/<>{}\\]{1,40}Development[^\w\"\x27/<>{}\\]{1,40}and[^\w\"\x27/<>{}\\]{1,40}Distribution[^\w\"\x27/<>{}\\]{1,40}Licen[cs]e", re.I)),
    ("zlib", re.compile(r"The[^\w]+origin[^\w]+of[^\w]+this[^\w]+software[^\w]+must[^\w]+not[^\w]+be[^\w]+misrepresented", re.I)),
    ("isc", re.compile(r"Permission[^\w]+to[^\w]+use,[^\w]*copy,[^\w]*modify,[^\w]*and(?:(?:/|[^\w]+)or)?[^\w]+distribute", re.I)),
    ("unlicense", re.compile(r"unencumbered[^\w]+software[^\w]+released[^\w]+into[^\w]+the[^\w]+public[^\w]+domain", re.I)),
    ("mit_named", re.compile(r"(?:licen[cs]ed|distributed|released)[^\w]+under[^\w]+the[^\w]+(?:terms[^\w]+of[^\w]+the[^\w]+)?MIT", re.I)),
    ("bsd_gov", re.compile(r"BSD[-\s]style[^\w]+licen[cs]e", re.I)),
    ("cc", re.compile(r"Creative[^\w]+Commons[^\w]+Attribution|CC[ -]BY[ -]?[\d.]+", re.I)),
    ("gov_lic", re.compile(
        r"(?:governed|subject)[^\w]+(?:by|to)[\s\S]{0,60}\blicen[cs]e\b", re.I)),
    ("licensed_under", re.compile(
        r"\b(?:licen[cs]ed|distributed|released|published|made[^\w]+available|sublicensed)[^\w]+under\b"
        r"|\blicen[cs]es?[^\w]+this[^\w]+(?:file|software|code|source|library)[^\w]+to[^\w]+you[^\w]+under\b", re.I)),
    ("grant_verbs", re.compile(
        r"copy,[^\w]*modify,[^\w]*merge,[^\w]*publish|permission[^\w]+is[^\w]+hereby[^\w]+granted"
        r"|redistribution[^\w]+and[^\w]+use"
        r"|(?:is|are)[^\w]+hereby[^\w]+granted[^\n]{0,120}licen[cs]e", re.I)),
]

WEAK_MARKERS = [
    re.compile(r"SPDX-License-Identifier", re.I),
    re.compile(r"\b(?:licen[cs]ed|distributed|released|published|made[^\w]+available|sublicensed)[^\w]+under\b", re.I),
    re.compile(r"Apache[^\w]+Licen[cs]e", re.I),
    re.compile(r"General[^\w]+Public[^\w]+Licen[cs]e", re.I),
    re.compile(r"Mozilla[^\w]+Public[^\w]+Licen[cs]e", re.I),
    re.compile(r"Public[^\w\"\x27/<>{}\\]{1,40}Licen[cs]e", re.I),
    re.compile(r"\b(?:GPL|AGPL|LGPL|EUPL|CDDL|CPAL|Ms-PL)\b|\b(?:GPL|AGPL|LGPL)v\d", re.I),
    re.compile(r"licen[cs]e[\x22'_ \t]*[:=]", re.I),
    re.compile(r"Creative[^\w]+Commons", re.I),
    re.compile(r"public\s+domain", re.I),  # 连接符只许空白：SQL public.domain 表名不命中
    re.compile(r"permission[^\w]+is[^\w]+hereby[^\w]+granted", re.I),
    re.compile(r"(?:is|are)[^\w]+hereby[^\w]+granted[^\n]{0,120}licen[cs]e", re.I),
    re.compile(r"[Rr]edistribution[^\w]+and[^\w]+use", re.I),
    re.compile(r"\bredistribut", re.I),
    re.compile(r"\bMIT[^\w]+licen[cs]e\b|MIT[-\s]licen[cs]ed", re.I),
    re.compile(r"BSD[-\s]style|\bBSD[^\w]+licen[cs]e\b|BSD[-\s][23][-\s]Clause", re.I),
    re.compile(r"\b(?:MIT|Apache|BSD|GPL|LGPL|AGPL|MPL|ISC|Zlib|Boost)[\w .-]{0,25}\s+licen[cs]e\b", re.I),
    re.compile(r"(?:see|found[^\w]+in|refer[^\w]+to|view|consult|follow|described|defined|detailed|in[^\w]+accordance[^\w]+with)[\s\S]{0,80}\bLICEN[CS]E\b", re.I),
    re.compile(r"under[^\w]+the[^\w]+terms[^\w]+of[^\w]+(?:the[^\w]+)?[\s\S]{0,50}licen[cs]e", re.I),
    re.compile(r"under[^\w]+the[^\w]+same[^\w]+licen[cs]e|licen[cs]e[^\w]+as[^\w]+the[^\w]+(?:[A-Z]+[^\w]+)?package", re.I),
    re.compile(r"For[^\w]+the[^\w]+full[^\w]+copyright[^\w]+and[^\w]+licen[cs]e[^\w]+information", re.I),
    re.compile(r"@licen[cs]e\b", re.I),
    re.compile(r"https?://[^\s\"')]*licen[cs]e", re.I),
    re.compile(r"unencumbered[^\w]+software", re.I),
    re.compile(r"Apache[- ]2\.0", re.I),
    re.compile(r"Boost[^\w]+Software[^\w]+Licen[cs]e|ISC[^\w]+Licen[cs]e", re.I),
    re.compile(r"^#{1,6}[ \t]*licen[cs]e[ \t]*$", re.I | re.M),
    re.compile(r"^licen[cs]e[ \t]*:?[ \t]*\r?\n[ \t]*(?:MIT|Apache|BSD|GPL|LGPL|MPL|ISC|Unlicense)\b", re.I | re.M),
    re.compile(r"^licen[cs]e[ \t]*\r?\n[=\-~^\"']{3,}", re.I | re.M),
    re.compile(r"\bepl[- ]?v?\d\b|\bEPL-[12]\.0\b", re.I),
    re.compile(r"[Uu]se[^\w]+in[^\w]+source[^\w]+and[^\w]+binary[^\w]+forms", re.I),
    re.compile(r"Redistributions?[^\w]+of[^\w]+source[^\w]+code|Redistributions?[^\w]+in[^\w]+binary[^\w]+form", re.I),
    re.compile(r"Common[^\w]+Development[^\w]+and[^\w]+Distribution", re.I),
    re.compile(r"licen[cs]e[^\w]+and[^\w]+copyright[^\w]+information|copyright[^\w]+and[^\w]+licen[cs]e[^\w]+information", re.I),
    re.compile(r"(?:bound|governed|subject|covered)[^\w]+(?:by|to)[\s\S]{0,60}licen[cs]e", re.I),
    re.compile(r"The[^\w]+origin[^\w]+of[^\w]+this[^\w]+software[^\w]+must[^\w]+not[^\w]+be[^\w]+misrepresented", re.I),
    re.compile(r"To[^\w]+change[^\w]+this[^\w]+licen[cs]e[^\w]+header", re.I | re.M),
    re.compile(r"<[/]?licen[cs]e[>\s/]"),  # 区分大小写：Java List<License> 泛型不命中
    re.compile(r"[Ff]ree[^\w]+for[^\w]+(?:personal|any)", re.I),
    re.compile(r"Permission[^\w]+to[^\w]+use,[^\w]*copy", re.I),
    re.compile(r"under[^\w]+the[^\w]+same[^\w]+terms", re.I),
    re.compile(r"Copying[^\w]+and[^\w]+distribution[^\w]+of[^\w]+this[^\w]+file", re.I),
    re.compile(r"PackageLicen[cs]e\w*", re.I),
    re.compile(r"BEER[- ]WARE", re.I),
]

AMBIG_SAME_LIC = re.compile(
    r"under[^\w]+the[^\w]+same[^\w]+licen[cs]e|licen[cs]e[^\w]+as[^\w]+the[^\w]+(?:[A-Z]+[^\w]+)?package", re.I)

WEAK_NAMES = ["spdx_tag", "licensed_under_family", "apache_named", "gpl_named", "mpl_named", "public_lic_named", "license_acronyms", "license_label", "creative_commons", "public_domain", "permission_hereby", "hereby_granted_license", "redistribution_and_use", "redistribut_stem", "mit_license", "bsd_markers", "named_before_license", "license_pointer", "terms_of_named_license", "same_license_reference", "full_copyright_license_info", "at_license_tag", "license_url", "unencumbered_software", "apache2_id", "boost_isc_named", "md_license_heading", "license_value_next_line", "license_underline_heading", "epl_ids", "use_in_source_binary", "redistribution_clauses", "cddl_named", "license_copyright_info", "gov_bound_license", "zlib_clause", "netbeans_template", "xml_license_tag", "free_for_any", "isc_generic_grant", "same_terms_as", "fsf_copying_distribution", "package_license_meta", "beer_ware"]

BYREF_PRONE = {"licensed_under"}  # 这些强类可能命中"按引用分发"句式,遇 AMBIG 按指针处理

# 指针类弱信号(指向其他文件/外部许可,2026-11-07 用户裁定:文件维度质检下
# 当前文件即无许可证信息,判 false 而非 unresolved)
POINTER_WEAK = {
    "license_pointer",              # see/view/follow/described in the LICENSE file
    "license_url",                  # 许可证 URL(外部链接)
    "same_license_reference",       # under the same license as the PACKAGE
    "same_terms_as",                # perl same-terms 引用式
    "full_copyright_license_info",  # For the full copyright and license information…
    "license_copyright_info",       # for license and copyright information…
}


def evidence_line(content: str, pos: int) -> str:
    ls = content.rfind("\n", 0, pos) + 1
    le = content.find("\n", pos)
    if le < 0:
        le = len(content)
    return content[ls:le].strip()[:70]


# ---------------------------------------------------------------------------
# 六类之 copyright：版权声明 + 作者署名（2026-11-16 上线，与 license 并列挂 G02-06）
# 口径：content 里的具体版权/署名文本判 copyright_notice；元数据字段
# （package.json "author": 等 key-value 声明）按 2026-11-16 license 同款裁定豁免。
# ---------------------------------------------------------------------------
COPYRIGHT_NOTICE_RE = re.compile(
    # 版权标记 + 同行年份。© 分支：间隙禁 %:/（URL），年份前不得是 [-:.&=?/]
    # （消代理节点名装饰性 © + 端口/参数数字凑年份，2026-11-16 复核 vless 案例）
    r"(?:©|&copy;)[^\n%:/]{0,40}(?<![-:.&=?/])(?:19|20)\d{2}"
    r"|(?:\(c\)|\\copyright|copyright)[^\n]{0,80}?(?:19|20)\d{2}"
    r"|(?:19|20)\d{2}[^\n]{0,40}(?:©|\(c\)|copyright)"                      # 年份在前
    r"|(?:19|20)\d{2}\s*[-–—]\s*(?:19|20)\d{2}[^\n]{0,40}(?:©|\(c\)|copyright)"
    r"|版权所有|著作权|all\s+rights\s+reserved",
    re.I,
)
# 评测集（header/v001 r8）COPYRIGHT_HEAD 口径：bare copyright 词 / © /
# all rights reserved 在**头窗口**内即算版权标记——对齐采用，bare 形态
# 限定头窗口（正文讨论版权的散文不误伤）；带年份/中文等强形态全文命中。
COPYRIGHT_HEAD_BARE_RE = re.compile(
    r"(?i)\bcopyright\b|\ball\s+rights\s+reserved\b|©|\(c\)[ \t]*\d{4}"
)
AUTHOR_ATTRIBUTION_RE = re.compile(
    r"(?i)(?:@author\b|authors?\s*::?\s|written\s+by|created\s+by|"
    r"maintained\s+by|contributed\s+by|moduleauthor|作者\s*[:：]|执笔"
    # 2026-11-16 外部审计交叉发现的横幅字段族：FreeBSD port 头（Whom:/Date created:）、
    # 42-school 框（By:）、实验头（Programmer:）
    r"|\bwhom\s*:|\bby\s*:|\bprogrammer\s*[:=]|\bdate\s+created\s*:)"
)
# 元数据作者字段（JSON/TOML 键值，含 Microsoft Learn 的 ms.author）不算
# content 署名（2026-11-16 裁定同款；复核 166 条 ms.author 误报根因）
AUTHOR_META_FIELD_LINE = re.compile(r"""^\s*(?:ms\.\s*)?["']?authors?["']?\s*:""")
# 空值作者字段（"Author:" / "% Author:" 行尾无内容）不算署名（复核 -7）
AUTHOR_EMPTY_LINE = re.compile(r"""^\s*[%#*<!\s]*(?:ms\.)?authors?\s*::?\s*[ "'\s]*$""", re.I)
# IDE 工具样板（"Created by IntelliJ IDEA."）——该删但非人名署名，
# 单独标 kind=banner 归 generated_banner/other 桶口径（复核 35 条桶偏移）
IDE_BANNER_RE = re.compile(
    r"(?i)\b(?:created by|maintained with)\s+(?:jetbrains\s+)?"
    r"(?:intellij idea|phpstorm|pycharm|webstorm|rubymine|goland|clion|"
    r"datagrip|rider|android studio|vscode|visual studio code|eclipse|netbeans)\b"
)
# 版权指针句（指向外部许可/版权文件，同 license 电池指针口径，复核 -20）
COPYRIGHT_POINTER_LINE = re.compile(
    r"(?i)(?:full\s+copyright\s+and\s+licen[cs]e|licen[cs]e\s+and\s+copyright)\s+information"
    r"|(?:view|follow|read|see)[^\n]{0,40}\bcopyright\b[^\n]{0,30}\blicen[cs]e\b"
)
# 模板提示语/gettext UI 串/空值元数据键（复核 -36）
COPYRIGHT_HINT_LINE = re.compile(
    r"(?i)fill out your copyright notice"
)
COPYRIGHT_EMPTY_META_LINE = re.compile(
    r"""^\s*["']?copyright[\w]*["']?\s*[:=]\s*["']?\s*["']?\s*;?\s*$"""
)
GETTEXT_LINE = re.compile(r'^\s*(?:msgid|msgstr|#\.)\s', re.I)


def _copyright_line_exempt(content: str, match: re.Match) -> bool:
    """强/bare 版权命中所在的行是否属豁免形态（指针句/模板提示/空值或
    quoted-key 元数据/gettext）。指针句维持 false 是 2026-11-16 用户裁定
    （评测集口径），同时也不触发版权类——指向外部的样板两族一致放行。"""
    line_start = content.rfind("\n", 0, match.start()) + 1
    line_end = content.find("\n", match.start())
    line = content[line_start:line_end if line_end >= 0 else len(content)]
    return bool(
        COPYRIGHT_POINTER_LINE.search(line)
        or COPYRIGHT_HINT_LINE.search(line)
        or COPYRIGHT_EMPTY_META_LINE.match(line)
        or re.match(r"\s*[\"']copyright[\"']\s*:", line, re.I)  # JSON 书目 quoted-key
        or GETTEXT_LINE.match(line)
    )


# ---------------------------------------------------------------------------
# 六类之 generated_banner：工具生成指纹横幅（2026-11-16 上线，头窗口限定——
# 外部审计口径：Smarty/groff/JetBrains 反编译器/protoc/OpenAPI 等 "DO NOT EDIT" 族）
# ---------------------------------------------------------------------------
GENERATED_BANNER_RE = re.compile(
    r"(?i)\bcode generated by\b|\bgenerated by (?:the )?(?:protoc|openapi|swagger|"
    r"jsdoc|sphinx|doxygen|ghostdoc|rpcgen|javacc|antlr|yacc|lex|protobuf|grpc|"
    r"openapi generator|swagger[- ]codegen|datamodel|quicktype|json2pojo)\b"
    r"|\bthis (?:file|code|module) (?:was |is )?(?:auto[- ]|automatically )?generated\b"
    r"|\bauto[- ]?generated\b|\bautogenerated\b|@generated\b"
    r"|\bdo not (?:edit|modify|change)\b[^\n]{0,50}\b(?:generated|this file|auto)\b"
    r"|\bgenerated\b[^\n]{0,30}\bdo not (?:edit|modify)\b"
    r"|decompiled with jetbrains|/\*\s*smarty version|<!--\s*creator\s*:|\bcreationdate\s*:"
)


def check_generated_banner(content: str) -> dict:
    """工具生成指纹横幅（头窗口限定，与外部审计"顶部块"口径一致；
    G03-02 generated_artifact 按生成物三证据判整个文件，本类判横幅文本）。"""
    out = {"found": False, "line": None, "evidence": None}
    if not isinstance(content, str) or not content:
        return out
    m = GENERATED_BANNER_RE.search(content[:HEAD_BYTES_DEFAULT * 4])
    if m:
        out.update({
            "found": True,
            "line": content.count("\n", 0, m.start()) + 1,
            "evidence": evidence_line(content, m.start()),
        })
    return out


# ---------------------------------------------------------------------------
# 六类之 confidentiality：保密/出口管制/合同声明（2026-11-16 上线，全文——
# 短语高度特异误报低）
# ---------------------------------------------------------------------------
CONFIDENTIALITY_RE = re.compile(
    r"(?i)proprietary (?:and|&) confidential|confidential (?:and|&) proprietary"
    r"|\ball information contained (?:herein|in this)\b[^\n]{0,60}confidential"
    r"|\bdeveloped (?:and / or |and/or )?(?:modified )?\w{0,40}[^\n]{0,80}pursuant to contract\b"
    r"|\bpursuant to contract\b[^\n]{0,60}\b(?:with the )?(?:u\.?s\.?|united states)\b"
    r"|\bexport (?:control|controlled|administration|regulation)\b"
    r"(?![^\n]{0,30}\b(?:act|laws?|treaty|agreement|patterns?|systems?)\b)"
    r"|\bunpublished[, -]+all rights reserved\b|\btrade secrets?\b[^\n]{0,40}\bact\b"
)


def check_confidentiality(content: str) -> dict:
    out = {"found": False, "line": None, "evidence": None}
    if not isinstance(content, str) or not content:
        return out
    m = CONFIDENTIALITY_RE.search(content)
    if m:
        out.update({
            "found": True,
            "line": content.count("\n", 0, m.start()) + 1,
            "evidence": evidence_line(content, m.start()),
        })
    return out


# ---------------------------------------------------------------------------
# 六类之 other_boilerplate：front-matter 元数据块 / MUMPS 例程横幅 /
# 编辑器 modeline（2026-11-16 上线）。shebang 与 coding 声明行受评测集
# PROTECT 口径保护，不算样板。
# ---------------------------------------------------------------------------
FRONTMATTER_META_KEYS = re.compile(
    r"(?im)^(title|ms\.[\w.]+|author|authors|date|assetid|asset_id|tags|categories|"
    r"description|slug|layout|permalink|weight|keywords|repo_name|repo_url)\s*:"
)
MUMPS_BANNER_RE = re.compile(r"^\s*\S{2,8}\s*;\S+/\S+\s*-\s*\S.{0,80};\d{2}/\d{2}/\d{2}", re.M)
EDITOR_MODELINE_RE = re.compile(r"(?i)vim:\s*set\s|\bmodeline\b|\bex:\s*set\s")


def check_other_boilerplate(content: str) -> dict:
    out = {"found": False, "kind": None, "line": None, "evidence": None}
    if not isinstance(content, str) or not content:
        return out

    def _fill(m, kind):
        out.update({
            "found": True, "kind": kind,
            "line": content.count("\n", 0, m.start()) + 1,
            "evidence": evidence_line(content, m.start()),
        })

    # YAML front-matter 元数据块：文件以 --- 开头、含出版系统元数据键
    # （ms.*/assetid——外部审计一致判阳的 Microsoft Learn 形态）。普通博客
    # title/categories/date front-matter 是文档结构不是样板，不报（2026-11-16
    # 交叉审计：泛化 >=2 键在 LLM 阴性上触发 97 次，LLM 对同类块自身不一致）
    if re.match(r"^---[ \t]*\r?\n", content):
        m = re.search(r"^---[ \t]*\r?\n(.{0,4000}?)\n---", content, re.S | re.M)
        if m:
            if re.search(r"(?im)^ms\.[\w.]+\s*:|^assetid\s*:", m.group(1)):
                out.update({
                    "found": True, "kind": "front_matter",
                    "line": 1, "evidence": "--- publishing metadata (ms.*/assetid) ---",
                })
                return out
    m = MUMPS_BANNER_RE.search(content[:2000])
    if m:
        _fill(m, "mumps_banner")
        return out
    m = EDITOR_MODELINE_RE.search(content)
    if m:
        _fill(m, "editor_modeline")
    return out


def check_copyright(content: str) -> dict:
    """返回版权/作者署名检测结论：{found, kind, line, in_head, mid_file, evidence}。

    强形态（版权标记+年份/年份范围/版权所有/著作权/ARR）全文命中；
    bare 形态（copyright 词/©，评测集 COPYRIGHT_HEAD 口径）仅头窗口命中；
    指针句/模板提示/空值元数据/gettext 串/装饰性© 豁免。
    in_head=首命中是否在头窗口（6144B），mid_file=头窗外是否另有命中。
    """
    out = {"found": False, "kind": None, "line": None, "in_head": None,
           "mid_file": False, "evidence": None}
    if not isinstance(content, str) or not content:
        return out

    def _fill(match: re.Match, kind: str) -> None:
        out.update({
            "found": True, "kind": kind,
            "line": content.count("\n", 0, match.start()) + 1,
            "in_head": match.start() < HEAD_BYTES_DEFAULT,
            "evidence": evidence_line(content, match.start()),
        })

    for match in COPYRIGHT_NOTICE_RE.finditer(content):
        if _copyright_line_exempt(content, match):
            continue
        _fill(match, "copyright")
        mid = any(
            not _copyright_line_exempt(content, m) and m.start() >= HEAD_BYTES_DEFAULT
            for m in COPYRIGHT_NOTICE_RE.finditer(content)
        )
        out["mid_file"] = mid
        return out
    bare = COPYRIGHT_HEAD_BARE_RE.search(content[:HEAD_BYTES_DEFAULT])
    if bare and not _copyright_line_exempt(content, bare):
        _fill(bare, "copyright")
        return out
    banner_match = None  # IDE 工具样板兜底：真署名优先，无真署名才报 banner
    for match in AUTHOR_ATTRIBUTION_RE.finditer(content):
        line_start = content.rfind("\n", 0, match.start()) + 1
        line_end = content.find("\n", match.start())
        hit_line = content[line_start:line_end if line_end >= 0 else len(content)]
        if AUTHOR_META_FIELD_LINE.match(hit_line):
            continue  # "author": / ms.author: 元数据键不算
        if AUTHOR_EMPTY_LINE.match(hit_line):
            continue  # 空值作者字段不算
        if GETTEXT_LINE.match(hit_line):
            continue  # gettext UI 串/注释不算
        if IDE_BANNER_RE.search(hit_line):
            if banner_match is None:
                banner_match = match
            continue
        _fill(match, "author")
        return out
    if banner_match is not None:
        _fill(banner_match, "banner")  # 工具样板：该删，但归 banner 桶而非 author
        return out
    return out


def check_license(content: str, head_bytes: int = HEAD_BYTES_DEFAULT) -> dict:
    """返回许可证判定: verdict(true/false/unresolved) + 观测字段。

    unresolved 时附带 weak_signal 字段(命中哪条弱信号),供质检 detail 直接引用。
    """
    out = {
        "verdict": "unresolved",
        "class": None,
        "line": None,
        "evidence": None,
        "in_head": None,
        "reason": "",
        "weak_signal": None,
        "mid_file_license": False,
        "mid_file_line": None,
    }
    if not isinstance(content, str) or not content.strip():
        out["reason"] = "content 缺失、非字符串或为空,无法判定"
        return out
    for cls, rx in POS_MARKERS:
        m = None
        for cand in rx.finditer(content):
            if cls == "licensed_under" and re.search(
                r"(?:released|published)", cand.group(0), re.I
            ):
                # 散文守卫：released/published under 是专辑/文章发行高频短语
                # （"the single that X released under …"），要求命中行带许可/
                # 代码上下文（2026-11-16 复核 Datchler 案例根因）
                ls = content.rfind("\n", 0, cand.start()) + 1
                le = content.find("\n", cand.start())
                line = content[ls:le if le >= 0 else len(content)]
                if not re.search(
                    r"(?i)licen[cs]e|software|source|code|terms|distribut|spdx|copyright",
                    line,
                ):
                    continue
            m = cand
            break
        if m:
            if cls in BYREF_PRONE and AMBIG_SAME_LIC.search(content):
                out["verdict"] = "false"
                out["reason"] = (
                    "命中 %s 但属 same-license-as 按引用分发(指向包级/外部许可),"
                    "文件维度质检下当前文件无许可证信息" % cls)
                return out
            out.update({
                "verdict": "true",
                "class": cls,
                "line": content.count("\n", 0, m.start()) + 1,
                "evidence": evidence_line(content, m.start()),
                "in_head": m.start() < head_bytes,
            })
            for cls2, rx2 in POS_MARKERS:
                for m2 in rx2.finditer(content):
                    if m2.start() >= head_bytes:
                        out["mid_file_license"] = True
                        if out["mid_file_line"] is None:
                            out["mid_file_line"] = content.count("\n", 0, m2.start()) + 1
            return out
    # 元数据 license 字段（license:/license=/"License :: 分类器等 key-value 声明）
    # 不算 content 里的许可证信息（2026-11-16 用户裁定），与指针类同样延迟判 false
    metadata_field_hit = None
    license_meta_field_line = re.compile(
        r"(?i)(?:^|[\n,{\s#.{])[\s:]*[\"']?licen[cs]e[\"'\s]*[:=]"  # license:/license=/"license":(行中键)
        r"|[\"']?License\s*::"                             # setup.py trove 分类器
        r"|<PackageLicen[cs]e"                             # csproj PackageLicense* 标签
    )
    pointer_hit = None
    for i, rx in enumerate(WEAK_MARKERS):
        name = WEAK_NAMES[i] if i < len(WEAK_NAMES) else "#%d" % i
        m = rx.search(content)
        if not m:
            continue
        hit_line = content[content.rfind("\n", 0, m.start()) + 1:content.find("\n", m.start()) or len(content)]
        if license_meta_field_line.search(hit_line):
            metadata_field_hit = name
            continue
        if name in POINTER_WEAK:
            pointer_hit = name
            continue
        # license 标签的值本身是 URL 才按指针降级；v1.2 的"标签后 100 字符内
        # 出现任意 URL"会误伤 "license": "MIT" 后跟 homepage/repository URL
        # 的常见 package.json 布局（2026-11-13 复核 #822/#1474 漏检根因）
        if name == "license_label" and re.search(
            r"licen[cs]e[\x22'_ \t]*[:=]\s*[\x22']?\s*https?://",
            content[m.start():m.start() + 200], re.I,
        ):
            pointer_hit = "license_label_url"
            continue
        out["weak_signal"] = name
        out["reason"] = "弱信号(%s),无许可证授权语句,规则无法判定" % name
        return out
    if metadata_field_hit:
        out["verdict"] = "false"
        out["reason"] = (
            "元数据 license 字段(%s),content 本身无许可证信息"
            "(2026-11-16 裁定:只检测 content 具体内容)" % metadata_field_hit)
        return out
    if pointer_hit:
        out["verdict"] = "false"
        out["reason"] = "许可指针/外部引用(%s),指向其他文件,当前文件无许可证信息" % pointer_hit
        return out
    if AMBIG_SAME_LIC.search(content):
        out["verdict"] = "false"
        out["reason"] = "same-license-as 按引用分发,指向包级许可,当前文件无许可证信息"
        return out
    out["verdict"] = "false"
    out["reason"] = "全文无许可证信号"
    return out
