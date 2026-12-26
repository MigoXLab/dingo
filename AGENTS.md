# Dingo — Agent Instructions

## Project Overview

Dingo is a comprehensive AI data quality evaluation tool for ML practitioners, data engineers, and AI researchers. It systematically assesses training data, fine-tuning datasets, and production AI systems using rule-based, LLM-based, and agent-based evaluation methods.

**Repository**: https://github.com/MigoXLab/dingo
**PyPI**: `pip install dingo-python`
**License**: Apache 2.0

## Tech Stack

| Layer | Technology |
|-------|------------|
| Language | Python 3.10+ |
| Data Models | Pydantic (BaseModel, extra="allow") |
| LLM Integration | OpenAI SDK (supports any compatible API) |
| MCP Server | FastMCP + SSE transport |
| Distributed | PySpark (optional) |

## Directory Structure

```
dingo/
├── AGENTS.md                ← this file (agent instructions)
├── setup.py                 ← package config (extras_require for optional deps)
├── mcp_server.py            ← MCP server entry point (legacy, use `dingo serve` instead)
├── requirements/
│   ├── runtime.txt          ← core dependencies (minimal)
│   ├── datasource.txt       ← optional datasource deps (S3, SQL, Parquet, etc.)
│   ├── optional.txt         ← heavy optional deps (torch, pyspark, etc.)
│   └── agent.txt            ← agent evaluation deps (langchain, tavily)
│
├── SKILL.md                 ← AI agent skill definition (symlink → clawhub/SKILL.md)
├── dingo/                   ← core Python package
│   ├── config/
│   │   └── input_args.py    ← InputArgs, EvalPiplineConfig, EvaluatorGroupConfig
│   ├── io/
│   │   ├── input/data.py    ← Data model (Pydantic, extra="allow")
│   │   └── output/          ← ResultInfo, EvalDetail, SummaryModel, BenchmarkReport
│   │       └── benchmark_report.py ← Multi-system/dataset comparison & aggregation
│   ├── data/
│   │   ├── datasource/      ← LocalDataSource, SQLDataSource, S3DataSource, repository_code_local/s3, HFDataSource
│   │   ├── dataset/         ← Dataset implementations per source, including repository_code_local/s3
│   │   ├── searcher.py      ← Searcher protocol + SearchResult + registry (mock, ES)
│   │   └── converter/       ← Format converters (JSON, JSONL, CSV, Parquet, MinerU, etc.)
│   │       └── ms_swift.py  ← ms-swift evaluator-field preparation
│   │       └── repository_code_jsonl.py ← code JSONL parsing and cross-record duplicates
│   ├── model/
│   │   ├── model.py         ← Model registry (rule_register, llm_register)
│   │   ├── rule/            ← Rule-based evaluators (80+ built-in)
│   │   │   ├── base.py      ← BaseRule
│   │   │   ├── scibase/      ← Scientific metadata field validators
│   │   │   │   ├── base_field_validation.py ← Shared field validation execution and normalization
│   │   │   │   └── base_check_paper.py ← Shared Paper and Quanliang metadata checks
│   │   │   ├── rule_common.py ← Common rules (text quality, format, PII, etc.)
│   │   │   ├── repository_code_quality/ ← code_validator rule adapter and imported rule snapshot
│   │   │   ├── agent_trace/
│   │   │   │   └── rule_ms_swift.py ← ms-swift standardized-delivery validation
│   │   │   ├── guobiao/
│   │   │   │   └── rule_tc609_quality.py ← TC609 quality metrics and placeholders
│   │   │   ├── rule_search_ranking.py ← IR ranking metrics (NDCG, MRR, Recall, Precision, MAP, HitRate)
│   │   │   └── utils/       ← Shared utilities (normalize, ngrams, etc.)
│   │   └── llm/             ← LLM-based evaluators
│   │       ├── base_openai.py ← BaseOpenAI (base class for all LLM evaluators)
│   │       ├── text_quality/  ← Text quality evaluators (V4, V5)
│   │       ├── code_quality/  ← Shared core, separate classification/quality evaluators, prompts and pipeline
│   │       ├── repository_code_quality/ ← repository code rule and LLM pipeline
│   │       ├── rag/          ← RAG metrics (Faithfulness, Precision, Recall, etc.)
│   │       ├── llm_search_result_relevance.py ← Search result relevance (Exa-style pointwise)
│   │       ├── hhh/          ← 3H evaluators (Honest, Helpful, Harmless)
│   │       ├── compare/      ← Document comparison evaluators
│   │       └── agent/        ← Agent-based evaluators
│   │           ├── base_agent.py  ← BaseAgent
│   │           ├── tools/         ← Tool registry + implementations
│   │           ├── agent_fact_check.py
│   │           └── agent_hallucination.py
│   ├── exec/
│   │   ├── local.py         ← LocalExecutor (single machine, cross-layer conflict detection)
│   │   ├── spark.py         ← SparkExecutor (distributed)
│   │   └── retrieval.py     ← RetrievalExecutor (MTEB retrieval benchmarks)
│   ├── retrieval/            ← Retrieval evaluation module
│   │   ├── sciverse_quality.py ← Agentic source verification and authority metadata enrichment
│   │   ├── search_client.py ← SearchClient ABC + registry + PaperResult/SearchResponse
│   │   ├── tasks/           ← Bundled retrieval datasets (JSON)
│   │   ├── backends/
│   │   │   └── agentic.py   ← AgenticSearchClient (local + public mode)
│   │   ├── mteb_adapter.py  ← SearchClientModel (MTEB SearchProtocol adapter)
│   │   └── eval_utils.py    ← normalize_title, resolve_hit, save_json
│   └── run/
│       └── cli.py           ← CLI entry point (subcommands: eval, eval-retrieval, info, serve)
│
├── examples/                ← Usage examples (SDK, CLI, various scenarios)
├── test/                    ← Test suite
│   ├── data/                ← Test data files
│   ├── env/                 ← Test environment configs
│   └── scripts/             ← Test scripts (pytest)
└── docs/                    ← Documentation
    ├── config.md            ← InputArgs and nested configuration reference
    ├── dataset/             ← Datasource and dataset-format guides
    │   ├── s3.md            ← S3/Ceph/MinIO configuration and usage
    │   ├── repository_code_local.md ← repository_local source guide
    │   └── repository_code_s3.md    ← repository_s3 source guide
    ├── repository_code_quality/ ← Repository code QC guides (main/V2/comparison/environment)
    └── tc609/               ← TC609-specific rule and LLM documentation
```

