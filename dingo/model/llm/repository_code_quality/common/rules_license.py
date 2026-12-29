"""License declaration detection for repository code records.

Annotation standard: a record is a license positive when its file head carries an
explicit license or grant clause. That head block is a data-cleaning target, so the
whole legal block is stripped downstream, including copyright lines mixed into it,
while the code, build constraints, functional documentation and body prose around it
are preserved.

Positives (families): Apache-2.0 boilerplate and other Apache versions,
GPL/LGPL/AGPL clause notices (including localised GNU wording), MIT "Permission is
hereby granted...", SPDX-License-Identifier lines, BSD redistribution clauses,
Go-style "governed by a ... license" headers, MPL, the EPL/CDDL/WTFPL "Public
License" family, ISC/zlib/PostgreSQL-style permission grants, Boost/Artistic/PSF/
OFL/NCSA/EUPL/UPL/OSL/CeCILL notices, Rust dual-license statements, Creative Commons
and public-domain dedications, plus a LICENSE/COPYING document taken as a whole file.

Explicitly NOT positives: pure copyright notices (copyright / (c) / all rights
reserved), confidential or restrictive clauses, warranty disclaimers on their own,
pointers to an external LICENSE/COPYING file, README "License" sections, metadata
tags (``license:``, ``@license``, bare licence URLs), notices that authorisation must
be sought separately, and any unrelated literal use of the word "license"
(LicenseManager, licence-plate recognition). Pointer and tag shapes are therefore
never candidates: V2 has no human-review tier, so a shape the standard classes as
negative stays silent instead of being escalated.

Two structural guards follow from the standard:

* the head window is the first ``HEAD_BYTE_LIMIT`` bytes, matching the annotated
  evaluation set, so a licence section far down a README is body text, not a header;
* the wording must sit inside a comment block (or the file must itself be a licence
  document). Licence text carried by prose, markup payload, string constants or data
  fields has no comment block to strip, so it is not a header finding.

Detection is two-stage. This module emits candidates (family, line span, bounded
excerpt) and ``LLMRepositoryLicenseReview`` adjudicates; only a confirmed candidate
yields ``Security.License_Header``. A candidate with ``family_matched=False`` rests on
grant wording alone, so it never fails open when the model stage is unavailable.

Matching runs on a "collapsed" view of the head: comment markers are stripped and the
lines joined, so boilerplate that wraps across comment lines ("...with or without\\n *
modification...") is recognised. Each match is mapped back to the original line before
the cleaning span is expanded.
"""

from __future__ import annotations
import re
from typing import Any

# The annotation standard scopes a header to the first 6144 bytes of the file, so the
# window follows bytes rather than a fixed line count.
HEAD_BYTE_LIMIT = 6144
HEAD_LINE_CAP = 400
BLOCK_EXPANSION_LIMIT = 60
EXCERPT_MAX_LINES = 40
EXCERPT_LINE_CHARS = 200
EXCERPT_MAX_CHARS = 1600
_BOM = "\ufeff"
# LICENSE, COPYING, LICENSE.txt, LICENSE-MIT, COPYING.LESSER ... but never source
# files that merely carry the word (license_manager.py, LicenseUtils.java).
_LICENSE_FILE_SUFFIX = (
    r"(?:txt|md|markdown|rst|adoc|lesser|\d+(?:\.\d+)*|"
    r"(?:apache|mit|gpl|lgpl|agpl|bsd|mpl|epl|cddl|isc|zlib|unlicense|cc0)"
    r"(?:[._-]\d+(?:\.\d+)*)?)"
)
LICENSE_FILE_RE = re.compile(
    rf"(?i)^(?:licen[cs]e|copying)(?:[._-]{_LICENSE_FILE_SUFFIX})*$"
)
_MARKER_PREFIX_RE = re.compile(r"^[\ufeff/*#;%'\"!=<>\-\s]+")
# Continuation test for line-comment blocks: only license wording keeps the block open.
_LICENSE_TEXT_RE = re.compile(
    r"(?i)licen[cs]e|copyright|\u00a9|warrant|redistribut|free software|permission|"
    r"hereby granted|granted|merchantab|fitness|public domain|spdx|all rights reserved|"
    r"terms\s+(?:of|and)\s+(?:the|this|that|these|those)|obtain a copy|compliance|"
    r"distributed under|governed by|you may|"
    r"subject to|either version|as published|following restrictions|at your option|"
    r"except\s+according\s+to"
)

