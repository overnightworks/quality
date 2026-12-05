"""The `dependabot-updates` rule: a repository that calls quality's gate or install action pinned lets Dependabot move the
pins. Its `github-actions` entry in `.github/dependabot.yml` updates every day of the week, holds every `overnightworks/quality*`
dependency in one group, and keeps them out of any cooldown; the finding names what the entry lacks."""

import re
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

from yaml.nodes import Node, ScalarNode, SequenceNode

from quality import checkout, gate_calls, output, repository, workflow_document
from quality.checkout import DEPENDABOT_CONFIG
from quality.report import Example, Finding, FindingEvent, RuleResult
from quality.rules import Rule

ECOSYSTEM = "github-actions"
DEPENDENCY = checkout.GATE_REPOSITORY
DEPENDENCIES = f"{DEPENDENCY}*"
CRON_INTERVAL = "cron"
EVERY_DAY_FIELDS = ("*", "*", "*")
CRON_FIELDS = 5
CRONJOB = " ".join(("0", "5", *EVERY_DAY_FIELDS))
VERSION_UPDATES = "version-updates"
INDENT = "  "


class Gap(NamedTuple):
    """What an entry lacks, in words, and the lines that supply it, as they stand in an entry."""

    fact: str
    lines: tuple[str, ...]


NOT_EVERY_DAY = Gap(
    "does not update every day of the week",
    ("schedule:", f"{INDENT}interval: {CRON_INTERVAL}", f'{INDENT}cronjob: "{CRONJOB}"'),
)
NOT_GROUPED = Gap(
    f"has no one group of {DEPENDENCIES}",
    ("groups:", f"{INDENT}quality:", f"{INDENT * 2}patterns:", f'{INDENT * 3}- "{DEPENDENCIES}"'),
)
IN_COOLDOWN = Gap(
    f"holds {DEPENDENCIES} in a cooldown",
    ("cooldown:", f"{INDENT}exclude:", f'{INDENT * 2}- "{DEPENDENCIES}"'),
)
ENTRY_HEAD = (f"- package-ecosystem: {ECOSYSTEM}", f"{INDENT}directory: /")
ENTRY = (*ENTRY_HEAD, *(f"{INDENT}{line}" for gap in (NOT_EVERY_DAY, NOT_GROUPED) for line in gap.lines))
FILE = ("version: 2", "updates:", *(f"{INDENT}{line}" for line in ENTRY))


def _matches(pattern: str, name: str) -> bool:
    """Dependabot's pattern, in which `*` stands for any characters, against a name."""
    return re.fullmatch(".*".join(map(re.escape, pattern.split("*"))), name) is not None


def _covers(pattern: str) -> bool:
    """Whether the pattern holds every dependency that `DEPENDENCIES` names, the star standing for any suffix."""
    return _matches(pattern, DEPENDENCIES)


def _texts(document: workflow_document.Document, name: str, node: Node | None) -> list[str]:
    """The scalar items of a sequence; any other node has none."""
    items = workflow_document.guarded(name, document, node)
    if not isinstance(items, SequenceNode):
        return []
    return [item.value for item in items.value if isinstance(workflow_document.guarded(name, document, item), ScalarNode)]


def _scalar(values: dict[str, Node], key: str) -> str | None:
    node = values.get(key)
    return node.value if isinstance(node, ScalarNode) else None


class Group(NamedTuple):
    """What a `groups` entry says of which dependencies and bumps it takes."""

    applies_to: str | None
    patterns: list[str]
    excluded: list[str]
    limits_bumps: bool


def _group(document: workflow_document.Document, name: str, node: Node) -> Group:
    values = workflow_document.mapping_values(workflow_document.guarded(name, document, node))
    return Group(
        _scalar(values, "applies-to"),
        _texts(document, name, values.get("patterns")),
        _texts(document, name, values.get("exclude-patterns")),
        "update-types" in values,
    )


def _is_grouped(group: Group) -> bool:
    """Whether the group takes every bump of every dependency `DEPENDENCIES` names."""
    return (
        any(_covers(pattern) for pattern in group.patterns)
        and not any(_matches(pattern, DEPENDENCY) for pattern in group.excluded)
        and not group.limits_bumps
    )


