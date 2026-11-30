"""The walk that reads each `run:` step of each tracked workflow line by line, under one rule's reading and marker."""

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from quality.report import CannotJudge, Finding, FindingEvent, RuleResult
from quality.rules import Rule
from quality.run_script import LineReading, ScriptLine, line_problems, logical_lines
from quality.workflow_document import Marker, composed, physical_lines, readable_workflows, run_steps, unreadable

UNREADABLE_FACT = "command cannot be read to its end"
Problem = tuple[FindingEvent, str]


@dataclass(frozen=True)
class ScriptRule:
    """What one rule over the `run:` scripts brings: its marker, its reading of a line and its fix."""

    rule: Rule
    marker: Marker
    reading: LineReading[Problem]
    fix: str


def judge_scripts(script_rule: ScriptRule, root: Path, tracked: list[str]) -> RuleResult:
    """Every `run:` step of every tracked workflow, read line by line under the rule; the extent is how many workflows were read."""
    findings: list[Finding] = []
    read = 0
    for name, text in readable_workflows(root, tracked):
        read += 1
        file_lines = text.split("\n")
        marked = script_rule.marker.lines(file_lines)
        for step, run in run_steps(name, composed(name, text)):
            if not script_rule.marker.clears_step(file_lines, step):
                lines = list(logical_lines(physical_lines(run)))
                marks = script_rule.marker.per_line_marks(file_lines, marked, step, run)
                try:
                    findings.extend(_script_findings(script_rule, name, lines, file_lines, marks))
                except CannotJudge as error:
                    raise unreadable(name, error.reason.fact) from error
    return RuleResult(findings, read, False)


def _script_findings(script_rule: ScriptRule, name: str, lines: list[ScriptLine], file_lines: list[str], marked: frozenset[int]) -> Iterator[Finding]:
    reading = script_rule.reading
    holds_hidden_word = reading.holds_hidden_word("\n".join(line.text for line in lines))
    for line in lines:
        if script_rule.marker.clears(file_lines, marked, line.first, line.last):
            continue
        for event, fact in line_problems(line.text, reading, holds_hidden_word):
            yield Finding(script_rule.rule, name, line.first, fact, script_rule.fix, event=event)
