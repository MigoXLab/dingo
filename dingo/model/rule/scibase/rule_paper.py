"""Paper metadata validation with independently configurable field checks."""

import csv
import gzip
import json
from decimal import Decimal
from functools import lru_cache
from math import isfinite
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from dingo.config.input_args import EvaluatorRuleArgs
from dingo.model.model import Model
from dingo.model.rule.scibase.base_check_paper import URL_RE
from dingo.model.rule.scibase.base_check_paper import check_abstract as _check_shared_abstract
from dingo.model.rule.scibase.base_check_paper import check_access_xinghe_repository_model_name, check_access_xinghe_repository_model_version, check_access_xinghe_repository_origin_path
from dingo.model.rule.scibase.base_check_paper import check_access_xinghe_repository_sha256 as _check_shared_sha256
from dingo.model.rule.scibase.base_check_paper import check_author as _check_shared_author
from dingo.model.rule.scibase.base_check_paper import check_best_oa_location as _check_shared_best_oa_location
from dingo.model.rule.scibase.base_check_paper import check_citations
from dingo.model.rule.scibase.base_check_paper import check_cited_by_api_url as _check_shared_cited_by_api_url
from dingo.model.rule.scibase.base_check_paper import check_doi as _check_shared_doi
from dingo.model.rule.scibase.base_check_paper import check_language, check_metadata_type
from dingo.model.rule.scibase.base_check_paper import check_primary_location as _check_shared_primary_location
from dingo.model.rule.scibase.base_check_paper import (check_publication_published_date, check_publication_published_year, check_publication_venue_biblio_issue, check_publication_venue_biblio_pages,
                                                       check_publication_venue_biblio_volume, check_publication_venue_issn)
from dingo.model.rule.scibase.base_check_paper import check_publication_venue_name_unified as _check_shared_venue_name_unified
from dingo.model.rule.scibase.base_check_paper import check_references, check_related_works
from dingo.model.rule.scibase.base_check_paper import check_title as _check_shared_title
from dingo.model.rule.scibase.base_field_validation import BaseFieldValidation, ValidationResult

with (Path(__file__).with_name("assets") / "paper_file_types.json").open(encoding="utf-8") as registry_file:
    _FILE_TYPE_REGISTRY = json.load(registry_file)
_MIME_TYPES = frozenset(_FILE_TYPE_REGISTRY["mime_types"])
# The field definitions also name html and ogg, which lack libmagic extension annotations.
_FILE_FORMATS = frozenset(_FILE_TYPE_REGISTRY["file_extensions"]) | {"html", "ogg", "unknown"}
_HAS_FULLTEXT = "access_xinghe_repository_has_fulltext"
_LOCATION_VALUE_TYPES = {
    **dict.fromkeys((
        "id", "landing_page_url", "pdf_url", "raw_source_name", "raw_type",
        "provenance", "license", "license_id", "version",
    ), str),
    **dict.fromkeys(("is_oa", "is_published", "is_accepted"), bool),
}
_LOCATION_SOURCE_VALUE_TYPES = {
    **dict.fromkeys(("id", "issn_l", "display_name", "publisher", "host_organization", "host_organization_name", "type"), str),
    **dict.fromkeys(("is_oa", "is_in_doaj", "is_core"), bool),
    **dict.fromkeys(("issn", "host_organization_lineage", "host_organization_lineage_names", "listed_in"), list),
}


@lru_cache(maxsize=1)
def _load_journal_mapping_v2() -> dict[tuple[str, str], str]:
    path = Path(__file__).with_name("assets") / "journal_name_mapping_v2_20260714.csv.gz"
    with gzip.open(path, "rt", encoding="utf-8", newline="") as stream:
        return {
            (row["source_journal_name"], row["issn"]): row["target_journal_name"]
            for row in csv.DictReader(stream)
        }


def _resolve_journal_name_v2(source: str, issns: Any) -> str:
    mapping = _load_journal_mapping_v2()
    if isinstance(issns, list):
        normalized_issns = {issn.strip().upper() for issn in issns if isinstance(issn, str)} - {""}
        targets = {mapping[(source, issn)] for issn in normalized_issns if (source, issn) in mapping}
        if len(targets) == 1:
            return targets.pop()
        if targets:
            return source
    return mapping.get((source, ""), source)


def check_publication_venue_name_unified(
    unified_name: Any, source_name: Any, issns: Any = None,
) -> ValidationResult:
    return _check_shared_venue_name_unified(
        unified_name, source_name, resolve_target=lambda source: _resolve_journal_name_v2(source, issns),
    )


def _check_url(value: str) -> bool:
    """Return whether a string is an absolute HTTP(S) URL with a host."""
    if not URL_RE.fullmatch(value) or any(char in value for char in "\r\n\t"):
        return False
    try:
        parsed = urlsplit(value)
    except ValueError:
        return False
    return bool(parsed.hostname) and not any(char.isspace() for char in parsed.netloc)


def check_metadata_quality_tag(
    metadata_quality_tag: Any, title: Any = None, author: Any = None,
    abstract: Any = None,
) -> ValidationResult:
    """Validate the quality tag against title, author and abstract completeness."""
    if metadata_quality_tag is None:
        return BaseFieldValidation._fail("null", "value is null")
    if not isinstance(metadata_quality_tag, str):
        return BaseFieldValidation._fail("wrong_type", "value must be a string")
    if metadata_quality_tag == "":
        return BaseFieldValidation._fail("empty", "value cannot be empty string")
    if metadata_quality_tag not in {"high", "medium", "low"}:
        return BaseFieldValidation._fail(
            "unsupported_value", f"unsupported value '{metadata_quality_tag}'",
        )

    def _is_empty(value: Any) -> bool:
        return not value.strip() if isinstance(value, str) else not value

    if _is_empty(title) or _is_empty(author):
        expected_tag = "low"
    elif _is_empty(abstract):
        expected_tag = "medium"
    else:
        expected_tag = "high"
    if metadata_quality_tag != expected_tag:
        return BaseFieldValidation._fail(
            "quality_tag_mismatch",
            f"value must be '{expected_tag}' based on title, author and abstract completeness",
        )
    return BaseFieldValidation._ok()


def check_doi(doi: Any) -> ValidationResult:
    if doi is None:
        return BaseFieldValidation._fail("null", "value is null")
    if isinstance(doi, str) and doi == "":
        return BaseFieldValidation._ok()
    return _check_shared_doi(doi, "paper")


def check_cited_by_api_url(cited_by_api_url: Any) -> ValidationResult:
    if isinstance(cited_by_api_url, str) and any(char.isspace() for char in cited_by_api_url):
        return BaseFieldValidation._fail("invalid_url", "URL must not contain whitespace")
    return _check_shared_cited_by_api_url(cited_by_api_url)


