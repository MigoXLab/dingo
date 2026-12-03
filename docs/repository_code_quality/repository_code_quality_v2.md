# Repository Code Quality Pipeline V2

`LLMRepositoryCodeQualityPipelineV2` keeps the V1 contract (same required fields, same
schema/content/truncation hard gates, same advertisement, sensitive, prohibition, politics,
repetition, and duplicate checks documented in
[repository_code_quality.md](repository_code_quality.md)) and adds the checks below.

Versions are frozen snapshots, following `LLMTextQualityV7` / `LLMTextQualityV8`: V1 does not
inherit anything from V2, so existing runs keep their behaviour. Select a version by
evaluator name.

## What V2 adds

| Requested check | Public label | How the verdict is reached |
|---|---|---|
| Zero-width, private-use, or unassigned code points | `Effectiveness.Contextual_Character_Anomaly` | Hard gate with a script/context exemption whitelist (BOM, soft hyphen in justified text, emoji ZWJ, icon-font paths, ABAP comment columns). A format character in a document-boundary or comment context is neither exempt nor hard: it becomes a model candidate and is reported under the same label only if the model confirms |
| Non-code artifact | `Effectiveness.Archive_Artifact` | Deterministic: archive suffix, RCS/CVS `,v` path, or RCS archive header signature |
| Declared language disagrees with content | `Effectiveness.Language_Content_Mismatch` | Deterministic when two independent specific signatures agree on another language. An unconfirmed audit verdict becomes a model candidate, and the label is reported only if the model confirms |
| TODO stub | `Effectiveness.Todo_Empty_Implementation` | Deterministic for TODO-commented empty bodies and placeholder returns, with a test-path exemption. When the file declares an abstract, interface, extension-point, one-way-converter, or optional-callback contract, the stub becomes a model candidate instead |
| NotImplemented placeholder | `Effectiveness.NotImplemented_Placeholder` | Deterministic for unconditional `raise NotImplementedError` / `throw new NotImplementedException`, with the same contract exemption |
| License declaration | `Security.License_Header` | Candidate + model confirmation: the 18-family signature scan of the file head, LICENSE/COPYING documents, and licence wording with no family signature all emit candidates; only a confirmed candidate reports the cleaning span |
| Reverse shell | `Security.Reverse_Shell` | Candidate + model confirmation: the ported YARA condition emits bounded excerpts, the model confirms operational payloads |
| Malware signature hit | `Security.ClamAV_Detection` | Optional `clamdscan`/`clamscan` scan (`DINGO_CLAMAV_COMMAND`, `DINGO_CLAMAV_TIMEOUT`, `CLAMAV_DATABASE`); skipped silently when no engine is installed |

Copyright-only notices, confidential or restrictive clauses, and unrelated literal uses of
the word "license" (for example a `LicenseManager` class or licence-plate code) stay silent:
they declare no rights and are not cleaning targets.

## There is no report-only tier

Every V2 verdict is binary: a check either reports its ordinary problem label or reports
nothing.

- **Rule-decided.** The deterministic evidence is sufficient on its own — archive suffix,
  truncation, length, unassigned code points, a confirmed language signature conflict, a TODO
  stub with no contract context. No model call is made and the label is emitted.
- **Rule-bounded, model-decided.** The rule can locate a suspicious region but cannot judge
  it, so it emits a bounded candidate and a model stage decides. Confirmation emits the same
  public label as the rule-decided path; rejection emits nothing at all.
- **Silent.** Known false-positive shapes never produce a candidate: whitelist-exempt format
  characters, dialect and container language collisions, test-path stubs, copyright-only
  notices, restrictive clauses, and unrelated `license` literals.

Earlier V2 revisions carried a `_Review` / `_Suspected` suffix for the middle group. That
read like a problem category instead of a confidence level, and it made ambiguous records
count as bad without anyone having decided anything. Those four labels are removed.
`REVIEW_EXECUTION_ERROR.<stage>` is the only remaining non-problem label, and it marks a
stage that could not run.

## Candidate-then-confirm stages

Five checks combine a deterministic candidate stage with model adjudication, mirroring the
handover flow (`YARA_RULE_MATCH` -> `GPT_MALWARE_CONTEXT_CONFIRMED`). A stage runs only for
records that produced a candidate.

