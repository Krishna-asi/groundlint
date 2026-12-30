import io
import json
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from click.testing import CliRunner

import groundlint.cli
from conftest import demo_web, make_fetcher, word_document, word_paragraph
from groundlint.cli import cli
from groundlint.config import config_path, read_user_config

PDF = "sources/northwind-annual-report.pdf"
CLEAN = (
    "Northwind Robotics reported revenue of $48.2 million in fiscal 2025, "
    "up 31% from the prior year.\n"
)


@pytest.fixture
def run(monkeypatch, capsys) -> Callable[..., tuple[int, str, str]]:
    """Run the real entry point; returns (exit code, stdout, stderr)."""
    monkeypatch.setattr(groundlint.cli, "Fetcher", lambda **options: make_fetcher(demo_web()))

    def invoke(*args: str) -> tuple[int, str, str]:
        monkeypatch.setattr(sys, "argv", ["groundlint", *args])
        with pytest.raises(SystemExit) as stop:
            groundlint.cli.main()
        captured = capsys.readouterr()
        return stop.value.code, captured.out, captured.err

    return invoke


@pytest.fixture
def project(demo_dir: Path, monkeypatch) -> Path:
    monkeypatch.chdir(demo_dir)
    return demo_dir


def test_check_finds_the_planted_mistakes(run, project) -> None:
    code, out, _ = run("check", "report.md", "-s", "sources", "--no-llm")
    assert code == 1
    for word in ("CONTRADICTED", "UNSUPPORTED", "BROKEN LINK", "HTTP 404"):
        assert word in out


def test_check_is_the_default_command_and_clean_text_exits_0(run, project) -> None:
    Path("clean.md").write_text(CLEAN)
    code, out, _ = run("clean.md", "-s", "sources")
    assert code == 0 and "100% verified" in out


def test_json_to_stdout_keeps_the_table_on_stderr(run, project) -> None:
    code, out, err = run("report.md", "-s", "sources", "--no-llm", "--json")
    assert code == 1 and json.loads(out)["summary"]["exit_code"] == 1
    assert "CONTRADICTED" in err


def test_every_format_can_be_written_at_once(run, project) -> None:
    code, _, _ = run(
        "report.md",
        "-s",
        "sources",
        "--no-llm",
        "--html",
        "--json",
        "r.json",
        "--markdown",
        "out/r.md",
    )
    assert code == 1
    assert Path("report.groundlint.html").read_text(encoding="utf-8").startswith("<!DOCTYPE")
    assert json.loads(Path("r.json").read_text(encoding="utf-8"))["claims"]
    assert "Needs attention" in Path("out/r.md").read_text(encoding="utf-8")


def test_no_model_available_exits_2_with_a_way_forward(run, project) -> None:
    Path("vague.md").write_text("Northwind is the most admired firm in Europe.\n")
    code, out, _ = run("vague.md", "-s", "sources")
    assert code == 2
    assert "no local model server" in out and "groundlint config" in out


def test_fail_on_and_strict_change_the_exit_code(run, project) -> None:
    check = ("report.md", "-s", "sources", "--no-llm", "-q")
    assert run(*check, "--fail-on", "none")[0] == 0
    assert run(*check, "--fail-on", "broken-link")[0] == 1
    assert run(*check, "--fail-on", "none", "--strict")[0] == 1
    code, _, err = run(*check, "--fail-on", "nonsense")
    assert code == 2 and "--fail-on takes" in err


def test_reads_standard_input(run, project, monkeypatch) -> None:
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(CLEAN.encode())))
    assert run("-", "-s", "sources", "--no-llm")[0] == 0


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (("missing.md",), "no such file"),
        (("check",), "missing FILE"),
        (("--json", "report.md"), "Put FILE first"),
        (("report.md", "-s", "nowhere"), "no usable source"),
        (("report.md", "--provider", "acme"), "unknown provider"),
        ((PDF,), "pass PDFs as --source"),
        (("report.md", "--json", "--markdown"), "only one of"),
    ],
)
def test_usage_and_setup_problems_exit_2(run, project, args, message) -> None:
    code, _, err = run(*args)
    assert code == 2 and message in err and "Traceback" not in err


@pytest.mark.parametrize("target", [PDF, "report.md"])
def test_reports_never_overwrite_inputs(run, project, target) -> None:
    before = Path(target).read_bytes()
    code, _, err = run("report.md", "-s", "sources", "--no-llm", "--html", target)
    assert code == 2 and "refusing to overwrite" in err
    assert Path(target).read_bytes() == before


def test_an_earlier_report_among_the_sources_can_be_replaced(run, project) -> None:
    args = ("report.md", "-s", "sources", "--no-llm", "-q", "--markdown", "sources/result.md")
    assert run(*args)[0] == 1
    assert run(*args)[0] == 1


