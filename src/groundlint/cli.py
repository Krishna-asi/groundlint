"""The ``groundlint`` command."""

from __future__ import annotations

import json
import os
import platform
import sys
import webbrowser
from collections.abc import Callable
from dataclasses import replace
from importlib import resources
from importlib.util import find_spec
from pathlib import Path
from types import TracebackType
from urllib.parse import quote

import click
from rich.console import Console
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TaskID,
    TextColumn,
    TimeElapsedColumn,
)
from rich.text import Text

from . import __version__, wizard
from .config import (
    KEYS,
    ConfigError,
    Settings,
    config_path,
    mask,
    normalise_provider,
    read_user_config,
    resolve_settings,
    write_user_config,
)
from .llm import PROVIDERS, LLMError, Provider, create_provider, detect_local, ollama_url
from .models import Report, Verdict
from .pipeline import DEFAULT_FAIL_ON, verify
from .report import html_report, json_report, markdown_report, sarif_report, terminal
from .sources import (
    IS_A_REPORT,
    MAX_BYTES,
    REPORT_MARKER,
    SUFFIXES,
    SourceError,
    decode_text,
    load_sources,
    read_text,
    walk,
)
from .web import Fetcher

_AUTO = "\0auto"
_MAX_INPUT_BYTES = 5_000_000
INPUT_SUFFIXES = frozenset({".md", ".markdown", ".txt", ".docx", ".odt"})
_NO_JUDGE_TIP = (
    "To judge every claim, run a local model (with Ollama: ollama pull qwen3.5:4b) "
    "or link an API with `groundlint config`."
)


class _DefaultToCheck(click.Group):
    """``groundlint report.md`` means ``groundlint check report.md``."""

    def parse_args(self, ctx: click.Context, args: list[str]) -> list[str]:
        if args and args[0] not in self.commands and args[0] not in ("-h", "--help", "--version"):
            args = ["check", *args]
        return super().parse_args(ctx, args)


def _report_options(command: Callable[..., None]) -> Callable[..., None]:
    """The output flags shared by ``check`` and ``demo``."""
    options = (
        click.option(
            "--html",
            "html_path",
            is_flag=False,
            flag_value=_AUTO,
            metavar="[PATH]",
            help="Write an HTML report (default name: FILE.groundlint.html).",
        ),
        click.option(
            "--json",
            "json_path",
            is_flag=False,
            flag_value="-",
            metavar="[PATH]",
            help="Write JSON results to PATH, or to stdout.",
        ),
        click.option(
            "--sarif",
            "sarif_path",
            is_flag=False,
            flag_value="-",
            metavar="[PATH]",
            help="Write SARIF results to PATH, or to stdout.",
        ),
        click.option(
            "--markdown",
            "markdown_path",
            is_flag=False,
            flag_value="-",
            metavar="[PATH]",
            help="Write a Markdown report to PATH, or to stdout.",
        ),
        click.option("--open", "open_report", is_flag=True, help="Open the HTML report."),
        click.option("-v", "--verbose", is_flag=True, help="Show all evidence and all links."),
        click.option("-q", "--quiet", is_flag=True, help="Only print the summary."),
    )
    for option in reversed(options):
        command = option(command)
    return command


@click.group(cls=_DefaultToCheck, context_settings={"help_option_names": ["-h", "--help"]})
@click.version_option(__version__, prog_name="groundlint")
def cli() -> None:
    """Check AI-written text for invented facts, misquotes and dead links.

    \b
    groundlint report.md --source notes.pdf --html
    groundlint docs/ -s specs/   check every document in a folder
    groundlint demo          try it on a sample with planted mistakes
    groundlint config        link Ollama, OpenAI, Claude, Gemini, ...
    """


