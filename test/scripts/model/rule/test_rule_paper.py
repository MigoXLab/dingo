import json
from decimal import Decimal
from pathlib import Path

import pytest

from dingo.io.input import Data
from dingo.model.model import Model
from dingo.model.rule.scibase import base_check_paper, rule_paper, rule_quanliang
from dingo.model.rule.scibase.base_field_validation import BaseFieldValidation


def test_paper_reuses_checks_with_independent_mapping_and_config():
    paper = rule_paper.RulePaperFieldValidation
    quanliang = rule_quanliang.RuleQuanliangFieldValidation
    assert Model.get_rule_by_name(paper.__name__) is paper
    assert paper.__bases__ == (BaseFieldValidation,)
    assert quanliang.__bases__ == (BaseFieldValidation,)
    assert paper.eval is quanliang.eval
    assert paper.eval is BaseFieldValidation.eval
    assert quanliang.normalize_record.__func__ is BaseFieldValidation.normalize_record.__func__
    assert paper.field_validators is not quanliang.field_validators
    assert paper.dynamic_config is not quanliang.dynamic_config
    assert paper.dynamic_config.key_list is not quanliang.dynamic_config.key_list
    assert paper.dynamic_config.key_list == list(paper.field_validators)
    assert quanliang.dynamic_config.key_list == list(quanliang.field_validators)
    quanliang_only_fields = {
        "isbns", "isbn13", "contributors", "publication_pages", "grade_class", "grade", "supplementary_material",
    }
    assert quanliang_only_fields <= quanliang.field_validators.keys()
    assert quanliang_only_fields.isdisjoint(paper.field_validators)
    excluded_paper_fields = {
        "track_id", "access_license", "supplementary_material", "grade", "grade_class", "is_paratext", "references_unique_id",
    }
    assert excluded_paper_fields.isdisjoint(paper.field_validators)
    paper_overrides = {
        "check_abstract", "check_access_is_oa", "check_access_oa_status", "check_access_oa_url",
        "check_access_xinghe_repository_sha256", "check_author", "check_best_oa_location",
        "check_cited_by_api_url", "check_doi", "check_locations", "check_primary_location",
        "check_publication_venue_name_unified", "check_title",
    }
    for module in (rule_paper, rule_quanliang):
        for name, check in vars(module).items():
            if name.startswith("check_"):
                shared_check = getattr(base_check_paper, name, None)
                if module is rule_paper and (shared_check is None or name in paper_overrides):
                    assert check is not shared_check
                    assert check.__module__ == rule_paper.__name__
                    continue
                assert check is shared_check
                assert check.__module__ == base_check_paper.__name__

    data_path = Path(__file__).parents[3] / "data/scibase/rule_quanliang_cases.jsonl"
    for line in data_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        model = paper()
        model.dynamic_config = model.dynamic_config.model_copy(deep=True)
        model.dynamic_config.key_list = row["key_list"]
        result = model.eval(Data(**row["input"]))
        assert result.metric == "RulePaperFieldValidation"
        assert result.status is row["expected_status"], row["case"]
        assert result.label == row["expected_labels"], row["case"]
        assert (result.reason or []) == row["expected_reasons"], row["case"]


@pytest.mark.parametrize(
    "field, valid, invalid",
    [
        ("access_xinghe_repository_origin_url", "https://example.com/paper.pdf", 42),
        ("access_xinghe_repository_sha256", "", []),
        ("citation_count", 0, True),
        ("access_xinghe_repository_content_length", 2**40, "1099511627776"),
        ("access_xinghe_repository_obtain_timestamp", 1_700_000_000, "1700000000"),
        ("fwci", 1.0, 1),
        ("identifiers", {"openalex": "W42"}, []),
        ("fieldsOfStudy", [{}], [{}, "Physics"]),
        ("publication_venue_name", "", 42),
        ("type", [], ["article", 1]),
    ],
)
def test_paper_added_field_type_validation(field, valid, invalid):
    model = rule_paper.RulePaperFieldValidation()
    assert field in model.dynamic_config.key_list
    model.dynamic_config = model.dynamic_config.model_copy(update={"key_list": [field]})

    assert model.eval(Data(**{field: valid})).status is False
    assert model.eval(Data(**{field: invalid})).label == [f"{field}.wrong_type"]
    assert model.eval(Data()).label == [f"{field}.missing_field"]


@pytest.mark.parametrize("field", ["doi", "title", "abstract"])
@pytest.mark.parametrize("value, error", [("", None), ("   ", "empty"), (None, "null")])
def test_paper_text_fields_use_empty_string_for_empty_value(field, value, error):
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(update={"key_list": [field]})

    result = model.eval(Data(metadata_type="paper", **{field: value}))

    assert result.status is (error is not None)
    assert result.label == ([f"{field}.{error}"] if error else ["QUALITY_GOOD"])


@pytest.mark.parametrize("metadata", [{}, {"metadata_type": None}, {"metadata_type": "unknown"}, {"metadata_type": []}])
@pytest.mark.parametrize("doi, label", [
    (123, "doi.wrong_type"), ("bad-doi", "doi.format_invalid"), ("10.1016/example", "QUALITY_GOOD"),
])
def test_paper_doi_checks_value_without_metadata_type(metadata, doi, label):
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(update={"key_list": ["doi"]})

    assert model.eval(Data(doi=doi, **metadata)).label == [label]


def test_paper_labels_null_for_all_nonnullable_fields():
    nullable_fields = {
        "access_xinghe_repository_content_length",
        "access_xinghe_repository_is_broken", "access_xinghe_repository_obtain_timestamp",
        "access_xinghe_repository_page_cnt", "access_xinghe_repository_process_status", "best_oa_location",
        "citation_count", "citation_normalized_percentile", "cited_by_percentile_year", "fwci", "primary_location",
        "influential_citation_count", "publication_published_year", "reference_count",
    }
    model = rule_paper.RulePaperFieldValidation()
    result = model.eval(Data(**dict.fromkeys(model.field_validators)))

    assert result.label == [f"{field}.null" for field in model.field_validators if field not in nullable_fields]


@pytest.mark.parametrize("field, value, suffix", [
    ("author", [{"name": "Author", "orcid": None}], "null"),
    ("references", "[null]", "null"),
    ("publication_venue_issn", [None], "null"),
    ("keywords", ["physics", None], "null"),
    (
        "citation_normalized_percentile",
        {"value": 0.99, "is_in_top_1_percent": False, "is_in_top_10_percent": None},
        "is_in_top_10_percent.null",
    ),
    ("cited_by_percentile_year", {"min": 0, "max": None}, "max.null"),
])
def test_paper_labels_nested_nulls(field, value, suffix):
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(update={"key_list": [field]})
    result = model.eval(Data(**{field: value}, access_xinghe_repository_has_fulltext=True))

    assert result.label == [f"{field}.{suffix}"]


@pytest.mark.parametrize("field", ["primary_location", "best_oa_location"])
@pytest.mark.parametrize("source, error", [
    ({}, "missing_key"),
    ({"source": None}, None),
    ({"source": "{}"}, "wrong_type"),
    ({"source": []}, "wrong_type"),
    ({"source": dict.fromkeys((
        "id", "display_name", "issn_l", "issn", "is_oa", "is_in_doaj", "is_core",
        "host_organization", "host_organization_name", "host_organization_lineage",
        "host_organization_lineage_names", "type",
    ))}, None),
])
def test_paper_location_source_accepts_null_or_object(field, source, error):
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(update={"key_list": [field]})
    location = dict.fromkeys((
        "id", "landing_page_url", "pdf_url", "is_oa", "is_published", "raw_source_name",
        "raw_type", "provenance", "license", "license_id", "version", "is_accepted",
    ))
    location.update(source)

    result = model.eval(Data(**{field: location}))

    assert result.status is (error is not None)
    assert result.label == ([f"{field}.{error}"] if error else ["QUALITY_GOOD"])


