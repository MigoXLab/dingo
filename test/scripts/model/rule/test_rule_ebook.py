import pytest

from dingo.io.input import Data
from dingo.io.output.eval_detail import QualityLabel
from dingo.model.model import Model
from dingo.model.rule.scibase.rule_ebook import RuleEbookFieldValidation
from dingo.model.rule.scibase.rule_paper import RulePaperFieldValidation

HAS_FULLTEXT = "access_xinghe_repository_has_fulltext"
PROCESS_STATUS = "access_xinghe_repository_process_status"


def _evaluate(fields, **data):
    rule = RuleEbookFieldValidation()
    rule.dynamic_config = rule.dynamic_config.model_copy(update={"key_list": fields})
    return rule.eval(Data(**data))


def test_registered_rule_has_its_own_book_schema():
    ebook = RuleEbookFieldValidation
    assert Model.get_rule_by_name(ebook.__name__) is ebook
    assert len(ebook.field_validators) == 42
    assert ebook.dynamic_config.key_list == list(ebook.field_validators)
    assert "isbns" in ebook.field_validators
    assert "isbns" not in RulePaperFieldValidation.field_validators


@pytest.mark.parametrize(
    ("field", "valid", "invalid", "label"),
    [
        ("unique_id", "book-1", "  ", "empty"),
        ("unique_id", "book-1", None, "null"),
        ("unique_id", "book-1", 42, "wrong_type"),
        ("metadata_type", "ebook", "paper", "unsupported_value"),
        ("title", "A book title", "A book title\u200b", "invisible_char.zero_width_space"),
        ("title", "A book title", None, "null"),
        ("title", "A book title", "", "empty"),
        ("title", "A book title", "<i>A book title</i>", "html_tag.formatting"),
        ("abstract", "A summary of the book.", "A summary of the book.\ufeff", "invisible_char.bom"),
        ("abstract", "A summary of the book.", "", "empty"),
        ("abstract", "A summary of the book.", "Brief summary.", "too_short"),
        ("isbns", [], None, "null"),
        ("isbns", [], [None], "wrong_type"),
        ("isbns", '["9781426208072", "1426208073"]', ["9781426208073"], "invalid_format.isbn13"),
        ("isbns", ["1426208073"], ["1426208074"], "invalid_format.isbn10"),
        ("isbns", ["1426208073"], ["1-4262-0807-3"], "invalid_format.syntax"),
        ("isbns", ["9781426208072"], ["978142620"], "invalid_format.syntax"),
        ("isbns", ["080442957X", "080442957x"], ["14262080 3"], "invalid_format.syntax"),
        ("isbns", ["9781426208072"], ["9781426208072\n"], "invalid_format.syntax"),
        ("isbns", ["9781426208072"], ["978142620807X"], "invalid_format.syntax"),
        ("isbns", ["9781426208072"], ["9771426208073"], "invalid_format.isbn13"),
        ("isbn13", "9781426208072", "1426208073", "invalid_format.syntax"),
        ("isbn13", "", "978-142620807-2", "invalid_format.syntax"),
        ("isbn13", "", "9781426208072\n", "invalid_format.syntax"),
        ("isbn13", "", "97814262080 2", "invalid_format.syntax"),
        ("isbn13", "", "978142620807X", "invalid_format.syntax"),
        ("isbn13", "", "9771426208073", "invalid_format.isbn13"),
        ("isbn13", "", "9781426208073", "invalid_format.isbn13"),
        ("isbn13", "", None, "null"),
        ("author", [], [{"name": "A. Author", "orcid": "invalid"}], "invalid_orcid"),
        ("contributors", ["Smith, Jane"], ["Jane Smith; John Doe"], "invalid_separator"),
        ("access_oa_url", ["", "https://example.org/ebook"], ["https://"], "invalid_url"),
        ("publication_published_year", "", None, "null"),
        ("publication_published_year", 2099, 2100, "out_of_range"),
        ("publication_pages", None, False, "wrong_type"),
        ("identifiers", {"isbn_13": 9781426208072}, [], "wrong_type"),
        ("identifiers", {"": "external-id"}, None, "wrong_type"),
        ("identifiers", {"source": "external-id"}, {}, "empty"),
        ("series", [], [3], "wrong_type"),
        ("series", [], None, "null"),
        ("lc_classifications", ["NA705 .G36 1995", "QH198.H3 C66"], ["invalid"], "invalid_format"),
        ("dewey_decimal_classifications", ["720/.1/060973", "551.21/09797/84"], [".72"], "invalid_format"),
        ("metadata_quality_tag", "", "high", "quality_tag_mismatch"),
        ("access_xinghe_repository_content_type", "", "bad", "unsupported_value"),
        ("access_xinghe_repository_content_type", "", None, "null"),
        ("access_xinghe_repository_file_format", "", None, "null"),
        ("access_xinghe_repository_content_length", None, -1, "out_of_range"),
        ("access_xinghe_repository_obtain_timestamp", None, float("inf"), "wrong_type"),
        ("access_xinghe_repository_obtain_timestamp", 1_700_000_000, 1_700_000_000.0, "wrong_type"),
        (HAS_FULLTEXT, False, 0, "wrong_type"),
        (PROCESS_STATUS, None, True, "wrong_type"),
        ("track_id", "b3bca202-fd0f-49b1-9823-c5188119a367", 42, "wrong_type"),
        ("track_id", "b3bca202-fd0f-49b1-9823-c5188119a367", "", "invalid_format"),
        ("track_id", "b3bca202-fd0f-49b1-9823-c5188119a367", "b3bca202-fd0f-19b1-9823-c5188119a367", "invalid_format"),
    ],
)
def test_book_field_validity(field, valid, invalid, label):
    result = _evaluate([field], **{field: valid})
    assert result.status is False
    assert result.label == [QualityLabel.QUALITY_GOOD]
    result = _evaluate([field], **{field: invalid})
    assert result.status is True
    assert result.label == [f"{field}.{label}"]


