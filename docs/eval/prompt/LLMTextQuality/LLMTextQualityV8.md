# LLMTextQualityV8 完整性标签说明（合并版）

V8 在 V7 基础上收紧了乱码（`Garbled_Characters`）判定，并对公式 / 表格 / 代码三类结构的问题标签做了合并：
每类对象统一保留 **4 个标签**，共 **12 个**（V7 为 21 个）。合并只改变标签粒度，不改变“是否判坏”的口径；
具体损坏机制仍写入 `reason`，并按对象计入 `statistics`。

每个对象的四个标签语义一致：

- `*_Missing`：应有内容缺失（整体缺失或局部残缺）。
- `*_Token_Corruption`：字符 / 符号 / 词法单元级损坏（OCR 误识、替换、融合、乱码、占位符）。
- `*_Structure_Corruption`：结构 / 解析 / 排版 / 表头关系损坏，导致无法可靠解析或还原组件关系。
- `*_Extra_Content`：混入不属于该对象的无关内容。

## 一、标签迁移映射（V7 → V8）

| V7 标签 | V8 标签 |
|---|---|
| Formula_Missing、Formula_Partial_Loss | Formula_Missing |
| Formula_Token_Corruption | Formula_Token_Corruption |
| Formula_Unparseable、Formula_Structure_Corruption、Formula_Layout_Corruption | Formula_Structure_Corruption |
| Formula_Extra_Content | Formula_Extra_Content |
| Table_Missing、Table_Partial_Loss | Table_Missing |
| Table_Cell_Corruption | Table_Token_Corruption |
| Table_Unparseable、Table_Header_Corruption、Table_Structure_Corruption、Table_Layout_Corruption | Table_Structure_Corruption |
| Table_Extra_Content | Table_Extra_Content |
| Code_Missing、Code_Partial_Loss | Code_Missing |
| Code_Unparseable、Code_Layout_Corruption | Code_Structure_Corruption |
| Code_Token_Corruption | Code_Token_Corruption |
| Code_Extra_Content | Code_Extra_Content |

> 统计字段同步调整：`statistics` 不再返回 `*_Partial_Loss`、`*_Unparseable`、`*_Layout_Corruption`、
> `Table_Cell_Corruption`、`Table_Header_Corruption` 等键，改为返回上述 12 个标签键。
> `*_Missing` 现在同时统计“整体缺失”与“现存结构局部残缺”：整体缺失不计入 `error_*_count`，
> 现存但局部残缺的结构计入对应类别总数与 `error_*_count`。

## 二、公式（Formula）

### 2.1 Formula_Missing

中文标签：公式缺失（整体或部分）

含义：应存在的完整公式 / 方程 / 矩阵 / 结构式整体缺失，或现存公式丢失了具有数学或科学意义的组成部分。

典型情况：

- “公式如下”“可得”“矩阵为”“结构式为”后没有任何公式；只留编号或 `[公式1]`、`(I)` 等占位符；
- 正文紧接着解释公式变量，但被解释的公式不存在；关键公式位置被页眉、页码或无关段落替代；
- 现存公式丢失运算符 / 关系符 / 项 / 上下标值 / 分子分母 / 根号 / 矩阵行等，如 `应纳税额=计税金额适用税率` 缺乘号、
  `(P 0.05)` 缺不等号、`F=(ESS/k)/(RSS/(nK1))=` 缺右端、`<sup></sup>` 空上标。

不应标记：引用外部文献、明确省略推导、编号不连续但上下文不依赖、仅讨论结果而未承诺展示公式、
仅凭领域知识怀疑某项缺失。若缺失位置残留乱码字符 → `Formula_Token_Corruption`；
若只是分隔符 / 括号缺失导致解析失败或组件被压平错位 → `Formula_Structure_Corruption`。

### 2.2 Formula_Token_Corruption

中文标签：公式字符或符号损坏

含义：公式中的字符、数字、变量或符号被误识、替换、融合或变成乱码，且改变了解析、渲染或数学 / 科学含义。