@pytest.mark.parametrize("field", ["primary_location", "best_oa_location"])
@pytest.mark.parametrize("path, value, expected_type", [
    ("pdf_url", 123, "a string"),
    ("provenance", [], "a string"),
    ("is_oa", [], "a boolean"),
    ("is_accepted", 2, "a boolean"),
    ("source.publisher", False, "a string"),
    ("source.is_in_doaj", "true", "a boolean"),
    ("source.issn", ["1234-5678", 1], "a list of strings"),
])
def test_paper_checks_location_child_value_types(field, path, value, expected_type):
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(update={"key_list": [field]})
    location = dict.fromkeys((
        "id", "landing_page_url", "pdf_url", "is_oa", "is_published", "raw_source_name",
        "raw_type", "provenance", "license", "license_id", "version", "is_accepted",
    ))
    location.update(is_oa=0, is_published=True, is_accepted=1, source=dict.fromkeys((
        "id", "display_name", "issn_l", "issn", "is_oa", "is_in_doaj", "is_core",
        "host_organization", "host_organization_name", "host_organization_lineage",
        "host_organization_lineage_names", "type",
    )))
    location["source"].update(is_oa=1, issn=["1234-5678"])
    assert model.eval(Data(**{field: location})).label == ["QUALITY_GOOD"]
    if path.startswith("source."):
        location["source"][path.removeprefix("source.")] = value
    else:
        location[path] = value

    result = model.eval(Data(**{field: location}))

    assert result.label == [f"{field}.wrong_type"]
    assert result.reason == [f"{field}: {path} must be {expected_type}"]


@pytest.mark.parametrize("field", ["access_xinghe_repository_sha256", "access_xinghe_repository_origin_path"])
def test_paper_distinguishes_null_fulltext_flag_from_wrong_type(field):
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(update={"key_list": [field]})
    record = {field: "value"}

    assert model.eval(Data(**record)).label == ["QUALITY_GOOD"]
    assert model.eval(Data(**record, access_xinghe_repository_has_fulltext=[])).label == [f"{field}.wrong_type"]
    assert model.eval(Data(**record, access_xinghe_repository_has_fulltext=None)).label == [f"{field}.null"]


@pytest.mark.parametrize("field, value, error", [
    ("access_xinghe_repository_content_length", -1, "out_of_range"),
    ("access_xinghe_repository_content_length", None, None),
    ("access_xinghe_repository_content_type", "application/pdf", None),
    ("access_xinghe_repository_content_type", "Application/PDF", None),
    ("access_xinghe_repository_content_type", "application/unsupported-example", "unsupported_value"),
    ("access_xinghe_repository_content_type", "", None),
    ("access_xinghe_repository_content_type", "audio/vnd.wave", None),
    ("access_xinghe_repository_content_type", "audio/wav", None),
    ("access_xinghe_repository_content_type", "audio/wave", None),
    ("access_xinghe_repository_content_type", "audio/x-aiff", None),
    ("access_xinghe_repository_content_type", "audio/x-pn-wav", None),
    ("access_xinghe_repository_content_type", "audio/x-wav", None),
    ("cited_by_api_url", "", None),
    ("cited_by_api_url", "https://example.org/works?q=foo%20bar", None),
    ("cited_by_api_url", "http://a b", "invalid_url"),
    ("cited_by_api_url", "https://example.org/works?q=foo bar", "invalid_url"),
    ("cited_by_api_url", "https://example.org/works\t", "invalid_url"),
    ("access_xinghe_repository_file_format", "docx", None),
    ("access_xinghe_repository_file_format", "ogg", None),
    ("access_xinghe_repository_file_format", "html", None),
    ("access_xinghe_repository_file_format", "unknown", None),
    ("access_xinghe_repository_file_format", "not-a-file-format", "unsupported_value"),
    ("access_xinghe_repository_file_type", "textbook", None),
    ("access_xinghe_repository_file_type", "video", "unsupported_value"),
    ("access_xinghe_repository_is_broken", 3, None),
    ("access_xinghe_repository_is_broken", None, None),
    ("access_xinghe_repository_is_broken", 4, "unsupported_value"),
    ("access_xinghe_repository_is_broken", False, "wrong_type"),
    ("access_xinghe_repository_obtain_timestamp", None, None),
    ("access_xinghe_repository_obtain_timestamp", 1_700_000_000.0, "wrong_type"),
    ("access_xinghe_repository_obtain_timestamp", 1_700_000_000.125, "wrong_type"),
    ("access_xinghe_repository_obtain_timestamp", float("inf"), "wrong_type"),
    ("access_xinghe_repository_obtain_timestamp", True, "wrong_type"),
    ("access_xinghe_repository_origin_url", "", None),
    ("access_xinghe_repository_origin_url", "paper.pdf", "invalid_url"),
    ("access_xinghe_repository_page_cnt", None, None),
    ("access_xinghe_repository_page_cnt", -1, "out_of_range"),
    ("access_xinghe_repository_process_status", 0, None),
    ("access_xinghe_repository_process_status", 1, None),
    ("access_xinghe_repository_process_status", "1", "wrong_type"),
    ("access_xinghe_repository_process_status", True, "wrong_type"),
    ("access_xinghe_repository_process_status", 2, "unsupported_value"),
    ("citation_count", -1, "out_of_range"),
    ("citation_count", None, None),
    ("influential_citation_count", -1, "out_of_range"),
    ("influential_citation_count", None, None),
    ("reference_count", -1, "out_of_range"),
    ("reference_count", None, None),
    ("fwci", None, None),
    ("fwci", -0.1, "out_of_range"),
    ("fwci", float("nan"), "out_of_range"),
    ("fwci", Decimal("0.0000"), None),
    ("fwci", Decimal("0.3887"), None),
    ("fwci", Decimal("-0.0001"), "out_of_range"),
    ("fwci", Decimal("Infinity"), "out_of_range"),
    ("fwci", Decimal("sNaN"), "out_of_range"),
    ("fwci", "0.3887", "wrong_type"),
    ("citation_normalized_percentile", None, None),
    (
        "citation_normalized_percentile",
        {"value": 0.99962, "is_in_top_1_percent": True, "is_in_top_10_percent": True},
        None,
    ),
    ("citation_normalized_percentile", {"value": 0, "is_in_top_1_percent": False, "is_in_top_10_percent": False}, None),
    ("citation_normalized_percentile", {"value": 1.1}, "value.out_of_range"),
    ("citation_normalized_percentile", {"value": True}, "value.wrong_type"),
    ("citation_normalized_percentile", {"value": "0.0001"}, "value.wrong_type"),
    (
        "citation_normalized_percentile",
        {"value": 0.99, "is_in_top_1_percent": True, "is_in_top_10_percent": 1},
        "is_in_top_10_percent.wrong_type",
    ),
    ("cited_by_percentile_year", None, None),
    ("cited_by_percentile_year", {"min": 99, "max": 100}, None),
    ("cited_by_percentile_year", {"min": 0, "max": 0}, None),
    ("cited_by_percentile_year", {"min": 100, "max": 99}, "range_order"),
    ("cited_by_percentile_year", {"min": 0, "max": 101}, "max.out_of_range"),
    ("cited_by_percentile_year", {"min": "0"}, "min.wrong_type"),
    ("cited_by_percentile_year", {"min": 99.0, "max": 100}, "min.wrong_type"),
    ("cited_by_percentile_year", {"min": 0, "max": 99.5}, "max.wrong_type"),
    ("cited_by_percentile_year", {"min": 0, "max": True}, "max.wrong_type"),
    ("type", ["new-source-type"], None),
    ("type", ["Journal Article"], "not_lowercase"),
    ("unique_id", "", "empty"),
    ("unique_id", "  ", "empty"),
    ("publication_venue_type", "New Source Type", None),
    ("indexed_in", ["new-index"], None),
])
def test_paper_added_field_validity(field, value, error):
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(update={"key_list": [field]})

    assert model.eval(Data(**{field: value})).label == ([f"{field}.{error}"] if error else ["QUALITY_GOOD"])


@pytest.mark.parametrize("name", [
    "Y. Zhang", "LARS Y. NILSSON", "Turdiboyev, Y. Y.", "Sarah Y Michels", "島田 俊一",
    "小牧 昭夫", "王和明", "Smith, John, Jr.",
])
def test_paper_accepts_single_authors_with_ambiguous_name_patterns(name):
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(update={"key_list": ["author"]})

    assert model.eval(Data(author=[{"name": name, "orcid": ""}])).label == ["QUALITY_GOOD"]


@pytest.mark.parametrize("name", [
    "John Smith and Mary Lee", "Alice & Bob", "Alice; Bob", "Juan García y Ana López", "张三、李四",
    "张三和李四", "John Smith et al.", "John Smith, Mary Lee", "Smith, John, Lee, Mary",
])
def test_paper_still_detects_authors_combined_in_one_name(name):
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(update={"key_list": ["author"]})

    assert "author.multiple_names" in model.eval(Data(author=[{"name": name, "orcid": ""}])).label


