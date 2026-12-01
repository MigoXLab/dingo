"""Model adjudication of deterministic license-declaration candidates.

``Security.License_Header`` drives data cleaning: the reported line span is meant
to be stripped from the record. A signature match alone cannot tell licensing
boilerplate from license wording carried by data content, so each candidate is
adjudicated here before the hard label is emitted. There is no intermediate label:
a confirmed candidate yields ``Security.License_Header`` and a rejected one yields
nothing at all.

Candidates arrive in two shapes. ``reference_only=false`` means a license family
signature matched the file head, or the file itself is a LICENSE/COPYING document.
``reference_only=true`` means only licence wording with no family signature was found,
so the model also decides whether the phrase actually grants a licence.
"""

import json

from pydantic import BaseModel, ConfigDict, Field

from dingo.io.output.eval_detail import EvalDetail
from dingo.model.llm.code_quality.base_code_quality import BaseCodeEvaluation, parse_response


class LicenseDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    license_declaration: bool
    reason: str = Field(min_length=1)


class LLMRepositoryLicenseReview(BaseCodeEvaluation):
    """Internal stage; the public entry point is the repository pipeline."""

    prompt = """
You are a precision-first license reviewer for repository source-code training data.
Each candidate quotes one region a deterministic rule flagged as possible licence text.
Decide whether that region is licensing text attached to this file, which downstream
cleaning strips, or licence wording that is part of the payload or grants nothing.

Confirm license_declaration=true when the region is licensing text for this file:
Apache-2.0 boilerplate, GPL/LGPL/AGPL clause notices, the MIT "Permission is hereby
granted..." text, BSD redistribution clauses or Go-style "governed by a BSD-style
license" headers, SPDX-License-Identifier lines, MPL/EPL/CDDL/WTFPL/ISC/zlib notices,
Rust dual-license statements, Creative Commons or public-domain dedications for this
file, and the body of a LICENSE or COPYING file. A short granting statement counts even
without boilerplate: "This file is licensed under the Apache License, Version 2.0",
"Released under the MIT license", "SPDX-License-Identifier: MIT", "dual-licensed under
MIT OR Apache-2.0". Candidates marked reference_only have no family signature, so judge
whether the quoted phrase really grants rights to this file.

Return false when the license wording is payload rather than a strippable file header:
- license metadata inside data records: JSON/XML/YAML fields, HTML head attributes,
  page titles, catalogue, CVRF/CVE legal notes, or corpus documents;
- prose in documentation or dataset text describing the license of some other work;
- a bare pointer, tag or URL with no granting clause ("see the LICENSE file",
  "license: MIT" as a metadata field, "@license" tag, a License section heading, a
  licence URL on its own);
- copyright-only notices, or confidential and restrictive clauses that grant nothing;
- tests, fixtures, string constants, or identifiers that merely mention a license;
- any unrelated literal use of the word "license".

Judge only the quoted region and the surrounding lines shown. Return only JSON:
{"license_declaration":true|false,"reason":"brief explanation naming the deciding evidence"}
"""

    _MAX_CANDIDATES = 3

    @classmethod
    def build_messages(cls, input_data):
        candidates = getattr(input_data, "repository_license_candidates", []) or []
        meta = getattr(input_data, "file_meta", None)
        payload = {
            "file_path": meta.get("file_path") if isinstance(meta, dict) else None,
            "file_name": meta.get("file_name") if isinstance(meta, dict) else None,
            "language": getattr(input_data, "language", None),
            "candidates": [
                {
                    "families": candidate.get("families"),
                    "line_start": candidate.get("line_start"),
                    "line_end": candidate.get("line_end"),
                    "whole_file_is_license_document": candidate.get("license_document"),
                    "reference_only": bool(candidate.get("reference_only")),
                    "excerpt": candidate.get("excerpt"),
                }
                for candidate in candidates[: cls._MAX_CANDIDATES]
            ],
            "total_candidates": len(candidates),
        }
        return [
            {"role": "system", "content": cls.prompt},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ]

    @classmethod
    def process_response(cls, response):
        parsed = parse_response(response, LicenseDecision)
        return EvalDetail(
            metric=cls.__name__,
            status=parsed.license_declaration,
            score=0 if parsed.license_declaration else 1,
            label=["Security.License_Header"] if parsed.license_declaration else ["QUALITY_GOOD"],
            reason=[parsed.reason],
        )