def check_abstract(abstract: Any, title: Any = None) -> ValidationResult:
    if isinstance(abstract, str) and abstract == "":
        return BaseFieldValidation._ok()
    return _check_shared_abstract(abstract, title)


def check_title(title: Any) -> ValidationResult:
    if isinstance(title, str) and title == "":
        return BaseFieldValidation._ok()
    return _check_shared_title(title)


def check_author(author: Any) -> ValidationResult:
    """Allow a paper with no authors and reuse the checks for author entries."""
    if isinstance(author, list) and not author:
        return BaseFieldValidation._ok()
    return _check_shared_author(author, label_nulls=True, require_clear_boundaries=True)


def _check_location_value_types(
    record: dict[str, Any], field_types: dict[str, type], *, prefix: str = "",
) -> ValidationResult:
    type_names = {str: "a string", bool: "a boolean", list: "a list of strings"}
    for field, expected_type in field_types.items():
        value = record.get(field)
        if value is None:
            continue
        # SQL can return 0 or 1 for a declared boolean inside a struct.
        if expected_type is bool and type(value) is int and value in (0, 1):
            continue
        if not isinstance(value, expected_type) or (
            expected_type is list and not all(isinstance(item, str) for item in value)
        ):
            return BaseFieldValidation._fail("wrong_type", f"{prefix}{field} must be {type_names[expected_type]}")
    return BaseFieldValidation._ok()


def _check_location_child_values(location: dict[str, Any]) -> ValidationResult:
    result = _check_location_value_types(location, _LOCATION_VALUE_TYPES)
    if result[0] or location["source"] is None:
        return result
    return _check_location_value_types(location["source"], _LOCATION_SOURCE_VALUE_TYPES, prefix="source.")


def check_primary_location(primary_location: Any) -> ValidationResult:
    result = _check_shared_primary_location(primary_location, allow_null_source=True)
    if result[0] or primary_location is None:
        return result
    return _check_location_child_values(primary_location)


def check_best_oa_location(best_oa_location: Any) -> ValidationResult:
    result = _check_shared_best_oa_location(best_oa_location, check_source_type=True)
    if result[0] or best_oa_location is None:
        return result
    return _check_location_child_values(best_oa_location)


def check_resources(resources: Any) -> ValidationResult:
    """Validate resource objects and their required fields and relationships."""
    def _check_resource_name(resource_name: Any) -> ValidationResult:
        if resource_name is None:
            return BaseFieldValidation._fail("resource_name.null", "resource_name is null")
        if not isinstance(resource_name, str):
            return BaseFieldValidation._fail("resource_name.wrong_type", "resource_name must be a string")
        if not resource_name.strip():
            return BaseFieldValidation._fail("resource_name.empty", "resource_name must not be empty or whitespace-only")
        return BaseFieldValidation._ok()

    def _check_resource_path(resource_path: Any, resource_download_status: Any) -> ValidationResult:
        if resource_path is None:
            return BaseFieldValidation._fail("resource_path.null", "resource_path is null")
        if not isinstance(resource_path, str):
            return BaseFieldValidation._fail("resource_path.wrong_type", "resource_path must be a string")
        if resource_download_status in ("downloaded", "partial") and not resource_path.strip():
            return BaseFieldValidation._fail(
                "resource_path.empty_when_downloading", "resource_path must not be empty when resource_download_status is 'downloaded' or 'partial'",
            )
        if resource_download_status in ("pending", "failed") and resource_path != "":
            return BaseFieldValidation._fail(
                "resource_path.unempty_when_undownloading", "resource_path must be an empty string when resource_download_status is 'pending' or 'failed'",
            )
        return BaseFieldValidation._ok()

    def _check_resource_download_status(resource_download_status: Any) -> ValidationResult:
        if resource_download_status is None:
            return BaseFieldValidation._fail("resource_download_status.null", "resource_download_status is null")
        if not isinstance(resource_download_status, str):
            return BaseFieldValidation._fail("resource_download_status.wrong_type", "resource_download_status must be a string")
        if not resource_download_status.strip():
            return BaseFieldValidation._fail("resource_download_status.empty", "resource_download_status must not be empty or whitespace-only")
        labels: list[str] = []
        detail_reasons: list[str] = []
        if resource_download_status != resource_download_status.lower():
            labels.append("resource_download_status.not_lowercase")
            detail_reasons.append("resource_download_status must be lowercase")
        if resource_download_status not in {"pending", "downloaded", "partial", "failed"}:
            labels.append("resource_download_status.unsupported_value")
            detail_reasons.append("resource_download_status must be one of 'pending', 'downloaded', 'partial' or 'failed'")
        return bool(labels), labels, detail_reasons

    def _check_resource_type(resource_type: Any) -> ValidationResult:
        if resource_type is None:
            return BaseFieldValidation._fail("resource_type.null", "resource_type is null")
        if not isinstance(resource_type, list):
            return BaseFieldValidation._fail("resource_type.wrong_type", "resource_type must be a list of strings")
        for idx, entry in enumerate(resource_type):
            if entry is None:
                return BaseFieldValidation._fail("resource_type.null", f"resource_type[{idx}] is null")
            if not isinstance(entry, str):
                return BaseFieldValidation._fail("resource_type.wrong_type", "resource_type must be a list of strings")
        if not resource_type:
            return BaseFieldValidation._fail(
                "resource_type.empty", "resource_type must not be empty",
            )

        allowed = {
            "code", "dataset", "model", "notebook", "runtime_environment", "experimental_workflow",
            "documentation", "supplementary_material", "source_data", "other",
        }
        labels: list[str] = []
        detail_reasons: list[str] = []
        if any(entry != entry.lower() for entry in resource_type):
            labels.append("resource_type.not_lowercase")
            detail_reasons.append("resource_type elements must be lowercase")
        if any(entry not in allowed for entry in resource_type):
            labels.append("resource_type.unsupported_value")
            detail_reasons.append(f"resource_type elements must be one of {', '.join(sorted(allowed))}")
        values = set(resource_type)
        if len(values) != len(resource_type):
            labels.append("resource_type.duplicate")
            detail_reasons.append("resource_type elements must not contain duplicates")
        if "other" in values and values & (allowed - {"other"}):
            labels.append("resource_type.other_conflict")
            detail_reasons.append("resource_type 'other' must not be combined with explicit resource types")
        return bool(labels), labels, detail_reasons

    if resources is None:
        return BaseFieldValidation._fail("null", "value is null")
    if not isinstance(resources, list):
        return BaseFieldValidation._fail("wrong_type", "value must be a list of objects")

    required_keys = (
        "resource_original_url", "resource_download_url", "resource_name", "resource_path",
        "resource_type", "resource_download_status",
    )
    error_labels: list[str] = []
    reasons: list[str] = []
    for idx, item in enumerate(resources):
        if item is None:
            error_labels.append("null")
            reasons.append(f"item[{idx}] is null")
            continue
        if not isinstance(item, dict):
            error_labels.append("wrong_type")
            reasons.append(f"item[{idx}] must be an object")
            continue
        for key in required_keys:
            if key not in item:
                error_labels.append("missing_key")
                reasons.append(f"item[{idx}] missing key '{key}'")
                continue
            value = item[key]
            if key in ("resource_original_url", "resource_download_url"):
                if value is None:
                    invalid, labels, detail_reasons = BaseFieldValidation._fail(f"{key}.null", f"{key} is null")
                elif not isinstance(value, str):
                    invalid, labels, detail_reasons = BaseFieldValidation._fail(
                        f"{key}.wrong_type", f"{key} must be a string",
                    )
                elif key == "resource_original_url" and not value.strip():
                    invalid, labels, detail_reasons = BaseFieldValidation._fail(
                        f"{key}.empty", f"{key} must not be empty or whitespace-only",
                    )
                elif value != "" and not _check_url(value):
                    invalid, labels, detail_reasons = BaseFieldValidation._fail(
                        f"{key}.invalid_url", f"{key} must be an http(s) URL",
                    )
                else:
                    continue
            elif key == "resource_name":
                invalid, labels, detail_reasons = _check_resource_name(value)
            elif key == "resource_path":
                invalid, labels, detail_reasons = _check_resource_path(value, item.get("resource_download_status"))
            elif key == "resource_type":
                invalid, labels, detail_reasons = _check_resource_type(value)
            elif key == "resource_download_status":
                invalid, labels, detail_reasons = _check_resource_download_status(value)
            else:
                raise ValueError(f"unsupported resource field: {key}")
            if invalid:
                error_labels.extend(labels)
                reasons.extend(f"item[{idx}].{reason}" for reason in detail_reasons)
    return bool(error_labels), error_labels, reasons


