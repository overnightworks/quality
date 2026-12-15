"""The one reader of `.github/dependabot.yml` entries: the schedule, the groups and the cooldown of an `updates` entry for an
ecosystem, and the findings for a missing file, a missing entry and an entry that falls short. `dependabot-updates` judges the
`github-actions` entry with it and `fleet-source` the `uv` entry."""

import re
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import NamedTuple

from yaml.nodes import Node, ScalarNode, SequenceNode

from quality import checkout, output, repository, workflow_document
from quality.checkout import DEPENDABOT_CONFIG
from quality.report import Example, Finding, FindingEvent
from quality.rules import Rule

CRON_INTERVAL = "cron"
EVERY_DAY_FIELDS = ("*", "*", "*")
CRONJOB = " ".join(("0", "5", *EVERY_DAY_FIELDS))
VERSION_UPDATES = "version-updates"
INDENT = "  "
DEFAULT_COOLDOWN_DAYS = 3


class Gap(NamedTuple):
    """What an entry lacks, in words, what to do with the lines that supply it, and the lines, as they stand in an entry."""

    fact: str
    action: str
    lines: tuple[str, ...]


NOT_EVERY_DAY = Gap(
    "does not update every day of the week",
    "replace its schedule, or add it where it has none",
    ("schedule:", f"{INDENT}interval: {CRON_INTERVAL}", f'{INDENT}cronjob: "{CRONJOB}"'),
)


def group_gap(fact: str, group_name: str, pattern: str) -> Gap:
    """What an entry lacks when no first group holds `pattern`: the group `group_name` of it."""
    return Gap(
        fact,
        f"put the {group_name} group first under its groups, which Dependabot reads in order, in place of any group of that name, or add groups where it has none",
        ("groups:", f"{INDENT}{group_name}:", f"{INDENT * 2}patterns:", f'{INDENT * 3}- "{pattern}"'),
    )


def cooldown_gap(dependencies: str, has_cooldown: bool) -> Gap:
    """What an entry lacks when a cooldown holds `dependencies`: their exclude, or, where it has no cooldown, the cooldown Dependabot applies by default."""
    exclude = (f"{INDENT}exclude:", f'{INDENT * 2}- "{dependencies}"')
    if has_cooldown:
        return Gap(
            f"holds {dependencies} in a cooldown",
            f'add "{dependencies}" to the exclude list of its cooldown, which keeps its other settings, or add the exclude list where it has none',
            ("cooldown:", *exclude),
        )
    return Gap(
        f"has no cooldown, so Dependabot holds {dependencies} in its default of {DEFAULT_COOLDOWN_DAYS} days",
        f'add a cooldown with default-days and the exclude of "{dependencies}"',
        ("cooldown:", f"{INDENT}default-days: {DEFAULT_COOLDOWN_DAYS}", *exclude),
    )


def entry_lines(ecosystem: str, where: tuple[str, ...], gaps: tuple[Gap, ...]) -> tuple[str, ...]:
    """The lines of one entry of `updates`: its ecosystem, the lines that say where it applies and the lines of each gap."""
    return (f"- package-ecosystem: {ecosystem}", *(f"{INDENT}{line}" for line in (*where, *(line for gap in gaps for line in gap.lines))))


def file_with(entry: tuple[str, ...]) -> tuple[str, ...]:
    """A `.github/dependabot.yml` holding the one entry."""
    return ("version: 2", "updates:", *(f"{INDENT}{line}" for line in entry))


def matches(pattern: str, name: str) -> bool:
    """Dependabot's pattern, in which `*` stands for any characters, against a name."""
    return re.fullmatch(".*".join(map(re.escape, pattern.split("*"))), name) is not None


def _matches_any(patterns: tuple[str, ...], name: str) -> bool:
    return any(matches(pattern, name) for pattern in patterns)


def texts(document: workflow_document.Document, name: str, node: Node | None) -> tuple[str, ...]:
    """The scalar items of a sequence; any other node has none."""
    items = workflow_document.guarded(name, document, node)
    if not isinstance(items, SequenceNode):
        return ()
    return tuple(item.value for item in items.value if isinstance(item, ScalarNode))


class Group(NamedTuple):
    """What a `groups` entry says of which dependencies and bumps it takes."""

    applies_to: str | None
    patterns: tuple[str, ...]
    excluded: tuple[str, ...]
    limits_bumps: bool
    limits_dependencies: bool


def _group(document: workflow_document.Document, name: str, node: Node) -> Group:
    values = workflow_document.mapping_values(workflow_document.guarded(name, document, node))
    return Group(
        workflow_document.scalar_or_none(values.get("applies-to")),
        texts(document, name, values.get("patterns")),
        texts(document, name, values.get("exclude-patterns")),
        "update-types" in values,
        "dependency-type" in values,
    )


def claims(group: Group, name: str) -> bool:
    """Whether the group takes the dependency: Dependabot gives a dependency to the first group that does."""
    return group.applies_to in (None, VERSION_UPDATES) and _matches_any(group.patterns, name) and not _matches_any(group.excluded, name)


