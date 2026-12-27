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

Each rate has a 95% Wilson score interval next to it, as `[low, high]`: `false_pass_rate_ci95` belongs to `false_pass_rate`, and so on. It shows which underlying rates fit the panel. 0 false passes in 5 human failures gives 0% to 43.4%, and 0 in 100 gives 0% to 3.7%, so the first panel is too small to call the judge safe. Without a rate, the interval is null too.

The interval treats every row of a criterion as an independent case. If rows are related, such as several questions about one invoice or errors from one outage, the real uncertainty is larger. It does not cover wrong human labels or a panel that differs from your real data.

Review coverage alongside the rates. The command grades the supplied panel and makes no model calls.

## Comparing two judges

After a change to the prompt or the model, `--baseline` shows whether the new judge is better on the same cases:

```shell
dingo calibrate-judge --input new.jsonl --baseline old.jsonl
```

`--input` is the new judge and `--baseline` the old one. The usual report on the new judge gets one more key, `comparison`. For 40 invoices, of which the old judge got 31 right and the new one 38, `comparison.criteria` holds:

```json
"amount_grounded": {
  "planned": 40,
  "scored_by_both": 40,
  "scored_by_old_only": 0,
  "scored_by_new_only": 0,
  "scored_by_neither": 0,
  "old_agreed": 31,
  "new_agreed": 38,
  "fixed": 8,
  "fixed_false_passes": 6,
  "fixed_false_fails": 2,
  "broken": 1,
  "added_false_passes": 1,
  "added_false_fails": 0,
  "p_value": 0.0390625,
  "result": "new judge agrees more often on the cases both scored"
}
```

`fixed` counts cases that only the new judge got right, and `broken` cases that only the old one got right. `comparison.changes` lists them with their case IDs.

`p_value` is the two-sided exact McNemar test: how often a split at least as uneven as 8 to 1 would come up if each changed case were as likely to be fixed as broken. `result` names a direction only if it is below 0.05. With 6 fixed and 1 broken it is 0.125, so the result is `no difference shown`. That does not mean that the judges are equally good: with fewer than 6 changed cases no difference can be shown at all.

- `result` is about the total. Compare `fixed_false_passes` with `added_false_passes`: a judge can agree more often and still let more bad answers through.
- Only cases with a pass or fail from both judges are tested. The others are counted in `scored_by_old_only`, `scored_by_new_only` and `scored_by_neither`. Look at these first: a judge that abstains on the cases it would get wrong can look better on the rest.
- Both files need the same cases, criteria and human labels, in any order. Otherwise the command names the first difference and exits with code 1. A completed comparison exits with 0, whatever the result.
- Related rows make the p value too small, as they do for the intervals. Each criterion is a test of its own: the more criteria you compare, the more likely one falls below 0.05 by chance.
- `--human-field` and `--case-id-field` apply to both files. Both runs need the same metrics on the same fields, because these are the criteria.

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

The criterion is the metric name. If the file has the same metric under more than one field key of `eval_details`, the key is added, as in `RuleColonEnd[title]`. If two of these names would be equal, for example because a custom metric is itself called `RuleColonEnd[title]`, both are written as a JSON pair of metric and field key: `["RuleColonEnd", "title"]` and `["RuleColonEnd[title]", "answer"]`. The names do not depend on the order of the rows. The same metric twice under one field key (for example two judge models) is rejected, because the saved results do not tell the two apart. Save one file per judge and [compare them](#comparing-two-judges).

The first matching row decides the judge label:

| Saved result | Judge label |
|---|---|
| A label that this metric used for its own failure in earlier versions (listed below) | `error` |
| `applicable: false`, `not_applicable_kind: execution_error` | `error` |
| `applicable: false`, no kind, a `REVIEW_EXECUTION_ERROR.` label | `error` |
| `applicable: false`, any other case (`declined`, `structural`, no kind) | `abstain` |
| `status: true` | `fail` |
| `status: false` with a `REVIEW_EXECUTION_ERROR.` label | `error` |
| `status: false`, `verdict: warning` (left for human review) | `abstain` |
| `status: false` | `pass` |
| Metric absent from this record, present in another | `missing` |

The first row is for files saved before these metrics marked their own failure as `execution_error`:

| Metric | Earlier label |
|---|---|
| `LLMRAGAnswerRelevancy` | `QUALITY_BAD.ANSWER_RELEVANCY_ERROR` |
| `LLMRAGContextPrecision` | `QUALITY_BAD.REQUEST_FAILED` |
| `LLMFactCheckPublic` | `QUALITY_BAD_FACTUALITY.FACTUALITY_CHECK_ERROR` |
| `LLMTaskDifficulty` | `QUALITY_BAD.TASK_DIFFICULTY_ERROR` |
| `LLMInstructionClarity` | `QUALITY_BAD.INSTRUCTION_CLARITY_ERROR` |
| `RuleHallucinationHHEM` | `QUALITY_BAD_HALLUCINATION.MINICHECK_ERROR` |
| `AgentFactCheck` | `QUALITY_BAD_AGENT_ERROR`, `QUALITY_BAD_DEPENDENCY_MISSING`, `QUALITY_BAD_LANGCHAIN_NOT_INSTALLED` |
| `AgentHallucination` | `QUALITY_BAD_AGENT_ERROR`, `QUALITY_BAD_DELEGATION_ERROR` |
| `ArticleFactChecker` | `QUALITY_BAD_AGENT_ERROR`, `QUALITY_BAD_AGENT_OVERALL_TIMEOUT` |

A judge reply that Dingo cannot parse is saved with `status: false` and `applicable: false`. It counts as an error, not as a pass. An evaluator that found an issue while one of its stages failed can save `status: true` with `applicable: false`; that is also an error. Abstentions and errors lower `coverage_rate` and stay out of the agreement figures.

Limits:

- A metric that is absent from every record cannot be reported as missing. Records cut off by `result_save.limit` are not counted either.
- `result_save.field_list` must keep the label, the case ID and the results (`dingo_result`, or `raw_data` and `eval_details`).
- Results saved before Dingo had the `applicable` field are rejected, because a failed judge call cannot be told from a pass in them.
- With `raw: true`, Dingo renames an input field called `dingo_id` or `dingo_result` (to `dingo_id_old_v1`, for example). Use another field for the case ID.
- Some failures are still saved as a judgement. `ArticleFactChecker` saves a claim whose check failed as unverifiable, which counts as `fail`. So does `QUALITY_BAD.API_LOSS` from `LLMPerspective`. `AgentFactCheck` saves a reply without a recognizable answer as good, which counts as `pass`. So do `Artimuse_Fail.Exception` and the `GlobalError` labels of the image rules.
- Some earlier failures share their label with a judgement and still count as one. `AgentHallucination` saved a failed claim extraction as `QUALITY_GOOD` (`pass`), and a failed web search as `QUALITY_BAD_NO_WEB_CONTEXT` (`fail`), like a search that found nothing. `LLMFactCheckPublic` scored a check that returned verdicts for only some claims, and saved one without any verdict as `QUALITY_BAD_FACTUALITY.FACTUALITY_CHECK_FAILED` (`fail`). `LLMInstructionClarity` (`fail`) and `LLMTaskDifficulty` (`pass`) read a reply without a score as 0. Failures that your own `BaseAgent` subclasses saved earlier count as `fail`.
- Metrics that only classify or tag a record never set `status`, so they count as `pass`; do not calibrate them.
- The per-label files written without `merge` leave out part of the results. The Spark executor writes no result files, and the retrieval executor writes a different report. None of these are supported.
