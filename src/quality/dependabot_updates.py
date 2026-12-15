"""The `dependabot-updates` rule: a repository that calls quality's gate or install action pinned lets Dependabot move the
pins. Its `github-actions` entry in `.github/dependabot.yml` updates every day of the week, holds every `overnightworks/quality*`
dependency in one group, and keeps them out of any cooldown; the finding names what the entry lacks."""

from collections.abc import Sequence
from pathlib import Path

from yaml.nodes import Node

from quality import checkout, dependabot_entries, gate_calls, workflow_document
from quality.checkout import DEPENDABOT_CONFIG
from quality.dependabot_entries import Gap
from quality.report import Finding, RuleResult
from quality.rules import Rule

RULE = Rule.DEPENDABOT_UPDATES
ECOSYSTEM = "github-actions"
DEPENDENCIES = f"{checkout.GATE_REPOSITORY}*"
DEPENDENCY_NAMES = tuple(
    f"{checkout.GATE_REPOSITORY}/{path}" for path in (gate_calls.GATE_PATH, gate_calls.INSTALL_PATH, gate_calls.CODEQL_PATH)
)
NOT_GROUPED = dependabot_entries.group_gap(f"has no one group of {DEPENDENCIES}", "quality", DEPENDENCIES)
ENTRY = dependabot_entries.entry_lines(ECOSYSTEM, ("directory: /",), (dependabot_entries.NOT_EVERY_DAY, NOT_GROUPED, dependabot_entries.cooldown_gap(DEPENDENCIES, False)))


def _in_one_group(document: workflow_document.Document, name: str, entry: dict[str, Node]) -> bool:
    """Whether one group, the first to claim each name of `DEPENDENCY_NAMES`, claims them all and takes every bump."""
    listed = dependabot_entries.groups(document, name, entry)
    first = {
        next((index for index, group in enumerate(listed) if dependabot_entries.claims(group, dependency)), None) for dependency in DEPENDENCY_NAMES
    }
    (index,) = first if len(first) == 1 else (None,)
    return index is not None and not listed[index].limits_bumps


def _gaps(document: workflow_document.Document, name: str, entry: dict[str, Node]) -> list[Gap]:
    return [
        gap
        for gap, lacking in (
            (dependabot_entries.NOT_EVERY_DAY, not dependabot_entries.runs_every_day(document, name, entry)),
            (NOT_GROUPED, not _in_one_group(document, name, entry)),
            (dependabot_entries.cooldown_gap(DEPENDENCIES, "cooldown" in entry), dependabot_entries.in_cooldown(document, name, entry, DEPENDENCY_NAMES)),
        )
        if lacking
    ]


def _judged(text: str | None) -> Finding | None:
    """The finding a repository's `.github/dependabot.yml` text earns, None when its `github-actions` entries are right."""
    if text is None:
        return dependabot_entries.missing_file(RULE, ENTRY)
    document = workflow_document.composed(DEPENDABOT_CONFIG, text)
    found = list(dependabot_entries.entries(document, DEPENDABOT_CONFIG, ECOSYSTEM))
    if not found:
        return dependabot_entries.missing_entry(RULE, f"no {ECOSYSTEM} entry", ENTRY)
    for line, entry in found:
        gaps = _gaps(document, DEPENDABOT_CONFIG, entry)
        if gaps:
            return dependabot_entries.gaps_finding(RULE, ECOSYSTEM, line, gaps)
    return None


def check_dependabot_updates(root: Path, tracked: Sequence[str]) -> RuleResult:
    """The `.github/dependabot.yml` of a repository whose workflows call quality's gate or install action pinned, judged;
    the extent is 1 for such a repository, 0 for any other."""
    workflows = gate_calls.read_workflows(root, tracked)
    for name in workflows.unreadable:
        raise workflow_document.unreadable(name, "the workflow cannot be read, so its calls to quality are unknown")
    if not any(call.ref is not None for call in (*workflows.gate, *workflows.install)):
        return RuleResult([], 0, False)
    finding = _judged(dependabot_entries.tracked_text(root, tracked))
    return RuleResult([] if finding is None else [finding], 1, False)
