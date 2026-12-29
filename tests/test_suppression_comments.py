"""The suppression-comment rule: a comment that silences or sets a type checker, or silences coverage or ruff."""

import pytest

from quality import suppression_comments
from quality.report import FindingEvent, Unparsable
from quality.rules import Area, Rule
from tests.support.check import check_result, rule_verdict
from tests.support.door import door_in
from tests.support.git_repositories import RepoBuilder, build_repo_with_source, git

pytestmark = pytest.mark.integration

APP = "src/shop/sign_in.py"

CHANGE_THE_TYPES = (
    "change the code, or reach the untyped member through another typed member, a Protocol or a stub; "
    "pyright: ignore is no way out"
)
SET_IT_ONCE = "change the code, or set a rule that misfits once in the tool's own configuration, beside its reason"
DELETE_IT = (
    "delete the comment, since a type checker's settings stand in [tool.pyright] alone, and change the code a finding then names"
)

TYPE_IGNORE = ("type: ignore silences the type checker", CHANGE_THE_TYPES)
PYRIGHT = ("a pyright: comment sets pyright in the file", DELETE_IT)
MYPY = ("a mypy: comment sets mypy in the file", DELETE_IT)
NO_COVER = ("pragma: no cover silences coverage", SET_IT_ONCE)
NO_BRANCH = ("pragma: no branch silences coverage", SET_IT_ONCE)
RUFF_IGNORE = ("ruff: ignore silences ruff", SET_IT_ONCE)
RUFF_FILE_IGNORE = ("ruff: file-ignore silences ruff", SET_IT_ONCE)
RUFF_DISABLE = ("ruff: disable silences ruff", SET_IT_ONCE)

type Words = tuple[str, str]  # the fact and the fix of a form

SPELLINGS: list[tuple[str, Words]] = [
    ("x = f()  # type: ignore", TYPE_IGNORE),
    ("x = f()  # type:ignore[attr-defined]", TYPE_IGNORE),
    ("x = f()  # why  # type: ignore", TYPE_IGNORE),
    ("# pyright: basic", PYRIGHT),
    ("# pyright: strict, reportMissingImports=false", PYRIGHT),
    ("# pyright: reportUnusedImport=true", PYRIGHT),
    ("#\ufeffpyright: reportAssignmentType=false", PYRIGHT),
    ("# pyright:\x1fignore, reportAssignmentType=false", PYRIGHT),
    ("# mypy: ignore-errors", MYPY),
    ("# mypy:disallow-any-expr=False", MYPY),
    ("if x:  # pragma: no cover", NO_COVER),
    ("if x:  #PRAGMA:NO COVER", NO_COVER),
    ("if x:  # pragma no branch", NO_BRANCH),
    ("import os  # ruff: ignore[F401]", RUFF_IGNORE),
    ("import os  # ruff : ignore[F401]", RUFF_IGNORE),
    ("import os  # ruff\t: ignore[F401]", RUFF_IGNORE),
    ("# ruff: file-ignore[F401]", RUFF_FILE_IGNORE),
    ("# ruff: disable[F401]", RUFF_DISABLE),
]

IGNORED = "x = f()  # type: ignore\n"


def findings(build_repo: RepoBuilder, files: dict[str, str]) -> list[tuple[str, str]]:
    """The location and fact of each finding of the rule over `files`, which it judged."""
    verdict = rule_verdict(build_repo(files), Rule.SUPPRESSION_COMMENT)
    assert verdict.refusal is None
    return [(finding.location, finding.fact) for finding in verdict.findings]


@pytest.mark.parametrize(("line", "form"), SPELLINGS, ids=[line for line, _ in SPELLINGS])
def test_each_spelling_of_a_form_is_a_finding_with_its_fact_and_fix(build_repo: RepoBuilder, line: str, form: Words):
    """SUPPRESS-2, SUPPRESS-3, SUPPRESS-4, SUPPRESS-5."""
    verdict = rule_verdict(build_repo({APP: f"{line}\n"}), Rule.SUPPRESSION_COMMENT)
    assert [(finding.location, finding.event, finding.fact, finding.fix) for finding in verdict.findings] == [
        (f"{APP}:1", FindingEvent.SUPPRESSION, *form)
    ]


def test_every_form_of_the_table_has_a_case():
    """SUPPRESS-3, SUPPRESS-4."""
    assert {form.fact for form in suppression_comments.FORMS} <= {fact for _, (fact, _) in SPELLINGS}


