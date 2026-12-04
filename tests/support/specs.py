"""A spec file a test holds, the declarations of `quality/config.toml` that judge its IDs, and the rule's findings over a repository."""

import datetime
from pathlib import Path

from quality.config_entries import CONFIG_PATH
from quality.report import FindingEvent
from quality.rules import Rule
from tests.support.check import rule_findings
from tests.support.config_refusals import entry_text

SPEC = "docs/rules.md"
AUTHORITY_LINE = "Ruled by the operator."
HEAD_AUTHORITY_LINE = "Decided by the head."


def found(repo: Path) -> list[tuple[str, str, int | None]]:
    """The findings of the rule over `repo` as (event word, path, line), in path and line order."""
    findings = rule_findings(repo, Rule.SPEC_CITATION)
    return sorted(((finding.event.value, finding.path, finding.line) for finding in findings), key=lambda each: (each[1], each[2] or 0, each[0]))


def spec_without_authority(*lines: str) -> dict[str, str]:
    """The files of a repository whose one spec file holds `lines` and names no authority."""
    return {SPEC: "\n".join(lines) + "\n"}


def ruled(text: str) -> str:
    """`text` under a first line that names its authority."""
    return f"{AUTHORITY_LINE}\n{text}"


def spec_with(*lines: str) -> dict[str, str]:
    """The files of a repository whose one spec file holds `lines` under a first line that names its authority."""
    return spec_without_authority(AUTHORITY_LINE, *lines)


def foreign_entry(prefix: str) -> str:
    """The `[[spec_citations.foreign]]` entry that declares `prefix` an implemented contract's."""
    return entry_text("spec_citations.foreign", {"prefix": prefix, "owner": "overnightworks/design"})


def implemented_entry(
    path: str,
    item: str = "#974",
    date: datetime.date = datetime.date(2026, 11, 23),
    reason: str = "its implementers' tests cite its rules",
) -> str:
    """The `[[spec_citations.implemented]]` entry that declares the document at `path` a contract others implement."""
    return entry_text("spec_citations.implemented", {"path": path, "item": item, "date": date, "reason": reason})


def declaring(*entries: str) -> dict[str, str]:
    """The files of a repository whose `quality/config.toml` holds `entries`."""
    return {CONFIG_PATH: "".join(entries)}


def uncited_ids(repo: Path) -> list[str]:
    """The IDs the rule finds `uncited` over `repo`, sorted."""
    return sorted(finding.fact.split()[2] for finding in rule_findings(repo, Rule.SPEC_CITATION) if finding.event is FindingEvent.UNCITED)
