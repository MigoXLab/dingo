"""Repository S3 support remains separate from the generic S3 source."""

from dingo.config import InputArgs
from dingo.data import dataset_map, datasource_map


def test_repository_s3_registration_and_prefix_filter(monkeypatch):
    source_type = datasource_map["repository_s3"]
    assert "repository_code_jsonl" not in datasource_map["s3"].SUPPORTED_FORMATS
    assert dataset_map["repository_s3"].get_dataset_type() == "repository_s3"

    class Paginator:
        def paginate(self, **kwargs):
            return [{"Contents": [{"Key": "prefix/a.jsonl"},
                                  {"Key": "prefix/b.txt"},
                                  {"Key": "prefix/C.JSONL"}]}]

    class Client:
        def get_paginator(self, name):
            assert name == "list_objects_v2"
            return Paginator()

    monkeypatch.setattr(source_type, "_get_client", staticmethod(lambda *args: Client()))
    args = InputArgs(input_path="s3://bucket/prefix/", dataset={
        "source": "repository_s3", "format": "repository_code_jsonl",
        "s3_config": {"s3_ak": "test", "s3_sk": "test", "s3_endpoint_url": "http://localhost"},
    })
    source = source_type(input_args=args)
    assert list(source._iter_object_keys()) == ["prefix/a.jsonl", "prefix/C.JSONL"]


def test_repository_local_filters_directories(tmp_path):
    source_type = datasource_map["repository_local"]
    assert dataset_map["repository_local"].get_dataset_type() == "repository_local"
    (tmp_path / "a.jsonl").write_text("{}\n")
    (tmp_path / "b.txt").write_text("ignored\n")
    source = source_type(input_args=InputArgs(input_path=str(tmp_path), dataset={
        "source": "repository_local", "format": "repository_code_jsonl",
    }))
    paths = []
    source._find_all_files(str(tmp_path), paths)
    assert [path.rsplit("/", 1)[-1] for path in paths] == ["a.jsonl"]
