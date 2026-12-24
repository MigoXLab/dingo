# Judge calibration from saved decisions

Use a frozen human-labeled panel to measure where a judge disagrees with reviewers. Prepare one JSONL row for every planned case and criterion. Keep the reference labels out of the prompts used to obtain judge decisions.

```jsonl
{"case_id":"invoice-03","criterion":"amount_grounded","human":"fail","judge":"pass"}
{"case_id":"invoice-04","criterion":"amount_grounded","human":"pass","judge":"abstain"}
{"case_id":"invoice-05","criterion":"amount_grounded","human":"fail","judge":null}
```

The human decision is `pass` or `fail`. A judge decision can also be `abstain`, `error`, or `missing`. Null or absent judge decisions count as missing. The same case can appear once per criterion. Leading and trailing whitespace in `case_id` and `criterion` is ignored.

```shell
dingo calibrate-judge --input panel.jsonl > calibration.json
```

The JSON report includes planned counts, completed pass/fail scores, abstentions, errors, and missing decisions by criterion. `coverage_rate` is `scored / planned`. Agreement uses completed pass/fail scores. False-pass rate uses scored human failures, and false-fail rate uses scored human passes. A rate with a zero denominator is null. Disagreement rows include case IDs to help reviewers find the original records.

Review coverage alongside the rates. The command grades the supplied panel and makes no model calls.

## Reading Dingo's own results

`--human-field` reads the `all_results.jsonl` that `dingo eval` writes, so no panel has to be prepared. Dingo writes that file only with `result_save.merge: true` (and the default `bad: true`). Both `raw: true` and `raw: false` files work.

Keep the human label and a case ID as fields of the evaluated input, and map only the fields the evaluator needs, so the judge does not see the label:

```jsonl
{"case_id":"invoice-03","human":"fail","content":"Invoice total: 0 USD"}
```

```json
"executor": {"result_save": {"merge": true}},
"evaluator": [{"fields": {"content": "content"}, "evals": [{"name": "LLMTextRepeat", "config": {}}]}]
```

```shell
dingo calibrate-judge --input path/to/run/all_results.jsonl --human-field human --case-id-field case_id > calibration.json
```

`--case-id-field` defaults to `case_id`. The human label must be `pass` or `fail` in every record. A case ID can be a string or an integer. Every metric in the file is compared with the same label, so read only the criteria that the label is about.

The criterion is the metric name. If the file has the same metric under more than one field key of `eval_details`, the key is added, as in `RuleColonEnd[title]`. If two of these names would be equal, for example because a custom metric is itself called `RuleColonEnd[title]`, both are written as a JSON pair of metric and field key: `["RuleColonEnd", "title"]` and `["RuleColonEnd[title]", "answer"]`. The names do not depend on the order of the rows. The same metric twice under one field key (for example two judge models) is rejected, because the saved results do not tell the two apart.

The first matching row decides the judge label:

| Saved result | Judge label |
|---|---|
| `LLMRAGAnswerRelevancy` with the label `QUALITY_BAD.ANSWER_RELEVANCY_ERROR`, or `LLMRAGContextPrecision` with `QUALITY_BAD.REQUEST_FAILED` | `error` |
| `applicable: false`, `not_applicable_kind: execution_error` | `error` |
| `applicable: false`, no kind, a `REVIEW_EXECUTION_ERROR.` label | `error` |
| `applicable: false`, any other case (`declined`, `structural`, no kind) | `abstain` |
| `status: true` | `fail` |
| `status: false` with a `REVIEW_EXECUTION_ERROR.` label | `error` |
| `status: false`, `verdict: warning` (left for human review) | `abstain` |
| `status: false` | `pass` |
| Metric absent from this record, present in another | `missing` |

The first row is for files saved before these two metrics marked a failed call as `execution_error`. A judge reply that Dingo cannot parse is saved with `status: false` and `applicable: false`. It counts as an error, not as a pass. An evaluator that found an issue while one of its stages failed can save `status: true` with `applicable: false`; that is also an error. Abstentions and errors lower `coverage_rate` and stay out of the agreement figures.

Limits:

- A metric that is absent from every record cannot be reported as missing. Records cut off by `result_save.limit` are not counted either.
- `result_save.field_list` must keep the label, the case ID and the results (`dingo_result`, or `raw_data` and `eval_details`).
- Results saved before Dingo had the `applicable` field are rejected, because a failed judge call cannot be told from a pass in them.
- With `raw: true`, Dingo renames an input field called `dingo_id` or `dingo_result` (to `dingo_id_old_v1`, for example). Use another field for the case ID.
- Some evaluators still save their own failure as an issue (`status: true` with `applicable: true`), at least `LLMFactCheckPublic`, `LLMTaskDifficulty`, `LLMInstructionClarity`, `RuleHallucinationHHEM` and the agent evaluators in `dingo/model/llm/agent`. Those count as `fail`. Metrics that only classify or tag a record never set `status`, so they count as `pass`; do not calibrate them.
- The per-label files written without `merge` leave out part of the results. The Spark executor writes no result files, and the retrieval executor writes a different report. None of these are supported.
