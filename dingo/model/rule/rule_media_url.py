"""Rules that check whether image / video links in a record are still accessible.

Both rules share the probing core in :mod:`dingo.model.rule.utils.media_probe`
and differ only in which fields they scan and which container families they
accept. A link is reported bad only when it is *permanently* broken: a 4xx, an
expired CDN signature, an unresolvable host, or a 2xx body that is not the
expected media. Rate limiting, 5xx and timeouts only mean the probe could not
get a stable answer, so such a record is marked not-applicable
(``not_applicable_code="probe_inconclusive"``) instead of being counted as bad
data.

Corpus contract: image URLs live in ``images_url`` and video URLs in
``videos_url``, each a list of URL strings. Callers normalize their own field
names into that shape beforehand; ``key_list`` remains available to point a
rule at any other field (including a dotted path) without preprocessing.
"""

from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import List, Optional, Tuple

from dingo.config.input_args import EvaluatorRuleArgs
from dingo.io import Data
from dingo.io.output.eval_detail import EvalDetail, QualityLabel
from dingo.model import Model
from dingo.model.rule.base import BaseRule
from dingo.model.rule.utils.media_probe import STATE_DEAD, STATE_OK, STATE_TRANSIENT, ProbeOutcome, check_media_url, iter_media_urls

# Canonical media fields, see the module docstring.
DEFAULT_IMAGE_FIELDS = ["images_url"]
DEFAULT_VIDEO_FIELDS = ["videos_url"]

DEFAULT_TIMEOUT = 10.0
DEFAULT_ATTEMPTS = 3
DEFAULT_MAX_WORKERS = 8

# One record can carry dozens of media links; keep the reason list readable.
MAX_REPORTED_URLS = 10


class BaseMediaLinkRule(BaseRule):
    """Shared implementation for the image / video link accessibility rules."""

    # Which container family the probed bytes must belong to.
    expected_media = "any"
    # Fields scanned when the evaluator config does not set ``key_list``.
    # Each entry is a field name or a dotted path into a nested record.
    default_fields: List[str] = []

    _required_fields = []

    @classmethod
    def eval(cls, input_data: Data) -> EvalDetail:
        res = EvalDetail(metric=cls.__name__)
        fields = cls.dynamic_config.key_list or list(cls.default_fields)
        urls = cls._collect_urls(input_data, fields)
        res.statistics = {"total": len(urls), "ok": 0, "dead": 0, "transient": 0}
        if not urls:
            res.label = [QualityLabel.QUALITY_GOOD]
            res.reason = [f"No {cls.expected_media} URL found in fields: {', '.join(fields)}."]
            return res

        timeout, attempts, max_workers = cls._probe_settings()
        outcomes = cls._probe_all(urls, timeout, attempts, max_workers)
        dead = [(url, out) for url, out in outcomes if out.state == STATE_DEAD]
        transient = [(url, out) for url, out in outcomes if out.state == STATE_TRANSIENT]
        # Accessible but worth reporting, e.g. a 1x1 placeholder served as a photo.
        noteworthy = [(url, out) for url, out in outcomes if out.state == STATE_OK and out.reason != "ok"]
        res.statistics = {
            "total": len(urls),
            "ok": len(urls) - len(dead) - len(transient),
            "dead": len(dead),
            "transient": len(transient),
        }

        if dead:
            res.status = True
            res.label = [f"{cls.metric_type}.{cls.__name__}"]
            res.reason = cls._format_reasons(dead)
            if transient:
                res.reason.append(cls._transient_note(transient, len(urls)))
        elif transient:
            # The probe never got a stable answer. That says something about the
            # network, not about the record, so keep it out of the aggregation
            # denominator rather than passing or failing it.
            res.applicable = False
            res.not_applicable_kind = "execution_error"
            res.not_applicable_code = "probe_inconclusive"
            res.reason = [cls._transient_note(transient, len(urls))]
            res.reason += cls._format_reasons(transient)
        else:
            res.label = [QualityLabel.QUALITY_GOOD]
            res.reason = [f"All {len(urls)} {cls.expected_media} URLs are accessible."]
            res.reason += cls._format_reasons(noteworthy)
        return res

    @classmethod
    def _probe_settings(cls) -> Tuple[float, int, int]:
        config = cls.dynamic_config
        timeout = float(getattr(config, "timeout", None) or DEFAULT_TIMEOUT)
        attempts = int(getattr(config, "attempts", None) or DEFAULT_ATTEMPTS)
        max_workers = int(getattr(config, "max_workers", None) or DEFAULT_MAX_WORKERS)
        return timeout, max(1, attempts), max(1, max_workers)

    @classmethod
    def _collect_urls(cls, input_data: Data, fields: List[str]) -> List[str]:
        record = input_data.to_dict()
        seen: List[str] = []
        found = set()
        for name in fields:
            for url in iter_media_urls(cls._resolve_field(record, name)):
                if url not in found:
                    found.add(url)
                    seen.append(url)
        return seen

    @staticmethod
    def _resolve_field(record: dict, path: str):
        """Read a field by name, or by dotted path for nested records.

        The corpus contract is a flat ``images_url`` / ``videos_url`` list, but
        ``key_list`` also accepts a dotted path such as ``"payload.images_url"``
        so a nested record can still be probed without normalizing it first.
        """
        value = record
        for part in path.split("."):
            if not isinstance(value, dict) or part not in value:
                return None
            value = value[part]
        return value

    @classmethod
    def _probe_all(cls, urls: List[str], timeout: float, attempts: int, max_workers: int) -> List[Tuple[str, ProbeOutcome]]:
        if len(urls) == 1:
            return [(urls[0], cls._probe(urls[0], timeout, attempts))]
        outcomes: List[Optional[ProbeOutcome]] = [None] * len(urls)
        with ThreadPoolExecutor(max_workers=min(max_workers, len(urls))) as pool:
            futures = {pool.submit(cls._probe, url, timeout, attempts): index for index, url in enumerate(urls)}
            for future in as_completed(futures):
                outcomes[futures[future]] = future.result()
        return list(zip(urls, outcomes))

    @classmethod
    def _probe(cls, url: str, timeout: float, attempts: int) -> ProbeOutcome:
        return check_media_url(url, expect=cls.expected_media, timeout=timeout, attempts=attempts)

    @classmethod
    def _format_reasons(cls, entries: List[Tuple[str, ProbeOutcome]]) -> List[str]:
        reasons = []
        for url, outcome in entries[:MAX_REPORTED_URLS]:
            detail = f": {outcome.detail}" if outcome.detail else ""
            reasons.append(f"{url} -> {outcome.reason}{detail}")
        hidden = len(entries) - MAX_REPORTED_URLS
        if hidden > 0:
            reasons.append(f"... and {hidden} more URL(s) in the same state")
        return reasons

    @classmethod
    def _transient_note(cls, transient: List[Tuple[str, ProbeOutcome]], total: int) -> str:
        return (
            f"{len(transient)} of {total} URL(s) could not be verified "
            f"(rate limiting / 5xx / timeout); no permanently broken link found."
        )


