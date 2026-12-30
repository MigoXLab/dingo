"""HTTP probing helpers shared by the media-link accessibility rules.

Three facts from connectivity surveys over real UGC corpora drive the design:

* a 2xx response is not proof of usable media -- CDNs serve HTML error pages or
  a JSON ``{"code": 40301}`` body with status 200, so the first bytes are sniffed;
* a 5xx or a timeout is a transient CDN state, never bad data;
* some links are dead before a single packet is sent (signed CDN URLs carry
  ``dis_t`` / ``t`` / ``expire`` timestamps), while Tencent player shells always
  answer 200 and must be resolved through the media API instead.
"""

import json
import re
import time
from typing import NamedTuple, Optional
from urllib.parse import parse_qs, urlparse

import requests

STATE_OK = "ok"
STATE_DEAD = "dead"
STATE_TRANSIENT = "transient"

URL_PREFIXES = ("http://", "https://")

PROBE_BYTES = 4096
MIN_MEDIA_BYTES = 512
ERROR_BODY_BYTES = 400

DESKTOP_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
WECHAT_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 16_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
             "Mobile/15E148 MicroMessenger/8.0.49(0x18003129) NetType/WIFI Language/zh_CN")

_MAGIC_SIGNATURES = [
    (b"\xff\xd8\xff", "jpeg"),
    (b"\x89PNG\r\n\x1a\n", "png"),
    (b"GIF87a", "gif"),
    (b"GIF89a", "gif"),
    (b"BM", "bmp"),
    (b"II*\x00", "tiff"),
    (b"MM\x00*", "tiff"),
    (b"\x00\x00\x01\x00", "ico"),
    (b"\x1aE\xdf\xa3", "webm"),
    (b"FLV", "flv"),
]

# ISOBMFF ``ftyp`` brands: HEIF/AVIF share the MP4 container, so the brand is
# the only way to keep an iPhone photo from being counted as a video.
_HEIF_BRANDS = ("heic", "heix", "heim", "heis", "mif1", "msf1")
_AVIF_BRANDS = ("avif", "avis")

IMAGE_FORMATS = frozenset({"jpeg", "png", "gif", "webp", "bmp", "tiff", "ico", "svg", "heif", "avif"})
VIDEO_FORMATS = frozenset({"mp4", "webm", "flv", "avi", "m3u8", "mpd"})
NOT_MEDIA_FORMATS = frozenset({"html", "xml", "json"})

# Static player shells: they return 200 even when the video is gone, so the
# real answer lives in the Tencent media API.
# ``v.qq.com/iframe/player.html`` is the external embed player: same always-200
# HTML shell, same ``vid`` query parameter, same media API behind it.
_PLAYER_SHELLS = (("mp.weixin.qq.com", "/mp/readtemplate"),
                  ("mp.weixin.qq.com", "/cgi-bin/readtemplate"),
                  ("v.qq.com", "/txp/iframe/player.html"),
                  ("v.qq.com", "/iframe/player.html"))
_TENCENT_GETINFO = "https://h5vv6.video.qq.com/getinfo"

_TRANSIENT_STATUS = frozenset({429, 500, 502, 503, 504})
# Tencent CDN hosts sign with ``dis_k`` + ``dis_t``; the mini-program image CDN
# (``*.wxapp.tc.qq.com``) sends only ``dis_k``, while ``mpvideo.qpic.cn`` also
# adds an ``auth_key`` alias. Missing ``dis_k`` turns every expired mini-program
# image into a pointless HTTP 403 instead of a request-free verdict.
_SIGNATURE_PARAMS = ("sign", "signature", "token", "auth_key", "wssecret", "dis_sign", "dis_k")
_EXPIRY_PARAMS = ("dis_t", "expire", "expires", "deadline", "t")
_DNS_MARKERS = ("name or service not known", "nodename nor servname", "failed to resolve",
                "getaddrinfo failed", "name resolution")
# 2001-01-01 .. 2100-01-01; a hex-looking id such as ``cafe`` parses to 51966
# and must not be read as a 1970 timestamp.
_EPOCH_RANGE = (978307200, 4102444800)
_MARKUP_TAGS = ((b"<svg", "svg"), (b"<mpd", "mpd"), (b"<html", "html"), (b"<!doctype html", "html"))


