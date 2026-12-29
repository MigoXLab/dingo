"""v4 label verifier: multi-source adjudication over the cleaning pipeline's
language labels.

Sources per record, each doing what it is good at:
- deterministic parsers (json/jsonc/yaml/xml/toml, weak css) decide structured
  formats exactly;
- go-enry (via classify backend="enry") provides broad coverage candidates;
- the signature engine (classify) remains the high-precision arbiter: its
  double-signature confirmed mismatch is an A-grade failure verdict;
- filename extensions corroborate.

Every record gets {verdict: pass|fail|abstain, confidence: A|B, reason} —
A means deterministic or independently corroborated, B means single-source
(sample/calibrate before trusting in bulk). Abstain keeps its reason so the
residual pool can be attacked deliberately.
"""

from __future__ import annotations
import json
import re
from typing import Any, Callable

try:  # 包内（code_validator）与扁平（Spark addPyFile）双形态
    from .sample_content_language_audit import DOCUMENT_LABELS, DOCUMENT_SUFFIXES, AuditSample, _related, canonical, classify, record_file_name, record_path_suffix
except ImportError:
    from sample_content_language_audit import DOCUMENT_LABELS, DOCUMENT_SUFFIXES, AuditSample, _related, canonical, classify, record_file_name, record_path_suffix

VERIFIER_VERSION = "label-verifier-v4.0"

# Verdict-level families: distinct names whose disagreement is a naming
# difference, not a pipeline error (extends the engine's COMPATIBLE groups).
VERDICT_COMPATIBLE = (
    frozenset({"php", "blade", "html+php"}),
    frozenset({"json", "json-with-comments", "json5", "jsonc"}),
    frozenset({"sql", "tsql", "plsql", "plpgsql"}),
    frozenset({"markdown", "mdx", "rmarkdown"}),
    frozenset({"roff", "roff-manpage"}),
    frozenset({"basic", "freebasic", "visual-basic-net"}),
    frozenset({"kotlin", "gradle-kotlin-dsl"}),
    frozenset({"groovy", "gradle"}),
    frozenset({"ini", "java-properties", "properties"}),
    frozenset({"shell", "shellscript"}),
    frozenset({"verilog", "systemverilog"}),
    frozenset({"matlab", "octave"}),
    frozenset({"m", "power-query-m", "mumps"}),
    frozenset({"lua", "luau", "teal"}),
    frozenset({"cuda", "cpp"}),
)
CONTAINER_LABELS = frozenset({"html", "vue", "svelte", "jupyter-notebook"})
_EMBEDDED = re.compile(r"(?m)^\s*```|<script\b")


def _strip_jsonc_comments(text: str) -> str:
    """字符串感知的 JSONC 注释剥离：字符串字面量内的 // 与 /* 永不剥离
    （"https://..." 与 "//json.js" 这类值不被砍断；2026-11-16 v8 review
    行19162 根因——正则 lookbehind 无法可靠区分，必须跟踪引号状态）。"""
    out = []
    i, n = 0, len(text)
    in_str = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 1
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n:
            nxt = text[i + 1]
            if nxt == "/":
                j = text.find("\n", i)
                i = n if j < 0 else j
                continue
            if nxt == "*":
                j = text.find("*/", i + 2)
                i = n if j < 0 else j + 2
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def verdict_related(left: str, right: str) -> bool:
    if _related(left, right):
        return True
    return any({left, right} <= group for group in VERDICT_COMPATIBLE)


# --- deterministic parsers ------------------------------------------------

def _parse_json(content: str) -> tuple[bool, bool]:
    try:
        json.loads(content)
        return True, True
    except (ValueError, RecursionError):
        pass
    stripped = _strip_jsonc_comments(content.lstrip("\ufeff"))
    stripped = re.sub(r",(\s*[}\]])", r"\1", stripped)
    try:
        json.loads(stripped)
        return True, False  # valid only as JSONC (comments/trailing commas)
    except (ValueError, RecursionError):
        return False, False


