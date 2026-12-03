# Repository Code Quality Pipeline

`LLMRepositoryCodeQualityPipeline` is the initial repository-code quality entry point.
It combines per-record model review with deterministic and cross-record rules.
This is version 1 and is kept frozen: it never picks up checks added by later versions.
For the newer checks, select `LLMRepositoryCodeQualityPipelineV2`
(see [repository_code_quality_v2.md](repository_code_quality_v2.md)).

For the `code_validator` main QC decision policy, use version 3,
`LLMRepositoryCodeQualityPipelineV3`, with `dataset.format=repository_code_jsonl`
and `fields={}`. It runs the same repository rule battery, enables ClamAV and
Gitleaks, selects review candidates by issue code (1% deterministic sampling
for header findings), and replays fail/review/coverage dispositions. It does
not add Dingo-only advertisement, security, or repetition rules. Supply the
standard `key`, `api_url`, and `model` evaluator config; this model entry point
rejects missing credentials instead of silently treating unreviewed candidates
as final. Like V1/V2, V3 is a version snapshot selected by evaluator name. The
rule-only entry point is `RuleRepositoryCodeValidator`.
Both use Dingo's packaged `rules/config/strict_schema.json` for the main QC
field policy, so the reference project's checkout is not needed at runtime.
For a rule-only run, copy
`examples/repository_code_quality/main_rule_config.json`, set its `input_path`
and `output_path`, then run `dingo eval --input <config.json> --json`.

The existing `LLMRepositoryCodeQualityPipeline` below remains an extended
Dingo research pipeline with additional checks and therefore may produce
different decisions from the main QC policy.

`LLMRepositoryCodeQualityPipeline` is the Dingo entry point for repository-code
quality. It calls `RuleRepositoryCodeValidator.eval()` for the repository-code
rules included in Dingo, then runs Dingo's additional deterministic
security/repetition checks and configured LLM stages. The converter performs
cross-record duplicate detection before the pipeline runs. These rules were
originally adapted from `code_validator`; execution does not import, invoke,
or require that separate project.

The public Dingo result is one `EvalDetail`. Imported issue codes are exposed as
`CodeValidator.<issue_code>`; duplicate findings retain the `Similarity.*`
labels and carry their original codes in `repository_duplicate_findings`.
`[fail]` issues set `status=true`; `[review]` issues set `verdict=warning`; and
`[not_evaluated]` codes report coverage gaps. A failed LLM stage adds a
`REVIEW_EXECUTION_ERROR.<stage>` label. Existing confirmed rule failures remain
bad records even when an LLM stage fails; a record with no confirmed finding
becomes non-applicable if model review fails.

The imported rules cover schema, content identity and validity, syntax and
truncation, quality anomalies, PII/secrets, malware signatures and behavior
candidates, license/header checks, language/path/metadata consistency, illegal
content candidates, and document/fence checks. Cross-record checks cover exact
content, normalized Token exact and near duplicates, and structured document
exact and near duplicates. Token duplicates are failures. Structured/document
exact and near duplicates are review candidates, matching the main
`code_validator` disposition.

| Check | Dingo label | Decision source |
|---|---|---|
| Per-record schema, identity, content, syntax, quality, security, metadata and document checks | `CodeValidator.<issue_code>` | Imported `code_validator` rule registry |
| Exact content duplicate | `Similarity.Exact_Content_Duplicate` | Imported SHA-256 content fingerprint |
| Token sequence duplicate | `Similarity.Normalized_Token_Duplicate` | Imported normalized token fingerprint |
| Token near duplicate | `Similarity.Token_Shingle_Near_Duplicate` | Imported token shingle/Jaccard logic |
| Structured content duplicate or near duplicate | `Similarity.Structured_Content_Duplicate`, `Similarity.Structured_Content_Near_Duplicate` | Imported structured fingerprints; both are `review` |
| Mechanical repetition within a document | `Similarity.Intra_Document_Repetition` | Dingo deterministic check |
| Confirmed sensitive/security content | `Security.*` | Dingo deterministic checks |
| Advertisement, contextual sensitive data and prohibited/political content | `Effectiveness.Advertisement`, `Security.*` | Dingo LLM stages |

Cross-record findings are annotated by the `repository_code_jsonl` converter in input order
during the load phase, before concurrent evaluation. The first
record in a duplicate group is retained as the representative and is not marked duplicate.
Imported rule failures do not skip useful LLM stages. Empty content and whole-record
placeholder/error payloads skip contextual model review. Unsupported languages or
unavailable parsers are reported as coverage gaps rather than truncation failures.
Security findings include the raw matched value in `EvalDetail.reason` so reviewers can
verify each hit. Raw values remain local and are removed from candidates before contextual
LLM review. The evaluator only detects and reports findings; it never replaces or mutates
`content`. Treat result files as sensitive artifacts and restrict their access accordingly.

