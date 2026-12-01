"""The `coverage-join` rule: a job of a workflow a pull request triggers that combines coverage data and reports it after the
combine is one of the gate's mandatory jobs, so its floor gates the merge (VERDICT-3).

A coverage call is read as `coverage_config` reads it, by its command word; a line it cannot read is `coverage-floor`'s finding,
never this rule's. The gate's mandatory jobs are read only where a joining job stands."""

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

from yaml.nodes import ScalarNode

from quality.config import Declarations, add_to_mandatory_jobs
from quality.coverage_config import COVERAGE
from quality.report import Finding, FindingEvent, RuleResult
from quality.rules import Rule
from quality.run_script import LineReading, Segment, command_words, line_problems, logical_lines, tool_arguments
from quality.workflow_document import (
    Document,
    Job,
    job_run_steps,
    jobs,
    line_of,
    listed_name,
    parsed,
    physical_lines,
    pull_request_events,
    readable_workflows,
)

COMBINE = "combine"
REPORT_COMMANDS = frozenset({"report", "xml", "json", "lcov", "html"})


def _coverage_command(parts: Sequence[Segment], index: int) -> str | None:
    """The command word of the segment when it is a coverage call, else None."""
    arguments = tool_arguments(command_words(parts[index]), COVERAGE)
    return arguments[0] if arguments else None


# The hidden-word problems stay unreachable: a line the lexer refuses and a command built at run time are `coverage-floor`'s findings.
READING: LineReading[str] = LineReading(
    judge=_coverage_command, starts_call=lambda _: False, holds_hidden_word=lambda _: False, unreadable="", built_at_run_time=""
)


@dataclass(frozen=True)
class JoiningJob:
    """A job that combines coverage data and reports it: its workflow, its entry and the name the run lists for it (None where its `name:` holds an expression)."""

    workflow: str
    job: Job
    listed: str | None


def check_coverage_join(root: Path, tracked: list[str], declarations: Callable[[], Declarations]) -> RuleResult:
    """One `missing` finding for each joining job that is not a mandatory job; the extent is the joining jobs."""
    joining = list(_joining_jobs(root, tracked))
    if not joining:
        return RuleResult([], 0, False)
    mandatory = declarations().mandatory_jobs
    return RuleResult([_finding(join) for join in joining if join.listed not in mandatory], len(joining), False)


def _finding(join: JoiningJob) -> Finding:
    fix = f"give job {join.job.id} a plain name and {add_to_mandatory_jobs('it')}" if join.listed is None else add_to_mandatory_jobs(f'"{join.listed}"')
    fact = f"job {join.job.id} joins coverage data and is not a mandatory job"
    return Finding(Rule.COVERAGE_JOIN, join.workflow, line_of(join.job.key), fact, fix, event=FindingEvent.MISSING)


def _joining_jobs(root: Path, tracked: list[str]) -> Iterator[JoiningJob]:
    for name, text in readable_workflows(root, tracked):
        document = parsed(name, text)
        if pull_request_events(document):
            yield from (JoiningJob(name, job, listed_name(name, document, job)) for job in jobs(name, document) if _joins(name, document, job))


def _joins(name: str, document: Document, job: Job) -> bool:
    """Whether a coverage call `combine` of the job's steps is followed by a call that reports."""
    commands = [command for _, run in job_run_steps(name, document, job) for command in _coverage_commands(run)]
    return COMBINE in commands and any(command in REPORT_COMMANDS for command in commands[commands.index(COMBINE) + 1 :])


def _coverage_commands(run: ScalarNode) -> Iterator[str]:
    """The command word of each coverage call of a script, in order, each logical line read by `run_script.line_problems`."""
    for line in logical_lines(physical_lines(run)):
        yield from line_problems(line.text, READING, False)
