"""The `pytest-durations` rule: every pytest configuration lists each test phase slower than the unit layer's limit in the CI
log, so the audit can examine each against its layer's limit.

One source judges it: the `addopts` of a pyproject's pytest table, which every call and every local run reads. The judged
files are the python-floor pyprojects that hold a pytest table or stand beside a lock that locks pytest."""

from collections.abc import Mapping, Sequence
from pathlib import Path, PurePosixPath

from quality import fleet_sources, layout
from quality.pytest_options import (
    DURATIONS_MIN_NAMES,
    DURATIONS_NAMES,
    FIRST_TABLE_HEADING,
    PYTEST_PACKAGE,
    Option,
    PytestTable,
    pytest_table,
)
from quality.report import Finding, FindingEvent, RuleResult
from quality.rules import Rule

# The machine side of the unit limit that docs/proof.md names, in seconds.
UNIT_LIMIT_SECONDS = 1
FIX = f"add --durations=0 --durations-min={UNIT_LIMIT_SECONDS} to addopts in {{}}"
NO_DURATIONS_FACT = "pytest lists no per-test durations"
NO_FLOOR_FACT = "pytest sets no duration floor"


def check_pytest_durations(root: Path, tracked: Sequence[str], pyprojects: Mapping[str, bytes]) -> RuleResult:
    """The python-floor pyprojects that hold a pytest table or stand beside a lock of pytest; the extent is the files judged."""
    tables = {name: pytest_table(name, content) for name, content in pyprojects.items()}
    locking = _beside_a_pytest_lock(root, tracked)
    judged = [name for name, table in tables.items() if table is not None or name in locking]
    findings = [finding for name in judged if (finding := _finding(name, tables[name])) is not None]
    return RuleResult(findings, len(judged), False)


def _beside_a_pytest_lock(root: Path, tracked: Sequence[str]) -> set[str]:
    locks = fleet_sources.locks_by_file(root, tracked).values()
    return {
        PurePosixPath(name).with_name(layout.PROJECT_FILE).as_posix()
        for name in locks
        if PYTEST_PACKAGE in fleet_sources.locked_versions(fleet_sources.read_lock(root, name))
    }


def _finding(name: str, table: PytestTable | None) -> Finding | None:
    """The one finding of a file, at its `addopts` line, else its table's line, else the file."""
    called = () if table is None or table.addopts is None else table.addopts
    fact = _shortfall(called)
    if fact is None:
        return None
    line = None if table is None else table.addopts_line or table.heading_line
    fix = FIX.format(FIRST_TABLE_HEADING if table is None else table.heading)
    return Finding(Rule.PYTEST_DURATIONS, name, line, fact, fix, event=FindingEvent.MISSING)


def _shortfall(called: Sequence[Option]) -> str | None:
    """What `addopts` leaves out of the list, the count's fact before the floor's; the last value of each flag counts."""
    count = _last_number(called, DURATIONS_NAMES, int)
    if count is None:
        return NO_DURATIONS_FACT
    if count != 0:
        return f"pytest lists only the {count} slowest phases"
    floor = _last_number(called, DURATIONS_MIN_NAMES, float)
    if floor is None:
        return NO_FLOOR_FACT
    return None if floor <= UNIT_LIMIT_SECONDS else f"pytest hides phases under {floor:g} s"


def _last_number[Number: (int, float)](called: Sequence[Option], names: frozenset[str], kind: type[Number]) -> Number | None:
    """The value of the last option of `names` as pytest parses it, or None when none stands or it is no number."""
    values = [option.value for option in called if option.name in names]
    try:
        return kind(values[-1]) if values else None
    except ValueError:
        return None
