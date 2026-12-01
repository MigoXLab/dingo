# Repository Code Quality Pipeline V2

`LLMRepositoryCodeQualityPipelineV2` keeps the V1 contract (same required fields, same
schema/content/truncation hard gates, same advertisement, sensitive, prohibition, politics,
repetition, and duplicate checks documented in
[repository_code_quality.md](repository_code_quality.md)) and adds the checks below.

Versions are frozen snapshots, following `LLMTextQualityV7` / `LLMTextQualityV8`: V1 does not
inherit anything from V2, so existing runs keep their behaviour. Select a version by
evaluator name.

## What V2 adds

| Requested check | Public label | Implementation |
|---|---|---|
| Zero-width, private-use, or unassigned code points | `Effectiveness.Contextual_Character_Anomaly` | Hard gate with a script/context exemption whitelist (BOM, soft hyphen in justified text, emoji ZWJ, icon-font paths, ABAP comment columns) |
| Ambiguous format characters | `Effectiveness.Contextual_Format_Character_Suspected` | Suspected (report-only): format characters in document-boundary or comment context |
| Non-code artifact | `Effectiveness.Archive_Artifact` | Archive suffix, RCS/CVS `,v` path, or RCS archive header signature |
| Declared language disagrees with content | `Effectiveness.Language_Content_Mismatch` | Content-signature audit (confirmed mismatch); suspected cases go to `Effectiveness.Language_Mismatch_Suspected` |
| TODO stub | `Effectiveness.Todo_Empty_Implementation` | TODO-commented empty body, with a test-path exemption |
| NotImplemented placeholder | `Effectiveness.NotImplemented_Placeholder` | Unconditional `raise NotImplementedError` / `throw new NotImplementedException` body |
| Abstract or extension contract | `Effectiveness.Placeholder_Implementation_Suspected` | Suspected (report-only): placeholder bodies that a subclass is expected to override |
| License declaration block | `Security.License_Header` | 18-family signature scan of the file head plus LICENSE/COPYING documents emits candidates; `LLMRepositoryLicenseReview` confirms before the cleaning span is reported |
| License wording without a granting clause | `Security.License_Reference_Suspected` | Pointer, tag, and URL shapes, plus candidates the model rejects as payload rather than a strippable header |
| Reverse shell | `Security.Reverse_Shell` | Ported YARA condition emits bounded candidates; `LLMRepositoryReverseShellReview` confirms operational payloads |
| Malware signature hit | `Security.ClamAV_Detection` | Optional `clamdscan`/`clamscan` scan (`DINGO_CLAMAV_COMMAND`, `DINGO_CLAMAV_TIMEOUT`, `CLAMAV_DATABASE`); skipped silently when no engine is installed |

Copyright-only notices, confidential or restrictive clauses, and unrelated literal uses of
the word "license" (for example a `LicenseManager` class or licence-plate code) stay silent:
they declare no rights and are not cleaning targets.

## Label confidence tiers

Every label carries a confidence tier, encoded in the label name rather than in a separate
field:

| Tier | Label shape | Meaning | Downstream use |
|---|---|---|---|
| Confirmed | no suffix, e.g. `Security.License_Header`, `Effectiveness.Contextual_Character_Anomaly` | A rule matched and, where a model stage exists, the model confirmed it | Cleaning target; line spans are meant to be stripped |
| Suspected | `_Suspected` suffix | Evidence is ambiguous by design (dialect overlap, abstract contracts, document-boundary format characters, licence wording without a granting clause) | Report-only for human triage; never auto-cleaned |
| Stage failure | `REVIEW_EXECUTION_ERROR.<stage>` | A model stage timed out or returned unparseable output | The record keeps the deterministic verdict and is excluded from scoring (`applicable=false`) |

The `_Suspected` suffix replaces the earlier `_Review` suffix: "review" read like a problem
category instead of a confidence level. Internal helper names (`*_review_findings`) keep the
old wording and are not part of the public label contract.

## How the two licence labels are produced

A record can carry at most one of them; the two paths are mutually exclusive.

- `Security.License_Header` — `rules_license.license_candidates()` scans the first 100 lines
  for 18 licence families (and treats a file named `LICENSE`/`COPYING` as a whole-file licence
  document), emits one candidate with the block line span and a bounded excerpt, and
  `LLMRepositoryLicenseReview` confirms it as boilerplate belonging to this file. The label is
  the cleaning target. If the licence stage fails, the pipeline fails open and reports the
  deterministic candidate under the same label plus `REVIEW_EXECUTION_ERROR.license`.
- `Security.License_Reference_Suspected` — two origins share the label:
  1. rule side, `rules_license.license_review_findings()`: the head region matches a reference
     pattern (`see the LICENSE file`, `license:`/`@license` tags, a `## License` heading, a
     `creativecommons.org/licenses/` URL, "licensed under ... license") **and no family
     signature matched**, so there is an indication of licensing but no granting clause;
  2. model side, `LLMRepositoryLicenseReview.process_response()`: a family signature did match,
     but the model judged the quoted region to be payload (dataset metadata, CVRF/CVE legal
     notes, documentation prose, test fixtures) rather than a strippable header.

  Origin 1 requires `not _matched_families(region)`, while candidates (and therefore origin 2)
  require a family match or a licence document, so the two never fire on the same record.
  Both are report-only and carry no line span.

## Candidate-then-confirm stages

Two checks combine a deterministic candidate stage with model adjudication, mirroring the
handover flow (`YARA_RULE_MATCH` -> `GPT_MALWARE_CONTEXT_CONFIRMED`):

- `Security.Reverse_Shell`: the ported `Suspicious_Reverseshell_Code` condition (`/dev/tcp/`
  with `/bin/sh`, `nc -e`, or `.connect((` with `os.dup2(` and `subprocess.call(`) emits at
  most six candidates per record, each with a six-line excerpt around the match. The model
  confirms operational payloads only, so detection rules, signature blocklists, tests, inert
  prose, and reachability probes such as `echo >/dev/tcp/$host/80` are dropped. A runnable
  payload still counts when it is embedded in documentation.
- `Security.License_Header`: family signatures over the first 100 lines emit one candidate
  with the license-block line span (block comments, `--[[ ]]`, `=begin/=end`, and `%` comment
  styles included) plus a bounded excerpt; a file named `LICENSE`/`COPYING` is treated as a
  whole-file license document. The model confirms licensing boilerplate and rejects license
  wording carried by data content — JSON/XML/YAML metadata fields, HTML page titles,
  CVRF/CVE legal notes, and corpus prose — which is reported as
  `Security.License_Reference_Suspected` instead of a cleaning span.

Rejected candidates are not reported. When a confirmation stage fails (timeout or invalid
model output), the record keeps the deterministic verdict and is additionally marked
`REVIEW_EXECUTION_ERROR.license` or `REVIEW_EXECUTION_ERROR.reverse_shell`, so an LLM outage
never hides a hit. Confirmed findings append the triggering signature evidence as
`Rule evidence: ...` for traceability. Both stages only run for records with candidates,
which was 7.4% (license) and 0.02% (reverse shell) of a 10,000-record sample.

On that sample, model adjudication removed all six rule-only license false positives
(90 candidates -> 84 confirmed, 6 downgraded to review) without dropping a genuine header.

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