@cli.command()
@click.argument("files", nargs=-1, metavar="[FILE]...")
@click.option(
    "-s",
    "--source",
    "sources",
    multiple=True,
    metavar="PATH",
    help=(
        "PDF, Word, OpenDocument, HTML, Markdown or text file, or a folder, "
        "to check against. Repeatable."
    ),
)
@_report_options
@click.option("--provider", metavar="NAME", help=f"auto, {', '.join(PROVIDERS)}.")
@click.option("--model", metavar="NAME", help="Model name at that provider.")
@click.option("--base-url", metavar="URL", help="Server URL, for local or custom providers.")
@click.option("--no-llm", is_flag=True, help="Only check links, quotes and exact matches.")
@click.option("--no-web", "--offline", "no_web", is_flag=True, help="Do not request any URL.")
@click.option("--no-atomize", is_flag=True, help="Do not split compound sentences into claims.")
@click.option("--allow-private-urls", is_flag=True, help="Also request local-network addresses.")
@click.option(
    "--fail-on",
    metavar="LIST",
    help="Verdicts that exit with code 1. Default: contradicted,unsupported,broken_link.",
)
@click.option("--strict", is_flag=True, help="Also fail on unverifiable claims.")
@click.option("--timeout", type=click.FloatRange(min=1), default=15.0, show_default=True,
              help="Seconds allowed per web request.")  # fmt: skip
@click.option(
    "--llm-timeout",
    type=click.FloatRange(min=1),
    help="Seconds allowed per model request.  [default: 300 local, 120 cloud]",
)
@click.option("--concurrency", type=click.IntRange(1, 32),
              help="Parallel model requests.  [default: 1 local, 4 cloud]")  # fmt: skip
@click.option("--top-k", type=click.IntRange(1, 20), default=4, show_default=True,
              help="Source passages shown to the model per claim.")  # fmt: skip
@click.pass_context
def check(
    ctx: click.Context,
    files: tuple[str, ...],
    sources: tuple[str, ...],
    html_path: str | None,
    json_path: str | None,
    markdown_path: str | None,
    sarif_path: str | None,
    open_report: bool,
    provider: str | None,
    model: str | None,
    base_url: str | None,
    no_llm: bool,
    no_web: bool,
    no_atomize: bool,
    allow_private_urls: bool,
    fail_on: str | None,
    strict: bool,
    timeout: float,
    llm_timeout: float | None,
    concurrency: int | None,
    top_k: int,
    verbose: bool,
    quiet: bool,
) -> None:
    """Verify the claims, quotes and links in each FILE.

    FILE is a .md, .txt, .docx or .odt file, a folder of them, or "-" for standard input.

    Exit code: 0 all clear, 1 problems found, 2 could not run or could not finish.
    """
    if not files:
        _explain_missing_file(html_path, json_path, markdown_path, sarif_path)
    if json_path == "-" and markdown_path == "-":
        raise click.UsageError("only one of --json and --markdown can go to stdout")
    if sarif_path == "-" and "-" in (json_path, markdown_path):
        raise click.UsageError("only one of --json, --markdown and --sarif can go to stdout")
    failing = _verdicts(fail_on, strict)
    settings = resolve_settings({"provider": provider, "model": model, "base_url": base_url})

    entries = _find_inputs(files, sources)
    many = len(entries) > 1 or any(Path(f).is_dir() for f in files)
    if many and html_path and html_path != _AUTO:
        raise click.UsageError(
            "with several files use --html without a path: "
            "each gets FILE.groundlint.html next to it"
        )

    status = Console(stderr=True, highlight=False)
    inputs: list[tuple[str, str, Path | None]] = []
    unreadable = 0
    for entry in entries:
        try:
            text, name, path = _read_input(entry)
        except click.UsageError:
            raise
        except click.ClickException as exc:
            if not many:
                raise
            status.print(Text(f"error: {exc.message}", style="red"), soft_wrap=True)
            unreadable += 1
        else:
            inputs.append((text, path.as_posix() if many and path else name, path))

    input_paths = [path for _, _, path in inputs if path]
    documents, summaries = load_sources(sources, exclude=input_paths)
    if sources and not documents:
        problems = "; ".join(f"{s.name}: {s.error}" for s in summaries if s.error)
        raise click.ClickException(f"no usable source. {problems}")

    html_paths = _html_paths(html_path, [path for _, _, path in inputs])
    outputs = [p for p in (*html_paths, json_path, markdown_path, sarif_path) if p and p != "-"]
    # An earlier groundlint report among the sources may be replaced; nothing else may.
    loaded = [s.name for s in summaries if s.error != IS_A_REPORT]
    _protect_inputs(outputs, [*input_paths, *map(Path, [*sources, *loaded])])

    human = Console(stderr="-" in (json_path, markdown_path, sarif_path), highlight=False)
    model_provider, reason = None, "model checks are off (--no-llm)"
    if not no_llm:
        model_provider, reason = _connect(settings, llm_timeout)
    fetcher = None if no_web else Fetcher(timeout=timeout, allow_private=allow_private_urls)
    reports: list[Report] = []
    try:
        for text, name, _ in inputs:
            with _ProgressBars(status, enabled=status.is_terminal and not quiet) as progress:
                report = verify(
                    text,
                    name,
                    documents=documents,
                    summaries=summaries,
                    fetcher=fetcher,
                    provider=model_provider,
                    no_judge_reason=reason,
                    judge_expected=not no_llm,
                    atomize=not no_atomize,
                    top_k=top_k,
                    concurrency=concurrency
                    or (1 if model_provider and model_provider.local else 4),
                    progress=progress,
                )
            if report.judge_failed and model_provider is None and settings.provider == "auto":
                report.warnings.append(_NO_JUDGE_TIP)
            report.warnings[:0] = settings.warnings
            reports.append(report)
    finally:
        if fetcher:
            fetcher.__exit__(None, None, None)
        if model_provider:
            model_provider.close()

    codes = [report.exit_code(failing) for report in reports]
    code = _overall(codes + [2] * unreadable)

    for html_file, report in zip(html_paths, reports, strict=False):
        _write(html_file, html_report.render(report))
    if json_path:
        rendered = (
            json_report.render_many(reports, codes, code)
            if many
            else json_report.render(reports[0], code)
        )
        _write(json_path, rendered)
    if markdown_path:
        _write(markdown_path, "\n".join(map(markdown_report.render, reports)))
    if sarif_path:
        _write(sarif_path, _render_sarif(reports, [path for _, _, path in inputs]))
    if not (quiet and "-" in (json_path, markdown_path, sarif_path)):
        _show(reports, human, many=many, verbose=verbose, quiet=quiet)
        if many:
            human.print(Text(_totals(codes, unreadable), style="bold"))
    for html_file in html_paths:
        human.print(Text(f"HTML report: {html_file}", style="cyan"), soft_wrap=True)
    if open_report and html_paths:
        # Several files: open the first one with problems.
        first = codes.index(1) if 1 in codes else 0
        webbrowser.open(Path(html_paths[first]).resolve().as_uri())
    elif open_report:
        status.print(Text("--open needs --html", style="yellow"))
    ctx.exit(code)


