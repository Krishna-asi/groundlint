"""Parse AI-generated Markdown or plain text into blocks, claims and citations.

This stage is deterministic: no model is involved, so the same input always yields
the same claims.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import zip_longest

from .models import Block, Claim, Sentence
from .textutil import URL_RE, clean_text, collapse, split_sentences, trim_url, truncate


@dataclass
class Reference:
    key: str  # "3" for [3], "^note" for a footnote
    urls: list[str] = field(default_factory=list)
    text: str = ""


@dataclass
class ParsedDocument:
    blocks: list[Block]
    claims: list[Claim]
    references: dict[str, Reference]
    url_lines: dict[str, list[int]]
    skipped: int = 0  # sentences that make no checkable claim
    orphan_markers: int = 0  # [1]-style markers with no reference list to resolve them


# Block structure
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_IGNORE_COMMENT = re.compile(r"^[ \t]*<!--\s*groundlint-ignore\s*-->[ \t]*$", re.IGNORECASE)
_HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))??[ \t]*#*[ \t]*$")
_SETEXT = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
_RULE = re.compile(r"^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$")
_ITEM = re.compile(r"^([ \t]*)([-*+•]|\d{1,3}[.)])[ \t]+(.*)$")
_QUOTE_LINE = re.compile(r"^ {0,3}>[ \t]?(.*)$")
_TABLE_SEPARATOR = re.compile(r"^[ \t]*\|?[ \t]*:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)*\|?[ \t]*$")
_LINK_DEFINITION = re.compile(r"^ {0,3}\[(?!\^)(?P<label>[^\]]+)\]:[ \t]*(?P<rest>\S.*)$")
_FOOTNOTE_DEFINITION = re.compile(r"^ {0,3}\[\^(?P<label>[^\]]+)\]:[ \t]*(?P<rest>.*)$")
_REFERENCE_TITLE = re.compile(
    r"^(?:\d+\.?\s*)?(?:references?|sources?(?: cited)?|citations?|bibliography|works cited|"
    r"footnotes|links|further reading)\s*:?$",
    re.IGNORECASE,
)
_ENTRY = re.compile(r"^\s*(?:\[(?P<b>\d{1,3})\]:?|(?P<n>\d{1,3})[.)])\s*(?P<rest>.*)$")

# Citations
_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_INLINE_LINK = re.compile(
    r"\[(?P<text>(?:[^\[\]]|\[[^\[\]]*\])*)\]\(\s*<?(?P<url>(?:[^()\s<>]|\([^()\s]*\))+)>?"
    r"(?:\s+\"[^\"]*\"|\s+'[^']*')?\s*\)"
)
_REFERENCE_LINK = re.compile(r"\[(?P<text>[^\[\]]+)\]\[(?P<label>[^\[\]]*)\]")
_FOOTNOTE = re.compile(r"\[\^(?P<label>[^\]]+)\]")
_NUMERIC = re.compile(r"\[(?P<nums>\d{1,3}(?:[ \t]*[-–,][ \t]*\d{1,3})*)\](?!\()")
_SHORTCUT = re.compile(r"\[(?P<label>[^\[\]]+)\](?![(\[:])")
_AUTOLINK = re.compile(r"<(https?://[^>\s]+)>", re.IGNORECASE)
_DOI = re.compile(r"(?:\bdoi:[ \t]*)?\b(10\.\d{4,9}/[^\s\"'<>\]]+)", re.IGNORECASE)
_ARXIV = re.compile(r"\barXiv:[ \t]*(\d{4}\.\d{4,5})(?:v\d+)?", re.IGNORECASE)
_AUTHOR_YEAR = re.compile(
    r"\((?P<author>(?:(?:van|von|de|der|del|da|di|le|la)[ \t]+)*[A-Z][\w'’\-]+"
    r"(?:[ \t]+[A-Z][\w'’\-]+){0,2})(?:[ \t]+(?:et al\.?|and|&)(?:[ \t]+[A-Z][\w'’\-]+)?)?"
    r",?[ \t]+(?P<year>(?:19|20)\d{2})[a-z]?\)"
)
_GENERIC_LINK_TEXT = re.compile(
    r"^(?:source|sources|link|here|ref|reference|citation|read more|more|\[?\d{1,3}\]?|🔗|↗)$",
    re.IGNORECASE,
)

# Claim selection
_WORDISH = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]|\w+")
_CITATION_ONLY = re.compile(
    r"^[\W_]*(?:(?:source|sources|ref|refs|references?|via|from|see|see also)[\W_]*)?$",
    re.IGNORECASE,
)
_META = re.compile(
    r"^(?:here(?:'s| is| are)|below (?:is|are)|the following|let me|i hope|i'?ll|i will|"
    r"feel free|sure\b|certainly|great question|absolutely|as an ai)\b",
    re.IGNORECASE,
)
_NAVIGATION = re.compile(
    r"^(?:see\b|for more\b|read more\b|learn more\b|visit\b|check out\b|refer to\b|click\b|"
    r"more (?:info|information|details)\b|you can (?:find|read|learn)\b|available at\b)",
    re.IGNORECASE,
)
_QUOTE_PAIRS = re.compile(r'"([^"]*)"|“([^“”]*)”|«([^«»]*)»')
_MINOR_WORDS = frozenset(
    ["a", "an", "the", "of", "and", "or", "in", "on", "to", "for", "vs", "with", "is"]
)
_ATTRIBUTION_LINE = re.compile(r"^(?:—|–|--|-)\s*(?P<who>.{2,100})$")
_ATTRIBUTION_TAIL = re.compile(r"[\"”»]\s*(?:—|–|--)\s*(?P<who>[^\"”—–]{2,100})$")


def parse_document(source: str) -> ParsedDocument:
    lines = clean_text(source).split("\n")
    link_definitions, references, definition_lines = _collect_definitions(lines)
    blocks = _segment(lines, definition_lines)
    _mark_reference_sections(blocks)
    _add_listed_references(blocks, references)
    reader = _CitationReader(references, link_definitions)
    claims, skipped = _build_claims(blocks, reader)
    return ParsedDocument(blocks, claims, references, reader.url_lines, skipped, reader.orphans)


def find_quotes(plain: str) -> list[str]:
    """Direct quotations of four or more words (titles in quotes are ignored)."""
    quotes = []
    for match in _QUOTE_PAIRS.finditer(plain):
        quote = next(g for g in match.groups() if g is not None).strip()
        if len(quote.split()) < 4 and len(_WORDISH.findall(quote)) < 8:
            continue
        if not _looks_like_title(quote):
            quotes.append(quote.rstrip(",;:"))
    return quotes


def _looks_like_title(quote: str) -> bool:
    if quote.endswith((".", "!", "?")):
        return False
    words = (w.strip(".,:;!?()'") for w in quote.split())
    significant = [w for w in words if w and w.lower() not in _MINOR_WORDS]
    capitalised = sum(1 for w in significant if w[0].isupper() or w[0].isdigit())
    return bool(significant) and capitalised >= 0.8 * len(significant)


def _normalise_url(url: str) -> str:
    return "https://" + url if url.lower().startswith("www.") else url


def _urls_in(text: str) -> list[str]:
    urls = [_normalise_url(trim_url(m.group(0))) for m in URL_RE.finditer(text)]
    rest = URL_RE.sub(" ", text)
    urls += ["https://doi.org/" + trim_url(m[1]) for m in _DOI.finditer(rest)]
    urls += [f"https://arxiv.org/abs/{m[1]}" for m in _ARXIV.finditer(rest)]
    return list(dict.fromkeys(urls))


def _merge(first: list[str], second: list[str]) -> list[str]:
    return list(dict.fromkeys([*first, *second]))


def _strip_emphasis(text: str) -> str:
    return text.strip().strip("*_ ").strip()


def _split_row(line: str) -> list[str]:
    line = line.strip().removeprefix("|")
    if line.endswith("|") and not line.endswith("\\|"):
        line = line[:-1]
    return [cell.strip().replace("\\|", "|") for cell in re.split(r"(?<!\\)\|", line)]


def _collect_definitions(
    lines: list[str],
) -> tuple[dict[str, str], dict[str, Reference], dict[int, bool]]:
    """Find ``[label]: url`` and footnote definitions.

    The third result maps a consumed line index to whether it should still be shown
    in the report's reference list.
    """
    link_definitions: dict[str, str] = {}
    references: dict[str, Reference] = {}
    consumed: dict[int, bool] = {}
    fence = ""
    i = 0
    while i < len(lines):
        line = lines[i]
        if fence:
            if line.lstrip().startswith(fence):
                fence = ""
        elif marker := _FENCE.match(line):
            fence = marker[1]
        elif footnote := _FOOTNOTE_DEFINITION.match(line):
            body = [footnote["rest"]]
            consumed[i] = True
            while i + 1 < len(lines) and lines[i + 1].startswith(("  ", "\t")):
                if not lines[i + 1].strip():
                    break
                i += 1
                body.append(lines[i].strip())
                consumed[i] = False
            text = collapse(" ".join(body))
            key = "^" + footnote["label"].strip().lower()
            references[key] = Reference(key, _urls_in(text), text)
        elif definition := _LINK_DEFINITION.match(line):
            label, rest = definition["label"].strip(), definition["rest"].strip()
            urls = _urls_in(rest)
            if label.isdigit():
                references[label] = Reference(label, urls, rest)
                consumed[i] = True
                if urls:
                    link_definitions[label] = urls[0]
            elif urls and URL_RE.match(rest.lstrip("<")):
                link_definitions[label.lower()] = urls[0]
                consumed[i] = False
        i += 1
    return link_definitions, references, consumed


def _segment(lines: list[str], consumed: dict[int, bool]) -> list[Block]:
    blocks: list[Block] = []
    pending: Block | None = None

    def flush() -> None:
        nonlocal pending
        if pending is not None:
            blocks.append(pending)
            pending = None

    def extend(kind: str, number: int, content: str, marker: str = "", level: int = 0) -> None:
        nonlocal pending
        if pending is None or pending.kind != kind:
            flush()
            pending = Block(kind, number, marker=marker, level=level)
        pending.lines.append((number, content))

    i = 0
    if lines and lines[0].strip() == "---":  # YAML front matter
        end = next((j for j in range(1, len(lines)) if lines[j].strip() in ("---", "...")), None)
        i = end + 1 if end is not None else 0

    while i < len(lines):
        line, number = lines[i], i + 1
        if i in consumed:
            flush()
            if consumed[i]:
                text = line.strip()
                blocks.append(Block("reference", number, text=text, lines=[(number, text)]))
            i += 1
            continue
        if not line.strip():
            flush()
            i += 1
            continue
        if _IGNORE_COMMENT.match(line):
            flush()
            blocks.append(Block("ignore", number))
            i += 1
            continue
        if fence := _FENCE.match(line):
            flush()
            body = []
            i += 1
            while i < len(lines) and not lines[i].lstrip().startswith(fence[1]):
                body.append(lines[i])
                i += 1
            blocks.append(Block("code", number, text="\n".join(body)))
            i += 1
            continue
        if heading := _HEADING.match(line):
            flush()
            level, title = len(heading[1]), heading[2] or ""
            blocks.append(Block("heading", number, level=level, text=title))
            i += 1
            continue
        if (
            pending is not None
            and pending.kind == "paragraph"
            and len(pending.lines) == 1
            and _SETEXT.match(line)
        ):
            first, title = pending.lines[0]
            pending = None
            level = 1 if "=" in line else 2
            blocks.append(Block("heading", first, level=level, text=title))
            i += 1
            continue
        if _RULE.match(line):
            flush()
            blocks.append(Block("rule", number))
            i += 1
            continue
        if (
            "|" in line
            and i + 1 < len(lines)
            and "|" in lines[i + 1]
            and _TABLE_SEPARATOR.match(lines[i + 1])
        ):
            flush()
            table = Block("table", number, header=_split_row(line))
            i += 2
            while i < len(lines) and lines[i].strip() and "|" in lines[i]:
                table.rows.append((i + 1, _split_row(lines[i])))
                i += 1
            blocks.append(table)
            continue
        if quote := _QUOTE_LINE.match(line):
            extend("quote", number, quote[1].strip())
        elif item := _ITEM.match(line):
            flush()
            depth = len(item[1].expandtabs(4)) // 2
            extend("item", number, item[3].strip(), marker=item[2], level=depth)
        elif _REFERENCE_TITLE.match(_strip_emphasis(line)):
            flush()  # a bare "Sources:" line acts as a low-level heading
            blocks.append(Block("heading", number, level=7, text=line.strip()))
        elif pending is not None and pending.kind == "item" and line[:1] in (" ", "\t"):
            pending.lines.append((number, line.strip()))
        else:
            extend("paragraph", number, line.strip())
        i += 1
    flush()
    return blocks


def _mark_reference_sections(blocks: list[Block]) -> None:
    section: int | None = None
    for block in blocks:
        if block.kind == "heading":
            if _REFERENCE_TITLE.match(_strip_emphasis(block.text)):
                section = block.level
            elif section is not None and block.level <= section:
                section = None
        elif section is not None and block.kind in ("paragraph", "item", "quote"):
            block.kind = "reference"


def _add_listed_references(blocks: list[Block], references: dict[str, Reference]) -> None:
    next_key = max((int(k) for k in references if k.isdigit()), default=0) + 1
    for block in blocks:
        if block.kind != "reference":
            continue
        entries: list[tuple[str | None, str]] = []
        if block.marker:  # a list item is one entry
            marker = block.marker.rstrip(".)")
            text = " ".join(content for _, content in block.lines)
            entries.append((marker if marker.isdigit() else None, text))
        else:
            for _, content in block.lines:
                if content.startswith("[^"):
                    continue
                if match := _ENTRY.match(content):
                    entries.append((match["b"] or match["n"], match["rest"]))
                elif entries and not URL_RE.match(content):
                    entries[-1] = (entries[-1][0], f"{entries[-1][1]} {content}")
                else:
                    entries.append((None, content))
        for key, text in entries:
            key = key or str(next_key)
            next_key = max(next_key, int(key) + 1)
            if key not in references or not references[key].urls:
                references[key] = Reference(key, _urls_in(text), collapse(text))


def _plain(text: str) -> str:
    """Strip Markdown so only the statement itself is left."""
    text = re.sub(r"</?[A-Za-z][^<>\n]{0,80}>", " ", text)
    text = re.sub(r"`([^`\n]*)`", r"\1", text)
    text = re.sub(r"(\*\*|__)(?=\S)(.+?)(?<=\S)\1", r"\2", text)
    text = re.sub(r"(?<![\w*])\*(?=\S)([^*\n]+?)(?<=\S)\*(?![\w*])", r"\1", text)
    text = re.sub(r"(?<![\w_])_(?=\S)([^_\n]+?)(?<=\S)_(?![\w_])", r"\1", text)
    text = text.replace("**", "").replace("__", "")
    text = re.sub(
        r"\((?:\s|[;,:]|\b(?:see|also|source|sources|via|ref)\b)*\)",
        " ",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(r"\[\s*\]", " ", text)
    return re.sub(r" +([.,;:!?])", r"\1", collapse(text)).strip()


def _expand(spec: str) -> list[int]:
    """``"1, 3-5"`` -> ``[1, 3, 4, 5]``."""
    numbers: list[int] = []
    for part in spec.split(","):
        bounds = [int(x) for x in re.split(r"[-–]", part) if x.strip()]
        if len(bounds) == 2 and 0 < bounds[1] - bounds[0] < 20:
            numbers.extend(range(bounds[0], bounds[1] + 1))
        else:
            numbers.extend(bounds)
    return numbers


class _CitationReader:
    """Resolve every citation style in a piece of inline Markdown to URLs."""

    def __init__(self, references: dict[str, Reference], link_definitions: dict[str, str]):
        self.references = references
        self.link_definitions = link_definitions
        self.numbered = any(key.isdigit() for key in references)
        self.url_lines: dict[str, list[int]] = {}
        self.orphans = 0

    def note(self, urls: list[str], line: int) -> None:
        for url in urls:
            lines = self.url_lines.setdefault(url, [])
            if line not in lines:
                lines.append(line)

    def read(self, raw: str, line: int) -> tuple[list[str], list[str], str]:
        """Return ``(cited URLs, dangling markers, plain text)``."""
        urls: list[str] = []
        dangling: list[str] = []

        def add(url: str) -> None:
            url = _normalise_url(url)
            if url.lower().startswith(("http://", "https://")) and url not in urls:
                urls.append(url)

        def resolve(key: str) -> bool:
            reference = self.references.get(key)
            if reference is None:
                return False
            for url in reference.urls:
                add(url)
            return True

        def inline(match: re.Match[str]) -> str:
            target, label = match["url"], match["text"].strip()
            if re.match(r"(?i)https?://|www\.", target):
                add(target)
            if _GENERIC_LINK_TEXT.match(label) or URL_RE.fullmatch(label):
                return " "
            return label

        def reference_link(match: re.Match[str]) -> str:
            text = match["text"].strip()
            label = (match["label"] or text).strip().lower()
            if text.isdigit() or label not in self.link_definitions:
                return match.group(0)
            add(self.link_definitions[label])
            return " " if _GENERIC_LINK_TEXT.match(text) else text

        def footnote(match: re.Match[str]) -> str:
            if not resolve("^" + match["label"].strip().lower()):
                dangling.append(f"[^{match['label']}]")
            return " "

        def numeric(match: re.Match[str]) -> str:
            for number in _expand(match["nums"]):
                key = str(number)
                if key in self.link_definitions:
                    add(self.link_definitions[key])
                elif not resolve(key):
                    if not self.numbered:
                        self.orphans += 1
                    elif number > 0:
                        dangling.append(f"[{number}]")
            return " "

        def shortcut(match: re.Match[str]) -> str:
            label = match["label"].strip().lower()
            if label not in self.link_definitions:
                return match.group(0)
            add(self.link_definitions[label])
            return match["label"]

        def autolink(match: re.Match[str]) -> str:
            add(match[1])
            return " "

        def bare(match: re.Match[str]) -> str:
            url = trim_url(match.group(0))
            add(url)
            return " " + match.group(0)[len(url) :]

        def doi(match: re.Match[str]) -> str:
            value = trim_url(match[1])
            add("https://doi.org/" + value)
            return " " + match[1][len(value) :]

        def arxiv(match: re.Match[str]) -> str:
            add("https://arxiv.org/abs/" + match[1])
            return " "

        def author_year(match: re.Match[str]) -> str:
            author, year = match["author"].split()[-1].lower(), match["year"]
            hits = [
                r for r in self.references.values() if author in r.text.lower() and year in r.text
            ]
            for reference in hits:
                for url in reference.urls:
                    add(url)
            return " " if hits else match.group(0)

        steps: list[tuple[re.Pattern[str], Callable[[re.Match[str]], str]]] = [
            (_INLINE_LINK, inline),
            (_REFERENCE_LINK, reference_link),
            (_FOOTNOTE, footnote),
            (_NUMERIC, numeric),
            (_SHORTCUT, shortcut),
            (_AUTOLINK, autolink),
            (URL_RE, bare),
            (_DOI, doi),
            (_ARXIV, arxiv),
            (_AUTHOR_YEAR, author_year),
        ]
        text = _IMAGE.sub(" ", raw)
        for pattern, replace in steps:
            text = pattern.sub(replace, text)
        self.note(urls, line)
        return urls, dangling, _plain(text)


def _is_claim(plain: str, cited: bool, quotes: list[str]) -> bool:
    if quotes:
        return True
    words = len(_WORDISH.findall(plain))
    if words < 2 or plain.endswith(("?", "？", ":", "：")):
        return False
    has_digit = any(c.isdigit() for c in plain)
    if _NAVIGATION.match(plain) and not has_digit:
        return False
    if cited or has_digit:
        return True
    return words >= 4 and not _META.match(plain)


def _context(heading: str, lead_in: str, previous: str) -> str:
    """Text the judge may use to resolve "it", "they" and the like."""
    parts = [f"Section: {heading}."] if heading else []
    if lead_in and lead_in != previous:
        parts.append(lead_in)
    if previous:
        parts.append(previous)
    return truncate(" ".join(parts), 400)


def _join(lines: list[tuple[int, str]]) -> tuple[str, Callable[[int], int]]:
    text = ""
    starts: list[tuple[int, int]] = []
    for number, content in lines:
        if text:
            text += " "
        starts.append((len(text), number))
        text += content

    def line_at(offset: int) -> int:
        current = starts[0][1]
        for start, number in starts:
            if start > offset:
                break
            current = number
        return current

    return text, line_at


def _split_attribution(lines: list[tuple[int, str]]) -> tuple[str, str]:
    texts = [content for _, content in lines if content]
    if len(texts) > 1 and (match := _ATTRIBUTION_LINE.match(texts[-1])):
        return " ".join(texts[:-1]), match["who"]
    joined = " ".join(texts)
    if match := _ATTRIBUTION_TAIL.search(joined):
        return joined[: match.start() + 1], match["who"]
    return joined, ""


def _build_claims(blocks: list[Block], reader: _CitationReader) -> tuple[list[Claim], int]:
    claims: list[Claim] = []
    skipped = 0
    sentence_id = 0
    heading = ""
    previous = ""  # last sentence, so the judge can resolve pronouns
    lead_in = ""  # "The report highlights:" introduces the items that follow
    lead_in_urls: list[str] = []
    ignore_next = False

    def new_claim(text: str, line: int, **kwargs: object) -> Claim:
        claim = Claim(len(claims) + 1, text, sentence_id, line, **kwargs)  # type: ignore[arg-type]
        claims.append(claim)
        return claim

    for block in blocks:
        if block.kind == "ignore":
            ignore_next = True
            continue
        if ignore_next:
            ignore_next = False
            if block.kind == "paragraph":
                text, line_at = _join(block.lines)
                for start, end in split_sentences(text):
                    sentence_id += 1
                    block.sentences.append(Sentence(sentence_id, text[start:end], line_at(start)))
                previous, lead_in, lead_in_urls = "", "", []
                continue

        if block.kind == "heading":
            heading = reader.read(block.text, block.line)[2]
            previous, lead_in, lead_in_urls = "", "", []

        elif block.kind == "reference":
            for number, content in block.lines:
                reader.note(_urls_in(content), number)

        elif block.kind in ("paragraph", "item"):
            if block.kind == "paragraph":
                lead_in, lead_in_urls = "", []
            text, line_at = _join(block.lines)
            in_block: list[Claim] = []
            pending: list[str] = []  # citations seen before any claim in this block
            for start, end in split_sentences(text):
                sentence_id += 1
                sentence = Sentence(sentence_id, text[start:end], line_at(start))
                block.sentences.append(sentence)
                urls, dangling, plain = reader.read(sentence.text, sentence.line)

                if (urls or dangling) and _CITATION_ONLY.match(plain):
                    # "Source: <url>" after a paragraph backs every uncited claim in it.
                    whole = re.match(r"[\W_]*sources?\b", plain, re.IGNORECASE)
                    targets = [c for c in in_block if not c.urls] if whole else in_block[-1:]
                    for claim in targets:
                        claim.urls = _merge(claim.urls, urls)
                        claim.dangling = _merge(claim.dangling, dangling)
                    if not targets:
                        pending = _merge(pending, urls)
                    continue

                quotes = find_quotes(plain)
                if plain.endswith((":", "：")) and not quotes:
                    lead_in, lead_in_urls, previous = plain, urls, plain
                    skipped += 1
                    continue
                if not _is_claim(plain, bool(urls or dangling), quotes):
                    if len(plain.split()) >= 4 and not _NAVIGATION.match(plain):
                        previous = plain
                    skipped += 1
                    continue

                inherited = pending or (lead_in_urls if block.kind == "item" else [])
                in_block.append(
                    new_claim(
                        plain,
                        sentence.line,
                        context=_context(heading, lead_in, previous),
                        urls=urls or list(inherited),
                        quotes=quotes,
                        dangling=dangling,
                    )
                )
                pending = []
                previous = plain

        elif block.kind == "quote":
            sentence_id += 1
            raw = " ".join(content for _, content in block.lines).strip()
            block.sentences.append(Sentence(sentence_id, raw, block.line))
            body, who = _split_attribution(block.lines)
            urls, dangling, plain = reader.read(body, block.line)
            who_urls, who_dangling, who_plain = reader.read(who, block.lines[-1][0])
            quote = plain.strip().strip('"“”«»').strip()
            if len(quote.split()) < 4:
                skipped += 1
                continue
            new_claim(
                f"Quote attributed to {who_plain}: “{quote}”" if who_plain else f"“{quote}”",
                block.line,
                context=_context(heading, lead_in, previous),
                urls=_merge(urls, who_urls) or list(lead_in_urls),
                quotes=[quote],
                dangling=_merge(dangling, who_dangling),
                bare_quote=not who_plain,
            )

        elif block.kind == "table":
            header = [reader.read(cell, block.line)[2] for cell in block.header]
            for number, cells in block.rows:
                sentence_id += 1
                block.sentences.append(Sentence(sentence_id, " | ".join(cells), number))
                urls, dangling, values = [], [], []
                for cell in cells:
                    cell_urls, cell_dangling, value = reader.read(cell, number)
                    urls = _merge(urls, cell_urls)
                    dangling = _merge(dangling, cell_dangling)
                    values.append(value)
                parts = [
                    f"{name}: {value}" if name else value
                    for name, value in zip_longest(header, values, fillvalue="")
                    if value
                ]
                if len(parts) < 2 and not urls:
                    skipped += 1
                    continue
                row = "; ".join(parts)
                new_claim(
                    row,
                    number,
                    context=_context(heading, lead_in, previous),
                    urls=urls or list(lead_in_urls),
                    quotes=find_quotes(row),
                    dangling=dangling,
                )

    return claims, skipped
