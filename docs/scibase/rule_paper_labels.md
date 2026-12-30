# RulePaperFieldValidation Label 说明

## 实现位置

规则注册、字段映射和 Paper 专用检查位于 [rule_paper.py](../../dingo/model/rule/scibase/rule_paper.py)，共享字段检查位于 [base_check_paper.py](../../dingo/model/rule/scibase/base_check_paper.py)。

## 标签约定

下表列出标签后缀，实际结果统一添加字段名前缀，例如 `access_oa_status.oa_status_mismatch`。

显式 JSON `null` 若不符合字段约束，使用 `null` 或带子字段前缀的 `*.null`。列表元素为 `null` 时，原因中包含元素索引。允许 `null` 的字段按各自定义通过校验。

`missing_field` 由 [BaseFieldValidation.eval()](../../dingo/model/rule/scibase/base_field_validation.py) 在调用字段检查函数前检查；检查可能一次报告多个标签。没有检出错误时返回 `QUALITY_GOOD`。

统计按“字段 + 标签后缀”计数，共享后缀在不同字段分别计数；不包含 `QUALITY_GOOD`，也不包含配置了未注册字段时产生的 `<字段名>.unsupported_field`。

## 标签数量统计

| 字段 | 标签数量 |
|---|---:|
| `metadata_type` | 5 |
| `metadata_quality_tag` | 6 |
| `doi` | 7 |
| `title` | 36 |
| `abstract` | 45 |
| `language` | 4 |
| `author` | 9 |
| `resources` | 30 |
| `locations` | 55 |
| `access_is_oa` | 5 |
| `access_oa_status` | 5 |
| `access_oa_url` | 4 |
| `publication_published_date` | 5 |
| `publication_published_year` | 3 |
| `publication_venue_issn` | 4 |
| `publication_venue_biblio_volume` | 3 |
| `publication_venue_biblio_issue` | 3 |
| `publication_venue_biblio_pages` | 3 |
| `publication_venue_name` | 3 |
| `publication_venue_name_unified` | 5 |
| `references` | 23 |
| `related_works` | 23 |
| `citations` | 23 |
| `cited_by_api_url` | 4 |
| `access_xinghe_repository_has_fulltext` | 3 |
| `access_xinghe_repository_sha256` | 4 |
| `access_xinghe_repository_origin_path` | 4 |
| `access_xinghe_repository_model_name` | 5 |
| `access_xinghe_repository_model_version` | 6 |
| `primary_location` | 4 |
| `best_oa_location` | 4 |
| `access_xinghe_repository_content_length` | 3 |
| `access_xinghe_repository_content_type` | 4 |
| `access_xinghe_repository_file_format` | 5 |
| `access_xinghe_repository_file_type` | 5 |
| `access_xinghe_repository_is_broken` | 3 |
| `access_xinghe_repository_obtain_timestamp` | 2 |
| `access_xinghe_repository_origin_url` | 4 |
| `access_xinghe_repository_page_cnt` | 4 |
| `access_xinghe_repository_process_status` | 4 |
| `access_xinghe_repository_processed_path` | 4 |
| `citation_count` | 3 |
| `citation_normalized_percentile` | 10 |
| `cited_by_percentile_year` | 10 |
| `classifications` | 3 |
| `concepts` | 3 |
| `fieldsOfStudy` | 3 |
| `funding_information` | 3 |
| `fwci` | 3 |
| `identifiers` | 3 |
| `indexed_in` | 3 |
| `influential_citation_count` | 3 |
| `keywords` | 3 |
| `primary_topic` | 3 |
| `publication_publisher` | 3 |
| `publication_venue_type` | 3 |
| `reference_count` | 3 |
| `s2fieldsofstudy` | 3 |
| `topics` | 3 |
| `type` | 4 |
| `unique_id` | 4 |
| **合计** | **457** |

## metadata_type

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 检查输入对象中是否存在 `metadata_type` 字段。 |
| `wrong_type` | 字段类型错误 | 值的类型不是字符串时标记。 |
| `null` | 值为 null | 检查字段值是否为 `null`。 |
| `empty` | 值为空 | 若值为空，则标记。 |
| `unsupported_value` | 值不在限定范围内 | 值须属于 2 个限定值之一：`paper`、`ebook`。 |

## metadata_quality_tag

字符串字段，仅允许精确取值 `high`、`medium`、`low`。已接入默认字段列表，也可通过 `key_list: ["metadata_quality_tag"]` 单独检查；依赖字段 `title`、`author`、`abstract` 不必同时加入 `key_list`。

- `title`、`author` 任一为空时，必须为 `low`，优先于摘要判断。
- `title`、`author` 均非空，`abstract` 为空字符串时，必须为 `medium`。
- `title`、`author`、`abstract` 均非空时，必须为 `high`。

空值包含字段缺失、`null`、空字符串、纯空白字符串和空容器；摘要缺失或为 `null` 时也按空值处理。作者的 JSON 字符串先按现有框架归一化，例如 `"[]"` 作为空列表处理。本检查只判断完整性，各依赖字段的格式仍由对应字段检查函数校验。

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入对象中没有 `metadata_quality_tag` 字段。 |
| `null` | 值为 null | 字段值为 `null`。 |
| `wrong_type` | 字段类型错误 | 字段值不是字符串。 |
| `empty` | 值为空 | 字段值为空字符串。 |
| `unsupported_value` | 值不在限定范围内 | 值不是 `high`、`medium`、`low` 之一，大小写或首尾空白不自动修正。 |
| `quality_tag_mismatch` | 质量等级不匹配 | 值与标题、作者、摘要完整性要求的等级不一致；原因中返回应有等级。 |

## doi

论文 DOI 独立校验，`metadata_type` 不参与判定。允许以 `""` 表示没有 DOI。

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 检查输入对象中是否存在 `doi` 字段。 |
| `wrong_type` | 字段类型错误 | 值的类型不是字符串时标记。 |
| `null` | 值为 null | 字段值为 `null` 时标记。 |
| `empty` | 值仅含空白 | 字段值仅由空白字符组成时标记。 |
| `not_lowercase` | 不是小写字母 | 若 DOI 不是小写，则标记。 |
| `format_invalid` | 格式不符合要求 | DOI 去除首尾空白后不符合 `10.<4～9 位数字>/<非空后缀>`；后缀不能含空白或竖线，DOI URL 也不符合。 |
| `error_prefix` | 前缀不符合要求 | 提取 DOI 的 `/` 前缀；命中 3 个测试前缀 `10.0000`、`10.0001`、`10.5555` 时标记。 |

