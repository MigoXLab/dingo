"""Shared helpers for the media link accessibility examples.

Corpus contract: ``RuleImageLinkAccessible`` scans ``images_url`` and
``RuleVideoLinkAccessible`` scans ``videos_url``, each a list of URL strings.
Normalize a raw corpus into that shape first - ``normalize_fields.py`` in this
directory is a worked example - and both rules run without per-corpus config.
"""

import argparse
import sys
from datetime import datetime
from pathlib import Path

# Run against this checkout even when an older dingo-python is installed.
PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from dingo.config import InputArgs  # noqa: E402
from dingo.exec import Executor  # noqa: E402

DEFAULT_INPUT = PROJECT_ROOT / "examples/media_link/data/media_link_sample.jsonl"

# The canonical corpus fields, one per rule.
IMAGE_FIELD = "images_url"
VIDEO_FIELD = "videos_url"


def parse_args(description: str, field: str) -> argparse.Namespace:
    """CLI shared by both examples; which rule runs is fixed by the script."""
    parser = argparse.ArgumentParser(description=description, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--input", default=str(DEFAULT_INPUT), help="Input JSONL path")
    parser.add_argument("--output", default="", help="Output directory; defaults to output/<task>_<timestamp>, "
                                                     "because the local executor refuses a non-empty one")
    parser.add_argument("--keys", default="", help=f"Field paths to probe instead of the canonical {field}; "
                                                   f"normalizing the corpus is preferred")
    parser.add_argument("--limit", type=int, default=0, help="Stop after N records (0 = all)")
    parser.add_argument("--workers", type=int, default=8, help="Executor workers (records in parallel)")
    parser.add_argument("--batch-size", type=int, default=8, help="Executor batch size")
    parser.add_argument("--probe-workers", type=int, default=8, help="URL probes in parallel per record")
    parser.add_argument("--timeout", type=float, default=10.0, help="Seconds per HTTP request")
    parser.add_argument("--attempts", type=int, default=3, help="Attempts per URL before giving up")
    parser.add_argument("--keep-good", action="store_true", help="Also write the passing records")
    parser.add_argument("--raw", action="store_true", help="Include the raw record in the output")
    return parser.parse_args()


def run(args, *, task_name: str, rule_name: str, field: str) -> None:
    """Run one media rule over the corpus and print the connectivity summary."""
    key_list = [key.strip() for key in args.keys.split(",") if key.strip()] or [field]
    print(f"[info] rule={rule_name} fields={key_list} input={args.input}")
    input_data = {
        "task_name": task_name,
        "input_path": args.input,
        # The local executor requires an empty output directory.
        "output_path": args.output or str(PROJECT_ROOT / "output" / f"{task_name}_{datetime.now():%Y%m%d_%H%M%S}"),
        "dataset": {"source": "local", "format": "jsonl"},
        "executor": {
            "max_workers": args.workers,
            "batch_size": args.batch_size,
            "end_index": args.limit if args.limit > 0 else -1,
            "result_save": {"bad": True, "good": args.keep_good, "raw": args.raw},
        },
        "evaluator": [
            {
                # An empty mapping passes the whole record through, so the rule
                # reads the canonical fields straight off it.
                "fields": {},
                "evals": [
                    {
                        "name": rule_name,
                        "config": {
                            "key_list": key_list,
                            "timeout": args.timeout,
                            "attempts": args.attempts,
                            "max_workers": args.probe_workers,
                        },
                    }
                ],
            }
        ],
    }
    report(Executor.exec_map["local"](InputArgs(**input_data)).execute())


def report(result):
    print(f"\n[summary] total={result.total} good={result.num_good} bad={result.num_bad} score={result.score}%")
    print(f"[summary] output: {result.output_path}")
    for field_key, counts in result.type_count.items():
        print(f"[labels] {field_key}")
        for label, count in sorted(counts.items(), key=lambda kv: -kv[1]):
            print(f"    {count:8d}  {label}")
    # Per-URL connectivity, summed across every record by the executor.
    for metrics in result.statistics.values():
        for metric, counts in metrics.items():
            total = counts.get("total", 0)
            if not total:
                continue
            ok, dead, transient = counts.get("ok", 0), counts.get("dead", 0), counts.get("transient", 0)
            print(f"[links] {metric}: total={total} ok={ok} dead={dead} transient={transient} "
                  f"accessible={ok / total * 100:.2f}% dead={dead / total * 100:.2f}%")
