"""Dataset binding for repository-code S3 input."""

from dingo.data.dataset.base import Dataset
from dingo.data.dataset.repository_code_scan import RepositoryCodeScanMixin
from dingo.data.dataset.s3 import S3Dataset


@Dataset.register()
class RepositoryCodeS3Dataset(RepositoryCodeScanMixin, S3Dataset.__wrapped__):
    @staticmethod
    def get_dataset_type() -> str:
        return "repository_s3"
