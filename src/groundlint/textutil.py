"""Text handling: cleaning, sentence splitting, numbers, and match normalisation."""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

# Control, zero-width and bidirectional-override characters. Everything groundlint
# prints comes from untrusted files and web pages, so these are removed at the door.
_UNSAFE = re.compile(
    "[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f"
    "\u200b\u200e\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]"
)


def clean_text(text: str) -> str:
    return _UNSAFE.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))


def collapse(text: str) -> str:
    return " ".join(text.split())


def truncate(text: str, limit: int) -> str:
    text = collapse(text)
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


# --- URLs ---------------------------------------------------------------------

URL_RE = re.compile(r"(?:https?://|www\.)[^\s<>\[\]\"'`]+", re.IGNORECASE)


def trim_url(url: str) -> str:
    """Drop sentence punctuation and unbalanced parentheses stuck to a URL."""
    while url:
        last = url[-1]
        if last in ".,;:!?*_~’”" or (last == ")" and url.count(")") > url.count("(")):
            url = url[:-1]
        else:
            break
    return url


# --- Match normalisation ------------------------------------------------------

_PERCENT_WORD = re.compile(r"(?<=\d)[ \t]?per[ \t]?cent\b", re.IGNORECASE)
_KEPT_SYMBOLS = "%$€£¥₹"
# Much of Europe writes 2.5 as "2,5", which must not read as 25. Only a lone comma
# before one or two digits counts: not "1,200", "1,00,000" or "May 5,2019".
_DECIMAL_COMMA = re.compile(r"(?<![\d,])\d+,(?=\d{1,2}(?!,?\d))")


@lru_cache(maxsize=8192)
def _fold(char: str) -> str:
    decomposed = unicodedata.normalize("NFKD", char)
    return "".join(c for c in decomposed if c.isalnum()).casefold()


def squash_with_map(text: str) -> tuple[str, list[int]]:
    """Reduce text to the characters that carry meaning.

    Case, spacing, punctuation, ligatures, accents and line-break hyphens are all
    ignored, so PDF extraction quirks do not look like misquotes. Decimal points
    and commas, minus signs and currency/percent symbols survive, so ``1.5`` never
    equals ``15``. The second value maps each output character to its input index.
    """
    out: list[str] = []
    positions: list[int] = []
    percents = {m.start(): m.end() for m in _PERCENT_WORD.finditer(text)}
    decimal_commas = {m.end() - 1 for m in _DECIMAL_COMMA.finditer(text)}
    i, size = 0, len(text)
    while i < size:
        if i in percents:
            out.append("%")
            positions.append(i)
            i = percents[i]
            continue
        char = text[i]
        if char.isascii() and char.isalnum():
            out.append(char.lower())
            positions.append(i)
        elif char in _KEPT_SYMBOLS:
            out.append(char)
            positions.append(i)
        elif char == "." and 0 < i < size - 1 and text[i - 1].isdigit() and text[i + 1].isdigit():
            out.append(".")
            positions.append(i)
        elif i in decimal_commas:
            out.append(",")
            positions.append(i)
        elif (
            char in "-−"
            and i + 1 < size
            and text[i + 1].isdigit()
            and (i == 0 or not text[i - 1].isalnum())
        ):
            out.append("-")
            positions.append(i)
        elif not char.isascii():
            for folded in _fold(char):
                out.append(folded)
                positions.append(i)
        i += 1
    return "".join(out), positions


def squash(text: str) -> str:
    return squash_with_map(text)[0]


# --- Sentence splitting -------------------------------------------------------