def test_paper_publication_venue_name_uses_v2_source_mapping():
    source = "ACS ES&T water"
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(update={"key_list": ["publication_venue_name_unified"]})

    assert model.eval(Data(publication_venue_name=source, publication_venue_name_unified="ACS ES&T Water")).label == ["QUALITY_GOOD"]
    result = model.eval(Data(publication_venue_name=source, publication_venue_name_unified="ACS ES&amp;T Water"))
    assert result.label == ["publication_venue_name_unified.mismatch"]
    assert result.reason == ["publication_venue_name_unified: expected 'ACS ES&T Water'"]


@pytest.mark.parametrize("issns, expected", [
    ([" 2577-509x "], "Journal of Global Education and Research"),
    (["2375-9607", "2375-9615"], "International Interdisciplinary Business Economics Advancement Journal"),
    (["2375-9607", "2577-509X"], None),
    ([], None),
])
def test_paper_publication_venue_name_uses_v2_issn_mapping(issns, expected):
    source = "Journal of global education and research  |  Digital Commons - University of South Florida (University of South Florida)"
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(update={"key_list": ["publication_venue_name_unified"]})
    data = Data(publication_venue_name=source, publication_venue_issn=json.dumps(issns))

    data.publication_venue_name_unified = expected or source
    assert model.eval(data).label == ["QUALITY_GOOD"]
    if expected is None:
        data.publication_venue_name_unified = "Journal of Global Education and Research"
        assert model.eval(data).label == ["publication_venue_name_unified.mismatch"]


@pytest.mark.parametrize("value, expected_label", [
    (Decimal("0"), "QUALITY_GOOD"),
    (Decimal("0.0001"), "QUALITY_GOOD"),
    (Decimal("1"), "QUALITY_GOOD"),
    (Decimal("-0.0001"), "citation_normalized_percentile.value.out_of_range"),
    (Decimal("1.00000000000000000001"), "citation_normalized_percentile.value.out_of_range"),
    (Decimal("Infinity"), "citation_normalized_percentile.value.out_of_range"),
    (Decimal("sNaN"), "citation_normalized_percentile.value.out_of_range"),
])
def test_paper_citation_normalized_percentile_decimal(value, expected_label):
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(update={"key_list": ["citation_normalized_percentile"]})
    data = Data(citation_normalized_percentile={
        "value": value,
        "is_in_top_1_percent": False,
        "is_in_top_10_percent": False,
    })

    assert model.eval(data).label == [expected_label]


@pytest.mark.parametrize("field, values", [
    ("citation_normalized_percentile", {"value": 0.5, "is_in_top_1_percent": False, "is_in_top_10_percent": False}),
    ("cited_by_percentile_year", {"min": 25, "max": 50}),
])
def test_paper_percentile_objects_require_all_keys(field, values):
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(update={"key_list": [field]})

    assert model.eval(Data(**{field: {}})).label == [f"{field}.missing_key"]
    for key in values:
        incomplete = values.copy()
        del incomplete[key]
        result = model.eval(Data(**{field: incomplete}))
        assert result.label == [f"{field}.missing_key"]
        assert result.reason == [f"{field}: missing key '{key}'"]


@pytest.mark.parametrize("has_fulltext, expected_status", [
    (False, False), (0, False), ("false", False),
    (True, True), (1, True), ("true", True),
])
def test_paper_empty_fulltext_metadata(has_fulltext, expected_status):
    fields = [
        "access_xinghe_repository_content_type",
        "access_xinghe_repository_file_format",
        "access_xinghe_repository_file_type",
    ]
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(update={"key_list": fields})
    result = model.eval(Data(access_xinghe_repository_has_fulltext=has_fulltext, **dict.fromkeys(fields, "")))

    assert result.status is expected_status
    assert result.label == ([f"{field}.empty" for field in fields[1:]] if expected_status else ["QUALITY_GOOD"])


def test_paper_labels_missing_fulltext_flag():
    field = "access_xinghe_repository_has_fulltext"
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(update={
        "key_list": [field, "access_xinghe_repository_sha256"],
    })
    data = {"access_xinghe_repository_sha256": ""}

    assert model.eval(Data(**data)).label == [f"{field}.missing_field"]
    assert model.eval(Data(**data, **{field: False})).label == ["QUALITY_GOOD"]
    model.dynamic_config = model.dynamic_config.model_copy(update={"key_list": [field]})
    assert model.eval(Data(**{field: None})).label == [f"{field}.null"]
    assert model.eval(Data(**{field: "unknown"})).label == [f"{field}.wrong_type"]


@pytest.mark.parametrize("has_fulltext, expected_status", [(False, False), (True, True), (1, True)])
def test_paper_fulltext_requires_page_count_and_processing_status(has_fulltext, expected_status):
    fields = ["access_xinghe_repository_page_cnt", "access_xinghe_repository_process_status"]
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(update={"key_list": fields})
    data = Data(access_xinghe_repository_has_fulltext=has_fulltext, **dict.fromkeys(fields))

    result = model.eval(data)
    assert result.status is expected_status
    assert result.label == ([f"{field}.required" for field in fields] if expected_status else ["QUALITY_GOOD"])


@pytest.mark.parametrize("status, path, label", [
    (0, "", "QUALITY_GOOD"),
    (1, "s3://repository/paper", "QUALITY_GOOD"),
    (1, "", "access_xinghe_repository_processed_path.required"),
    ("1", " \t", "access_xinghe_repository_processed_path.required"),
])
def test_paper_processed_path_depends_on_process_status(status, path, label):
    model = rule_paper.RulePaperFieldValidation()
    field = "access_xinghe_repository_processed_path"
    model.dynamic_config = model.dynamic_config.model_copy(update={"key_list": [field]})

    record = Data(access_xinghe_repository_processed_path=path, access_xinghe_repository_process_status=status)
    assert model.eval(record).label == [label]


@pytest.mark.parametrize("identifiers, indexed_in", [
    ({"openalex": {"id": "W42"}, "doi": "10.1038/s41586-025-00001-0"}, ["openalex"]),
    ({"openalex": "W42"}, ["openalex", "arxiv"]),
    ({"DOI": "10.1038/s41586-025-00001-0"}, []),
    ({"doi": "https://doi.org/10.1038/s41586-025-00001-0"}, []),
])
def test_paper_identifiers_accepts_nonempty_objects_regardless_of_contents(identifiers, indexed_in):
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(update={"key_list": ["identifiers"]})

    result = model.eval(Data(identifiers=identifiers, indexed_in=indexed_in))
    assert result.status is False
    assert result.label == ["QUALITY_GOOD"]


@pytest.mark.parametrize("record, expected_label", [
    ({"identifiers": {}, "doi": ""}, "QUALITY_GOOD"),
    ({"identifiers": {}, "doi": None}, "QUALITY_GOOD"),
    ({"identifiers": {}, "doi": " \t"}, "QUALITY_GOOD"),
    ({"identifiers": {}, "doi": "10.1038/s41586-025-00001-0"}, "identifiers.required"),
    ({"identifiers": {"openalex": "W42"}, "doi": "10.1038/s41586-025-00001-0"}, "QUALITY_GOOD"),
])
def test_paper_identifiers_required_when_doi_is_present(record, expected_label):
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(update={"key_list": ["identifiers"]})

    assert model.eval(Data(**record)).label == [expected_label]


@pytest.mark.parametrize(
    "record, expected_label",
    [
        ({}, "missing_field"),
        ({"metadata_quality_tag": None}, "null"),
        ({"metadata_quality_tag": True}, "wrong_type"),
        ({"metadata_quality_tag": 1}, "wrong_type"),
        ({"metadata_quality_tag": []}, "wrong_type"),
        ({"metadata_quality_tag": {}}, "wrong_type"),
        ({"metadata_quality_tag": ""}, "empty"),
        ({"metadata_quality_tag": "High"}, "unsupported_value"),
        ({"metadata_quality_tag": " high "}, "unsupported_value"),
        ({"metadata_quality_tag": " "}, "unsupported_value"),
        ({"metadata_quality_tag": "invalid"}, "unsupported_value"),
    ],
)
def test_paper_metadata_quality_tag_basic_validation(record, expected_label):
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(deep=True)
    model.dynamic_config.key_list = ["metadata_quality_tag"]
    result = model.eval(Data(**record))
    assert result.status is True
    assert result.label == [f"metadata_quality_tag.{expected_label}"]
    assert len(result.reason) == 1