## Core Concepts

### Data Flow

```
Data Input → Interface (SDK/CLI/MCP) → Datasource → Dataset → Converter → Evaluator → Executor → Report
```

### Registration System

All evaluators use decorator-based registration:

```python
# Rule evaluator
@Model.rule_register('QUALITY_BAD_COMPLETENESS', ['default', 'pretrain'])
class MyRule(BaseRule):
    @classmethod
    def eval(cls, input_data: Data) -> EvalDetail: ...

# LLM evaluator
@Model.llm_register('MyLLMEvaluator')
class MyLLMEvaluator(BaseOpenAI):
    prompt = "..."
    @classmethod
    def build_messages(cls, input_data: Data) -> List: ...

# Agent evaluator
@Model.llm_register('MyAgent')
class MyAgent(BaseAgent):
    available_tools = ["tavily_search"]
    @classmethod
    def eval(cls, input_data: Data) -> EvalDetail: ...
```

### Data Model

`Data` uses `extra = "allow"` — any field can be set dynamically:

```python
class Data(BaseModel):
    class Config:
        extra = "allow"
```

Common fields: `data_id`, `prompt`, `content`, `image`, `context`, `raw_data`, `reference`, `user_input`, `response`, `retrieved_contexts`.

### InputArgs Configuration

```python
input_data = {
    "input_path": "data.jsonl",
    "dataset": {"source": "local", "format": "jsonl"},
    "executor": {"max_workers": 4, "batch_size": 10, "result_save": {"bad": True, "good": True}},
    "evaluator": [
        {
            "fields": {"content": "text_field", "prompt": "question_field"},
            "evals": [
                {"name": "RuleAbnormalChar"},
                {"name": "LLMTextQualityV5", "config": {"key": "...", "model": "gpt-4o", "api_url": "..."}}
            ]
        }
    ]
}
```

