# repository_s3 仓库代码 S3 数据源使用指南

## 概述

`repository_s3` 是仓库代码质检的业务专属 S3 数据源（AWS S3、Ceph、MinIO
等 S3 兼容存储均可），与 `format="repository_code_jsonl"` 配套使用。认证与
URI 规则沿用框架 `s3` 数据源的 `s3_config`（见
[S3 数据集使用指南](s3.md)），差异在读取与批处理行为：

- 对象前缀只读取扩展名为 `.jsonl`（大小写不敏感）的对象，
  不自动解压 `.jsonl.gz`；
- 按行流式读取，语义与 `repository_local` 对齐，两种输入产出一致；
- 数据集层在每个 `executor.batch_size` 批次前执行 ClamAV / Gitleaks
  批量预扫描，评估器直接读取每条记录的暂存结果（见
  [仓库代码质检](../repository_code_quality/repository_code_quality.md)）。

## input_path

完整 S3 URI，单对象或前缀均可：

```text
# 单对象
s3://example-bucket/repos/part-000000.jsonl

# 对象前缀；末尾必须保留 /
s3://example-bucket/repos/2026-11-30/
```

## s3_config

字段与通用 `s3` 数据源一致（endpoint、密钥、寻址方式等见
[S3 数据集使用指南](s3.md)）：

```json
{
    "input_path": "s3://example-bucket/repos/part-000000.jsonl",
    "output_path": "output/",
    "dataset": {
        "source": "repository_s3",
        "format": "repository_code_jsonl",
        "s3_config": {
            "endpoint_url": "http://your-ceph-endpoint",
            "aws_access_key_id": "<your-ak>",
            "aws_secret_access_key": "<your-sk>"
        }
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

密钥不要写进配置文件入库；生产环境使用环境变量或密钥管理分发。

可运行示例见
[`examples/dataset/repository_code_s3.py`](../../examples/dataset/repository_code_s3.py)。

## 读取行为与限制

- 每行一个 JSON 对象；无法解析的行产生记录级 `invalid_json` /
  `schema_not_object` 发现，不会中断整个运行；
- 读取层保持 UTF-8 解码；无效 UTF-8 字节会中断读取（读取错误），
  不会变成记录级质检结果；
- 不解压 `.jsonl.gz`；如需读取压缩数据请先解压为 `.jsonl`；
- 跨记录去重索引在内存中、作用于单个输入流；一个任务保持一个输入流，
  才能得到全局去重结果。
