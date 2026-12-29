"""The `coverage-floor` rule: each coverage.py configuration holds its one floor of 100 as `fail_under`, a lower one only
beside a `[[coverage.allow]]` entry that names its file and number, and no call passes a floor on its command line, in a
workflow or in pytest's `addopts`.

The configurations are the `pyproject.toml` files that hold a `[tool.coverage.*]` table and the files a workflow's calls name,
read in the directory the call runs in. A repository that measures coverage or holds a pytest table with no configuration is
one finding at its first measuring call, else at its first pytest table. `coverage_config` reads the configurations and the
calls; this module judges them."""

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from quality.config_allowances import COVERAGE_ALLOWANCE_HEADING, COVERAGE_TARGET, DECLARATION_NEEDS, CoverageAllowance
from quality.config_entries import CONFIG_PATH, delete_entry_fix
from quality.coverage_config import (
    FAIL_UNDER_NAMES,
    Configuration,
    NoFloor,
    Unreadable,
    UnreadableLine,
    UntrackedName,
    WorkflowCall,
    configurations,
    has_option,
    workflow_calls,
)
from quality.pytest_options import COVERAGE_FLOOR_NAMES, pytest_table
from quality.report import Finding, FindingEvent, RuleResult
from quality.rules import Rule
from quality.run_script_rule import UNREADABLE_FACT

NO_FAIL_UNDER_FACT = "coverage sets no fail_under"
NOT_ABOVE_ZERO_FACT = "fail_under is not a number above zero"
NO_CONFIGURATION_FACT = "no pyproject.toml or named file configures coverage"
NO_CONFIGURATION_FIX = "add fail_under to [tool.coverage.report] in pyproject.toml"
LOW_FLOOR_FIX = (
    f"set fail_under to {COVERAGE_TARGET}, or declare it in {CONFIG_PATH} with {COVERAGE_ALLOWANCE_HEADING}: "
    f"its path, its floor, {DECLARATION_NEEDS}"
)
OTHER_FLOOR_FIX = f"write one number in both; a floor on the {COVERAGE_ALLOWANCE_HEADING} entry falls only with the operator's later ruling"
UNUSED_FACT = f"{COVERAGE_ALLOWANCE_HEADING} matches no coverage configuration with a floor below {COVERAGE_TARGET}"
COVERAGE_FLAG_FACT = "coverage takes its floor from the command line"
PYTEST_FLAG_FACT = "pytest-cov takes its floor from the command line"
ADDOPTS_FLAG_FACT = "addopts passes --cov-fail-under"
FLAG_FIX = "move the floor into fail_under of the configuration and drop the flag"
RUN_TIME_FACT = "command is built at run time, coverage cannot be read"
INVALID_FIX = "write the call as plain shell words and name a tracked configuration; the floor stands in fail_under there"


def check_coverage_floor(
    root: Path, tracked: list[str], pyprojects: Mapping[str, bytes], allowances: Callable[[], Sequence[CoverageAllowance]]
) -> RuleResult:
    """The configurations, the workflows' coverage and pytest calls and the `addopts` of the pyprojects, judged; the extent is the configurations judged."""
    items = list(workflow_calls(root, tracked))
    calls = [item for item in items if isinstance(item, WorkflowCall)]
    held = configurations(root, set(tracked), pyprojects, calls)
    names_a_file = any(call.calls.configuration_names for call in calls)
    findings = [
        *_configuration_findings(held.found, allowances()),
        *([] if held.found or names_a_file else _no_configuration_findings(calls, pyprojects)),
        *(_untracked_finding(untracked) for untracked in held.untracked),
        *(finding for item in items for finding in _call_findings(item)),
        *(finding for name, content in pyprojects.items() for finding in _addopts_findings(name, content)),
    ]
    return RuleResult(findings, len(held.found), False)


def _untracked_finding(untracked: UntrackedName) -> Finding:
    fact = f"coverage configuration {untracked.written} is not tracked"
    return Finding(Rule.COVERAGE_FLOOR, untracked.workflow, untracked.line, fact, INVALID_FIX, event=FindingEvent.INVALID)