## title

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 检查输入对象中是否存在 `title` 字段。 |
| `wrong_type` | 字段类型错误 | 值的类型不是字符串时标记。 |
| `null` | 值为 null | 检查字段值是否为 `null`。 |
| `empty` | 值为空白 | 接受空字符串 `""`。非空字符串去除首尾空白后为空时标记。 |
| `too_short` | 内容过短 | 若去除首尾空格后长度小于 5 个字符，则标记。 |
| `too_long` | 内容过长 | 若去除首尾空格后长度大于 1000 个字符，则标记。 |
| `html_tag.formatting` | 包含普通排版标签 | 包含普通行内排版标签，如 `<i>`、`<b>`、`<strong>`、`<em>`、`<u>`、`<scp>`、`<tt>`，包括闭合标签和带属性的标签。 |
| `html_tag.structure` | 包含结构或换行标签 | 包含结构、布局或换行标签，如 `<p>`、`<div>`、`<span>`、`<br>`，包括闭合标签和带属性的标签。 |
| `html_tag.link` | 包含链接标签 | 包含 `<a>`、`<ext-link>` 等链接标签，包括闭合标签、带属性的标签及对应命名空间形式。 |
| `html_tag.media` | 包含媒体标签 | 包含 `<img>`、`<graphic>`、`<inline-graphic>` 等图片或媒体节点，包括带属性的标签及对应命名空间形式。 |
| `html_tag.namespaced` | 包含命名空间标签 | 包含 `jats:`、`ns数字:`、`xhtml:` 等命名空间前缀的 XML/JATS 标签；MathML 标签优先归入 `html_tag.math`。 |
| `html_tag.xml_comment` | 包含 XML 注释 | 包含 XML/HTML 注释片段，如 `<!-- comment -->`。 |
| `html_tag.cdata` | 包含 CDATA 内容 | 包含 CDATA 区段，如 `<![CDATA[...]]>`。 |
| `html_tag.sub_sup` | 包含上下标标签 | 包含 `<sub>`、`<sup>` 上下标标签，包括闭合标签和带属性的标签。 |
| `html_tag.math` | 包含 MathML 或公式标签 | 包含 `<math>`、`<mml:math>`、`<mrow>`、`<mi>`、`<mn>`、`<mo>`、`<msub>`、`<msup>`、`<mfrac>`、`<msqrt>`、`<inline-formula>`、`<TEX>` 等公式容器或节点。 |
| `html_tag.incomplete` | HTML/XML 标签残缺 | 标签缺少 `<` 或 `>`、内容被截断，或 XML 注释、CDATA 等结构不完整时标记。 |
| `html_tag.mismatched` | HTML/XML 标签错配 | 开闭标签不匹配、只有单侧标签、标签交叉嵌套，或出现 `<math>...</tex>` 等结构错配时标记。 |
| `html_entity.named` | 包含命名 HTML 实体 | 包含 `&名称;` 形式的命名 HTML 实体，如 `&nbsp;`、`&amp;`。 |
| `html_entity.decimal` | 包含十进制 HTML 实体 | 包含 `&#数字;` 形式的十进制 HTML 实体，如 `&#160;`。 |
| `html_entity.hex` | 包含十六进制 HTML 实体 | 包含 `&#x十六进制;` 形式的 HTML 实体，如 `&#xA0;`。 |
| `markup_tag.formatting` | 包含方括号排版标记 | 包含 `[!i]`、`[!/i]`、`[!sub]`、`[!/sub]`、`[!sup]`、`[!/sup]`、`[!]` 等非标准方括号排版标记。 |
| `markup_tag.crawler` | 包含方括号爬虫标记 | 包含 `[○!R]`、`[○!上]`、`[○!下]` 等已确认的 `[○!...]` 形式爬虫残留。 |
| `special_char.replacement` | 包含 Unicode 替换字符 | 包含 Unicode 替换字符 `�`（U+FFFD）。 |
| `special_char.control` | 包含控制字符 | 包含 U+0000～U+0008、U+000B、U+000C、U+000E～U+001F 或 U+007F；TAB、换行和回车不在此标签范围内。 |
| `special_char.private_use_area` | 包含 Unicode 私用区字符 | 包含 Unicode 基本多文种平面私用区 U+E000～U+F8FF 中的字符。 |
| `invisible_char.zero_width_space` | 包含零宽空格 | 包含零宽空格 U+200B。 |
| `invisible_char.bom` | 包含 BOM 字符 | 字段内容中包含 U+FEFF；该字符位于文本内部时通常是残留的 BOM 或零宽不换行空格。 |
| `invisible_char.zwnj` | 包含零宽不连字符 | 包含 ZWNJ（U+200C）。 |
| `invisible_char.zwj` | 包含零宽连字符 | 包含 ZWJ（U+200D）。 |
| `invisible_char.bidi_control` | 包含双向控制符 | 包含 U+200E、U+200F、U+202A～U+202E、U+2066～U+2069 等双向文本控制字符。 |
| `space_char.nbsp` | 包含不换行空格 | 包含 NBSP（U+00A0）。 |
| `space_char.typographic` | 包含排版空格 | 包含 U+2000～U+200A、U+202F、U+205F、U+3000 等排版或全角空格。 |
| `likely_placeholder` | 疑似占位内容 | 标题去除首尾空白并忽略大小写后，等于预设占位值，如 `untitled`、`[no title]`、`unknown`、`n/a`、`null`、`tbd`、`-` 或 `.`。 |
| `encoding_error` | 编码错误 | 包含常见乱码模式，如 `�`、`锟斤拷`、`烫烫烫`、`屯屯屯`、以 `Ã`/`Â` 开头的双字节乱码、`â€™` 或 `ï»¿`。 |
| `likely_conference` | 疑似会议名称 | 标题以可选年份加 `IEEE` 开头，并包含 `proceedings`、`conference`、`symposium`、`workshop` 或 `congress`。 |
| `likely_identifier` | 疑似标识符或链接 | 整个标题仅由数字、DOI、DOI URL、HTTP(S)/`www` URL，或 `s3://`、`s3a://` 路径构成。 |