def groups(document: workflow_document.Document, name: str, entry: dict[str, Node]) -> list[Group]:
    """The groups of an entry in the order Dependabot reads them."""
    nodes = workflow_document.mapping_values(workflow_document.guarded(name, document, entry.get("groups")))
    return [_group(document, name, node) for node in nodes.values()]


def cooldown_finding(document: workflow_document.Document, name: str, entry: dict[str, Node], dependencies: tuple[str, ...], pattern: str) -> Gap | None:
    """The gap of an entry whose cooldown holds a dependency, None when none does; an entry with no cooldown is held by Dependabot's default, so its gap adds the cooldown."""
    cooldown = workflow_document.guarded(name, document, entry.get("cooldown"))
    if cooldown is None:
        return cooldown_gap(pattern, has_cooldown=False)
    return cooldown_gap(pattern, has_cooldown=True) if _cooldown_holds(document, name, cooldown, dependencies) else None


def _cooldown_holds(document: workflow_document.Document, name: str, cooldown: Node, dependencies: tuple[str, ...]) -> bool:
    """Whether a cooldown holds a dependency: its `include` takes the name, or has none, and its `exclude` does not."""
    settings = workflow_document.mapping_values(cooldown)
    included = settings.get("include")
    included_patterns = None if included is None else texts(document, name, included)
    excluded = texts(document, name, settings.get("exclude"))
    return any(
        (included_patterns is None or _matches_any(included_patterns, dependency)) and not _matches_any(excluded, dependency)
        for dependency in dependencies
    )


def runs_every_day(document: workflow_document.Document, name: str, entry: dict[str, Node]) -> bool:
    """Whether the entry's schedule is a cron whose day-of-month, month and day-of-week fields each stand for any value."""
    schedule = workflow_document.mapping_values(workflow_document.guarded(name, document, entry.get("schedule")))
    if workflow_document.scalar_or_none(schedule.get("interval")) != CRON_INTERVAL:
        return False
    fields = (workflow_document.scalar_or_none(schedule.get("cronjob")) or "").split()
    return tuple(fields[2:]) == EVERY_DAY_FIELDS


def entries(document: workflow_document.Document, name: str, ecosystem: str) -> Iterator[tuple[int, dict[str, Node]]]:
    """The line and the keys of each entry of `updates` for the ecosystem."""
    top = workflow_document.guarded(name, document, document.root)
    updates = workflow_document.guarded(name, document, workflow_document.mapping_values(top).get("updates"))
    for node in updates.value if isinstance(updates, SequenceNode) else ():
        entry = workflow_document.mapping_values(workflow_document.guarded(name, document, node))
        if workflow_document.scalar_or_none(entry.get("package-ecosystem")) == ecosystem:
            yield workflow_document.line_of(node), entry


def tracked_text(root: Path, tracked: Sequence[str]) -> str | None:
    """The text of the tracked `.github/dependabot.yml`, None where none is tracked; `.yaml` is not read."""
    return checkout.judged(repository.read_text, root, DEPENDABOT_CONFIG) if DEPENDABOT_CONFIG in tracked else None


def missing_file(rule: Rule, entry: tuple[str, ...], reference: str = "") -> Finding:
    """The finding for a repository with no tracked `.github/dependabot.yml`, its fix the file holding the entry."""
    return Finding(
        rule, DEPENDABOT_CONFIG, None, f"no tracked {DEPENDABOT_CONFIG}",
        Example(f"create and commit {DEPENDABOT_CONFIG} like this{reference}", file_with(entry)), event=FindingEvent.MISSING,
    )


def missing_entry(rule: Rule, fact: str, entry: tuple[str, ...], reference: str = "") -> Finding:
    """The finding for a file with no entry for the ecosystem or the directory, its fix the entry."""
    return Finding(
        rule, DEPENDABOT_CONFIG, None, fact, Example(f"add this entry under updates in {DEPENDABOT_CONFIG}{reference}", entry), event=FindingEvent.MISSING
    )


def gaps_finding(rule: Rule, ecosystem: str, line: int, gaps: list[Gap], reference: str = "") -> Finding:
    """The one finding of an entry that falls short, one clause per gap, with the lines and where they go; `reference`
    follows the fix. Gaps that have no line to copy leave a sentence as the fix."""
    fact = output.SEPARATOR.join(f"the {ecosystem} entry {gap.fact}" for gap in gaps)
    actions = "; ".join(gap.action for gap in gaps)
    lines = tuple(copied for gap in gaps for copied in gap.lines)
    where = f"in the {ecosystem} entry of {DEPENDABOT_CONFIG}, "
    label = f"{where}take these lines in order: {actions}{reference}" if lines else f"{where}{actions}{reference}"
    return Finding(rule, DEPENDABOT_CONFIG, line, fact, Example(label, lines) if lines else label, event=FindingEvent.MISSING)