典型情况：`N_2`→`\Nu_2`、`SO_2`→`S0_2`、`lx`→`1x`、`1.18`→`118`、变量变成 `` 或 `□`、
角度 `180°`→`180。`、`dy %3D` 等等号被 URL 编码替换。

不应标记：LaTeX 数学模式下被渲染忽略的普通空格（如 `$3 7 ^ { \circ }$` 仍渲染为 37°C）、合法 Unicode 数学、
正常变量命名、仅增加分词粒度的源码排版。上标 / 下标 / 分数 / 根号被压平到基线（层级丢失而非字符替换）
→ `Formula_Structure_Corruption`；混入引用 / 页码 / 题号 → `Formula_Extra_Content`。

### 2.3 Formula_Structure_Corruption

中文标签：公式结构损坏（含无法解析与布局损坏）

含义：公式语法、内部层级或排布受损——解析器无法可靠识别 / 渲染，组件关系错误，或行 / 块结构断裂。

典型情况：

- 解析失败：`$`/`$$`、`\(`/`\)`、`\[`/`\]` 不配对，缺必要花括号，`\begin`/`\end` 不匹配，命令未写完，公式相关 HTML/MathML 标签未闭合；
- 层级损坏：乘项被移入指数、分子分母错位、求和 / 积分上下限颠倒、下标挂错底、`10^{-2}`→`10-2`、`I²rt`→`I2rt`、矩阵行列 / 分隔符损坏、`cases` 被转成 `\binom`；
- 排布损坏：行内公式被强行独占一行打断句意、同一方程被拆成多个块且前块以 `+`/`-`/`=` 结尾、展示公式被压平成 prose、公式编号与公式分离、同位素上标跨段脱离底字符。

不应标记：货币 `$100`、合法半开区间 `\left(a,b\right]`、隐形分隔符 `\left.`/`\right.`、规范 `align`/`cases`/矩阵、
正常 `\\` 换行、正确渲染的 LaTeX/HTML 混排、有意展示公式、无害换行、数学上错误但结构完整的式子（如 `2+2=5`）。
单个字符误识 → `Formula_Token_Corruption`；公式 / 组件缺失 → `Formula_Missing`；混入无关内容 → `Formula_Extra_Content`。

### 2.4 Formula_Extra_Content

中文标签：公式混入多余内容

含义：非公式内容被插入公式或附着其上，形成错误表达式。

典型情况：公式后残留孤立 `latex` 标记、泄漏的抽取 / HTML 标记（如 `.sub.`）、页眉页脚 / 刊名 / 作者 / 页码 / 日期 / 脚注 / 导航 / 无关 prose 插入推导、
引用号融入上下标（`cm^{-1}`→`cm^{-142}`）、题号融入结果（`145 × 12 = 1`）。

不应标记：正常 `\tag{3}`、闭合公式后干净放置的引用、公式后正常解释 prose、合法 `\text{if}`、单位、真正讨论 LaTeX 的文档。
仅排布 / 换行问题而无外来内容 → `Formula_Structure_Corruption`。

## 三、表格（Table）

### 3.1 Table_Missing

中文标签：表格缺失（整体或局部）

含义：应存在的整表 / 全部有效表体缺失，或现存表格丢失了有意义的行 / 列 / 单元格 / 连续内容。

典型情况：“如下表所示”“参数如下”后到下一节都没有表格；只留表号 / 标题 / 表头 / 单位 / 图例 / 脚注 / 来源而无表体；
缺编号行区间、关键整列为空、行保留标签但值全失、表格前段后被截断、单元格在值 / 句中被切断且缺失续文、缺子组 / 年份区间 / 结果列 / 合计。

不应标记：表在样本之外、外部引用、有意省略、编号不连续、有意空单元格、合法合并单元格、无抽取损失证据的 `N/A`/`NaN`/短横线。
缺失位置残留乱码 → `Table_Token_Corruption`；内容仍在但网格 / 表头关系 / 块排布受损 → `Table_Structure_Corruption`。

### 3.2 Table_Token_Corruption

中文标签：表格单元格内容损坏