def check_locations(locations: Any) -> ValidationResult:
    """Validate paper location objects; missing fields are handled by eval()."""
    def _check_is_oa(is_oa: Any) -> ValidationResult:
        """Validate the string enum used by locations[].is_oa."""
        if is_oa is None:
            return BaseFieldValidation._fail("is_oa.null", "is_oa is null")
        if not isinstance(is_oa, str):
            return BaseFieldValidation._fail("is_oa.wrong_type", "is_oa must be a string")
        if is_oa == "":
            return BaseFieldValidation._fail("is_oa.empty", "is_oa cannot be an empty string")
        if is_oa not in {"true", "false", "unknown"}:
            return BaseFieldValidation._fail(
                "is_oa.unsupported_value", "is_oa must be one of 'true', 'false' or 'unknown'",
            )
        return BaseFieldValidation._ok()

    def _check_license(license_value: Any) -> ValidationResult:
        if license_value is None:
            return BaseFieldValidation._fail("license.null", "license is null")
        if not isinstance(license_value, str):
            return BaseFieldValidation._fail("license.wrong_type", "license must be a string")
        allowed = {
            "cc-by", "cc-by-nc", "cc-by-sa", "cc-by-nd", "cc-by-nc-sa", "cc-by-nc-nd",
            "other-oa", "cc0", "", "public-domain", "publisher-specific-oa",
            "publisher-specific", "wiley-specific", "elsevier-specific", "oup-specific",
            "acs-specific", "rsc-specific", "iop-specific", "unspecified-oa", "implied-oa",
            "nonexclusive-distrib", "gpl-v1", "gpl-v2", "gpl-v3", "mit", "apache-2-0",
            "isc", "ogl-c", "pd",
        }
        if license_value not in allowed:
            return BaseFieldValidation._fail(
                "license.unsupported_value", "license must be a supported license string",
            )
        return BaseFieldValidation._ok()

    def _check_source(source: Any) -> ValidationResult:
        if source is None:
            return BaseFieldValidation._ok()
        if not isinstance(source, dict):
            return BaseFieldValidation._fail("source.wrong_type", "source must be an object")
        if not source:
            return BaseFieldValidation._fail("source.empty", "source cannot be an empty object")
        field_types = {
            "id": str,
            "display_name": str,
            "issn_l": str,
            "issn": list,
            "is_oa": bool,
            "is_in_doaj": bool,
            "is_core": bool,
            "listed_in": list,
            "type": str,
            "host_organization": str,
            "host_organization_name": str,
            "host_organization_lineage": list,
            "host_organization_lineage_names": list,
        }
        type_names = {str: "a string", bool: "a boolean", list: "a list of strings"}
        labels: list[str] = []
        reasons: list[str] = []
        for key, expected_type in field_types.items():
            if key not in source:
                labels.append("source.missing_key")
                reasons.append(f"source missing key '{key}'")
                continue
            value = source[key]
            if value is None:
                continue
            if expected_type is bool and isinstance(value, int) and value in (0, 1):
                continue
            if not isinstance(value, expected_type):
                labels.append(f"source.{key}.wrong_type")
                reasons.append(f"source.{key} must be {type_names[expected_type]}")
                continue
            if expected_type is list:
                for idx, entry in enumerate(value):
                    if entry is None:
                        labels.append(f"source.{key}.null")
                        reasons.append(f"source.{key}[{idx}] is null")
                        break
                    if not isinstance(entry, str):
                        labels.append(f"source.{key}.wrong_type")
                        reasons.append(f"source.{key} must be a list of strings")
                        break
        return bool(labels), labels, reasons

    def _check_meta_db_name(meta_db_name: Any) -> ValidationResult:
        if meta_db_name is None:
            return BaseFieldValidation._fail("meta_db_name.null", "meta_db_name is null")
        if not isinstance(meta_db_name, str):
            return BaseFieldValidation._fail("meta_db_name.wrong_type", "meta_db_name must be a string")
        if not meta_db_name.strip():
            return BaseFieldValidation._fail("meta_db_name.empty", "meta_db_name must not be empty or whitespace-only")
        return BaseFieldValidation._ok()

    def _check_version(version: Any) -> ValidationResult:
        if version is None:
            return BaseFieldValidation._fail("version.null", "version is null")
        if not isinstance(version, str):
            return BaseFieldValidation._fail("version.wrong_type", "version must be a string")
        if version == "":
            return BaseFieldValidation._ok()
        if version not in {
            "publishedVersion", "acceptedVersion", "submittedVersion",
        }:
            return BaseFieldValidation._fail(
                "version.unsupported_value",
                "version must be one of 'publishedVersion', 'acceptedVersion' or 'submittedVersion'",
            )
        return BaseFieldValidation._ok()

    def _check_is_published(is_published: Any, version: Any) -> ValidationResult:
        if is_published is None:
            return BaseFieldValidation._ok()
        if isinstance(is_published, bool) or (isinstance(is_published, int) and is_published in (0, 1)):
            is_published = bool(is_published)
        else:
            return BaseFieldValidation._fail(
                "is_published.wrong_type", "is_published must be a boolean",
            )
        if version == "publishedVersion":
            if not is_published:
                return BaseFieldValidation._fail(
                    "is_published.version_mismatch",
                    "is_published must be true when version='publishedVersion'",
                )
        else:
            if is_published:
                return BaseFieldValidation._fail(
                    "is_published.version_mismatch",
                    "is_published must be false when version != 'publishedVersion'",
                )
        return BaseFieldValidation._ok()

    def _check_is_accepted(is_accepted: Any, version: Any) -> ValidationResult:
        if is_accepted is None:
            return BaseFieldValidation._ok()
        if isinstance(is_accepted, bool) or (isinstance(is_accepted, int) and is_accepted in (0, 1)):
            is_accepted = bool(is_accepted)
        else:
            return BaseFieldValidation._fail(
                "is_accepted.wrong_type", "is_accepted must be a boolean",
            )
        if version in ("publishedVersion", "acceptedVersion"):
            if not is_accepted:
                return BaseFieldValidation._fail(
                    "is_accepted.version_mismatch",
                    "is_accepted must be true when version is 'publishedVersion' or 'acceptedVersion'",
                )
        else:
            if is_accepted:
                return BaseFieldValidation._fail(
                    "is_accepted.version_mismatch",
                    "is_accepted must be false when version is neither 'publishedVersion' nor 'acceptedVersion'",
                )
        return BaseFieldValidation._ok()

    if locations is None:
        return BaseFieldValidation._fail("null", "value is null")
    if not isinstance(locations, list):
        return BaseFieldValidation._fail("wrong_type", "value must be a list of objects")
    url_keys = ("pdf_url", "landing_page_url", "source_url", "origin_url")
    required_keys = ("license", "is_oa", *url_keys, "source", "version", "is_published", "is_accepted", "meta_db_name")
    error_labels: list[str] = []
    reasons: list[str] = []
    for idx, item in enumerate(locations):
        if item is None:
            error_labels.append("null")
            reasons.append(f"item[{idx}] is null")
            continue
        if not isinstance(item, dict):
            error_labels.append("wrong_type")
            reasons.append(f"item[{idx}] must be an object")
            continue
        if not item:
            error_labels.append("empty")
            reasons.append(f"item[{idx}] cannot be an empty object")
            continue
        for key in required_keys:
            if key not in item:
                error_labels.append("missing_key")
                reasons.append(f"item[{idx}] missing key '{key}'")
                continue
            if key == "license":
                invalid, labels, detail_reasons = _check_license(item[key])
            elif key == "is_oa":
                invalid, labels, detail_reasons = _check_is_oa(item[key])
            elif key in url_keys:
                value = item[key]
                if value is None:
                    invalid, labels, detail_reasons = BaseFieldValidation._fail(f"{key}.null", f"{key} is null")
                elif not isinstance(value, str):
                    invalid, labels, detail_reasons = BaseFieldValidation._fail(
                        f"{key}.wrong_type", f"{key} must be a string",
                    )
                elif value != "" and not _check_url(value):
                    invalid, labels, detail_reasons = BaseFieldValidation._fail(
                        f"{key}.invalid_url", f"{key} must be an http(s) URL",
                    )
                else:
                    continue
            elif key == "source":
                invalid, labels, detail_reasons = _check_source(item[key])
            elif key == "version":
                invalid, labels, detail_reasons = _check_version(item[key])
            elif key == "is_published":
                invalid, labels, detail_reasons = _check_is_published(item[key], item.get("version"))
            elif key == "is_accepted":
                invalid, labels, detail_reasons = _check_is_accepted(item[key], item.get("version"))
            else:
                invalid, labels, detail_reasons = _check_meta_db_name(item[key])
            if invalid:
                error_labels.extend(labels)
                reasons.extend(f"item[{idx}].{reason}" for reason in detail_reasons)
        if all(item.get(key) == "" for key in url_keys):
            error_labels.append("urls.empty")
            reasons.append(f"item[{idx}] must have at least one non-empty URL among {', '.join(url_keys)}")
    return bool(error_labels), error_labels, reasons


