"""Tests for the image / video link accessibility rules.

Every HTTP call is mocked: the probe talks to ``requests.get`` only, so no test
here touches the network.
"""

import time
from unittest.mock import MagicMock, patch

import pytest
import requests

from dingo.config.input_args import EvaluatorRuleArgs
from dingo.io import Data
from dingo.io.output.eval_detail import QualityLabel
from dingo.model.rule.rule_media_url import DEFAULT_ATTEMPTS, DEFAULT_IMAGE_FIELDS, DEFAULT_MAX_WORKERS, DEFAULT_TIMEOUT, DEFAULT_VIDEO_FIELDS, RuleImageLinkAccessible, RuleVideoLinkAccessible
from dingo.model.rule.utils.media_probe import STATE_DEAD, STATE_OK, STATE_TRANSIENT, check_media_url, expired_signature_reason, sanitize_url, sniff_format

BIG = {"content-range": "bytes 0-4095/100000"}

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 100
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 100
GIF = b"GIF89a" + b"\x00" * 100
WEBP = b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"\x00" * 100
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 100
HEIC = b"\x00\x00\x00\x18ftypheic" + b"\x00" * 100
AVIF = b"\x00\x00\x00\x20ftypavif" + b"\x00" * 100
WEBM = b"\x1aE\xdf\xa3" + b"\x00" * 100
M3U8 = b"#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-STREAM-INF:BANDWIDTH=1280000\n"
HTML = b"<html><head><title>403</title></head><body>denied</body></html>"
HTML_WITH_SVG = (b'<!DOCTYPE html><html><head><title>404</title></head><body>'
                 b'<svg viewBox="0 0 1 1"></svg>Not found</body></html>')
JSON_BODY = b'{"code":40301,"message":"signed url expired"}'


def fake_response(status_code=200, body=b"", headers=None, text=None):
    response = MagicMock()
    response.status_code = status_code
    response.headers = dict(BIG if headers is None else headers)
    response.iter_content = MagicMock(
        side_effect=lambda chunk_size=8192: iter(
            body[i:i + chunk_size] for i in range(0, len(body), chunk_size)
        )
    )
    response.text = text if text is not None else body.decode("utf-8", "replace")
    response.close = MagicMock()
    return response


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    """Retries must not slow the suite down."""
    monkeypatch.setattr("dingo.model.rule.utils.media_probe.time.sleep", lambda *_: None)


@pytest.fixture
def restore_config():
    """Restore class-level dynamic_config after a test mutates it."""
    originals = {
        cls: cls.dynamic_config.model_copy(deep=True)
        for cls in (RuleImageLinkAccessible, RuleVideoLinkAccessible)
    }
    yield
    for cls, config in originals.items():
        cls.dynamic_config = config


PROBE_DEFAULTS = {"timeout": DEFAULT_TIMEOUT, "attempts": DEFAULT_ATTEMPTS, "max_workers": DEFAULT_MAX_WORKERS}


def set_config(rule, key_list=None, **overrides):
    """Install a class-level config; extras are allowed by EvaluatorRuleArgs."""
    kwargs = dict(PROBE_DEFAULTS)
    kwargs.update(overrides)
    if key_list is not None:
        kwargs["key_list"] = list(key_list)
    rule.dynamic_config = EvaluatorRuleArgs(**kwargs)


def assert_inconclusive(result):
    """A record whose links could not be probed is N/A, never bad data."""
    assert result.status is False
    assert result.applicable is False
    assert result.not_applicable_kind == "execution_error"
    assert result.not_applicable_code == "probe_inconclusive"
    assert result.label is None


# --- content sniffing ------------------------------------------------------