## abstract

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 检查输入对象中是否存在 `abstract` 字段。 |
| `wrong_type` | 字段类型错误 | 值的类型不是字符串时标记。 |
| `null` | 值为 null | 检查字段值是否为 `null`。 |
| `empty` | 值仅含空白 | 字段值仅由空白字符组成时标记。 |
| `too_short` | 内容过短 | 非空摘要去除首尾空白后长度小于 20 个字符时标记。 |
| `too_long` | 内容过长 | 若去除首尾空格后长度大于 6000 个字符，则标记。 |
| `html_tag.formatting` | 包含普通排版标签 | 包含普通行内排版标签，如 `<i>`、`<b>`、`<strong>`、`<em>`、`<u>`、`<scp>`、`<tt>`，包括闭合标签和带属性的标签。 |
| `html_tag.structure` | 包含结构或布局标签 | 包含 `<p>`、`<br>`、`<div>`、`<span>`、`<h1>`～`<h6>`、`<pre>`、列表及表格等 HTML 结构标签。 |
| `html_tag.link` | 包含链接标签 | 包含 `<a>`、无命名空间的 `<ext-link>`、`<xref>` 等链接或交叉引用标签。 |
| `html_tag.media` | 包含媒体或不可展示节点 | 包含 `<img>`、`<inline-graphic>`、`<graphic>`、`<iframe>` 等媒体或不可直接展示的节点。 |
| `html_tag.jats` | 包含 JATS 标签 | 包含 `<jats:p>`、`<jats:title>`、`<jats:sec>`、`<jats:xref>` 等 `jats:` 前缀标签；此类标签统一归入本标签，不再重复归入结构、链接或其他命名空间标签。 |
| `html_tag.namespaced` | 包含其他命名空间标签 | 包含 `<jats1:...>`、`<ns0:...>`、`<ns3:...>`、`<xhtml:...>` 等其他 XML 命名空间标签；`jats:` 和 `mml:` 分别归入 JATS 与公式标签。 |
| `html_tag.xml_comment` | 包含 XML 注释 | 包含 XML/HTML 注释片段，如 `<!-- comment -->`。 |
| `html_tag.cdata` | 包含 CDATA 内容 | 包含 CDATA 区段，如 `<![CDATA[...]]>`。 |
| `html_tag.xml_declaration` | 包含 XML 声明 | 包含 `<?xml ...?>` 形式的 XML 声明。 |
| `html_tag.doctype` | 包含 DOCTYPE | 包含 `<!DOCTYPE ...>` 形式的 HTML/XML 文档类型声明。 |
| `html_tag.sub_sup` | 包含上下标标签 | 包含 `<sub>`、`<sup>` 上下标标签，包括闭合标签和带属性的标签。 |
| `html_tag.math` | 包含 MathML 或公式标签 | 包含 `<math>`、`<mml:math>`、MathML 子节点、`<inline-formula>`、`<disp-formula>`、`<TEX>` 等公式容器或节点。 |
| `html_tag.incomplete` | HTML/XML 标签残缺 | 标签缺少 `<` 或 `>`、内容被截断，或 XML 注释、CDATA 等结构不完整时标记。 |
| `html_tag.mismatched` | HTML/XML 标签错配 | 开闭标签不匹配、只有单侧标签、跨段或交叉嵌套，以及公式容器开闭标签不一致时标记。 |
| `html_entity.named` | 包含命名 HTML 实体 | 包含 `&名称;` 形式的命名 HTML 实体，如 `&nbsp;`、`&amp;`。 |
| `html_entity.decimal` | 包含十进制 HTML 实体 | 包含 `&#数字;` 形式的十进制 HTML 实体，如 `&#160;`。 |
| `html_entity.hex` | 包含十六进制 HTML 实体 | 包含 `&#x十六进制;` 形式的 HTML 实体，如 `&#xA0;`。 |
| `markup_tag.formatting` | 包含方括号排版标记 | 包含 `[!i]`、`[!/i]`、`[!sub]`、`[!/sub]`、`[!sup]`、`[!/sup]`、`[!]` 等非标准方括号排版标记。 |
| `markup_tag.crawler` | 包含方括号爬虫标记 | 包含 `[○!R]`、`[○!上]`、`[○!下]` 等已确认的 `[○!...]` 形式爬虫残留。 |
| `crawler_residue.etx` | 包含文本形式的 ETX | 包含 `<ETX>`、`<<ETX>>` 等可见的结束控制占位符；本标签不用于真正的 U+0003 控制字符。 |
| `crawler_residue.navigation` | 包含页面导航文本 | 包含 `<Previous page \| Next page>` 等已确认的分页或页面导航残留。 |
| `crawler_residue.template` | 包含页面模板文本 | 包含已确认的下载提示、页面栏目或其他站点模板文本。 |
| `special_char.replacement` | 包含 Unicode 替换字符 | 包含 Unicode 替换字符 `�`（U+FFFD）。 |
| `special_char.control` | 包含控制字符 | 包含 U+0000～U+0008、U+000B、U+000C、U+000E～U+001F 或 U+007F；TAB、换行和回车不在此标签范围内。 |
| `special_char.private_use_area` | 包含 Unicode 私用区字符 | 包含 Unicode 基本多文种平面私用区 U+E000～U+F8FF 中的字符。 |
| `invisible_char.zero_width_space` | 包含零宽空格 | 包含零宽空格 U+200B。 |
| `invisible_char.bom` | 包含 BOM 字符 | 字段内容中包含 U+FEFF；该字符位于文本内部时通常是残留的 BOM 或零宽不换行空格。 |
| `invisible_char.soft_hyphen` | 包含软连字符 | 包含软连字符 U+00AD。 |
| `invisible_char.zwnj` | 包含零宽不连字符 | 包含 ZWNJ（U+200C）。 |
| `invisible_char.zwj` | 包含零宽连字符 | 包含 ZWJ（U+200D）。 |
| `invisible_char.bidi_control` | 包含双向控制符 | 包含 U+200E、U+200F、U+202A～U+202E、U+2066～U+2069 等双向文本控制字符。 |
| `space_char.nbsp` | 包含不换行空格 | 包含 NBSP（U+00A0）。 |
| `space_char.typographic` | 包含排版空格 | 包含 U+2000～U+200A、U+202F、U+205F、U+3000 等排版或全角空格。 |
| `space_char.tab` | 包含 TAB | 包含 TAB（U+0009）字符。 |
| `space_char.excessive_line_break` | 换行过多 | LF、CR 或 CRLF 的数量、连续次数或文本占比超过配置阈值时标记；不因单个合法换行产生标签。 |
| `likely_placeholder` | 疑似占位内容 | 摘要去除首尾空白并忽略大小写后，等于 `n/a`、`none`、`null`、`unknown`、`-` 等，或匹配 `no abstract available`、`abstract not provided`、`unavailable` 等提示语。 |
| `encoding_error` | 编码错误 | 包含常见乱码模式，如 `�`、`锟斤拷`、`烫烫烫`、`屯屯屯`、以 `Ã`/`Â` 开头的双字节乱码、`â€™` 或 `ï»¿`。 |
| `same_title` | 内容与标题重复 | 摘要与字符串类型的非空标题去除首尾空白并忽略大小写后完全相同。 |
| `likely_identifier` | 疑似标识符或链接 | 整个摘要仅由数字、DOI、DOI URL、HTTP(S)/`www` URL，或 `s3://`、`s3a://` 路径构成。 |

## language

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 检查输入对象中是否存在 `language` 字段。 |
| `wrong_type` | 字段类型错误 | 值的类型不是字符串时标记。 |
| `null` | 值为 null | 检查字段值是否为 `null`。 |
| `unsupported_value` | 值不在限定范围内 | 值须属于 ISO 639 映射表中的 8038 个语言代码之一，例如 `zh`、`en`、`fr`、`de`。 |

## author

无作者时使用 `[]`。

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 检查输入对象中是否存在 `author` 字段。 |
| `wrong_type` | 字段类型错误 | 检查值是否为作者对象列表，并逐项检查对象属性类型。 |
| `null` | 值为 null | 字段、列表元素或作者对象中的 `name`、`orcid` 为 `null`。 |
| `invalid_keys` | key 不符合要求 | 若作者对象字段不符合要求，则标记。 |
| `empty_name` | 名称为空 | 若至少一个作者姓名去除首尾空格后为空，则标记。 |
| `duplicated_name` | 名称重复 | 非空作者名经去除首尾空白、连续空白折叠为一个空格并执行 Unicode 不区分大小写归一化后出现重复。 |
| `multiple_names` | 单项疑似包含多个作者名 | 明确的名单分隔符、姓名连接词、逗号分隔的多个人名或末尾的 `et al.`/“等”可以触发。单个姓名的首字母、常见姓名后缀，以及 CJK 姓名中的空格可通过。 |
| `invalid_separator` | 包含非法分隔符 | 作者名包含竖线、英文/中文分号，或连续两个英文/中文逗号，如 `Alice; Bob`、`张三，，李四`。 |
| `invalid_orcid` | ORCID 不合法 | 非空 ORCID 不符合 `https://orcid.org/0000-0000-0000-000X` 形式，或未通过 MOD 11-2 校验位计算；空字符串允许。 |

## resources

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入对象中没有 `resources` 字段。 |
| `null` | 值为 null | `resources` 或其列表元素为 `null`。 |
| `wrong_type` | 结构类型错误 | `resources` 不是列表，或列表元素不是对象。 |
| `missing_key` | 对象键缺失 | 缺少 `resource_original_url`、`resource_download_url`、`resource_name`、`resource_path`、`resource_type` 或 `resource_download_status`。 |
| `resource_original_url.null` | 值为 null | `resource_original_url` 为 `null`。 |
| `resource_original_url.wrong_type` | 原始 URL 类型错误 | 值不是字符串。 |
| `resource_original_url.empty` | 原始 URL 为空 | 值为空字符串或仅含空白字符。 |
| `resource_original_url.invalid_url` | 原始 URL 格式错误 | 值不是带主机的 HTTP(S) 绝对 URL。 |
| `resource_download_url.null` | 值为 null | `resource_download_url` 为 `null`。 |
| `resource_download_url.wrong_type` | 下载 URL 类型错误 | 值不是字符串。 |
| `resource_download_url.invalid_url` | 下载 URL 格式错误 | 非空值必须是带主机的 HTTP(S) 绝对 URL。无下载 URL 时填写 `""`。 |
| `resource_name.null` | 值为 null | `resource_name` 为 `null`。 |
| `resource_name.wrong_type` | 名称类型错误 | 值不是字符串。 |
| `resource_name.empty` | 名称为空 | 值为空字符串或仅含空白字符。 |
| `resource_path.null` | 值为 null | `resource_path` 为 `null`。 |
| `resource_path.wrong_type` | 路径类型错误 | 值不是字符串。 |
| `resource_path.empty_when_downloading` | 下载中路径为空 | 状态为 `downloaded` 或 `partial` 时，字符串路径为空或仅含空白字符。 |
| `resource_path.unempty_when_undownloading` | 未下载路径非空 | 状态为 `pending` 或 `failed` 时，路径不严格等于空字符串。 |
| `resource_type.null` | 值为 null | `resource_type` 或其列表元素为 `null`。 |
| `resource_type.wrong_type` | 资源类型字段类型错误 | 值不是字符串列表，或含有非字符串元素。 |
| `resource_type.empty` | 资源类型为空 | 列表为空。 |
| `resource_type.not_lowercase` | 资源类型非小写 | 至少一个字符串包含大写字母。 |
| `resource_type.unsupported_value` | 资源类型不在限定范围内 | 每个值须为 `code`、`dataset`、`model`、`notebook`、`runtime_environment`、`experimental_workflow`、`documentation`、`supplementary_material`、`source_data` 或 `other`。 |
| `resource_type.duplicate` | 资源类型重复 | 列表中存在重复字符串。 |
| `resource_type.other_conflict` | 资源类型互斥冲突 | `other` 与任一明确类型同时出现。 |
| `resource_download_status.null` | 值为 null | `resource_download_status` 为 `null`。 |
| `resource_download_status.wrong_type` | 下载状态类型错误 | 值不是字符串。 |
| `resource_download_status.empty` | 下载状态为空 | 值为空字符串或仅含空白字符。 |
| `resource_download_status.not_lowercase` | 下载状态非小写 | 字符串包含大写字母。 |
| `resource_download_status.unsupported_value` | 下载状态不在限定范围内 | 值不是 `pending`、`downloaded`、`partial`、`failed` 之一。 |

