# groundlint: AI hallucination checker and citation verifier

**The linter for AI-written text. Catch invented facts, altered quotes and dead links before you publish them. Free and private with a local model.**

groundlint is a free, open-source command-line tool for LLM hallucination detection and citation verification. It fact-checks AI-generated text, whether it comes from ChatGPT, Claude, Gemini or a local model, against your own documents (PDF, Word, Markdown and more) and the web pages the text cites.

[![PyPI](https://img.shields.io/pypi/v/groundlint.svg)](https://pypi.org/project/groundlint/)
[![Python](https://img.shields.io/pypi/pyversions/groundlint.svg)](https://pypi.org/project/groundlint/)
[![CI](https://github.com/Krishna-asi/groundlint/actions/workflows/ci.yml/badge.svg)](https://github.com/Krishna-asi/groundlint/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](https://github.com/Krishna-asi/groundlint/blob/main/LICENSE)

[groundlint project page](https://krishna-asi.github.io/groundlint/)

![groundlint checking an AI-written report for hallucinations: it confirms four claims and catches a changed figure, an altered quote, an invented quote and a dead link](https://raw.githubusercontent.com/Krishna-asi/groundlint/main/docs/demo.svg)

That is a real run of the bundled demo, judged by `qwen3.5:4b` in [Ollama](https://ollama.com) on a laptop.

## Try it

```bash
pip install groundlint
groundlint demo
```

Or without installing anything, with [uv](https://docs.astral.sh/uv/): `uvx groundlint demo`. The demo works without a model; a model lets groundlint judge more claims.

Then check your own text against your own documents:

```bash
groundlint answer.md --source sources/ --html --open
```

## Why check AI-generated text?

AI tools produce quotes, figures, citations and links that look real and are not. Asking another chatbot to check them only moves the problem. groundlint works the other way round:

- **It requests every link** and reports the dead and made-up ones.
- **It compares quotes and figures with your documents word for word,** with no model involved.
- **It asks a model only about what is left,** and every piece of evidence is copied from your sources, never written by the model.

| It catches | For example |
|---|---|
| A dead or invented link | a "market study" URL that returns 404, or a `[7]` with no reference |
| An altered quote | "We **will** not raise prices" where the source says "We **do** not **plan to** raise prices" |
| An invented quote | words that appear nowhere in your sources |
| A changed figure | 420 employees where the source says 310 |
| A claim the sources contradict or never mention | judged by a local or hosted model |

Use it to:

- **Fact-check a ChatGPT, Claude or Gemini answer** before it goes into an essay, report or article.
- **Verify quotes and citations** against the PDFs and documents they are supposed to come from.
- **Check RAG and AI agent output**, claim by claim, against the documents the model was given.
- **Find broken links in Markdown documentation**, on your machine or in CI: `groundlint docs/ --no-llm --fail-on broken_link`.

`--html` writes a single standalone page that highlights every checked sentence with its evidence. It makes no network requests, so you can attach it to a ticket or an assignment.

![HTML report: a score, filter buttons by verdict, highlighted sentences and an evidence panel](https://raw.githubusercontent.com/Krishna-asi/groundlint/main/docs/report.png)

## Use it in your workflow

### GitHub Action

```yaml
- uses: actions/checkout@v7
- uses: Krishna-asi/groundlint@v0.3.2
  with:
    files: docs/             # files or folders, without spaces in their names
    sources: specs/          # optional
```

The report appears in the job summary and the step fails when something is wrong. By default no model is used. To use one, set `args` and the key, for example `args: --provider openai` with `OPENAI_API_KEY` in `env`.

### SARIF output

Generate a SARIF 2.1.0 report to display findings on the relevant lines in GitHub code scanning:

```bash
groundlint report.md --sarif result.sarif
```

Run groundlint from the repository root so GitHub can resolve the report's relative file paths. Use `--sarif` without a path to write the results to stdout. Multiple input files are combined into one SARIF run.

To upload findings from a GitHub Actions job, grant the job `contents: read` and `security-events: write` permissions and use a groundlint version with SARIF support:

```yaml
- uses: actions/checkout@v7
- uses: Krishna-asi/groundlint@main
  with:
    files: docs/
    sources: specs/
    args: --no-llm --sarif result.sarif
- uses: github/codeql-action/upload-sarif@v4
  if: ${{ !cancelled() && hashFiles('result.sarif') != '' }}
  with:
    sarif_file: result.sarif
```

The upload runs even if groundlint found problems, provided the report was written.

### pre-commit

```yaml
repos:
  - repo: https://github.com/Krishna-asi/groundlint
    rev: v0.3.2
    hooks:
      - id: groundlint
        # args: [--source, specs/]
```

### A badge for your project

```markdown
[![checked with groundlint](https://img.shields.io/badge/checked%20with-groundlint-brightgreen)](https://github.com/Krishna-asi/groundlint)
```

## Check your own text

1. **Install it once:** `pip install groundlint`, `pipx install groundlint` or `uv tool install groundlint` (Python 3.10 or newer).
2. **Save the text to check** as a `.md`, `.txt`, Word `.docx` or OpenDocument `.odt` file. Keep its links, quotes and citation numbers.
3. **Collect the documents it should be based on** in a folder, for example `sources/` (`.pdf`, `.docx`, `.odt`, `.html`, `.md` or `.txt`). Skip this if the text only cites web pages.
4. **Run the check:**

   ```bash
   groundlint answer.md --source sources --html --open
   ```

5. **Act on the verdicts.** Fix or remove what is contradicted, unsupported or behind a broken link, check unverifiable claims yourself, and run it again.

Other ways to run it:

```bash
groundlint answer.md                                   # only against the pages it cites
groundlint essay.docx -s sources                       # a Word document
groundlint essay.odt -s sources                        # an OpenDocument text file
groundlint docs/ -s specs                              # every document in a folder
groundlint answer.md -s sources --no-llm               # quick: links, quotes and exact matches
groundlint answer.md -s sources --markdown check.md    # to paste into a ticket or pull request
groundlint answer.md -s sources --json results.json    # for scripts
groundlint answer.md -s sources --strict               # also fail on unverifiable claims
```

To leave an opinion, example or intentionally wrong paragraph unchecked, put `<!-- groundlint-ignore -->` on a line before it (works before a paragraph, not before a quote, list or table). It still appears unmarked in the HTML report.

## Choose a model: a local LLM with Ollama, or your own API

### Free and local with Ollama

Install [Ollama](https://ollama.com), then:

```bash
ollama pull qwen3.5:4b                                 # about 3.3 GB
groundlint report.md --source notes.pdf
```

Ollama is found automatically. So are LM Studio (start its local server, port 1234) and vLLM (port 8000). `OLLAMA_HOST` is honoured.

As a guide to speed: on a laptop with a 4 GB GPU (GTX 1650), `qwen3.5:4b` took 10 to 20 seconds for each claim that needed the model. Claims settled by link checks and string matching cost nothing.

### Link your own API

```bash
groundlint config
```

This asks which provider to use, takes the key at a hidden prompt, lists the models and sends a test request. You can use environment variables or a `.env` file (see [`.env.example`](https://github.com/Krishna-asi/groundlint/blob/main/.env.example)) instead.

| Provider | `--provider` | Key | Default model |
|---|---|---|---|
| OpenAI | `openai` | `OPENAI_API_KEY` | `gpt-6-luna` |
| Anthropic (Claude), needs `groundlint[claude]` | `anthropic` | `ANTHROPIC_API_KEY` or `ant auth login` | `claude-opus-5-6` |
| Google Gemini | `gemini` | `GEMINI_API_KEY` | `gemini-3.8-flash` |
| OpenRouter | `openrouter` | `OPENROUTER_API_KEY` | `openai/gpt-6-luna` |
| Any OpenAI-compatible URL | `custom` | `GROUNDLINT_API_KEY`, if needed | the first one the server lists |
| Ollama, LM Studio, vLLM | `ollama`, `lmstudio`, `vllm` | none | a suitable installed model |

```bash
groundlint report.md -s notes.pdf --provider openai
groundlint report.md -s notes.pdf --base-url http://gpu-box:8000/v1 --model my-model
```

Claude support is an optional extra, which keeps the default install small and quick:

```bash
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
uvx "groundlint[claude]" report.md -s notes.pdf --provider anthropic
pipx install "groundlint[claude]"                      # or install it once
```

`--model claude-haiku-5-5` costs far less than the default. For models that support it, groundlint turns on Anthropic's server-side refusal fallbacks, so a declined request can be answered by another Claude model.

Cloud providers are used only when you select one. A key that happens to be in your environment is never enough.

**Which setting wins:** command-line flag, then environment variable (`GROUNDLINT_PROVIDER`, `GROUNDLINT_MODEL`, `GROUNDLINT_BASE_URL`, `GROUNDLINT_API_KEY`), then `./.env`, then the file written by `groundlint config` (`~/.config/groundlint/config.toml`; override with `GROUNDLINT_CONFIG`).

## How the hallucination detection works

1. **Extract** claims, direct quotes and citations: Markdown links, footnotes, numbered `[1]` and author-year references, DOI, arXiv, bare URLs, tables and block quotes.
2. **Check every link.** A 404, an unknown domain or a "page not found" page is broken. A login wall, bot check or rate limit is *blocked*, not broken.
3. **Match text without a model:** word-for-word support, altered quotes, invented quotes and a single changed figure.
4. **Ask the model** about the rest, showing it only the most relevant passages. The evidence in the report is always copied from the source, never written by the model.

| Verdict | Meaning |
|---|---|
| `VERIFIED` | A source supports the claim. |
| `CONTRADICTED` | A source says something incompatible, or a quote was altered. |
| `UNSUPPORTED / HALLUCINATED` | The sources do not contain it. Includes invented quotes. |
| `BROKEN_LINK` | The cited link is dead, or a citation marker points nowhere. |
| `UNVERIFIABLE` | It could not be checked: no source, an unreadable page, or no model. Never counted as a hallucination. |

The score is the share of verified claims among those that could be checked.

## Commands and flags

| Command | What it does |
|---|---|
| `groundlint FILE...` | Same as `groundlint check FILE...`. A folder means every `.md`, `.txt`, `.docx` and `.odt` file in it; `-` reads standard input. |
| `groundlint config` | Link a model, step by step. Also `config show`, `config set KEY [VALUE]`, `config path`, `config reset`. |
| `groundlint doctor` | Show which local servers and API keys are available (never their values). |
| `groundlint demo [DIR]` | Copy the sample into `DIR` (default `groundlint-demo`) and check it. |

Every command has `--help`. Flags of `check`:

| Flag | Default | Purpose |
|---|---|---|
| `-s`, `--source PATH` | | File or folder to check against. Repeatable. |
| `--html [PATH]` | `FILE.groundlint.html` | Write the standalone HTML report. With several files, give no PATH. |
| `--json [PATH]` | stdout | Write JSON results. With several files, they are listed under `files`. |
| `--markdown [PATH]` | stdout | Write a Markdown report. |
| `--sarif [PATH]` | stdout | Write SARIF 2.1.0 results for GitHub code scanning. Multiple files share one run. |
| `--open` | off | Open the HTML report in a browser. |
| `--provider NAME` | `auto` | `ollama`, `lmstudio`, `vllm`, `openai`, `anthropic`, `gemini`, `openrouter`, `custom`. |
| `--model NAME` | per provider | Model to use. |
| `--base-url URL` | per provider | Server URL for local or custom providers. |
| `--no-llm` | off | Only check links, quotes and exact matches. |
| `--no-web`, `--offline` | off | Request no URL. |
| `--no-atomize` | off | Do not split compound sentences into separate claims. |
| `--allow-private-urls` | off | Also request addresses on your own network. |
| `--fail-on LIST` | `contradicted,unsupported,broken_link` | Verdicts that exit with code 1, or `none`. |
| `--strict` | off | Also fail on unverifiable claims. |
| `--timeout SECONDS` | 15 | Per web request. |
| `--llm-timeout SECONDS` | 300 local, 120 cloud | Per model request. |
| `--concurrency N` | 1 local, 4 cloud | Parallel model requests. |
| `--top-k N` | 4 | Source passages shown to the model per claim. |
| `-v`, `--verbose` | off | Show all evidence and all links. |
| `-q`, `--quiet` | off | Only print the summary. |

Put `FILE` first, or use `--html=PATH`, so an output flag does not take your file name as its path.

### Exit codes

| Code | Meaning |
|---|---|
| 0 | Nothing listed in `--fail-on` was found. |
| 1 | Problems were found, in any of the files. |
| 2 | It could not run or could not finish: bad usage or settings, an unreadable file, or a claim needed a model and none could be used. |

## Privacy and safety

- No telemetry. With a local model, your documents never leave your machine.
- With a cloud provider, each claim, a little surrounding context and the selected passages are sent to that provider.
- URLs cited in the text are requested, so their servers see the request. Use `--no-web` to prevent that.
- Addresses on your own network are not requested unless you pass `--allow-private-urls`.
- Keys are never printed in full or put into reports. `config` saves them in your user folder (owner-only on macOS and Linux).
- A project's `.env` cannot borrow your keys: if it points requests at another server, only a key from that same file is sent there.

## Limits

- It can be wrong. Read the evidence before relying on a verdict, especially with small models.
- A source or web page can contain text written to sway the model. The judge is told to ignore it, which held in our tests with `qwen3.5:4b`, but that is no guarantee. Be wary of verdicts that rest on a page you don't trust.
- Scanned PDFs without a text layer are not read (no OCR).
- Pages behind a login, or drawn entirely by JavaScript, cannot be read.
- For Word and OpenDocument files, line numbers count lines of the extracted text, not lines on the page.
- OpenDocument extraction reads paragraphs, headings, lists, tables, web links, notes, displayed field text and generated bibliography entries. It does not expand repeated layout cells, interpret embedded objects or evaluate field instructions.
- Built and tested on English text.

## FAQ

### How can I check whether AI made up a quote or a citation?

Put the text in a file and the documents it should come from in a folder, then run `groundlint answer.md -s sources`. Quotes that are not in the documents are reported, a misquote is shown with what the source really says, and every cited link is requested.

### Does it detect fake citations?

It catches made-up links, DOIs and arXiv IDs, and reference numbers that point to nothing. It does not look up a paper's title or authors in a database such as Crossref.

### Is it an AI text detector?

No. It does not guess whether a person or a model wrote the text. It checks whether what the text says is supported by your sources and links.

### Does it work offline?

Yes. With a local model and `--no-web`, nothing leaves your machine. Web links are then not checked.

## Contributing

Ideas and bug reports are welcome, and some [good first issues](https://github.com/Krishna-asi/groundlint/contribute) are a place to start. See [CONTRIBUTING.md](https://github.com/Krishna-asi/groundlint/blob/main/CONTRIBUTING.md) and the [Code of Conduct](https://github.com/Krishna-asi/groundlint/blob/main/CODE_OF_CONDUCT.md). Report security problems as described in [SECURITY.md](https://github.com/Krishna-asi/groundlint/blob/main/SECURITY.md).

If groundlint saved you from a made-up citation, a star helps others find it.

## License

[MIT](https://github.com/Krishna-asi/groundlint/blob/main/LICENSE)