@pytest.mark.parametrize(
    "body,expected",
    [
        (JPEG, "jpeg"),
        (PNG, "png"),
        (GIF, "gif"),
        (WEBP, "webp"),
        (b"BM" + b"\x00" * 100, "bmp"),
        (b"II*\x00" + b"\x00" * 100, "tiff"),
        (b"<svg xmlns='http://www.w3.org/2000/svg'></svg>", "svg"),
        (HEIC, "heif"),
        (AVIF, "avif"),
        (MP4, "mp4"),
        (WEBM, "webm"),
        (b"FLV\x01" + b"\x00" * 100, "flv"),
        (b"RIFF\x00\x00\x00\x00AVI LIST" + b"\x00" * 100, "avi"),
        (M3U8, "m3u8"),
        (b'<?xml version="1.0"?><MPD xmlns="urn:mpeg"></MPD>', "mpd"),
        (HTML, "html"),
        (HTML_WITH_SVG, "html"),
        (b'<?xml version="1.0"?><svg><foreignObject><html></html></foreignObject></svg>', "svg"),
        (b'<?xml version="1.0"?><!-- for <html> pages --><svg></svg>', "svg"),
        (JSON_BODY, "json"),
        (b"\x01\x02\x03\x04\x05", "unknown"),
        (b"", ""),
    ],
)
def test_sniff_format(body, expected):
    assert sniff_format(body) == expected


def test_sniff_format_separates_heif_from_mp4():
    """HEIF photos share the MP4 container; only the brand tells them apart."""
    assert sniff_format(HEIC) in ("heif",)
    assert sniff_format(MP4) in ("mp4",)


# --- URL normalisation and signature expiry -------------------------------


def test_sanitize_url_repairs_escaped_ampersand():
    assert sanitize_url(" https://a.cn/x?b=1\x26amp;c=2 ") == "https://a.cn/x?b=1&c=2"
    assert sanitize_url("https://a.cn/x?b=1&amp;c=2") == "https://a.cn/x?b=1&c=2"
    assert sanitize_url(None) == ""
    assert sanitize_url(123) == ""


def test_sanitize_url_repairs_literal_hex_escape():
    assert sanitize_url("http://a.cn/x?m=1\\x26amp;filekey=2") == "http://a.cn/x?m=1&filekey=2"
    assert sanitize_url("http://a.cn/x?m=1\\x26filekey=2") == "http://a.cn/x?m=1&filekey=2"


def test_expired_signature_detects_decimal_and_hex_epoch():
    past_decimal = "https://a.cn/x.webp?sign=abc&dis_t=1600000000"
    past_hex = "https://a.cn/x.mp4?sign=abc&t=5f5e1000"  # 0x5f5e1000 == 1600000000
    assert expired_signature_reason(past_decimal, now=1800000000)
    assert expired_signature_reason(past_hex, now=1800000000)
    assert expired_signature_reason(past_decimal, now=1500000000) == ""


def test_expired_signature_needs_a_signature_param():
    """A bare ``t=`` is not proof of expiry, so it must not short-circuit."""
    assert expired_signature_reason("https://a.cn/x.webp?t=1600000000", now=1800000000) == ""
    assert expired_signature_reason("https://a.cn/x.webp?sign=abc", now=1800000000) == ""


def test_expired_signature_rejects_implausible_epochs():
    """``cafe`` parses as hex 51966 and must not read as a 1970 timestamp."""
    assert expired_signature_reason("https://a.cn/x?sign=abc&t=cafe", now=1800000000) == ""


def test_expired_signature_covers_tencent_mini_program_image_cdn():
    """``*.wxapp.tc.qq.com`` signs with ``dis_k`` alone -- it sends no ``auth_key`` alias."""
    url = ("http://320.wxapp.tc.qq.com/320/20304/stodownload?m=b9e6b96d&filekey=30350201&hy=SZ"
           "&storeid=26a1c708&bizid=1023&dis_k=ab590457bcf970c5&dis_t=1780257150")
    assert expired_signature_reason(url, now=1790000000)
    with patch("requests.get") as get:
        outcome = check_media_url(url, expect="image")
    assert get.call_count == 0
    assert outcome.state == "dead"
    assert outcome.reason == "signature_expired"
    # The detail renders the expiry in the runner's local time, so compare
    # against the same conversion instead of a hard-coded calendar day.
    assert time.strftime("%Y-%m-%d", time.localtime(1780257150)) in outcome.detail


# --- corpus contract -------------------------------------------------------


