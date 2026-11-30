# Dingo 与 code_validator 主质检能力对照

核对日期：2026-11-27。比较对象为两个本地工作区的当前源码（均包含未提交改动）。
本次接入沿用 Dingo 的 datasource/dataset/converter、注册评估器、LocalExecutor、
EvalDetail 和 SummaryModel；检测代码位于仓库代码业务模块。

| 能力 | Dingo 当前状态 | 与 code_validator 的关系 |
|---|---|---|
| JSONL、JSON object、必要字段、类型/长度/正则、clean_result | 已接入 | 复用记录规则；原有 local / s3 数据源遇到无效 UTF-8 时仍在读取阶段报错 |
| 内容 SHA-256 与元数据对账 | 已接入 | 同记录规则 |
| 空内容、错误/占位内容、乱码、控制字符、极端长度 | 已接入 | 同记录规则 |
| 语言标签/后缀/内容一致性 | 已接入 | 同语言引擎与映射 |
| 语法、截断、Tree-sitter、真编译器/跨版本仲裁 | 已接入 | 固定服务器使用完整 grammar pack，取消单语言包回退；工具缺失有覆盖码 |
| 生成物、依赖/构建缓存、压缩包、低信息量、模板代码 | 已接入 | 同记录规则 |
| 行重复、字符构成、编码块、二进制签名 | 已接入 | quality_signals 文件与当前参考源码一致 |
| PII/Secret、清洗掩码对账 | 已接入 | 同记录规则，另有 Dingo 安全检测和上下文复核；判定口径有差异 |
| YARA/行为恶意规则 | 已接入 | 同规则；YARA 缺失在 Dingo 标为未评估 |
| ClamAV/Gitleaks | 本次补齐 | 完整管线默认开启；`LocalExecutor` 每批调用一次各扫描器 |
| 恶意/Gitleaks 候选模型终判 | 本次补齐 | Dingo LLM 客户端，confirmed/overturned/uncertain 回到标准结果 |
| 黄赌毒、涉政、广告 | 已接入 | 新的主质检入口按规则候选复核黄赌毒/涉政；广告仍属于 Dingo 扩展管线 |
| 许可证、版权、生成横幅、保密、其他头部噪声 | 已接入 | 同 header 电池 |
| 文档质量、围栏重复语言标签 | 已接入 | 同记录规则 |
| Exact、Token 完全重复、Token shingle 近重复 | 已接入 | 导入指纹和 MinHash/Jaccard；顺序保留代表 |
| 结构化文档重复/近重复 | 已接入，处置对齐 | Exact 和 near 均为复核候选 |
| 单文档机械重复 | 已接入 | Dingo 额外检测 |
| TruffleHog | 双方主路径均未接入 | 不是本次补齐项 |

## 执行流程

```text
业务专属 repository_local / repository_s3 数据源逐行输入（目录或前缀读取 .jsonl）
 → repository_code_jsonl 转换 + 跨记录查重标注
 → RuleRepositoryCodeValidator：记录规则 + 可选 ClamAV/Gitleaks
 → LLMRepositoryCodeQualityPipeline：安全/广告/黄赌毒/涉政与候选终判
 → Dingo EvalDetail（issue / warning / pass，覆盖标签，token usage）
 → LocalExecutor 标准 summary.json + 逐标签/合并 JSONL
```

规则评估器可独立使用，不需要模型凭据；它只报告候选，不能生成模型终判。
完整入口需要 Dingo 标准模型配置 `key` / `api_url` / `model`。
建议保留 `fields={}`，防止语言、路径、清洗元数据在投影时丢失。

## 完整性边界

记录级检测维度已覆盖主参考项目的主要能力。2026-11-27 同一 2,000 条文件的
规则层对拍中，Dingo `repository_code_jsonl` + `RuleRepositoryCodeValidator`
与主项目的 2,000 条逐条问题码、失败判定完全一致：失败 226、待复核 49、
语法未评 78。批量扫描迁入 `repository_local` 业务数据集后再次全量对拍，
逐条问题码与失败判定仍均为 0 差异。此前用 Dingo 通用 `default` 组得到的
63 条异常不代表此业务入口。
`LLMRepositoryCodeValidatorPipeline` 是主质检候选复核入口；原有
`LLMRepositoryCodeQualityPipeline` 仍有额外规则和不同的复核调度。
两项目使用不同模型客户端与头部候选抽样实现，因此不能宣称模型终态逐条等价。
Dingo 当前业务入口为单机，查重索引在内存；未接入上游 Spark 全局去重、SQLite
落盘、对象 checkpoint、断点续跑、与参考项目逐条相同的头部哨兵抽样、runtime_capabilities 文件和
S3 byte range 精确定位。报告使用 Dingo 自带结构，不生成上游专用 Markdown
报告、三池文件和重复组报告。

`type_count` 是标签出现次数，包含候选、被推翻和覆盖标签，不能直接当作失败数。
业务评估器通过 Dingo 既有 `statistics` 提供 `failed_records`、`review_records`、
`coverage_gap_records`；三类可重叠。标准 good/bad 是 Dingo 原有二分聚合，warning
和覆盖标签必须结合 statistics 与逐条 reason 理解，避免把 good 当成所有维度均通过。

## 验证证据

接入前仓库业务相关测试 57 项通过。接入后相关测试及 LocalExecutor 回归共 89 项通过，
覆盖候选三态、合并扫描通道、扫描错误、配置隔离、本地 gzip 读取和标准汇总。
ClamAV 1.5.3、病毒库 28193 和 Gitleaks 8.30.1 通过实际命令预检。
模型阶段还在干净 wheel 环境对同一 2,000 条样本调用了真实模型。
两边选中的 58 个候选身份相同；Dingo 成功返回 52 个，另有 6 个执行失败。
52 个共同完成的候选提示词逐字相同，其中 1 个 `secret_leak` 判定不同。
最终失败/待复核/覆盖缺口：参考项目为 227/11/78，Dingo 为 228/12/84。
完整对拍与错误明细保存在 `code_validator/run_artifacts/qc_compare_dingo_20261127/dingo/main_qc_alignment_report.md`。
