import json
from base64 import b64encode
from contextlib import closing
from datetime import date, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, Generator, Iterable, Optional, Union
from uuid import UUID

from dingo.data.dataset.base import Dataset
from dingo.data.datasource.sql import SqlDataSource
from dingo.io import Data


@Dataset.register()
class SqlDataset(Dataset):
    """
    Represents a SQL dataset for use with Dingo Tracking.
    使用SQLAlchemy流式读取数据库数据。
    """

    @property
    def profile(self) -> Optional[Any]:
        return None

    def __init__(
        self,
        source: SqlDataSource,
        name: Optional[str] = None,
        digest: Optional[str] = None,
    ):
        """
        Args:
            source: The source of the SQL data source
            name: The name of the dataset. E.g. "sql_data". If unspecified, a name is
                automatically generated.
            digest: The digest (hash, fingerprint) of the dataset. If unspecified, a digest
                is automatically computed.
        """
        self._ds = source.load()
        super().__init__(source=source, name=name, digest=digest)

    @staticmethod
    def get_dataset_type() -> str:
        return "sql"

    def _compute_digest(self) -> str:
        """
        Computes a digest for the dataset. Called if the user doesn't supply
        a digest when constructing the dataset.
        """
        return str(hash(json.dumps(self.source.to_dict())))[:8]

    def to_dict(self) -> Dict[str, str]:
        """Create config dictionary for the dataset.
        Returns a string dictionary containing the following fields: name, digest, source, source
        type, schema, and profile.
        """
        config = super().to_dict()
        config.update(
            {
                "profile": json.dumps(self.profile),
            }
        )
        return config

    def get_data(self, *, output_path: Optional[str] = None) -> Generator[Data, None, None]:
        """Read streamed SQL rows or use the configured JSONL export."""
        sql_config = self.input_args.dataset.sql_config
        if not sql_config.export_jsonl:
            yield from self._convert_rows(self._ds)
            return

        output_dir = Path(self.input_args.output_path if output_path is None else output_path)
        output_dir.mkdir(parents=True, exist_ok=True)
        export_path = output_dir / "sql_export.jsonl"
        self._export_jsonl(export_path)
        try:
            with export_path.open(encoding="utf-8") as source_file:
                yield from self._convert_rows(map(json.loads, source_file))
        finally:
            if sql_config.delete_jsonl:
                export_path.unlink(missing_ok=True)

    def get_data_for_run(self, output_path: str) -> Generator[Data, None, None]:
        return self.get_data(output_path=output_path)

    def _convert_rows(self, rows: Iterable[Dict[str, Any]]) -> Generator[Data, None, None]:
        for data_raw in rows:
            data: Union[Generator[Data], Data] = self.converter(data_raw)
            if isinstance(data, Generator):
                yield from data
            else:
                yield data

    def _export_jsonl(self, export_path: Path) -> None:
        """Write the full query result and release the connection before reading it back."""
        output_file = export_path.open("x", encoding="utf-8", newline="\n")
        try:
            try:
                with output_file, closing(self._ds) as rows:
                    for row in rows:
                        line = json.dumps(
                            row, ensure_ascii=False, allow_nan=False, default=self._json_default
                        )
                        output_file.write(line + "\n")
            finally:
                self.source.engine.dispose()
        except BaseException:
            export_path.unlink(missing_ok=True)
            raise

    @staticmethod
    def _json_default(value: Any) -> str:
        if isinstance(value, (date, time)):
            return value.isoformat()
        if isinstance(value, (Decimal, timedelta, UUID)):
            return str(value)
        if isinstance(value, (bytes, bytearray, memoryview)):
            return b64encode(value).decode("ascii")
        raise TypeError(f"Cannot export SQL value of type {type(value).__name__} to JSONL")

    @property
    def ds(self):
        """Datasets' generator instance.
        Returns:
            Datasets' generator instance.
        """
        return self._ds

    @property
    def source(self) -> SqlDataSource:
        """SQL dataset source information.
        Returns:
            A SqlDataSource instance
        """
        return self._source
