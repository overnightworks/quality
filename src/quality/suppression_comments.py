"""The suppression-comment rule: a Python comment that silences or sets a type checker, or silences coverage or ruff.

`FORMS` holds what silences a tool. `comments.DIRECTIVES` answers another question, whether a tool reads a comment at all."""

import re
from collections.abc import Mapping
from dataclasses import dataclass

from quality import comments, process, ratchet
from quality.report import Finding, FindingEvent, RuleResult, Unparsable
from quality.rules import Rule

PYTHON_SUFFIXES = (".py", ".pyi")

# pyright trims a comment as JavaScript does, which is Python's \s without U+001C to U+001F and U+0085, and with U+FEFF.
PYRIGHT_BLANKS = r"(?:[^\S\x1c-\x1f\x85]|\ufeff)*"

CHANGE_THE_TYPES = (
    "change the code, or reach the untyped member through another typed member, a Protocol or a stub; "
    "pyright: ignore is no way out"
)
SET_IT_ONCE = "change the code, or set a rule that misfits once in the tool's own configuration, beside its reason"
DELETE_IT = (
    "delete the comment, since a type checker's settings stand in [tool.pyright] alone, and change the code a finding then names"
)


@dataclass(frozen=True)
class Form:
    """A form a tool honours in a comment: `spelled` finds it, its own `#` included, so prose that only names it is none."""

    spelled: re.Pattern[str]
    fact: str
    fix: str


def _sets(spelled: str, tool: str) -> Form:
    return Form(re.compile(spelled), f"a {tool}: comment sets {tool} in the file", DELETE_IT)


def _coverage(word: str, spelled: str) -> Form:
    pattern = re.compile(rf"#\s*(pragma|PRAGMA)[:\s]?\s*(no|NO)\s*({spelled})")
    return Form(pattern, f"pragma: no {word} silences coverage", SET_IT_ONCE)


def _ruff(word: str) -> Form:
    return Form(re.compile(rf"#\s*ruff\s*:\s*{word}\s*\["), f"ruff: {word} silences ruff", SET_IT_ONCE)


FORMS = (
    Form(re.compile(r"#\s*type:\s*ignore\b"), "type: ignore silences the type checker", CHANGE_THE_TYPES),
    _sets(rf"#{PYRIGHT_BLANKS}pyright:(?!{PYRIGHT_BLANKS}(ignore|strict{PYRIGHT_BLANKS}$))", "pyright"),
    _sets(r"#\s*mypy:", "mypy"),
    _coverage("cover", "cover|COVER"),
    _coverage("branch", "branch|BRANCH"),
    _ruff("ignore"),
    _ruff("file-ignore"),
    _ruff("disable"),
)


def candidates(modes: Mapping[str, str]) -> list[str]:
    """The tracked regular Python files, stubs included."""
    return process.regular_files(modes, PYTHON_SUFFIXES)


def check_suppression_comments(contents: Mapping[str, bytes]) -> RuleResult:
    """One finding for each form on each line of `contents`, sorted by path and line; the extent counts the files. A file
    Python cannot decode, or whose comments its tokenizer cannot read, is `Unparsable`."""
    findings = [
        Finding(Rule.SUPPRESSION_COMMENT, path, comment.line, form.fact, form.fix, event=FindingEvent.SUPPRESSION)
        for path in sorted(contents)
        for comment in _comments(path, contents[path])
        for form in FORMS
        if form.spelled.search(comment.text)
    ]
    return RuleResult(findings, len(contents), False)


def _comments(path: str, content: bytes) -> tuple[comments.Comment, ...]:
    try:
        return comments.python_comments(ratchet.python_text(content))
    except (*ratchet.PARSE_ERRORS, comments.CommentsUnreadable) as error:
        raise Unparsable(f"cannot read the comments of {path} ({error})") from error