def test_default_fields_are_the_canonical_contract():
    """Corpora normalize into images_url / videos_url; the rules scan those by default."""
    assert DEFAULT_IMAGE_FIELDS == ["images_url"]
    assert DEFAULT_VIDEO_FIELDS == ["videos_url"]
    assert RuleImageLinkAccessible.default_fields == ["images_url"]
    assert RuleVideoLinkAccessible.default_fields == ["videos_url"]


def test_non_canonical_fields_are_ignored_without_key_list():
    """An un-normalized corpus must set key_list; the defaults only scan the contract fields."""
    data = Data(
        pictures_array=["https://cdn.example/a.jpg"],
        videos_array=["https://cdn.example/b.mp4"],
    )
    with patch("requests.get") as get:
        image_result = RuleImageLinkAccessible.eval(data)
        video_result = RuleVideoLinkAccessible.eval(data)
    get.assert_not_called()
    assert image_result.label == [QualityLabel.QUALITY_GOOD]
    assert video_result.label == [QualityLabel.QUALITY_GOOD]


# --- RuleImageLinkAccessible ----------------------------------------------


def test_image_no_urls_is_good():
    result = RuleImageLinkAccessible.eval(Data(content="plain text"))
    assert result.status is False
    assert result.label == [QualityLabel.QUALITY_GOOD]
    assert ", ".join(DEFAULT_IMAGE_FIELDS) in result.reason[0]


def test_image_reachable_jpeg_passes():
    data = Data(images_url=["https://cdn.example/a.webp", "https://cdn.example/b.jpg"])
    with patch("requests.get", return_value=fake_response(200, JPEG)) as get:
        result = RuleImageLinkAccessible.eval(data)
    assert result.status is False
    assert result.label == [QualityLabel.QUALITY_GOOD]
    assert get.call_count == 2
    assert "All 2 image URLs are accessible." in result.reason[0]


def test_image_uses_ranged_get_not_head():
    """HEAD is unreliable on several CDNs, so the probe must be a ranged GET."""
    data = Data(images_url="https://cdn.example/a.jpg")
    with patch("requests.get", return_value=fake_response(200, JPEG)) as get, patch(
        "requests.head"
    ) as head:
        RuleImageLinkAccessible.eval(data)
    head.assert_not_called()
    assert get.call_args.kwargs["headers"]["Range"] == "bytes=0-4095"
    assert get.call_args.kwargs["stream"] is True
    assert get.call_args.kwargs["allow_redirects"] is True


def test_image_200_html_body_is_dead():
    data = Data(images_url=["https://cdn.example/error.jpg"])
    with patch("requests.get", return_value=fake_response(200, HTML)):
        result = RuleImageLinkAccessible.eval(data)
    assert result.status is True
    assert result.label == ["QUALITY_BAD_EFFECTIVENESS.RuleImageLinkAccessible"]
    assert "not_media" in result.reason[0]


def test_image_200_html_body_with_inline_svg_is_dead():
    data = Data(images_url=["https://cdn.example/error.jpg"])
    with patch("requests.get", return_value=fake_response(200, HTML_WITH_SVG)):
        result = RuleImageLinkAccessible.eval(data)
    assert result.status is True
    assert "not_media" in result.reason[0]


def test_image_200_json_body_is_dead():
    data = Data(images_url=["https://cdn.example/a.jpg"])
    with patch("requests.get", return_value=fake_response(200, JSON_BODY)):
        result = RuleImageLinkAccessible.eval(data)
    assert result.status is True
    assert "not_media" in result.reason[0]


def test_image_200_unrecognized_bytes_is_dead():
    data = Data(images_url=["https://cdn.example/a.jpg"])
    with patch("requests.get", return_value=fake_response(200, b"\x01\x02\x03\x04\x05")):
        result = RuleImageLinkAccessible.eval(data)
    assert result.status is True
    assert "unrecognized_bytes" in result.reason[0]


def test_image_200_empty_body_is_dead():
    data = Data(images_url=["https://cdn.example/a.jpg"])
    with patch("requests.get", return_value=fake_response(200, b"")):
        result = RuleImageLinkAccessible.eval(data)
    assert result.status is True
    assert "empty_body" in result.reason[0]


