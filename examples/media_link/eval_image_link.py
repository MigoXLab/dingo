"""Check image link accessibility over a corpus with the local executor.

Runs ``RuleImageLinkAccessible`` over a JSONL corpus whose image links live in
the canonical ``images_url`` field: a list of URL strings. Normalize your own
field names into that shape first - see ``normalize_fields.py`` in this
directory - so the rule needs no per-corpus configuration.

The rule probes every URL with a ranged GET and validates the container magic
bytes, so a CDN that answers ``200`` with an HTML error page is still reported
as a broken link, while rate limiting / 5xx / timeouts mark the record
not-applicable instead of counting it as bad data.

Requires network access. For the video counterpart see ``eval_video_link.py``.

Usage:
    # bundled fixture: 7 records covering every verdict the rule can produce
    python examples/media_link/eval_image_link.py

    # a normalized corpus
    python examples/media_link/eval_image_link.py \
        --input /tmp/weixin_normalized.jsonl --limit 200 --workers 16

    # un-normalized corpus: point the rule at your own fields instead
    python examples/media_link/eval_image_link.py --input corpus.jsonl \
        --keys pictures_array,first_picture

    # tighter probe budget
    python examples/media_link/eval_image_link.py --timeout 5 --attempts 1
"""

import sys
from pathlib import Path

# Run against this checkout even when an older dingo-python is installed.
PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from media_link_utils import IMAGE_FIELD, parse_args, run  # noqa: E402

RULE_NAME = "RuleImageLinkAccessible"
TASK_NAME = "image_link"


def main():
    args = parse_args(__doc__, IMAGE_FIELD)
    run(args, task_name=TASK_NAME, rule_name=RULE_NAME, field=IMAGE_FIELD)


if __name__ == "__main__":
    main()
