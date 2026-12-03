"""Model adjudication of deterministic license-declaration candidates.

``Security.License_Header`` drives data cleaning: the reported line span is meant
to be stripped from the record. A signature match alone cannot tell licensing
boilerplate from license wording carried by data content, so each candidate is
adjudicated here before the hard label is emitted. There is no intermediate label:
a confirmed candidate yields ``Security.License_Header`` and a rejected one yields
nothing at all.

Candidates arrive in two shapes. ``family_matched=true`` means a license family
signature matched the file head, or the file itself is a LICENSE/COPYING document.
``family_matched=false`` means only grant wording with no family signature was found,
so the model also decides whether the phrase really grants rights to this file. Such a
candidate never fails open: if this stage cannot run, the pipeline reports nothing
rather than stripping lines on rule evidence alone.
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
Each candidate quotes one region a deterministic rule flagged as possible licence text
in the file head. Decide whether that region states an explicit licence or grant of
rights covering this file, which downstream cleaning strips, or licence wording that
grants nothing or belongs to the payload.

Deciding criterion: does the file head state an actual licence or grant clause for this
file? Cleaning then removes that whole legal block, including any copyright lines mixed
into it, while the code, build constraints, functional notes and body prose outside the
block are preserved.

Confirm license_declaration=true for a licence or grant clause attached to this file:
- Apache-2.0 boilerplate ("Licensed under the Apache License, Version 2.0 ... you may
  not use this file except in compliance with the License") and other Apache versions;
- GPL / LGPL / AGPL clause notices, including short forms ("GPLv2", "LGPL-2.1") with a
  licensing context and localised GNU wording;
- the MIT grant text ("Permission is hereby granted, free of charge, to any person..."),
  ISC and zlib/PostgreSQL-style permission grants;
- BSD redistribution clauses, and Go-style "governed by a BSD-style license" headers;
- SPDX-License-Identifier lines, with or without a following notice;
- MPL of any version, and the EPL / CDDL / WTFPL "Public License" family;
- Boost, Artistic, PSF, OFL, NCSA, EUPL, UPL, OSL, CeCILL notices;
- Rust-style dual licensing ("dual-licensed under MIT OR Apache-2.0");
- Creative Commons and public-domain dedications for this file (CC0, Unlicense);
- the body of a LICENSE or COPYING document taken as a whole file.
A short granting statement counts even without boilerplate: "This file is licensed
under the Apache License, Version 2.0", "Released under the MIT license", "you may
redistribute it under the terms of ...". A copyright line that sits inside the same
legal block does not weaken the verdict; the block is removed as a whole.

Return license_declaration=false for the shapes the standard classes as negative:
- pure copyright notices: only "copyright", "(c)", "All rights reserved". These assert
  authorship but grant no rights, and are the most common false positive;
- confidential or restrictive clauses: "Confidential", "no license is granted", "no
  part may be reproduced", "unauthorised copying is prohibited" - the wording looks
  like a licence but withholds one;
- warranty disclaimers or liability limits with no grant clause of their own;
- a pointer instead of a grant: "see the LICENSE file", "see COPYING", "license terms
  available at <url>", a README "License" section heading, or a notice that
  authorisation must be sought separately;
- licence metadata carrying no clause: "license: MIT" as a bare field value, "@license"
  with nothing after it, a licence URL on its own, a package-manifest licence key, a
  trove classifier string;
- licence wording about some other work rather than this record: a catalogue or
  CVRF/CVE legal note quoting third-party terms, corpus documents, tests, fixtures, or a
  string constant the program prints. A structured field that states the licence of the
  record itself does carry a clause, so judge it on the clause, not on the field shape;
- prose in documentation or dataset text describing the licence of some other work;
- unrelated literal uses of the word: LicenseManager, licence-plate recognition, a
  filename containing "license".

Judge only the quoted region and the surrounding lines shown. If the region neither
grants nor withholds rights, return false. Return only JSON:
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
                    "family_matched": bool(candidate.get("family_matched")),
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