class ProbeOutcome(NamedTuple):
    """Result of probing a single media URL."""

    state: str
    reason: str
    detail: str = ""
    status: Optional[int] = None
    fmt: str = ""
    size: Optional[int] = None


def _outcome(state: str, reason: str, detail: str = "", **extra) -> ProbeOutcome:
    return ProbeOutcome(state=state, reason=reason, detail=detail, **extra)


def _backoff(attempt: int, base: float = 0.8) -> None:
    time.sleep(min(base * attempt, 4.0))


# --- URL normalisation -----------------------------------------------------


def sanitize_url(url: object) -> str:
    """Repair the escaped-ampersand corruption some ETL pipelines introduce."""
    if not isinstance(url, str):
        return ""
    text = url.strip()
    # Literal ``\x26`` escapes survive some crawlers verbatim; ``\x26amp;`` must
    # be repaired before ``\x26`` so it collapses to a single ``&``.
    for broken in ("\\x26amp;", "\\x26", "&amp;"):
        text = text.replace(broken, "&")
    return text


def iter_media_urls(value: object):
    """Yield every HTTP(S) URL nested in a string / list / dict field."""
    if value is None:
        return
    if isinstance(value, str):
        text = sanitize_url(value)
        if text.startswith(URL_PREFIXES):
            yield text
        return
    if isinstance(value, dict):
        for nested in value.values():
            yield from iter_media_urls(nested)
        return
    if isinstance(value, (list, tuple, set)):
        for nested in value:
            yield from iter_media_urls(nested)


def expired_signature_reason(url: str, now: Optional[float] = None) -> str:
    """Detect an already-expired signed CDN URL without sending a request.

    Only fires when the URL clearly is signed (it carries a signature
    parameter) and the timestamp parses into a plausible epoch, so an unrelated
    ``t=`` query parameter can never mark a live link as dead.
    """
    query = {k.lower(): v for k, v in parse_qs(urlparse(url).query).items()}
    if not any(name in query for name in _SIGNATURE_PARAMS):
        return ""
    now = time.time() if now is None else now
    for name in _EXPIRY_PARAMS:
        for raw in query.get(name, []):
            epoch = _parse_epoch(raw)
            if epoch is not None and epoch < now:
                when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(epoch))
                return f"signed URL expired at {when} ({name}={raw})"
    return ""


def _parse_epoch(raw: str) -> Optional[float]:
    """Parse a decimal or hex epoch timestamp, rejecting implausible values."""
    value = None
    for base in (10, 16):
        try:
            value = int(raw.strip(), base)
            break
        except ValueError:
            continue
    else:
        return None
    if not _EPOCH_RANGE[0] <= value <= _EPOCH_RANGE[1]:
        return None
    return float(value)


# --- content sniffing ------------------------------------------------------


def sniff_format(head: bytes) -> str:
    """Identify the container from the first bytes of the response body."""
    if not head:
        return ""
    if head[:4] == b"RIFF":
        fourcc = head[8:12]
        if fourcc == b"WEBP":
            return "webp"
        if fourcc == b"AVI ":
            return "avi"
        return "riff"
    if len(head) >= 12 and head[4:8] == b"ftyp":
        brand = head[8:12].decode("latin-1", "replace").strip()
        if brand in _HEIF_BRANDS:
            return "heif"
        if brand in _AVIF_BRANDS:
            return "avif"
        return "mp4"
    for signature, name in _MAGIC_SIGNATURES:
        if head.startswith(signature):
            return name
    markup = head[:2048]
    stripped = markup.lstrip()
    if stripped.startswith(b"#EXTM3U"):
        return "m3u8"
    if stripped[:1] == b"<":
        low = re.sub(rb"<!--.*?-->", b"", markup.lower(), flags=re.S)
        # The first tag is the outermost one: an HTML page may contain an inline <svg>
        found = [(low.find(tag), name) for tag, name in _MARKUP_TAGS if tag in low]
        return min(found)[1] if found else "xml"
    if stripped[:1] in (b"{", b"["):
        return "json"
    return "unknown"


