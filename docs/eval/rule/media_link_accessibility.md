# Media Link Accessibility Rules

Two rules share one probing core (`dingo/model/rule/rule_media_url.py`, helpers in
`dingo/model/rule/utils/media_probe.py`): they answer the question "can this link still be
fetched as the media it claims to be?" for every image / video URL carried by a record.

## Rules Introduction

| Rule | Metric type | Default field | Accepted containers | Special handling |
|------|-------------|---------------|---------------------|------------------|
| `RuleImageLinkAccessible` | `IMG_EFFECTIVENESS` | `images_url` | jpeg, png, gif, webp, bmp, tiff, ico, svg, heif, avif | A video player-shell URL inside an image field is a type mismatch (`not_media`) and is answered without any request |
| `RuleVideoLinkAccessible` | `EFFECTIVENESS` | `videos_url` | mp4, webm, flv, avi, m3u8, mpd | Tencent player shells (`mp.weixin.qq.com/mp/readtemplate`, `v.qq.com/txp/iframe/player.html`, `v.qq.com/iframe/player.html`) always answer HTTP 200, so they are resolved through the `h5vv6.video.qq.com/getinfo` media API instead of being trusted |

Three facts from connectivity surveys over real UGC corpora drive the design:

* a `2xx` status is not proof of usable media - CDNs serve HTML error pages or a JSON
  `{"code": 40301}` body with status 200, so the first 4 KiB of every successful response are
  sniffed for container magic bytes;
* a `5xx`, `429` or timeout is a transient CDN / network state, never bad data;
* some links are dead before a single packet is sent - signed CDN URLs carry an expiry
  timestamp (`dis_t`, `expire`, `expires`, `deadline`, `t`), and a timestamp that has already
  passed is reported without any request.

### Verdict model

Every URL ends in exactly one of three states:

| State | Meaning | Effect on the record |
|-------|---------|----------------------|
| `ok` | Fetched (ranged GET) and the body carries the expected container magic bytes | counted in `statistics.ok` |
| `dead` | Permanently broken: HTTP 4xx, expired CDN signature, unresolvable host, or a 2xx body that is not the expected media | record is labelled `QUALITY_BAD_EFFECTIVENESS.<rule>` |
| `transient` | The probe never got a stable answer (429 / 5xx / timeout after all attempts) | counted in `statistics.transient`; if the record has no `dead` URL it is marked not-applicable (`probe_inconclusive`) instead of good or bad |

`statistics` on every record reports `{total, ok, dead, transient}` at URL level, so corpus
totals are exact even when the human-readable `reason` list is truncated (see limitations).

### Reason codes

| Code | State | Meaning |
|------|-------|---------|
| `ok` | ok | Fetched and validated |
| `ok_tiny_placeholder` | ok | Valid container but smaller than 512 bytes (placeholder image) |
| `empty_url` / `invalid_url` | dead | Field holds no URL / not an HTTP(S) URL |
| `dns_unresolvable` | dead | Host name does not resolve |
| `signature_expired` | dead | Signed CDN URL whose expiry timestamp has passed; reported without a request |
| `empty_body` | dead | HTTP 2xx with an empty body |
| `not_media` | dead | HTTP 2xx body is HTML / XML / JSON, i.e. an error page rather than media |
| `unrecognized_bytes` | dead | HTTP 2xx body matches no known container magic bytes |
| `wrong_media_type` | dead | Body is media but of the other family (e.g. a video in an image field) |
| `http_<status>` | dead | Permanent HTTP failure, e.g. `http_403`, `http_404`, `http_498` |
| `video_unavailable` | dead | Tencent media API reports the player-shell `vid` as unavailable |
| `unverifiable_player_url` | transient | Player-shell URL carries no `vid`, playability cannot be checked |
| `player_probe_error` | transient | Tencent media API transport / parse failure |
| `http_429` / `http_5xx` / `timeout` / `network_error` | transient | Rate limiting, server error, timeout or other network failure after all attempts |

### Configuration (`dynamic_config`)

| Key | Default | Description |
|-----|---------|-------------|
| `key_list` | `["images_url"]` / `["videos_url"]` | Fields to scan; dotted paths such as `payload.images_url` are supported for nested records |
| `timeout` | `10.0` | Per-request timeout in seconds |
| `attempts` | `3` | Attempts per URL, with backoff, before a URL is called `transient` |
| `max_workers` | `8` | Probe threads per record |

### Corpus contract

