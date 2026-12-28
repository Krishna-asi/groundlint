"""Machine-readable results for GitHub code scanning."""

from __future__ import annotations

import json
from typing import Any

from .. import __version__
from ..models import Report, Verdict

LEVELS = {
    Verdict.CONTRADICTED: "error",
    Verdict.UNSUPPORTED: "warning",
    Verdict.BROKEN_LINK: "warning",
    Verdict.UNVERIFIABLE: "note",
}

RULE_DESCRIPTIONS = {
    Verdict.CONTRADICTED: (
        "Contradicted claim",
        "The available evidence contradicts the claim.",
        "Correct the claim to match the evidence or remove it.",
    ),
    Verdict.UNSUPPORTED: (
        "Unsupported claim",
        "The checked evidence does not substantiate the claim.",
        "Find a source that supports the claim, revise it, or remove it.",
    ),
    Verdict.BROKEN_LINK: (
        "Broken link or citation",
        "A link is broken or a citation does not point to an available reference.",
        "Repair or replace the link, or supply the missing reference.",
    ),
    Verdict.UNVERIFIABLE: (
        "Unverifiable claim",
        "The claim could not be checked with the available sources and checks.",
        "Review the claim yourself or provide evidence and enable the necessary checks.",
    ),
}


def _rule(verdict: Verdict) -> dict[str, Any]:
    short, full, help_text = RULE_DESCRIPTIONS[verdict]
    return {
        "id": verdict.value,
        "shortDescription": {"text": short},
        "fullDescription": {"text": full},
        "help": {"text": help_text},
    }


def _finding(
    verdict: Verdict,
    message: str,
    input_name: str,
    line: int | None,
) -> dict[str, Any]:
    location: dict[str, Any] = {"artifactLocation": {"uri": input_name}}

    if line is not None and line > 0:
        location["region"] = {"startLine": line}

    return {
        "ruleId": verdict.value,
        "level": LEVELS[verdict],
        "message": {"text": message},
        "locations": [{"physicalLocation": location}],
    }


def to_dict(report: Report) -> dict[str, Any]:
    results = []

    # Claim-related findings.
    for result in report.results:
        if result.verdict not in LEVELS:
            continue

        results.append(
            _finding(
                result.verdict,
                f"{result.claim.text}\n{result.reason}",
                report.input_name,
                result.claim.line,
            )
        )

    # The pipeline names dead URLs as "<url> (<detail>)" in a broken-link reason.
    # Only suppress URLs actually named there, not others cited by the claim.
    # A named URL is covered even if its reference or attribution is on another line.
    covered_links = {
        url
        for result in report.results
        if result.verdict is Verdict.BROKEN_LINK
        for url in result.claim.urls
        if f" {url} (" in result.reason
    }

    # Standalone broken-link findings.
    for link in report.broken_links:
        if link.url in covered_links:
            continue
        lines = sorted(set(report.link_lines.get(link.url, [])))

        if not lines:
            results.append(
                _finding(
                    Verdict.BROKEN_LINK,
                    f"Broken link: {link.url}",
                    report.input_name,
                    None,
                )
            )

        for line in lines:
            results.append(
                _finding(
                    Verdict.BROKEN_LINK,
                    f"Broken link: {link.url}",
                    report.input_name,
                    line,
                )
            )

    return {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "groundlint",
                        "version": __version__,
                        "rules": [_rule(verdict) for verdict in LEVELS],
                    }
                },
                "results": results,
            }
        ],
    }


def render(report: Report) -> str:
    return json.dumps(to_dict(report), indent=2, ensure_ascii=False) + "\n"