def check_access_is_oa(access_is_oa: Any) -> ValidationResult:
    """Validate the paper OA flag; missing fields are handled by eval()."""
    if access_is_oa is None:
        return BaseFieldValidation._fail("null", "value is null")
    if not isinstance(access_is_oa, str):
        return BaseFieldValidation._fail("wrong_type", "value must be a string")
    if access_is_oa == "":
        return BaseFieldValidation._fail("empty", "value cannot be empty string")
    if access_is_oa not in {"true", "false", "unknown"}:
        return BaseFieldValidation._fail(
            "unsupported_value", f"unsupported value '{access_is_oa}'"
        )
    return BaseFieldValidation._ok()


def check_access_oa_status(
    access_oa_status: Any, access_is_oa: Any = None
) -> ValidationResult:
    """Validate the paper OA status and its relationship to the OA flag."""
    if access_oa_status is None:
        return BaseFieldValidation._fail("null", "value is null")
    if not isinstance(access_oa_status, str):
        return BaseFieldValidation._fail("wrong_type", "value must be a string")
    # Empty status is allowed, but still subject to the OA flag constraint.
    if access_oa_status not in {"diamond", "gold", "green", "hybrid", "bronze", "closed", ""}:
        return BaseFieldValidation._fail(
            "unsupported_value", f"unsupported value '{access_oa_status}'"
        )
    if access_is_oa == "false" and access_oa_status != "closed":
        return BaseFieldValidation._fail(
            "oa_status_mismatch",
            "value must be 'closed' when access_is_oa='false'",
        )
    if access_is_oa == "true" and access_oa_status == "closed":
        return BaseFieldValidation._fail(
            "oa_status_mismatch",
            "value must not be 'closed' when access_is_oa='true'",
        )
    return BaseFieldValidation._ok()


def check_access_oa_url(access_oa_url: Any) -> ValidationResult:
    """Validate the single OA URL used by paper records."""
    if access_oa_url is None:
        return BaseFieldValidation._fail("null", "value is null")
    if not isinstance(access_oa_url, str):
        return BaseFieldValidation._fail("wrong_type", "value must be a string")
    if access_oa_url != "" and not _check_url(access_oa_url):
        return BaseFieldValidation._fail("invalid_url", "value must be an http(s) URL")
    return BaseFieldValidation._ok()