Image URLs live in `images_url` and video URLs in `videos_url`, each a list of URL strings.
Callers normalize their own field names into that shape beforehand
(`examples/media_link/normalize_fields.py` is a mapping-driven helper for that step); without
normalization, `key_list` can point the rule at any other field, including a dotted path.

## Evaluation Results

### Definitions

| Term | Description |
|------|-------------|
| URL-level dead rate | `dead / total` over all probed URLs of a corpus |
| Record-level bad | records with at least one `dead` URL, divided by all evaluated records |
| transient | probes without a stable answer; never counted as bad data |

### Results

| Corpus | Records | Image URLs | Image dead | Video URLs | Video dead | Transient |
|--------|---------|------------|------------|------------|------------|-----------|
| WeChat articles (2026-12-07) | 2,000 | 16,412 | 382 (2.33%) | 45 | 41 (91.1%) | 0 |
| WeChat articles (2026-12-02) | 10,000 | 81,091 | 1,393 (1.72%) | 222 | 203 (91.4%) | 0 |
| Xiaohongshu notes (2026-12-02) | 10,000 | 32,485 | 76 (0.23%) | 1 | 1 | 0 |
| Zhihu answers (2026-12) | 50 | 148 | 0 | 0 | 0 | 0 |

Record-level bad rates for the 2,000-record WeChat corpus: 75/2,000 (3.75%) for
`RuleImageLinkAccessible` and 30/2,000 (1.50%) for `RuleVideoLinkAccessible`.

### What the dead links actually were

* **WeChat images**: every dead image URL is a `*.wxapp.tc.qq.com` signed mini-program CDN link
  (`dis_k` signature + `dis_t` expiry) whose timestamp had already passed - expiry months
  three to six months before the 2026-12 probe date. Re-probing with desktop / mobile user agents
  and with or without `Referer` returns the same empty-body `403`, i.e. the source is gone
  rather than hotlink-protected; such URLs are now classified `signature_expired` without any
  request. The remaining hosts (`mmbiz.qpic.cn`, `mmecoa.qpic.cn`, `res.wx.qq.com`) produced no
  dead links.
* **Xiaohongshu images**: 43 `http_403` whose body is
  `{"message":"download origin failed because forbidden","code":1603009}` (the CDN can no longer
  fetch the origin object), 31 `signature_expired`, 1 `http_498`, 1 `dns_unresolvable`. The 403s
  are likewise insensitive to user agent and `Referer`.
* **WeChat videos**: dead links are dominated by `mp.weixin.qq.com/mp/readtemplate` player
  shells whose media API answers "该内容暂不可观看" (`video_unavailable`), plus `mpvideo.qpic.cn`
  direct links with expired signatures.

## Evaluation Method

```python
from dingo.config import InputArgs
from dingo.exec import Executor

input_data = {
    "task": "media_link",
    "eval_group": "default",
    "evals": ["RuleImageLinkAccessible", "RuleVideoLinkAccessible"],
    "input_path": "corpus_normalized.jsonl",
    "save_data": True,
    "save_raw": True,
    "max_workers": 20,
    "batch_size": 20,
    "data_format": "jsonl",
    "column_content": "content",
}
input_args = InputArgs(**input_data)
executor = Executor.exec_map["local"](input_args)
result = executor.execute()
print(result)
```

Runnable per-rule examples with CLI flags (`--input`, `--keys`, `--timeout`, `--attempts`,
`--workers`) and a 7-record fixture covering every verdict live in
`examples/media_link/eval_image_link.py` and `examples/media_link/eval_video_link.py`.

## Known Limitations

* Player-shell resolution only covers Tencent hosts; other platforms' always-200 shells are
  probed as plain URLs and may be misjudged.
* `h5vv6.video.qq.com/getinfo` is an unofficial endpoint; when it fails the record is marked
  `transient` (not-applicable), never bad.
* A `403` is reported as `http_403` without distinguishing "source gone" from "access policy
  rejected"; on the corpora above both probes (with and without browser headers) agreed, so no
  retry is performed.
* The `reason` list keeps at most 10 URLs per record per state; use `statistics` for exact
  corpus totals.
* Expiry detection relies on a signature-parameter whitelist
  (`sign`, `signature`, `token`, `auth_key`, `wssecret`, `dis_sign`, `dis_k`) plus an epoch
  plausibility range, so an unknown signing scheme is still probed over HTTP.
* There is no cross-record URL cache: a URL repeated in several records is probed once per
  record (measured duplication is ~1% on the corpora above, so the extra requests are minor).