def test_image_404_is_dead():
    data = Data(images_url=["https://cdn.example/gone.jpg"])
    with patch("requests.get", return_value=fake_response(404, HTML)):
        result = RuleImageLinkAccessible.eval(data)
    assert result.status is True
    assert "http_404" in result.reason[0]


def test_image_403_on_signed_url_reports_expired_signature():
    url = "https://sns-img.example.com/a.webp?sign=abc&dis_t=1600000000"
    with patch("requests.get") as get:
        result = RuleImageLinkAccessible.eval(Data(images_url=[url]))
    get.assert_not_called()
    assert result.status is True
    assert "signature_expired" in result.reason[0]


def test_image_5xx_is_transient_not_dead():
    data = Data(images_url=["https://cdn.example/a.jpg"])
    with patch("requests.get", return_value=fake_response(503, b"")) as get:
        result = RuleImageLinkAccessible.eval(data)
    assert result.status is False
    assert_inconclusive(result)
    assert get.call_count == DEFAULT_ATTEMPTS
    assert "could not be verified" in result.reason[0]


def test_image_429_is_transient_not_dead():
    data = Data(images_url=["https://cdn.example/a.jpg"])
    with patch("requests.get", return_value=fake_response(429, b"")):
        result = RuleImageLinkAccessible.eval(data)
    assert result.status is False
    assert_inconclusive(result)
    assert "http_429" in " ".join(result.reason)


def test_image_timeout_is_transient():
    data = Data(images_url=["https://cdn.example/a.jpg"])
    with patch("requests.get", side_effect=requests.Timeout("read timed out")):
        result = RuleImageLinkAccessible.eval(data)
    assert result.status is False
    assert_inconclusive(result)
    assert "timeout" in " ".join(result.reason)


def test_image_dns_failure_is_dead():
    data = Data(images_url=["https://no-such-host.invalid/a.jpg"])
    error = requests.ConnectionError("HTTPSConnectionPool: Failed to resolve a name")
    with patch("requests.get", side_effect=error):
        result = RuleImageLinkAccessible.eval(data)
    assert result.status is True
    assert "dns_unresolvable" in result.reason[0]


def test_image_tiny_object_is_accessible_but_flagged():
    data = Data(images_url=["https://cdn.example/pixel.jpg"])
    with patch("requests.get", return_value=fake_response(200, JPEG, {"content-length": "120"})):
        result = RuleImageLinkAccessible.eval(data)
    assert result.status is False
    assert result.label == [QualityLabel.QUALITY_GOOD]
    # The summary line still says accessible; the detail follows it.
    assert result.reason[0] == "All 1 image URLs are accessible."
    assert "ok_tiny_placeholder" in " ".join(result.reason)


def test_image_field_holding_video_bytes_is_dead():
    data = Data(images_url=["https://cdn.example/mislabeled.jpg"])
    with patch("requests.get", return_value=fake_response(200, MP4)):
        result = RuleImageLinkAccessible.eval(data)
    assert result.status is True
    assert "wrong_media_type" in result.reason[0]


@pytest.mark.parametrize("body", [JPEG, PNG, GIF, WEBP, HEIC, AVIF])
def test_image_accepts_every_image_container(body):
    data = Data(images_url=["https://cdn.example/a.img"])
    with patch("requests.get", return_value=fake_response(200, body)):
        result = RuleImageLinkAccessible.eval(data)
    assert result.status is False
    assert result.label == [QualityLabel.QUALITY_GOOD]


def test_image_dead_wins_over_transient():
    urls = ["https://cdn.example/gone.jpg", "https://cdn.example/busy.jpg"]

    def by_url(url, **kwargs):
        return fake_response(404, HTML) if "gone" in url else fake_response(503, b"")

    with patch("requests.get", side_effect=by_url):
        result = RuleImageLinkAccessible.eval(Data(images_url=urls))
    assert result.status is True
    assert result.label == ["QUALITY_BAD_EFFECTIVENESS.RuleImageLinkAccessible"]
    assert result.applicable is True
    assert any("http_404" in reason for reason in result.reason)
    assert any("could not be verified" in reason for reason in result.reason)


