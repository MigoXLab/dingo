# RuleEbookFieldValidation Label 说明

## 实现位置

规则注册、字段映射和图书专用检查位于 [rule_ebook.py](../../dingo/model/rule/scibase/rule_ebook.py)。部分字段复用 [rule_paper.py](../../dingo/model/rule/scibase/rule_paper.py) 和 [base_check_paper.py](../../dingo/model/rule/scibase/base_check_paper.py) 的检查。


## 标签约定

标签格式为 `<字段名>.<错误类型>`，例如 `isbn13.invalid_format.isbn13`。同一字段可返回多个标签。

默认检查全部 42 个字段，可用 `config.key_list` 选择。字段缺失返回 `.missing_field`，选择未注册的字段返回 `.unsupported_field`，全部通过返回 `QUALITY_GOOD`。

## 标签数量统计

统计按字段和标签后缀计数，包含 `missing_field`。`QUALITY_GOOD` 和由配置产生的 `unsupported_field` 单独处理。

| 字段 | 标签数量 |
|---|---:|
| `unique_id` | 4 |
| `metadata_type` | 5 |
| `isbns` | 6 |
| `isbn13` | 5 |
| `title` | 36 |
| `abstract` | 45 |
| `language` | 4 |
| `type` | 3 |
| `author` | 9 |
| `contributors` | 6 |
| `indexed_in` | 3 |
| `identifiers` | 3 |
| `access_oa_url` | 4 |
| `publication_publisher` | 3 |
| `publication_published_year` | 4 |
| `publication_published_place` | 3 |
| `publication_published_country` | 3 |
| `publication_pages` | 3 |
| `grade_class` | 4 |
| `grade` | 5 |
| `subjects` | 3 |
| `genre` | 3 |
| `access_xinghe_repository_has_fulltext` | 2 |
| `access_xinghe_repository_sha256` | 4 |
| `metadata_quality_tag` | 5 |
| `access_xinghe_repository_origin_path` | 4 |
| `access_xinghe_repository_page_cnt` | 4 |
| `access_xinghe_repository_process_status` | 4 |
| `access_xinghe_repository_processed_path` | 4 |
| `access_xinghe_repository_origin_url` | 4 |
| `access_xinghe_repository_file_format` | 5 |
| `access_xinghe_repository_file_type` | 5 |
| `access_xinghe_repository_content_type` | 4 |
| `access_xinghe_repository_content_length` | 3 |
| `access_xinghe_repository_is_broken` | 3 |
| `access_xinghe_repository_obtain_timestamp` | 3 |
| `access_xinghe_repository_model_name` | 5 |
| `access_xinghe_repository_model_version` | 6 |
| `series` | 3 |
| `lc_classifications` | 4 |
| `dewey_decimal_classifications` | 4 |
| `track_id` | 4 |
| **合计** | **244** |

## unique_id

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `null` | 值为 null | 字段存在且值为 `null`。 |
| `wrong_type` | 字段类型错误 | 字段值不是字符串。 |
| `empty` | 值为空 | 字符串去除首尾空白后为空。 |

## metadata_type

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `null` | 值为 null | 字段值为 `null`。 |
| `wrong_type` | 字段类型错误 | 字段值不是字符串。 |
| `empty` | 值为空 | 字符串去除首尾空白后为空。 |
| `unsupported_value` | 值不在限定范围内 | 图书记录的值须为 `ebook`。 |

## isbns

无 ISBN 时使用 `[]`。逐项检查原始字符串的长度和字符，通过后再按 10 位或 13 位检查校验位及适用的前缀。同一列表中可以出现多类错误，每类标签报告一次。

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `null` | 值为 null | 字段存在且值为 `null`。 |
| `wrong_type` | 字段类型错误 | 字段值不是列表，或列表含有非字符串元素。 |
| `invalid_format.syntax` | 长度或字符不合法 | 列表项须为 10 位或 13 位，只能含数字 `0`～`9`，ISBN-10 的末位也允许 `X` 或 `x`。连字符、空白和其他字符会触发此标签。 |
| `invalid_format.isbn10` | ISBN-10 不合法 | 长度和字符合规的 10 位编号未通过校验位检查。 |
| `invalid_format.isbn13` | ISBN-13 不合法 | 长度和字符合规的 13 位编号前缀不是 `978` 或 `979`，或未通过校验位检查。 |

## isbn13