# GNU notices need a licensing context: bare mentions of "GPL" also occur in prose,
# dependency notes and test fixtures.
_GNU_CONTEXT = re.compile(
    r"(?i)free software|redistribut|terms of|later version|either version|"
    r"along with this program|published by|licens|version \d|software livre|software libre"
)
_GNU_SHORT = r"[-\s]?(?:v(?:ersion)?[\s.]*)?\d+(?:\.\d+)?(?:-(?:only|or-later))?"
_GNU_MENTIONS = {
    "AGPL": re.compile(
        rf"(?i)GNU Affero General Public Licen[cs]e|\bAGPL(?:{_GNU_SHORT}|\b)"
    ),
    "LGPL": re.compile(
        rf"(?i)GNU (?:Lesser|Library) General Public Licen[cs]e|\bLGPL(?:{_GNU_SHORT}|\b)"
    ),
    "GPL": re.compile(
        rf"(?i)GNU General Public Licen[cs]e|\bGPL(?:{_GNU_SHORT}|\b)|GPLv\d|"
        # Localised GNU boilerplate: "Licenca Publica Geral GNU", "Licence Publique
        # Generale", "software livre/libre" with redistribution wording.
        r"licen[cs][a-z\u00e0-\u00ff]{0,3}\s+p[u\u00fa]bli[a-z\u00e0-\u00ff]{0,4}\s+"
        r"ge[a-z\u00e0-\u00ff]{0,5}"
    ),
}
_NAMED_LICENSES = (
    r"MIT-0|MIT|BSD|Apache|AGPL|LGPL|GPL|MPL|EPL|CDDL|ISC|Zope|Artistic|Boost|EUPL|"
    r"CeCILL|UPL|NCSA|WTFPL|Beerware|Unlicense|ASL|Mulan|CC0|CC\s?-?(?:BY|SA|NC|ND)[\w.-]*|"
    r"Creative\s+Commons|public\s+domain"
)


def _flex(phrase: str) -> str:
    """Literal phrase that tolerates the variable spacing of wrapped license text."""
    return r"\s+".join(re.escape(part) for part in phrase.split())


def _phrase_pattern(*phrases: str) -> re.Pattern:
    return re.compile("|".join(_flex(phrase) for phrase in phrases), re.I)


