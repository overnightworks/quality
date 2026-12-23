"""The `logging` rule: a repository whose root `pyproject.toml` declares `overnightworks-logline` has each tracked Python file
that is no test file judged by logline's own checker, and each rule it reports is one finding."""

from collections.abc import Mapping
from pathlib import Path, PurePosixPath

from logline import check as logline_check
from packaging.utils import canonicalize_name

from quality import catalog_rules
from quality.ratchet import Language
from quality.report import Finding, FindingEvent, RuleResult, Unparsable
from quality.rules import Rule

LOGLINE_DISTRIBUTION = "overnightworks-logline"
FIX = 'rewrite the line as logline\'s docs/logging-standard.md says under "The check\'s rules"'


def declares_logline(root: Path, tracked: list[str]) -> bool:
    """Whether a dependency list of the tracked root `pyproject.toml` names `overnightworks-logline`."""
    pyproject = catalog_rules.read_root_pyproject(root, tracked)
    return pyproject is not None and any(
        canonicalize_name(requirement.name) == LOGLINE_DISTRIBUTION for requirement in pyproject.requirements
    )


def check_logging(texts: Mapping[str, str]) -> RuleResult:
    """The findings of every file in `texts`, the text as Python reads it, that is no test file, by path and in source order; the extent is the files judged."""
    judged = sorted(name for name in texts if not Language.PYTHON.is_test_file(PurePosixPath(name)))
    return RuleResult([found for name in judged for found in _findings(name, texts[name])], len(judged), False)


def _findings(name: str, text: str) -> list[Finding]:
    try:
        findings = logline_check.check(text, PurePosixPath(name))
    except (SyntaxError, RecursionError) as error:
        raise Unparsable(f"logline cannot read {name} ({type(error).__name__})") from error
    return [
        Finding(Rule.LOGGING, name, finding.line, finding.rule.value, FIX, event=FindingEvent.LOG_RULE) for finding in findings
    ]
