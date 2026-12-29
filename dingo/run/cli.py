import argparse
import json
import sys

import prettytable as pt

from dingo.config import InputArgs
from dingo.exec import Executor
from dingo.model import Model

EXIT_OK = 0
EXIT_CONFIG_ERROR = 1
EXIT_EVAL_ERROR = 2
EXIT_IO_ERROR = 3


def parse_args():
    parser = argparse.ArgumentParser(
        prog="dingo",
        description="Dingo: A Comprehensive AI Data, Model and Application Quality Evaluation Tool",
    )
    subparsers = parser.add_subparsers(dest="command", help="Available commands")

    # --- dingo eval ---
    eval_parser = subparsers.add_parser("eval", help="Run data quality evaluation")
    eval_parser.add_argument(
        "-i", "--input",
        type=str,
        required=True,
        help="Path to JSON config file",
    )
    eval_parser.add_argument(
        "--json",
        action="store_true",
        default=False,
        help="Output result as JSON to stdout (for agent/automation consumption)",
    )

    calibration_parser = subparsers.add_parser("calibrate-judge", help="Compare saved judge decisions with human labels")
    calibration_parser.add_argument("-i", "--input", required=True, help="Path to the labeled JSONL panel, or to all_results.jsonl with --human-field")
    calibration_parser.add_argument(
        "--human-field", default=None,
        help="Read --input as Dingo's all_results.jsonl and take the human pass/fail label from this input field",
    )
    calibration_parser.add_argument(
        "--case-id-field", default=None,
        help="Input field that holds the case ID, used with --human-field (default: case_id)",
    )
    calibration_parser.add_argument(
        "--baseline", default=None, metavar="OLD",
        help="Results of an older judge on the same cases, in the same format as --input; adds what the --input judge fixed and broke",
    )

    # --- dingo info ---
    info_parser = subparsers.add_parser("info", help="List available evaluators and rule groups")
    info_parser.add_argument(
        "--rules", action="store_true", help="List rule-based evaluators",
    )
    info_parser.add_argument(
        "--llm", action="store_true", help="List LLM-based evaluators",
    )
    info_parser.add_argument(
        "--groups", action="store_true", help="List rule groups",
    )
    info_parser.add_argument(
        "--json",
        action="store_true",
        default=False,
        help="Output as JSON",
    )
    info_parser.add_argument(
        "--count",
        action="store_true",
        default=False,
        help="Print metric counts (rules, llm, groups, total_metrics=rules+llm). "
        "Human mode: counts only. With --json: prepend a \"counts\" object to the payload.",
    )

    # --- dingo serve ---
    serve_parser = subparsers.add_parser("serve", help="Start MCP server for AI agent integration")
    serve_parser.add_argument(
        "--transport",
        type=str,
        choices=["sse", "stdio"],
        default="sse",
        help="MCP transport type (default: sse)",
    )
    serve_parser.add_argument(
        "--host",
        type=str,
        default="0.0.0.0",
        help="Host to bind (default: 0.0.0.0)",
    )
    serve_parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="Port to listen on (default: 8000)",
    )

    # --- dingo eval-retrieval ---
    ret_parser = subparsers.add_parser(
        "eval-retrieval", help="Run retrieval benchmark evaluation against MTEB tasks"
    )
    ret_parser.add_argument(
        "--backend", type=str, default="agentic",
        help="Search backend name (default: agentic)",
    )
    ret_parser.add_argument(
        "--tasks", nargs="+", default=["SciFact"],
        help="MTEB or bundled task names to evaluate (default: SciFact)",
    )
    ret_parser.add_argument(
        "--api-url", type=str, default="",
        help="Search API base URL (default depends on backend)",
    )
    ret_parser.add_argument(
        "--api-token", type=str, default=None,
        help="API authentication token",
    )
    ret_parser.add_argument(
        "--limit", type=int, default=100,
        help="Number of results to retrieve per query (default: 100)",
    )
    ret_parser.add_argument(
        "--retrieval-mode", type=str, default="hybrid",
        help="Retrieval mode: hybrid, milvus, or es (default: hybrid)",
    )
    ret_parser.add_argument(
        "--sub-queries", type=int, default=None,
        help="Number of sub-queries for LLM rewrite (default: server decides)",
    )
    ret_parser.add_argument(
        "--search-type", type=str, default="paper",
        help="Meta-search type, for backend meta_search (default: paper)",
    )
    ret_parser.add_argument(
        "--sort-by", type=str, default=None,
        help="Meta-search sort field/mode",
    )
    ret_parser.add_argument(
        "--freshness-boost", type=str, default=None,
        help="Meta-search freshness boost mode, e.g. NONE, MILD, STRONG",
    )
    ret_parser.add_argument(
        "--filters-json", type=str, default=None,
        help="Meta-search filters as a JSON list string; a JSON object is accepted and wrapped into a list",
    )
    ret_parser.add_argument(
        "--max-queries", type=int, default=None,
        help="Limit number of queries for quick testing",
    )
    ret_parser.add_argument(
        "--title-fuzzy-enabled", action="store_true", default=False,
        help="Enable fuzzy title fallback matching (default: disabled)",
    )
    ret_parser.add_argument(
        "--title-fuzzy-threshold", type=float, default=0.95,
        help="Minimum title similarity to accept fuzzy match (default: 0.95)",
    )
    ret_parser.add_argument(
        "--title-fuzzy-margin", type=float, default=0.01,
        help="Minimum gap between best and second-best fuzzy score (default: 0.01)",
    )
    ret_parser.add_argument(
        "--title-fuzzy-min-len", type=int, default=20,
        help="Minimum normalized title length for fuzzy matching (default: 20)",
    )
    ret_parser.add_argument(
        "--title-fuzzy-max-candidates", type=int, default=300,
        help="Max fuzzy candidates re-ranked per hit (default: 300)",
    )
    ret_parser.add_argument(
        "--timeout", type=float, default=120.0,
        help="HTTP request timeout in seconds (default: 120)",
    )
    ret_parser.add_argument(
        "--rate-limit", type=float, default=None,
        help="Minimum seconds between API requests",
    )
    ret_parser.add_argument(
        "--max-workers", type=int, default=1,
        help="Number of concurrent search threads (default: 1)",
    )
    ret_parser.add_argument(
        "-o", "--output", type=str, default="outputs/retrieval_eval",
        help="Output directory (default: outputs/retrieval_eval)",
    )
    ret_parser.add_argument(
        "--json", action="store_true", default=False,
        help="Output result as JSON to stdout",
    )

    # --- open eval (LLM-as-Judge) ---
    ret_parser.add_argument(
        "--open-eval", action="store_true", default=False,
        help="Enable LLM-as-Judge open eval grading (Exa-style pointwise)",
    )
    ret_parser.add_argument(
        "--open-eval-model", type=str, default=None,
        help="LLM model for grading (e.g. gpt-4.1, gpt-4o)",
    )
    ret_parser.add_argument(
        "--open-eval-key", type=str, default=None,
        help="API key for the grading LLM",
    )
    ret_parser.add_argument(
        "--open-eval-api-url", type=str, default=None,
        help="API base URL for the grading LLM",
    )
    ret_parser.add_argument(
        "--open-eval-top-k", type=int, default=5,
        help="Grade top-k results per query (default: 5)",
    )
    ret_parser.add_argument(
        "--open-eval-aggregate", type=str, default="mean",
        choices=["mean", "median", "ndcg"],
        help="Score aggregation method (default: mean)",
    )
    ret_parser.add_argument(
        "--open-eval-prompt-mode", type=str, default="standard",
        choices=["standard", "detailed"],
        help="Grading prompt: standard (minimal) or detailed (full rubric)",
    )
    ret_parser.add_argument(
        "--open-eval-max-workers", type=int, default=4,
        help="Concurrent LLM grading threads (default: 4)",
    )
    ret_parser.add_argument(
        "--input-queries", type=str, default=None,
        help="Path to JSONL query file for standalone open eval (no MTEB corpus needed)",
    )

    # Backward compatibility: bare `dingo --input config.json`
    parser.add_argument(
        "-i", "--input",
        type=str,
        default=None,
        help=argparse.SUPPRESS,
    )

    return parser.parse_args(), parser