def _claims(group: Group) -> bool:
    """Whether the group takes the dependency quality's calls name: Dependabot gives a dependency to the first group that does."""
    return (
        group.applies_to in (None, VERSION_UPDATES)
        and any(_matches(pattern, DEPENDENCY) for pattern in group.patterns)
        and not any(_matches(pattern, DEPENDENCY) for pattern in group.excluded)
    )


def _in_one_group(document: workflow_document.Document, name: str, entry: dict[str, Node]) -> bool:
    groups = workflow_document.mapping_values(workflow_document.guarded(name, document, entry.get("groups")))
    claiming = next((group for group in (_group(document, name, node) for node in groups.values()) if _claims(group)), None)
    return claiming is not None and _is_grouped(claiming)


def _in_cooldown(document: workflow_document.Document, name: str, entry: dict[str, Node]) -> bool:
    """Whether a cooldown holds the dependency: not where its `include` leaves it out, nor where its `exclude` holds every name of `DEPENDENCIES`."""
    cooldown = workflow_document.guarded(name, document, entry.get("cooldown"))
    if cooldown is None:
        return False
    settings = workflow_document.mapping_values(cooldown)
    included = settings.get("include")
    if included is not None and not any(_matches(pattern, DEPENDENCY) for pattern in _texts(document, name, included)):
        return False
    return not any(_covers(pattern) for pattern in _texts(document, name, settings.get("exclude")))


def _runs_every_day(schedule: dict[str, Node]) -> bool:
    """Whether the schedule is a cron whose day-of-month, month and day-of-week fields each stand for any value."""
    if _scalar(schedule, "interval") != CRON_INTERVAL:
        return False
    fields = (_scalar(schedule, "cronjob") or "").split()
    return len(fields) == CRON_FIELDS and tuple(fields[2:]) == EVERY_DAY_FIELDS


def _gaps(document: workflow_document.Document, name: str, entry: dict[str, Node]) -> list[Gap]:
    schedule = workflow_document.mapping_values(workflow_document.guarded(name, document, entry.get("schedule")))
    return [
        gap
        for gap, lacking in (
            (NOT_EVERY_DAY, not _runs_every_day(schedule)),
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
    return Finding(Rule.DEPENDABOT_UPDATES, DEPENDABOT_CONFIG, line, fact, Example(label, lines), event=FindingEvent.MISSING)


def _judged(text: str | None) -> Finding | None:
    """The finding a repository's `.github/dependabot.yml` text earns, None when its `github-actions` entries are right."""
    if text is None:
        return _finding(f"no {DEPENDABOT_CONFIG}", None, f"create {DEPENDABOT_CONFIG} like this", FILE)
    document = workflow_document.composed(DEPENDABOT_CONFIG, text)
    entries = list(_entries(document, DEPENDABOT_CONFIG))
    if not entries:
        return _finding(f"no {ECOSYSTEM} entry", None, f"add this entry under updates in {DEPENDABOT_CONFIG}", ENTRY)
    for line, entry in entries:
        gaps = _gaps(document, DEPENDABOT_CONFIG, entry)
        if gaps:
            fact = output.SEPARATOR.join(f"the {ECOSYSTEM} entry {gap.fact}" for gap in gaps)
            label = f"put these lines into the {ECOSYSTEM} entry of {DEPENDABOT_CONFIG}"
            return _finding(fact, line, label, tuple(copied for gap in gaps for copied in gap.lines))
    return None


def check_dependabot_updates(root: Path, tracked: list[str]) -> RuleResult:
    """The `.github/dependabot.yml` of a repository whose workflows call quality's gate or install action pinned, judged;
    the extent is 1 for such a repository, 0 for any other."""
    workflows = gate_calls.read_workflows(root, tracked)
    for name in (*workflows.unreadable, *workflows.absent):
        raise workflow_document.unreadable(name, "the workflow cannot be read, so its calls to quality are unknown")
    if not any(call.ref is not None for call in (*workflows.gate, *workflows.install)):
        return RuleResult([], 0, False)
    text = checkout.judged(repository.read_text, root, DEPENDABOT_CONFIG) if DEPENDABOT_CONFIG in tracked else None
    finding = _judged(text)
    return RuleResult([] if finding is None else [finding], 1, False)
