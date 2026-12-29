"""JSONL converter with streaming cross-record duplicate annotation."""

from __future__ import annotations
import json
from typing import Callable, Dict, Union

from dingo.config import InputArgs
from dingo.data.converter.base import BaseConverter
from dingo.io import Data
from dingo.model.rule.repository_code_quality.rules import validate_records as validator

DERIVED_DUPLICATE_FIELD = "repository_duplicate_findings"


@BaseConverter.register("repository_code_jsonl")
class RepositoryCodeJsonlConverter(BaseConverter):
    """JSONL parsing plus sequential cross-record duplicate annotation.

    The duplicate index lives in the converter closure, so annotation runs in
    input order during the load phase and stays deterministic while evaluation
    is concurrent. Findings travel to the evaluator as the extra field
    ``repository_duplicate_findings``; Dingo only auto-strips derived fields
    for ms-swift outputs, so flagged records keep the field in saved raw_data
    as duplicate provenance.

    Duplicate findings are included in Dingo's standard per-record results and
    summary label counts.
    """

    @classmethod
    def convertor(cls, input_args: InputArgs) -> Callable:
        from dingo.model.llm.repository_code_quality.common.rules_similarity import RepositoryDuplicateIndex, record_reference

        index = RepositoryDuplicateIndex()
        sequence = 0

        def _convert(raw: Union[str, bytes, Dict]):
            nonlocal sequence
            sequence += 1
            invalid_utf8 = False
            if isinstance(raw, bytes):
                raw, invalid_utf8 = validator.decode_utf8_line(raw)
            if isinstance(raw, str):
                try:
                    record = json.loads(raw)
                except json.JSONDecodeError as exc:
                    issues = [{"code": "invalid_json", "reason": str(exc)}]
                    if invalid_utf8:
                        issues.insert(0, {"code": "invalid_utf8", "reason": "Input line contained undecodable bytes."})
                    return Data(repository_input_issues=issues, content=None)
            else:
                record = raw
            if not isinstance(record, dict):
                issues = [{"code": "schema_not_object", "reason": f"got {validator.type_names(record)}"}]
                if invalid_utf8:
                    issues.insert(0, {"code": "invalid_utf8", "reason": "Input line contained undecodable bytes."})
                return Data(repository_input_issues=issues, content=None)
            data = Data(**record)
            if invalid_utf8:
                setattr(data, "repository_input_issues", [{
                    "code": "invalid_utf8", "reason": "Input line contained undecodable bytes."
                }])
            findings = index.annotate(data, record_reference(data, f"record-{sequence}"))
            if findings:
                setattr(data, DERIVED_DUPLICATE_FIELD, findings)
            return data

        return _convert