@pytest.mark.parametrize(
    "line",
    [
        pytest.param("# pyright: strict", id="a bare strict"),
        pytest.param("# pyright:strict ", id="a bare strict without a space"),
        pytest.param("# pyright:\xa0strict", id="a bare strict behind a no-break space"),
        pytest.param("# pyright: strict\xa0", id="a bare strict before a no-break space"),
        pytest.param("x = f()  # pyright: ignore[reportUnknownMemberType]", id="a pyright ignore of one report"),
        pytest.param("x = f()  # pyright: ignore", id="a pyright ignore"),
        pytest.param('x = "# type: ignore"', id="a form in a string"),
        pytest.param('x = f"{y} # pragma: no cover"', id="a form in an f-string"),
        pytest.param('x = """\n# mypy: strict\n"""', id="a form in a triple-quoted string"),
        pytest.param("# the type: ignore of the old client is gone", id="prose without its own hash"),
        pytest.param("# ruff: ignored paths", id="ruff prose without a bracket"),
        pytest.param("# ruff: enable[F401]", id="a ruff comment that silences nothing"),
    ],
)
def test_a_line_that_silences_and_sets_nothing_is_clean(build_repo: RepoBuilder, line: str):
    """SUPPRESS-2, SUPPRESS-3, SUPPRESS-4."""
    assert findings(build_repo, {APP: f"{line}\n"}) == []


@pytest.mark.parametrize(
    ("line", "forms"),
    [
        ("x = 1  # type: ignore  # pragma: no cover", [TYPE_IGNORE, NO_COVER]),
        ("x = 1  # type: ignore  # type: ignore", [TYPE_IGNORE]),
    ],
    ids=["two forms", "one form twice"],
)
def test_a_line_has_one_finding_for_each_form_on_it(build_repo: RepoBuilder, line: str, forms: list[Words]):
    """SUPPRESS-5."""
    assert findings(build_repo, {APP: f"{line}\n"}) == [(f"{APP}:1", fact) for fact, _ in forms]


@pytest.mark.parametrize("path", ["src/shop/sign_in.pyi", "tests/fixtures/sample.py"], ids=["a stub", "a fixture"])
def test_a_stub_and_a_fixture_are_judged(build_repo: RepoBuilder, path: str):
    """SUPPRESS-1."""
    assert findings(build_repo, {path: IGNORED}) == [(f"{path}:1", TYPE_IGNORE[0])]


def test_a_link_a_gitlink_an_untracked_file_and_python_without_a_suffix_are_not_judged(build_repo: RepoBuilder):
    """SUPPRESS-1."""
    repo = build_repo({APP: IGNORED, "real.txt": IGNORED, "scripts/run_it": f"#!/usr/bin/env python\n{IGNORED}"})
    (repo / "untracked.py").write_text(IGNORED)
    (repo / "linked.py").symlink_to("real.txt")
    git(repo, "add", "linked.py")
    git(repo, "update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},vendor.py")
    (repo / "vendor.py").mkdir()
    verdict = rule_verdict(repo, Rule.SUPPRESSION_COMMENT)
    assert ([finding.location for finding in verdict.findings], verdict.refusal) == ([f"{APP}:1"], None)


@pytest.mark.parametrize(
    "source",
    [b"x = '\xff'\n", b"x = '''open\n"],
    ids=["a file that cannot be decoded", "an unclosed string"],
)
def test_a_file_whose_comments_cannot_be_read_makes_only_this_rule_unparsable(build_repo: RepoBuilder, source: bytes):
    """SUPPRESS-7."""
    repo = build_repo_with_source(build_repo, {}, APP, source)
    verdicts = check_result(repo, named=[Area.FILES]).verdicts
    refused = {verdict.rule: verdict.refusal for verdict in verdicts if verdict.refusal is not None}
    assert list(refused) == [Rule.SUPPRESSION_COMMENT]
    assert isinstance(refused[Rule.SUPPRESSION_COMMENT], Unparsable)
    assert APP in str(refused[Rule.SUPPRESSION_COMMENT])
    assert door_in(repo, "check", Area.FILES) == 2


def test_an_error_in_a_layout_table_leaves_the_rule_judged(build_repo: RepoBuilder):
    """SUPPRESS-6."""
    repo = build_repo({"quality/config.toml": "layout = 3\n", APP: IGNORED})
    verdicts = {verdict.rule: verdict for verdict in check_result(repo, named=[Area.FILES]).verdicts}
    assert verdicts[Rule.SCRIPT_NAME].refusal is not None
    assert verdicts[Rule.SUPPRESSION_COMMENT].refusal is None
    assert [finding.location for finding in verdicts[Rule.SUPPRESSION_COMMENT].findings] == [f"{APP}:1"]


@pytest.mark.parametrize(
    ("line", "form"),
    [
        ("x = f()  # type: ignore  # noqa", TYPE_IGNORE),
        ("x = f()  # noqa: E501  # type: ignore", TYPE_IGNORE),
        ("import os  # ruff: ignore[F401]  # noqa: F401", RUFF_IGNORE),
    ],
    ids=["noqa behind it", "noqa before it", "noqa behind a ruff form"],
)
def test_another_comment_on_the_line_clears_nothing(build_repo: RepoBuilder, line: str, form: Words):
    """SUPPRESS-6."""
    assert findings(build_repo, {APP: f"{line}\n"}) == [(f"{APP}:1", form[0])]