The `repository` extra installs Pygments, tree-sitter-language-pack, YARA, and
phonenumbers. YARA rules are bundled in the package. Environment checks run
once per process before the first record is evaluated (fail-fast): a missing
YARA engine or Pygments, or a tree-sitter-language-pack older than 1.13
(0.9.x lacks eight grammars and silently degrades syntax checks), raises
immediately with the `pip install 'dingo-python[repository]'` hint instead of
producing degraded results. Optional fallbacks (phonenumbers, enry) only log
a warning when absent; missing syntax-arbitration tools (real parsers,
cross-version arbiter venv) also only warn — first-pass syntax failures then
stand as failures without cross-check, matching the single-source
arbitration policy.

ClamAV and Gitleaks are integrated into the Dingo rule adapter. The full
`LLMRepositoryCodeQualityPipeline` (V1) and `LLMRepositoryCodeQualityPipelineV3`
enable both by default; set
`clamav_enabled=false` or `gitleaks_enabled=false` to disable one explicitly.
The standalone rule evaluator leaves both disabled by default. An enabled but
unavailable scanner (missing executable, failing capability probe) raises
immediately at startup — install the system commands before running, or
disable the scanner explicitly. Install the
system commands separately: the Python `repository` extra does not install
ClamAV, its signature database, or Gitleaks. ClamAV rejects databases older
than 30 days. Optional `clamav_executable` / `gitleaks_executable` select the
command; `clamav_timeout` / `gitleaks_timeout` default to 600 / 300 seconds
per batch. The repository-specific datasets stage scanner results for each
`executor.batch_size` input batch; the rule adapter reads each record's staged
result. Direct evaluator calls scan one record. The shared `LocalExecutor` has
no repository-specific scanning branch.

### 评估器扫描与复核配置

仓库代码评估器 `RuleRepositoryCodeValidator` / `LLMRepositoryCodeQualityPipeline` /
`LLMRepositoryCodeQualityPipelineV3` 通过现有 `evaluator[].evals[].config` 扩展字段读取配置：

| 字段 | 类型 | 默认值 | 说明 |
|---|---|---|---|
| `clamav_enabled` | bool | 完整管线 true；规则评估器 false | 启用 ClamAV；需安装命令和 30 天内病毒库 |
| `gitleaks_enabled` | bool | 完整管线 true；规则评估器 false | 启用 Gitleaks |
| `clamav_executable` | str | clamscan | 命令名或绝对路径 |
| `gitleaks_executable` | str | gitleaks | 命令名或绝对路径 |
| `clamav_timeout` | int | 600 | 单批扫描超时秒数，正整数 |
| `gitleaks_timeout` | int | 300 | 单批扫描超时秒数，正整数 |
| `header_sample_rate` | float | 0.01 | `LLMRepositoryCodeQualityPipelineV3` 对头部噪声候选的模型复核比例，范围 0–1 |

命令缺失或执行失败保留为未评估标签，不作为命中送模型。
完整管线复用标准 `key` / `api_url` / `model` 配置；扫描字段不会进入模型请求。
完整管线默认启用两个扫描器；业务数据集按 `executor.batch_size` 预扫描，评估器复用逐记录结果。直接调用评估器时逐记录扫描。规则评估器默认关闭扫描器，只产生候选；完整管线执行候选终判。
扫描器只保留签名/规则 ID，业务结果可能包含原始代码和其他敏感证据；配置快照仍沿用
现有安全序列化。参见 [能力与口径对照](repository_code_quality_comparison.md)。

ClamAV hits merge with YARA and behavior evidence into one `malware_candidate`.
Gitleaks emits `gitleaks_secret_candidate` with rule IDs only. Both candidates
use the internal `LLMRepositoryCandidateReview` stage through Dingo's existing
LLM client. `confirmed` changes the candidate reason to `[fail]` and marks the
record bad; `overturned` changes it to `[pass]`; `uncertain` keeps `[review]`.
Other confirmed findings on the same record remain failures. Scanner execution
errors emit `[not_evaluated]` labels (`clamav_scan_error`, `gitleaks_scan_error`)
and are never sent to the model as positive findings. Missing tools therefore
remain visible in Dingo's standard report. Model errors retain candidates and
add `REVIEW_EXECUTION_ERROR.<stage>`. The main QC candidate stage uses the
reference project's per-code criteria and 6,000-character evidence windows,
including malware line windows and expanded illegal-content context.
TruffleHog is not connected
in either project's main quality path.