def test_unexpected_errors_are_one_friendly_line(run, project, monkeypatch) -> None:
    def explode(*args: object, **kwargs: object) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(groundlint.cli, "verify", explode)
    code, _, err = run("report.md", "--no-llm")
    assert code == 2 and "unexpected RuntimeError: boom" in err and "Traceback" not in err


WRONG = "The company ended the year with 420 full-time employees.\n"


@pytest.fixture
def docs(project) -> Path:
    folder = Path("docs")
    folder.mkdir()
    (folder / "clean.md").write_text(CLEAN, encoding="utf-8")
    (folder / "wrong.docx").write_bytes(word_document(word_paragraph(WRONG.strip())))
    (folder / "old.md").write_text("<!-- groundlint-report -->\n" + WRONG, encoding="utf-8")
    return folder


def test_a_folder_checks_every_document_but_not_old_reports(run, docs) -> None:
    code, out, _ = run("docs", "-s", "sources", "--no-llm")
    assert code == 1
    assert "docs/clean.md" in out and "docs/wrong.docx" in out and "old.md" not in out
    assert "2 files checked" in out and "1 with problems" in out and "1 all clear" in out


def test_sources_inside_the_folder_are_not_checked_as_documents(run, project) -> None:
    Path("docs/refs").mkdir(parents=True)
    Path("docs/answer.md").write_text(CLEAN, encoding="utf-8")
    Path("docs/refs/facts.md").write_text(WRONG, encoding="utf-8")
    code, out, _ = run("docs", "-s", "docs/refs", "-s", "sources", "--no-llm", "--json")
    assert code == 0
    assert [f["input"] for f in json.loads(out)["files"]] == ["docs/answer.md"]


def test_a_source_around_the_folder_does_not_hide_it(run, docs) -> None:
    _, out, _ = run("docs", "-s", ".", "--no-llm")
    assert "2 files checked" in out


def test_several_files_give_one_json_document(run, docs) -> None:
    args = ("docs/clean.md", "docs/wrong.docx", "-s", "sources", "--no-llm", "--json")
    code, out, _ = run(*args)
    data = json.loads(out)
    assert code == 1 and data["exit_code"] == 1
    assert [f["summary"]["exit_code"] for f in data["files"]] == [0, 1]


def test_each_file_gets_its_own_html_report(run, docs) -> None:
    (docs / "clean.docx").write_bytes(word_document(word_paragraph(CLEAN.strip())))
    assert run("docs", "-s", "sources", "--no-llm", "--html", "-q")[0] == 1
    names = sorted(p.name for p in docs.glob("*.html"))
    assert names == [
        "clean.docx.groundlint.html",
        "clean.md.groundlint.html",
        "wrong.groundlint.html",
    ]
    code, _, err = run("docs", "--no-llm", "--html", "one.html")
    assert code == 2 and "without a path" in err


def test_one_unreadable_file_does_not_stop_the_others(run, project) -> None:
    Path("good.md").write_text(CLEAN, encoding="utf-8")
    Path("bad.docx").write_bytes(b"not a Word file")
    code, out, err = run("bad.docx", "good.md", "-s", "sources", "--no-llm")
    assert code == 2
    assert "cannot read bad.docx" in err and "good.md" in out and "1 could not be read" in out


@pytest.mark.parametrize("flag", ["--markdown", "--html", "--json"])
def test_reports_never_overwrite_another_document(run, project, flag) -> None:
    Path("notes.md").write_text("My own notes.\n", encoding="utf-8")
    # The classic slip: the flag swallows the first of two files.
    code, _, err = run("check", flag, "notes.md", "report.md", "--no-llm")
    assert code == 2 and "not a groundlint report" in err
    assert Path("notes.md").read_text(encoding="utf-8") == "My own notes.\n"


def test_standard_input_cannot_be_mixed_with_files(run, project) -> None:
    code, _, err = run("-", "report.md", "--no-llm")
    assert code == 2 and "cannot be combined" in err


@pytest.mark.parametrize(
    "command",
    [(), ("check",), ("config",), ("config", "show"), ("config", "set"), ("doctor",), ("demo",)],
)
def test_every_command_has_help(run, command) -> None:
    code, out, _ = run(*command, "--help")
    assert code == 0 and "Usage:" in out


def test_demo_creates_the_sample_and_keeps_your_edits(run) -> None:
    assert run("demo", "trial", "--no-llm")[0] == 1
    assert Path("trial/report.groundlint.html").is_file()
    Path("trial/report.md").write_text(CLEAN)
    assert run("demo", "trial", "--no-llm")[0] == 0
    assert Path("trial/report.md").read_text() == CLEAN


