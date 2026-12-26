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
                result.reason,
                report.input_name,
                result.claim.line,
            )
        )

    # Links already reported through claims.
    covered_links = {
        (url, result.claim.line)
        for result in report.results
        if result.verdict is Verdict.BROKEN_LINK
        for url in result.claim.urls
    }

    # Standalone broken-link findings.
    for link in report.broken_links:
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
            if (link.url, line) in covered_links:
                continue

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
                        "rules": [{"id": verdict.value} for verdict in LEVELS],
                    }
                },
                "results": results,
            }
        ],
    }


def render(report: Report) -> str:
    return json.dumps(to_dict(report), indent=2, ensure_ascii=False) + "\n"