@pytest.mark.parametrize("tag", ["low", "medium", "high"])
@pytest.mark.parametrize(
    "record, expected_tag",
    [
        ({}, "low"),
        ({"title": None, "author": [{"name": "Alice", "orcid": ""}], "abstract": "Text"}, "low"),
        ({"title": "", "author": [{"name": "Alice", "orcid": ""}], "abstract": ""}, "low"),
        ({"title": " \t\n", "author": [{"name": "Alice", "orcid": ""}], "abstract": "Text"}, "low"),
        ({"title": "Title", "author": None, "abstract": "Text"}, "low"),
        ({"title": "Title", "author": "", "abstract": "Text"}, "low"),
        ({"title": "Title", "author": [], "abstract": "Text"}, "low"),
        ({"title": "Title", "author": "[]", "abstract": "Text"}, "low"),
        ({"title": "Title", "author": [{"name": "Alice", "orcid": ""}], "abstract": ""}, "medium"),
        ({"title": "Title", "author": [{"name": "Alice", "orcid": ""}], "abstract": None}, "medium"),
        ({"title": "Title", "author": [{"name": "Alice", "orcid": ""}]}, "medium"),
        ({"title": "Title", "author": [{"name": "Alice", "orcid": ""}], "abstract": " \t\n"}, "medium"),
        ({"title": "Title", "author": [{"name": "Alice", "orcid": ""}], "abstract": "Text"}, "high"),
        ({"title": "Title", "author": '[{"name": "Alice", "orcid": ""}]', "abstract": "Text"}, "high"),
    ],
)
def test_paper_metadata_quality_tag_completeness(record, expected_tag, tag):
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(deep=True)
    model.dynamic_config.key_list = ["metadata_quality_tag"]
    result = model.eval(Data(metadata_quality_tag=tag, **record))
    mismatch = tag != expected_tag
    assert result.status is mismatch
    assert result.label == (
        ["metadata_quality_tag.quality_tag_mismatch"] if mismatch else ["QUALITY_GOOD"]
    )
    if mismatch:
        assert result.reason == [
            f"metadata_quality_tag: value must be '{expected_tag}' based on title, author and abstract completeness",
        ]


def test_paper_metadata_quality_tag_only_runs_when_selected():
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(deep=True)
    model.dynamic_config.key_list = ["access_is_oa"]
    result = model.eval(Data(access_is_oa="true", metadata_quality_tag="invalid"))
    assert result.status is False
    assert "metadata_quality_tag" in rule_paper.RulePaperFieldValidation.dynamic_config.key_list
    assert "metadata_quality_tag" not in rule_quanliang.RuleQuanliangFieldValidation.field_validators
    assert rule_paper.check_metadata_quality_tag("low") == (False, [], [])


@pytest.mark.parametrize(
    "record, expected_label",
    [
        ({}, "missing_field"),
        ({"access_is_oa": None}, "null"),
        ({"access_is_oa": True}, "wrong_type"),
        ({"access_is_oa": False}, "wrong_type"),
        ({"access_is_oa": 1}, "wrong_type"),
        ({"access_is_oa": []}, "wrong_type"),
        ({"access_is_oa": {}}, "wrong_type"),
        ({"access_is_oa": ""}, "empty"),
        ({"access_is_oa": "True"}, "unsupported_value"),
        ({"access_is_oa": " true "}, "unsupported_value"),
        ({"access_is_oa": " "}, "unsupported_value"),
        ({"access_is_oa": "invalid"}, "unsupported_value"),
        ({"access_is_oa": "true"}, None),
        ({"access_is_oa": "false"}, None),
        ({"access_is_oa": "unknown"}, None),
    ],
)
@pytest.mark.parametrize(
    "metadata",
    [{}, {"metadata_type": "paper"}, {"metadata_type": "ebook"}, {"metadata_type": []}],
)
def test_paper_access_is_oa_basic_validation(record, expected_label, metadata):
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(deep=True)
    model.dynamic_config.key_list = ["access_is_oa"]
    result = model.eval(Data(**metadata, **record))
    assert result.status is (expected_label is not None)
    assert result.label == (
        [f"access_is_oa.{expected_label}"] if expected_label else ["QUALITY_GOOD"]
    )
    if expected_label:
        assert len(result.reason) == 1


@pytest.mark.parametrize("oa_flag", ["true", "false", "unknown"])
def test_paper_access_is_oa_is_independent_of_related_fields(oa_flag):
    record = {
        "metadata_type": "paper",
        "access_is_oa": oa_flag,
        "access_oa_status": "closed" if oa_flag == "true" else "gold",
        "access_oa_url": [] if oa_flag == "true" else ["https://example.com/paper.pdf"],
        "access_license": "cc-by",
    }
    assert rule_paper.RulePaperFieldValidation.field_validators["access_is_oa"](record) == (False, [], [])
    assert rule_quanliang.RuleQuanliangFieldValidation.field_validators["access_is_oa"](record)[0] is True


@pytest.mark.parametrize(
    "record, expected_label",
    [
        ({}, "missing_field"),
        ({"access_oa_status": None}, "null"),
        ({"access_oa_status": True}, "wrong_type"),
        ({"access_oa_status": 1}, "wrong_type"),
        ({"access_oa_status": []}, "wrong_type"),
        ({"access_oa_status": {}}, "wrong_type"),
        ({"access_oa_status": "Gold"}, "unsupported_value"),
        ({"access_oa_status": " gold "}, "unsupported_value"),
        ({"access_oa_status": " "}, "unsupported_value"),
        ({"access_oa_status": "unknown"}, "unsupported_value"),
    ],
)
def test_paper_access_oa_status_basic_validation(record, expected_label):
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(deep=True)
    model.dynamic_config.key_list = ["access_oa_status"]
    result = model.eval(Data(access_is_oa="false", **record))
    assert result.status is True
    assert result.label == [f"access_oa_status.{expected_label}"]
    assert len(result.reason) == 1


@pytest.mark.parametrize("status", ["diamond", "gold", "green", "hybrid", "bronze", "closed", ""])
@pytest.mark.parametrize("oa_flag", ["true", "false", "unknown", None, True, False, "invalid", []])
def test_paper_access_oa_status_consistency(status, oa_flag):
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(deep=True)
    model.dynamic_config.key_list = ["access_oa_status"]
    result = model.eval(Data(access_oa_status=status, access_is_oa=oa_flag))
    mismatch = (oa_flag == "false" and status != "closed") or (oa_flag == "true" and status == "closed")
    assert result.status is mismatch
    assert result.label == (
        ["access_oa_status.oa_status_mismatch"] if mismatch else ["QUALITY_GOOD"]
    )
    # Quanliang retains its independent basic status validator.
    assert rule_quanliang.RuleQuanliangFieldValidation.field_validators["access_oa_status"](
        {"access_oa_status": status, "access_is_oa": oa_flag}
    ) == (False, [], [])


@pytest.mark.parametrize("author", [[], "[]"])
def test_paper_author_allows_empty_list(author):
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(update={"key_list": ["author"]})

    assert model.eval(Data(author=author)).label == ["QUALITY_GOOD"]
    assert model.eval(Data(author=[{"name": "", "orcid": ""}])).label == ["author.empty_name"]
    assert rule_quanliang.check_author([])[1] == ["empty"]


@pytest.mark.parametrize("record, label", [
    ({}, "access_oa_url.missing_field"),
    ({"access_oa_url": None}, "access_oa_url.null"),
    ({"access_oa_url": []}, "access_oa_url.wrong_type"),
    ({"access_oa_url": ["https://example.com/paper"]}, "access_oa_url.wrong_type"),
    ({"access_oa_url": "//example.com/paper"}, "access_oa_url.invalid_url"),
    ({"access_oa_url": " "}, "access_oa_url.invalid_url"),
    ({"access_oa_url": ""}, "QUALITY_GOOD"),
    ({"access_oa_url": "https://example.com/paper"}, "QUALITY_GOOD"),
])
def test_paper_access_oa_url_accepts_single_url_or_empty_string(record, label):
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(update={"key_list": ["access_oa_url"]})

    assert model.eval(Data(**record)).label == [label]
    assert rule_quanliang.check_access_oa_url(["https://example.com/paper"]) == (False, [], [])


PAPER_RESOURCE_KEYS = (
    "resource_original_url", "resource_download_url", "resource_name", "resource_path",
    "resource_type", "resource_download_status",
)