含义：单元格仍处于可恢复的行列位置，但其内部文本 / 数字 / 符号 / 单位 / 代码被误识、替换、拆分、融合、重复或变成乱码。

典型情况：`lb-ft`→`Ib-ft`、`1.47″″`、`16 g g`、电话 `()301) 463-6347`、邮箱占位 `[email protected]`、
相邻值融合 `New York City450 km`、`CDDLGPLGPL 2.0`、单元格内代码 `$ host` 被拆开。

不应标记：仅因数值看起来不合常理。两相邻字段 / 列融合成一个单元格（网格关系问题）→ `Table_Structure_Corruption`；
表头与列的对应关系错误（而非表头文本本身乱码）→ `Table_Structure_Corruption`；插入外部 URL / 页眉 / 抽取标记 → `Table_Extra_Content`。

### 3.3 Table_Structure_Corruption

中文标签：表格结构损坏（含无法解析、表头与布局损坏）

含义：表格标记、内部网格、表头体系或块级排布受损，导致行 / 列 / 表头 / 单元格 / 跨度无法被可靠解析或关联。

典型情况：

- 标记 / 解析失败：`<table>/<tr>/<td>/<th>` 未闭合 / 孤立 / 截断 / 嵌套错误、属性或引号破坏标签边界（如 `<td colsp`）、
  Markdown 分隔行或单元格分隔符严重损坏、未转义竖线破坏列解析、整表被压成单行；
- 网格关系：行左右错位、标签在记录间串位、表头与表体列数无法对齐、值落到错误表头下、相邻字段融合、一条记录被拆成多行、多条记录挤进一个单元格、`rowspan`/`colspan` 用错；
- 表头体系：关键列无表头、两个不同年份共用同一年份标签、表头抄自无关表、多列名挤进一个表头单元格、键值数据行被放到分隔行之上而当成表头、分组表头跨度与子表头矛盾、重复表头插入表体破坏层级；
- 块级排布：一张逻辑表被拆成互不相连的块、表头与表体分离、行落到 `</table>` 之外、续表与原表脱离、多列表被压平成互不关联的列表而行值关系无法恢复、表体挂到错误标题 / 节下、相邻表标题与表体顺序错乱。

不应标记：仅机械比较标签 / 竖线数量、合法合并单元格、合法多级表头、续页重复表头、标准缩写、无需显式表头的简单表、
正常续表、有意分开的表块、无害页面换行、关系仍清晰的纯文本表、仅因数值不合常理。
单元格位置清晰仅字符损坏 → `Table_Token_Corruption`；混入外来内容 → `Table_Extra_Content`；内容缺失 → `Table_Missing`。

### 3.4 Table_Extra_Content

中文标签：表格混入多余内容

含义：不属于当前表的内容被插入表中或作为错误数据附着到单元格。

典型情况：原始 S3 / 抽取 URL、内部存储路径、泄漏 HTML / 抽取标记（如 `table 0-row-3 ... layout-auto`）、UI / 导航文本（`Top of Page`、`Items in Cart - 0`）、
页眉页脚页码、错误页文本（`503 Error`）、正文段落 / 节标题 / 标题 / 来源 / 批注 / 无关表插入当前表行序列、未闭合表格吞掉后续整段文章。

不应标记：合法注释 / 来源 / 单位 / 公式 / 图片 / 链接 / 多行描述。仅挂错标题 / 节 → `Table_Structure_Corruption`；
单元格自身 OCR 乱码而无外来内容 → `Table_Token_Corruption`。

## 四、代码（Code）

### 4.1 Code_Missing

中文标签：代码缺失（整体或部分）

含义：应存在的整段代码 / 脚本 / 配置 / 程序清单缺失，或现存代码丢失了有意义的函数 / 语句 / 声明 / 分支 / 循环 / 返回路径 / 连续程序部分。

典型情况：“代码如下”“示例实现”后到下一节都没有代码；只留清单号 / 标题 / 语言标记 / 空代码容器 / 输出 / 变量说明；
习题要求分析某程序输出但程序缺失；函数在嵌套控制流中被截断且参考文献 / 下一节先于闭合逻辑出现；清单从局部语句开始而函数签名 / 参数 / 必要开头明显缺失。