This pipeline targets single-machine runs on a fixed server via
`LocalExecutor`. See the [environment deployment guide](repository_code_quality_environment.md)
for scanner, virus database, and syntax-arbiter setup. Install with the source checkout and run:

```bash
pip install -e "<dingo-checkout>[repository]"
```

From the checkout, `python -m pip install -e ".[repository]"` installs Dingo's
core/runtime dependencies and `requirements/repository.txt`. Installing that
requirements file alone installs only the extra rule dependencies. Python
3.10+ is required. The extra includes Pygments, both main Tree-sitter packages,
YARA Python bindings, phonenumbers, PyYAML, unicodedata2, regex, json5 and toml.

System tools must be installed through the operating system or an approved
binary distribution. Gitleaks must be 8.19 or newer: the pipeline invokes the
`gitleaks dir` subcommand introduced in 8.19, so older 8.x releases shipped by
distribution repositories cannot be used; on Linux, install the official
binary from GitHub Releases instead. On macOS with Homebrew:

```bash
brew install clamav gitleaks
# Configure freshclam's database/mirror settings for your environment first.
freshclam
clamscan --version
gitleaks version
```

On Ubuntu/Debian, ClamAV comes from apt and Gitleaks from GitHub Releases:

```bash
sudo apt update && sudo apt install -y clamav
sudo systemctl enable --now clamav-freshclam   # keep the signature database current
GITLEAKS_VERSION=8.24.3
curl -LO "https://github.com/gitleaks/gitleaks/releases/download/v${GITLEAKS_VERSION}/gitleaks_${GITLEAKS_VERSION}_linux_x64.tar.gz"
sudo tar -xf "gitleaks_${GITLEAKS_VERSION}_linux_x64.tar.gz" -C /usr/local/bin gitleaks
sudo chmod +x /usr/local/bin/gitleaks
```

On CentOS/RHEL/Rocky, install ClamAV from EPEL (`dnf install -y epel-release
clamav clamav-update`, then `systemctl enable --now clamav-freshclam`) and
Gitleaks from GitHub Releases the same way.

ClamAV needs a readable signature database updated within 30 days; installing
the command alone is insufficient. `yara-python` wheels bundle the engine on
supported platforms; source builds may require the system libyara/build tools.
Optional syntax arbitration commands are `swift`, `clang`, `gfortran`,
`iverilog`, and `glslangValidator`; install the corresponding compiler packages
for the target OS. Missing optional syntax tools reduce arbitration coverage.
No Python requirements entry can install these system commands or virus data.

Prepare the separate cross-version arbitration environment from the checkout:

```bash
python3 -m venv ~/.dingo/arbiter
~/.dingo/arbiter/bin/python -m pip install -r requirements/repository-arbiter.txt
```

Use an existing arbiter environment if already configured. Keep the old grammar
pack isolated from the main Dingo environment. Model review also requires
`OPENAI_API_KEY`, `OPENAI_BASE_URL`, and `OPENAI_MODEL` for the example entry point;
S3 input requires the standard Dingo S3 connection configuration.

Syntax checks use every arbitration tool by default (no flags needed):
real compilers (`swift`/`clang`/`gfortran`/`iverilog`/`glslangValidator`,
auto-detected) and the pack2 cross-version interpreter. The pack2 interpreter
needs a separate environment with `tree-sitter-language-pack>=0.9,<1.0`
(`tree-sitter-language-pack>=0.9,<1.0`); it is auto-discovered at
`~/.dingo/arbiter/bin/python`, `<dingo-checkout>/.arbiter-venv/bin/python`,
or the `DINGO_SYNTAX_PACK2_PYTHON` override. A missing tool only degrades
syntax verdicts back to single-parser mode. With arbitration enabled,
first-pass syntax errors are re-judged: an agreeing arbiter confirms the
failure, a disagreeing one downgrades the record to
`syntax_cross_version_review`, and a real-compiler "clean" verdict suppresses
the finding entirely. Dingo runs on a fixed server where
`requirements/repository.txt` installs the complete grammar set at once
(tslp >= 1.13); the upstream per-language fallback packages
(`tree-sitter-c` etc., designed for mixed distribution environments) are
deliberately disabled — a grammar unavailable in the main pack is reported
as a `parser_unavailable` coverage code, with no local fallback.

Inputs use the repository-specific `dataset.source = "repository_local"` or `"repository_s3"` (with
`dataset.s3_config`) and `dataset.format = "repository_code_jsonl"`.
The repository S3 source retains the existing S3 UTF-8 decoding behavior; undecodable bytes
still raise a read error. The converter's
duplicate index is in memory and scoped to one input stream, so run one input
stream per task for global cross-record results. The original `code_validator`
repository has no license file in the reviewed checkout; redistribution of the
vendored source needs license clearance before publishing.

