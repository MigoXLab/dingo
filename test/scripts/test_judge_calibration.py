import json

import pytest

from dingo.io.output.judge_calibration import summarize_judge_calibration
from dingo.run.cli import main


def test_calibration_cli_reports_directional_errors_and_coverage(tmp_path, monkeypatch, capsys):
    panel = tmp_path / "panel.jsonl"
    rows = [("fail", "pass"), ("fail", "fail"), ("pass", "fail"), ("pass", "pass"), ("fail", "abstain"), ("pass", "error"), ("fail", None)]
    items = [
        {"case_id": str(index), "criterion": "amount_grounded", "human": human, "judge": judge}
        for index, (human, judge) in enumerate(rows)
    ]
    items.append({"case_id": "0", "criterion": "source_grounded", "human": "pass"})
    panel.write_text("\n".join(map(json.dumps, items)), encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["dingo", "calibrate-judge", "--input", str(panel)])
    main()

    report = json.loads(capsys.readouterr().out)
    result = report["criteria"]["amount_grounded"]
    assert (result["planned"], result["scored"], result["agreement_rate"]) == (7, 4, 0.5)
    assert result["coverage_rate"] == 4 / 7
    assert (result["false_passes"], result["scored_human_fail"], result["false_pass_rate"]) == (1, 2, 0.5)
    assert (result["false_fails"], result["scored_human_pass"], result["false_fail_rate"]) == (1, 2, 0.5)
    assert (result["abstained"], result["errors"], result["missing"]) == (1, 1, 1)
    assert report["criteria"]["source_grounded"]["agreement_rate"] is None
    assert report["criteria"]["source_grounded"]["coverage_rate"] == 0.0
    assert [row["case_id"] for row in report["disagreements"]] == ["0", "2"]


def test_calibration_rejects_duplicate_case_for_the_same_criterion():
    row = '{"case_id":"invoice-01","criterion":"amount_grounded","human":"pass"}'
    with pytest.raises(ValueError, match="Line 2: duplicate"):
        summarize_judge_calibration([row, row])


def test_calibration_rejects_duplicate_that_differs_only_by_whitespace():
    rows = [
        '{"case_id":"invoice-01","criterion":"amount_grounded","human":"pass"}',
        '{"case_id":"invoice-01 ","criterion":" amount_grounded","human":"fail"}',
    ]
    with pytest.raises(ValueError, match="Line 2: duplicate"):
        summarize_judge_calibration(rows)


def test_calibration_strips_criterion_and_case_id_before_grouping():
    rows = [
        '{"case_id":"invoice-01","criterion":"amount_grounded","human":"fail","judge":"pass"}',
        '{"case_id":" invoice-02 ","criterion":"amount_grounded ","human":"pass","judge":"pass"}',
    ]
    report = summarize_judge_calibration(rows)
    assert list(report["criteria"]) == ["amount_grounded"]
    assert report["criteria"]["amount_grounded"]["planned"] == 2
    assert report["disagreements"] == [
        {"case_id": "invoice-01", "criterion": "amount_grounded", "human": "fail", "judge": "pass"}
    ]
