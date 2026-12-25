from groundlint.textutil import (
    clean_text,
    missing_numbers,
    split_sentences,
    squash,
    tokenize,
    trim_url,
)


def split(text: str) -> list[str]:
    return [text[a:b] for a, b in split_sentences(text)]


def test_sentences_survive_decimals_abbreviations_links_and_quotes() -> None:
    text = (
        "Dr. Li measured 3.5 kg, e.g. in the U.S. Army trial. "
        'She said "Stop. Wait." and left. See [the v2.0 notes](https://x.io/a.b). Done [1].'
    )
    assert split(text) == [
        "Dr. Li measured 3.5 kg, e.g. in the U.S. Army trial.",
        'She said "Stop. Wait." and left.',
        "See [the v2.0 notes](https://x.io/a.b).",
        "Done [1].",
    ]


def test_trailing_citation_stays_with_its_sentence() -> None:
    assert split("It is true. [2] Next one.") == ["It is true. [2]", "Next one."]


def test_squash_ignores_layout_but_keeps_figures_apart() -> None:
    assert squash("The ﬁrm’s “Café”") == squash("the firm's cafe")
    assert squash("31 per cent") == squash("31%")
    assert squash("1.5") != squash("15")
    assert squash("-5 degrees") != squash("5 degrees")


def test_squash_keeps_a_decimal_comma() -> None:
    assert squash("2,5 litres") != squash("25 litres")
    assert squash("2,50 €") != squash("250 €")
    assert squash("1.234,5 km") != squash("1.2345 km")
    # Commas that group thousands, or only separate, still mean nothing.
    assert squash("1,200.50 seats") == squash("1200.50 seats")
    assert squash("12,345,678") == squash("12345678")
    assert squash("₹1,00,000") == squash("₹100000")
    assert squash("May 5,2019") == squash("May 5, 2019")


def test_numbers_match_across_notations() -> None:
    evidence = "Revenue was $48,213,000 across twelve regions."
    assert missing_numbers("Revenue reached $48.2 million in 12 regions.", evidence) == []
    assert missing_numbers("Revenue reached $52 million.", evidence) == ["52 million"]


def test_urls_and_control_characters_are_cleaned() -> None:
    assert trim_url("https://en.wikipedia.org/wiki/A_(b).") == "https://en.wikipedia.org/wiki/A_(b)"
    assert trim_url("https://example.com/x),") == "https://example.com/x"
    assert clean_text("a\x1b[31m‮b\r\n") == "a[31mb\n"


def test_tokens_drop_stopwords_and_stem() -> None:
    assert tokenize("The robots shipped 1,200 units") == ["robot", "ship", "1200", "unit"]