def test_quality_tag_uses_author_title_and_abstract():
    data = {
        "title": "Book",
        "author": [{"name": "A. Author", "orcid": ""}],
        "abstract": "",
        "metadata_quality_tag": "medium",
    }
    assert not _evaluate(["metadata_quality_tag"], **data).status
    data["author"] = []
    assert _evaluate(["metadata_quality_tag"], **data).label == ["metadata_quality_tag.quality_tag_mismatch"]


@pytest.mark.parametrize(
    ("author", "expected_labels"),
    [
        ([], [QualityLabel.QUALITY_GOOD]),
        ([{"name": "A. Author", "orcid": ""}], [QualityLabel.QUALITY_GOOD]),
        ([{"name": "A. Author", "orcid": "https://orcid.org/0000-0002-8277-4434"}], [QualityLabel.QUALITY_GOOD]),
        ([{"name": "A. Author", "orcid": " "}], ["author.invalid_orcid"]),
        ([{"name": "A. Author", "orcid": " https://orcid.org/0000-0002-8277-4434"}], ["author.invalid_orcid"]),
        ([{"name": "A. Author", "orcid": None}], ["author.wrong_type"]),
        ([{"name": "A. Author"}], ["author.invalid_keys"]),
        ([{"name": " ", "orcid": ""}], ["author.empty_name"]),
        ([{"name": "Alice Smith; Bob Jones", "orcid": ""}], ["author.multiple_names", "author.invalid_separator"]),
    ],
)
def test_book_author_checks_nested_fields(author, expected_labels):
    assert _evaluate(["author"], author=author).label == expected_labels


def test_book_abstract_checks_for_same_title():
    title = "A directory of public libraries"
    result = _evaluate(["abstract"], title=title, abstract=title)
    assert result.label == ["abstract.same_title"]


def test_isbns_reports_each_invalid_format_once():
    result = _evaluate(["isbns"], isbns=["1426208074", "1-4262-0807-3", "9781426208073", "", "1426208075"])
    assert result.label == ["isbns.invalid_format.isbn10", "isbns.invalid_format.syntax", "isbns.invalid_format.isbn13"]
    assert result.reason == [
        "isbns: item[0] must be a valid ISBN-10",
        "isbns: item[1] must have the length and characters of ISBN-10 or ISBN-13",
        "isbns: item[2] must be a valid ISBN-13",
    ]


def test_fulltext_and_processing_dependencies():
    fields = {
        "access_xinghe_repository_sha256": "",
        "access_xinghe_repository_origin_path": "",
        "access_xinghe_repository_file_format": "",
        "access_xinghe_repository_file_type": "",
        "access_xinghe_repository_page_cnt": None,
        PROCESS_STATUS: None,
    }
    assert not _evaluate(list(fields), **fields, **{HAS_FULLTEXT: False}).status
    fulltext_result = _evaluate(list(fields), **fields, **{HAS_FULLTEXT: True})
    assert fulltext_result.label == [f"{field}.required" for field in fields]
    assert fulltext_result.reason == [f"{field}: value is required when {HAS_FULLTEXT}=true" for field in fields]
    assert not _evaluate(
        ["access_xinghe_repository_file_format"],
        **{HAS_FULLTEXT: True, "access_xinghe_repository_file_format": "epub"},
    ).status

    processed_fields = {
        "access_xinghe_repository_processed_path": "",
        "access_xinghe_repository_model_name": "",
        "access_xinghe_repository_model_version": "",
    }
    processed_result = _evaluate(list(processed_fields), **processed_fields, **{PROCESS_STATUS: 1})
    assert processed_result.label == [f"{field}.required" for field in processed_fields]
    assert processed_result.reason == [
        f"{field}: value is required when {PROCESS_STATUS}=1" for field in processed_fields
    ]
    assert _evaluate([HAS_FULLTEXT]).label == [f"{HAS_FULLTEXT}.missing_field"]
