"""Sequential cross-record duplicate annotation using code_validator fingerprints."""

from __future__ import annotations
import hashlib
import struct
import zlib
from typing import Any

from dingo.model.rule.repository_code_quality.rules import validate_records as validator


def intra_document_repetition(content: str) -> dict[str, Any] | None:
    if len(content) < 200:
        return None
    encoded = content.encode("utf-8", errors="ignore")
    compression_ratio = len(zlib.compress(encoded, level=1)) / max(len(encoded), 1)
    lines = [line.strip() for line in content.splitlines() if line.strip()]
    unique_line_ratio = len(set(lines)) / len(lines) if len(lines) >= 20 else None
    if compression_ratio >= 0.08 and (unique_line_ratio is None or unique_line_ratio >= 0.08):
        return None
    return {
        "label": "Similarity.Intra_Document_Repetition",
        "reason": (
            f"Mechanical repetition detected: compression_ratio={compression_ratio:.4f}, "
            f"unique_line_ratio={unique_line_ratio if unique_line_ratio is not None else 'n/a'}."
        ),
    }


class RepositoryDuplicateIndex:
    """In-memory G04 index scoped to one converter instance and input stream."""

    def __init__(self, near_threshold: float = 0.90):
        self.exact = validator.DuplicateTracker("memory", None, 0, -1, always_return_first_ref=True)
        self.normalized = validator.DuplicateTracker("memory", None, 0, -1, always_return_first_ref=True)
        self.structured = validator.DuplicateTracker("memory", None, 0, -1, always_return_first_ref=True)
        self.near = validator.NearDuplicateTracker("memory", None, near_threshold)
        self.structured_near = validator.NearDuplicateTracker("memory", None, near_threshold)

    def annotate(self, data: Any, ref: str) -> list[dict[str, Any]]:
        record = data.to_dict() if callable(getattr(data, "to_dict", None)) else dict(data)
        schema = validator.DEFAULT_SCHEMA
        findings: list[dict[str, Any]] = []

        def add(code: str, reason: str, disposition: str = "fail") -> None:
            label = {
                "duplicate_sha256": "Similarity.Exact_Content_Duplicate",
                "normalized_duplicate": "Similarity.Normalized_Token_Duplicate",
                "near_duplicate": "Similarity.Token_Shingle_Near_Duplicate",
                "structured_content_duplicate": "Similarity.Structured_Content_Duplicate",
                "structured_content_near_duplicate": "Similarity.Structured_Content_Near_Duplicate",
            }[code]
            findings.append({"code": code, "label": label, "reason": reason,
                             "disposition": disposition})

        content_hash = validator.actual_content_sha256(record, schema)
        if content_hash:
            match = self.exact.check_many([(0, content_hash, ref)]).get(0)
            if match:
                add("duplicate_sha256", f"Exact content duplicate; first_seen={match[1]}")

        fingerprint = validator.code_fingerprint(record, schema, comprehensive=True)
        if fingerprint:
            match = self.normalized.check_many([(0, fingerprint.normalized_hash, ref)]).get(0)
            if match:
                add("normalized_duplicate", f"Token sequence duplicate; first_seen={match[1]}")
            else:
                # comprehensive 口径与 CLI 一致：fingerprint 生成门槛（≥5 token、
                # ≥1 shingle）之后不再附加 token/shingle 数门槛，短代码近重复
                # （如同文件多份短样本 similarity=1.0）同样判重；数量比 0.80 与
                # Jaccard 阈值由 tracker 内部把关。
                near = self.near.check(fingerprint, ref)
                if near:
                    add("near_duplicate", f"Token shingle Jaccard={near.similarity:.4f}; first_seen={near.first_ref}")

        structured_hash = validator.structured_content_hash(record, schema)
        structured_match = None
        if structured_hash:
            structured_match = self.structured.check_many([(0, structured_hash, ref)]).get(0)
            if structured_match:
                add("structured_content_duplicate",
                    f"Structured content duplicate; first_seen={structured_match[1]}",
                    "review")
        if not structured_match:
            shingles = validator.structured_content_shingles(record, schema)
            if shingles:
                shingle_hash = hashlib.sha256(b"".join(struct.pack(">Q", value) for value in shingles[:8])).hexdigest()
                structured_fingerprint = validator.CodeFingerprint("structured", len(shingles), shingle_hash, shingles)
                near = self.structured_near.check(structured_fingerprint, ref)
                if near:
                    add("structured_content_near_duplicate",
                        f"Word shingle Jaccard={near.similarity:.4f}; first_seen={near.first_ref}",
                        "review")
        return findings


def record_reference(data: Any, fallback: str) -> str:
    for name in ("track_id", "data_id", "source", "file_name", "path"):
        value = getattr(data, name, None)
        if value not in (None, ""):
            return str(value)
    return fallback