def _parse_yaml(content: str) -> tuple[bool, bool]:
    try:
        import yaml
    except ImportError:
        return False, False
    try:
        result = yaml.safe_load(content)
    except Exception:
        return False, False
    # Bare scalars parse too; only structured documents verify the label.
    return isinstance(result, (dict, list)), isinstance(result, (dict, list))


def _parse_xml(content: str) -> tuple[bool, bool]:
    import xml.etree.ElementTree as ET

    try:
        ET.fromstring(content.encode("utf-8", errors="ignore"))
        return True, True
    except ET.ParseError:
        return False, False


def _parse_toml(content: str) -> tuple[bool, bool] | None:
    try:
        import toml
    except ImportError:
        return None
    try:
        toml.loads(content)
        return True, True
    except Exception:
        return False, False


def _parse_css(content: str) -> tuple[bool, bool]:
    body = re.sub(r"/\*[\s\S]*?\*/", "", content)
    if body.count("{") != body.count("}") or body.count("{") == 0:
        return False, False
    has_decl = re.search(r"(?s)\{[^{}]*[\w-]+\s*:", body) is not None
    return has_decl, False  # balanced braces + a declaration: weak (B) pass


def _parser_for(label: str) -> tuple[str, Callable[[str], tuple[bool, bool] | None], bool] | None:
    table = {
        "json": ("json", _parse_json, True),
        "json-with-comments": ("jsonc", _parse_json, True),
        "json5": ("jsonc", _parse_json, True),
        "yaml": ("yaml", _parse_yaml, True),
        "xml": ("xml", _parse_xml, True),
        "toml": ("toml", _parse_toml, False),
        "css": ("css", _parse_css, True),
        "scss": ("css", _parse_css, True),
        "less": ("css", _parse_css, True),
    }
    return table.get(label)


# --- adjudication ----------------------------------------------------------

def _enry_ranked_top(record, content, backend, ranked=None):
    """First ranked go-enry candidate (direct call), canonicalized.

    classify()'s file_candidates are an alphabetically sorted set and lose
    go-enry's ranking; the ranked top is needed to detect tail-only label
    membership. Returns None whenever enry is unavailable or returns nothing.
    ``ranked`` may carry a caller-made ``enry.get_languages`` return to skip
    the second scan.
    """
    if backend != "enry":
        return None
    if ranked is None:
        try:
            import enry  # type: ignore
        except (ImportError, OSError):
            return None
        try:
            ranked = enry.get_languages(record_file_name(record),
                                        content.encode("utf-8", errors="ignore"))
        except Exception:
            return None
    for name in ranked or []:
        canonical_name = canonical(name)
        if canonical_name:
            return canonical_name
    return None