def test_image_reason_list_is_capped():
    urls = [f"https://cdn.example/{i}.jpg" for i in range(15)]
    with patch("requests.get", return_value=fake_response(404, HTML)):
        result = RuleImageLinkAccessible.eval(Data(images_url=urls))
    assert result.status is True
    assert any("5 more URL(s)" in reason for reason in result.reason)


def test_image_urls_are_deduplicated(restore_config):
    """The same URL reached through two scanned fields is probed once."""
    url = "https://cdn.example/a.jpg"
    set_config(RuleImageLinkAccessible, key_list=["images_url", "cover_url"])
    data = Data(images_url=[url, url], cover_url=url)
    with patch("requests.get", return_value=fake_response(200, JPEG)) as get:
        RuleImageLinkAccessible.eval(data)
    assert get.call_count == 1


def test_image_nested_structures_are_walked():
    data = Data(images_url=[{"url": "https://cdn.example/a.jpg"}, ["https://cdn.example/b.jpg"]])
    with patch("requests.get", return_value=fake_response(200, JPEG)) as get:
        result = RuleImageLinkAccessible.eval(data)
    assert result.status is False
    assert get.call_count == 2


def test_image_non_http_values_are_ignored():
    data = Data(images_url=["/local/path/a.jpg", "", None, 42, "ftp://cdn.example/a.jpg"])
    with patch("requests.get") as get:
        result = RuleImageLinkAccessible.eval(data)
    get.assert_not_called()
    assert result.status is False
    assert result.label == [QualityLabel.QUALITY_GOOD]


def test_image_nested_field_is_reachable_by_dotted_path(restore_config):
    """A nested record can still be probed through a dotted key_list path."""
    set_config(
        RuleImageLinkAccessible,
        key_list=["payload.images_url"],
    )
    record = {
        "header": {"post_id": "p1"},
        "payload": {
            "post_id": "p1",
            "url": "https://www.xiaohongshu.com/explore/p1",
            "images_url": ["https://sns-img.example.com/a.jpg"],
            "video": [],
        },
    }
    with patch("requests.get", return_value=fake_response(200, JPEG)) as get:
        result = RuleImageLinkAccessible.eval(Data(**record))
    # Only the configured path is read, so the post URL is never probed.
    assert get.call_count == 1
    assert get.call_args.args[0] == "https://sns-img.example.com/a.jpg"
    assert result.status is False


def test_image_missing_nested_path_is_good(restore_config):
    set_config(
        RuleImageLinkAccessible,
        key_list=["payload.images_url"],
    )
    with patch("requests.get") as get:
        result = RuleImageLinkAccessible.eval(Data(payload={"title": "no media"}))
    get.assert_not_called()
    assert result.status is False
    assert result.label == [QualityLabel.QUALITY_GOOD]


def test_image_key_list_config_selects_fields(restore_config):
    """key_list points the rule at un-normalized field names."""
    set_config(
        RuleImageLinkAccessible,
        key_list=["cover"],
    )
    data = Data(cover=["https://cdn.example/cover.jpg"], images_url=["https://cdn.example/ignored.jpg"])
    with patch("requests.get", return_value=fake_response(200, JPEG)) as get:
        result = RuleImageLinkAccessible.eval(data)
    assert get.call_count == 1
    assert get.call_args.args[0] == "https://cdn.example/cover.jpg"
    assert result.status is False


def test_image_parameters_config_overrides_timeout_and_attempts(restore_config):
    set_config(
        RuleImageLinkAccessible,
        key_list=["images_url"],
        timeout=1.5, attempts=1, max_workers=2,
    )
    data = Data(images_url=["https://cdn.example/a.jpg"])
    with patch("requests.get", return_value=fake_response(503, b"")) as get:
        RuleImageLinkAccessible.eval(data)
    assert get.call_count == 1
    assert get.call_args.kwargs["timeout"] == 1.5


