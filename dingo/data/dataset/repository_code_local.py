"""Dataset binding for local repository-code input."""

from dingo.data.dataset.base import Dataset
from dingo.data.dataset.local import LocalDataset
from dingo.data.dataset.repository_code_scan import RepositoryCodeScanMixin


@Dataset.register()
class RepositoryCodeLocalDataset(RepositoryCodeScanMixin, LocalDataset.__wrapped__):
    @staticmethod
    def get_dataset_type() -> str:
        return "repository_local"