def adjudicate(sample: AuditSample, *, backend: str = "enry",
               max_chars: int = 200_000, enry_result=None) -> dict[str, Any]:
    record = sample.record
    raw_content = record.get("content")
    raw_label = record.get("language")
    result: dict[str, Any] = {
        "ref": sample.ref,
        "language": raw_label,
        "verifier": VERIFIER_VERSION,
        "verdict": "abstain",
        "confidence": None,
        "reason": "insufficient signals",
        "enry_candidates": [],
        "signature_status": None,
    }
    if not isinstance(raw_content, str) or not isinstance(raw_label, str):
        result["reason"] = "content and language must be strings"
        return result
    label = canonical(raw_label)
    content = raw_content[:max_chars]

    suffix = record_path_suffix(record)
    if suffix in DOCUMENT_SUFFIXES:
        if label not in DOCUMENT_LABELS:
            result.update(verdict="fail", confidence="B",
                          reason=f"code label {label} on document suffix {suffix}")
        else:
            result["reason"] = "document container suffix; not judged by policy"
        return result

    audit = classify(sample, backend=backend, max_chars=max_chars, enry_result=enry_result)
    strong = {name for item in audit["evidence"]
              if item["strength"] == "specific" and item["source"] == "content"
              for name in item["languages"]}
    specific_rules = {item["rule_id"] for item in audit["evidence"]
                      if item["strength"] == "specific" and item["source"] == "content"}
    candidates = [canonical(name) for name in audit.get("file_candidates") or []]
    result["enry_candidates"] = candidates
    result["signature_status"] = audit["status"]

    # 1. The engine's double-signature confirmation — but dialect families
    # (plpgsql/sql, luau/lua, tsql/…) are naming differences, not pipeline
    # errors; and a filename suffix that contradicts the signature family
    # (Haxe .hx files hit java package/import signatures — shared syntax)
    # downgrades to B. Both guards added 2026-11-16 from 50K FP preview.
    if audit["status"] == "confirmed_mismatch":
        if any(verdict_related(label, name) for name in strong):
            result["reason"] = "dialect family covers label and signatures: " + ",".join(sorted(strong))
            return result
        try:
            from .sample_content_language_audit import EXTENSION_LANGUAGES
        except ImportError:
            from sample_content_language_audit import EXTENSION_LANGUAGES
        suffix_language = EXTENSION_LANGUAGES.get(record_path_suffix(record), "")
        if suffix_language and not any(
            verdict_related(suffix_language, name) for name in strong
        ):
            result.update(verdict="fail", confidence="B",
                          reason="signatures " + ",".join(sorted(strong)) +
                                 " contradict both label and filename suffix")
            return result
        result.update(verdict="fail", confidence="A",
                      reason="independent specific signatures: " + ",".join(sorted(strong)))
        return result

    # 2. Deterministic parsers decide structured formats.
    parser = _parser_for(label)
    if parser is not None:
        name, fn, strict = parser
        parsed = fn(content)
        if parsed is None:
            result["reason"] = f"parser {name} unavailable"
        else:
            ok, exact = parsed
            if ok:
                result.update(verdict="pass", confidence="A" if exact else "B",
                              reason=f"content parses as {name}")
            else:
                # yaml: safe_load rejects custom tags (!type:) and multi-doc
                # streams — legal YAML — so yaml failures are never A-grade
                if name == "yaml":
                    result.update(verdict="fail", confidence="B",
                                  reason="content does not parse as single-doc safe yaml")
                else:
                    result.update(verdict="fail", confidence="A" if strict and name != "css" else "B",
                                  reason=f"content does not parse as {name}")
            return result

    # 3. Engine-consistent labels pass (A when signatures corroborate).
    if audit["status"] == "consistent":
        corroboration = bool(strong) or any(verdict_related(label, c) for c in candidates)
        result.update(verdict="pass", confidence="A" if corroboration else "B",
                      reason="content evidence supports the label")
        return result

    # 4. Container labels with embedded code are expected to be mixed.
    embedded = bool(_EMBEDDED.search(content))
    if label in CONTAINER_LABELS and (embedded or candidates):
        if any(verdict_related(label, c) for c in candidates) or embedded:
            result.update(verdict="pass", confidence="B",
                          reason="container label; embedded/markup content present")
            return result

    # 5. enry adjudicates the rest.
    if candidates:
        if any(verdict_related(label, c) for c in candidates):
            # Tail-only membership is not corroboration: on ambiguous suffixes
            # go-enry lists many candidates and the label may rank far below
            # the top choice. Requires the ranked first candidate (direct
            # go-enry call) to not contradict the label for an A-grade pass.
            top = _enry_ranked_top(record, content, backend, ranked=enry_result)
            if top is not None and top != label and not verdict_related(label, top):
                result.update(verdict="pass", confidence="B",
                              reason="enry candidates include the label, but ranked top is "
                                     + top)
                return result
            corroborated = bool(strong) or suffix
            result.update(verdict="pass", confidence="A" if corroborated else "B",
                          reason="enry candidates include the label" +
                                 (" (corroborated)" if corroborated else ""))
            return result
        other_strong = {name for name in strong if not verdict_related(label, name)}
        if other_strong and len(specific_rules) >= 1:
            result.update(verdict="fail", confidence="B",
                          reason=f"single signature {sorted(other_strong)} plus enry: "
                                 + ",".join(candidates[:3]))
            return result
        result.update(verdict="fail", confidence="B",
                      reason="enry contradicts: " + ",".join(candidates[:3]))
        return result

    if audit["status"] in {"suspected_mismatch", "mixed_content"}:
        result["reason"] = f"engine {audit['status']}; enry has no candidates"
        return result
    result["reason"] = "no decisive signal"
    return result