## locations

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 检查输入对象中是否存在 `locations` 字段。 |
| `wrong_type` | 字段类型错误 | 值不是对象列表时标记；空列表 `[]` 允许通过，空字符串、空对象或非对象列表项均不符合要求。 |
| `null` | 值为 null | `locations` 或其列表元素为 `null`。 |
| `empty` | 列表项为空 | 列表中存在空对象 `{}` 时标记，并继续检查下一个对象。 |
| `missing_key` | key 缺失 | 缺少 `license`、`is_oa`、`pdf_url`、`landing_page_url`、`source_url`、`origin_url`、`source`、`version`、`is_published`、`is_accepted` 或 `meta_db_name`。允许额外 key。 |
| `<URL 字段>.null` | 值为 null | `pdf_url`、`landing_page_url`、`source_url` 或 `origin_url` 为 `null`。 |
| `<URL 字段>.wrong_type` | URL 类型错误 | `pdf_url`、`landing_page_url`、`source_url` 或 `origin_url` 的值不是字符串。 |
| `<URL 字段>.invalid_url` | URL 格式错误 | 以上任一 URL 字段的非空值不是带主机的 HTTP(S) 绝对 URL。 |
| `urls.empty` | URL 全为空 | 四个 URL 字段均为 `""`。 |
| `meta_db_name.null` | 值为 null | `meta_db_name` 为 `null`。 |
| `meta_db_name.wrong_type` | 元数据源类型错误 | `meta_db_name` 不是字符串。 |
| `meta_db_name.empty` | 元数据源为空 | `meta_db_name` 为空字符串或仅含空白字符。 |
| `is_oa.null` | OA 标记为 null | `is_oa` 为 `null` 时标记，先于类型检查。 |
| `is_oa.wrong_type` | OA 标记类型错误 | `is_oa` 不是字符串时标记，包括布尔值、数字、列表和对象。`null` 单独标记为 `is_oa.null`。 |
| `is_oa.empty` | OA 标记为空 | `is_oa` 为空字符串 `""` 时标记，先于取值检查。 |
| `is_oa.unsupported_value` | OA 标记不合法 | 字符串 `is_oa` 仅允许 `"true"`、`"false"`、`"unknown"`；其他字符串均不合法。空字符串单独标记为 `is_oa.empty`。 |
| `license.null` | 许可证为 null | `license` 为 `null` 时标记，先于类型检查。 |
| `license.wrong_type` | 许可证类型错误 | `license` 不是字符串时标记，包括布尔值、数字、列表和对象。`null` 单独标记为 `license.null`。 |
| `license.unsupported_value` | 许可证不合法 | `license` 仅允许字符串：`cc-by`、`cc-by-nc`、`cc-by-sa`、`cc-by-nd`、`cc-by-nc-sa`、`cc-by-nc-nd`、`other-oa`、`cc0`、`""`、`public-domain`、`publisher-specific-oa`、`publisher-specific`、`wiley-specific`、`elsevier-specific`、`oup-specific`、`acs-specific`、`rsc-specific`、`iop-specific`、`unspecified-oa`、`implied-oa`、`nonexclusive-distrib`、`gpl-v1`、`gpl-v2`、`gpl-v3`、`mit`、`apache-2-0`、`isc`、`ogl-c`、`pd`。 |
| `source.wrong_type` | 来源类型错误 | `source` 可以为 `null`，非 `null` 值须为对象。 |
| `source.empty` | 来源为空 | `source` 是空对象 `{}` 时标记，跳过其内部检查，继续检查后续对象。 |
| `source.missing_key` | 来源 key 缺失 | 非空 `source` 缺少以下任一 key 时逐项标记：`id`、`display_name`、`issn_l`、`issn`、`is_oa`、`is_in_doaj`、`is_core`、`listed_in`、`type`、`host_organization`、`host_organization_name`、`host_organization_lineage`、`host_organization_lineage_names`。允许额外 key。 |
| `source.<字段>.null` | 列表元素为 null | `issn`、`listed_in`、`host_organization_lineage` 或 `host_organization_lineage_names` 的列表元素为 `null`。 |
| `source.<字段>.wrong_type` | 来源字段类型错误 | 子字段为 `null` 时保留原值。`id`、`display_name`、`issn_l`、`type`、`host_organization` 和 `host_organization_name` 的非空值为字符串。`is_oa`、`is_in_doaj` 和 `is_core` 接受 JSON 布尔值 `true`、`false`，也兼容 MySQL 读取时可能返回的整数 `0` 和 `1`。`issn`、`listed_in`、`host_organization_lineage` 和 `host_organization_lineage_names` 的非空值为 JSON 字符串数组，允许空数组 `[]`。 |
| `version.null` | 版本为 null | `version` 为 `null` 时标记，先于类型检查。 |
| `version.wrong_type` | 版本类型错误 | `version` 不是字符串时标记，包括布尔值、数字、列表和对象。`null` 单独标记为 `version.null`。 |
| `version.unsupported_value` | 版本不合法 | 字符串 `version` 仅允许 `publishedVersion`、`acceptedVersion`、`submittedVersion`；空字符串 `""` 允许通过，不再检查取值。区分大小写，其他字符串不合法。 |
| `is_published.wrong_type` | 发布标记类型错误 | `is_published` 不是布尔值，也不是整数 `0`/`1` 时标记。整数 `0` 视为 false，`1` 视为 true；字符串仍不符合要求。`null` 允许通过，不再检查与 `version` 的一致性。 |
| `is_published.version_mismatch` | 发布标记与版本不一致 | `is_published` 非 `null` 时，`version` 为 `publishedVersion` 必须为 true 或 `1`；其他情况必须为 false 或 `0`，包括版本缺失或非法。 |
| `is_accepted.wrong_type` | 接收标记类型错误 | `is_accepted` 不是布尔值，也不是整数 `0`/`1` 时标记。整数 `0` 视为 false，`1` 视为 true；字符串仍不符合要求。`null` 允许通过，不再检查与 `version` 的一致性。 |
| `is_accepted.version_mismatch` | 接收标记与版本不一致 | `is_accepted` 非 `null` 时，`version` 为 `publishedVersion` 或 `acceptedVersion` 必须为 true；其他情况必须为 false，包括版本缺失或非法。 |

逐项累积错误；缺失 key 时跳过该 key 的值检查，继续检查其他 key 和后续对象。标签与原因逐条对应，同类错误可出现多次，原因中包含对象索引和 key。

## access_is_oa

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 检查输入对象中是否存在 `access_is_oa` 字段。 |
| `null` | 值为 null | 字段值为 `null` 时标记。 |
| `wrong_type` | 字段类型错误 | 值不是字符串时标记，包括布尔值 `true` / `false`。 |
| `empty` | 值为空 | 值为空字符串 `""` 时标记。 |
| `unsupported_value` | 值不在限定范围内 | 仅允许小写字符串 `"true"`、`"false"`、`"unknown"`；不去除首尾空白或转换大小写。 |

