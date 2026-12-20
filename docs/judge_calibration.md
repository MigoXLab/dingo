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
