"""Field validation for the OSI ebook entity."""

import re
from typing import Any, Callable

from dingo.config.input_args import EvaluatorRuleArgs
from dingo.model.model import Model
from dingo.model.rule.scibase import base_check_paper as shared
from dingo.model.rule.scibase import rule_paper as paper
from dingo.model.rule.scibase.base_field_validation import BaseFieldValidation, ValidationResult

_ok = BaseFieldValidation._ok
_fail = BaseFieldValidation._fail

_HAS_FULLTEXT = "access_xinghe_repository_has_fulltext"
_PROCESS_STATUS = "access_xinghe_repository_process_status"
_MODEL_NAME = "access_xinghe_repository_model_name"

_ISBN10_SYNTAX = re.compile(r"[0-9]{9}[0-9Xx]")
_ISBN13_SYNTAX = re.compile(r"[0-9]{13}")

# Check the shape of the catalog numbers, including optional call-number suffixes and segmentation.
_LCC = re.compile(r"[A-Z]{1,3}[0-9]{1,4}(?:\.[0-9]+)?(?:(?: ?\.| )[A-Za-z0-9][A-Za-z0-9., /()\-]*)?")
_DDC = re.compile(r"[0-9]{3}(?:/?\.[0-9]+)?(?:/[0-9]+)*")
_EBOOK_FILE_FORMATS = {"epub", "mobi", "azw", "azw3", "djvu", "djv"}


def check_unique_id(value: Any) -> ValidationResult:
    if value is None:
        return _fail("null", "value is null")
    if not isinstance(value, str):
        return _fail("wrong_type", "value must be a string")
    if not value.strip():
        return _fail("empty", "value must be a non-empty string")
    return _ok()


def check_metadata_type(value: Any) -> ValidationResult:
    result = shared.check_metadata_type(value)
    if result[0]:
        return result
    if value != "ebook":
        return _fail("unsupported_value", "value must be 'ebook' for book records")
    return _ok()


def _check_string_list(value: Any) -> ValidationResult:
    if value is None:
        return _fail("null", "value is null")
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        return _fail("wrong_type", "value must be a list of strings")
    return _ok()


def check_isbns(value: Any) -> ValidationResult:
    result = _check_string_list(value)
    if result[0]:
        return result

    issues: dict[str, str] = {}
    for index, item in enumerate(value):
        if not (_ISBN10_SYNTAX.fullmatch(item) or _ISBN13_SYNTAX.fullmatch(item)):
            issues.setdefault(
                "invalid_format.syntax", f"item[{index}] must have the length and characters of ISBN-10 or ISBN-13",
            )
        elif len(item) == 10 and not shared._valid_isbn10(item):
            issues.setdefault("invalid_format.isbn10", f"item[{index}] must be a valid ISBN-10")
        elif len(item) == 13 and not shared._valid_isbn13(item):
            issues.setdefault("invalid_format.isbn13", f"item[{index}] must be a valid ISBN-13")
    return bool(issues), list(issues), list(issues.values())


def check_isbn13(value: Any) -> ValidationResult:
    if value is None:
        return _fail("null", "value is null")
    if not isinstance(value, str):
        return _fail("wrong_type", "value must be a string")
    if not value:
        return _ok()
    if not _ISBN13_SYNTAX.fullmatch(value):
        return _fail("invalid_format.syntax", "value must contain exactly 13 ASCII digits")
    if not shared._valid_isbn13(value):
        return _fail("invalid_format.isbn13", "value must be a valid ISBN-13")
    return _ok()


def check_author(value: Any) -> ValidationResult:
    if isinstance(value, list) and not value:
        return _ok()
    return shared.check_author(value, strip_orcid=False)


def check_contributors(value: Any) -> ValidationResult:
    result = shared.check_contributors(value)
    if result[0]:
        return result
    for index, name in enumerate(value):
        if not name.strip():
            return _fail("empty_name", f"item[{index}] must contain a name")
        if shared._detect_multiple_name_signals(name):
            return _fail("multiple_names", f"item[{index}] must contain a single contributor")
    return _ok()


def check_identifiers(value: Any) -> ValidationResult:
    if not isinstance(value, dict):
        return _fail("wrong_type", "value must be an object")
    if not value:
        return _fail("empty", "value must be a non-empty object")
    return _ok()


def check_access_oa_url(value: Any) -> ValidationResult:
    result = _check_string_list(value)
    if result[0]:
        return result
    for index, url in enumerate(value):
        if url and (any(char.isspace() for char in url) or not paper._check_url(url)):
            return _fail("invalid_url", f"item[{index}] must be an HTTP(S) URL or an empty string")
    return _ok()


