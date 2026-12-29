"""Local repository-code input with its own source identifier."""

from dingo.data.datasource.base import DataSource
from dingo.data.datasource.local import LocalDataSource


@DataSource.register()
class RepositoryCodeLocalDataSource(LocalDataSource.__wrapped__):
    @staticmethod
    def get_source_type() -> str:
        return "repository_local"

    def load(self, **kwargs):
        if self.input_args.dataset.format != "repository_code_jsonl":
            raise ValueError("repository_local requires repository_code_jsonl format")
        return super().load(**kwargs)

    def _find_all_files(self, path, file_list):
        import os

        for name in sorted(os.listdir(path)):
            entry = os.path.join(path, name)
            if os.path.isdir(entry):
                self._find_all_files(entry, file_list)
            elif entry.lower().endswith(".jsonl"):
                file_list.append(entry)
