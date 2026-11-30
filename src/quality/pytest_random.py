"""The `pytest-random` rule: a repository that locks pytest also locks pytest-randomly, and nothing it tracks switches the
plugin off, fixes its order or hides the seed header it prints.

Three readers judge one decision. The lock says whether the plugin is installed. The flags of pytest's `addopts`, of a
workflow's pytest call and of `PYTEST_ADDOPTS` (each source judged alone, as a list of options) say whether it shuffles and
whether the log shows its seed. `PYTEST_DISABLE_PLUGIN_AUTOLOAD` in a workflow says whether pytest loads it at all."""

import re
import shlex
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import replace
from pathlib import Path

from quality import fleet_sources
from quality.pytest_options import (
    ADDOPTS_KEY,
    AUTOLOAD_NAMES,
    HEADER_NAMES,
    PLUGIN_NAMES,
    PYTEST_PACKAGE,
    QUIET_NAMES,
    REORDER_NAMES,
    SEED_NAMES,
    VERBOSE_NAMES,
    VERBOSITY_NAMES,
    Option,
    options,
    pytest_table,
    running_options,
)
from quality.pytest_workers import PYTEST_RULE
from quality.report import CannotJudge, Finding, FindingEvent, RuleResult
from quality.rules import Rule
from quality.run_script import Segment, command_start
from quality.run_script_rule import Problem, ScriptRule, judge_scripts
from quality.workflow_document import Marker, composed, environment_values, readable_workflows, unreadable

PLUGIN_PACKAGE = "pytest-randomly"
ADDOPTS_VARIABLE = "PYTEST_ADDOPTS"
AUTOLOAD_VARIABLE = "PYTEST_DISABLE_PLUGIN_AUTOLOAD"
EVENTS = frozenset({FindingEvent.UNSHUFFLED, FindingEvent.UNSEEDED})
MARKER = Marker.of(Rule.PYTEST_RANDOM, above_step=False)
MISSING_FIX = "add pytest-randomly to the dev dependency group, then uv lock"
UNSHUFFLED_FIX = (
    "drop -p no:randomly, --randomly-dont-reorganize, --randomly-seed=<integer or last>, --disable-plugin-autoload "
    f"and {AUTOLOAD_VARIABLE}"
)
UNSEEDED_FIX = 'drop -q, --verbosity=-1 and --no-header so the log prints "Using --randomly-seed=N"'
MARKER_FIX = ", or explain on the line above: # pytest-random: <reason>"
SWITCHES_OFF_FACT = "pytest-randomly is switched off or its order fixed by {}"
HIDES_HEADER_FACT = "pytest-randomly's seed header is hidden by {}"
WHOLE_NUMBER = re.compile(r"[+-]?\d+", re.ASCII)
PLUGIN_OFF = "no:randomly"
PLUGIN_LOADS = frozenset({"randomly", "pytest_randomly"})
LAST_SEED = "last"


def check_pytest_random(root: Path, tracked: Sequence[str], pyprojects: Mapping[str, bytes]) -> RuleResult:
    """The locks, the `addopts` of the given pyprojects, the pytest calls and the environments of the tracked workflows; the
    extent is the locks read."""
    locks = fleet_sources.locks_by_file(root, tracked)
    findings = [finding for name in locks.values() for finding in _lock_findings(name, fleet_sources.read_lock(root, name))]
    findings += (finding for name, content in pyprojects.items() for finding in _addopts_findings(name, content))
    findings += _call_findings(root, tracked)
    findings += _environment_findings(root, tracked)
    return RuleResult(findings, len(locks), False)


def _lock_findings(name: str, lock: dict) -> list[Finding]:
    versions = fleet_sources.locked_versions(lock)
    if PYTEST_PACKAGE not in versions or PLUGIN_PACKAGE in versions:
        return []
    fact = f"{PYTEST_PACKAGE} {versions[PYTEST_PACKAGE]} is locked without {PLUGIN_PACKAGE}"
    return [Finding(Rule.PYTEST_RANDOM, name, None, fact, MISSING_FIX, event=FindingEvent.MISSING)]


def flags_problem(called: Sequence[Option], source: str) -> Problem | None:
    """What the options switch off or hide: the no-shuffle problem first; `source` names where they stand."""
    if _shuffle_is_off(called):
        return FindingEvent.UNSHUFFLED, SWITCHES_OFF_FACT.format(source)
    if _header_is_hidden(called):
        return FindingEvent.UNSEEDED, HIDES_HEADER_FACT.format(source)
    return None


def _named(called: Sequence[Option], names: frozenset[str]) -> list[Option]:
    return [option for option in called if option.name in names]


def _shuffle_is_off(called: Sequence[Option]) -> bool:
    """`-p` counts only as a word of its own, as pytest reads the plugin words."""
    plugins = {option.value for option in _named(called, PLUGIN_NAMES) if option.starts_word}
    seeds = [option.value for option in _named(called, SEED_NAMES)]
    autoload_off = bool(_named(called, AUTOLOAD_NAMES)) and plugins.isdisjoint(PLUGIN_LOADS)
    fixed_seed = bool(seeds) and (seeds[-1] == LAST_SEED or WHOLE_NUMBER.fullmatch(seeds[-1]) is not None)
    return PLUGIN_OFF in plugins or bool(_named(called, REORDER_NAMES)) or fixed_seed or autoload_off