### Supported Data Formats

| Format | `dataset.format` | Description |
|--------|-------------------|-------------|
| JSON | `json` | Top-level array, each element is one sample |
| JSONL | `jsonl` | One JSON object per line |
| ms-swift | `ms_swift` | Agent trajectory JSONL; preserves raw fields and prepares selected evaluator fields |
| CSV | `csv` | Comma-separated values with header |
| Parquet | `parquet` | Apache Parquet columnar format |
| Plain text | `plaintext` | One line per sample, mapped to `content` |
| List JSON | `listjson` | Top-level `{key: [...]}` structure |
| MinerU V1 | `mineru` | MinerU `content_list.json` (flat block array) |
| MinerU V2 | `mineru_v2` | MinerU `content_list_v2.json` (pages × blocks) |
| Repository Code JSONL | `repository_code_jsonl` | JSONL parsing plus streaming cross-record duplicate annotation carried as an extra field |

MinerU formats automatically flatten blocks into `Data` objects, preserving all original fields (type, bbox, page_idx, etc.) via Pydantic `extra="allow"`. Use `dataset.mineru_config.include_types` to filter by block type.

The `ms_swift` converter lives in `dingo/data/converter/ms_swift.py`. Full
standardized-delivery validation belongs to `RuleMsSwiftSchema` in
`dingo/model/rule/agent_trace/rule_ms_swift.py`; converter preparation is independent of schema validation. It prepares
independent `<EvaluatorName>_<field>` fields for all 9 deterministic Agent rules
and 8 Agent LLM metrics, only when selected in `evaluator[].evals`.
Each deterministic rule owns its parsing and field assembly in its `prepare_*`
function; LLM metrics continue sharing `_messages_content()`. `LLMAgentQueryDifficulty`
is a labeling metric: `hard` / `not_hard` / `undeterminable` never raise an issue,
and the full labeling output is kept in `reason[1]`.
Map these fields in a separate evaluator block for each metric. Initial LLM
inputs contain only message `role`/`content`, with empty prompts; Plan Adherence
also receives an empty context. Tool results are paired by call ID; execution
status and duration extensions are copied only when explicitly present.
Loop detection additionally pairs call IDs with actual tool results, preserving
the recognized execution prefix verbatim in `result_headers` and the Output body
in `result`. Its pure-rule comparison uses exact tool/arguments plus fixed
character 5-gram result similarity (configurable `threshold`, `min_repeats`),
including single-call patterns; missing results compare as empty strings. It does
not judge whether repetition is useful. Traces shorter than `min_repeats` are N/A.
See `docs/agent_trace/ms_swift.md` and `examples/agent/loop_detection.py` for mappings
and limitations.
Each converted record privately tracks the fields actually generated by its
selected preparers. Local result output removes these fields from a copy via
`ResultInfo.without_derived_fields()`, preserving both existing output formats
and conflict backups. No manually maintained cleanup list is needed.

### Execution Modes

| Mode | Class | Use Case |
|------|-------|----------|
| Local | `Executor.exec_map["local"]` | Development, < 100K rows |
| Spark | `Executor.exec_map["spark"]` | Production, > 1M rows |
| Retrieval | `Executor.exec_map["retrieval"]` | Search API benchmark evaluation (MTEB) |

