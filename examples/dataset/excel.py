import os
from pathlib import Path

from dingo.config import InputArgs
from dingo.exec import Executor

if __name__ == '__main__':
    # 获取项目根目录
    root_dir = Path(__file__).parent.parent.parent
    input_data = {
        "input_path": str(root_dir / "test/data/test_local_excel.xlsx"),
        "dataset": {
            "source": "local",
            "format": "excel",
            "excel_config": {
                "sheet_name": 0,
                "has_header": True,
            }
        },
        "executor": {
            "result_save": {
                "bad": True,
                "good": True,
                # .xlsx 的日期、时间和时长列在 raw 输出中保留为字符串。
                "raw": True,
            }
        },
        "evaluator": [
            {
                "fields": {"id":"id", "content": "content"},
                "evals": [
                    {"name": "RuleColonEnd"},
                    {"name": "RuleSpecialCharacter"}
                ]
            }
        ]
    }
    input_args = InputArgs(**input_data)
    executor = Executor.exec_map["local"](input_args)
    result = executor.execute()
    print(result)
