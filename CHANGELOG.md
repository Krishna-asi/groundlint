# Changelog

## Unreleased

- `--ignore-url PATTERN` skips matching links (reported as skipped, never as broken). Repeatable.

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