def check_access_xinghe_repository_content_length(access_xinghe_repository_content_length: Any) -> ValidationResult:
    if access_xinghe_repository_content_length is None:
        return BaseFieldValidation._ok()
    if (
        not isinstance(access_xinghe_repository_content_length, int)
        or isinstance(access_xinghe_repository_content_length, bool)
    ):
        return BaseFieldValidation._fail("wrong_type", "value must be an integer")
    if access_xinghe_repository_content_length < 0:
        return BaseFieldValidation._fail("out_of_range", "content length must be non-negative")
    return BaseFieldValidation._ok()


def check_access_xinghe_repository_content_type(access_xinghe_repository_content_type: Any) -> ValidationResult:
    if access_xinghe_repository_content_type is None:
        return BaseFieldValidation._fail("null", "value is null")
    if not isinstance(access_xinghe_repository_content_type, str):
        return BaseFieldValidation._fail("wrong_type", "value must be a string")
    if access_xinghe_repository_content_type != "" and access_xinghe_repository_content_type.lower() not in _MIME_TYPES:
        return BaseFieldValidation._fail("unsupported_value", "value must be a MIME type listed by mimetype.io")
    return BaseFieldValidation._ok()


def check_access_xinghe_repository_file_format(
    access_xinghe_repository_file_format: Any, has_fulltext: Any = None,
) -> ValidationResult:
    if access_xinghe_repository_file_format is None:
        return BaseFieldValidation._fail("null", "value is null")
    if not isinstance(access_xinghe_repository_file_format, str):
        return BaseFieldValidation._fail("wrong_type", "value must be a string")
    if access_xinghe_repository_file_format == "":
        if has_fulltext is True:
            return BaseFieldValidation._fail("empty", "value cannot be empty when access_xinghe_repository_has_fulltext=true")
        return BaseFieldValidation._ok()
    if access_xinghe_repository_file_format.lower() not in _FILE_FORMATS:
        return BaseFieldValidation._fail("unsupported_value", "value must be a supported file format or 'unknown'")
    return BaseFieldValidation._ok()


def check_access_xinghe_repository_file_type(
    access_xinghe_repository_file_type: Any, has_fulltext: Any = None,
) -> ValidationResult:
    if access_xinghe_repository_file_type is None:
        return BaseFieldValidation._fail("null", "value is null")
    if not isinstance(access_xinghe_repository_file_type, str):
        return BaseFieldValidation._fail("wrong_type", "value must be a string")
    if access_xinghe_repository_file_type == "":
        if has_fulltext is True:
            return BaseFieldValidation._fail("empty", "value cannot be empty when access_xinghe_repository_has_fulltext=true")
        return BaseFieldValidation._ok()
    if access_xinghe_repository_file_type not in {"paper", "ebook", "textbook", "patent", "report", "other"}:
        return BaseFieldValidation._fail(
            "unsupported_value", "value must be one of paper, ebook, textbook, patent, report or other",
        )
    return BaseFieldValidation._ok()


def check_access_xinghe_repository_is_broken(access_xinghe_repository_is_broken: Any) -> ValidationResult:
    if access_xinghe_repository_is_broken is None:
        return BaseFieldValidation._ok()
    if (
        not isinstance(access_xinghe_repository_is_broken, int)
        or isinstance(access_xinghe_repository_is_broken, bool)
    ):
        return BaseFieldValidation._fail("wrong_type", "value must be an integer")
    if access_xinghe_repository_is_broken not in (0, 1, 2, 3):
        return BaseFieldValidation._fail("unsupported_value", "value must be 0, 1, 2 or 3")
    return BaseFieldValidation._ok()


def check_access_xinghe_repository_obtain_timestamp(
    access_xinghe_repository_obtain_timestamp: Any,
) -> ValidationResult:
    if access_xinghe_repository_obtain_timestamp is None:
        return BaseFieldValidation._ok()
    if (
        not isinstance(access_xinghe_repository_obtain_timestamp, int)
        or isinstance(access_xinghe_repository_obtain_timestamp, bool)
    ):
        return BaseFieldValidation._fail("wrong_type", "value must be an integer timestamp in Unix seconds")
    return BaseFieldValidation._ok()


def check_access_xinghe_repository_origin_url(access_xinghe_repository_origin_url: Any) -> ValidationResult:
    if access_xinghe_repository_origin_url is None:
        return BaseFieldValidation._fail("null", "value is null")
    if not isinstance(access_xinghe_repository_origin_url, str):
        return BaseFieldValidation._fail("wrong_type", "value must be a string")
    if access_xinghe_repository_origin_url and not _check_url(access_xinghe_repository_origin_url):
        return BaseFieldValidation._fail("invalid_url", "value must be an http(s) URL when present")
    return BaseFieldValidation._ok()


def check_access_xinghe_repository_has_fulltext(has_fulltext: Any) -> ValidationResult:
    if has_fulltext is None:
        return BaseFieldValidation._fail("null", "value is null")
    if not isinstance(has_fulltext, bool):
        return BaseFieldValidation._fail("wrong_type", "value must be a boolean")
    return BaseFieldValidation._ok()


def check_access_xinghe_repository_sha256(sha256: Any, has_fulltext: Any) -> ValidationResult:
    if sha256 is not None and not isinstance(sha256, str):
        return BaseFieldValidation._fail("wrong_type", "value must be a string")
    return _check_shared_sha256(sha256, has_fulltext, label_nulls=True)


def check_access_xinghe_repository_page_cnt(
    access_xinghe_repository_page_cnt: Any, has_fulltext: Any = None,
) -> ValidationResult:
    if access_xinghe_repository_page_cnt is None:
        if has_fulltext is True:
            return BaseFieldValidation._fail("required", f"value is required when {_HAS_FULLTEXT}=true")
        return BaseFieldValidation._ok()
    if (
        not isinstance(access_xinghe_repository_page_cnt, int)
        or isinstance(access_xinghe_repository_page_cnt, bool)
    ):
        return BaseFieldValidation._fail("wrong_type", "value must be an integer")
    if access_xinghe_repository_page_cnt < 0:
        return BaseFieldValidation._fail("out_of_range", "page count must be non-negative")
    return BaseFieldValidation._ok()


def check_access_xinghe_repository_process_status(process_status: Any, has_fulltext: Any) -> ValidationResult:
    if process_status is None:
        if has_fulltext is True:
            return BaseFieldValidation._fail("required", f"value is required when {_HAS_FULLTEXT}=true")
        return BaseFieldValidation._ok()
    if not isinstance(process_status, int) or isinstance(process_status, bool):
        return BaseFieldValidation._fail("wrong_type", "value must be an integer")
    if process_status not in (0, 1):
        return BaseFieldValidation._fail("unsupported_value", "value must be 0 or 1")
    return BaseFieldValidation._ok()