## access_oa_status

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 检查输入对象中是否存在 `access_oa_status` 字段。 |
| `null` | 值为 null | 字段值为 `null` 时标记。 |
| `wrong_type` | 字段类型错误 | 值不是字符串时标记。 |
| `unsupported_value` | 值不在限定范围内 | 仅允许 `diamond`、`gold`、`green`、`hybrid`、`bronze`、`closed` 和空字符串 `""`。 |
| `oa_status_mismatch` | OA 状态不一致 | `access_is_oa="false"` 时必须为 `closed`；`access_is_oa="true"` 时不能为 `closed`。 |

## access_oa_url

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 检查输入对象中是否存在 `access_oa_url` 字段。 |
| `wrong_type` | 字段类型错误 | 值不是字符串时标记。 |
| `null` | 值为 null | 检查字段值是否为 `null`。 |
| `invalid_url` | URL 不合法 | 非空值必须是带主机的 HTTP(S) 绝对 URL。空字符串 `""` 允许。 |

## publication_published_date

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 检查输入对象中是否存在 `publication_published_date` 字段。 |
| `wrong_type` | 字段类型错误 | 值的类型不是字符串时标记。 |
| `null` | 值为 null | 检查字段值是否为 `null`。 |
| `invalid_format` | 格式不符合要求 | 若不符合 YYYY-MM-DD 格式，则标记。 |
| `invalid_date` | 日期不合法 | 若不是有效日历日期，则标记。 |

## publication_published_year

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 检查输入对象中是否存在 `publication_published_year` 字段。 |
| `wrong_type` | 字段类型错误 | 值的类型不是整数时标记。 |
| `out_of_range` | 数值超出有效范围 | 若年份超出有效范围，则标记。 |

## publication_venue_issn

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 检查输入对象中是否存在 `publication_venue_issn` 字段。 |
| `wrong_type` | 字段类型错误 | 值不是字符串列表时标记。 |
| `null` | 值为 null | 字段或列表元素为 `null`。 |
| `invalid_format` | 格式不符合要求 | 若ISSN 格式或校验位错误，则标记。 |

## publication_venue_biblio_volume

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 检查输入对象中是否存在 `publication_venue_biblio_volume` 字段。 |
| `wrong_type` | 字段类型错误 | 值的类型不是字符串时标记。 |
| `null` | 值为 null | 检查字段值是否为 `null`。 |

## publication_venue_biblio_issue

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 检查输入对象中是否存在 `publication_venue_biblio_issue` 字段。 |
| `wrong_type` | 字段类型错误 | 值的类型不是字符串时标记。 |
| `null` | 值为 null | 检查字段值是否为 `null`。 |

## publication_venue_biblio_pages

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 检查输入对象中是否存在 `publication_venue_biblio_pages` 字段。 |
| `wrong_type` | 字段类型错误 | 值的类型不是字符串时标记。 |
| `null` | 值为 null | 检查字段值是否为 `null`。 |

## publication_venue_name

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入对象中没有 `publication_venue_name` 字段。 |
| `null` | 值为 null | 字段值为 `null`。 |
| `wrong_type` | 字段类型错误 | 值须为字符串，允许 `""`。 |

## publication_venue_name_unified

论文规则使用飞书《期刊字典标准化》V2（2026-07-14）的两张执行映射表。先匹配原刊名和去除首尾空白并转为大写的 ISSN；只有未命中复合映射时才按原刊名精确匹配。多个 ISSN 命中相同目标时采用该目标，命中不同目标或两张表都未命中时保留原刊名。

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 检查输入对象中是否存在 `publication_venue_name_unified` 字段。 |
| `wrong_type` | 字段类型错误 | 检查当前字段及其依赖字段的类型是否符合要求。 |
| `null` | 值为 null | 检查字段值是否为 `null`。 |
| `missing_dependency` | 缺少依赖字段 | 若缺少期刊原始名称，无法校验，则标记。 |
| `mismatch` | 值与预期不一致 | 若与预期统一名称不一致，则标记。 |

## references

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 检查输入对象中是否存在 `references` 字段。 |
| `wrong_type` | 字段类型错误 | 检查值是否为列表，并逐项检查列表项类型。 |
| `null` | 值为 null | 字段或列表元素为 `null`。 |
| `empty` | 值为空 | 若`id_type` 或非 DOI 标识符为空，则标记。 |
| `invalid_keys` | key 不符合要求 | 若列表项字段不符合要求，则标记。 |
| `title_null` | 标题为 null | 检查列表项中的 `title` 是否为 `null`。 |
| `title_wrong_type` | 标题类型错误 | 列表项中的 `title` 不是字符串时标记。 |
| `title_html_tag_layout` | 标题包含 HTML 排版标签 | 列表项的 `title` 包含 HTML 排版标签，如 `<i>`、`<b>`、`<p>`、`<br>`、`<sup>`、`<sub>`、`<em>`、`<strong>`、`<span>`、`<div>`、`<u>`、`<scp>`、`<tt>`。 |
| `title_html_tag_math` | 标题包含 MathML 标签 | 列表项的 `title` 包含 MathML 标签，如 `<math>`、`<mrow>`、`<mi>`、`<mn>`、`<mo>`、`<msub>`、`<mfrac>`、`<msqrt>` 等，也匹配 `mml:` 前缀。 |
| `title_html_tag_xml_comment` | 标题包含 XML 注释 | 列表项的 `title` 包含 XML/HTML 注释片段，如 `<!-- comment -->`。 |
| `title_html_tag_cdata` | 标题包含 CDATA 内容 | 列表项的 `title` 包含 CDATA 区段，如 `<![CDATA[...]]>`。 |
| `title_html_entity_named` | 标题包含命名 HTML 实体 | 列表项的 `title` 包含 `&名称;` 形式的命名 HTML 实体，如 `&nbsp;`、`&amp;`。 |
| `title_html_entity_decimal` | 标题包含十进制 HTML 实体 | 列表项的 `title` 包含 `&#数字;` 形式的十进制 HTML 实体，如 `&#160;`。 |
| `title_html_entity_hex` | 标题包含十六进制 HTML 实体 | 列表项的 `title` 包含 `&#x十六进制;` 形式的 HTML 实体，如 `&#xA0;`。 |
| `title_special_char_invisible` | 标题包含不可见字符 | 列表项的 `title` 包含 U+2000～U+200F、U+202F、U+205F、U+3000、U+FEFF、U+00A0 或 U+2060～U+206F 中的字符。 |
| `title_special_char_replacement` | 标题包含 Unicode 替换字符 | 列表项的 `title` 包含 Unicode 替换字符 `�`（U+FFFD）。 |
| `title_special_char_control` | 标题包含控制字符 | 列表项的 `title` 包含 U+0000～U+0008、U+000B、U+000C、U+000E～U+001F 或 U+007F；TAB、换行和回车除外。 |
| `title_special_char_markup` | 标题包含方括号排版标记 | 列表项的 `title` 包含 `[!i]`、`[!/i]`、`[!sub]`、`[!/sup]`、`[!]`、`[○!R]`、`[○!上]`、`[○!下]` 等标记。 |
| `id_empty` | 标识符为空 | 若DOI 为空，则标记。 |
| `id_wrong_type` | 标识符类型错误 | 当标识符类型为 DOI 时，标识符值不是字符串则标记。 |
| `id_not_lowercase` | 标识符字母大小写不符合要求 | 若DOI 不是小写，则标记。 |
| `id_format_invalid` | 标识符格式不符合要求 | 若DOI 格式错误，则标记。 |
| `id_error_prefix` | 标识符前缀不符合要求 | 当标识符类型为 DOI 时，检查前缀是否命中 3 个测试前缀：`10.0000`、`10.0001`、`10.5555`。 |

