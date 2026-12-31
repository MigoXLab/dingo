import pytest

from dingo.io import Data
from dingo.model.rule.rule_common import RulePIIDetection
from dingo.model.rule.rule_resume import RuleResumeEmailMissing, RuleResumeIDCard


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        ("我的手机号是13812345678请联系我", "中国手机号(138****5678)"),
        ("身份证110101199001011234已登记", "中国身份证号("),
        ("邮箱zhangsan@example.com.cn是我的", "电子邮件(z*******@example.com.cn)"),
        ("메일은 user@example.com으로 보내 주세요", "电子邮件(u***@example.com)"),
    ],
)
def test_pii_next_to_non_ascii_letters_is_found(content, reason):
    res = RulePIIDetection.eval(Data(data_id="1", content=content))
    assert res.status is True
    assert res.label == ["QUALITY_BAD_SECURITY.RulePIIDetection"]
    assert reason in "".join(res.reason)


@pytest.mark.parametrize(
    "content",
    [
        "编号138123456789012",  # longer than a phone number
        "型号A13812345678",
        "１13812345678",  # a full-width digit is a part of the number
    ],
)
def test_part_of_a_longer_value_is_not_pii(content):
    assert RulePIIDetection.eval(Data(data_id="1", content=content)).status is False


@pytest.mark.parametrize(
    "content",
    [
        "批号E20240101的产品",  # looks like a passport number
        "见第3.2.1.1节的说明",  # looks like an IP address
        "订单号4532148803436464已发货",  # passes the credit card check
    ],
)
def test_other_numbers_next_to_chinese_letters_are_not_pii(content):
    assert RulePIIDetection.eval(Data(data_id="1", content=content)).status is False


def test_resume_rules_read_values_next_to_chinese_letters():
    data = Data(data_id="1", content="邮箱zhangsan@example.com身份证110101199001011234已核验")
    assert RuleResumeEmailMissing.eval(data).status is False
    assert RuleResumeIDCard.eval(data).status is True


@pytest.mark.parametrize(
    ("number", "masked"),
    [
        ("3782 822463 10005", "***********0005"),  # American Express, 4-6-5
        ("3714-496353-98431", "***********8431"),
        ("3056 930902 5904", "**********5904"),  # Diners Club, 4-6-4
        ("3852-000002-3237", "**********3237"),
    ],
)
def test_cards_printed_in_three_groups_are_found(number, masked):
    res = RulePIIDetection.eval(Data(data_id="1", content=f"Card: {number}, exp 12/27"))
    assert res.status is True
    assert res.reason == [f"High Risk PII: 信用卡号({masked})"]


@pytest.mark.parametrize(
    "content",
    [
        "Card: 3782 822463 10006",  # fails the Luhn check
        "Order 1234 567890 12347",  # passes the Luhn check, but no such card starts with 1
    ],
)
def test_other_numbers_in_three_groups_are_not_cards(content):
    assert RulePIIDetection.eval(Data(data_id="1", content=content)).status is False
