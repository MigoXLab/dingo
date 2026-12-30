import gzip

import pytest

from dingo.config import DatasetArgs, InputArgs
from dingo.data.dataset.local import LocalDataset
from dingo.data.datasource.local import LocalDataSource


def read(path, data_format):
    input_args = InputArgs(input_path=str(path), dataset=DatasetArgs(source="local", format=data_format))
    return list(LocalDataset(source=LocalDataSource(input_args=input_args)).get_data())


@pytest.mark.parametrize("name, data_format, text", [
    ("data.jsonl", "jsonl", '{"content": "hello"}\n'),
    ("data.jsonl.gz", "jsonl", '{"content": "hello"}\n'),
    ("data.json", "json", '{"1": {"content": "hello"}}'),
    ("data.json", "listjson", '[{"content": "hello"}]'),
    ("data.txt", "plaintext", "hello\n"),
    ("data.md", "md", "hello"),
])
def test_leading_bom_is_not_part_of_the_data(tmp_path, name, data_format, text):
    path = tmp_path / name
    raw = text.encode("utf-8-sig")
    path.write_bytes(gzip.compress(raw) if name.endswith(".gz") else raw)

    assert [data.content for data in read(path, data_format)] == ["hello"]


def test_bom_stays_a_finding_in_repository_code(tmp_path):
    path = tmp_path / "data.jsonl"
    path.write_text('{"content": "hello"}\n', encoding="utf-8-sig")

    data, = read(path, "repository_code_jsonl")

    assert data.repository_input_issues[0]["code"] == "invalid_json"