## related_works

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 检查输入对象中是否存在 `related_works` 字段。 |
| `wrong_type` | 字段类型错误 | 检查值是否为列表，并逐项检查列表项类型。 |
| `null` | 值为 null | 字段或列表元素为 `null`。 |
| `empty` | 值为空 | 若`id_type` 或非 DOI 标识符为空，则标记。 |
| `invalid_keys` | key 不符合要求 | 若列表项字段不符合要求，则标记。 |
| `title_null` | 标题为 null | 检查列表项中的 `title` 是否为 `null`。 |
| `title_wrong_type` | 标题类型错误 | 列表项中的 `title` 不是字符串时标记。 |
| `title_html_tag_layout` | 标题包含 HTML 排版标签 | 列表项的 `title` 包含 HTML 排版标签，如 `<i>`、`<b>`、`<p>`、`<br>`、`<sup>`、`<sub>`、`<em>`、`<strong>`、`<span>`、`<div>`、`<u>`、`<scp>`、`<tt>`。 |
| `title_html_tag_math` | 标题包含 MathML 标签 | 列表项的 `title` 包含 MathML 标签，如 `<math>`、`<mrow>`、`<mi>`、`<mn>`、`<mo>`、`<msub>`、`<mfrac>`、`<msqrt>` 等，也匹配 `mml:` 前缀。 |
| `title_html_tag_xml_comment` | 标题包含 XML 注释 | 列表项的 `title` 包含 XML/HTML 注释片段，如 `<!-- comment -->`。 |
| `title_html_tag_cdata` | 标题包含 CDATA 内容 | 列表项的 `title` 包含 CDATA 区段，如 `<![CDATA[...]]>`。 |
| `title_html_entity_named` | 标题包含命名 HTML 实体 | 列表项的 `title` 包含 `&名称;` 形式的命名 HTML 实体，如 `&nbsp;`、`&amp;`。 |
| `title_html_entity_decimal` | 标题包含十进制 HTML 实体 | 列表项的 `title` 包含 `&#数字;` 形式的十进制 HTML 实体，如 `&#160;`。 |
| `title_html_entity_hex` | 标题包含十六进制 HTML 实体 | 列表项的 `title` 包含 `&#x十六进制;` 形式的 HTML 实体，如 `&#xA0;`。 |
| `title_special_char_invisible` | 标题包含不可见字符 | 列表项的 `title` 包含 U+2000～U+200F、U+202F、U+205F、U+3000、U+FEFF、U+00A0 或 U+2060～U+206F 中的字符。 |
| `title_special_char_replacement` | 标题包含 Unicode 替换字符 | 列表项的 `title` 包含 Unicode 替换字符 `�`（U+FFFD）。 |
| `title_special_char_control` | 标题包含控制字符 | 列表项的 `title` 包含 U+0000～U+0008、U+000B、U+000C、U+000E～U+001F 或 U+007F；TAB、换行和回车除外。 |
| `title_special_char_markup` | 标题包含方括号排版标记 | 列表项的 `title` 包含 `[!i]`、`[!/i]`、`[!sub]`、`[!/sup]`、`[!]`、`[○!R]`、`[○!上]`、`[○!下]` 等标记。 |
| `id_empty` | 标识符为空 | 若DOI 为空，则标记。 |
| `id_wrong_type` | 标识符类型错误 | 当标识符类型为 DOI 时，标识符值不是字符串则标记。 |
| `id_not_lowercase` | 标识符字母大小写不符合要求 | 若DOI 不是小写，则标记。 |
| `id_format_invalid` | 标识符格式不符合要求 | 若DOI 格式错误，则标记。 |
| `id_error_prefix` | 标识符前缀不符合要求 | 当标识符类型为 DOI 时，检查前缀是否命中 3 个测试前缀：`10.0000`、`10.0001`、`10.5555`。 |

## citations

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 检查输入对象中是否存在 `citations` 字段。 |
| `wrong_type` | 字段类型错误 | 检查值是否为列表，并逐项检查列表项类型。 |
| `null` | 值为 null | 字段或列表元素为 `null`。 |
| `empty` | 值为空 | 若`id_type` 或非 DOI 标识符为空，则标记。 |
| `invalid_keys` | key 不符合要求 | 若列表项字段不符合要求，则标记。 |
| `title_null` | 标题为 null | 检查列表项中的 `title` 是否为 `null`。 |
| `title_wrong_type` | 标题类型错误 | 列表项中的 `title` 不是字符串时标记。 |
| `title_html_tag_layout` | 标题包含 HTML 排版标签 | 列表项的 `title` 包含 HTML 排版标签，如 `<i>`、`<b>`、`<p>`、`<br>`、`<sup>`、`<sub>`、`<em>`、`<strong>`、`<span>`、`<div>`、`<u>`、`<scp>`、`<tt>`。 |
| `title_html_tag_math` | 标题包含 MathML 标签 | 列表项的 `title` 包含 MathML 标签，如 `<math>`、`<mrow>`、`<mi>`、`<mn>`、`<mo>`、`<msub>`、`<mfrac>`、`<msqrt>` 等，也匹配 `mml:` 前缀。 |
| `title_html_tag_xml_comment` | 标题包含 XML 注释 | 列表项的 `title` 包含 XML/HTML 注释片段，如 `<!-- comment -->`。 |
| `title_html_tag_cdata` | 标题包含 CDATA 内容 | 列表项的 `title` 包含 CDATA 区段，如 `<![CDATA[...]]>`。 |
| `title_html_entity_named` | 标题包含命名 HTML 实体 | 列表项的 `title` 包含 `&名称;` 形式的命名 HTML 实体，如 `&nbsp;`、`&amp;`。 |
| `title_html_entity_decimal` | 标题包含十进制 HTML 实体 | 列表项的 `title` 包含 `&#数字;` 形式的十进制 HTML 实体，如 `&#160;`。 |
| `title_html_entity_hex` | 标题包含十六进制 HTML 实体 | 列表项的 `title` 包含 `&#x十六进制;` 形式的 HTML 实体，如 `&#xA0;`。 |
| `title_special_char_invisible` | 标题包含不可见字符 | 列表项的 `title` 包含 U+2000～U+200F、U+202F、U+205F、U+3000、U+FEFF、U+00A0 或 U+2060～U+206F 中的字符。 |
| `title_special_char_replacement` | 标题包含 Unicode 替换字符 | 列表项的 `title` 包含 Unicode 替换字符 `�`（U+FFFD）。 |
| `title_special_char_control` | 标题包含控制字符 | 列表项的 `title` 包含 U+0000～U+0008、U+000B、U+000C、U+000E～U+001F 或 U+007F；TAB、换行和回车除外。 |
| `title_special_char_markup` | 标题包含方括号排版标记 | 列表项的 `title` 包含 `[!i]`、`[!/i]`、`[!sub]`、`[!/sup]`、`[!]`、`[○!R]`、`[○!上]`、`[○!下]` 等标记。 |
| `id_empty` | 标识符为空 | 若DOI 为空，则标记。 |
| `id_wrong_type` | 标识符类型错误 | 当标识符类型为 DOI 时，标识符值不是字符串则标记。 |
| `id_not_lowercase` | 标识符字母大小写不符合要求 | 若DOI 不是小写，则标记。 |
| `id_format_invalid` | 标识符格式不符合要求 | 若DOI 格式错误，则标记。 |
| `id_error_prefix` | 标识符前缀不符合要求 | 当标识符类型为 DOI 时，检查前缀是否命中 3 个测试前缀：`10.0000`、`10.0001`、`10.5555`。 |

## cited_by_api_url

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 检查输入对象中是否存在 `cited_by_api_url` 字段。 |
| `wrong_type` | 字段类型错误 | 值的类型不是字符串时标记。 |
| `null` | 值为 null | 检查字段值是否为 `null`。 |
| `invalid_url` | URL 不合法 | 非空字符串须为 HTTP(S) URL，且不能含未转义的空格、制表符或其他空白字符。 |

## access_xinghe_repository_has_fulltext

全文相关字段的条件校验在此字段缺失时按 `false` 处理。

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入对象中没有 `access_xinghe_repository_has_fulltext` 字段。 |
| `null` | 值为 null | 字段值为 `null`。 |
| `wrong_type` | 字段类型错误 | 归一化后须为布尔值。SQL 返回的 `0`、`1` 及对应的布尔字符串会先转为布尔值。 |