LICENSE_FAMILIES: tuple[tuple[str, object], ...] = (
    ("AGPL", _GNU_MENTIONS["AGPL"]),
    ("LGPL", _GNU_MENTIONS["LGPL"]),
    ("GPL", _GNU_MENTIONS["GPL"]),
    ("APACHE", re.compile(
        r"(?i)apache\s+(?:software\s+)?licen[cs]e,?\s*(?:version\s*)?\d+\.\d+|"
        r"apache\.org/licenses/LICENSE-\d"
    )),
    ("MIT", re.compile(r"(?i)permission\s+is\s+hereby\s+granted")),
    ("SPDX_IDENTIFIER", re.compile(r"(?i)SPDX-License-Identifier:\s*[A-Za-z0-9.(_+ /-]*[A-Za-z0-9.)]")),
    ("BSD_CLAUSES", re.compile(
        r"(?i)redistribution\s+and\s+use\s+(?:in\s+source\s+and\s+binary\s+forms|"
        r"(?:is|are)\s+(?:allowed|permitted))|"
        r"use\s+in\s+source\s+and\s+binary\s+forms|"
        r"redistributions?\s+(?:of\s+source\s+code\s+must\s+retain|in\s+binary\s+form)"
    )),
    ("GO_GOVERNED_BY", re.compile(
        r"(?i)governed\s+by\s+(?:an?\s+|the\s+)?[\w .+-]{0,40}licen[cs]e"
    )),
    ("MPL", re.compile(
        r"(?i)mozilla\s+public\s+licen[cs]e|mozilla\.org/MPL|\bMPL\b[-\s]?\d\.\d"
    )),
    ("EPL", re.compile(r"(?i)eclipse\s+public\s+licen[cs]e|\bEPL\b[-\s]?\d")),
    ("CDDL", re.compile(
        r"(?i)common\s+development\s+and\s+distribution\s+licen[cs]e|\bCDDL\b"
    )),
    ("WTFPL", re.compile(
        r"(?i)do\s+what\s+the?\s+fuck\s+you\s+want\s+to\s+public\s+licen[cs]e|\bWTFPL\b"
    )),
    ("ISC", re.compile(
        r"(?i)permission\s+to\s+use,\s*copy,\s*modify[^\n;]{0,20}distribute|"
        r"\bISC\s+licen[cs]e\b"
    )),
    ("ZLIB", re.compile(
        r"(?i)altered\s+source\s+versions\s+must\s+be\s+plainly\s+marked|"
        r"zlib(?:/libpng)?\s+licen[cs]e|"
        r"origin\s+of\s+this\s+software\s+must\s+not\s+be\s+misrepresented"
    )),
    ("BOOST", _phrase_pattern("Boost Software License")),
    ("ARTISTIC", _phrase_pattern("Artistic License")),
    ("PSF", _phrase_pattern(
        "Python Software Foundation License", "PSF LICENSE AGREEMENT"
    )),
    ("OFL", _phrase_pattern("SIL Open Font License")),
    ("NCSA", _phrase_pattern(
        "University of Illinois/NCSA Open Source License", "NCSA Open Source License"
    )),
    ("EUPL", re.compile(r"(?i)european\s+union\s+public\s+licen[cs]e|\bEUPL\b")),
    ("UPL", _phrase_pattern("Universal Permissive License")),
    ("OSL", _phrase_pattern("Open Software License")),
    ("CECILL", re.compile(r"\bCeCILL\b", re.I)),
    # Any "<Capitalised words> Public License" notice that no family above named.
    # Case-sensitive on purpose: lowercase prose ("a public license") is not a notice.
    ("PUBLIC_LICENSE", re.compile(
        r"\b[A-Z][A-Za-z0-9]*(?:\s+[A-Z][A-Za-z0-9]*){0,5}\s+Public\s+License\b"
    )),
    ("CREATIVE_COMMONS", re.compile(
        r"(?i)creative\s+commons\s+(?:attribution|noncommercial|noderiv|sharealike|"
        r"public\s+domain|zero|licen[cs]e|BY|CC0)|"
        r"\bCC[-\s]?(?:BY(?:[-\s](?:SA|NC(?:[-\s]ND)?|ND))?|0)\b"
    )),
    ("UNLICENSE", _phrase_pattern(
        "free and unencumbered software released into the public domain"
    )),
    ("PUBLIC_DOMAIN", re.compile(
        r"(?i)(?:released|dedicated|placed|given)\s+(?:in|into|to)\s+the\s+public\s+domain|"
        r"is\s+in\s+the\s+public\s+domain|public\s+domain\s+dedication|\bCC0\b"
    )),
    ("RUST_DUAL", ("rust-dual",)),
)
_CONTEXT_GATED_FAMILIES = frozenset(_GNU_MENTIONS)

