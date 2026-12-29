"""Model adjudication of unconfirmed programming-language labels.

Stage two for the ported content-signature audit. The audit hard-reports a mismatch only
when two independent specific signatures agree on another language; everything else it
could not settle arrives here with its evidence and bounded excerpts, and this reviewer
decides whether ``Effectiveness.Language_Content_Mismatch`` is reported.
"""

import json

from pydantic import BaseModel, ConfigDict, Field

from dingo.io.output.eval_detail import EvalDetail
from dingo.model.llm.code_quality.base_code_quality import BaseCodeEvaluation, parse_response


class LanguageDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    language_mismatch: bool
    reason: str = Field(min_length=1)


class LLMRepositoryLanguageReview(BaseCodeEvaluation):
    """Internal stage; the public entry point is the repository pipeline."""

    prompt = """
You are a precision-first programming-language reviewer for repository training data.
A deterministic content-signature audit could not confirm the declared `language` field:
it found candidate languages but the evidence was not independent enough to be conclusive.
You receive the declared language, the audit candidates and signature rule ids, the file
paths, and bounded excerpts (file head plus a mid-file sample). Decide whether the record
is really mislabelled.

Confirm language_mismatch=true only when the excerpts are unmistakably written in a
different programming language than declared, for example Python code in a record declared
as Java, a shell script declared as JavaScript, or SQL declared as C++. The declared label
must be impossible for the shown code, not merely unproven.

Return false whenever a plausible explanation survives:
- dialects, supersets and compatible variants of the declared language: TypeScript vs TSX,
  JavaScript vs JSX, C vs C++ headers, Objective-C vs Objective-C++, Python 2 vs 3,
  SQL dialects (TSQL, PLpgSQL, PLSQL), Shell vs Bash;
- container and document formats that legitimately mix prose and code: Markdown,
  reStructuredText, HTML, Vue, Svelte, Jupyter notebooks, README and tutorial files with
  fenced examples in several languages;
- polyglot or build files: Makefile fragments, CMake, Gradle and Maven snippets, Docker
  build files, CI configuration, package manifests, and files whose suffix convention
  differs from the declared language (CMakeLists.txt declared as CMake);
- mostly data, mostly comments, mostly strings, or mostly generated boilerplate, where the
  shown excerpt carries too little syntax to contradict the label;
- signature collisions, such as empty-argument functions that look like shell function
  definitions, or `end`/`begin` keywords shared by several languages;
- truncated excerpts or files too short to judge.

Judge only what is shown. Return only JSON:
{"language_mismatch":true|false,"reason":"brief explanation naming the deciding evidence"}
"""

    _MAX_EVIDENCE = 12

    @classmethod
    def build_messages(cls, input_data):
        candidates = getattr(input_data, "repository_language_candidates", []) or []
        candidate = candidates[0] if candidates else {}
        payload = {
            "declared_language": candidate.get("declared_language"),
            "canonical_language": candidate.get("canonical_language"),
            "audit_candidates": candidate.get("content_detected"),
            "candidate_languages": candidate.get("candidate_languages"),
            "evidence": (candidate.get("evidence") or [])[: cls._MAX_EVIDENCE],
            "paths": candidate.get("paths"),
            "excerpts": candidate.get("excerpts"),
            "content_truncated": candidate.get("content_truncated"),
            "audit_reason": candidate.get("audit_reason"),
            "engine_version": candidate.get("engine_version"),
        }
        return [
            {"role": "system", "content": cls.prompt},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ]

    @classmethod
    def process_response(cls, response):
        parsed = parse_response(response, LanguageDecision)
        return EvalDetail(
            metric=cls.__name__,
            status=parsed.language_mismatch,
            score=0 if parsed.language_mismatch else 1,
            label=["Effectiveness.Language_Content_Mismatch"] if parsed.language_mismatch else ["QUALITY_GOOD"],
            reason=[parsed.reason],
        )
