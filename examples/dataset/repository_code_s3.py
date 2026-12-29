"""Run repository-code rules on an S3 JSONL object or prefix.

Usage: python examples/dataset/repository_code_s3.py s3://bucket/path/ output-dir
Requires S3_ENDPOINT_URL, S3_ACCESS_KEY_ID, and S3_SECRET_ACCESS_KEY.
"""

import os
import sys

from dingo.config import InputArgs
from dingo.exec.local import LocalExecutor
from dingo.model import Model


def main() -> None:
    if len(sys.argv) != 3:
        raise SystemExit("usage: repository_code_s3.py s3://bucket/path/ output-dir")
    config = {
        "task_name": "repository_code_s3_rules",
        "input_path": sys.argv[1],
        "output_path": sys.argv[2],
        "dataset": {
            "source": "repository_s3",
            "format": "repository_code_jsonl",
            "s3_config": {
                "s3_endpoint_url": os.environ["S3_ENDPOINT_URL"],
                "s3_ak": os.environ["S3_ACCESS_KEY_ID"],
                "s3_sk": os.environ["S3_SECRET_ACCESS_KEY"],
            },
        },
        "executor": {"max_workers": 4, "batch_size": 32,
                     "result_save": {"bad": True, "good": True, "merge": True}},
        "evaluator": [{"fields": {}, "evals": [{"name": "RuleRepositoryCodeValidator"}]}],
    }
    Model.load_model()
    summary = LocalExecutor(InputArgs(**config)).execute()
    print(f"checked={summary.total} bad={summary.num_bad} output={summary.output_path}")


if __name__ == "__main__":
    main()