def _read_prefix(response: requests.Response, limit: int) -> bytes:
    buffer = b""
    for chunk in response.iter_content(chunk_size=min(limit, 8192)):
        buffer += chunk or b""
        if len(buffer) >= limit:
            break
    return buffer[:limit]


def _total_size(response: requests.Response) -> Optional[int]:
    content_range = response.headers.get("content-range", "")
    if "/" in content_range:
        tail = content_range.rsplit("/", 1)[1].strip()
        if tail.isdigit():
            return int(tail)
    content_length = response.headers.get("content-length", "")
    return int(content_length) if content_length.isdigit() else None


def _is_success(status: int) -> bool:
    return 200 <= status < 300


def _is_dns_error(exc: Exception) -> bool:
    text = f"{type(exc).__name__}: {exc}".lower()
    return any(marker in text for marker in _DNS_MARKERS)


def _expected_formats(expect: str) -> frozenset:
    if expect == "image":
        return IMAGE_FORMATS
    if expect == "video":
        return VIDEO_FORMATS
    return IMAGE_FORMATS | VIDEO_FORMATS


def _headers_for(url: str) -> dict:
    """Per-host headers; several CDNs reject requests without a browser UA."""
    host = (urlparse(url).hostname or "").lower()
    if "xhscdn" in host or "xiaohongshu" in host or "rednotecdn" in host:
        return {"User-Agent": DESKTOP_UA, "Referer": "https://www.xiaohongshu.com/"}
    if "qpic.cn" in host or "weixin.qq.com" in host or "wechat" in host:
        return {"User-Agent": WECHAT_UA, "Referer": "https://mp.weixin.qq.com/"}
    if "qq.com" in host or "qcloud" in host:
        return {"User-Agent": DESKTOP_UA, "Referer": "https://v.qq.com/"}
    return {"User-Agent": DESKTOP_UA}


# --- probing ---------------------------------------------------------------