不应标记：外部仓库引用、有意省略实现、仅讨论算法的 prose、样本外清单、有意的 `...`/`pass`/`TODO`/伪代码 / 核心算法摘录 / diff / 文档化省略。
缺失位置残留错误词法单元 → `Code_Token_Corruption`；仅结构分隔符损坏或围栏 / 空白 / 缩进 / 排布受损 → `Code_Structure_Corruption`。

### 4.2 Code_Token_Corruption

中文标签：代码字符或词法单元损坏

含义：关键字 / 标识符 / 运算符 / 数字 / 字符串字符 / 路径 / 转义等词法单元被误识、替换、拆分、融合或变成乱码。

典型情况：`int`→`at`、`-=`→`μ=`、MATLAB `[~, EEG]`→`[-, EEG]`、`(setq ss ...)`→`(setqss ...)`、
`constproducts`/`awaitdb` 标识符融合、箭头被转义成 `=&gt;`、全角空格破坏 Java 分词、`UUUU...` 乱码串替换代码。

不应标记：非常规但合法的命名、Unicode 标识符、陌生领域语法、仅凭外部知识怀疑某词法单元错误。
换行丢失合并完整语句 / 注释 → `Code_Structure_Corruption`；混入外来标记 / 行号 / UI 文本 → `Code_Extra_Content`。

### 4.3 Code_Structure_Corruption

中文标签：代码结构损坏（含无法解析与布局损坏）

含义：结构语法边界、换行、缩进、围栏、注释边界、块顺序或相对 prose 的排布受损，导致解析器无法可靠构建代码或块层级无法恢复。

典型情况：

- 解析失败：引号 / 圆括号 / 方括号 / 花括号 / 标签 / 语言块分隔符不配对或嵌套错误、JSON 转义损坏（如 `\u00b`）、JSON 分隔符错误、XML 声明 / 标签未闭合、属性引号损坏、代码在未结束的字符串 / 表达式 / 函数调用 / 标签中截断；
- 行 / 块损坏：换行丢失使 `//` 注释吞掉后续声明或语句、预处理指令 / 续行被跨行拆分改变含义（如 `#define name` 与值分离）、
  Python/YAML/Makefile 等缩进敏感格式缩进丢失致块层级无法恢复、MATLAB 注释续行丢失 `%` 变成代码、清单被拆成互不相连块或与 prose 交错、代码 / prose 边界不清的围栏缺失。

不应标记：仅机械数分隔符、合法压缩 / minified 代码、无害换行、另类花括号风格、正常续行语法、可识别 `<pre>`/`<code>` 容器、
能解析但存在运行 / 类型 / 依赖 / API / 逻辑错误的代码。具体错误词法单元 → `Code_Token_Corruption`；实质性程序部分缺失 → `Code_Missing`；混入外来内容 → `Code_Extra_Content`。

### 4.4 Code_Extra_Content

中文标签：代码混入多余内容

含义：行号、IDE 批注、题干、LaTeX 标记、页面伪影、抽取标记或其他不属于程序的内容被插入代码。

典型情况：函数定义旁嵌入 `1 usage`/`3 references`、PDF 行号复制进代码词法单元、当前函数 / 循环未闭合就插入下一道考题、
`$...$`/`\mathtt{...}`/`\equiv` 注入赋值 / 标识符 / 标点、页眉页脚 / 存储 URL / 图片占位 / 导航 / 标题 / 无关程序片段插入清单、
工具名后附着锚点符号 `get_wallet_address¶`、方法标题融入代码 `defaultVisitpublic abstract...`。

不应标记：合法注释 / docstring / 许可证头、清晰分离的展示行号、REPL / shell 提示符、调试输出、有意演示 LaTeX/HTML/Markdown 语法的代码。
公式后仅残留孤立 `latex` 标记 → `Formula_Extra_Content`；合法代码行过度重复 → `Duplication`（不要新造 Code_Duplication）。