def get_config(path: str) -> dict:
    with open(path, 'r', encoding='utf-8') as f:
        data = json.load(f)
    return data


def _json_error(error_type: str, message: str, exit_code: int):
    """Output error as JSON and exit with the given code."""
    json.dump({
        "status": "error",
        "error_type": error_type,
        "message": message,
    }, sys.stderr, indent=2, ensure_ascii=False)
    sys.stderr.write("\n")
    sys.exit(exit_code)


def cmd_eval(args):
    """Run evaluation from a config file."""
    use_json = args.json

    try:
        input_data = get_config(args.input)
    except FileNotFoundError:
        if use_json:
            _json_error("ConfigError", f"Config file not found: {args.input}", EXIT_IO_ERROR)
        raise
    except json.JSONDecodeError as e:
        if use_json:
            _json_error("ConfigError", f"Invalid JSON in {args.input}: {e}", EXIT_CONFIG_ERROR)
        raise

    try:
        input_args = InputArgs(**input_data)
    except Exception as e:
        if use_json:
            _json_error("ConfigError", f"Invalid config: {e}", EXIT_CONFIG_ERROR)
        raise

    try:
        executor = Executor.exec_map["local"](input_args)
        result = executor.execute()
    except Exception as e:
        if use_json:
            _json_error("EvalError", str(e), EXIT_EVAL_ERROR)
        raise

    if use_json:
        json.dump(result.to_dict(), sys.stdout, indent=2, ensure_ascii=False)
        sys.stdout.write("\n")
    else:
        print(result)


