# Changelog

## Unreleased

- `--ignore-url PATTERN` skips matching links, reported as skipped rather than broken. Repeatable, matched as a glob against the full URL.

## 0.3.2

- The package summary, keywords and README now describe groundlint as an AI hallucination checker and citation verifier, and the README has a list of uses and an FAQ. The program works as it did in 0.3.1.

## 0.3.1

- Fixed: a sentence or quote saying `25` was reported as verified when the source said `2,5`. A comma followed by one or two digits is now read as a decimal comma. `1,200` still equals `1200`, and `2,500` is still read as 2500. Reported by @gavloz-dev ([#5](https://github.com/Krishna-asi/groundlint/issues/5)).

## 0.3.0

- OpenDocument text (`.odt`) files can be checked and used as sources.
- `<!-- groundlint-ignore -->` before a paragraph leaves that paragraph unchecked (it stays visible unmarked in the HTML report). Works before a paragraph, not before a quote, list or table.

## 0.2.0

- Check many files at once: `groundlint a.md b.md` or `groundlint docs/`.
- Word documents (`.docx`) can be checked and used as sources. `.html` files can be sources.
- A GitHub Action (`uses: Krishna-asi/groundlint@v0.2.0`) and a pre-commit hook.
- An output flag can no longer overwrite a document that is not a groundlint report.
- Fixed: footnote numbers in a Markdown source could make an exact quote look altered.

With several files, `--json` puts each file's results under `files`. For one file it is unchanged.

## 0.1.0

First release.

- Extracts claims, quotes and citations from Markdown and text.
- Checks links, altered and invented quotes, and changed figures without a model.
- Judges the remaining claims with Ollama, LM Studio, vLLM, OpenAI, Claude, Gemini, OpenRouter or any OpenAI-compatible server.
- Reports to the terminal, standalone HTML, JSON and Markdown.
- `config`, `doctor` and `demo` commands.
- Claude support as the optional `groundlint[claude]` extra.