无 ISBN-13 时使用 `""`。非空字符串先检查长度和字符，通过后再检查前缀和校验位。

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `null` | 值为 null | 字段存在且值为 `null`。 |
| `wrong_type` | 字段类型错误 | 字段值不是字符串。 |
| `invalid_format.syntax` | 长度或字符不合法 | 非空值须恰好由 13 个数字 `0`～`9` 组成。连字符、空白和其他字符会触发此标签。 |
| `invalid_format.isbn13` | ISBN-13 不合法 | 长度和字符合规的编号前缀不是 `978` 或 `979`，或未通过校验位检查。 |

## title

与[论文标题](rule_paper_labels.md#title)使用同一套检查和标签。

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 检查输入对象中是否存在 `title` 字段。 |
| `wrong_type` | 字段类型错误 | 值的类型不是字符串时标记。 |
| `null` | 值为 null | 检查字段值是否为 `null`。 |
| `empty` | 值为空 | 若去除首尾空格后内容为空，则标记。 |
| `too_short` | 内容过短 | 若去除首尾空格后长度小于 5 个字符，则标记。 |
| `too_long` | 内容过长 | 若去除首尾空格后长度大于 1000 个字符，则标记。 |
| `html_tag.formatting` | 包含普通排版标签 | 包含普通行内排版标签，如 `<i>`、`<b>`、`<strong>`、`<em>`、`<u>`、`<scp>`、`<tt>`，包括闭合标签和带属性的标签。 |
| `html_tag.structure` | 包含结构或换行标签 | 包含结构、布局或换行标签，如 `<p>`、`<div>`、`<span>`、`<br>`，包括闭合标签和带属性的标签。 |
| `html_tag.link` | 包含链接标签 | 包含 `<a>`、`<ext-link>` 等链接标签，包括闭合标签、带属性的标签及对应命名空间形式。 |
| `html_tag.media` | 包含媒体标签 | 包含 `<img>`、`<graphic>`、`<inline-graphic>` 等图片或媒体节点，包括带属性的标签及对应命名空间形式。 |
| `html_tag.namespaced` | 包含命名空间标签 | 包含 `jats:`、`ns数字:`、`xhtml:` 等命名空间前缀的 XML/JATS 标签。MathML 标签优先归入 `html_tag.math`。 |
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
| `special_char.control` | 包含控制字符 | 包含 U+0000～U+0008、U+000B、U+000C、U+000E～U+001F 或 U+007F。TAB、换行和回车不在此标签范围内。 |
| `special_char.private_use_area` | 包含 Unicode 私用区字符 | 包含 Unicode 基本多文种平面私用区 U+E000～U+F8FF 中的字符。 |
| `invisible_char.zero_width_space` | 包含零宽空格 | 包含零宽空格 U+200B。 |
| `invisible_char.bom` | 包含 BOM 字符 | 字段内容中包含 U+FEFF。该字符位于文本内部时通常是残留的 BOM 或零宽不换行空格。 |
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

与[论文摘要](rule_paper_labels.md#abstract)使用同一套检查和标签。检查摘要重复时会读取同一条记录的 `title`。

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 检查输入对象中是否存在 `abstract` 字段。 |
| `wrong_type` | 字段类型错误 | 值的类型不是字符串时标记。 |
| `null` | 值为 null | 检查字段值是否为 `null`。 |
| `empty` | 值为空 | 若去除首尾空格后内容为空，则标记。 |
| `too_short` | 内容过短 | 若去除首尾空格后长度小于 20 个字符，则标记。 |
| `too_long` | 内容过长 | 若去除首尾空格后长度大于 6000 个字符，则标记。 |
| `html_tag.formatting` | 包含普通排版标签 | 包含普通行内排版标签，如 `<i>`、`<b>`、`<strong>`、`<em>`、`<u>`、`<scp>`、`<tt>`，包括闭合标签和带属性的标签。 |
| `html_tag.structure` | 包含结构或布局标签 | 包含 `<p>`、`<br>`、`<div>`、`<span>`、`<h1>`～`<h6>`、`<pre>`、列表及表格等 HTML 结构标签。 |
| `html_tag.link` | 包含链接标签 | 包含 `<a>`、无命名空间的 `<ext-link>`、`<xref>` 等链接或交叉引用标签。 |
| `html_tag.media` | 包含媒体或不可展示节点 | 包含 `<img>`、`<inline-graphic>`、`<graphic>`、`<iframe>` 等媒体或不可直接展示的节点。 |
| `html_tag.jats` | 包含 JATS 标签 | 包含 `<jats:p>`、`<jats:title>`、`<jats:sec>`、`<jats:xref>` 等 `jats:` 前缀标签。此类标签统一归入本标签，不再重复归入结构、链接或其他命名空间标签。 |
| `html_tag.namespaced` | 包含其他命名空间标签 | 包含 `<jats1:...>`、`<ns0:...>`、`<ns3:...>`、`<xhtml:...>` 等其他 XML 命名空间标签。`jats:` 和 `mml:` 分别归入 JATS 与公式标签。 |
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
| `crawler_residue.etx` | 包含文本形式的 ETX | 包含 `<ETX>`、`<<ETX>>` 等可见的结束控制占位符。本标签不用于真正的 U+0003 控制字符。 |
| `crawler_residue.navigation` | 包含页面导航文本 | 包含 `<Previous page \| Next page>` 等已确认的分页或页面导航残留。 |
| `crawler_residue.template` | 包含页面模板文本 | 包含已确认的下载提示、页面栏目或其他站点模板文本。 |
| `special_char.replacement` | 包含 Unicode 替换字符 | 包含 Unicode 替换字符 `�`（U+FFFD）。 |
| `special_char.control` | 包含控制字符 | 包含 U+0000～U+0008、U+000B、U+000C、U+000E～U+001F 或 U+007F。TAB、换行和回车不在此标签范围内。 |
| `special_char.private_use_area` | 包含 Unicode 私用区字符 | 包含 Unicode 基本多文种平面私用区 U+E000～U+F8FF 中的字符。 |
| `invisible_char.zero_width_space` | 包含零宽空格 | 包含零宽空格 U+200B。 |
| `invisible_char.bom` | 包含 BOM 字符 | 字段内容中包含 U+FEFF。该字符位于文本内部时通常是残留的 BOM 或零宽不换行空格。 |
| `invisible_char.soft_hyphen` | 包含软连字符 | 包含软连字符 U+00AD。 |
| `invisible_char.zwnj` | 包含零宽不连字符 | 包含 ZWNJ（U+200C）。 |
| `invisible_char.zwj` | 包含零宽连字符 | 包含 ZWJ（U+200D）。 |
| `invisible_char.bidi_control` | 包含双向控制符 | 包含 U+200E、U+200F、U+202A～U+202E、U+2066～U+2069 等双向文本控制字符。 |
| `space_char.nbsp` | 包含不换行空格 | 包含 NBSP（U+00A0）。 |
| `space_char.typographic` | 包含排版空格 | 包含 U+2000～U+200A、U+202F、U+205F、U+3000 等排版或全角空格。 |
| `space_char.tab` | 包含 TAB | 包含 TAB（U+0009）字符。 |
| `space_char.excessive_line_break` | 换行过多 | LF、CR 或 CRLF 的数量、连续次数或文本占比超过配置阈值时标记。不因单个合法换行产生标签。 |
| `likely_placeholder` | 疑似占位内容 | 摘要去除首尾空白并忽略大小写后，等于 `n/a`、`none`、`null`、`unknown`、`-` 等，或匹配 `no abstract available`、`abstract not provided`、`unavailable` 等提示语。 |
| `encoding_error` | 编码错误 | 包含常见乱码模式，如 `�`、`锟斤拷`、`烫烫烫`、`屯屯屯`、以 `Ã`/`Â` 开头的双字节乱码、`â€™` 或 `ï»¿`。 |
| `same_title` | 内容与标题重复 | 摘要与字符串类型的非空标题去除首尾空白并忽略大小写后完全相同。 |
| `likely_identifier` | 疑似标识符或链接 | 整个摘要仅由数字、DOI、DOI URL、HTTP(S)/`www` URL，或 `s3://`、`s3a://` 路径构成。 |

## language

未知语言时使用 `""`。

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `null` | 值为 null | 字段值为 `null`。 |
| `wrong_type` | 字段类型错误 | 字段值不是字符串。 |
| `unsupported_value` | 值不在限定范围内 | 非空值未出现在 [ISO 639 映射表](../../dingo/model/rule/scibase/assets/to_iso-639.json) 的目标值中。 |

## type

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `null` | 值为 null | 字段存在且值为 `null`。 |
| `wrong_type` | 字段类型错误 | 字段值不是列表，或列表含有非字符串元素。 |

## author

无作者时使用 `[]`。

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `null` | 值为 null | 字段值为 `null`。 |
| `wrong_type` | 字段类型错误 | 值不是作者对象列表，列表成员不是对象，或 `name`、`orcid` 不是字符串。 |
| `invalid_keys` | 作者对象键不符合要求 | 作者对象的键须恰好为 `name` 和 `orcid`。 |
| `empty_name` | 姓名为空 | 姓名去除首尾空白后为空。 |
| `duplicated_name` | 作者姓名重复 | 非空姓名去除首尾空白、合并连续空白并忽略大小写后出现重复。 |
| `multiple_names` | 单项疑似包含多个人名 | 姓名命中多人名信号，例如姓名间的连接词、列表分隔符或末尾的 `et al.`。 |
| `invalid_separator` | 包含非法分隔符 | 姓名包含竖线、英文或中文分号，或连续两个英文或中文逗号。 |
| `invalid_orcid` | ORCID 不合法 | 非空原始值不符合 `https://orcid.org/0000-0000-0000-000X` 格式或校验位错误。纯空白或带首尾空白的 ORCID 也会触发此标签。 |

## contributors

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `null` | 值为 null | 字段值为 `null`。 |
| `wrong_type` | 字段类型错误 | 字段值不是列表，或列表含有非字符串元素。 |
| `invalid_separator` | 包含非法分隔符 | 姓名包含竖线、英文或中文分号，或连续两个英文或中文逗号。 |
| `empty_name` | 姓名为空 | 姓名去除首尾空白后为空。 |
| `multiple_names` | 单项疑似包含多个人名 | 姓名命中多人名信号，例如姓名间的连接词、列表分隔符或末尾的 `et al.`。 |

## indexed_in

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `null` | 值为 null | 字段存在且值为 `null`。 |
| `wrong_type` | 字段类型错误 | 字段值不是列表，或列表含有非字符串元素。 |

## identifiers

标识符须为非空对象，键名和值沿用来源数据。

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `wrong_type` | 字段类型错误 | 字段值不是对象。 |
| `empty` | 标识符对象为空 | 字段值为 `{}`。 |

## access_oa_url

无开放获取链接时可使用 `[]`，列表也允许空字符串项。

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `null` | 值为 null | 字段存在且值为 `null`。 |
| `wrong_type` | 字段类型错误 | 字段值不是列表，或列表含有非字符串元素。 |
| `invalid_url` | 开放获取 URL 格式错误 | 非空列表项不是带主机的 HTTP(S) URL，或含空白字符。 |

## publication_publisher

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `null` | 值为 null | 字段存在且值为 `null`。 |
| `wrong_type` | 字段类型错误 | 字段值不是列表，或列表含有非字符串元素。 |

## publication_published_year

未知年份使用 `""`。

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `null` | 空值表示错误 | 出版年份缺失时使用了 `null`。 |
| `wrong_type` | 字段类型错误 | 字段值不是整数。布尔值也会触发此标签。 |
| `out_of_range` | 数值超出范围 | 年份小于或等于 0，或大于或等于 2100。 |

## publication_published_place

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `null` | 值为 null | 字段存在且值为 `null`。 |
| `wrong_type` | 字段类型错误 | 字段值不是列表，或列表含有非字符串元素。 |

## publication_published_country

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `null` | 值为 null | 字段存在且值为 `null`。 |
| `wrong_type` | 字段类型错误 | 字段值不是列表，或列表含有非字符串元素。 |

## publication_pages

未知页数使用 `null`。

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `wrong_type` | 字段类型错误 | 字段值不是整数。布尔值也会触发此标签。 |
| `out_of_range` | 数值超出范围 | 页数小于或等于 0。 |

## grade_class

无学段时使用 `""`。

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `null` | 值为 null | 字段值为 `null`。 |
| `wrong_type` | 字段类型错误 | 字段值不是字符串。 |
| `unsupported_value` | 值不在限定范围内 | 非空学段须为 `k12`、`higher-edu`、`vocational-edu` 或 `other`。 |

## grade

无年级时使用 `""`。

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `null` | 值为 null | 字段值为 `null`。 |
| `wrong_type` | 字段类型错误 | `grade` 不是字符串，或 `grade_class` 非 `null` 且不是字符串。 |
| `unsupported_value` | 值不在限定范围内 | 非空年级须为 `小学`、`初中` 或 `高中`。 |
| `grade_mismatch` | 年级与学段不匹配 | 年级非空，但 `grade_class` 的值不是 `k12`。 |

## subjects

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `null` | 值为 null | 字段存在且值为 `null`。 |
| `wrong_type` | 字段类型错误 | 字段值不是列表，或列表含有非字符串元素。 |

## genre

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `null` | 值为 null | 字段存在且值为 `null`。 |
| `wrong_type` | 字段类型错误 | 字段值不是列表，或列表含有非字符串元素。 |

## access_xinghe_repository_has_fulltext

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `wrong_type` | 字段类型错误 | 值不是布尔值 `true` 或 `false`。整数 `0` 和字符串 `"false"` 也会触发此标签。 |

## access_xinghe_repository_sha256

无全文时可使用 `""`。此字段检查字符串类型和有全文时的非空要求。

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `null` | 值为 null | 字段存在且值为 `null`。 |
| `wrong_type` | 字段类型错误 | 字段值不是字符串。 |
| `required` | 有全文时缺少值 | `access_xinghe_repository_has_fulltext=true` 且字段值为空字符串或纯空白字符串。 |

## metadata_quality_tag

允许使用 `""`。提供非空标签时，根据同一条记录的 `title`、`author` 和 `abstract` 判断等级。字段缺失、`null`、空容器和纯空白字符串均视为空。

- 标题或作者至少一项为空时使用 `low`。
- 标题和作者均非空，摘要为空时使用 `medium`。
- 标题、作者和摘要均非空时使用 `high`。

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `null` | 值为 null | 字段值为 `null`。 |
| `wrong_type` | 字段类型错误 | 字段值不是字符串。 |
| `unsupported_value` | 值不在限定范围内 | 非空标签须为 `high`、`medium` 或 `low`，区分大小写。 |
| `quality_tag_mismatch` | 质量等级不匹配 | 标签与标题、作者和摘要的完整性不符，原因中给出应有等级。 |

## access_xinghe_repository_origin_path

无全文时可使用 `""`。

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `null` | 值为 null | 字段存在且值为 `null`。 |
| `wrong_type` | 字段类型错误 | 字段值不是字符串。 |
| `required` | 有全文时缺少值 | `access_xinghe_repository_has_fulltext=true` 且字段值为空字符串或纯空白字符串。 |

## access_xinghe_repository_page_cnt

无全文时可使用 `null`。页数 `0` 通过范围检查。

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `wrong_type` | 字段类型错误 | 字段值不是整数。布尔值也会触发此标签。 |
| `required` | 有全文时缺少值 | `access_xinghe_repository_has_fulltext=true` 且字段值为 `null`。 |
| `out_of_range` | 数值超出范围 | 全文页数为负数。 |

## access_xinghe_repository_process_status

无全文时可使用 `null`。

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `wrong_type` | 字段类型错误 | 字段值不是整数。布尔值也会触发此标签。 |
| `required` | 有全文时缺少值 | `access_xinghe_repository_has_fulltext=true` 且字段值为 `null`。 |
| `unsupported_value` | 值不在限定范围内 | 整数状态须为 `0`（未处理）或 `1`（已处理）。 |

## access_xinghe_repository_processed_path

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `null` | 值为 null | 字段存在且值为 `null`。 |
| `wrong_type` | 字段类型错误 | 字段值不是字符串。 |
| `required` | 处理后路径为空 | `access_xinghe_repository_process_status` 为整数 `1` 时，路径为空字符串或纯空白字符串。 |

## access_xinghe_repository_origin_url

无来源 URL 时使用 `""`。

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `null` | 值为 null | 字段存在且值为 `null`。 |
| `wrong_type` | 字段类型错误 | 字段值不是字符串。 |
| `invalid_url` | 来源 URL 格式错误 | 非空值不是带主机的 HTTP(S) URL，或含回车、换行、制表符或主机部分的空白字符。 |

## access_xinghe_repository_file_format

无全文时可使用 `""`。扩展名参照 [文件格式表](../../dingo/model/rule/scibase/assets/paper_file_types.json)，图书规则补充了 `epub`、`mobi`、`azw`、`azw3`、`djvu` 和 `djv`。

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `null` | 值为 null | 字段存在且值为 `null`。 |
| `wrong_type` | 字段类型错误 | 字段值不是字符串。 |
| `required` | 有全文时缺少值 | `access_xinghe_repository_has_fulltext=true` 且字段值为空字符串或纯空白字符串。 |
| `unsupported_value` | 值不在限定范围内 | 非空值须为文件格式表中的扩展名、`html`、`ogg`、`unknown` 或图书规则补充的扩展名。比较时忽略大小写。 |

## access_xinghe_repository_file_type

无全文时可使用 `""`。

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `null` | 值为 null | 字段存在且值为 `null`。 |
| `wrong_type` | 字段类型错误 | 字段值不是字符串。 |
| `required` | 有全文时缺少值 | `access_xinghe_repository_has_fulltext=true` 且字段值为空字符串或纯空白字符串。 |
| `unsupported_value` | 值不在限定范围内 | 非空值须为 `paper`、`ebook`、`textbook`、`patent`、`report` 或 `other`。 |

## access_xinghe_repository_content_type

未知 MIME 类型使用 `""`。

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `null` | 值为 null | 字段存在且值为 `null`。 |
| `wrong_type` | 字段类型错误 | 字段值不是字符串。 |
| `unsupported_value` | 值不在限定范围内 | 非空值须匹配 [文件格式表](../../dingo/model/rule/scibase/assets/paper_file_types.json) 中登记的 MIME 类型。比较时忽略大小写。 |

## access_xinghe_repository_content_length

未知文件大小使用 `null`。

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `wrong_type` | 字段类型错误 | 字段值不是整数。布尔值也会触发此标签。 |
| `out_of_range` | 数值超出范围 | 文件大小为负数。 |

## access_xinghe_repository_is_broken

未知完整性状态使用 `null`。

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `wrong_type` | 字段类型错误 | 字段值不是整数。布尔值也会触发此标签。 |
| `unsupported_value` | 值不在限定范围内 | 整数状态须为 `0`、`1`、`2` 或 `3`。 |

## access_xinghe_repository_obtain_timestamp

未知时间戳使用 `null`。

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `wrong_type` | 字段类型错误 | 值不是整数或浮点数形式的 Unix 秒数，或是布尔值。 |
| `out_of_range` | 时间戳非有限值 | 浮点时间戳为无穷大、负无穷大或 NaN。 |

## access_xinghe_repository_model_name

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `null` | 值为 null | 字段存在且值为 `null`。 |
| `wrong_type` | 字段类型错误 | 字段值不是字符串。 |
| `required` | 解析模型名称为空 | `access_xinghe_repository_process_status` 为整数 `1`，但模型名称为空字符串。 |
| `unsupported_value` | 值不在限定范围内 | 非空模型名称须为 `mineru` 或 `llm-web-kit`。 |

## access_xinghe_repository_model_version

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `null` | 值为 null | 字段存在且值为 `null`。 |
| `wrong_type` | 字段类型错误 | 字段值不是字符串。 |
| `required` | 解析模型版本为空 | 版本为空字符串，且 `access_xinghe_repository_process_status` 为整数 `1`，或 `access_xinghe_repository_model_name` 指定的模型要求填写版本。 |
| `unsupported_value` | 值不在限定范围内 | 非空值须为 `1.3.1`、`2`、`2.5` 或 `4.1.1`。 |
| `model_mismatch` | 模型与版本不匹配 | `mineru` 对应 `1.3.1`、`2`、`2.5`，`llm-web-kit` 对应 `4.1.1`。 |

## series

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `null` | 值为 null | 字段存在且值为 `null`。 |
| `wrong_type` | 字段类型错误 | 字段值不是列表，或列表含有非字符串元素。 |

## lc_classifications

无分类号时使用 `[]`。按字符格式校验。

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `null` | 值为 null | 字段存在且值为 `null`。 |
| `wrong_type` | 字段类型错误 | 字段值不是列表，或列表含有非字符串元素。 |
| `invalid_format` | 编号格式不合法 | 列表项须以 1～3 个大写字母和 1～4 位数字开头，可接小数和索书号后缀，如 `NA705 .G36 1995`。 |

## dewey_decimal_classifications

无分类号时使用 `[]`。按字符格式校验。

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `null` | 值为 null | 字段存在且值为 `null`。 |
| `wrong_type` | 字段类型错误 | 字段值不是列表，或列表含有非字符串元素。 |
| `invalid_format` | 编号格式不合法 | 列表项须以 3 位数字开头，可接小数和以 `/` 分隔的数字段，如 `720/.1/060973` 和 `551.21/09797/84`。 |

## track_id

| Label 名 | 中文名称 | 标签含义 |
|---|---|---|
| `missing_field` | 字段缺失 | 输入记录中缺少此字段。 |
| `null` | 值为 null | 字段存在且值为 `null`。 |
| `wrong_type` | 字段类型错误 | 字段值不是字符串。 |
| `invalid_format` | 编号格式不合法 | 字符串无法解析为 UUID，或其 UUID 版本不是 4。 |