# Grant wording with no family signature: "released under the MIT license",
# "subject to the terms of the Foo License", "governed by an MIT-style license",
# "licensed under GPLv2". Pointers and metadata tags are deliberately absent: the
# standard classes them as negatives, not as weak evidence to escalate.
_GRANT_CLAUSE_PATTERNS = (
    re.compile(
        r"(?i)\b(?:licen[cs]ed|released|distributed|published|available)\s+"
        r"(?:under|per|pursuant\s+to|according\s+to)(?:\s+the\s+(?:terms|provisions)\s+of)?"
        r"[^\n;]{0,50}licen[cs]e\b"
    ),
    re.compile(
        rf"(?i)\b(?:licen[cs]ed|released|distributed|published|available|provided)\s+"
        rf"under\s+(?:the\s+)?(?:terms\s+of\s+)?(?:the\s+)?[^\n;]{{0,30}}?"
        rf"\b(?:{_NAMED_LICENSES})(?:[-\s]?(?:v(?:ersion)?[\s.]*)?\d[\w.-]*)?"
    ),
    re.compile(r"(?i)\bsubject\s+to\s+(?:the\s+)?(?:terms\s+of\s+)?[^\n;]{0,50}licen[cs]e\b"),
    re.compile(r"(?i)\bgoverned\s+by\s+(?:an?\s+|the\s+)?[^\n;]{0,40}licen[cs]e\b"),
    re.compile(r"(?i)\bunder\s+the\s+terms\s+of\s+(?:the\s+)?[^\n;]{0,50}licen[cs]e\b"),
    re.compile(r"(?i)\bdual[-\s]licen[cs]ed?\b[^\n;]{0,60}"),
    re.compile(
        r"(?i)\byou\s+(?:are\s+)?hereby\s+granted\b[^\n;]{0,120}licen[cs]e|"
        r"\bgrants?\s+to\s+you\b[^\n;]{0,120}licen[cs]e"
    ),
    re.compile(
        r"(?i)\byou\s+may\s+(?:opt\s+to\s+)?(?:use|copy|modify|redistribute|distribute)"
        r"[^\n;]{0,150}\bunder\s+(?:the\s+)?(?:terms\s+of\s+)?(?:the\s+)?"
        r"[^\n;]{0,40}(?:licen[cs]e|COPYING)\b"
    ),
    re.compile(r"(?i)\blicen[cs]ed\s+under\s+(?:a\s+|the\s+)?(?:CC|Creative\s+Commons)\b[^\n;]{0,40}"),
    re.compile(r"(?i)\bgranted\s+under\s+(?:the\s+)?[^\n;]{0,40}licen[cs]e\b"),
)

# Statements that withhold rights. They suppress grant-only candidates, whose evidence
# is wording rather than a family signature.
_WITHHOLDING_PATTERNS = (
    re.compile(r"(?i)no\s+licen[cs]e\s+is\s+granted"),
    re.compile(r"(?i)\bnot\s+licen[cs]ed\b"),
    re.compile(r"(?i)may\s+not\s+(?:be\s+)?(?:copied|reproduced|distributed|modified)"),
    re.compile(r"(?i)requires?\s+(?:a\s+)?(?:separate|written|commercial|paid)\s+licen[cs]e"),
    re.compile(
        r"(?i)licen[cs]e\s+(?:must\s+be\s+)?(?:obtained|requested|acquired|purchased|issued)\s+"
        r"(?:from|by|via)"
    ),
)
# Diagnostics only: restrictive wording, copyright-only banners and licence pointers.
_RESTRICTIVE_PATTERNS = (
    re.compile(r"(?i)\bconfidential\b"),
    re.compile(r"(?i)internal\s+use\s+only"),
    re.compile(r"(?i)proprietary(?:\s+and\s+confidential)?\b"),
    re.compile(r"(?i)(?:shall|may)\s+not\s+(?:use|copy|distribute|modify|reverse)"),
)
_SEEK_AUTHORIZATION_PATTERNS = (
    re.compile(r"(?i)for\s+licen[cs](?:ing|e)\s+(?:inquiries|requests|enquiries)"),
    re.compile(r"(?i)contact\s+[^\n;]{0,60}(?:@|legal|sales)"),
    re.compile(r"(?i)without\s+(?:the\s+)?(?:prior\s+)?written\s+permission"),
)
_COPYRIGHT_ONLY_PATTERNS = (
    re.compile(r"(?i)\bcopyright\b"),
    re.compile(r"\u00a9"),
    re.compile(r"(?i)\ball rights reserved\b"),
)
_POINTER_ONLY_PATTERNS = (
    re.compile(r"(?i)see\s+(?:the\s+)?(?:licen[cs]e|copying)\b"),
    re.compile(r"(?i)licen[cs]e\s+(?:is\s+)?(?:available|provided|included|described)\s+(?:in|at|under|from)\b"),
    re.compile(r"(?i)@\s*licen[cs]e\b"),
    re.compile(r"(?im)^\s*(?:[/#*;]+|//)?\s*licen[cs]e\s*[:=]\s*\S"),
    re.compile(r"(?im)^\s{0,3}#{1,6}\s*licen[cs]e\s*$"),
    re.compile(r"(?i)creative\s*commons\.org/licenses/|opensource\.org/licenses/"),
)