| Stage | Candidate source | Confirms | Typical rejections |
|---|---|---|---|
| `format_character` | Cf characters outside the whitelist but inside a document-boundary or comment context (`contextual_format_character_candidates`, max 8 per record, invisible characters rendered as `<U+XXXX>`) | `Effectiveness.Contextual_Character_Anomaly` | legitimate script typography, deliberate soft hyphens and word breaks, emoji ZWJ sequences, icon-font ligatures, Unicode test and normalization fixtures |
| `language` | audit verdict `suspected_mismatch` (`language_consistency_candidates`: signature rule ids, file paths, head plus mid-file excerpt) | `Effectiveness.Language_Content_Mismatch` | dialects and supersets (TS/TSX, C/C++, SQL dialects), container and document formats, polyglot build files, signature collisions, too little syntax to judge |
| `placeholder` | stub bodies whose file declares a contract (`placeholder_implementation_candidates`: stub, declaration window, file head) | `Effectiveness.NotImplemented_Placeholder` or `Effectiveness.Todo_Empty_Implementation`, chosen by the rule's `reason_code` | abstract, interface, protocol, template-method and extension-point stubs, optional callbacks, deliberately one-way converters, documented unsupported operations |
| `license` | 18-family signature over the first 100 lines, LICENSE/COPYING documents, and licence wording with no family signature (`reference_only=true`) | `Security.License_Header`, with the cleaning span | licence metadata inside data records, prose about another work's licence, bare pointers and tags, copyright-only and restrictive clauses, unrelated `license` literals |
| `reverse_shell` | ported `Suspicious_Reverseshell_Code` condition (`/dev/tcp/` with `/bin/sh`, `nc -e`, or `.connect((` with `os.dup2(` and `subprocess.call(`), max 6 candidates with six-line excerpts | `Security.Reverse_Shell` | detection rules, signature blocklists, tests, inert prose, reachability probes such as `echo >/dev/tcp/$host/80` |

Confirmed findings append the triggering rule evidence as `Rule evidence: ...` for
traceability. `placeholder` is the only stage whose label is chosen by the rule: the model
returns a boolean and the pipeline maps the candidate's `reason_code` through
`PLACEHOLDER_LABELS`, so the taxonomy never depends on a model echoing a label name.

Sending references to the licence stage is a deliberate recall gain: a phrase such as
`// This file is released under the MIT license.` grants rights even though no family regex
matches it, while `see the LICENSE file` does not. The model separates the two.

A `reference_only` candidate reuses the same licence-comment-block span expansion as a
family match, so the region the model adjudicates and the region cleaning would strip are
identical and never bleed into adjacent code lines. On the sample above,
`// This file is released under the MIT license.` yields span `1-1` and the gettext header
`# This file is distributed under the same license as the X package.` yields `1-2`.

### Failure behaviour

A failed stage (timeout or unparseable output) marks the record
`REVIEW_EXECUTION_ERROR.<stage>` and excludes it from scoring (`applicable=false`). What else
happens depends on how strong the rule evidence was:

- `license` with a family signature, and `reverse_shell`: the pipeline fails open and keeps
  the deterministic verdict, so an LLM outage never hides a hit.
- `license` with `reference_only=true`, plus `format_character`, `language`, and
  `placeholder`: no label is emitted. The rule evidence was too weak to act on alone, and
  inventing a confirmed label would turn an outage into false positives.

### Stage trigger rate

Measured on a 1,000-record sample of `exact_merge_9_dataset_2_v002` (rates are candidate
rates, i.e. the share of records that pay for one extra call):

| Stage | Records | Share |
|---|---|---|
| `license` (family or LICENSE/COPYING document) | 97 | 9.7% |
| `license` (`reference_only`, new) | 18 | 1.8% |
| `language` (new) | 48 | 4.8% |
| `format_character` (new) | 8 | 0.8% |
| `placeholder` (new) | 1 | 0.1% |
| `reverse_shell` | 0 | 0% (0.02% on a 10,000-record sample) |

The three new stages plus reference-only licences add roughly 75 extra calls per 1,000
records, about 7.5% on top of the existing per-record stage count.

On the earlier 10,000-record sample, model adjudication removed all six rule-only licence
false positives (90 candidates -> 84 confirmed, 6 rejected) without dropping a genuine header.

## Optional dependencies

- `regex` (in `requirements/optional.txt`) makes unassigned-code-point detection exact; with
  the standard library `unicodedata` alone, code points assigned after the runtime's Unicode
  version are reported only when they are unassigned there too.
- ClamAV is an external command and is never required: without `clamdscan`/`clamscan` on
  `PATH` (or `DINGO_CLAMAV_COMMAND`), the scan is skipped and no label is produced.

## Running V2

```bash
export OPENAI_API_KEY="..."
export OPENAI_BASE_URL="https://example.com/v1"
export OPENAI_MODEL="model-name"

PYTHONPATH=. python examples/repository_code_quality/evaluate_repository_executor.py \
  --input /path/to/repository.jsonl \
  --output outputs/repository-code-quality-v2 \
  --evaluator LLMRepositoryCodeQualityPipelineV2 \
  --workers 6 --batch-size 100
```

Omit `--evaluator` to run V1. Input format, field mapping, cross-record duplicate annotation,
and result layout are identical to V1; see
[repository_code_quality.md](repository_code_quality.md#localexecutor-entry-point).