def cmd_info(args):
    """List available evaluators and groups."""
    Model.load_model()

    show_all = not (args.rules or args.llm or args.groups)

    info = {}

    if show_all or args.rules:
        rules = {}
        for name, cls in sorted(Model.rule_name_map.items()):
            metric_type = getattr(cls, 'metric_type', '')
            groups = getattr(cls, 'group', [])
            required = [f.value for f in getattr(cls, '_required_fields', [])]
            rules[name] = {
                "metric_type": metric_type,
                "groups": groups,
                "required_fields": required,
            }
        info["rules"] = rules

    if show_all or args.llm:
        llm_evals = {}
        for name, cls in sorted(Model.llm_name_map.items()):
            required = [f.value for f in getattr(cls, '_required_fields', [])]
            llm_evals[name] = {
                "required_fields": required,
            }
        info["llm_evaluators"] = llm_evals

    if show_all or args.groups:
        groups = {}
        for group_name, rule_list in sorted(Model.rule_groups.items()):
            groups[group_name] = [cls.__name__ for cls in rule_list]
        info["groups"] = groups

    counts = {
        "rules": len(Model.rule_name_map),
        "llm": len(Model.llm_name_map),
        "groups": len(Model.rule_groups),
        "total_metrics": len(Model.rule_name_map) + len(Model.llm_name_map),
    }

    if args.json:
        if args.count:
            payload = {"counts": counts, **info}
            json.dump(payload, sys.stdout, indent=2, ensure_ascii=False)
        else:
            json.dump(info, sys.stdout, indent=2, ensure_ascii=False)
        sys.stdout.write("\n")
    elif args.count:
        for key in ("rules", "llm", "groups", "total_metrics"):
            print(f"{key}: {counts[key]}")
    else:
        _print_info_table(info)


def _print_info_table(info):
    """Pretty-print evaluator info as tables."""
    if "rules" in info:
        table = pt.PrettyTable()
        table.field_names = ["Rule", "Metric Type", "Groups", "Required Fields"]
        table.align = "l"
        for name, meta in info["rules"].items():
            table.add_row([
                name,
                meta["metric_type"],
                ", ".join(meta["groups"]) if meta["groups"] else "-",
                ", ".join(meta["required_fields"]) if meta["required_fields"] else "-",
            ])
        print(f"\n=== Rule Evaluators ({len(info['rules'])}) ===")
        print(table)

    if "llm_evaluators" in info:
        table = pt.PrettyTable()
        table.field_names = ["LLM Evaluator", "Required Fields"]
        table.align = "l"
        for name, meta in info["llm_evaluators"].items():
            table.add_row([
                name,
                ", ".join(meta["required_fields"]) if meta["required_fields"] else "-",
            ])
        print(f"\n=== LLM Evaluators ({len(info['llm_evaluators'])}) ===")
        print(table)

    if "groups" in info:
        table = pt.PrettyTable()
        table.field_names = ["Group", "Rules"]
        table.align = "l"
        table.max_width["Rules"] = 80
        for group_name, rule_names in info["groups"].items():
            table.add_row([group_name, ", ".join(rule_names)])
        print(f"\n=== Rule Groups ({len(info['groups'])}) ===")
        print(table)