def _paper_resource():
    return {
        "resource_original_url": "https://example.com/resource",
        "resource_download_url": "",
        "resource_name": "Resource",
        "resource_path": "",
        "resource_type": ["other"],
        "resource_download_status": "pending",
    }


@pytest.mark.parametrize(
    "record, expected_label",
    [
        ({}, "missing_field"),
        ({"resources": None}, "null"),
        ({"resources": "[]"}, "wrong_type"),
        ({"resources": {}}, "wrong_type"),
        ({"resources": ()}, "wrong_type"),
        ({"resources": False}, "wrong_type"),
        ({"resources": 1}, "wrong_type"),
        ({"resources": [None]}, "null"),
        ({"resources": [""]}, "wrong_type"),
        ({"resources": [[]]}, "wrong_type"),
    ],
)
def test_paper_resources_basic_validation(record, expected_label):
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(deep=True)
    model.dynamic_config.key_list = ["resources"]
    result = model.eval(Data(**record))
    assert result.status is True
    assert result.label == [f"resources.{expected_label}"]
    assert len(result.reason) == 1


@pytest.mark.parametrize("missing_key", PAPER_RESOURCE_KEYS)
def test_paper_resources_requires_each_key(missing_key):
    incomplete = _paper_resource()
    del incomplete[missing_key]
    assert rule_paper.check_resources([_paper_resource(), incomplete]) == (
        True, ["missing_key"], [f"item[1] missing key '{missing_key}'"],
    )


@pytest.mark.parametrize("key", [key for key in PAPER_RESOURCE_KEYS if key != "resource_type"])
@pytest.mark.parametrize("value", [None, True, 1, [], {}])
def test_paper_resources_string_field_types(key, value):
    resource = {**_paper_resource(), key: value}
    label = "null" if value is None else "wrong_type"
    reason = "is null" if value is None else "must be a string"
    assert rule_paper.check_resources([resource]) == (
        True, [f"{key}.{label}"], [f"item[0].{key} {reason}"],
    )


@pytest.mark.parametrize("value", [None, "code", True, 1, {}, (), [None], [1], [True], [{}], [[]], ["code", 1]])
def test_paper_resources_resource_type_requires_list_of_strings(value):
    resource = {**_paper_resource(), "resource_type": value}
    if value is None:
        label, reason = "null", "resource_type is null"
    elif value == [None]:
        label, reason = "null", "resource_type[0] is null"
    else:
        label, reason = "wrong_type", "resource_type must be a list of strings"
    assert rule_paper.check_resources([resource]) == (
        True, [f"resource_type.{label}"], [f"item[0].{reason}"],
    )


@pytest.mark.parametrize("value, expected_labels", [
    ([], ["empty"]),
    ([""], ["unsupported_value"]),
    (["data"], ["unsupported_value"]),
    ([" code "], ["unsupported_value"]),
    (["CODE"], ["not_lowercase", "unsupported_value"]),
    (["Dataset"], ["not_lowercase", "unsupported_value"]),
    (["code", "code"], ["duplicate"]),
    (["other", "other"], ["duplicate"]),
    (["other", "code"], ["other_conflict"]),
    (["dataset", "other"], ["other_conflict"]),
    (["supplementary_material", "other"], ["other_conflict"]),
    (["model", "other"], ["other_conflict"]),
    (["code", "dataset", "other"], ["other_conflict"]),
    (["CODE", "other", "code", "code"], ["not_lowercase", "unsupported_value", "duplicate", "other_conflict"]),
])
def test_paper_resources_resource_type_rejects_invalid_values(value, expected_labels):
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(deep=True)
    model.dynamic_config.key_list = ["resources"]
    result = model.eval(Data(resources=[_paper_resource(), {**_paper_resource(), "resource_type": value}]))
    assert result.status is True
    assert result.label == [f"resources.resource_type.{label}" for label in expected_labels]
    assert len(result.reason) == len(expected_labels)
    assert all(reason.startswith("resources: item[1].resource_type") for reason in result.reason)


@pytest.mark.parametrize("value", [
    ["code"], ["dataset"], ["supplementary_material"], ["other"],
    ["model"], ["notebook"], ["runtime_environment"], ["experimental_workflow"],
    ["documentation"], ["source_data"],
    ["code", "dataset"], ["code", "supplementary_material"], ["dataset", "supplementary_material"],
    ["code", "dataset", "supplementary_material"], ["supplementary_material", "dataset", "code"],
])
def test_paper_resources_resource_type_allows_explicit_cross_types(value):
    assert rule_paper.check_resources([{**_paper_resource(), "resource_type": value}]) == (False, [], [])


@pytest.mark.parametrize("resources", [
    [],
    [_paper_resource()],
    [{**_paper_resource(), "extra": "allowed"}],
    [{**_paper_resource(), "resource_path": "/data/resource", "resource_download_status": "downloaded"}],
    [{**_paper_resource(), "resource_path": "/data/resource", "resource_download_status": "partial"}],
    [{**_paper_resource(), "resource_download_status": "failed"}],
    [_paper_resource(), {**_paper_resource(), "resource_type": ["code", "dataset"]}],
])
def test_paper_resources_valid_values(resources):
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(deep=True)
    model.dynamic_config.key_list = ["resources"]
    result = model.eval(Data(resources=resources))
    assert result.status is False
    assert result.label == ["QUALITY_GOOD"]


@pytest.mark.parametrize("key", ["resource_original_url", "resource_name", "resource_download_status"])
@pytest.mark.parametrize("value", ["", " ", "\t\n", "\u00a0"])
def test_paper_resources_required_strings_reject_empty_and_whitespace(key, value):
    result = rule_paper.check_resources([{**_paper_resource(), key: value}])
    assert result[0] is True
    assert result[1] == [f"{key}.empty"]


@pytest.mark.parametrize("field", ["resource_original_url", "resource_download_url"])
@pytest.mark.parametrize("value", [
    "https://example.com/resource?x=1&y=2#part", "http://localhost:8080/resource", "HTTPS://example.com",
    "https://[::1]:8080/resource", "https://example.com/a%20b", "https://example.com/a b",
    "https://example.com/a%zz",
])
def test_paper_resources_url_fields_accept_absolute_urls(field, value):
    assert rule_paper.check_resources([{**_paper_resource(), field: value}]) == (False, [], [])


@pytest.mark.parametrize("field", ["resource_original_url", "resource_download_url"])
@pytest.mark.parametrize("value", [
    "resource/file", "/resource/file", "//example.com/resource", "example.com", "https:/example.com",
    "https://", "ftp://example.com/file", "file:///data/resource", "file:relative/file",
    "mailto:alice@example.com", " https://example.com", "https://exa mple.com", "https://exa\nmple.com", "https://[::1",
])
def test_paper_resources_url_fields_reject_invalid_urls(field, value):
    assert rule_paper.check_resources([{**_paper_resource(), field: value}]) == (
        True, [f"{field}.invalid_url"], [f"item[0].{field} must be an http(s) URL"],
    )


def test_paper_resources_legacy_url_does_not_replace_original_url():
    resource = _paper_resource()
    resource["resource_url"] = resource.pop("resource_original_url")
    assert rule_paper.check_resources([resource]) == (
        True, ["missing_key"], ["item[0] missing key 'resource_original_url'"],
    )


@pytest.mark.parametrize("value", ["Resource", " Resource ", "资源名称"])
def test_paper_resources_resource_name_accepts_non_whitespace(value):
    assert rule_paper.check_resources([{**_paper_resource(), "resource_name": value}]) == (False, [], [])


@pytest.mark.parametrize("status", ["pending", "downloaded", "partial", "failed"])
@pytest.mark.parametrize("path", ["", " ", "\t\n", "/data/resource"])
def test_paper_resources_status_path_consistency(status, path):
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(deep=True)
    model.dynamic_config.key_list = ["resources"]
    result = model.eval(Data(resources=[{**_paper_resource(), "resource_download_status": status, "resource_path": path}]))
    labels = []
    if status in ("downloaded", "partial") and not path.strip():
        labels.append("resources.resource_path.empty_when_downloading")
    elif status in ("pending", "failed") and path != "":
        labels.append("resources.resource_path.unempty_when_undownloading")
    assert result.status is bool(labels)
    assert result.label == (labels or ["QUALITY_GOOD"])


