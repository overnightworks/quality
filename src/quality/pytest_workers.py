"""`pytest-workers`: every pytest call that runs tests in a `run:` script passes `-n` with more than zero workers or carries a
`# pytest-workers: <reason>` marker; the script is read as POSIX shell words, never run."""

import re
from collections.abc import Sequence
from pathlib import Path

from quality.pytest_options import WORKERS_NAMES, Option, pytest_arguments, running_options
from quality.report import FindingEvent, RuleResult
from quality.rules import Rule
from quality.run_script import LineReading, Segment
from quality.run_script_rule import UNREADABLE_FACT, Problem, ScriptRule, judge_scripts
from quality.workflow_document import Marker

PYTEST_FIX = "pass -n auto, or explain on the line above: # pytest-workers: <reason>"
WITHOUT_WORKERS_FACT = "pytest runs without -n"
ZERO_WORKERS_FACT = "pytest runs with -n 0"
BAD_COUNT_FACT = "-n count is not a number above zero or auto"
RUN_TIME_FACT = "command is built at run time, pytest -n cannot be read"
PYTEST_WORD = re.compile(r"(?<![\w-])pytest(?![\w-])")
WHOLE_NUMBER = re.compile(r"\d+", re.ASCII)
AUTOMATIC_COUNTS = frozenset({"auto", "logical"})


def _pytest_problem(parts: Sequence[Segment], index: int) -> Problem | None:
    called = running_options(parts[index])
    return None if called is None else _workers_problem(called)


PYTEST_RULE = ScriptRule(
    Rule.PYTEST_WORKERS,
    Marker.of(Rule.PYTEST_WORKERS, above_step=False),
    LineReading(
        judge=_pytest_problem,
        starts_call=lambda command: pytest_arguments(command) is not None,
        holds_hidden_word=lambda text: bool(PYTEST_WORD.search(text)),
        unreadable=(FindingEvent.INVALID, UNREADABLE_FACT),
        built_at_run_time=(FindingEvent.INVALID, RUN_TIME_FACT),
    ),
    PYTEST_FIX,
)


def check_pytest_workers(root: Path, tracked: list[str]) -> RuleResult:
    """Every pytest call in a `run:` of a tracked workflow, judged; the extent is how many workflows were read."""
    return judge_scripts(PYTEST_RULE, root, tracked)


def _workers_problem(called: Sequence[Option]) -> Problem | None:
    counts = [option.value for option in called if option.name in WORKERS_NAMES]
    if not counts:
        return FindingEvent.SERIAL, WITHOUT_WORKERS_FACT
    count = counts[-1]
    if count in AUTOMATIC_COUNTS:
        return None
    if WHOLE_NUMBER.fullmatch(count):
        return None if count.strip("0") else (FindingEvent.SERIAL, ZERO_WORKERS_FACT)
    return FindingEvent.INVALID, BAD_COUNT_FACT