def _sarif_uri(path: Path | None, input_name: str) -> str:
    """Use a URI relative to the working directory when possible."""
    if path is None:
        return quote(input_name, safe="/")
    absolute = path.resolve()
    try:
        relative = absolute.relative_to(Path.cwd().resolve())
    except ValueError:
        return absolute.as_uri()
    return quote(relative.as_posix(), safe="/")


def _render_sarif(reports: list[Report], paths: list[Path | None]) -> str:
    """Combine the findings from all checked documents into one SARIF run."""
    documents = [
        sarif_report.to_dict(replace(report, input_name=_sarif_uri(path, report.input_name)))
        for report, path in zip(reports, paths, strict=True)
    ]
    if documents:
        data = documents[0]
        for document in documents[1:]:
            data["runs"][0]["results"].extend(document["runs"][0]["results"])
    else:
        data = {
            "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
            "version": "2.1.0",
            "runs": [],
        }
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def _find_inputs(files: tuple[str, ...], sources: tuple[str, ...]) -> list[str]:
    """Replace each folder with the documents inside it."""
    if "-" in files and len(files) > 1:
        raise click.UsageError('"-" (standard input) cannot be combined with other files')
    source_paths = [Path(s).expanduser().resolve() for s in sources]
    found: list[str] = []
    for file in files:
        if file == "-" or not Path(file).is_dir():
            found.append(file)
            continue
        # Sources kept inside the folder are evidence, not text to check.
        nested = {s for s in source_paths if Path(file).resolve() in s.parents}
        inside = [
            str(path)
            for path in walk(Path(file), INPUT_SUFFIXES)
            if not _is_report(path)
            and not nested.intersection((path.resolve(), *path.resolve().parents))
        ]
        if not inside:
            raise click.UsageError(f"no .md, .txt, .docx or .odt files to check in {file}")
        found.extend(inside)
    return list(dict.fromkeys(found))


def _is_report(path: Path) -> bool:
    """Whether the file is a Markdown report written by groundlint."""
    try:
        with path.open("rb") as handle:
            return REPORT_MARKER.encode() in handle.read(200)
    except OSError:
        return False


