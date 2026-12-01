"""The `coverage-floor` rule: each coverage.py configuration holds its one floor as `fail_under`, and no call passes a floor on
its command line, in a workflow or in pytest's `addopts`.

The configurations are the `pyproject.toml` files that hold a `[tool.coverage.*]` table and the files a workflow's calls name,
read in the directory the call runs in. A repository that measures coverage with no configuration is one finding at its
first measuring call. `coverage_config` reads the configurations and the calls; this module judges them."""

from collections.abc import Iterable, Mapping
from pathlib import Path

from quality import checkout, repository
from quality.coverage_config import (
    FAIL_UNDER_NAMES,
    Configuration,
    FloorReading,
    Unreadable,
    UnreadableLine,
    WorkflowCall,
    has_option,
    named_configuration,
    pyproject_configuration,
    resolved_name,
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
COVERAGE_FLAG_FACT = "coverage takes its floor from the command line"
PYTEST_FLAG_FACT = "pytest-cov takes its floor from the command line"
ADDOPTS_FLAG_FACT = "addopts passes --cov-fail-under"
FLAG_FIX = "move the floor into fail_under of the configuration and drop the flag"
RUN_TIME_FACT = "command is built at run time, coverage cannot be read"
INVALID_FIX = "write the call as plain shell words and name a tracked configuration; the floor stands in fail_under there"


def check_coverage_floor(root: Path, tracked: list[str], pyprojects: Mapping[str, bytes]) -> RuleResult:
    """The configurations, the workflows' coverage and pytest calls and the `addopts` of the pyprojects, judged; the extent is the configurations judged."""
    items = list(workflow_calls(root, tracked))
    calls = [item for item in items if isinstance(item, WorkflowCall)]
    configurations = {name: found for name, content in pyprojects.items() if (found := pyproject_configuration(name, content)) is not None}
    untracked = _add_named_configurations(root, set(tracked), pyprojects, calls, configurations)
    names_a_file = any(call.calls.configuration_names for call in calls)
    findings = [
        *(finding for configuration in configurations.values() if (finding := _floor_finding(configuration)) is not None),
        *([] if configurations or names_a_file else _no_configuration_findings(calls)),
        *untracked,
        *(finding for item in items for finding in _call_findings(item)),
        *(finding for name, content in pyprojects.items() for finding in _addopts_findings(name, content)),
    ]
    return RuleResult(findings, len(configurations), False)


def _add_named_configurations(
    root: Path, tracked: set[str], pyprojects: Mapping[str, bytes], calls: Iterable[WorkflowCall], configurations: dict[str, Configuration]
) -> list[Finding]:
    """Adds each file a call names to `configurations`, each once; returns the findings of the names no tracked file answers."""
    untracked = []
    for call in calls:
        for written in call.calls.configuration_names:
            name = resolved_name(call.directory, written)
            if name in configurations:
                continue
            content = pyprojects.get(name) or _tracked_content(root, tracked, name)
            if content is None:
                fact = f"coverage configuration {written} is not tracked"
                untracked.append(Finding(Rule.COVERAGE_FLOOR, call.workflow, call.line, fact, INVALID_FIX, event=FindingEvent.INVALID))
            else:
                configurations[name] = named_configuration(name, content)
    return untracked


def _tracked_content(root: Path, tracked: set[str], name: str) -> bytes | None:
    present = checkout.on_disk(root, [name]) if name in tracked else []
    return checkout.read_existing(repository.read_bytes, root, present).get(name)


def _floor_finding(configuration: Configuration) -> Finding | None:
    if configuration.floor is FloorReading.SET:
        return None
    fact = NO_FAIL_UNDER_FACT if configuration.floor is FloorReading.MISSING else NOT_ABOVE_ZERO_FACT
    fix = f"set fail_under to the measured total in {configuration.heading}"
    return Finding(Rule.COVERAGE_FLOOR, configuration.name, configuration.line, fact, fix, event=FindingEvent.NO_FLOOR)


def _no_configuration_findings(calls: list[WorkflowCall]) -> list[Finding]:
    """The one finding at the first call that measures coverage; none where no call does."""
    first = next((call for call in calls if call.calls.measures), None)
    if first is None:
        return []
    return [Finding(Rule.COVERAGE_FLOOR, first.workflow, first.line, NO_CONFIGURATION_FACT, NO_CONFIGURATION_FIX, event=FindingEvent.NO_FLOOR)]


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