def is_player_shell(url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    path = parsed.path.lower()
    return any(host.endswith(shell_host) and shell_path in path for shell_host, shell_path in _PLAYER_SHELLS)


def resolve_tencent_video(url: str, timeout: float, attempts: int) -> ProbeOutcome:
    """Ask the Tencent media API whether a player-shell URL still has a video."""
    vid = (parse_qs(urlparse(url).query).get("vid") or [""])[0]
    if not vid:
        return _outcome(STATE_TRANSIENT, "unverifiable_player_url",
                        "player shell URL carries no vid, playability cannot be checked")
    endpoint = f"{_TENCENT_GETINFO}?vid={vid}&platform=11&defn=fhd&fhdswitch=1&show1080p=1&dtype=3&sphls=2&spwm=4&otype=json"
    last = "unknown error"
    for attempt in range(1, attempts + 1):
        try:
            response = requests.get(endpoint, headers={"User-Agent": DESKTOP_UA, "Referer": "https://v.qq.com/"},
                                    timeout=timeout)
            if response.status_code in _TRANSIENT_STATUS:
                last = f"HTTP {response.status_code}"
                _backoff(attempt)
                continue
            if not _is_success(response.status_code):
                return _outcome(STATE_DEAD, f"http_{response.status_code}",
                                f"media API returned HTTP {response.status_code}", status=response.status_code)
            text = response.text.strip()
            if text.startswith("QZOutputJson="):
                text = text[len("QZOutputJson="):].rstrip(";")
            payload = json.loads(text)
            items = ((payload.get("vl") or {}).get("vi")) or []
            if items and payload.get("s", "o") == "o":
                return _outcome(STATE_OK, "ok", f"media API reports vid={vid} playable", status=200, fmt="mp4")
            message = payload.get("msg") or payload.get("code") or "no playable stream"
            return _outcome(STATE_DEAD, "video_unavailable",
                            f"media API reports vid={vid} unavailable: {message}", status=200)
        except requests.RequestException as exc:
            last = f"{type(exc).__name__}: {str(exc)[:140]}"
        except ValueError as exc:
            last = f"unparsable media API response: {exc}"
        _backoff(attempt)
    return _outcome(STATE_TRANSIENT, "player_probe_error", last)


def _probe_bytes(url: str, expect: str, timeout: float, attempts: int) -> ProbeOutcome:
    """Ranged GET + magic-byte sniff. HEAD is skipped: some CDNs reject it."""
    headers = _headers_for(url)
    headers["Range"] = f"bytes=0-{PROBE_BYTES - 1}"
    allowed = _expected_formats(expect)
    last = "unknown error"

    for attempt in range(1, attempts + 1):
        response = None
        try:
            response = requests.get(url, headers=headers, timeout=timeout, allow_redirects=True, stream=True)
            status = response.status_code
            if _is_success(status):
                head = _read_prefix(response, PROBE_BYTES)
                size = _total_size(response)
                fmt = sniff_format(head)
                if not head:
                    return _outcome(STATE_DEAD, "empty_body", "HTTP 2xx with an empty body", status=status)
                if fmt in NOT_MEDIA_FORMATS:
                    return _outcome(STATE_DEAD, "not_media", f"HTTP {status} body is {fmt}, not media",
                                    status=status, fmt=fmt)
                if fmt in ("", "unknown", "riff"):
                    return _outcome(STATE_DEAD, "unrecognized_bytes",
                                    "HTTP 2xx body has no known media magic bytes", status=status, fmt=fmt or "unknown")
                if fmt not in allowed:
                    return _outcome(STATE_DEAD, "wrong_media_type", f"expected a {expect} URL but the body is {fmt}",
                                    status=status, fmt=fmt, size=size)
                if size is not None and size < MIN_MEDIA_BYTES:
                    return _outcome(STATE_OK, "ok_tiny_placeholder", f"{fmt} object is only {size} bytes",
                                    status=status, fmt=fmt, size=size)
                return _outcome(STATE_OK, "ok", fmt, status=status, fmt=fmt, size=size)

            if status in _TRANSIENT_STATUS:
                last = f"HTTP {status}"
                _backoff(attempt)
                continue

            if status in (403, 498) and expired_signature_reason(url):
                reason, detail = "signature_expired", f"HTTP {status} on a signed URL whose timestamp has passed"
            else:
                reason, detail = f"http_{status}", f"HTTP {status}"
            snippet = _read_prefix(response, ERROR_BODY_BYTES).decode("utf-8", "replace").strip()[:160]
            if snippet:
                detail = f"{detail}: {snippet}"
            return _outcome(STATE_DEAD, reason, detail, status=status)
        except requests.Timeout as exc:
            last = f"timeout: {type(exc).__name__}"
        except requests.RequestException as exc:
            if _is_dns_error(exc):
                return _outcome(STATE_DEAD, "dns_unresolvable", f"host does not resolve: {str(exc)[:140]}")
            last = f"{type(exc).__name__}: {str(exc)[:140]}"
        finally:
            if response is not None:
                response.close()
        _backoff(attempt, 0.6)

    if last == "HTTP 429":
        reason = "http_429"
    elif last.startswith("HTTP "):
        reason = "http_5xx"
    elif last.startswith("timeout"):
        reason = "timeout"
    else:
        reason = "network_error"
    return _outcome(STATE_TRANSIENT, reason, f"still failing after {attempts} attempts: {last}")


def check_media_url(url: object, expect: str = "any", timeout: float = 10.0, attempts: int = 3) -> ProbeOutcome:
    """Probe one media URL and classify it as ok / dead / transient.

    ``dead`` means the link is permanently broken, i.e. bad data. ``transient``
    means the probe itself could not get a stable answer (rate limiting, 5xx,
    timeout) -- an infrastructure state, never a data quality verdict.
    """
    clean = sanitize_url(url)
    if not clean:
        return _outcome(STATE_DEAD, "empty_url", "field holds no URL")
    if not clean.startswith(URL_PREFIXES):
        return _outcome(STATE_DEAD, "invalid_url", f"not an HTTP(S) URL: {clean[:120]}")

    if is_player_shell(clean):
        # A player shell is a video page, so for an image field it is a type
        # mismatch, not a playability question: answer without any request.
        if expect == "image":
            return _outcome(STATE_DEAD, "not_media", "player shell URL is a video page, not an image", status=200)
        return resolve_tencent_video(clean, timeout, attempts)

    expiry = expired_signature_reason(clean)
    if expiry:
        return _outcome(STATE_DEAD, "signature_expired", expiry)

    return _probe_bytes(clean, expect, timeout, attempts)
