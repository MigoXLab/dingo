"""Check video link accessibility over a corpus with the local executor.

Runs ``RuleVideoLinkAccessible`` over a JSONL corpus whose video links live in
the canonical ``videos_url`` field: a list of URL strings. Normalize your own
field names into that shape first - see ``normalize_fields.py`` in this
directory - so the rule needs no per-corpus configuration.

The rule probes every URL with a ranged GET and validates the container magic
bytes, so a CDN that answers ``200`` with an HTML error page - or a player shell
that always answers ``200`` while the clip itself is gone - is still reported as
a broken link, while rate limiting / 5xx / timeouts mark the record
not-applicable instead of counting it as bad data.

Requires network access. For the image counterpart see ``eval_image_link.py``.

Usage:
    # bundled fixture: 7 records covering every verdict the rule can produce
    python examples/media_link/eval_video_link.py

    # a normalized corpus
    python examples/media_link/eval_video_link.py \
        --input /tmp/weixin_normalized.jsonl --limit 200 --workers 16

    # un-normalized corpus: point the rule at your own fields instead
    python examples/media_link/eval_video_link.py --input corpus.jsonl --keys videos_array

    # tighter probe budget
    python examples/media_link/eval_video_link.py --timeout 5 --attempts 1
"""

import sys
from pathlib import Path

# Run against this checkout even when an older dingo-python is installed.
PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from media_link_utils import VIDEO_FIELD, parse_args, run  # noqa: E402

RULE_NAME = "RuleVideoLinkAccessible"
TASK_NAME = "video_link"


def main():
    args = parse_args(__doc__, VIDEO_FIELD)
    run(args, task_name=TASK_NAME, rule_name=RULE_NAME, field=VIDEO_FIELD)


if __name__ == "__main__":
    main()