## access_xinghe_repository_sha256

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 检查输入对象中是否存在 `access_xinghe_repository_sha256` 字段。 |
| `wrong_type` | 字段类型错误 | SHA256 须为字符串，全文状态须为布尔值。 |
| `null` | 值为 null | 字段或关联的全文状态标记为 `null`。 |
| `required` | 必填值为空 | 有全文时，SHA256 为 `""`。无全文时允许 `""`。 |

## access_xinghe_repository_origin_path

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 检查输入对象中是否存在 `access_xinghe_repository_origin_path` 字段。 |
| `null` | 值为 null | 字段或关联的全文状态标记为 `null`。 |
| `wrong_type` | 字段类型错误 | 检查当前字段的类型，并检查相关全文状态标记的类型。 |
| `required` | 必填值为空 | 若存在全文时原始路径不能为空，则标记。 |

## access_xinghe_repository_model_name

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 检查输入对象中是否存在 `access_xinghe_repository_model_name` 字段。 |
| `null` | 值为 null | 字段值为 `null`。 |
| `wrong_type` | 字段类型错误 | 值的类型不是字符串时标记。 |
| `required` | 必填值为空 | 若处理成功时模型名称不能为空，则标记。 |
| `unsupported_value` | 值不在限定范围内 | 值须属于 2 个限定值之一：`mineru`、`llm-web-kit`。 |

## access_xinghe_repository_model_version

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 检查输入对象中是否存在 `access_xinghe_repository_model_version` 字段。 |
| `null` | 值为 null | 字段值为 `null`。 |
| `wrong_type` | 字段类型错误 | 值的类型不是字符串时标记。 |
| `required` | 必填值为空 | 若当前条件下模型版本不能为空，则标记。 |
| `unsupported_value` | 值不在限定范围内 | 值须属于 4 个限定值之一：`1.3.1`、`2`、`2.5`、`4.1.1`。 |
| `model_mismatch` | 模型版本与模型名称不匹配 | `mineru` 只允许 `1.3.1`、`2`、`2.5`，`llm-web-kit` 只允许 `4.1.1`。 |

## primary_location

两个位置对象的子字段允许为 `null`。非空的 `is_oa`、`is_published` 和 `is_accepted` 须为布尔值，兼容 SQL 返回的整数 `0`、`1`。除 `source` 对象外，其余非空子字段须为字符串。`source` 中的 `is_oa`、`is_in_doaj`、`is_core` 使用相同布尔规则，`issn`、`listed_in`、`host_organization_lineage` 和 `host_organization_lineage_names` 须为字符串数组，其余已定义的非空子字段须为字符串。

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 检查输入对象中是否存在 `primary_location` 字段。 |
| `wrong_type` | 字段类型错误 | 位置对象、`source` 或其子字段类型不符合要求。原因标明出错的字段路径。 |
| `empty` | 值为空对象 | 值为空对象 `{}` 时标记。 |
| `missing_key` | key 缺失 | 非空位置对象缺少以下任一 key 时标记：`id`、`source`、`landing_page_url`、`pdf_url`、`is_oa`、`is_published`、`raw_source_name`、`raw_type`、`provenance`、`license`、`license_id`、`version`、`is_accepted`。其 `source` 对象还须包含：`id`、`display_name`、`issn_l`、`issn`、`is_oa`、`is_in_doaj`、`is_core`、`host_organization`、`host_organization_name`、`host_organization_lineage`、`host_organization_lineage_names`、`type`。允许额外 key。 |

## best_oa_location

子字段值使用与 `primary_location` 相同的类型规则。

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 检查输入对象中是否存在 `best_oa_location` 字段。 |
| `wrong_type` | 字段类型错误 | 位置对象、`source` 或其子字段类型不符合要求。原因标明出错的字段路径。 |
| `empty` | 值为空对象 | 值为空对象 `{}` 时标记。 |
| `missing_key` | key 缺失 | 非空对象缺少以下任一 key 时标记：`id`、`source`、`landing_page_url`、`pdf_url`、`is_oa`、`is_published`、`raw_source_name`、`raw_type`、`provenance`、`license`、`license_id`、`version`、`is_accepted`。允许额外 key。 |

## access_xinghe_repository_content_length

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入对象中没有 `access_xinghe_repository_content_length` 字段。 |
| `wrong_type` | 字段类型错误 | 值允许为整数或 `null`，布尔值按类型错误处理。 |
| `out_of_range` | 长度超出范围 | 文件长度小于 0。 |

## access_xinghe_repository_content_type