@pytest.mark.parametrize("value, expected_labels", [
    ("Downloaded", ["not_lowercase", "unsupported_value"]),
    ("PENDING", ["not_lowercase", "unsupported_value"]),
    (" downloaded ", ["unsupported_value"]),
    ("complete", ["unsupported_value"]),
])
def test_paper_resources_resource_download_status_enum(value, expected_labels):
    result = rule_paper.check_resources([{**_paper_resource(), "resource_download_status": value}])
    assert result[0] is True
    assert result[1] == [f"resource_download_status.{label}" for label in expected_labels]


@pytest.mark.parametrize("path", [None, 1, False, [], {}])
def test_paper_resources_downloaded_requires_string_path(path):
    result = rule_paper.check_resources([{**_paper_resource(), "resource_path": path, "resource_download_status": "downloaded"}])
    assert result[1] == ["resource_path.null" if path is None else "resource_path.wrong_type"]


def test_paper_resources_downloaded_reports_missing_path():
    resource = {**_paper_resource(), "resource_download_status": "downloaded"}
    del resource["resource_path"]
    result = rule_paper.check_resources([
        {**_paper_resource(), "resource_download_status": "downloaded", "resource_path": "/data/resource"}, resource,
    ])
    assert result[1] == ["missing_key"]
    assert all(reason.startswith("item[1]") for reason in result[2])


def test_paper_resources_collects_errors_across_items_and_fields():
    resource = {**_paper_resource(), "resource_name": None, "resource_type": [1]}
    del resource["resource_path"]
    assert rule_paper.check_resources([_paper_resource(), resource, None]) == (
        True, ["resource_name.null", "missing_key", "resource_type.wrong_type", "null"],
        [
            "item[1].resource_name is null",
            "item[1] missing key 'resource_path'",
            "item[1].resource_type must be a list of strings",
            "item[2] is null",
        ],
    )
    assert rule_paper.check_resources([{}]) == (
        True, ["missing_key"] * len(PAPER_RESOURCE_KEYS),
        [f"item[0] missing key '{key}'" for key in PAPER_RESOURCE_KEYS],
    )


def test_paper_resources_only_runs_when_selected():
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(deep=True)
    model.dynamic_config.key_list = ["access_is_oa"]
    result = model.eval(Data(access_is_oa="true", resources=None))
    assert result.status is False
    assert "resources" in rule_paper.RulePaperFieldValidation.dynamic_config.key_list
    assert "resources" not in rule_quanliang.RuleQuanliangFieldValidation.field_validators


PAPER_LOCATION_KEYS = (
    "license", "is_oa", "pdf_url", "landing_page_url", "source_url",
    "origin_url", "source", "version", "is_published", "is_accepted", "meta_db_name",
)

PAPER_LOCATION_URL_KEYS = ("pdf_url", "landing_page_url", "source_url", "origin_url")


PAPER_SOURCE_KEYS = (
    "id", "display_name", "issn_l", "issn", "is_oa", "is_in_doaj", "is_core",
    "listed_in", "type", "host_organization", "host_organization_name",
    "host_organization_lineage", "host_organization_lineage_names",
)


def _paper_location():
    return {
        "license": "", "is_oa": "unknown",
        "pdf_url": "https://example.com/paper.pdf", "landing_page_url": "", "source_url": "", "origin_url": "",
        "source": {
            "id": "https://openalex.org/S123", "display_name": "Repository", "issn_l": None, "issn": None,
            "is_oa": True, "is_in_doaj": False, "is_core": False, "listed_in": [], "type": "repository",
            "host_organization": None, "host_organization_name": None,
            "host_organization_lineage": [], "host_organization_lineage_names": [],
        },
        "version": "publishedVersion", "is_published": True, "is_accepted": True, "meta_db_name": "OpenAlex",
    }


@pytest.mark.parametrize(
    "record, expected_label",
    [
        ({}, "missing_field"),
        ({"locations": None}, "null"),
        ({"locations": ""}, "wrong_type"),
        ({"locations": {}}, "wrong_type"),
        ({"locations": ()}, "wrong_type"),
        ({"locations": False}, "wrong_type"),
        ({"locations": [None]}, "null"),
        ({"locations": [""]}, "wrong_type"),
        ({"locations": [[]]}, "wrong_type"),
        ({"locations": [{}]}, "empty"),
    ],
)
def test_paper_locations_basic_validation(record, expected_label):
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(deep=True)
    model.dynamic_config.key_list = ["locations"]
    result = model.eval(Data(**record))
    assert result.status is True
    assert result.label == [f"locations.{expected_label}"]
    assert len(result.reason) == 1


@pytest.mark.parametrize("missing_key", PAPER_LOCATION_KEYS)
def test_paper_locations_requires_each_key(missing_key):
    location = {**_paper_location(), "license": "", "is_oa": "unknown"}
    incomplete = dict(location)
    del incomplete[missing_key]
    if missing_key == "version":
        incomplete.update(is_published=False, is_accepted=False)
    assert rule_paper.check_locations([location, incomplete]) == (
        True, ["missing_key"], [f"item[1] missing key '{missing_key}'"],
    )


@pytest.mark.parametrize("bad_item, expected_label", [(None, "null"), ({}, "empty")])
def test_paper_locations_checks_later_items(bad_item, expected_label):
    location = {**_paper_location(), "license": "", "is_oa": "unknown"}
    result = rule_paper.check_locations([location, bad_item])
    assert result[0] is True
    assert result[1] == [expected_label]
    assert "item[1]" in result[2][0]


@pytest.mark.parametrize("locations", [[],
    [{**_paper_location(), "license": "", "is_oa": "true"}],
    [{**_paper_location(), "is_oa": "false"}],
    [{**_paper_location(), "license": "", "is_oa": "unknown", "extra": "allowed"}],
    [{**_paper_location(), "source": None}],
])
def test_paper_locations_valid_structure(locations):
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(deep=True)
    model.dynamic_config.key_list = ["locations"]
    for value in (locations, json.dumps(locations)):
        result = model.eval(Data(locations=value))
        assert result.status is False
        assert result.label == ["QUALITY_GOOD"]


def test_paper_locations_and_quanliang_locations_are_independent():
    quanliang_location = {"type": "download", "url": "https://example.com/a.pdf",
        "license": "cc-by", "is_oa": "true"}
    assert rule_quanliang.check_locations([quanliang_location]) == (False, [], [])
    assert rule_paper.check_locations([quanliang_location])[1] == ["missing_key"] * 9
    assert rule_paper.check_locations(
        [{**_paper_location(), "license": "", "is_oa": "true"}]
    ) == (False, [], [])
    assert rule_quanliang.check_locations([dict.fromkeys(PAPER_LOCATION_KEYS)])[1] == ["missing_key"]


@pytest.mark.parametrize("field", PAPER_LOCATION_URL_KEYS)
def test_paper_locations_each_url_can_be_the_only_nonempty_url(field):
    location = {**_paper_location(), **dict.fromkeys(PAPER_LOCATION_URL_KEYS, "")}
    assert rule_paper.check_locations([location])[1] == ["urls.empty"]

    location[field] = "https://example.com/paper"
    assert rule_paper.check_locations([location]) == (False, [], [])


@pytest.mark.parametrize("field", PAPER_LOCATION_URL_KEYS)
@pytest.mark.parametrize("value, label", [(None, "null"), ([], "wrong_type"), ("/relative", "invalid_url"), (" ", "invalid_url")])
def test_paper_locations_checks_each_url_value(field, value, label):
    location = {**_paper_location(), field: value}
    assert rule_paper.check_locations([location])[1] == [f"{field}.{label}"]


@pytest.mark.parametrize("value, label", [(None, "null"), (False, "wrong_type"), ("", "empty"), (" \t", "empty")])
def test_paper_locations_requires_nonempty_metadata_source_name(value, label):
    location = {**_paper_location(), "meta_db_name": value}
    assert rule_paper.check_locations([location])[1] == [f"meta_db_name.{label}"]


@pytest.mark.parametrize("is_oa", [None, "", "True", " true ", "invalid", True, False, 1, [], {}])
def test_paper_locations_is_oa_rejects_invalid_values(is_oa):
    valid = {**_paper_location(), "license": "", "is_oa": "true"}
    invalid = {**valid, "is_oa": is_oa}
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(deep=True)
    model.dynamic_config.key_list = ["locations"]
    result = model.eval(Data(locations=[valid, invalid]))
    assert result.status is True
    if is_oa is None:
        error, reason = "null", "is_oa is null"
    elif not isinstance(is_oa, str):
        error, reason = "wrong_type", "is_oa must be a string"
    elif is_oa == "":
        error, reason = "empty", "is_oa cannot be an empty string"
    else:
        error = "unsupported_value"
        reason = "is_oa must be one of 'true', 'false' or 'unknown'"
    assert result.label == [f"locations.is_oa.{error}"]
    assert result.reason == [
        f"locations: item[1].{reason}",
    ]


