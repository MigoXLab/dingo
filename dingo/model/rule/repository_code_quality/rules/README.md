# Repository code quality rules

These modules and `config/malware_rules.yar` are included in Dingo. They were
adapted from a historical `code_validator` rule snapshot; Dingo never imports
or invokes that separate checkout at runtime. Import paths (relative
imports), the default YARA rule location (`rules/config/`), and the removal
of the Spark distribution branch in `yara_rules_path` are Dingo-side
adaptations; the detection logic, issue codes, and failure/review/coverage
registry stay identical to the source checkout. Additionally, the per-language
grammar fallback is deleted for the fixed-server deployment model:
`get_individual_tree_sitter_parser`, the `TREE_SITTER_GRAMMAR_MODULES`
mapping, and the fallback calls in `get_tree_sitter_parser`'s except branch
are removed — an unavailable grammar is reported as `parser_unavailable`
with no local fallback, since `requirements/repository.txt` installs the
complete grammar set (tslp >= 1.13). Re-apply these deletions when
re-syncing from upstream.

Historical source baseline: code_validator working tree of 2026-11-24 (based on
`af6c102`, includes the uncommitted pipeline-support updates: `_count_tool_call`
tool-call accounting, gitleaks/ClamAV optional scanners wired in the CLI main
only — default disabled, not used by the Dingo record path and their modules
are not vendored, `malware_signature_hit` demoted to candidate evidence on
`malware_candidate`, the new `pii_masking_audit` masking-reconciliation code,
`hardcoded_secret`/`personal_identifier_pii` kinds, and the deterministic
syntax whitelist). Earlier baseline highlights remain: `0c54f0e` language
mapping 207 entries + jsonc-tolerance and truncation-order fixes; `c37b723`
evidence-strength arbitration; `9a2190f` YARA installer whitelist and guards.
Dependencies are declared in `requirements/repository.txt` (tslp >= 1.13 for
the full grammar set).

Rule changes should be made and tested in Dingo. The source project is not a
runtime dependency or a required checkout for development.

2026-11-26: `clamav_scan.py` and `gitleaks_scan.py` are also included from the
same source checkout, with Dingo temporary-file prefixes. The Dingo record
adapter now invokes them when configured, and the repository LLM pipeline
adjudicates their candidates using Dingo's client and `EvalDetail` output.

The reviewed source checkout had no license file. Confirm redistribution
rights before publishing a Dingo release containing these files.