### Optional Dependencies (extras_require)

```bash
pip install dingo-python                # Core (includes all datasource support)
pip install "dingo-python[hhem]"        # + HHEM hallucination detection (transformers + torch)
pip install "dingo-python[agent]"       # + Agent-based evaluation (langchain)
pip install "dingo-python[retrieval]"   # + Retrieval benchmark evaluation (mteb, tqdm)
pip install "dingo-python[repository]"  # + Tree-sitter repository truncation detection
pip install "dingo-python[all]"         # + Everything
```

## Development Conventions

### General

- Python 3.10+ required
- Code comments in English or Chinese (both acceptable)
- All evaluators must return `EvalDetail` with `metric`, `status`, `label`, `reason`
- Use lazy imports for optional heavy dependencies (torch, transformers, pyarrow, etc.)
- Never hardcode API keys; use environment variables or config parameters

### Adding a New Rule Evaluator

1. Create class in `dingo/model/rule/rule_common.py` (or a new file under `dingo/model/rule/`)
2. Inherit from `BaseRule`
3. Decorate with `@Model.rule_register(metric_type, groups)`
4. Implement `eval(cls, input_data: Data) -> EvalDetail` as classmethod
5. Set `_required_fields` to declare needed input fields

### Adding a New LLM Evaluator

1. Create class in `dingo/model/llm/` (appropriate subdirectory)
2. Inherit from `BaseOpenAI`
3. Decorate with `@Model.llm_register('EvaluatorName')`
4. Set `prompt` attribute or override `build_messages()`
5. Override `parse_result()` if custom response parsing needed

### Adding a New Datasource

1. Create datasource class in `dingo/data/datasource/`
2. Create dataset class in `dingo/data/dataset/`
3. Register in the respective `__init__.py`
4. Use lazy imports if new dependencies required
5. Add dependency to `requirements/runtime.txt` (core) or `setup.py` extras (heavy/optional)

### Testing

```bash
# Run all tests
pytest test/scripts --ignore=test/scripts/data

# Run specific test
pytest test/scripts/model/llm/test_rag.py -v

# Integration tests (CLI)
dingo eval --input .github/env/local_plaintext.json
dingo eval --input .github/env/local_json.json --json
```

### CLI Reference

Dingo provides a `dingo` CLI command (installed via `pip install dingo-python`):

```bash
# Run evaluation (primary command)
dingo eval --input config.json            # Human-readable output
dingo eval --input config.json --json     # JSON output (for agents/automation)

# Run retrieval benchmark evaluation
dingo eval-retrieval --backend agentic --tasks SciFact \
  --api-url https://api.sciverse.space --api-token <token> --limit 100
dingo eval-retrieval --tasks SciFact LitSearch --max-queries 50 --max-workers 4 \
  --api-url http://localhost:8080
dingo eval-retrieval --backend agentic --tasks cjk_evalset_v1 \
  --api-url https://api.sciverse.space --api-token <token> --limit 100

# Compare saved judge decisions with human labels (JSON report on stdout)
dingo calibrate-judge --input panel.jsonl
dingo calibrate-judge --input path/to/run/all_results.jsonl --human-field human --case-id-field case_id
dingo calibrate-judge --input new.jsonl --baseline old.jsonl  # what the new judge fixed and broke

# List available evaluators, groups
dingo info                                # Show all (rules, LLM, groups)
dingo info --rules                        # Rule evaluators only
dingo info --llm                          # LLM evaluators only
dingo info --groups                       # Rule groups only
dingo info --json                         # JSON output
dingo info --count                        # Metric counts only (rules / llm / groups / total_metrics)
dingo info --json --count                  # JSON with top-level "counts" plus full lists

# Start MCP server (for AI agent integration)
dingo serve                               # SSE transport on 0.0.0.0:8000
dingo serve --port 9000                   # Custom port
dingo serve --transport stdio             # stdio transport (for local agent)

# Backward compatibility (no subcommand)
dingo --input config.json                 # Same as `dingo eval --input config.json`
python -m dingo.run.cli --input config.json
```


