"""The `dependabot-updates` rule: a repository that calls quality's gate or install action pinned lets Dependabot move the
pins. Its `github-actions` entry in `.github/dependabot.yml` updates daily, holds every `overnightworks/quality*`
dependency in one group, and keeps them out of any cooldown; the finding names what the entry lacks."""

import re
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

from yaml.nodes import Node, ScalarNode, SequenceNode

from quality import checkout, gate_calls, output, repository, workflow_document
from quality.report import Example, Finding, FindingEvent, RuleResult
from quality.rules import Rule

DEPENDABOT_PATH = ".github/dependabot.yml"
ECOSYSTEM = "github-actions"
DEPENDENCY = checkout.GATE_REPOSITORY
DEPENDENCIES = f"{DEPENDENCY}*"
INTERVAL = "daily"
VERSION_UPDATES = "version-updates"
INDENT = "  "


class Gap(NamedTuple):
    """What an entry lacks, in words, and the lines that supply it, as they stand in an entry."""

    fact: str
    lines: tuple[str, ...]


NOT_DAILY = Gap(f"does not update {INTERVAL}", ("schedule:", f"{INDENT}interval: {INTERVAL}"))
NOT_GROUPED = Gap(
    f"has no one group of {DEPENDENCIES}",
    ("groups:", f"{INDENT}quality:", f"{INDENT * 2}patterns:", f'{INDENT * 3}- "{DEPENDENCIES}"'),
)
IN_COOLDOWN = Gap(
    f"holds {DEPENDENCIES} in a cooldown",
    ("cooldown:", f"{INDENT}exclude:", f'{INDENT * 2}- "{DEPENDENCIES}"'),
)
ENTRY_HEAD = (f"- package-ecosystem: {ECOSYSTEM}", f"{INDENT}directory: /")
ENTRY = (*ENTRY_HEAD, *(f"{INDENT}{line}" for gap in (NOT_DAILY, NOT_GROUPED) for line in gap.lines))
FILE = ("version: 2", "updates:", *(f"{INDENT}{line}" for line in ENTRY))


def _matches(pattern: str, name: str) -> bool:
    """Dependabot's pattern, in which `*` stands for any characters, against a name."""
    return re.fullmatch(".*".join(map(re.escape, pattern.split("*"))), name) is not None


def _covers(pattern: str) -> bool:
    """Whether the pattern holds every dependency that `DEPENDENCIES` names, the star standing for any suffix."""
    return _matches(pattern, DEPENDENCIES)


def _texts(node: Node | None) -> list[str]:
    """The scalar items of a sequence; any other node has none."""
    return [item.value for item in node.value if isinstance(item, ScalarNode)] if isinstance(node, SequenceNode) else []


def _scalar(values: dict[str, Node], key: str) -> str | None:
    node = values.get(key)
    return node.value if isinstance(node, ScalarNode) else None


def _is_grouped(group: dict[str, Node]) -> bool:
    """Whether the group takes every bump of every dependency `DEPENDENCIES` names."""
    return (
        any(_covers(pattern) for pattern in _texts(group.get("patterns")))
        and not any(_matches(pattern, DEPENDENCY) for pattern in _texts(group.get("exclude-patterns")))
        and "update-types" not in group
    )


def _claims(group: dict[str, Node]) -> bool:
    """Whether the group takes the dependency quality's calls name: Dependabot gives a dependency to the first group that does."""
    return (
        _scalar(group, "applies-to") in (None, VERSION_UPDATES)
        and any(_matches(pattern, DEPENDENCY) for pattern in _texts(group.get("patterns")))
        and not any(_matches(pattern, DEPENDENCY) for pattern in _texts(group.get("exclude-patterns")))
    )


def _in_one_group(document: workflow_document.Document, name: str, entry: dict[str, Node]) -> bool:
    groups = workflow_document.mapping_values(workflow_document.guarded(name, document, entry.get("groups")))
    claiming = next((group for group in groups.values() if _claims(workflow_document.mapping_values(group))), None)
    return claiming is not None and _is_grouped(workflow_document.mapping_values(claiming))


