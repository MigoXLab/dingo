from datetime import date, datetime, time, timedelta

import pytest
from openpyxl import Workbook

from dingo.config import DatasetArgs, DatasetExcelArgs, InputArgs
from dingo.data.dataset.local import LocalDataset
from dingo.data.datasource.local import LocalDataSource


@pytest.mark.parametrize("has_header", [True, False], ids=["header", "no-header"])
def test_xlsx_serializes_temporal_cells(tmp_path, has_header):
    path = tmp_path / "temporal.xlsx"
    headers = ["content", "date", "datetime", "time", "duration", "blank", "flag", "count"]
    row = [
        "Training sample",
        date(2024, 1, 2),
        datetime(2024, 1, 2, 0, 0),
        time(12, 30, 5, 500000),
        timedelta(days=1, hours=2, minutes=3, seconds=4, milliseconds=500),
        None,
        True,
        7,
    ]
    workbook = Workbook(iso_dates=True)
    sheet = workbook.active
    if has_header:
        sheet.append(headers)
    sheet.append(row)
    sheet.append(row)
    workbook.save(path)
    workbook.close()

    input_args = InputArgs(
        input_path=str(path),
        output_path=str(tmp_path / "output"),
        dataset=DatasetArgs(source="local", format="excel", excel_config=DatasetExcelArgs(has_header=has_header)),
        evaluator=[],
    )
    dataset = LocalDataset(source=LocalDataSource(input_args=input_args))

    column_names = headers if has_header else [str(i) for i in range(len(headers))]
    expected = ["Training sample", "2024-01-02", "2024-01-02T00:00:00", "12:30:05.500000", "1 day, 2:03:04.500000", "", True, 7]
    actual = [[getattr(record, name) for name in column_names] for record in dataset.get_data()]
    assert actual == [expected, expected]
