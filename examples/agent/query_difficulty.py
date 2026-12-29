"""Label the inherent difficulty of the user's core query in agent sessions.

This is a labeling metric: hard, not_hard and undeterminable are all kept with
the record and none of them is an issue, so the run does not change the pass
rate. Because nothing is an issue, labels reach disk only when ``merge`` (every
record into all_results.jsonl) or ``good`` (records sorted into label folders)
is on; with the default result_save only summary.json is written, without any
record file or label statistic.

The whole labeling output (time_audit, scoring_matrix, demands, annotation,
trajectory) is in dingo_result.eval_details[...].reason[1] as a JSON string.

Model access is read from the environment and never hard-coded:
    OPENAI_API_KEY, OPENAI_BASE_URL, OPENAI_MODEL

Run from the repository root:
    python examples/agent/query_difficulty.py C:/path/to/traces.jsonl
    python examples/agent/query_difficulty.py traces.jsonl --max-tokens 8000 --request-timeout 300
"""

import argparse
import json
import os
from pathlib import Path

from dingo.config import InputArgs
from dingo.exec import Executor

MODEL_ENV = ("OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_MODEL")


def model_config(environ):
    """Read the model endpoint from ``environ``; name every variable that is missing."""
    missing = [name for name in MODEL_ENV if not environ.get(name)]
    if missing:
        raise SystemExit("missing environment variables: " + ", ".join(missing))
    return {
        "key": environ["OPENAI_API_KEY"],
        "api_url": environ["OPENAI_BASE_URL"],
        "model": environ["OPENAI_MODEL"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input_path", type=Path)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--max-tokens", type=int, help="Raise it: a multi-demand session answers with a long JSON")
    parser.add_argument("--request-timeout", type=int, help="Per-request timeout in seconds (Dingo default: 90)")
    args = parser.parse_args()

    config = model_config(os.environ)
    if args.max_tokens is not None:
        config["max_tokens"] = args.max_tokens
    if args.request_timeout is not None:
        config["request_timeout"] = args.request_timeout

    options = {
        "input_path": str(args.input_path),
        "dataset": {"source": "local", "format": "ms_swift"},
        # No label is an issue, so merge is what gets every record written.
        "executor": {"result_save": {"merge": True, "raw": True, "bad": True}},
        "evaluator": [{
            "fields": {
                "prompt": "LLMAgentQueryDifficulty_prompt",
                "content": "LLMAgentQueryDifficulty_content",
            },
            "evals": [{"name": "LLMAgentQueryDifficulty", "config": config}],
        }],
    }
    if args.output_dir is not None:
        options["output_path"] = str(args.output_dir)
    executor = Executor.exec_map["local"](InputArgs(**options))
    print(json.dumps(executor.execute().to_dict(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