# Line-comment prefixes plus block-comment delimiters, so a license block written
# inside /* */, --[[ ]], (* *), <!-- --> or =begin/=end expands across its lines.
# "!" (Fortran) and '.\"' (troff/man) matter for scientific and manual-page sources.
_LINE_COMMENT_PREFIXES = (
    "//", "*", "#", ";", "--", "%", "'", '"', "!", ")", "dnl", '.\\"',
)
_BLOCK_COMMENTS = (
    ("/*", "*/"), ("--[[", "]]"), ("(*", "*)"), ("<!--", "-->"), ("=begin", "=end"),
    # JSP <%-- --%>, LilyPond %{ %}, AsciiDoc ////, Python/Julia head docstrings.
    ("<%--", "--%>"), ("%{", "%}"),
)
# Triple-quoted head docstrings (Python/Julia) are legal-notice carriers too.
_TRIPLE_QUOTE_COMMENTS = (('"""', '"""'), ("'''", "'''"))
_BLOCK_COMMENTS = _BLOCK_COMMENTS + _TRIPLE_QUOTE_COMMENTS
# AsciiDoc //// fences and 4-slash banners must be tested before the 2-slash pair.
_ASCIIDOC_FENCE = "////"
_RST_COMMENT_RE = re.compile(r"^\s*\.\.(?:\s+(?![\w.:-]+::)|\s*$)")
# A trove classifier ("License :: OSI Approved :: GNU General Public License v3") is a
# metadata tag, not a grant clause, so the standard classes it as negative.
_TROVE_CLASSIFIER_RE = re.compile(r"(?i)\blicen[cs]e\s*::")
# Banner frames, rules and empty comment lines: markers only, no words left.
_DECORATION_RE = re.compile(r"^[\s\-=*_~/#!.`'\"<>+|:]*$")
# Markdown and HTML carry no line-comment syntax: "#" is a heading there, so treating
# it as a comment would turn a README "## License" section into a strippable header.
_PROSE_ONLY_SUFFIXES = frozenset({
    "md", "markdown", "mdown", "mkd", "mkdn", "html", "htm", "xhtml", "shtml",
})


def _line_comment_prefixes(data: Any) -> tuple[str, ...]:
    """Line-comment markers for this record's language, empty for prose-only formats."""
    language = str(getattr(data, "language", "") or "").lower()
    if "markdown" in language or language in {"html", "xml"}:
        return ()
    for path in _path_values(data):
        suffix = path.rsplit(".", 1)[-1].lower() if "." in path else ""
        if suffix in _PROSE_ONLY_SUFFIXES:
            return ()
    return _LINE_COMMENT_PREFIXES


def _path_values(data: Any) -> list[str]:
    values = []
    for name in ("repo_file_path", "file_name", "path"):
        value = getattr(data, name, None)
        if isinstance(value, str) and value:
            values.append(value)
    meta = getattr(data, "file_meta", None)
    if isinstance(meta, dict):
        for name in ("file_path", "file_name", "repo_file_path", "path"):
            value = meta.get(name)
            if isinstance(value, str) and value and value not in values:
                values.append(value)
    return values


def _is_license_document(data: Any) -> bool:
    """True when the record's file name is itself a license document."""
    for path in _path_values(data):
        name = path.replace("\\", "/").strip().rstrip("/").rsplit("/", 1)[-1]
        if LICENSE_FILE_RE.match(name):
            return True
    return False


def _head_lines(content: str) -> list[str]:
    """Prefix of lines covering the first HEAD_BYTE_LIMIT bytes of the file."""
    head = []
    total = 0
    for line in content.splitlines()[:HEAD_LINE_CAP]:
        head.append(line)
        total += len(line.encode("utf-8", "ignore")) + 1
        if total > HEAD_BYTE_LIMIT:
            break
    return head