def _html_paths(requested: str | None, inputs: list[Path | None]) -> list[str]:
    if not requested:
        return []
    if requested != _AUTO:
        return [requested]
    plain = [(p.parent / p.stem if p else Path("stdin")) for p in inputs]
    # "a.md" and "a.docx" must not share one report.
    return [
        f"{path if path and plain.count(short) > 1 else short}.groundlint.html"
        for path, short in zip(inputs, plain, strict=True)
    ]


def _show(
    reports: list[Report], console: Console, *, many: bool, verbose: bool, quiet: bool
) -> None:
    shown: set[str] = set()
    for report in reports:
        if many and quiet:
            console.print(Text(report.input_name, style="bold cyan"), soft_wrap=True)
        # A warning about the settings or the model is the same for every file.
        fresh = [w for w in report.warnings if w not in shown]
        shown.update(fresh)
        terminal.render(replace(report, warnings=fresh), console, verbose=verbose, quiet=quiet)
        if many and not quiet:
            console.print()


def _overall(codes: list[int]) -> int:
    """Problems found anywhere win over a file that could not be finished."""
    return 1 if 1 in codes else 2 if 2 in codes else 0


def _totals(codes: list[int], unreadable: int) -> str:
    parts = [f"{len(codes)} file{'s' if len(codes) != 1 else ''} checked"]
    if problems := codes.count(1):
        parts.append(f"{problems} with problems")
    if unfinished := codes.count(2):
        parts.append(f"{unfinished} not finished")
    if unreadable:
        parts.append(f"{unreadable} could not be read")
    parts.append(f"{codes.count(0)} all clear")
    return "  ·  ".join(parts)


def _explain_missing_file(*outputs: str | None) -> None:
    for value in outputs:
        if value and Path(value).suffix.lower() in SUFFIXES and Path(value).is_file():
            raise click.UsageError(
                f"an output option took '{value}' as its path. "
                f"Put FILE first: groundlint {value} --html"
            )
    raise click.UsageError("missing FILE. Example: groundlint report.md --source notes.pdf")


def _verdicts(fail_on: str | None, strict: bool) -> set[Verdict]:
    chosen = set(DEFAULT_FAIL_ON)
    if fail_on is not None:
        names = [n.strip().upper().replace("-", "_") for n in fail_on.split(",") if n.strip()]
        unknown = [n for n in names if n not in Verdict.__members__ and n != "NONE"]
        if unknown or not names:
            choices = ", ".join(v.value.lower() for v in Verdict)
            raise click.UsageError(f"--fail-on takes a comma list of: {choices}, none")
        chosen = {Verdict[n] for n in names if n != "NONE"}
    if strict:
        chosen.add(Verdict.UNVERIFIABLE)
    return chosen


def _read_input(file: str) -> tuple[str, str, Path | None]:
    try:
        if file == "-":
            return decode_text(sys.stdin.buffer.read(_MAX_INPUT_BYTES)), "stdin", None
        path = Path(file)
        if not path.is_file():
            raise click.UsageError(f"no such file: {file}")
        if path.suffix.lower() == ".pdf":
            raise click.UsageError(
                "FILE is the text to check (.md, .txt, .docx or .odt); pass PDFs as --source"
            )
        # A Word or OpenDocument file may be large because of its pictures.
        limit = MAX_BYTES if path.suffix.lower() in (".docx", ".odt") else _MAX_INPUT_BYTES
        if path.stat().st_size > limit:
            raise click.UsageError(f"{file} is larger than {limit // 1_000_000} MB")
        text = read_text(path, path.read_bytes())
        if len(text) > _MAX_INPUT_BYTES:
            raise click.UsageError(f"{file} holds more than 5 MB of text")
        return text, path.name, path
    except (OSError, SourceError) as exc:
        raise click.ClickException(f"cannot read {file}: {exc}") from exc