def cmd_eval_retrieval(args):
    """Run retrieval benchmark evaluation."""
    from dingo.config.input_args import OpenEvalArgs, RetrievalArgs

    filters = None
    if args.filters_json:
        try:
            parsed_filters = json.loads(args.filters_json)
        except json.JSONDecodeError as e:
            if args.json:
                _json_error("ConfigError", f"Invalid --filters-json: {e}", EXIT_CONFIG_ERROR)
            raise
        if isinstance(parsed_filters, dict):
            filters = [parsed_filters]
        elif isinstance(parsed_filters, list):
            filters = parsed_filters
        else:
            message = "--filters-json must decode to a JSON list or object"
            if args.json:
                _json_error("ConfigError", message, EXIT_CONFIG_ERROR)
            raise ValueError(message)

    open_eval = None
    if args.open_eval:
        open_eval = OpenEvalArgs(
            enabled=True,
            model=args.open_eval_model,
            key=args.open_eval_key,
            api_url=args.open_eval_api_url,
            top_k=args.open_eval_top_k,
            aggregate=args.open_eval_aggregate,
            max_workers=args.open_eval_max_workers,
            prompt_mode=args.open_eval_prompt_mode,
        )

    retrieval_config = RetrievalArgs(
        backend=args.backend,
        api_url=args.api_url,
        api_token=args.api_token,
        limit=args.limit,
        retrieval_mode=args.retrieval_mode,
        sub_queries=args.sub_queries,
        search_type=args.search_type,
        sort_by=args.sort_by,
        freshness_boost=args.freshness_boost,
        filters=filters,
        max_queries=args.max_queries,
        title_fuzzy_enabled=args.title_fuzzy_enabled,
        title_fuzzy_threshold=args.title_fuzzy_threshold,
        title_fuzzy_margin=args.title_fuzzy_margin,
        title_fuzzy_min_len=args.title_fuzzy_min_len,
        title_fuzzy_max_candidates=args.title_fuzzy_max_candidates,
        timeout=args.timeout,
        rate_limit=args.rate_limit,
        max_retries=3,
        max_workers=args.max_workers,
        open_eval=open_eval,
        input_queries=getattr(args, "input_queries", None),
    )

    input_data = {
        "task_name": "retrieval_eval",
        "input_path": ",".join(args.tasks) if not args.input_queries else "__open_eval__",
        "output_path": args.output,
        "executor": {
            "retrieval": retrieval_config.model_dump(),
        },
    }

    use_json = args.json

    try:
        input_args = InputArgs(**input_data)
    except Exception as e:
        if use_json:
            _json_error("ConfigError", f"Invalid config: {e}", EXIT_CONFIG_ERROR)
        raise

    try:
        executor = Executor.exec_map["retrieval"](input_args)
        result = executor.execute()
    except Exception as e:
        if use_json:
            _json_error("EvalError", str(e), EXIT_EVAL_ERROR)
        raise

    if use_json:
        json.dump(result.to_dict(), sys.stdout, indent=2, ensure_ascii=False)
        sys.stdout.write("\n")
    else:
        print(result)


def cmd_serve(args):
    """Start the MCP server for AI agent integration."""
    import importlib.util
    import os

    project_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    mcp_server_path = os.path.join(project_root, "mcp_server.py")

    if not os.path.exists(mcp_server_path):
        print(f"Error: mcp_server.py not found at {mcp_server_path}", file=sys.stderr)
        print("Make sure you are running from the dingo project directory.", file=sys.stderr)
        sys.exit(1)

    spec = importlib.util.spec_from_file_location("mcp_server", mcp_server_path)
    mcp_module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mcp_module)

    mcp = mcp_module.mcp

    print(f"Starting Dingo MCP server (transport={args.transport})")
    print("Available tools: run_dingo_evaluation, list_dingo_components, get_rule_details, "
          "get_llm_details, get_prompt_details, run_quick_evaluation")

    if args.transport == "sse":
        mcp.settings.host = args.host
        mcp.settings.port = args.port
        print(f"Listening on {args.host}:{args.port}")
        mcp.run(transport="sse")
    else:
        mcp.run(transport="stdio")


def cmd_calibrate_judge(args):
    from contextlib import nullcontext

    from dingo.io.output.judge_calibration import summarize_dingo_results, summarize_judge_calibration

    if args.case_id_field is not None and args.human_field is None:
        print("--case-id-field needs --human-field", file=sys.stderr)
        sys.exit(EXIT_CONFIG_ERROR)
    try:
        with (
            open(args.input, encoding="utf-8") as panel,
            nullcontext() if args.baseline is None else open(args.baseline, encoding="utf-8") as baseline,
        ):
            if args.human_field is None:
                report = summarize_judge_calibration(panel, baseline)
            else:
                report = summarize_dingo_results(panel, args.human_field, args.case_id_field or "case_id", baseline)
    except OSError as error:
        print(f"Cannot read calibration panel: {error}", file=sys.stderr)
        sys.exit(EXIT_IO_ERROR)
    except ValueError as error:
        print(f"Invalid calibration panel: {error}", file=sys.stderr)
        sys.exit(EXIT_CONFIG_ERROR)
    if args.baseline is not None:
        report["comparison"] = {"old_judge": args.baseline, "new_judge": args.input, **report["comparison"]}
    print(json.dumps(report, ensure_ascii=False, indent=2))


def main():
    args, parser = parse_args()

    # Backward compatibility: `dingo --input config.json` (no subcommand)
    if args.command is None and args.input:
        input_data = get_config(args.input)
        input_args = InputArgs(**input_data)
        executor = Executor.exec_map["local"](input_args)
        result = executor.execute()
        print(result)
        return

    if args.command == "eval":
        cmd_eval(args)
    elif args.command == "eval-retrieval":
        cmd_eval_retrieval(args)
    elif args.command == "calibrate-judge":
        cmd_calibrate_judge(args)
    elif args.command == "info":
        cmd_info(args)
    elif args.command == "serve":
        cmd_serve(args)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