def _collapsed_region(lines: list[str]) -> tuple[str, list[tuple[int, int, int]]]:
    """Join head lines into one searchable string, dropping comment markers.

    Returns the collapsed text plus ``(start, end, line_index)`` spans so a match can
    be mapped back to the line it came from.
    """
    chunks = []
    spans = []
    cursor = 0
    for index, line in enumerate(lines):
        cleaned = " ".join(_MARKER_PREFIX_RE.sub("", line.replace(_BOM, "").strip()).split())
        if not cleaned:
            continue
        if _TROVE_CLASSIFIER_RE.search(cleaned):
            # Blank the tag out instead of dropping it: equal-length padding keeps every
            # other span offset intact while the tag can neither match a family nor
            # satisfy the GNU licensing context for a real notice elsewhere.
            cleaned = " " * len(cleaned)
        if chunks:
            cursor += 1
        spans.append((cursor, cursor + len(cleaned), index))
        chunks.append(cleaned)
        cursor += len(cleaned)
    return " ".join(chunks), spans


def _line_index(spans: list[tuple[int, int, int]], offset: int) -> int:
    for start, end, index in spans:
        if start <= offset < end:
            return index
    return spans[-1][2] if spans else 0


def _match_family(family: str, text: str) -> re.Match | None:
    if family in _CONTEXT_GATED_FAMILIES:
        mention = _GNU_MENTIONS[family].search(text)
        if mention and _GNU_CONTEXT.search(text):
            return mention
        return None
    if family == "RUST_DUAL":
        dual = re.search(
            r"(?i)licen[cs]ed\s+under\s+either\s+of|dual[-\s]licen[cs]|at\s+your\s+option|"
            r"under\s+either\s+of",
            text,
        )
        if dual and re.search(r"(?i)\bMIT\b", text) and re.search(
            r"(?i)apache\s+licen[cs]e|apache-2\.0", text
        ):
            return dual
        return None
    pattern = next(spec for name, spec in LICENSE_FAMILIES if name == family)
    return pattern.search(text)  # type: ignore[union-attr]


def _matched_families(text: str) -> list[tuple[str, re.Match]]:
    matches = []
    for family, _ in LICENSE_FAMILIES:
        match = _match_family(family, text)
        if match:
            matches.append((family, match))
    named = [item for item in matches if item[0] != "PUBLIC_LICENSE"]
    # The generic "<Name> Public License" catch-all only reports when nothing named it.
    return named or matches


def _multiline_blocks(lines: list[str]) -> list[tuple[int, int] | None]:
    """Map each line to the closed multi-line comment block that contains it.

    Unclosed delimiters are ignored on purpose: an unterminated ``<!--`` or ``/*`` would
    otherwise mark the rest of the file as comment and turn body prose into a header.
    """
    owners: list[tuple[int, int] | None] = [None] * len(lines)
    closer = None
    start = -1
    fence_start = -1
    for index, line in enumerate(lines):
        stripped = line.replace(_BOM, "").strip()
        if fence_start >= 0:
            if stripped.startswith(_ASCIIDOC_FENCE) and index > fence_start:
                for position in range(fence_start, index + 1):
                    owners[position] = (fence_start, index)
                fence_start = -1
            continue
        if closer is not None:
            if closer in stripped:
                for position in range(start, index + 1):
                    owners[position] = (start, index)
                closer = None
            continue
        if stripped.startswith(_ASCIIDOC_FENCE):
            fence_start = index
            continue
        opener = next((pair for pair in _BLOCK_COMMENTS if stripped.startswith(pair[0])), None)
        if opener is not None and opener[1] not in stripped[len(opener[0]):]:
            closer = opener[1]
            start = index
    return owners


def _comment_line_flags(
    lines: list[str], prefixes: tuple[str, ...] = _LINE_COMMENT_PREFIXES
) -> tuple[list[bool], list[bool]]:
    """Mark comment lines and, separately, lines inside a closed multi-line block."""
    owners = _multiline_blocks(lines)
    flags = []
    block_flags = []
    rst_indent = None
    for index, line in enumerate(lines):
        stripped = line.replace(_BOM, "").strip()
        if owners[index] is not None:
            rst_indent = None
            flags.append(True)
            block_flags.append(True)
            continue
        if rst_indent is not None:
            # reStructuredText comments: the ".." line plus its deeper-indented block.
            indent = len(line) - len(line.lstrip())
            if not stripped or indent > rst_indent:
                flags.append(True)
                block_flags.append(False)
                continue
            rst_indent = None
        if _RST_COMMENT_RE.match(line):
            rst_indent = len(line) - len(line.lstrip())
            flags.append(True)
            block_flags.append(False)
            continue
        if stripped.startswith(_ASCIIDOC_FENCE) or any(
            stripped.startswith(pair[0]) for pair in _BLOCK_COMMENTS
        ):
            # Self-contained single-line block comment.
            flags.append(True)
            block_flags.append(False)
            continue
        flags.append(bool(prefixes) and bool(stripped) and stripped.startswith(prefixes))
        block_flags.append(False)
    return flags, block_flags