def _protect_inputs(outputs: list[str], inputs: list[Path]) -> None:
    """Never write a report over the text being checked, a source or another document."""
    protected = [p.resolve() for p in inputs if p.exists()]
    for output in outputs:
        target = Path(output).resolve()
        if target.is_dir():
            raise click.UsageError(f"{output} is a folder; give a file name")
        if any(target == p or (target.exists() and target.samefile(p)) for p in protected):
            raise click.UsageError(f"refusing to overwrite {output} with a report")
        document = target.suffix.lower() in INPUT_SUFFIXES | {".pdf", ".rst"}
        if document and target.is_file() and not _is_report(target):
            raise click.UsageError(f"refusing to overwrite {output}: it is not a groundlint report")


def _write(path: str, content: str) -> None:
    if path == "-":
        sys.stdout.write(content)
        sys.stdout.flush()
        return
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(content, encoding="utf-8")
    except OSError as exc:
        raise click.ClickException(f"cannot write {path}: {exc}") from exc


def _connect(settings: Settings, timeout: float | None) -> tuple[Provider | None, str]:
    """The judge to use, or the reason there is none."""
    name, model, base_url = settings.provider, settings.model, settings.base_url
    try:
        if name == "auto":
            found, hint = detect_local(os.environ)
            if not found:
                return None, hint
            name, base_url, detected = found
            model = model or detected
        provider = create_provider(
            name, model=model, base_url=base_url, api_key=settings.api_key, timeout=timeout
        )
    except LLMError as exc:
        return None, str(exc)
    return provider, ""


class _ProgressBars:
    def __init__(self, console: Console, enabled: bool):
        self._bars = Progress(
            SpinnerColumn(),
            TextColumn("{task.description}"),
            BarColumn(),
            MofNCompleteColumn(),
            TextColumn("{task.description}"),
            TimeElapsedColumn(),
            console=console,
            transient=True,
            disable=not enabled,
        )
        self._tasks: dict[str, TaskID] = {}

    def __enter__(self) -> _ProgressBars:
        self._bars.start()
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._bars.stop()

    def __call__(self, stage: str, done: int, total: int) -> None:
        if stage not in self._tasks:
            label = "Checking links " if stage == "links" else "Checking claims"
            self._tasks[stage] = self._bars.add_task(label, total=total)
        self._bars.update(self._tasks[stage], completed=done)


# --- config -------------------------------------------------------------------


@cli.group(invoke_without_command=True)
@click.pass_context
def config(ctx: click.Context) -> None:
    """Link a model: Ollama, LM Studio, OpenAI, Claude, Gemini, OpenRouter or any URL.

    Run without a subcommand to be asked step by step.
    """
    if ctx.invoked_subcommand is None:
        wizard.run(config_path(), os.environ)


@config.command("show")
def config_show() -> None:
    """Show the settings in effect and where each one comes from."""
    path = config_path()
    settings = resolve_settings()
    click.echo(f"Settings file: {path}{'' if path.exists() else ' (not created yet)'}")
    for key in KEYS:
        value = getattr(settings, key)
        shown = mask(value) if key == "api_key" else value or "(default)"
        origin = settings.origins.get(key)
        click.echo(f"  {key:<9} {shown}" + (f"   from {origin}" if origin else ""))
    for warning in settings.warnings:
        click.secho(f"warning: {warning}", fg="yellow")


@config.command("set")
@click.argument("key")
@click.argument("value", required=False)
def config_set(key: str, value: str | None) -> None:
    """Save one setting: provider, model, base_url or api_key."""
    key = key.lower().replace("-", "_")
    if key not in KEYS:
        raise click.UsageError(f"KEY must be one of: {', '.join(KEYS)}")
    if key == "api_key":
        if value:
            raise click.UsageError(
                "do not put keys on the command line (they stay in shell history). "
                "Run `groundlint config set api_key` and paste it at the prompt."
            )
        value = click.prompt("API key", hide_input=True).strip()
    elif not value:
        raise click.UsageError(f"give a value: groundlint config set {key} VALUE")
    path = config_path()
    values = read_user_config(path)
    if key == "provider":
        value = normalise_provider(value)
        if value != values.get("provider"):
            # A saved key or URL must never follow you to a different company's server.
            dropped = [k for k in ("model", "base_url", "api_key") if values.pop(k, None)]
            if dropped:
                click.echo(f"Removed settings of the old provider: {', '.join(dropped)}")
    values[key] = value
    write_user_config(values, path)
    click.echo(f"Saved {key} to {path}")


@config.command("path")
def config_file_path() -> None:
    """Print where settings are stored."""
    click.echo(str(config_path()))


