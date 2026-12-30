import gzip

import pytest

from dingo.config import DatasetArgs, InputArgs
from dingo.data.datasource.local import LocalDataSource

TEXT = '{"content": "a"}\n\n  \n{"content": "b"}\n\n'


def load(path, data_format):
    input_args = InputArgs(input_path=str(path), dataset=DatasetArgs(source="local", format=data_format))
    return list(LocalDataSource(input_args=input_args).load())


@pytest.mark.parametrize("data_format", ["jsonl", "ms_swift"])
@pytest.mark.parametrize("name", ["data.jsonl", "data.jsonl.gz"])
def test_blank_lines_are_skipped_in_json_lines_formats(tmp_path, name, data_format):
    path = tmp_path / name
    raw = TEXT.encode()
    path.write_bytes(gzip.compress(raw) if name.endswith(".gz") else raw)
    assert load(path, data_format) == ['{"content": "a"}\n', '{"content": "b"}\n']


@pytest.mark.parametrize("data_format", ["plaintext", "repository_code_jsonl"])
def test_blank_lines_are_kept_where_they_are_records(tmp_path, data_format):
    path = tmp_path / "data.jsonl"
    path.write_bytes(TEXT.encode())
    assert load(path, data_format) == TEXT.splitlines(keepends=True)