@Model.rule_register("QUALITY_BAD_EFFECTIVENESS", ["img"])
class RuleImageLinkAccessible(BaseMediaLinkRule):
    """Check whether the image links in a record are still accessible."""

    _metric_info = {
        "category": "Rule-Based IMG Quality Metrics",
        "quality_dimension": "IMG_EFFECTIVENESS",
        "metric_name": "RuleImageLinkAccessible",
        "description": (
            "Probes every image URL in the configured fields with a ranged GET and flags "
            "permanently broken links: HTTP 4xx, expired CDN signature, unresolvable host, "
            "or a 2xx body that is not an image. Rate limiting, 5xx and timeouts mark the "
            "record not-applicable (probe_inconclusive) instead of bad data. Scans the "
            "canonical images_url field (a list of URL strings) unless key_list says otherwise."
        ),
        "paper_title": "",
        "paper_url": "",
        "paper_authors": "Internal Implementation",
        "evaluation_results": "docs/eval/rule/media_link_accessibility.md",
        "examples": "examples/media_link/eval_image_link.py",
    }

    expected_media = "image"
    default_fields = list(DEFAULT_IMAGE_FIELDS)
    dynamic_config = EvaluatorRuleArgs(
        key_list=list(DEFAULT_IMAGE_FIELDS),
        timeout=DEFAULT_TIMEOUT,
        attempts=DEFAULT_ATTEMPTS,
        max_workers=DEFAULT_MAX_WORKERS,
    )


@Model.rule_register("QUALITY_BAD_EFFECTIVENESS", [])
class RuleVideoLinkAccessible(BaseMediaLinkRule):
    """Check whether the video links in a record are still accessible."""

    _metric_info = {
        "category": "Rule-Based TEXT Quality Metrics",
        "quality_dimension": "EFFECTIVENESS",
        "metric_name": "RuleVideoLinkAccessible",
        "description": (
            "Probes every video URL in the configured fields and flags permanently broken "
            "links. Container magic bytes are validated, and Tencent player-shell URLs "
            "(mp.weixin.qq.com/mp/readtemplate, v.qq.com/txp/iframe/player.html), which always "
            "answer HTTP 200, are resolved through the h5vv6.video.qq.com media API. Rate "
            "limiting, 5xx and timeouts mark the record not-applicable (probe_inconclusive) "
            "instead of bad data. Scans the canonical videos_url field (a list of URL strings) "
            "unless key_list says otherwise."
        ),
        "paper_title": "",
        "paper_url": "",
        "paper_authors": "Internal Implementation",
        "evaluation_results": "docs/eval/rule/media_link_accessibility.md",
        "examples": "examples/media_link/eval_video_link.py",
    }

    expected_media = "video"
    default_fields = list(DEFAULT_VIDEO_FIELDS)
    dynamic_config = EvaluatorRuleArgs(
        key_list=list(DEFAULT_VIDEO_FIELDS),
        timeout=DEFAULT_TIMEOUT,
        attempts=DEFAULT_ATTEMPTS,
        max_workers=DEFAULT_MAX_WORKERS,
    )