def test_image_per_host_headers(restore_config):
    set_config(RuleImageLinkAccessible, key_list=["images_url"])
    calls = {}

    def record(url, **kwargs):
        calls[url.split("/")[2]] = kwargs["headers"]
        return fake_response(200, JPEG)

    data = Data(
        images_url=[
            "https://sns-img.xhscdn.com/a.jpg",
            "https://mmbiz.qpic.cn/b.jpg",
            "https://cdn.example/c.jpg",
        ]
    )
    with patch("requests.get", side_effect=record):
        RuleImageLinkAccessible.eval(data)
    assert calls["sns-img.xhscdn.com"]["Referer"] == "https://www.xiaohongshu.com/"
    assert "MicroMessenger" in calls["mmbiz.qpic.cn"]["User-Agent"]
    assert "Referer" not in calls["cdn.example"]


# --- statistics and config plumbing (dev EvalDetail contract) --------------


def test_statistics_reports_zero_when_no_urls():
    result = RuleImageLinkAccessible.eval(Data(content="plain text"))
    assert result.statistics == {"total": 0, "ok": 0, "dead": 0, "transient": 0}


def test_statistics_counts_each_state(restore_config):
    """The executor sums these across records, giving corpus-level connectivity."""
    set_config(RuleImageLinkAccessible, key_list=["images_url"], attempts=1)
    urls = [
        "https://cdn.example/good-1.jpg",
        "https://cdn.example/good-2.jpg",
        "https://cdn.example/gone.jpg",
        "https://cdn.example/busy.jpg",
    ]

    def by_url(url, **kwargs):
        if "gone" in url:
            return fake_response(404, HTML)
        if "busy" in url:
            return fake_response(503, b"")
        return fake_response(200, JPEG)

    with patch("requests.get", side_effect=by_url):
        result = RuleImageLinkAccessible.eval(Data(images_url=urls))
    assert result.statistics == {"total": 4, "ok": 2, "dead": 1, "transient": 1}
    assert result.status is True


def test_statistics_counts_tiny_placeholder_as_ok():
    with patch("requests.get", return_value=fake_response(200, JPEG, {"content-length": "120"})):
        result = RuleImageLinkAccessible.eval(Data(images_url=["https://cdn.example/pixel.jpg"]))
    assert result.statistics == {"total": 1, "ok": 1, "dead": 0, "transient": 0}


def test_config_merge_keeps_unset_probe_defaults(restore_config):
    """set_config_rule copies only non-None keys, so extras must survive a partial override."""
    from dingo.model import Model

    Model.set_config_rule(
        RuleImageLinkAccessible, EvaluatorRuleArgs(key_list=["cover"], timeout=2.5)
    )
    assert RuleImageLinkAccessible.dynamic_config.key_list == ["cover"]
    assert RuleImageLinkAccessible._probe_settings() == (2.5, DEFAULT_ATTEMPTS, DEFAULT_MAX_WORKERS)


# --- RuleVideoLinkAccessible ----------------------------------------------


def test_video_no_urls_is_good():
    result = RuleVideoLinkAccessible.eval(Data(content="plain text"))
    assert result.status is False
    assert result.label == [QualityLabel.QUALITY_GOOD]
    assert ", ".join(DEFAULT_VIDEO_FIELDS) in result.reason[0]


def test_video_reachable_mp4_passes():
    data = Data(videos_url=["https://cdn.example/a.mp4"])
    with patch("requests.get", return_value=fake_response(206, MP4)):
        result = RuleVideoLinkAccessible.eval(data)
    assert result.status is False
    assert result.label == [QualityLabel.QUALITY_GOOD]
    assert "All 1 video URLs are accessible." in result.reason[0]


@pytest.mark.parametrize("body", [MP4, WEBM, b"FLV\x01" + b"\x00" * 100, M3U8])
def test_video_accepts_every_video_container(body):
    data = Data(videos_url=["https://cdn.example/a.vid"])
    with patch("requests.get", return_value=fake_response(200, body)):
        result = RuleVideoLinkAccessible.eval(data)
    assert result.status is False
    assert result.label == [QualityLabel.QUALITY_GOOD]


def test_video_field_holding_jpeg_is_dead():
    data = Data(videos_url=["https://cdn.example/poster.mp4"])
    with patch("requests.get", return_value=fake_response(200, JPEG)):
        result = RuleVideoLinkAccessible.eval(data)
    assert result.status is True
    assert result.label == ["QUALITY_BAD_EFFECTIVENESS.RuleVideoLinkAccessible"]
    assert "wrong_media_type" in result.reason[0]