_MD_LINK = re.compile(
    r"!?\[(?:[^\[\]]|\[[^\[\]]*\])*\]\((?:[^()\s]|\([^()\s]*\))*(?:\s+\"[^\"]*\")?\)"
)
_CODE_SPAN = re.compile(r"`[^`\n]+`")
_QUOTED_SPAN = re.compile(r'"[^"\n]{1,600}"|“[^”\n]{1,600}”|«[^»\n]{1,600}»')
_BOUNDARY = re.compile(
    r"(?P<punct>[.!?…]+|[。！？]+)"
    r"(?P<close>[\"'”’»)\]*_]*)"
    r"(?P<marks>(?:[ \t]?\[\^?[\w\-–, ]{1,20}\](?!\())*)"
    r"(?=\s|$|(?<=[。！？]))"
)
_ABBREVIATIONS = frozenset(
    [
        "e.g",
        "i.e",
        "cf",
        "vs",
        "al",
        "fig",
        "figs",
        "eq",
        "eqs",
        "nos",
        "vol",
        "pp",
        "p",
        "dr",
        "mr",
        "mrs",
        "ms",
        "prof",
        "sr",
        "jr",
        "st",
        "mt",
        "approx",
        "est",
        "dept",
        "gov",
        "sen",
        "rep",
        "gen",
        "col",
        "lt",
        "sgt",
        "jan",
        "feb",
        "mar",
        "apr",
        "jun",
        "jul",
        "aug",
        "sep",
        "sept",
        "oct",
        "nov",
        "dec",
    ]
)
# These often end a sentence too, so they only block a split before a lowercase-ish start.
_SOFT_ABBREVIATIONS = frozenset(
    ["inc", "ltd", "corp", "co", "etc", "u.s", "u.k", "e.u", "u.n", "a.m", "p.m"]
)
_SENTENCE_STARTERS = frozenset(
    [
        "The",
        "This",
        "That",
        "These",
        "Those",
        "It",
        "Its",
        "In",
        "On",
        "At",
        "A",
        "An",
        "However",
        "Meanwhile",
        "Additionally",
        "Also",
        "We",
        "They",
        "He",
        "She",
        "But",
        "And",
        "According",
        "For",
        "As",
        "Overall",
        "Their",
        "His",
        "Her",
        "Our",
        "Many",
        "Some",
        "Most",
        "Each",
    ]
)


def _mask(text: str) -> str:
    """Hide punctuation that cannot end a sentence, keeping every index unchanged."""
    chars = list(text)

    def blank(start: int, end: int) -> None:
        for k in range(start, end):
            chars[k] = "x"

    for match in _MD_LINK.finditer(text):
        blank(match.start(), match.end())
    for match in _CODE_SPAN.finditer(text):
        blank(match.start(), match.end())
    for match in URL_RE.finditer(text):
        blank(match.start(), match.start() + len(trim_url(match.group(0))))
    for match in _QUOTED_SPAN.finditer("".join(chars)):
        # Keep the punctuation right before the closing quote: it may end the sentence.
        for k in range(match.start() + 1, match.end() - 2):
            if chars[k] in ".!?…":
                chars[k] = "x"
    return "".join(chars)


def _is_abbreviation(text: str, dot: int, after: str) -> bool:
    match = re.search(r"([^\W\d_](?:[^\W\d_]|\.)*)$", text[max(0, dot - 12) : dot])
    if not match:
        return False
    word = match.group(1)
    lower = word.lower()
    if lower == "no":
        return after.lstrip()[:1].isdigit()
    if lower in _SOFT_ABBREVIATIONS or (len(word) == 1 and word.isupper()):
        following = re.match(r"\W*([A-Za-z]+)", after)
        return not (following and following.group(1) in _SENTENCE_STARTERS)
    return lower in _ABBREVIATIONS


def split_sentences(text: str) -> list[tuple[int, int]]:
    """Return ``(start, end)`` spans of the sentences in one paragraph of text."""
    masked = _mask(text)
    spans: list[tuple[int, int]] = []
    start = 0
    for match in _BOUNDARY.finditer(masked):
        end = match.end()
        if masked[end:].lstrip()[:1].islower():
            continue
        if (
            match.group("punct") == "."
            and not match.group("close")
            and _is_abbreviation(text, match.start(), text[end:])
        ):
            continue
        spans.append((start, end))
        start = end
    spans.append((start, len(text)))

    trimmed = []
    for a, b in spans:
        while a < b and text[a].isspace():
            a += 1
        while b > a and text[b - 1].isspace():
            b -= 1
        if b > a:
            trimmed.append((a, b))
    return trimmed


def sentences(text: str) -> list[str]:
    """Split a multi-paragraph source into sentences (newlines also separate them)."""
    out: list[str] = []
    for line in text.split("\n"):
        out.extend(line[a:b] for a, b in split_sentences(line))
    return out


# --- Numbers ------------------------------------------------------------------