@config.command("reset")
@click.option("--yes", is_flag=True, help="Do not ask.")
def config_reset(yes: bool) -> None:
    """Delete the saved settings, including any API key."""
    path = config_path()
    if not path.exists():
        click.echo("Nothing to delete.")
    elif yes or click.confirm(f"Delete {path}?"):
        path.unlink()
        click.echo("Deleted.")


# --- doctor and demo ----------------------------------------------------------


@cli.command()
def doctor() -> None:
    """Check what groundlint can use on this computer."""
    console = Console(highlight=False)
    console.print(f"groundlint {__version__}, Python {platform.python_version()}")
    path = config_path()
    console.print(
        Text(f"Settings file: {path}{'' if path.exists() else ' (none)'}"), soft_wrap=True
    )
    settings = resolve_settings()
    console.print(Text(f"Provider: {settings.provider}   model: {settings.model or '(default)'}"))
    for warning in settings.warnings:
        console.print(Text(f"warning: {warning}", style="yellow"))

    console.print("\nLocal model servers")
    for name in ("ollama", "lmstudio", "vllm"):
        url = ollama_url(os.environ) if name == "ollama" else PROVIDERS[name].base_url
        try:
            server = create_provider(name, model="-", base_url=url, timeout=3)
            try:
                models = server.list_models()
            finally:
                server.close()
            note = ", ".join(models[:4]) or "running, no models"
            console.print(Text(f"  ✓ {name:<9} {url}  {note}", style="green"))
        except LLMError:
            console.print(Text(f"  – {name:<9} {url}  not running", style="dim"))

    claude = "installed" if find_spec("anthropic") else 'not installed: "groundlint[claude]"'
    console.print(Text(f"\nClaude support: {claude}"), soft_wrap=True)

    console.print("\nAPI keys in the environment (values are never shown)")
    for spec in PROVIDERS.values():
        for variable in spec.key_variables:
            state = "set" if os.environ.get(variable) else "not set"
            console.print(Text(f"  {variable:<20} {state}", style="" if state == "set" else "dim"))


@cli.command()
@click.argument("directory", default="groundlint-demo", type=click.Path(path_type=Path))
@_report_options
@click.option("--no-llm", is_flag=True, help="Only check links, quotes and exact matches.")
@click.option("--provider", metavar="NAME", help="Model provider to use.")
@click.option("--model", metavar="NAME", help="Model name at that provider.")
@click.pass_context
def demo(ctx: click.Context, directory: Path, html_path: str | None, **options: object) -> None:
    """Copy a sample with planted mistakes into DIRECTORY and check it.

    Always writes the HTML report.
    """
    bundled = resources.files("groundlint") / "demo"
    created = []
    try:
        for name in ("report.md", "sources/northwind-annual-report.pdf"):
            target = directory / name
            if not target.exists():  # keep the user's edits on a second run
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes((bundled / name).read_bytes())
                created.append(name)
    except OSError as exc:
        raise click.ClickException(f"cannot write the demo to {directory}: {exc}") from exc
    if created:
        click.echo(f"Created {', '.join(created)} in {directory}/", err=True)
    ctx.invoke(
        check,
        files=(str(directory / "report.md"),),
        sources=(str(directory / "sources"),),
        html_path=html_path or _AUTO,
        **options,
    )


# --- entry point --------------------------------------------------------------


def _use_utf8() -> None:
    """Windows consoles and pipes may default to a code page that cannot print ✓."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            reconfigure(encoding="utf-8", errors="replace")


def main() -> None:
    _use_utf8()
    try:
        code = cli.main(prog_name="groundlint", standalone_mode=False)
    except click.exceptions.Abort:  # Ctrl+C or end of input at a prompt
        click.echo("Aborted.", err=True)
        sys.exit(130)
    except click.ClickException as exc:
        exc.show()
        sys.exit(2)
    except ConfigError as exc:
        click.echo(f"Error: {exc}", err=True)
        sys.exit(2)
    except Exception as exc:  # no raw tracebacks
        if os.environ.get("GROUNDLINT_DEBUG"):
            raise
        click.echo(
            f"Error: unexpected {type(exc).__name__}: {exc}\n"
            "Set GROUNDLINT_DEBUG=1 for details and please report this.",
            err=True,
        )
        sys.exit(2)
    sys.exit(code if isinstance(code, int) else 0)