接受 `audio/vnd.wave`、`audio/wav`、`audio/wave`、`audio/x-aiff`、`audio/x-pn-wav` 和 `audio/x-wav` 六种音频别名。

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入对象中没有 `access_xinghe_repository_content_type` 字段。 |
| `null` | 值为 null | 字段值为 `null`。 |
| `wrong_type` | 字段类型错误 | 值须为字符串。 |
| `unsupported_value` | MIME 类型不受支持 | 允许 `""`。非空字符串须匹配随包附带的 MIME 类型清单，忽略大小写。 [MIME 清单来源](https://mimetype.io/all-types) |

## access_xinghe_repository_file_format

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入对象中没有 `access_xinghe_repository_file_format` 字段。 |
| `null` | 值为 null | 字段值为 `null`。 |
| `wrong_type` | 字段类型错误 | 值须为字符串。 |
| `empty` | 值为空字符串 | `access_xinghe_repository_has_fulltext` 为 `true` 且此字段为 `""` 时标记。 |
| `unsupported_value` | 文件格式不受支持 | 非空字符串须为 libmagic 5.48 的扩展名、`html`、`ogg` 或 `unknown`，忽略大小写。 [扩展名清单来源](https://github.com/file/file/tree/FILE5_48/magic/Magdir) |

## access_xinghe_repository_file_type

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入对象中没有 `access_xinghe_repository_file_type` 字段。 |
| `null` | 值为 null | 字段值为 `null`。 |
| `wrong_type` | 字段类型错误 | 值须为字符串。 |
| `empty` | 值为空字符串 | `access_xinghe_repository_has_fulltext` 为 `true` 且此字段为 `""` 时标记。 |
| `unsupported_value` | 文件类型不受支持 | 非空字符串须为 `paper`、`ebook`、`textbook`、`patent`、`report` 或 `other`。 |

## access_xinghe_repository_is_broken

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入对象中没有 `access_xinghe_repository_is_broken` 字段。 |
| `wrong_type` | 字段类型错误 | 值须为整数或 `null`，布尔值按类型错误处理。 |
| `unsupported_value` | 损坏状态不受支持 | 整数状态须为 `0`（正常）、`1`（损坏）、`2`（大 PDF 未检测）或 `3`（非 PDF 未检测）。 [文件完整性校验](https://aicarrier.feishu.cn/wiki/SV6nwCSfcirKZ3kXpA2c1XjmnIc) |

## access_xinghe_repository_obtain_timestamp

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入对象中没有 `access_xinghe_repository_obtain_timestamp` 字段。 |
| `wrong_type` | 字段类型错误 | 值须为整数形式的 Unix 秒数或 `null`。浮点数、布尔值和字符串均触发此标签。 |

## access_xinghe_repository_origin_url

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入对象中没有 `access_xinghe_repository_origin_url` 字段。 |
| `null` | 值为 null | 字段值为 `null`。 |
| `wrong_type` | 字段类型错误 | 值须为字符串。 |
| `invalid_url` | URL 格式错误 | 非空值须为带主机的 HTTP(S) 绝对 URL，允许 `""`。 |

## access_xinghe_repository_page_cnt

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入对象中没有 `access_xinghe_repository_page_cnt` 字段。 |
| `required` | 必填值为空 | `access_xinghe_repository_has_fulltext=true` 且页数为 `null` 时标记。 |
| `wrong_type` | 字段类型错误 | 值须为整数，布尔值按类型错误处理。无全文时允许 `null`。 |
| `out_of_range` | 页数超出范围 | 页数小于 0。 [文件完整性校验](https://aicarrier.feishu.cn/wiki/SV6nwCSfcirKZ3kXpA2c1XjmnIc) |

## access_xinghe_repository_process_status

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入对象中没有 `access_xinghe_repository_process_status` 字段。 |
| `required` | 必填值为空 | `access_xinghe_repository_has_fulltext=true` 且处理状态为 `null` 时标记。 |
| `wrong_type` | 字段类型错误 | 值须为整数，布尔值按类型错误处理。无全文时允许 `null`。 |
| `unsupported_value` | 处理状态不受支持 | 值须为 `0`（未处理）或 `1`（已处理）。 |

## access_xinghe_repository_processed_path

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入对象中没有 `access_xinghe_repository_processed_path` 字段。 |
| `null` | 值为 null | 字段值为 `null`。 |
| `wrong_type` | 字段类型错误 | 值须为字符串。 |
| `required` | 处理后路径为空 | `access_xinghe_repository_process_status` 为整数 `1` 或字符串 `"1"` 时，路径必须有非空白内容。 |

## citation_count

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入对象中没有 `citation_count` 字段。 |
| `wrong_type` | 字段类型错误 | 值须为整数或 `null`，布尔值按类型错误处理。 |
| `out_of_range` | 被引次数超出范围 | 被引次数小于 0。 |

## citation_normalized_percentile

字段定义见 [OpenAlex Works 属性](https://help.openalex.org/data/works/attributes/)。

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入对象中没有 `citation_normalized_percentile` 字段。 |
| `wrong_type` | 字段类型错误 | 值须为对象或 `null`。 |
| `missing_key` | 子键缺失 | 对象须包含 `value`、`is_in_top_1_percent` 和 `is_in_top_10_percent`。 |
| `value.null` | 值为 null | `value` 为 `null`。 |
| `value.wrong_type` | 百分位值类型错误 | `value` 须为整数、浮点数或数据库 `DECIMAL` 对应的 `decimal.Decimal`。布尔值和字符串触发此标签。 |
| `value.out_of_range` | 百分位值超出范围 | `value` 须为 0 到 1 之间的有限数，含边界。 |
| `is_in_top_1_percent.null` | 值为 null | `is_in_top_1_percent` 为 `null`。 |
| `is_in_top_1_percent.wrong_type` | 前 1% 标记类型错误 | `is_in_top_1_percent` 须为布尔值。 |
| `is_in_top_10_percent.null` | 值为 null | `is_in_top_10_percent` 为 `null`。 |
| `is_in_top_10_percent.wrong_type` | 前 10% 标记类型错误 | `is_in_top_10_percent` 须为布尔值。 |

## cited_by_percentile_year

字段定义见 [OpenAlex Works 属性](https://help.openalex.org/data/works/attributes/)。

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入对象中没有 `cited_by_percentile_year` 字段。 |
| `wrong_type` | 字段类型错误 | 值须为对象或 `null`。 |
| `missing_key` | 子键缺失 | 对象须包含 `min` 和 `max`。 |
| `min.null` | 值为 null | `min` 为 `null`。 |
| `min.wrong_type` | 下界类型错误 | `min` 须为整数。浮点数、布尔值和字符串触发此标签。 |
| `min.out_of_range` | 下界超出范围 | `min` 须在 0 到 100 之间，含边界。 |
| `max.null` | 值为 null | `max` 为 `null`。 |
| `max.wrong_type` | 上界类型错误 | `max` 须为整数。浮点数、布尔值和字符串触发此标签。 |
| `max.out_of_range` | 上界超出范围 | `max` 须在 0 到 100 之间，含边界。 |
| `range_order` | 上下界顺序错误 | `min` 须小于或等于 `max`。 |

## classifications

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入对象中没有 `classifications` 字段。 |
| `null` | 值为 null | 字段值为 `null`。 |
| `wrong_type` | 字段类型错误 | 值须为对象，允许空对象 `{}`。 |

## concepts

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入对象中没有 `concepts` 字段。 |
| `null` | 值为 null | 字段或列表元素为 `null`。 |
| `wrong_type` | 字段类型错误 | 值须为对象列表，允许 `[]`。 |

## fieldsOfStudy

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入对象中没有 `fieldsOfStudy` 字段。 |
| `null` | 值为 null | 字段或列表元素为 `null`。 |
| `wrong_type` | 字段类型错误 | 值须为对象列表，允许 `[]`。 |

## funding_information

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入对象中没有 `funding_information` 字段。 |
| `null` | 值为 null | 字段或列表元素为 `null`。 |
| `wrong_type` | 字段类型错误 | 值须为字符串列表，允许 `[]`。 |

## fwci

字段定义见 [OpenAlex Works 属性](https://help.openalex.org/data/works/attributes/)。

接受 Python `float`、`decimal.Decimal` 和 `null`。通过 PyMySQL 直接读取时，MySQL `FLOAT` 和 `DOUBLE` 对应 `float`，`DECIMAL` 对应 `decimal.Decimal`。

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入对象中没有 `fwci` 字段。 |
| `wrong_type` | 字段类型错误 | 值须为 `float`、`Decimal` 或 `null`。 |
| `out_of_range` | FWCI 超出范围 | FWCI 为负数、无穷大或 NaN。 |

## identifiers

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入对象中没有 `identifiers` 字段。 |
| `null` | 值为 null | 字段值为 `null`。 |
| `wrong_type` | 字段类型错误 | 值须为非空对象。空对象 `{}` 触发此标签。 |

## indexed_in

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入对象中没有 `indexed_in` 字段。 |
| `null` | 值为 null | 字段或列表元素为 `null`。 |
| `wrong_type` | 字段类型错误 | 值须为字符串列表，允许 `[]`。 接受上游新增的收录来源名。 |

## influential_citation_count

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入对象中没有 `influential_citation_count` 字段。 |
| `wrong_type` | 字段类型错误 | 值允许为整数或 `null`，布尔值按类型错误处理。 |
| `out_of_range` | 高影响力被引次数超出范围 | 高影响力被引次数小于 0。 |

## keywords

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入对象中没有 `keywords` 字段。 |
| `null` | 值为 null | 字段或列表元素为 `null`。 |
| `wrong_type` | 字段类型错误 | 值须为字符串列表，允许 `[]`。 |

## primary_topic

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入对象中没有 `primary_topic` 字段。 |
| `null` | 值为 null | 字段值为 `null`。 |
| `wrong_type` | 字段类型错误 | 值须为对象，允许空对象 `{}`。 |

## publication_publisher

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入对象中没有 `publication_publisher` 字段。 |
| `null` | 值为 null | 字段或列表元素为 `null`。 |
| `wrong_type` | 字段类型错误 | 值须为字符串列表，允许 `[]`。 |

## publication_venue_type

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入对象中没有 `publication_venue_type` 字段。 |
| `null` | 值为 null | 字段值为 `null`。 |
| `wrong_type` | 字段类型错误 | 值须为字符串。 接受上游新增的发表载体类型，允许空字符串。 |

## reference_count

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入对象中没有 `reference_count` 字段。 |
| `wrong_type` | 字段类型错误 | 值须为整数或 `null`，布尔值按类型错误处理。 |
| `out_of_range` | 参考文献数超出范围 | 参考文献数小于 0。 |

## s2fieldsofstudy

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入对象中没有 `s2fieldsofstudy` 字段。 |
| `null` | 值为 null | 字段或列表元素为 `null`。 |
| `wrong_type` | 字段类型错误 | 值须为对象列表，允许 `[]`。 |

## topics

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入对象中没有 `topics` 字段。 |
| `null` | 值为 null | 字段或列表元素为 `null`。 |
| `wrong_type` | 字段类型错误 | 值须为对象列表，允许 `[]`。 |

## type

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入对象中没有 `type` 字段。 |
| `null` | 值为 null | 字段或列表元素为 `null`。 |
| `wrong_type` | 字段类型错误 | 值须为字符串列表，允许 `[]`。 |
| `not_lowercase` | 类型名称包含大写字母 | 类型名称须为小写，允许上游新增的类型。 |

## unique_id

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入对象中没有 `unique_id` 字段。 |
| `null` | 值为 null | 字段值为 `null`。 |
| `wrong_type` | 字段类型错误 | 值须为字符串。 |
| `empty` | 值为空 | 值为空字符串或仅含空白。 |