def check_access_xinghe_repository_processed_path(
    access_xinghe_repository_processed_path: Any, access_xinghe_repository_process_status: Any = None,
) -> ValidationResult:
    if access_xinghe_repository_processed_path is None:
        return BaseFieldValidation._fail("null", "value is null")
    if not isinstance(access_xinghe_repository_processed_path, str):
        return BaseFieldValidation._fail("wrong_type", "value must be a string")
    status = access_xinghe_repository_process_status
    processed = status == "1" or (type(status) is int and status == 1)
    if processed and not access_xinghe_repository_processed_path.strip():
        return BaseFieldValidation._fail("required", "value is required when access_xinghe_repository_process_status=1")
    return BaseFieldValidation._ok()


def check_citation_count(citation_count: Any) -> ValidationResult:
    if citation_count is None:
        return BaseFieldValidation._ok()
    if not isinstance(citation_count, int) or isinstance(citation_count, bool):
        return BaseFieldValidation._fail("wrong_type", "value must be an integer")
    if citation_count < 0:
        return BaseFieldValidation._fail("out_of_range", "citation count must be non-negative")
    return BaseFieldValidation._ok()


def check_citation_normalized_percentile(citation_normalized_percentile: Any) -> ValidationResult:
    if citation_normalized_percentile is None:
        return BaseFieldValidation._ok()
    if not isinstance(citation_normalized_percentile, dict):
        return BaseFieldValidation._fail("wrong_type", "value must be an object")
    if "value" not in citation_normalized_percentile:
        return BaseFieldValidation._fail("missing_key", "missing key 'value'")
    value = citation_normalized_percentile["value"]
    if value is None:
        return BaseFieldValidation._fail("value.null", "percentile value is null")
    if not isinstance(value, (int, float, Decimal)) or isinstance(value, bool):
        return BaseFieldValidation._fail("value.wrong_type", "percentile value must be numeric")
    if (isinstance(value, Decimal) and not value.is_finite()) or not 0 <= value <= 1:
        return BaseFieldValidation._fail("value.out_of_range", "percentile value must be between 0 and 1")
    for key in ("is_in_top_1_percent", "is_in_top_10_percent"):
        if key not in citation_normalized_percentile:
            return BaseFieldValidation._fail("missing_key", f"missing key '{key}'")
        value = citation_normalized_percentile[key]
        if value is None:
            return BaseFieldValidation._fail(f"{key}.null", f"{key} is null")
        if not isinstance(value, bool):
            return BaseFieldValidation._fail(f"{key}.wrong_type", f"{key} must be a boolean")
    return BaseFieldValidation._ok()


def check_cited_by_percentile_year(cited_by_percentile_year: Any) -> ValidationResult:
    if cited_by_percentile_year is None:
        return BaseFieldValidation._ok()
    if not isinstance(cited_by_percentile_year, dict):
        return BaseFieldValidation._fail("wrong_type", "value must be an object")
    for key in ("min", "max"):
        if key not in cited_by_percentile_year:
            return BaseFieldValidation._fail("missing_key", f"missing key '{key}'")
        value = cited_by_percentile_year[key]
        if value is None:
            return BaseFieldValidation._fail(f"{key}.null", f"{key} is null")
        if not isinstance(value, int) or isinstance(value, bool):
            return BaseFieldValidation._fail(f"{key}.wrong_type", f"{key} must be an integer")
        if not 0 <= value <= 100:
            return BaseFieldValidation._fail(f"{key}.out_of_range", f"{key} must be between 0 and 100")
    if cited_by_percentile_year["min"] > cited_by_percentile_year["max"]:
        return BaseFieldValidation._fail("range_order", "min must not be greater than max")
    return BaseFieldValidation._ok()


def check_classifications(classifications: Any) -> ValidationResult:
    if classifications is None:
        return BaseFieldValidation._fail("null", "value is null")
    if not isinstance(classifications, dict):
        return BaseFieldValidation._fail("wrong_type", "value must be an object")
    return BaseFieldValidation._ok()


def check_concepts(concepts: Any) -> ValidationResult:
    if concepts is None:
        return BaseFieldValidation._fail("null", "value is null")
    if not isinstance(concepts, list):
        return BaseFieldValidation._fail("wrong_type", "value must be a list of objects")
    for idx, item in enumerate(concepts):
        if item is None:
            return BaseFieldValidation._fail("null", f"item[{idx}] is null")
        if not isinstance(item, dict):
            return BaseFieldValidation._fail("wrong_type", "value must be a list of objects")
    return BaseFieldValidation._ok()


def check_fields_of_study(fields_of_study: Any) -> ValidationResult:
    if fields_of_study is None:
        return BaseFieldValidation._fail("null", "value is null")
    if not isinstance(fields_of_study, list):
        return BaseFieldValidation._fail("wrong_type", "value must be a list of objects")
    for idx, item in enumerate(fields_of_study):
        if item is None:
            return BaseFieldValidation._fail("null", f"item[{idx}] is null")
        if not isinstance(item, dict):
            return BaseFieldValidation._fail("wrong_type", "value must be a list of objects")
    return BaseFieldValidation._ok()


def check_funding_information(funding_information: Any) -> ValidationResult:
    if funding_information is None:
        return BaseFieldValidation._fail("null", "value is null")
    if not isinstance(funding_information, list):
        return BaseFieldValidation._fail("wrong_type", "value must be a list of strings")
    for idx, item in enumerate(funding_information):
        if item is None:
            return BaseFieldValidation._fail("null", f"item[{idx}] is null")
        if not isinstance(item, str):
            return BaseFieldValidation._fail("wrong_type", "value must be a list of strings")
    return BaseFieldValidation._ok()


def check_fwci(fwci: Any) -> ValidationResult:
    if fwci is None:
        return BaseFieldValidation._ok()
    if isinstance(fwci, Decimal):
        finite = fwci.is_finite()
    elif isinstance(fwci, float):
        finite = isfinite(fwci)
    else:
        return BaseFieldValidation._fail("wrong_type", "value must be a floating-point or decimal number")
    if not finite or fwci < 0:
        return BaseFieldValidation._fail("out_of_range", "FWCI must be finite and non-negative")
    return BaseFieldValidation._ok()


def check_identifiers(identifiers: Any, doi: Any = None) -> ValidationResult:
    if identifiers is None:
        return BaseFieldValidation._fail("null", "value is null")
    if not isinstance(identifiers, dict):
        return BaseFieldValidation._fail("wrong_type", "value must be an object")
    if not identifiers and isinstance(doi, str) and doi.strip():
        return BaseFieldValidation._fail("required", "value must be non-empty when doi is present")
    return BaseFieldValidation._ok()