def _in_cooldown(document: workflow_document.Document, name: str, entry: dict[str, Node]) -> bool:
    """Whether a cooldown holds the dependency: not where its `include` leaves it out, nor where its `exclude` holds every name of `DEPENDENCIES`."""
    cooldown = workflow_document.guarded(name, document, entry.get("cooldown"))
    if cooldown is None:
        return False
    settings = workflow_document.mapping_values(cooldown)
    included = settings.get("include")
    if included is not None and not any(_matches(pattern, DEPENDENCY) for pattern in _texts(included)):
        return False
    return not any(_covers(pattern) for pattern in _texts(settings.get("exclude")))


def _gaps(document: workflow_document.Document, name: str, entry: dict[str, Node]) -> list[Gap]:
    schedule = workflow_document.mapping_values(workflow_document.guarded(name, document, entry.get("schedule")))
    return [
        gap
        for gap, lacking in (
            (NOT_DAILY, _scalar(schedule, "interval") != INTERVAL),
            (NOT_GROUPED, not _in_one_group(document, name, entry)),
            (IN_COOLDOWN, _in_cooldown(document, name, entry)),
        )
        if lacking
    ]


def _entries(document: workflow_document.Document, name: str) -> Iterator[tuple[int, dict[str, Node]]]:
    """The line and the keys of each `github-actions` entry of `updates`."""
    top = workflow_document.guarded(name, document, document.root)
    updates = workflow_document.guarded(name, document, workflow_document.mapping_values(top).get("updates"))
    for node in updates.value if isinstance(updates, SequenceNode) else ():
        entry = workflow_document.mapping_values(workflow_document.guarded(name, document, node))
        if _scalar(entry, "package-ecosystem") == ECOSYSTEM:
            yield workflow_document.line_of(node), entry


def _finding(fact: str, line: int | None, label: str, lines: tuple[str, ...]) -> Finding:
    return Finding(Rule.DEPENDABOT_UPDATES, DEPENDABOT_PATH, line, fact, Example(label, lines), event=FindingEvent.MISSING)


def _judged(text: str | None) -> Finding | None:
    """The finding a repository's `.github/dependabot.yml` text earns, None when its `github-actions` entries are right."""
    if text is None:
        return _finding(f"no {DEPENDABOT_PATH}", None, f"create {DEPENDABOT_PATH} like this", FILE)
    document = workflow_document.composed(DEPENDABOT_PATH, text)
    entries = list(_entries(document, DEPENDABOT_PATH))
    if not entries:
        return _finding(f"no {ECOSYSTEM} entry", None, f"add this entry under updates in {DEPENDABOT_PATH}", ENTRY)
    for line, entry in entries:
        gaps = _gaps(document, DEPENDABOT_PATH, entry)
        if gaps:
            fact = output.SEPARATOR.join(f"the {ECOSYSTEM} entry {gap.fact}" for gap in gaps)
            label = f"put these lines into the {ECOSYSTEM} entry of {DEPENDABOT_PATH}"
            return _finding(fact, line, label, tuple(copied for gap in gaps for copied in gap.lines))
    return None


def check_dependabot_updates(root: Path, tracked: list[str]) -> RuleResult:
    """The `.github/dependabot.yml` of a repository whose workflows call quality's gate or install action pinned, judged;
    the extent is 1 for such a repository, 0 for any other."""
    workflows = gate_calls.read_workflows(root, tracked)
    for name in workflows.unreadable:
        raise workflow_document.unreadable(name, "the workflow cannot be read, so its calls to quality are unknown")
    if not any(call.ref is not None for call in (*workflows.gate, *workflows.install)):
        return RuleResult([], 0, False)
    text = checkout.judged(repository.read_text, root, DEPENDABOT_PATH) if DEPENDABOT_PATH in tracked else None
    finding = _judged(text)
    return RuleResult([] if finding is None else [finding], 1, False)