def test_paper_locations_collects_errors_across_items_and_keys():
    valid = {**_paper_location(), "license": "", "is_oa": "true"}
    incomplete = {**valid, "is_oa": "invalid"}
    del incomplete["license"]
    del incomplete["pdf_url"]
    missing_is_oa = dict(valid)
    del missing_is_oa["is_oa"]
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(deep=True)
    model.dynamic_config.key_list = ["locations"]
    result = model.eval(Data(locations=[{}, incomplete, None, missing_is_oa, valid]))
    assert result.status is True
    assert result.label == [
        "locations.empty", "locations.missing_key", "locations.is_oa.unsupported_value",
        "locations.missing_key", "locations.null", "locations.missing_key",
    ]
    assert result.reason == [
        "locations: item[0] cannot be an empty object",
        "locations: item[1] missing key 'license'",
        "locations: item[1].is_oa must be one of 'true', 'false' or 'unknown'",
        "locations: item[1] missing key 'pdf_url'",
        "locations: item[2] is null",
        "locations: item[3] missing key 'is_oa'",
    ]


def test_paper_locations_reports_all_missing_keys_without_checking_absent_values():
    result = rule_paper.check_locations([{"locations.license": ""}])
    assert result == (
        True, ["missing_key"] * len(PAPER_LOCATION_KEYS),
        [f"item[0] missing key '{key}'" for key in PAPER_LOCATION_KEYS],
    )


@pytest.mark.parametrize("license_value", [
    "cc-by", "cc-by-nc", "cc-by-sa", "cc-by-nd", "cc-by-nc-sa", "cc-by-nc-nd",
    "other-oa", "cc0", "", "public-domain", "publisher-specific-oa", "publisher-specific",
    "wiley-specific", "elsevier-specific", "oup-specific", "acs-specific", "rsc-specific",
    "iop-specific", "unspecified-oa", "implied-oa", "nonexclusive-distrib", "gpl-v1",
    "gpl-v2", "gpl-v3", "mit", "apache-2-0", "isc", "ogl-c", "pd",
])
def test_paper_locations_license_accepts_supported_values(license_value):
    location = {**_paper_location(), "license": license_value, "is_oa": "unknown"}
    assert rule_paper.check_locations([location]) == (False, [], [])


@pytest.mark.parametrize("license_value", [None, True, 1, [], {}, "CC-BY", "cc-by ", "apache-2-0 ", "invalid"])
def test_paper_locations_license_errors_accumulate_with_other_errors(license_value):
    location = {**_paper_location(), "license": license_value, "is_oa": "invalid"}
    del location["pdf_url"]
    result = rule_paper.check_locations([location, location])
    if license_value is None:
        error, reason = "null", "license is null"
    elif isinstance(license_value, str):
        error = "unsupported_value"
        reason = "license must be a supported license string"
    else:
        error = "wrong_type"
        reason = "license must be a string"
    assert result == (
        True, [f"license.{error}", "is_oa.unsupported_value", "missing_key"] * 2,
        [detail for idx in (0, 1) for detail in (
            f"item[{idx}].{reason}",
            f"item[{idx}].is_oa must be one of 'true', 'false' or 'unknown'",
            f"item[{idx}] missing key 'pdf_url'",
        )],
    )


@pytest.mark.parametrize("source", ["", [], True, 1, "{}"])
def test_paper_locations_source_requires_object(source):
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(deep=True)
    model.dynamic_config.key_list = ["locations"]
    result = model.eval(Data(locations=[{**_paper_location(), "source": source}]))
    assert result.label == ["locations.source.wrong_type"]
    assert result.reason == ["locations: item[0].source must be an object"]


@pytest.mark.parametrize("missing_key", PAPER_SOURCE_KEYS)
def test_paper_locations_source_requires_each_key(missing_key):
    location = _paper_location()
    del location["source"][missing_key]
    assert rule_paper.check_locations([location]) == (
        True, ["source.missing_key"], [f"item[0].source missing key '{missing_key}'"],
    )


def test_paper_locations_source_empty_and_type_errors_accumulate():
    location = {**_paper_location(), "source": {}, "license": "invalid"}
    labels = ["license.unsupported_value", "source.empty"]
    reasons = [
        "item[0].license must be a supported license string",
        "item[0].source cannot be an empty object",
    ]
    assert rule_paper.check_locations([location, {**_paper_location(), "source": []}]) == (
        True, labels + ["source.wrong_type"], reasons + ["item[1].source must be an object"],
    )


def test_paper_locations_source_accepts_null_for_all_required_keys():
    location = {**_paper_location(), "source": dict.fromkeys(PAPER_SOURCE_KEYS)}
    assert rule_paper.check_locations([location]) == (False, [], [])


def test_paper_locations_source_collects_missing_keys_in_nonempty_object():
    location = {**_paper_location(), "source": {"extra": "allowed"}}
    assert rule_paper.check_locations([location]) == (
        True, ["source.missing_key"] * len(PAPER_SOURCE_KEYS),
        [f"item[0].source missing key '{key}'" for key in PAPER_SOURCE_KEYS],
    )


def test_paper_locations_source_allows_extra_keys():
    location = _paper_location()
    location["source"]["extra"] = "allowed"
    assert rule_paper.check_locations([location]) == (False, [], [])


@pytest.mark.parametrize("key, value", [
    ("id", 1), ("display_name", []), ("issn_l", 1), ("issn", [1]),
    ("is_oa", 2), ("is_in_doaj", "false"), ("is_core", 2), ("listed_in", [False]),
    ("is_oa", 0.0), ("is_in_doaj", "1"), ("is_core", -1), ("listed_in", ("doaj",)),
    ("type", {}), ("host_organization", []), ("host_organization_name", True),
    ("host_organization_lineage", ""), ("host_organization_lineage_names", [{}]),
])
def test_paper_locations_source_checks_each_nested_value(key, value):
    location = _paper_location()
    location["source"][key] = value

    result = rule_paper.check_locations([location])
    assert result[1] == [f"source.{key}.wrong_type"]
    assert result[2][0].startswith(f"item[0].source.{key} must be ")


def test_paper_locations_source_accumulates_missing_and_invalid_values():
    location = _paper_location()
    del location["source"]["display_name"]
    location["source"].update(id=None, issn=["1234-5678", None], is_oa="true")

    assert rule_paper.check_locations([location])[1] == [
        "source.missing_key", "source.issn.null", "source.is_oa.wrong_type",
    ]


@pytest.mark.parametrize("version", ["publishedVersion", "acceptedVersion", "submittedVersion", ""])
def test_paper_locations_version_accepts_supported_values(version):
    location = {**_paper_location(), "version": version,
        "is_published": version == "publishedVersion", "is_accepted": version != "submittedVersion" and version != ""}
    assert rule_paper.check_locations([location]) == (False, [], [])


@pytest.mark.parametrize("version", [
    None, True, 1, [], {}, "publishedversion", "PublishedVersion", "publishedVersion ", "invalid",
])
def test_paper_locations_version_errors_accumulate(version):
    location = {**_paper_location(), "source": {}, "version": version, "is_published": False, "is_accepted": False}
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(deep=True)
    model.dynamic_config.key_list = ["locations"]
    result = model.eval(Data(locations=[location, location]))
    assert result.status is True
    if version is None:
        error, reason = "null", "version is null"
    elif isinstance(version, str):
        error = "unsupported_value"
        reason = "version must be one of 'publishedVersion', 'acceptedVersion' or 'submittedVersion'"
    else:
        error = "wrong_type"
        reason = "version must be a string"
    assert result.label == ["locations.source.empty", f"locations.version.{error}"] * 2
    assert result.reason == [detail for idx in (0, 1) for detail in (
        f"locations: item[{idx}].source cannot be an empty object",
        f"locations: item[{idx}].{reason}",
    )]