def check_indexed_in(indexed_in: Any) -> ValidationResult:
    if indexed_in is None:
        return BaseFieldValidation._fail("null", "value is null")
    if not isinstance(indexed_in, list):
        return BaseFieldValidation._fail("wrong_type", "value must be a list of strings")
    for idx, item in enumerate(indexed_in):
        if item is None:
            return BaseFieldValidation._fail("null", f"item[{idx}] is null")
        if not isinstance(item, str):
            return BaseFieldValidation._fail("wrong_type", "value must be a list of strings")
    return BaseFieldValidation._ok()


def check_influential_citation_count(influential_citation_count: Any) -> ValidationResult:
    if influential_citation_count is None:
        return BaseFieldValidation._ok()
    if not isinstance(influential_citation_count, int) or isinstance(influential_citation_count, bool):
        return BaseFieldValidation._fail("wrong_type", "value must be an integer")
    if influential_citation_count < 0:
        return BaseFieldValidation._fail("out_of_range", "influential citation count must be non-negative")
    return BaseFieldValidation._ok()


def check_keywords(keywords: Any) -> ValidationResult:
    if keywords is None:
        return BaseFieldValidation._fail("null", "value is null")
    if not isinstance(keywords, list):
        return BaseFieldValidation._fail("wrong_type", "value must be a list of strings")
    for idx, item in enumerate(keywords):
        if item is None:
            return BaseFieldValidation._fail("null", f"item[{idx}] is null")
        if not isinstance(item, str):
            return BaseFieldValidation._fail("wrong_type", "value must be a list of strings")
    return BaseFieldValidation._ok()


def check_primary_topic(primary_topic: Any) -> ValidationResult:
    if primary_topic is None:
        return BaseFieldValidation._fail("null", "value is null")
    if not isinstance(primary_topic, dict):
        return BaseFieldValidation._fail("wrong_type", "value must be an object")
    return BaseFieldValidation._ok()


def check_publication_publisher(publication_publisher: Any) -> ValidationResult:
    if publication_publisher is None:
        return BaseFieldValidation._fail("null", "value is null")
    if not isinstance(publication_publisher, list):
        return BaseFieldValidation._fail("wrong_type", "value must be a list of strings")
    for idx, item in enumerate(publication_publisher):
        if item is None:
            return BaseFieldValidation._fail("null", f"item[{idx}] is null")
        if not isinstance(item, str):
            return BaseFieldValidation._fail("wrong_type", "value must be a list of strings")
    return BaseFieldValidation._ok()


def _check_publication_venue_string(value: Any) -> ValidationResult:
    if value is None:
        return BaseFieldValidation._fail("null", "value is null")
    if not isinstance(value, str):
        return BaseFieldValidation._fail("wrong_type", "value must be a string")
    return BaseFieldValidation._ok()


def check_publication_venue_type(publication_venue_type: Any) -> ValidationResult:
    return _check_publication_venue_string(publication_venue_type)


def check_reference_count(reference_count: Any) -> ValidationResult:
    if reference_count is None:
        return BaseFieldValidation._ok()
    if not isinstance(reference_count, int) or isinstance(reference_count, bool):
        return BaseFieldValidation._fail("wrong_type", "value must be an integer")
    if reference_count < 0:
        return BaseFieldValidation._fail("out_of_range", "reference count must be non-negative")
    return BaseFieldValidation._ok()


def check_s2fieldsofstudy(s2fieldsofstudy: Any) -> ValidationResult:
    if s2fieldsofstudy is None:
        return BaseFieldValidation._fail("null", "value is null")
    if not isinstance(s2fieldsofstudy, list):
        return BaseFieldValidation._fail("wrong_type", "value must be a list of objects")
    for idx, item in enumerate(s2fieldsofstudy):
        if item is None:
            return BaseFieldValidation._fail("null", f"item[{idx}] is null")
        if not isinstance(item, dict):
            return BaseFieldValidation._fail("wrong_type", "value must be a list of objects")
    return BaseFieldValidation._ok()


def check_topics(topics: Any) -> ValidationResult:
    if topics is None:
        return BaseFieldValidation._fail("null", "value is null")
    if not isinstance(topics, list):
        return BaseFieldValidation._fail("wrong_type", "value must be a list of objects")
    for idx, item in enumerate(topics):
        if item is None:
            return BaseFieldValidation._fail("null", f"item[{idx}] is null")
        if not isinstance(item, dict):
            return BaseFieldValidation._fail("wrong_type", "value must be a list of objects")
    return BaseFieldValidation._ok()


def check_type(paper_type: Any) -> ValidationResult:
    if paper_type is None:
        return BaseFieldValidation._fail("null", "value is null")
    if not isinstance(paper_type, list):
        return BaseFieldValidation._fail("wrong_type", "value must be a list of strings")
    for idx, item in enumerate(paper_type):
        if item is None:
            return BaseFieldValidation._fail("null", f"item[{idx}] is null")
        if not isinstance(item, str):
            return BaseFieldValidation._fail("wrong_type", "value must be a list of strings")
    if any(item != item.lower() for item in paper_type):
        return BaseFieldValidation._fail("not_lowercase", "type elements must be lowercase")
    return BaseFieldValidation._ok()


def check_unique_id(unique_id: Any) -> ValidationResult:
    if unique_id is None:
        return BaseFieldValidation._fail("null", "value is null")
    if not isinstance(unique_id, str):
        return BaseFieldValidation._fail("wrong_type", "value must be a string")
    if not unique_id.strip():
        return BaseFieldValidation._fail("empty", "value must be a non-empty string")
    return BaseFieldValidation._ok()