## Sensitive-data coverage

High-confidence rule matches are reported directly. These include Chinese identity cards
(region/date/checksum), context-bound US SSN/EIN and credit cards, IMEI (Luhn), IBAN (mod-97),
Australian TFN/ABN, Italian tax IDs, ABA routing numbers, private-key markers, provider
API/cloud-token signatures, JWT/Bearer authorization, password hashes, literal passwords,
complete PEM private-key blocks, OpenVPN static-key blocks, credential-bearing database/HTTP
URLs, and unquoted credential assignments whose value is a key-shaped literal (mixed character
classes or 16+ hex characters).

Email, phone, person name, copyright/author attributions, routable public IP addresses, MAC
address, bank account, CVV, cookie, quoted password/API-key assignments, URL query credential
parameters, connection-string password segments, identifier-shaped unquoted credentials,
standalone private-key markers, and internal endpoint candidates depend on source-code
context. They are passed to `LLMRepositorySensitiveReview` with only the candidate type, line
number, validator name, and a scrubbed line hint. The original source and matched sensitive
value are not included in that LLM request. Prompt size stays bounded by sending at most six
candidates per kind (40 overall, credentials first) together with the total candidate count.
Scanning stops after 500 candidates per record and reported evidence lists at most 20 matched
values, each with an explicit overflow marker, so huge generated files stay bounded.

Deterministic exclusions are applied before review where they can be established safely:
placeholder values, example domains, role-based mailboxes (`info@`, `support@`, `noreply@`),
asset paths and dummy addresses that merely look like email, organization/team/company names
inside attributions (including `Pte. Ltd.` / `, LLC` suffixes, `University of X, City` forms,
commercial/product nouns such as `Forklift Rentals`, and collective nouns such as
`… Software Development team` / `… Retrieval group` that follow the candidate span),
sentence-initial function words that merely look like a first name (`When Microsoft …`),
attribution wording outside header comments unless the line reads as prose (a documentation
or markup sentence carrying `created by` / `written by` wording or a profession/biography
predicate such as `is a security researcher at …`), environment-variable and identifier
references, type names
and string concatenations instead of credential literals, version-shaped quads (assembly
attributes, RCS `$Id:` keywords), documentation/reserved ranges, well-known public resolvers,
import and package lines, code package names that merely look like internal domains, landline
numbers without phone context, session identifiers that are not literal cookie values,
published payment test fixtures, and blockchain or smart-contract addresses (public ledger
identifiers).

## LocalExecutor entry point

The pipeline runs through Dingo's standard `LocalExecutor`. Configure the
`repository_code_jsonl` format and the chosen pipeline evaluator (V3 for the
main-QC policy); both scanner switches default to true in V1 and V3.

Use `--start-index` and `--end-index` for bounded smoke tests. Evaluator field mapping
is intentionally empty so all repository metadata remains available to tokenization,
duplicate grouping, and result traceability. Input uses the `repository_code_jsonl` converter
with Dingo's existing `local` / `s3` data sources: record-level findings for
malformed JSON and non-object JSON, plus streaming cross-record duplicate
annotation. Invalid UTF-8 remains a source read error. S3 prefixes
read `.jsonl` objects; the existing S3 source does not decompress `.jsonl.gz`.
The local source retains its existing file reading behavior, including UTF-8
decoding before conversion and support for explicit gzip files.
The derived field
findings travel to the evaluator as the extra field `repository_duplicate_findings`;
because Dingo only auto-strips derived fields for ms-swift outputs, flagged records also
keep that field in saved result raw_data as duplicate provenance. Dingo writes
`summary.json` and per-label JSONL results. Duplicate labels and
their counts are in the standard summary; per-record duplicate findings carry
first-seen references, similarity, and disposition in the standard result files.
No separate duplicate-group report is generated. Note that pure review-level
records are only persisted to result files when `result_save.good=true`; the summary
`type_count` always counts every record. This pipeline
targets fixed-server LocalExecutor runs; keep one input stream per task so
cross-record checks stay global.

The standard summary also aggregates evaluator `statistics`: `failed_records`,
`review_records`, and `coverage_gap_records` (overlap is possible). Use these
alongside per-record dispositions: label counts include candidates, overturned
findings and coverage labels, so they are not confirmed failure counts.
See [the capability comparison](repository_code_quality_comparison.md) for the
remaining execution and policy differences from code_validator.