@pytest.mark.parametrize("version", ["publishedVersion", "acceptedVersion", "submittedVersion"])
@pytest.mark.parametrize("is_published", [True, False, 1, 0])
def test_paper_locations_is_published_version_consistency(version, is_published):
    result = rule_paper.check_locations([
        {**_paper_location(), "version": version, "is_published": is_published,
            "is_accepted": version != "submittedVersion"},
    ])
    if version == "publishedVersion" and not is_published:
        assert result == (
            True, ["is_published.version_mismatch"],
            ["item[0].is_published must be true when version='publishedVersion'"],
        )
    elif version != "publishedVersion" and is_published:
        assert result == (
            True, ["is_published.version_mismatch"],
            ["item[0].is_published must be false when version != 'publishedVersion'"],
        )
    else:
        assert result == (False, [], [])


@pytest.mark.parametrize("is_published", ["true", "false", "0", "1", "", [], {}, 2])
def test_paper_locations_is_published_requires_boolean(is_published):
    result = rule_paper.check_locations([{**_paper_location(), "is_published": is_published}])
    assert result == (
        True, ["is_published.wrong_type"], ["item[0].is_published must be a boolean"],
    )


@pytest.mark.parametrize("source_flag", [0, 1])
def test_paper_locations_integer_flags_match_submitted_version(source_flag):
    location = {
        "is_oa": "false",
        "license": "",
        "pdf_url": "",
        "landing_page_url": "https://doaj.org/article/c199c1dcb72149af9106380d44399d70",
        "source_url": "",
        "origin_url": "",
        "source": {
            "id": "https://openalex.org/S4306401280",
            "issn_l": None,
            "issn": None,
            "display_name": "DOAJ (DOAJ: Directory of Open Access Journals)",
            "is_oa": source_flag,
            "is_in_doaj": source_flag,
            "type": "repository",
            "listed_in": [],
            "is_core": source_flag,
            "host_organization": None,
            "host_organization_name": None,
            "host_organization_lineage": [],
            "host_organization_lineage_names": [],
        },
        "version": "submittedVersion",
        "is_accepted": 0,
        "is_published": 0,
        "meta_db_name": "openalex",
    }
    assert rule_paper.check_locations([location]) == (False, [], [])


def test_paper_locations_is_published_allows_null():
    assert rule_paper.check_locations([{**_paper_location(), "is_published": None}]) == (False, [], [])


def test_paper_locations_is_published_errors_accumulate_and_missing_version_is_safe():
    missing_version = {**_paper_location(), "is_published": False, "is_accepted": False}
    del missing_version["version"]
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(deep=True)
    model.dynamic_config.key_list = ["locations"]
    result = model.eval(Data(locations=[
        {**_paper_location(), "is_published": False, "source": {}},
        {**_paper_location(), "is_published": "true"},
        missing_version,
    ]))
    assert result.label == [
        "locations.source.empty", "locations.is_published.version_mismatch",
        "locations.is_published.wrong_type", "locations.missing_key",
    ]
    assert result.reason == [
        "locations: item[0].source cannot be an empty object",
        "locations: item[0].is_published must be true when version='publishedVersion'",
        "locations: item[1].is_published must be a boolean",
        "locations: item[2] missing key 'version'",
    ]


@pytest.mark.parametrize("version", ["publishedVersion", "acceptedVersion", "submittedVersion"])
@pytest.mark.parametrize("is_accepted", [True, False, 1, 0])
def test_paper_locations_is_accepted_version_consistency(version, is_accepted):
    result = rule_paper.check_locations([
        {**_paper_location(), "version": version, "is_accepted": is_accepted,
            "is_published": version == "publishedVersion"},
    ])
    if version in ("publishedVersion", "acceptedVersion") and not is_accepted:
        assert result == (
            True, ["is_accepted.version_mismatch"],
            ["item[0].is_accepted must be true when version is 'publishedVersion' or 'acceptedVersion'"],
        )
    elif version == "submittedVersion" and is_accepted:
        assert result == (
            True, ["is_accepted.version_mismatch"],
            ["item[0].is_accepted must be false when version is neither 'publishedVersion' nor 'acceptedVersion'"],
        )
    else:
        assert result == (False, [], [])


@pytest.mark.parametrize("is_accepted", ["true", "false", "0", "1", "", [], {}, 2])
def test_paper_locations_is_accepted_requires_boolean(is_accepted):
    assert rule_paper.check_locations([{**_paper_location(), "is_accepted": is_accepted}]) == (
        True, ["is_accepted.wrong_type"], ["item[0].is_accepted must be a boolean"],
    )


def test_paper_locations_is_accepted_allows_null():
    assert rule_paper.check_locations([{**_paper_location(), "is_accepted": None}]) == (False, [], [])


def test_paper_locations_is_accepted_errors_accumulate_and_missing_version_is_safe():
    missing_version = {**_paper_location(), "is_published": False, "is_accepted": False}
    del missing_version["version"]
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(deep=True)
    model.dynamic_config.key_list = ["locations"]
    result = model.eval(Data(locations=[
        {**_paper_location(), "is_published": False, "is_accepted": False},
        {**_paper_location(), "is_accepted": "true"},
        missing_version,
    ]))
    assert result.label == [
        "locations.is_published.version_mismatch", "locations.is_accepted.version_mismatch",
        "locations.is_accepted.wrong_type", "locations.missing_key",
    ]
    assert result.reason == [
        "locations: item[0].is_published must be true when version='publishedVersion'",
        "locations: item[0].is_accepted must be true when version is 'publishedVersion' or 'acceptedVersion'",
        "locations: item[1].is_accepted must be a boolean",
        "locations: item[2] missing key 'version'",
    ]


def test_paper_locations_reports_independent_type_labels_for_all_value_checks():
    location = {**_paper_location(), "license": [], "is_oa": True, "source": [],
        "version": {}, "is_published": 2, "is_accepted": "true"}
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(deep=True)
    model.dynamic_config.key_list = ["locations"]
    result = model.eval(Data(locations=[location]))
    assert result.status is True
    assert result.label == [
        "locations.license.wrong_type", "locations.is_oa.wrong_type",
        "locations.source.wrong_type", "locations.version.wrong_type",
        "locations.is_published.wrong_type", "locations.is_accepted.wrong_type",
    ]
    assert len(result.reason) == len(result.label)


@pytest.mark.parametrize("version_data", [{}, {"version": None}, {"version": []}, {"version": "futureVersion"}])
@pytest.mark.parametrize("flag", [True, False])
def test_paper_locations_flags_use_else_branch_for_missing_or_invalid_version(version_data, flag):
    location = {**_paper_location(), "is_published": flag, "is_accepted": flag}
    del location["version"]
    location.update(version_data)
    result = rule_paper.check_locations([location])
    expected = []
    if "version" not in version_data:
        expected.append("missing_key")
    elif version_data["version"] is None:
        expected.append("version.null")
    elif not isinstance(version_data["version"], str):
        expected.append("version.wrong_type")
    else:
        expected.append("version.unsupported_value")
    if flag:
        expected.extend(["is_published.version_mismatch", "is_accepted.version_mismatch"])
    assert result[0] is True
    assert result[1] == expected
    assert len(result[2]) == len(expected)


def test_paper_check_can_be_replaced_independently(monkeypatch):
    assert rule_paper._check_shared_title is rule_quanliang.check_title
    monkeypatch.setattr(
        rule_paper, "check_title",
        lambda value: (True, ["paper_specific"], ["paper title rejected"]),
    )
    model = rule_paper.RulePaperFieldValidation()
    model.dynamic_config = model.dynamic_config.model_copy(deep=True)
    model.dynamic_config.key_list = ["title"]
    result = model.eval(Data(title="A clean title"))
    assert result.label == ["title.paper_specific"]
    assert result.reason == ["title: paper title rejected"]
    assert rule_quanliang.RuleQuanliangFieldValidation.field_validators["title"](
        {"title": "A clean title"}
    )[0] is False


def test_paper_class_mapping_can_be_replaced_independently(monkeypatch):
    paper = rule_paper.RulePaperFieldValidation
    quanliang = rule_quanliang.RuleQuanliangFieldValidation
    monkeypatch.setitem(
        paper.field_validators, "paper_field",
        lambda record: (True, ["invalid"], ["paper field rejected"]),
    )
    model = paper()
    model.dynamic_config = model.dynamic_config.model_copy(deep=True)
    model.dynamic_config.key_list = ["paper_field"]
    result = model.eval(Data(paper_field="value"))
    assert result.label == ["paper_field.invalid"]
    assert result.reason == ["paper_field: paper field rejected"]
    assert "paper_field" not in quanliang.field_validators
