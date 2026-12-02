"""Model adjudication of ambiguous Unicode format characters.

Stage two for Cf characters that the deterministic scan could not classify: the rule
whitelist already exempts script-correct usage and everything outside the whitelist is a
hard ``Effectiveness.Contextual_Character_Anomaly`` finding. What is left sits in a
document-boundary or comment context, where the same code point can be legitimate
typography or extraction residue, so the reviewer decides. Invisible characters are
rendered as ``<U+XXXX>`` in the payload; the model never sees a raw zero-width character.
"""

import json

from pydantic import BaseModel, ConfigDict, Field

from dingo.io.output.eval_detail import EvalDetail
from dingo.model.llm.code_quality.base_code_quality import BaseCodeEvaluation, parse_response


class FormatCharacterDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    format_character_anomaly: bool
    reason: str = Field(min_length=1)


class LLMRepositoryFormatCharacterReview(BaseCodeEvaluation):
    """Internal stage; the public entry point is the repository pipeline."""

    prompt = """
You are a precision-first Unicode reviewer for repository source-code training data.
A deterministic scan found invisible Unicode format characters (general category Cf) that
its script and context whitelist could not classify. Each candidate renders the character
as <U+XXXX> and shows its line, the surrounding text, and the characters immediately
before and after it. Decide whether the character is a defect in this record.

Confirm format_character_anomaly=true when the character is an artifact or a hazard:
- extraction or copy-paste residue: stray zero-width spaces, word joiners, or a BOM in the
  middle of a file left by PDF, HTML, Word, or terminal scraping;
- a zero-width or bidi character inside an identifier, keyword, string literal, path, URL,
  email, or number, where it changes meaning or hides content (trojan-source style);
- bidi override or isolate characters with no right-to-left text nearby, so they only
  reorder what a reader sees;
- a format character that corrupts rendering or tokenizing, such as a zero-width break
  inside inline code, a markup tag, or a fenced block.

Return false when the character is legitimate for its context:
- normal typography of the surrounding script, such as ZWNJ in Persian or Indic text,
  tatweel or word joiners in Arabic, or ZWSP used as a word break in CJK, Khmer, Thai,
  Lao, or Myanmar prose;
- soft hyphens or zero-width spaces used deliberately in justified prose, documentation,
  or changelogs to control hyphenation and line breaking;
- emoji ZWJ sequences, variation selectors, and ligature joins in icon-font, nerd-font, or
  powerline contexts;
- data whose purpose is to contain such characters: Unicode test tables, normalization or
  tokenizer fixtures, character-property samples, and expected-output strings.

Judge only the shown candidates; a record is confirmed when at least one of them is a
defect. Return only JSON:
{"format_character_anomaly":true|false,"reason":"brief explanation naming the deciding evidence"}
"""

    _MAX_CANDIDATES = 8

    @classmethod
    def build_messages(cls, input_data):
        candidates = getattr(input_data, "repository_format_character_candidates", []) or []
        meta = getattr(input_data, "file_meta", None)
        payload = {
            "file_path": meta.get("file_path") if isinstance(meta, dict) else None,
            "file_name": meta.get("file_name") if isinstance(meta, dict) else None,
            "language": getattr(input_data, "language", None),
            "candidates": [
                {
                    "codepoint": candidate.get("codepoint"),
                    "name": candidate.get("name"),
                    "line": candidate.get("line"),
                    "column": candidate.get("column"),
                    "context": candidate.get("context"),
                    "line_text": candidate.get("line_text"),
                    "before": candidate.get("before"),
                    "after": candidate.get("after"),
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
        parsed = parse_response(response, FormatCharacterDecision)
        confirmed = parsed.format_character_anomaly
        return EvalDetail(
            metric=cls.__name__,
            status=confirmed,
            score=0 if confirmed else 1,
            label=["Effectiveness.Contextual_Character_Anomaly"] if confirmed else ["QUALITY_GOOD"],
            reason=[parsed.reason],
        )