def test_video_heif_image_is_not_accepted_as_video():
    data = Data(videos_url=["https://cdn.example/a.mp4"])
    with patch("requests.get", return_value=fake_response(200, HEIC)):
        result = RuleVideoLinkAccessible.eval(data)
    assert result.status is True
    assert "wrong_media_type" in result.reason[0]


def test_video_expired_signature_is_dead_without_request():
    url = "https://sns-video.example.com/a.mp4?sign=abc&t=5f5e1000"
    with patch("requests.get") as get:
        result = RuleVideoLinkAccessible.eval(Data(videos_url=[url]))
    get.assert_not_called()
    assert result.status is True
    assert "signature_expired" in result.reason[0]


def test_video_5xx_is_transient_not_dead():
    data = Data(videos_url=["https://cdn.example/a.mp4"])
    with patch("requests.get", return_value=fake_response(502, b"")):
        result = RuleVideoLinkAccessible.eval(data)
    assert result.status is False
    assert_inconclusive(result)


PLAYER_URL = "https://v.qq.com/txp/iframe/player.html?vid=x0123abcd"
WEIXIN_PLAYER_URL = "https://mp.weixin.qq.com/mp/readtemplate?action=appmsg_video&vid=y9876wxyz"


def _media_api_payload(playable=True):
    if playable:
        return '{"s":"o","vl":{"vi":[{"ti":"demo","dur":60,"fn":"12345"}]}}'
    return '{"s":"d","code":"-1","msg":"video not found","vl":{"vi":[]}}'


def test_video_player_shell_is_resolved_through_media_api():
    """Player shells always answer 200, so the media API decides playability."""
    with patch("requests.get", return_value=fake_response(200, text=_media_api_payload(True))) as get:
        result = RuleVideoLinkAccessible.eval(Data(videos_url=[PLAYER_URL]))
    assert get.call_count == 1
    assert get.call_args.args[0].startswith("https://h5vv6.video.qq.com/getinfo?vid=x0123abcd")
    assert get.call_args.kwargs["headers"]["Referer"] == "https://v.qq.com/"
    assert result.status is False
    assert result.label == [QualityLabel.QUALITY_GOOD]


def test_video_weixin_player_shell_is_resolved_through_media_api():
    with patch("requests.get", return_value=fake_response(200, text=_media_api_payload(True))) as get:
        result = RuleVideoLinkAccessible.eval(Data(videos_url=[WEIXIN_PLAYER_URL]))
    assert get.call_args.args[0].startswith("https://h5vv6.video.qq.com/getinfo?vid=y9876wxyz")
    assert result.status is False


@pytest.mark.parametrize(
    "shell_url,vid",
    [
        ("https://v.qq.com/iframe/player.html?width=500&height=375&auto=0&vid=g3187eymx9m", "g3187eymx9m"),
        ("https://mp.weixin.qq.com/cgi-bin/readtemplate?t=tmpl/video_tmpl&vid=wxv_4522859281502912513", "wxv_4522859281502912513"),
    ],
)
def test_video_extra_player_shells_are_resolved_through_media_api(shell_url, vid):
    with patch("requests.get", return_value=fake_response(200, text=_media_api_payload(True))) as get:
        result = RuleVideoLinkAccessible.eval(Data(videos_url=[shell_url]))
    assert get.call_args.args[0].startswith(f"https://h5vv6.video.qq.com/getinfo?vid={vid}")
    assert result.status is False
    assert result.label == [QualityLabel.QUALITY_GOOD]


def test_video_player_shell_unavailable_is_dead():
    with patch("requests.get", return_value=fake_response(200, text=_media_api_payload(False))):
        result = RuleVideoLinkAccessible.eval(Data(videos_url=[PLAYER_URL]))
    assert result.status is True
    assert "video_unavailable" in result.reason[0]
    assert "video not found" in result.reason[0]