def _cleaned_text(line: str) -> str:
    return _MARKER_PREFIX_RE.sub("", line.replace(_BOM, "").strip()).strip()


def _is_decoration(line: str) -> bool:
    """Banner frames and separator lines: no words survive marker stripping."""
    return bool(_DECORATION_RE.match(_cleaned_text(line)))


def _continues_license_block(line: str, is_comment: bool, in_block: bool) -> bool:
    """Block interiors always continue; line comments must still read as license text."""
    if in_block:
        return True
    if not is_comment:
        return False
    text = _cleaned_text(line)
    return not text or bool(_LICENSE_TEXT_RE.search(text))


def _block_span(
    lines: list[str], match_line: int, prefixes: tuple[str, ...] = _LINE_COMMENT_PREFIXES
) -> tuple[int, int]:
    """Expand a matched line to the legal comment block that carries it.

    A closed multi-line comment block is taken whole: the standard deletes the block
    holding the clause, including the copyright lines mixed into it. Otherwise the walk
    stays inside the contiguous comment run, never crosses into a different block, and
    trims banner and separator edges so decoration and neighbouring notices survive.
    """
    owners = _multiline_blocks(lines)
    own = owners[match_line] if match_line < len(owners) else None
    if own is not None:
        return own[0] + 1, own[1] + 1
    flags, block_flags = _comment_line_flags(lines, prefixes)
    start = match_line
    for _ in range(BLOCK_EXPANSION_LIMIT):
        previous = start - 1
        if previous < 0 or not flags[previous] or owners[previous] is not None:
            break
        if not _continues_license_block(lines[previous], flags[previous], block_flags[previous]):
            break
        start = previous
    end = match_line
    for _ in range(BLOCK_EXPANSION_LIMIT):
        following = end + 1
        if following >= len(lines) or not flags[following] or owners[following] is not None:
            break
        if not _continues_license_block(lines[following], flags[following], block_flags[following]):
            break
        end = following
    while start < match_line and _is_decoration(lines[start]):
        start += 1
    while end > match_line and _is_decoration(lines[end]):
        end -= 1
    return start + 1, end + 1


def _excerpt(lines: list[str], start: int, end: int) -> str:
    window = lines[start - 1:end][:EXCERPT_MAX_LINES]
    return "\n".join(line[:EXCERPT_LINE_CHARS] for line in window)[:EXCERPT_MAX_CHARS]


def _candidate(
    families: list[str],
    lines: list[str],
    start: int,
    end: int,
    license_document: bool,
    family_matched: bool,
    matched: str | None,
) -> dict[str, Any]:
    kind = "license document" if license_document else "license declaration block"
    summary = f"{kind} ({', '.join(families)}) spans lines {start}-{end}"
    if matched:
        summary = f"{summary}; wording {matched[:80]!r}"
    return {
        "families": families,
        "line_start": start,
        "line_end": end,
        "license_document": license_document,
        "family_matched": family_matched,
        "matched": (matched or "")[:EXCERPT_LINE_CHARS],
        "excerpt": _excerpt(lines, start, end),
        "summary": summary,
    }


def _withheld(text: str) -> bool:
    return any(pattern.search(text) for pattern in _WITHHOLDING_PATTERNS)


def _grant_candidate(
    collapsed: str,
    spans: list[tuple[int, int, int]],
    lines: list[str],
    match_line: int,
    prefixes: tuple[str, ...] = _LINE_COMMENT_PREFIXES,
) -> dict[str, Any] | None:
    """Candidate for explicit grant wording that no family signature covers.

    The span uses the same license-comment-block expansion as a family match, so the
    region the model adjudicates and the region cleaning would strip are identical and
    never bleed into adjacent code lines. Grant-only candidates never fail open: without
    a family signature the rule evidence is too weak to strip lines on an LLM outage.
    """
    if match_line >= len(lines):
        return None
    if _withheld(collapsed):
        return None
    for pattern in _GRANT_CLAUSE_PATTERNS:
        match = pattern.search(collapsed)
        if not match:
            continue
        start, end = _block_span(lines, _line_index(spans, match.start()), prefixes)
        return _candidate(
            ["LICENSE_GRANT"], lines, start, end, False, False, match.group(0).strip()
        )
    return None


