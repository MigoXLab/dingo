# repository_local 本地仓库代码数据源使用指南

## 概述

`repository_local` 是仓库代码质检的业务专属本地数据源，与
`format="repository_code_jsonl"` 配套使用。它在通用本地读取之上做了三件事：

- 按行读取原始字节，语义与 S3 的 `iter_lines` 对齐（不保留行尾换行），
  保证本地文件输入与 `repository_s3` 输入产出一致；
- 目录输入只发现扩展名为 `.jsonl`（大小写不敏感）的文件；
- 数据集层在每个 `executor.batch_size` 批次前执行 ClamAV / Gitleaks
  批量预扫描，评估器直接读取每条记录的暂存结果（见
  [仓库代码质检](../repository_code_quality/repository_code_quality.md)）。

## input_path

本地文件或目录路径均可：

```text
# 单文件
data/repos/part-000000.jsonl

# 目录；只读取其中的 .jsonl 文件
data/repos/
```

## 配置示例

```json
{
    "input_path": "data/repos/part-000000.jsonl",
    "output_path": "output/",
    "dataset": {
        "source": "repository_local",
        "format": "repository_code_jsonl"
    },
    "executor": {
        "max_workers": 4,
        "batch_size": 64,
        "result_save": {"bad": true, "good": true, "all_labels": true}
    },
    "evaluator": [
        {
            "fields": {},
            "evals": [{"name": "RuleRepositoryCodeValidator"}]
        }
    ]
}
```

可运行示例见
[`examples/repository_code_quality/main_rule_config.json`](../../examples/repository_code_quality/main_rule_config.json)。

## 读取行为与限制

- 每行一个 JSON 对象；无法解析的行产生记录级 `invalid_json` /
  `schema_not_object` 发现，不会中断整个运行；
- 无效 UTF-8 字节是读取错误（与通用本地源一致），不会降级为记录级结果；
- 显式以 `.gz` 结尾的本地文件支持 gzip 解压，但 `.jsonl.gz` 不会被自动发现；
- 跨记录去重索引在内存中、作用于单个输入流；一个任务保持一个输入流，
  才能得到全局去重结果。