_NUMBER = re.compile(
    r"(?<![\w.])(?P<int>\d{1,3}(?:,\d{3})+|\d+)(?P<frac>\.\d+)?"
    r"(?:(?P<short>k|mn|m|bn|tn)(?!\w)"
    r"|[ \t]?(?P<word>thousand|million|billion|trillion)\b"
    r"|(?!\w|\.\d))",
    re.IGNORECASE,
)
_SCALES = {
    "k": 1e3,
    "thousand": 1e3,
    "m": 1e6,
    "mn": 1e6,
    "million": 1e6,
    "bn": 1e9,
    "billion": 1e9,
    "tn": 1e12,
    "trillion": 1e12,
}
# "one" is left out on purpose: it is usually a pronoun, not a quantity.
_NUMBER_WORDS = dict(
    zip(
        [
            "two",
            "three",
            "four",
            "five",
            "six",
            "seven",
            "eight",
            "nine",
            "ten",
            "eleven",
            "twelve",
            "thirteen",
            "fourteen",
            "fifteen",
            "sixteen",
            "seventeen",
            "eighteen",
            "nineteen",
            "twenty",
        ],
        range(2, 21),
        strict=True,
    )
) | {
    w: n * 10
    for n, w in enumerate(["thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"], 3)
}
_NUMBER_WORD = re.compile(
    r"\b(" + "|".join(_NUMBER_WORDS) + r")\b(?:[ \t]+(thousand|million|billion|trillion)\b)?",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Number:
    value: float
    scaled: bool  # "48.2 million" may legitimately round "48,213,000"
    raw: str
    start: int = 0  # position in the text it was read from
    end: int = 0

    def matches(self, other: Number) -> bool:
        if self.scaled or other.scaled:
            return math.isclose(self.value, other.value, rel_tol=0.005)
        return self.value == other.value


def extract_numbers(text: str) -> list[Number]:
    numbers = []
    for match in _NUMBER.finditer(text):
        value = float(match["int"].replace(",", "") + (match["frac"] or ""))
        unit = (match["short"] or match["word"] or "").lower()
        scale = _SCALES.get(unit, 1.0)
        raw = match.group(0).strip()
        numbers.append(Number(value * scale, bool(unit), raw, match.start(), match.end()))
    for match in _NUMBER_WORD.finditer(text):
        scale = _SCALES.get((match[2] or "").lower(), 1.0)
        value = _NUMBER_WORDS[match[1].lower()] * scale
        numbers.append(Number(value, bool(match[2]), match.group(0), match.start(), match.end()))
    return sorted(numbers, key=lambda n: n.start)


def missing_numbers(claim: str, evidence: str) -> list[str]:
    """Figures in the claim that appear nowhere in the evidence."""
    found = extract_numbers(evidence)
    return [n.raw for n in extract_numbers(claim) if not any(n.matches(o) for o in found)]


# --- Tokens (retrieval) -------------------------------------------------------

_CJK = "\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
_TOKEN = re.compile(rf"[{_CJK}]|\d+(?:\.\d+)?|[^\W\d_{_CJK}]+")
_STOPWORDS = frozenset(
    [
        "the",
        "a",
        "an",
        "of",
        "to",
        "in",
        "on",
        "for",
        "and",
        "or",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "by",
        "with",
        "at",
        "as",
        "that",
        "this",
        "these",
        "those",
        "it",
        "its",
        "from",
        "has",
        "have",
        "had",
        "will",
        "would",
        "can",
        "could",
        "their",
        "they",
        "them",
        "he",
        "she",
        "his",
        "her",
        "we",
        "our",
        "you",
        "your",
        "but",
        "not",
        "than",
        "then",
        "also",
        "into",
        "about",
        "over",
        "such",
        "which",
        "who",
        "what",
        "when",
        "where",
        "while",
        "there",
        "here",
        "more",
        "most",
        "some",
        "any",
        "all",
        "each",
        "per",
        "via",
    ]
)


def _stem(word: str) -> str:
    for suffix in ("ing", "ed", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3 and not word.endswith("ss"):
            stem = word[: -len(suffix)]
            if len(stem) > 3 and stem[-1] == stem[-2] and stem[-1] not in "aeiouls":
                stem = stem[:-1]  # shipped -> ship
            return stem
    return word


def tokenize(text: str) -> list[str]:
    folded = "".join(
        c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)
    ).casefold()
    folded = re.sub(r"(?<=\d),(?=\d{3})", "", folded)
    return [_stem(t) for t in _TOKEN.findall(folded) if t not in _STOPWORDS]
