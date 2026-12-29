"""The suppression-comment rule: a comment that silences or sets a type checker, or silences coverage, ruff, Svelte's
compiler or shellcheck.

`KINDS` holds what silences a tool in each kind of file. `comments.DIRECTIVES` answers another question, whether a tool reads
a comment at all."""

import re
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass

from quality import comments, process, ratchet
from quality.report import Finding, FindingEvent, RuleResult, Unparsable
from quality.rules import Rule

# pyright trims a comment as JavaScript does, which is Python's \s without U+001C to U+001F and U+0085, and with U+FEFF.
PYRIGHT_BLANKS = r"(?:[^\S\x1c-\x1f\x85]|\ufeff)*"

# What stands before a form in a script: an opener, or the start of a line inside a block comment, then blanks and stars.
OPENED = r"(?:^|//|/\*|<!--)[\s\ufeff/*]*"
COVERAGE_IGNORE = r"(?:istanbul|[cv]8|node:coverage)[\s\ufeff]*ignore[\s\ufeff]*"

CHANGE_THE_TYPES = (
    "change the code, or reach the untyped member through another typed member, a Protocol or a stub; "
    "pyright: ignore is no way out"
)
SET_IT_ONCE = "change the code, or set a rule that misfits once in the tool's own configuration, beside its reason"
DELETE_IT = "delete the comment, since a type checker's settings stand in [tool.pyright] alone, and change the code a finding then names"
CHANGE_THE_CODE = "change the code so that it type-checks"
TYPE_THE_CALL = f"{CHANGE_THE_CODE}; @ts-expect-error stands only in a test file, where a wrong call is the case"


@dataclass(frozen=True)
class Form:
    """A form a tool honours in a comment: `spelled` finds it, its own opener included, so prose that only names it is none."""

    spelled: re.Pattern[str]
    fact: str
    fix: str
    stands_in_tests: bool = False


def _sets(spelled: str, tool: str) -> Form:
    return Form(re.compile(spelled), f"a {tool}: comment sets {tool} in the file", DELETE_IT)


def _coverage(word: str, spelled: str) -> Form:
    pattern = re.compile(rf"#\s*(pragma|PRAGMA)[:\s]?\s*(no|NO)\s*({spelled})")
    return Form(pattern, f"pragma: no {word} silences coverage", SET_IT_ONCE)


def _ruff(word: str) -> Form:
    return Form(re.compile(rf"#\s*ruff\s*:\s*{word}\s*\["), f"ruff: {word} silences ruff", SET_IT_ONCE)


def _typescript(word: str, *, stands_in_tests: bool = False) -> Form:
    pattern = re.compile(rf"{OPENED}@(?i:{word})")
    return Form(pattern, f"@{word} silences the type checker", TYPE_THE_CALL, stands_in_tests)


PYTHON_FORMS = (
    Form(re.compile(r"#\s*type:\s*ignore\b"), "type: ignore silences the type checker", CHANGE_THE_TYPES),
    Form(
        re.compile(rf"#{PYRIGHT_BLANKS}pyright:{PYRIGHT_BLANKS}ignore"),
        "pyright: ignore silences the type checker",
        CHANGE_THE_TYPES,
    ),
    _sets(rf"#{PYRIGHT_BLANKS}pyright:(?!{PYRIGHT_BLANKS}(ignore|strict{PYRIGHT_BLANKS}$))", "pyright"),
    _sets(r"#\s*mypy:", "mypy"),
    _coverage("cover", "cover|COVER"),
    _coverage("branch", "branch|BRANCH"),
    _ruff("ignore"),
    _ruff("file-ignore"),
    _ruff("disable"),
)

# A word has no `\b` behind it where its tool reads a longer one. monocart takes a `stop` or `enable` that closes nothing
# for an opening, and `ignore start` counts anywhere on a line, since the tool reads it there.
SCRIPT_FORMS = (
    _typescript("ts-ignore"),
    _typescript("ts-nocheck"),
    _typescript("ts-expect-error", stands_in_tests=True),
    Form(
        re.compile(
            rf"{OPENED}(?:{COVERAGE_IGNORE}(?:if|else|next|file|stop)|node:coverage[\s\ufeff]*(?:disable|enable))"
            rf"|{COVERAGE_IGNORE}start"
        ),
        "a coverage hint silences coverage",
        SET_IT_ONCE,
    ),
    Form(re.compile(rf"{OPENED}svelte-ignore\b"), "svelte-ignore silences Svelte's compiler", SET_IT_ONCE),
    Form(
        re.compile(rf"{OPENED}@vue-(?:ignore|expect-error|skip)"),
        "a @vue- comment silences the type checker",
        CHANGE_THE_CODE,
    ),
)

SHELL_FORMS = (
    Form(re.compile(r"#\s*shellcheck\s.*\bdisable="), "shellcheck disable silences shellcheck", SET_IT_ONCE),
)

type NumberedTexts = Iterable[tuple[int, str]]


def _python_comments(path: str, content: bytes) -> NumberedTexts:
    try:
        read = comments.python_comments(ratchet.python_text(content))
    except (*ratchet.PARSE_ERRORS, comments.CommentsUnreadable) as error:
        raise Unparsable(f"cannot read the comments of {path} ({error})") from error
    return [(comment.line, comment.text) for comment in read]


def _raw_lines(_path: str, content: bytes) -> NumberedTexts:
    """Every line, a comment or not. A line ends at a line feed alone, and a byte that is no UTF-8 hides no form, since every
    form is ASCII."""
    return enumerate(content.decode("utf-8", "replace").split("\n"), start=1)


@dataclass(frozen=True)
class Kind:
    """The files that end in one of `suffixes`: what reads their comments, and the forms a tool honours in them."""

    suffixes: tuple[str, ...]
    read: Callable[[str, bytes], NumberedTexts]
    forms: tuple[Form, ...]


KINDS = (
    Kind((".py", ".pyi"), _python_comments, PYTHON_FORMS),
    Kind((".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs", ".svelte", ".vue"), _raw_lines, SCRIPT_FORMS),
    Kind((".sh", ".toml", ".yml", ".yaml"), _raw_lines, SHELL_FORMS),
)


def candidates(modes: Mapping[str, str]) -> list[str]:
    """The tracked regular files of every kind."""
    return process.regular_files(modes, tuple(suffix for kind in KINDS for suffix in kind.suffixes))


def check_suppression_comments(contents: Mapping[str, bytes]) -> RuleResult:
    """One finding for each form on each line of `contents`, sorted by path and line; the extent counts the files. A Python
    file that cannot be decoded, or whose comments its tokenizer cannot read, is `Unparsable`."""
    findings = [
        Finding(Rule.SUPPRESSION_COMMENT, path, line, form.fact, form.fix, event=FindingEvent.SUPPRESSION)
        for path in sorted(contents)
        for line, form in _found(path, contents[path])
    ]
    return RuleResult(findings, len(contents), False)


def _found(path: str, content: bytes) -> Iterator[tuple[int, Form]]:
    kind = next(kind for kind in KINDS if path.endswith(kind.suffixes))
    in_test_file = ratchet.area_of(path) is ratchet.Area.TESTS
    forms = [form for form in kind.forms if not (form.stands_in_tests and in_test_file)]
    return ((line, form) for line, text in kind.read(path, content) for form in forms if form.spelled.search(text))