def test_video_player_shell_strips_qzoutputjson_wrapper():
    body = "QZOutputJson=" + _media_api_payload(True) + ";"
    with patch("requests.get", return_value=fake_response(200, text=body)):
        result = RuleVideoLinkAccessible.eval(Data(videos_url=[PLAYER_URL]))
    assert result.status is False
    assert result.label == [QualityLabel.QUALITY_GOOD]


def test_video_player_shell_without_vid_is_transient():
    url = "https://v.qq.com/txp/iframe/player.html"
    with patch("requests.get") as get:
        result = RuleVideoLinkAccessible.eval(Data(videos_url=[url]))
    get.assert_not_called()
    assert result.status is False
    assert_inconclusive(result)
    assert "unverifiable_player_url" in result.reason[1]


def test_video_media_api_transport_error_is_transient():
    with patch("requests.get", side_effect=requests.Timeout("timed out")):
        result = RuleVideoLinkAccessible.eval(Data(videos_url=[PLAYER_URL]))
    assert result.status is False
    assert_inconclusive(result)
    assert "player_probe_error" in " ".join(result.reason)


def test_video_media_api_unparsable_body_is_transient():
    with patch("requests.get", return_value=fake_response(200, text="not json at all")):
        result = RuleVideoLinkAccessible.eval(Data(videos_url=[PLAYER_URL]))
    assert result.status is False
    assert_inconclusive(result)


def test_video_direct_qpic_mp4_is_probed_by_bytes():
    url = "https://mpvideo.qpic.cn/abc.mp4?dis_t=1900000000&dis_sign=x"
    with patch("requests.get", return_value=fake_response(206, MP4)) as get:
        result = RuleVideoLinkAccessible.eval(Data(videos_url=[url]))
    assert get.call_count == 1
    assert result.status is False
    assert result.label == [QualityLabel.QUALITY_GOOD]


def test_video_key_list_config_selects_fields(restore_config):
    """key_list points the rule at un-normalized field names."""
    set_config(RuleVideoLinkAccessible, key_list=["videos_array"])
    data = Data(videos_array=["https://cdn.example/a.mp4"], videos_url=["https://cdn.example/ignored.mp4"])
    with patch("requests.get", return_value=fake_response(200, MP4)) as get:
        RuleVideoLinkAccessible.eval(data)
    assert get.call_count == 1
    assert get.call_args.args[0] == "https://cdn.example/a.mp4"


def test_player_shell_in_image_field_is_not_media_without_request():
    """A player shell is a video page; an image field holding one is a type mismatch."""
    with patch("requests.get") as get:
        outcome = check_media_url(WEIXIN_PLAYER_URL, expect="image")
    get.assert_not_called()
    assert outcome.state == STATE_DEAD
    assert outcome.reason == "not_media"


def test_image_rule_flags_player_shell_in_image_field():
    """The image rule must not resolve playability through the video media API."""
    with patch("requests.get") as get:
        result = RuleImageLinkAccessible.eval(Data(images_url=[PLAYER_URL]))
    get.assert_not_called()
    assert result.status is True
    assert "not_media" in result.reason[0]


# --- shared probe contract ------------------------------------------------


def test_invalid_and_empty_urls_are_dead():
    from dingo.model.rule.utils.media_probe import check_media_url

    assert check_media_url("", "image").reason == "empty_url"
    assert check_media_url(None, "image").reason == "empty_url"
    assert check_media_url("/local/a.jpg", "image").reason == "invalid_url"
    assert check_media_url("ftp://cdn.example/a.jpg", "image").reason == "invalid_url"


def test_check_media_url_states_are_from_the_known_vocabulary():
    with patch("requests.get", return_value=fake_response(200, JPEG)):
        assert check_state("https://cdn.example/a.jpg", "image") == STATE_OK
    with patch("requests.get", return_value=fake_response(404, HTML)):
        assert check_state("https://cdn.example/a.jpg", "image") == STATE_DEAD
    with patch("requests.get", return_value=fake_response(503, b"")):
        assert check_state("https://cdn.example/a.jpg", "image") == STATE_TRANSIENT


def check_state(url, expect):
    from dingo.model.rule.utils.media_probe import check_media_url

    return check_media_url(url, expect=expect).state