def check_publication_published_year(value: Any) -> ValidationResult:
    if value == "":
        return _ok()
    if value is None:
        return _fail("null", "use an empty string when the publication year is unavailable")
    return shared.check_publication_published_year(value)


def check_metadata_quality_tag(record: dict[str, Any]) -> ValidationResult:
    value = record.get("metadata_quality_tag")
    if value == "":
        return _ok()
    return paper.check_metadata_quality_tag(value, record.get("title"), record.get("author"), record.get("abstract"))


def _check_classifications(value: Any, pattern: re.Pattern[str], name: str) -> ValidationResult:
    result = _check_string_list(value)
    if result[0]:
        return result
    for index, code in enumerate(value):
        if not pattern.fullmatch(code):
            return _fail("invalid_format", f"item[{index}] must be a {name} number")
    return _ok()


def check_has_fulltext(value: Any) -> ValidationResult:
    if not isinstance(value, bool):
        return _fail("wrong_type", "value must be a boolean")
    return _ok()


def _check_fulltext_string(value: Any, has_fulltext: Any) -> ValidationResult:
    if value is None:
        return _fail("null", "value is null")
    if not isinstance(value, str):
        return _fail("wrong_type", "value must be a string")
    if has_fulltext is True and not value.strip():
        return _fail("required", f"value is required when {_HAS_FULLTEXT}=true")
    return _ok()


def check_fulltext_page_count(value: Any, has_fulltext: Any) -> ValidationResult:
    if value is None and has_fulltext is True:
        return _fail("required", f"value is required when {_HAS_FULLTEXT}=true")
    return paper.check_access_xinghe_repository_page_cnt(value)


def check_process_status(value: Any, has_fulltext: Any) -> ValidationResult:
    if value is None:
        if has_fulltext is True:
            return _fail("required", f"value is required when {_HAS_FULLTEXT}=true")
        return _ok()
    if not isinstance(value, int) or isinstance(value, bool):
        return _fail("wrong_type", "value must be an integer")
    if value not in (0, 1):
        return _fail("unsupported_value", "value must be 0 or 1")
    return _ok()


def _processed_status(record: dict[str, Any]) -> int | None:
    status = record.get(_PROCESS_STATUS)
    return 1 if type(status) is int and status == 1 else None


def check_file_format(value: Any, has_fulltext: Any) -> ValidationResult:
    result = _check_fulltext_string(value, has_fulltext)
    if result[0] or not value or value.lower() in _EBOOK_FILE_FORMATS:
        return result
    return paper.check_access_xinghe_repository_file_format(value)


def check_file_type(value: Any, has_fulltext: Any) -> ValidationResult:
    result = _check_fulltext_string(value, has_fulltext)
    if result[0] or not value:
        return result
    return paper.check_access_xinghe_repository_file_type(value)


def _check_non_null(value: Any, check: Callable[..., ValidationResult], *context: Any) -> ValidationResult:
    if value is None:
        return _fail("null", "value is null")
    return check(value, *context)