@Model.rule_register("QUALITY_BAD_EFFECTIVENESS", ["xinghe", "quanliang"])
class RulePaperFieldValidation(BaseFieldValidation):
    _metric_info = {
        "category": "Rule-Based Metadata Quality Metrics",
        "quality_dimension": "EFFECTIVENESS",
        "metric_name": "RulePaperFieldValidation",
        "description": "Validate paper metadata fields using shared paper checks",
        "paper_title": "",
        "paper_url": "",
        "paper_authors": "",
        "evaluation_results": "",
    }

    field_validators = {
        "metadata_type": lambda record: check_metadata_type(record.get("metadata_type")),
        "metadata_quality_tag": lambda record: check_metadata_quality_tag(
            record.get("metadata_quality_tag"), record.get("title"),
            record.get("author"), record.get("abstract"),
        ),
        "doi": lambda record: check_doi(record.get("doi")),
        "title": lambda record: check_title(record.get("title")),
        "abstract": lambda record: check_abstract(record.get("abstract"), record.get("title")),
        "language": lambda record: check_language(record.get("language")),
        "author": lambda record: check_author(record.get("author")),
        "resources": lambda record: check_resources(record.get("resources")),
        "locations": lambda record: check_locations(record.get("locations")),
        "access_is_oa": lambda record: check_access_is_oa(
            record.get("access_is_oa"),
        ),
        "access_oa_status": lambda record: check_access_oa_status(
            record.get("access_oa_status"), record.get("access_is_oa"),
        ),
        "access_oa_url": lambda record: check_access_oa_url(record.get("access_oa_url")),
        "publication_published_date": lambda record: check_publication_published_date(
            record.get("publication_published_date")
        ),
        "publication_published_year": lambda record: check_publication_published_year(
            record.get("publication_published_year")
        ),
        "publication_venue_name": lambda record: _check_publication_venue_string(record.get("publication_venue_name")),
        "publication_venue_issn": lambda record: check_publication_venue_issn(
            record.get("publication_venue_issn"), label_nulls=True,
        ),
        "publication_venue_biblio_volume": lambda record: check_publication_venue_biblio_volume(
            record.get("publication_venue_biblio_volume")
        ),
        "publication_venue_biblio_issue": lambda record: check_publication_venue_biblio_issue(
            record.get("publication_venue_biblio_issue")
        ),
        "publication_venue_biblio_pages": lambda record: check_publication_venue_biblio_pages(
            record.get("publication_venue_biblio_pages")
        ),
        "publication_venue_name_unified": lambda record: check_publication_venue_name_unified(
            record.get("publication_venue_name_unified"),
            record.get("publication_venue_name"),
            record.get("publication_venue_issn"),
        ),
        "references": lambda record: check_references(record.get("references"), label_nulls=True),
        "related_works": lambda record: check_related_works(record.get("related_works"), label_nulls=True),
        "citations": lambda record: check_citations(record.get("citations"), label_nulls=True),
        "cited_by_api_url": lambda record: check_cited_by_api_url(record.get("cited_by_api_url")),
        _HAS_FULLTEXT: lambda record: check_access_xinghe_repository_has_fulltext(record.get(_HAS_FULLTEXT)),
        "access_xinghe_repository_sha256": lambda record: check_access_xinghe_repository_sha256(
            record.get("access_xinghe_repository_sha256"),
            record.get(_HAS_FULLTEXT, False),
        ),
        "access_xinghe_repository_origin_path": lambda record: check_access_xinghe_repository_origin_path(
            record.get("access_xinghe_repository_origin_path"),
            record.get(_HAS_FULLTEXT, False),
            label_nulls=True,
        ),
        "access_xinghe_repository_model_name": lambda record: check_access_xinghe_repository_model_name(
            record.get("access_xinghe_repository_model_name"),
            record.get("access_xinghe_repository_process_status"),
            label_nulls=True,
        ),
        "access_xinghe_repository_model_version": lambda record: check_access_xinghe_repository_model_version(
            record.get("access_xinghe_repository_model_version"),
            record.get("access_xinghe_repository_model_name"),
            record.get("access_xinghe_repository_process_status"),
            label_nulls=True,
        ),
        "primary_location": lambda record: check_primary_location(record.get("primary_location")),
        "best_oa_location": lambda record: check_best_oa_location(record.get("best_oa_location")),
        "access_xinghe_repository_content_length": lambda record: check_access_xinghe_repository_content_length(
            record.get("access_xinghe_repository_content_length"),
        ),
        "access_xinghe_repository_content_type": lambda record: check_access_xinghe_repository_content_type(
            record.get("access_xinghe_repository_content_type"),
        ),
        "access_xinghe_repository_file_format": lambda record: check_access_xinghe_repository_file_format(
            record.get("access_xinghe_repository_file_format"),
            record.get(_HAS_FULLTEXT, False),
        ),
        "access_xinghe_repository_file_type": lambda record: check_access_xinghe_repository_file_type(
            record.get("access_xinghe_repository_file_type"),
            record.get(_HAS_FULLTEXT, False),
        ),
        "access_xinghe_repository_is_broken": lambda record: check_access_xinghe_repository_is_broken(
            record.get("access_xinghe_repository_is_broken"),
        ),
        "access_xinghe_repository_obtain_timestamp": lambda record: check_access_xinghe_repository_obtain_timestamp(
            record.get("access_xinghe_repository_obtain_timestamp"),
        ),
        "access_xinghe_repository_origin_url": lambda record: check_access_xinghe_repository_origin_url(
            record.get("access_xinghe_repository_origin_url"),
        ),
        "access_xinghe_repository_page_cnt": lambda record: check_access_xinghe_repository_page_cnt(
            record.get("access_xinghe_repository_page_cnt"), record.get(_HAS_FULLTEXT, False),
        ),
        "access_xinghe_repository_process_status": lambda record: check_access_xinghe_repository_process_status(
            record.get("access_xinghe_repository_process_status"), record.get(_HAS_FULLTEXT, False),
        ),
        "access_xinghe_repository_processed_path": lambda record: check_access_xinghe_repository_processed_path(
            record.get("access_xinghe_repository_processed_path"), record.get("access_xinghe_repository_process_status"),
        ),
        "citation_count": lambda record: check_citation_count(record.get("citation_count")),
        "citation_normalized_percentile": lambda record: check_citation_normalized_percentile(
            record.get("citation_normalized_percentile"),
        ),
        "cited_by_percentile_year": lambda record: check_cited_by_percentile_year(
            record.get("cited_by_percentile_year"),
        ),
        "classifications": lambda record: check_classifications(record.get("classifications")),
        "concepts": lambda record: check_concepts(record.get("concepts")),
        "fieldsOfStudy": lambda record: check_fields_of_study(record.get("fieldsOfStudy")),
        "funding_information": lambda record: check_funding_information(record.get("funding_information")),
        "fwci": lambda record: check_fwci(record.get("fwci")),
        "identifiers": lambda record: check_identifiers(record.get("identifiers"), record.get("doi")),
        "indexed_in": lambda record: check_indexed_in(record.get("indexed_in")),
        "influential_citation_count": lambda record: check_influential_citation_count(
            record.get("influential_citation_count"),
        ),
        "keywords": lambda record: check_keywords(record.get("keywords")),
        "primary_topic": lambda record: check_primary_topic(record.get("primary_topic")),
        "publication_publisher": lambda record: check_publication_publisher(record.get("publication_publisher")),
        "publication_venue_type": lambda record: check_publication_venue_type(record.get("publication_venue_type")),
        "reference_count": lambda record: check_reference_count(record.get("reference_count")),
        "s2fieldsofstudy": lambda record: check_s2fieldsofstudy(record.get("s2fieldsofstudy")),
        "topics": lambda record: check_topics(record.get("topics")),
        "type": lambda record: check_type(record.get("type")),
        "unique_id": lambda record: check_unique_id(record.get("unique_id")),
    }

    _required_fields = []
    dynamic_config = EvaluatorRuleArgs(key_list=list(field_validators))
