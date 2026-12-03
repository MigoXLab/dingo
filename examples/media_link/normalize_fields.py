"""Normalize a raw corpus into the media link field contract.

The rules scan ``images_url`` / ``videos_url``, each a list of URL strings;
real corpora use their own names, so map them once up front and feed the
normalized JSONL to ``eval_image_link.py`` / ``eval_video_link.py``.

The mapping is a JSON object: every canonical field lists the source paths to
read (dotted paths allowed, first non-empty wins). Fields left out keep their
own name. Media values are flattened with the same helper the rules use, so a
bare string, a list, or a nested ``{"url": ...}`` object all end up as a plain
list of HTTP(S) URLs.

Usage:
    python examples/media_link/normalize_fields.py \
        --input /path/to/raw.jsonl --output /tmp/normalized.jsonl \
        --mapping '{"id": ["post_id"], "content": ["content", "title"],
                    "images_url": ["pictures_array", "first_picture"],
                    "videos_url": ["videos_array"]}'

    # the mapping may also live in a JSON file
    python examples/media_link/normalize_fields.py --input raw.jsonl \
        --output /tmp/normalized.jsonl --mapping my_corpus_mapping.json

    # evaluate the normalized corpus; no --keys needed any more
    python examples/media_link/eval_image_link.py --input /tmp/normalized.jsonl

Two real layouts, for reference:

WeChat public-account articles::

    {"id": ["post_id", "article_id", "uuid"],
     "content": ["content", "title"],
     "images_url": ["pictures_array", "first_picture"],
     "videos_url": ["videos_array"]}

Xiaohongshu notes (nested payload)::

    {"id": ["payload.post_id", "header.post_id"],
     "content": ["payload.content", "payload.title"],
     "images_url": ["payload.images_url"],
     "videos_url": ["payload.video"]}
"""

import argparse
import json
import sys
from pathlib import Path

# Run against this checkout even when an older dingo-python is installed.
PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from dingo.model.rule.utils.media_probe import iter_media_urls  # noqa: E402

ID_FIELD, CONTENT_FIELD, IMAGE_FIELD, VIDEO_FIELD = "id", "content", "images_url", "videos_url"
CANONICAL_FIELDS = (ID_FIELD, CONTENT_FIELD, IMAGE_FIELD, VIDEO_FIELD)
SLIM_FIELDS = CANONICAL_FIELDS


def load_mapping(spec: str) -> dict:
    """Read a mapping from a JSON string, or from a path to a JSON file."""
    candidate = Path(spec)
    text = candidate.read_text(encoding="utf-8") if candidate.is_file() else spec
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"--mapping is neither valid JSON nor a readable JSON file: {exc}") from exc
    if not isinstance(raw, dict):
        raise SystemExit("--mapping must be a JSON object of canonical field -> source paths")
    mapping = {field: [field] for field in CANONICAL_FIELDS}
    for field, paths in raw.items():
        if field not in mapping:
            raise SystemExit(f"unknown canonical field in --mapping: {field} (expected one of {', '.join(CANONICAL_FIELDS)})")
        if not isinstance(paths, list) or not paths or not all(isinstance(p, str) and p for p in paths):
            raise SystemExit(f"--mapping['{field}'] must be a non-empty list of field paths")
        mapping[field] = paths
    return mapping


def read_path(record, path: str):
    """Read a field by name, or by dotted path for nested records."""
    value = record
    for part in path.split("."):
        if not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    return value


def first_scalar(record, paths) -> str:
    for path in paths:
        value = read_path(record, path)
        if isinstance(value, (str, int, float)) and str(value).strip():
            return str(value)
    return ""


def url_list(record, paths) -> list:
    """Flatten every source path into one de-duplicated list of URL strings."""
    seen, urls = set(), []
    for path in paths:
        for url in iter_media_urls(read_path(record, path)):
            if url not in seen:
                seen.add(url)
                urls.append(url)
    return urls


def normalize(record: dict, mapping: dict) -> dict:
    normalized = dict(record)
    normalized[ID_FIELD] = first_scalar(record, mapping[ID_FIELD])
    normalized[CONTENT_FIELD] = first_scalar(record, mapping[CONTENT_FIELD])
    normalized[IMAGE_FIELD] = url_list(record, mapping[IMAGE_FIELD])
    normalized[VIDEO_FIELD] = url_list(record, mapping[VIDEO_FIELD])
    return normalized


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--input", required=True, help="Raw JSONL corpus")
    parser.add_argument("--output", required=True, help="Normalized JSONL to write")
    parser.add_argument("--mapping", required=True, help="JSON object, or path to one: canonical field -> source paths")
    parser.add_argument("--limit", type=int, default=0, help="Stop after N records (0 = all)")
    parser.add_argument("--slim", action="store_true", help=f"Emit only {' / '.join(SLIM_FIELDS)}")
    args = parser.parse_args()

    mapping = load_mapping(args.mapping)
    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    counts = {"records": 0, IMAGE_FIELD: 0, VIDEO_FIELD: 0, "records_without_media": 0}
    with open(args.input, encoding="utf-8") as src, open(out_path, "w", encoding="utf-8") as dst:
        for line in src:
            if not line.strip():
                continue
            normalized = normalize(json.loads(line), mapping)
            if args.slim:
                normalized = {key: normalized[key] for key in SLIM_FIELDS if key in normalized}
            dst.write(json.dumps(normalized, ensure_ascii=False) + "\n")
            counts["records"] += 1
            counts[IMAGE_FIELD] += len(normalized[IMAGE_FIELD])
            counts[VIDEO_FIELD] += len(normalized[VIDEO_FIELD])
            counts["records_without_media"] += not (normalized[IMAGE_FIELD] or normalized[VIDEO_FIELD])
            if args.limit and counts["records"] >= args.limit:
                break
    print(f"[done] -> {out_path}")
    print("[done] " + " ".join(f"{key}={value}" for key, value in counts.items()))


if __name__ == "__main__":
    main()