@Model.rule_register("QUALITY_BAD_EFFECTIVENESS", ["xinghe", "quanliang"])
class RuleEbookFieldValidation(BaseFieldValidation):
    _metric_info = {
        "category": "Rule-Based Metadata Quality Metrics",
        "quality_dimension": "EFFECTIVENESS",
        "metric_name": "RuleEbookFieldValidation",
        "description": "Validate OSI ebook metadata and fulltext fields",
        "paper_title": "",
        "paper_url": "",
        "paper_authors": "",
        "evaluation_results": "",
    }

    field_validators = {
        "unique_id": lambda record: check_unique_id(record.get("unique_id")),
        "metadata_type": lambda record: check_metadata_type(record.get("metadata_type")),
        "isbns": lambda record: check_isbns(record.get("isbns")),
        "isbn13": lambda record: check_isbn13(record.get("isbn13")),
        "title": lambda record: shared.check_title(record.get("title")),
        "abstract": lambda record: shared.check_abstract(record.get("abstract"), record.get("title")),
        "language": lambda record: shared.check_language(record.get("language")),
        "type": lambda record: _check_string_list(record.get("type")),
        "author": lambda record: check_author(record.get("author")),
        "contributors": lambda record: check_contributors(record.get("contributors")),
        "indexed_in": lambda record: _check_string_list(record.get("indexed_in")),
        "identifiers": lambda record: check_identifiers(record.get("identifiers")),
        "access_oa_url": lambda record: check_access_oa_url(record.get("access_oa_url")),
        "publication_publisher": lambda record: _check_string_list(record.get("publication_publisher")),
        "publication_published_year": lambda record: check_publication_published_year(
            record.get("publication_published_year")
        ),
        "publication_published_place": lambda record: _check_string_list(record.get("publication_published_place")),
        "publication_published_country": lambda record: _check_string_list(record.get("publication_published_country")),
        "publication_pages": lambda record: shared.check_publication_pages(record.get("publication_pages")),
        "grade_class": lambda record: shared.check_grade_class(record.get("grade_class")),
        "grade": lambda record: shared.check_grade(record.get("grade"), record.get("grade_class")),
        "subjects": lambda record: _check_string_list(record.get("subjects")),
        "genre": lambda record: _check_string_list(record.get("genre")),
        _HAS_FULLTEXT: lambda record: check_has_fulltext(record.get(_HAS_FULLTEXT)),
        "access_xinghe_repository_sha256": lambda record: _check_fulltext_string(
            record.get("access_xinghe_repository_sha256"), record.get(_HAS_FULLTEXT),
        ),
        "metadata_quality_tag": check_metadata_quality_tag,
        "access_xinghe_repository_origin_path": lambda record: _check_fulltext_string(
            record.get("access_xinghe_repository_origin_path"), record.get(_HAS_FULLTEXT),
        ),
        "access_xinghe_repository_page_cnt": lambda record: check_fulltext_page_count(
            record.get("access_xinghe_repository_page_cnt"), record.get(_HAS_FULLTEXT),
        ),
        _PROCESS_STATUS: lambda record: check_process_status(record.get(_PROCESS_STATUS), record.get(_HAS_FULLTEXT)),
        "access_xinghe_repository_processed_path": lambda record: _check_non_null(
            record.get("access_xinghe_repository_processed_path"),
            paper.check_access_xinghe_repository_processed_path, _processed_status(record),
        ),
        "access_xinghe_repository_origin_url": lambda record: _check_non_null(
            record.get("access_xinghe_repository_origin_url"), paper.check_access_xinghe_repository_origin_url,
        ),
        "access_xinghe_repository_file_format": lambda record: check_file_format(
            record.get("access_xinghe_repository_file_format"), record.get(_HAS_FULLTEXT),
        ),
        "access_xinghe_repository_file_type": lambda record: check_file_type(
            record.get("access_xinghe_repository_file_type"), record.get(_HAS_FULLTEXT),
        ),
        "access_xinghe_repository_content_type": lambda record: (
            _ok() if record.get("access_xinghe_repository_content_type") == ""
            else _check_non_null(
                record.get("access_xinghe_repository_content_type"), paper.check_access_xinghe_repository_content_type,
            )
        ),
        "access_xinghe_repository_content_length": lambda record: (
            _ok() if record.get("access_xinghe_repository_content_length") is None
            else paper.check_access_xinghe_repository_content_length(
                record.get("access_xinghe_repository_content_length"),
            )
        ),
        "access_xinghe_repository_is_broken": lambda record: paper.check_access_xinghe_repository_is_broken(
            record.get("access_xinghe_repository_is_broken"),
        ),
        "access_xinghe_repository_obtain_timestamp": lambda record: (
            _ok() if record.get("access_xinghe_repository_obtain_timestamp") is None
            else paper.check_access_xinghe_repository_obtain_timestamp(
                record.get("access_xinghe_repository_obtain_timestamp"),
            )
        ),
        _MODEL_NAME: lambda record: _check_non_null(
            record.get(_MODEL_NAME), shared.check_access_xinghe_repository_model_name, _processed_status(record),
        ),
        "access_xinghe_repository_model_version": lambda record: _check_non_null(
            record.get("access_xinghe_repository_model_version"), shared.check_access_xinghe_repository_model_version,
            record.get(_MODEL_NAME), _processed_status(record),
        ),
        "series": lambda record: _check_string_list(record.get("series")),
        "lc_classifications": lambda record: _check_classifications(record.get("lc_classifications"), _LCC, "LCC"),
        "dewey_decimal_classifications": lambda record: _check_classifications(
            record.get("dewey_decimal_classifications"), _DDC, "DDC",
        ),
        "track_id": lambda record: _check_non_null(record.get("track_id"), paper.check_track_id),
    }

    dynamic_config = EvaluatorRuleArgs(key_list=list(field_validators))

    @classmethod
    def normalize_record(cls, record: dict[str, Any]) -> dict[str, Any]:
        normalized = super().normalize_record(record)
        # Preserve the distinction between a missing field and an invalid non-boolean value.
        if _HAS_FULLTEXT in record:
            normalized[_HAS_FULLTEXT] = record[_HAS_FULLTEXT]
        else:
            normalized.pop(_HAS_FULLTEXT, None)
        return normalized