def test_demo_takes_the_same_output_flags_as_check(run) -> None:
    code, out, _ = run("demo", "--no-llm", "-q", "--html", "a.html", "--markdown", "b.md")
    assert code == 1 and "verified" in out and "Claim" not in out
    assert Path("a.html").is_file() and Path("b.md").is_file()
    code, out, _ = run("demo", "--no-llm", "--json")
    assert code == 1 and json.loads(out)["summary"]["claims"] == 8


def test_config_set_show_and_reset(run) -> None:
    assert run("config", "set", "provider", "openai")[0] == 0
    code, _, err = run("config", "set", "api_key", "sk-on-the-command-line")
    assert code == 2 and "shell history" in err
    assert run("config", "set", "model", "gpt-6-luna")[0] == 0
    code, out, _ = run("config", "show")
    assert code == 0 and "openai" in out and "gpt-6-luna" in out
    _, out, _ = run("config", "set", "provider", "gemini")
    assert "Removed settings of the old provider: model" in out
    assert read_user_config(config_path()) == {"provider": "gemini"}
    assert run("config", "reset", "--yes")[0] == 0 and not config_path().exists()


def test_wizard_hides_the_key_and_saves_it() -> None:
    result = CliRunner().invoke(groundlint.cli.cli, ["config"], input="4\nsk-secret-1234\n\nn\n")
    assert result.exit_code == 0, result.output
    assert "sk-secret-1234" not in result.output
    assert read_user_config(config_path()) == {
        "provider": "openai",
        "api_key": "sk-secret-1234",
        "model": "gpt-6-luna",
    }


def test_wizard_suggests_a_model_when_ollama_is_not_running() -> None:
    result = CliRunner().invoke(groundlint.cli.cli, ["config"], input="1\n\n\nn\n")
    assert result.exit_code == 0, result.output
    assert "ollama pull qwen3.5:4b" in result.output
    assert read_user_config(config_path()) == {"provider": "ollama", "model": "qwen3.5:4b"}


def test_doctor_never_prints_keys(run, monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-do-not-print")
    code, out, _ = run("doctor")
    assert code == 0 and "not running" in out and "OPENAI_API_KEY" in out
    assert "sk-do-not-print" not in out


def test_sarif_writes_output(tmp_path: Path) -> None:
    document = tmp_path / "report.md"
    document.write_text(
        "The factory produced 500 units in 2025.",
        encoding="utf-8",
    )

    output = tmp_path / "result.sarif"

    result = CliRunner().invoke(
        cli,
        [
            "check",
            str(document),
            "--no-llm",
            "--no-web",
            "--fail-on",
            "none",
            "--sarif",
            str(output),
        ],
    )

    assert result.exit_code == 0, result.output
    assert output.exists()

    data = json.loads(output.read_text(encoding="utf-8"))
    assert data["version"] == "2.1.0"


def test_sarif_multiple_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)

    Path("docs").mkdir()

    first = Path("docs/first report.md")
    second = Path("docs/second.md")

    first.write_text(
        "The factory produced 500 units in 2025.",
        encoding="utf-8",
    )

    second.write_text(
        "The company earned 700 dollars in 2025.",
        encoding="utf-8",
    )

    result = CliRunner().invoke(
        cli,
        [
            "check",
            str(first),
            str(second),
            "--no-llm",
            "--no-web",
            "--fail-on",
            "none",
            "--sarif",
            "result.sarif",
        ],
    )

    assert result.exit_code == 0, result.output

    data = json.loads(Path("result.sarif").read_text(encoding="utf-8"))

    uris = {
        finding["locations"][0]["physicalLocation"]["artifactLocation"]["uri"]
        for finding in data["runs"][0]["results"]
    }

    assert uris == {
        "docs/first%20report.md",
        "docs/second.md",
    }


def test_sarif_stdout(tmp_path: Path) -> None:
    document = tmp_path / "report.md"
    document.write_text(
        "The factory produced 500 units in 2025.",
        encoding="utf-8",
    )

    result = CliRunner().invoke(
        cli,
        [
            "check",
            str(document),
            "--no-llm",
            "--no-web",
            "--fail-on",
            "none",
            "--quiet",
            "--sarif",
        ],
    )

    assert result.exit_code == 0, result.output

    data = json.loads(result.stdout)
    assert data["version"] == "2.1.0"


def test_sarif_protects_input_file(tmp_path: Path) -> None:
    document = tmp_path / "report.md"
    original = "The factory produced 500 units in 2025."

    document.write_text(original, encoding="utf-8")

    result = CliRunner().invoke(
        cli,
        [
            "check",
            str(document),
            "--no-llm",
            "--no-web",
            "--sarif",
            str(document),
        ],
    )

    assert result.exit_code != 0
    assert "refusing to overwrite" in result.output
    assert document.read_text(encoding="utf-8") == original