### Version Conventions

- Version defined in `setup.py` (`version="2.0.0"`)
- Follow semantic versioning (MAJOR.MINOR.PATCH)

## MCP Server

Start via CLI: `dingo serve` (SSE default) or `dingo serve --transport stdio`
Legacy entry point: `mcp_server.py`
Framework: FastMCP

### Available MCP Tools

| Tool | Purpose |
|------|---------|
| `run_dingo_evaluation` | Run rule or LLM evaluation on a file |
| `list_dingo_components` | List rule groups, LLM models, prompts |
| `get_rule_details` | Get details about a specific rule |
| `get_llm_details` | Get details about a specific LLM evaluator |
| `get_prompt_details` | Get embedded prompt for an LLM |
| `run_quick_evaluation` | Goal-based evaluation (auto-infer settings) |

### MCP Environment Variables

| Variable | Purpose |
|----------|---------|
| `OPENAI_API_KEY` | OpenAI API key for LLM evaluation |
| `OPENAI_BASE_URL` | Custom API base URL |
| `OPENAI_MODEL` | Model name (default: gpt-4) |
| `DEFAULT_OUTPUT_DIR` | Default output directory |
| `LOG_LEVEL` | Logging level (default: info) |

## Documentation Impact

Treat user-facing configuration and datasource documentation as part of the same change as the implementation:

1. If `InputArgs`, `DatasetArgs`, or any nested configuration model changes, update `docs/config.md` in the same task. Document field names, types, defaults, required conditions, accepted values, and security-sensitive serialization behavior.
2. If a datasource's URI syntax, authentication, supported formats, loading behavior, or limitations change, update the corresponding `docs/dataset/<source>.md` guide and runnable example under `examples/dataset/`.
3. If a converter or `dataset.format` is added, removed, or changes behavior, update the supported-format table in `docs/config.md` and any specialized dataset guide.
4. Do not copy real credentials, tokens, internal cookies, or passwords into documentation or examples. Examples must read secrets from environment variables or use obvious placeholders.
5. Internal refactoring that does not change a documented contract does not require artificial documentation edits; state that documentation is not affected in the final report.

Before completing a configuration or datasource change, report these checks:

| Area | Result | Reason |
|------|--------|--------|
| `docs/config.md` | Updated / Not affected | Explain the changed configuration contract or why none changed |
| `docs/dataset` | Updated / Not affected | Explain the datasource/format behavior change or why none changed |
| `examples/dataset` | Updated / Not affected | Explain whether runnable usage changed |

## Config Maintenance Rules

When these events occur, update the corresponding files:

| Event | Update |
|-------|--------|
| New evaluator added | Ensure registration decorator is correct; update `docs/metrics.md` |
| TC609 documentation added or changed | Keep TC609-specific Markdown in `docs/tc609/`; keep the shared `docs/metrics.md` in place |
| New datasource added | Update `requirements/runtime.txt`, `setup.py` extras if heavy, README install section |
| Public dataset or datasource configuration changed | Update `docs/config.md`, the relevant `docs/dataset/<source>.md`, examples, and tests in the same task |
| Dataset format added, removed, or changed | Update the format table in `docs/config.md` and the relevant specialized guide/example |
| New dependency added | Decide: `runtime.txt` (core) vs `setup.py` extras (heavy/optional); use lazy import for optional |
| New MCP tool added | Update MCP Tools table in this file |
| New CLI subcommand added | Update CLI Reference section in this file |
| New search backend added | Add to `dingo/retrieval/backends/`, register with `@register_backend` |
| Directory structure change | Update this file |
| Version bump | Update `setup.py` version field |

After completing a feature, check if any of the above need updating.
