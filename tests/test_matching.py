import pytest

from groundlint.matching import ALTERED, EXACT, MISSING, Corpus
from groundlint.models import Page, SourceDoc

PAGE_1 = "The company ended the year with 1,310 full-time employees. Revenue rose 31 per cent."
PAGE_2 = (
    'Maya Chen wrote: "We do not plan to raise prices for existing customers in 2026." '
    "Demand stayed strong. The pump is unable to run dry."
)


@pytest.fixture(scope="module")
def corpus() -> Corpus:
    return Corpus([SourceDoc("r.pdf", "pdf", [Page(PAGE_1, 1), Page(PAGE_2, 2)])])


@pytest.mark.parametrize(
    "quote",
    [
        "We do not plan to raise prices for existing customers in 2026.",
        "we do NOT plan to raise prices",
        "We do not plan to raise prices … in 2026",
        "[W]e do not plan to raise prices for [our] existing customers",
        "Revenue rose 31%",
    ],
)
def test_exact_quotes(corpus: Corpus, quote: str) -> None:
    assert corpus.find_quote(quote).status == EXACT


def test_altered_quote_returns_the_real_wording_and_page(corpus: Corpus) -> None:
    match = corpus.find_quote("We will not raise prices for existing customers in 2026.")
    assert match.status == ALTERED and match.evidence
    assert match.evidence.page == 2
    assert match.evidence.snippet.startswith('Maya Chen wrote: "We do not plan')
    assert "Demand" not in match.evidence.snippet


def test_invented_quote_is_missing(corpus: Corpus) -> None:
    quote = "our robots will outnumber human pickers in every warehouse"
    assert corpus.find_quote(quote).status == MISSING


def test_a_number_inside_a_bigger_number_is_not_a_match(corpus: Corpus) -> None:
    assert corpus.find_quote("310 full-time employees").status != EXACT


def test_a_figure_without_its_decimal_comma_is_not_a_match() -> None:
    source = "Le bassin contient exactement 2,5 litres d’eau."
    corpus = Corpus([SourceDoc("s", "text", [Page(source)])])
    assert corpus.find_sentence(source) is not None
    claim = source.replace("2,5", "25")
    assert corpus.find_sentence(claim) is None
    assert corpus.find_number_conflict(claim) is None  # left unverified, not contradicted
    assert corpus.find_quote("exactement 25 litres d’eau").status == ALTERED


def test_one_changed_figure_is_a_conflict(corpus: Corpus) -> None:
    claim = "The company ended the year with 420 full-time employees."
    conflict = corpus.find_number_conflict(claim)
    assert conflict and "1,310" in conflict.snippet and conflict.page == 1
    same = "The company ended the year with 1,310 full-time employees."
    assert corpus.find_number_conflict(same) is None
    assert corpus.find_sentence(same) is not None
    assert corpus.find_sentence("The company ended the year well.") is None


def conflict(claim: str, source: str):
    return Corpus([SourceDoc("s", "text", [Page(source)])]).find_number_conflict(claim)


@pytest.mark.parametrize(
    ("claim", "source"),
    [
        ("The company was founded in 2019 in Oslo.", "The company was founded in 2015 in Oslo."),
        ("Sales in Europe rose 7% during last year.", "Sales in Europe rose 5% during last year."),
        (
            "The product was released in March 2024 worldwide.",
            "The product was released in March 2025 worldwide.",
        ),
        (
            "About 40 people attended the launch event.",
            "About 90 people attended the launch event.",
        ),
    ],
)
def test_changed_amounts_and_dates_are_conflicts(claim: str, source: str) -> None:
    assert conflict(claim, source)


@pytest.mark.parametrize(
    ("claim", "source"),
    [
        ("The 2023 budget was set at $12 million.", "The 2025 budget was set at $12 million."),
        ("Version 3.0 was released in early March.", "Version 2.0 was released in early March."),
        (
            "Engineers say the Nimbus 4 ships with arms.",
            "Engineers say the Nimbus 3 ships with arms.",
        ),
        (
            "The budget for 2023 was $12 million in total.",
            "The budget for 2024 was $10 million in total. "
            "The budget for 2025 was $12 million in total.",
        ),
    ],
)
def test_labels_and_series_are_left_to_the_model(claim: str, source: str) -> None:
    assert conflict(claim, source) is None


def test_a_quote_across_sections_is_shown_without_their_headings() -> None:
    source = "## Staff\nThe firm hired ten people.\n## Products\nIt now sells rye bread."
    corpus = Corpus([SourceDoc("a.md", "text", [Page(source)])])
    match = corpus.find_quote("The firm hired ten people ... It now sells rye bread.")
    assert match.evidence.snippet == "The firm hired ten people. It now sells rye bread."
    assert corpus.find_quote("## Products").evidence.snippet == "## Products"