def license_candidates(data: Any) -> list[dict[str, Any]]:
    """Stage one: license declaration candidates for model adjudication."""
    content = getattr(data, "content", None)
    if not isinstance(content, str):
        return []
    lines = content.splitlines()
    head = _head_lines(content)
    collapsed, spans = _collapsed_region(head)
    license_document = _is_license_document(data)
    prefixes = _line_comment_prefixes(data)
    matches = _matched_families(collapsed)
    if not matches and not license_document:
        anchor = None
        for pattern in _GRANT_CLAUSE_PATTERNS:
            match = pattern.search(collapsed)
            if match and not _withheld(collapsed):
                anchor = _line_index(spans, match.start())
                break
        if anchor is None:
            return []
        candidate = _grant_candidate(collapsed, spans, lines, anchor, prefixes)
        if candidate and _in_comment(lines, candidate["line_start"] - 1, prefixes):
            return [candidate]
        return []
    if license_document:
        # The whole file is license text rather than a header block inside code.
        families = [family for family, _ in matches] or ["LICENSE_FILE"]
        return [_candidate(
            families, lines, 1, max(len(lines), 1), True, True,
            matches[0][1].group(0).strip() if matches else None,
        )]
    anchor = _line_index(spans, min(match.start() for _, match in matches))
    if not _in_comment(lines, anchor, prefixes):
        # Licence wording carried by body prose, markup payload or a string constant:
        # there is no head comment block to strip, so the standard keeps the record.
        return []
    start, end = _block_span(lines, anchor, prefixes)
    return [_candidate(
        [family for family, _ in matches], lines, start, end, False, True,
        matches[0][1].group(0).strip(),
    )]


def _in_comment(
    lines: list[str], index: int, prefixes: tuple[str, ...] = _LINE_COMMENT_PREFIXES
) -> bool:
    """True when the given line is a comment line or sits inside a block comment."""
    if not lines or index < 0 or index >= len(lines):
        return False
    flags, block_flags = _comment_line_flags(lines, prefixes)
    return bool(flags[index] or block_flags[index])


def license_rule_finding(candidate: dict[str, Any]) -> dict[str, str]:
    """Deterministic hard finding for one confirmed license candidate."""
    return {
        "label": "Security.License_Header",
        "reason": (
            f"License declaration block ({', '.join(candidate['families'])}) spans lines "
            f"{candidate['line_start']}-{candidate['line_end']}; "
            "cleaning target: remove the whole header block including embedded copyright lines."
        ),
    }


def license_findings(data: Any) -> list[dict[str, str]]:
    """Deterministic findings, kept as the fail-open verdict without model review."""
    candidates = [
        candidate for candidate in license_candidates(data)
        if candidate.get("family_matched")
    ]
    return [license_rule_finding(candidates[0])] if candidates else []


def non_license_shapes(data: Any) -> list[str]:
    """Diagnostic helper: which standard-negative shapes a record exhibits."""
    content = getattr(data, "content", None)
    if not isinstance(content, str):
        return []
    region = "\n".join(_head_lines(content))
    shapes = []
    if any(pattern.search(region) for pattern in _RESTRICTIVE_PATTERNS):
        shapes.append("restrictive_or_confidential")
    if any(pattern.search(region) for pattern in _WITHHOLDING_PATTERNS):
        shapes.append("rights_withheld")
    if any(pattern.search(region) for pattern in _SEEK_AUTHORIZATION_PATTERNS):
        shapes.append("authorization_must_be_sought")
    if any(pattern.search(region) for pattern in _COPYRIGHT_ONLY_PATTERNS):
        shapes.append("copyright_only")
    if any(pattern.search(region) for pattern in _POINTER_ONLY_PATTERNS):
        shapes.append("license_pointer_or_tag")
    return shapes