def _header_is_hidden(called: Sequence[Option]) -> bool:
    """Whether pytest runs below verbosity 0 or with `--no-header`; `-v` adds one, `-q` takes one and `--verbosity` sets the level."""
    level = 0
    for option in called:
        if option.name in VERBOSE_NAMES:
            level += 1
        elif option.name in QUIET_NAMES:
            level -= 1
        elif option.name in VERBOSITY_NAMES and WHOLE_NUMBER.fullmatch(option.value):
            level = int(option.value)
    return level < 0 or bool(_named(called, HEADER_NAMES))


def _addopts_findings(name: str, content: bytes) -> list[Finding]:
    """The finding of one pyproject's `addopts`, at the key's line; no marker clears it, since it holds for every layer."""
    table = pytest_table(name, content)
    if table is None or table.addopts is None:
        return []
    problem = flags_problem(list(table.addopts), ADDOPTS_KEY)
    if problem is None:
        return []
    event, fact = problem
    return [Finding(Rule.PYTEST_RANDOM, name, table.addopts_line, fact, _fix(event), event=event)]


def _fix(event: FindingEvent, marker: bool = False) -> str:
    fix = UNSHUFFLED_FIX if event is FindingEvent.UNSHUFFLED else UNSEEDED_FIX
    return fix + MARKER_FIX if marker else fix


def _call_findings(root: Path, tracked: Sequence[str]) -> list[Finding]:
    """The pytest calls and assignments of the `run:` scripts; the lines pytest-workers reports as unreadable are its own."""
    judged = judge_scripts(CALL_RULE, root, list(tracked)).findings
    return [replace(finding, fix=_fix(finding.event, marker=True)) for finding in judged if finding.event in EVENTS]


def _segment_problem(parts: Sequence[Segment], index: int) -> Problem | None:
    segment = parts[index]
    called = running_options(segment)
    call = None if called is None else flags_problem(called, "the call")
    return next((problem for problem in (*_assignment_problems(segment.words), call) if problem is not None), None)


def _assignment_problems(words: tuple[str, ...]) -> Iterator[Problem | None]:
    """The variables of the assignment words that lead a command, or follow `export`."""
    start = command_start(words)
    assigned = [*words[:start], *(words[start + 1 :] if words[start : start + 1] == ("export",) else ())]
    for word in assigned:
        variable, _, value = word.partition("=")
        yield _variable_problem(variable, value, _shell_words(value) if variable == ADDOPTS_VARIABLE else [])


def _shell_words(value: str) -> list[str]:
    """The words pytest reads from `PYTEST_ADDOPTS`: `shlex.split`, which keeps the quotes a script's own lexing left inside the value."""
    try:
        return shlex.split(value)
    except ValueError as error:
        raise CannotJudge(f"{ADDOPTS_VARIABLE} in a run script is not shell words ({error})") from error


def _variable_problem(variable: str, value: str, words: Sequence[str]) -> Problem | None:
    """What the variable's value does: `PYTEST_ADDOPTS` holds options, any value of `PYTEST_DISABLE_PLUGIN_AUTOLOAD` switches the autoload off."""
    if variable == AUTOLOAD_VARIABLE and value:
        return FindingEvent.UNSHUFFLED, SWITCHES_OFF_FACT.format(AUTOLOAD_VARIABLE)
    return flags_problem(list(options(words)), ADDOPTS_VARIABLE) if variable == ADDOPTS_VARIABLE else None


CALL_RULE = ScriptRule(
    Rule.PYTEST_RANDOM,
    MARKER,
    replace(PYTEST_RULE.reading, judge=_segment_problem),
    UNSHUFFLED_FIX,
)


def _environment_findings(root: Path, tracked: Sequence[str]) -> list[Finding]:
    """The two variables in the `env:` of a workflow, a job or a step, each at its value's line unless a marker clears it."""
    findings = []
    for name, text in readable_workflows(root, list(tracked)):
        file_lines = text.split("\n")
        marked = MARKER.lines(file_lines)
        for variable, value, line in environment_values(name, composed(name, text), (ADDOPTS_VARIABLE, AUTOLOAD_VARIABLE)):
            problem = _environment_problem(name, variable, value)
            if problem is not None and not MARKER.clears(file_lines, marked, line, line):
                event, fact = problem
                findings.append(Finding(Rule.PYTEST_RANDOM, name, line, fact, _fix(event, marker=True), event=event))
    return findings


def _environment_problem(name: str, variable: str, value: str) -> Problem | None:
    """A value built with `${{ }}` is chosen at run time and not read."""
    if "${{" in value:
        return None
    try:
        words = shlex.split(value)
    except ValueError as error:
        raise unreadable(name, f"{variable} is not shell words ({error})") from error
    return _variable_problem(variable, value, words)
