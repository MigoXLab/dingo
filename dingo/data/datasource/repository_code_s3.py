"""S3 input restricted to repository-code JSONL objects."""

from typing import Iterator

from dingo.data.datasource.base import DataSource
from dingo.data.datasource.s3 import S3DataSource


@DataSource.register()
class RepositoryCodeS3DataSource(S3DataSource.__wrapped__):
    SUPPORTED_FORMATS = {"repository_code_jsonl"}

    @staticmethod
    def get_source_type() -> str:
        return "repository_s3"

    def _iter_object_keys(self) -> Iterator[str]:
        for key in super()._iter_object_keys():
            if key.lower().endswith(".jsonl"):
                yield key
