from groundlint.extract import parse_document


def claims(text: str) -> list:
    return parse_document(text).claims


def test_every_citation_style_resolves_to_urls() -> None:
    document = parse_document(
        "Inline [fact](https://a.example/1) is here today.\n"
        "Numbered evidence exists for this claim [1].\n"
        "Footnoted evidence exists for this claim.[^n]\n"
        "A bare link supports this claim https://a.example/bare.\n"
        "The paper has DOI: 10.1000/xyz123 as its identifier.\n"
        "Attention was introduced years ago (arXiv:1706.03762).\n"
        "Python is widely used today (Van Rossum et al., 2019).\n\n"
        "[^n]: See https://a.example/note\n\n"
        "## References\n\n"
        "1. First source. https://a.example/ref1\n"
        "2. Van Rossum, G. (2019). History. https://a.example/rossum\n"
    )
    assert [c.urls for c in document.claims] == [
        ["https://a.example/1"],
        ["https://a.example/ref1"],
        ["https://a.example/note"],
        ["https://a.example/bare"],
        ["https://doi.org/10.1000/xyz123"],
        ["https://arxiv.org/abs/1706.03762"],
        ["https://a.example/rossum"],
    ]
    assert document.claims[0].text == "Inline fact is here today."
    assert document.claims[3].text == "A bare link supports this claim."


def test_reference_entries_are_not_claims_and_dangling_markers_are_kept() -> None:
    result = claims("The figure rose last year [7].\n\nSources:\n1. https://a.example/x\n")
    assert len(result) == 1
    assert result[0].dangling == ["[7]"] and result[0].urls == []


def test_source_line_backs_the_paragraph_above() -> None:
    result = claims("Sales rose in May. Costs fell in June.\nSource: https://a.example/s\n")
    assert [c.urls for c in result] == [["https://a.example/s"]] * 2


def test_quotes_blockquotes_and_tables() -> None:
    result = claims(
        'The report says "growth will continue next year" in its outlook.\n\n'
        "> We ship to one hundred sites.\n> — Maya Chen\n\n"
        "| Metric | Value |\n|---|---|\n| Staff | 310 |\n"
    )
    assert result[0].quotes == ["growth will continue next year"]
    assert result[1].text == "Quote attributed to Maya Chen: “We ship to one hundred sites.”"
    assert result[1].quotes == ["We ship to one hundred sites."]
    assert result[2].text == "Metric: Staff; Value: 310"


def test_titles_in_quotes_are_not_treated_as_quotations() -> None:
    assert claims('He wrote "The Art of Computer Programming" in 1968.')[0].quotes == []


def test_chatter_is_skipped_and_lead_ins_give_context() -> None:
    document = parse_document(
        "Here is the summary you asked for.\n\n"
        "Would you like more detail?\n\n"
        "The annual report highlights:\n\n- Revenue grew 31 percent.\n- Staff reached 310.\n"
    )
    assert [c.text for c in document.claims] == ["Revenue grew 31 percent.", "Staff reached 310."]
    assert "annual report highlights" in document.claims[0].context
    assert document.skipped == 3


def test_code_blocks_front_matter_and_images_are_ignored() -> None:
    text = "---\ntitle: x\n---\n```\nx = 1 https://a.example/code\n```\n![chart](https://a.example/i.png)\n"
    document = parse_document(text)
    assert document.claims == [] and document.url_lines == {}


def test_ignore_comment_skips_only_the_following_paragraph() -> None:
    text = (
        "<!-- groundlint-ignore -->\n"
        "This ignored sentence claims revenue rose 999 percent https://a.example/ignored.\n\n"
        "This claim after it is still checked.\n\n"
        "<!-- groundlint-ignore -->\n\n"
        "This paragraph after a blank line is also ignored.\n\n"
        "This final claim is still checked.\n"
    )
    document = parse_document(text)
    assert [c.text for c in document.claims] == [
        "This claim after it is still checked.",
        "This final claim is still checked.",
    ]
    assert document.url_lines == {}
    assert document.skipped == 0


def test_ignored_paragraph_stays_in_html_report_and_resets_lead_in() -> None:
    from groundlint.models import Report
    from groundlint.report.html_report import render

    text = (
        "The 2024 report (https://a.example/report) lists:\n\n"
        "- Revenue rose 12 percent.\n\n"
        "<!-- groundlint-ignore -->\n"
        "My own guesses for next year:\n\n"
        "- Revenue will double next year.\n"
    )
    document = parse_document(text)
    assert [c.text for c in document.claims] == [
        "Revenue rose 12 percent.",
        "Revenue will double next year.",
    ]
    assert document.claims[0].urls == ["https://a.example/report"]
    assert document.claims[1].urls == []
    assert document.claims[1].context == ""

    report = Report(
        input_name="note.md",
        generated_at="2026-12-25T00:00:00Z",
        blocks=document.blocks,
        results=[],
        links=[],
        link_lines=document.url_lines,
        sources=[],
        judge=None,
    )
    html = render(report)
    assert "My own guesses for next year:" in html
    assert "<p></p>" not in html