def _configuration_findings(found: Mapping[str, Configuration], allowances: Sequence[CoverageAllowance]) -> list[Finding]:
    """Each configuration's floor judged beside the entry that names it, and each entry that names no configuration."""
    allowed = {allowance.path: allowance for allowance in allowances}
    return [
        *(finding for name, configuration in found.items() if (finding := _floor_finding(configuration, allowed.get(name))) is not None),
        *(_unused_finding(name) for name in allowed if name not in found),
    ]


def _floor_finding(configuration: Configuration, allowance: CoverageAllowance | None) -> Finding | None:
    floor = configuration.floor
    if isinstance(floor, NoFloor):
        fact = NO_FAIL_UNDER_FACT if floor is NoFloor.MISSING else NOT_ABOVE_ZERO_FACT
        fix = f"set fail_under to {COVERAGE_TARGET} in {configuration.heading}"
        return Finding(Rule.COVERAGE_FLOOR, configuration.name, configuration.line, fact, fix, event=FindingEvent.NO_FLOOR)
    if floor >= COVERAGE_TARGET:
        return None if allowance is None else _unused_finding(configuration.name)
    if allowance is None:
        fact, fix = f"fail_under is {floor}, below {COVERAGE_TARGET}", LOW_FLOOR_FIX
    elif allowance.floor != floor:
        fact, fix = f"fail_under is {floor}, its {COVERAGE_ALLOWANCE_HEADING} entry names {allowance.floor}", OTHER_FLOOR_FIX
    else:
        return None
    return Finding(Rule.COVERAGE_FLOOR, configuration.name, configuration.line, fact, fix, event=FindingEvent.LOW_FLOOR)


def _unused_finding(name: str) -> Finding:
    fix = delete_entry_fix(COVERAGE_ALLOWANCE_HEADING)
    return Finding(Rule.COVERAGE_FLOOR, name, None, UNUSED_FACT, fix, event=FindingEvent.UNUSED)


def _no_configuration_findings(calls: list[WorkflowCall], pyprojects: Mapping[str, bytes]) -> list[Finding]:
    """The one finding at the first call that measures coverage, else at the first pytest table; none where neither stands."""
    places = [
        *((call.workflow, call.line) for call in calls if call.calls.measures),
        *((name, table.heading_line) for name, content in pyprojects.items() if (table := pytest_table(name, content)) is not None),
    ]
    return [
        Finding(Rule.COVERAGE_FLOOR, name, line, NO_CONFIGURATION_FACT, NO_CONFIGURATION_FIX, event=FindingEvent.NO_FLOOR)
        for name, line in places[:1]
    ]


def _call_findings(item: WorkflowCall | UnreadableLine) -> list[Finding]:
    if isinstance(item, UnreadableLine):
        fact = UNREADABLE_FACT if item.reason is Unreadable.TO_ITS_END else RUN_TIME_FACT
        return [Finding(Rule.COVERAGE_FLOOR, item.workflow, item.line, fact, INVALID_FIX, event=FindingEvent.INVALID)]
    flags = (
        (has_option(item.calls.coverage, FAIL_UNDER_NAMES), COVERAGE_FLAG_FACT),
        (has_option(item.calls.pytest, COVERAGE_FLOOR_NAMES), PYTEST_FLAG_FACT),
    )
    return [Finding(Rule.COVERAGE_FLOOR, item.workflow, item.line, fact, FLAG_FIX, event=FindingEvent.FLOOR_FLAG) for passed, fact in flags if passed]


def _addopts_findings(name: str, content: bytes) -> list[Finding]:
    """The finding of one pyproject's `addopts`, at the key's line."""
    table = pytest_table(name, content)
    if table is None or not has_option(table.addopts, COVERAGE_FLOOR_NAMES):
        return []
    return [Finding(Rule.COVERAGE_FLOOR, name, table.addopts_line, ADDOPTS_FLAG_FACT, FLAG_FIX, event=FindingEvent.FLOOR_FLAG)]
