"""The suppression-comment rule: a comment that silences or sets a type checker, or silences coverage, ruff, Svelte, Vue or
shellcheck."""

from dataclasses import dataclass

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
DELETE_IT = "delete the comment, since a type checker's settings stand in [tool.pyright] alone, and change the code a finding then names"
CHANGE_THE_CODE = "change the code so that it type-checks"
TYPE_THE_CALL = "change the code so that it type-checks; @ts-expect-error stands only in a test file, where a wrong call is the case"

TYPE_IGNORE = ("type: ignore silences the type checker", CHANGE_THE_TYPES)
PYRIGHT = ("a pyright: comment sets pyright in the file", DELETE_IT)
MYPY = ("a mypy: comment sets mypy in the file", DELETE_IT)
NO_COVER = ("pragma: no cover silences coverage", SET_IT_ONCE)
NO_BRANCH = ("pragma: no branch silences coverage", SET_IT_ONCE)
RUFF_IGNORE = ("ruff: ignore silences ruff", SET_IT_ONCE)
RUFF_FILE_IGNORE = ("ruff: file-ignore silences ruff", SET_IT_ONCE)
RUFF_DISABLE = ("ruff: disable silences ruff", SET_IT_ONCE)
PYRIGHT_IGNORE = ("pyright: ignore silences the type checker", CHANGE_THE_TYPES)
TS_IGNORE = ("@ts-ignore silences the type checker", TYPE_THE_CALL)
TS_NOCHECK = ("@ts-nocheck silences the type checker", TYPE_THE_CALL)
TS_EXPECT_ERROR = ("@ts-expect-error silences the type checker", TYPE_THE_CALL)
COVERAGE_HINT = ("a coverage hint silences coverage", SET_IT_ONCE)
SVELTE_IGNORE = ("svelte-ignore silences Svelte's compiler", SET_IT_ONCE)
VUE_COMMENT = ("a @vue- comment silences the type checker", CHANGE_THE_CODE)
SHELLCHECK_DISABLE = ("shellcheck disable silences shellcheck", SET_IT_ONCE)

type Words = tuple[str, str]  # the fact and the fix of a form


@dataclass(frozen=True)
class Spelling:
    """One way to write a form: the content of the file at `path`, whose `line` carries it."""

    source: str
    form: Words
    path: str = APP
    line: int = 1


def of(path: str, form: Words, *sources: str) -> list[Spelling]:
    return [Spelling(source, form, path) for source in sources]


PYTHON_SPELLINGS: list[tuple[str, Words]] = [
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
    ("x = f()  # pyright: ignore", PYRIGHT_IGNORE),
    ("x = f()  # pyright: ignore[reportUnknownMemberType]", PYRIGHT_IGNORE),
    ("x = f()  #pyright:ignore[reportX]", PYRIGHT_IGNORE),
    ("x = f()  #\ufeffpyright:\ufeffignore", PYRIGHT_IGNORE),
]

SPELLINGS: list[Spelling] = [
    *(Spelling(source, form) for source, form in PYTHON_SPELLINGS),
    *of(
        "src/a.ts",
        TS_IGNORE,
        "// @ts-ignore",
        "//@ts-ignore: why",
        "/// @ts-ignore",
        "/* @ts-ignore */",
        "//\ufeff@ts-ignore",
        "// @ts-ignoreXYZ",
    ),
    Spelling("/* why\n * @ts-ignore */", TS_IGNORE, "src/a.ts", line=2),
    Spelling("/* why\n @ts-ignore */", TS_IGNORE, "src/a.ts", line=2),
    Spelling("const a = <p>{/* @ts-ignore */}</p>", TS_IGNORE, "src/a.tsx"),
    Spelling("// @TS-NoCheck", TS_NOCHECK, "src/a.js"),
    Spelling("// @ts-expect-error", TS_EXPECT_ERROR, "src/a.ts"),
    *of(
        "src/a.ts",
        COVERAGE_HINT,
        "/* istanbul ignore next */",
        "/* c8 ignore file */",
        "/** v8 ignore if */",
        "/* v8 ignore else */",
        "/* v8 ignore next3 */",
        "/* v8 ignorenext */",
        "// v8 ignore nextline",
        "/* v8 ignore stop */",
        "/* v8\ufeffignore\ufeffnext */",
        "/* node:coverage\ufeffdisable */",
    ),
    *of(
        "src/a.mjs",
        COVERAGE_HINT,
        "/* node:coverage disable */",
        "/* node:coverage ignore next 3 */",
        "/* node:coverage enable */",
    ),
    Spelling("<!-- svelte-ignore a11y_media_has_caption -->", SVELTE_IGNORE, "src/A.svelte"),
    Spelling("<!--\nsvelte-ignore a11y_media_has_caption -->", SVELTE_IGNORE, "src/A.svelte", line=2),
    Spelling("<script>\n// svelte-ignore state_referenced_locally", SVELTE_IGNORE, "src/A.svelte", line=2),
    *of(
        "src/A.vue",
        VUE_COMMENT,
        "<!-- @vue-ignore -->",
        "<!--@vue-expect-error: why-->",
        "<!-- @vue-skip -->",
        "<!-- @vue-ignore\u00e9 -->",
    ),
    Spelling("<!--\n@vue-ignore -->", VUE_COMMENT, "src/A.vue", line=2),
    Spelling("<script>\n// @ts-ignore", TS_IGNORE, "src/A.vue", line=2),
    *of(
        "src/a.sh",
        SHELLCHECK_DISABLE,
        "# shellcheck disable=SC2086",
        "#shellcheck shell=bash disable=all",
        "# shellcheck source=x#y disable=SC2086",
        "# shellcheck source='a #b' disable=SC2086",
        "# shellcheck source=a.sh # no disable= here",
    ),
    Spelling('[tasks.a]\nrun = """\n# shellcheck disable=SC2086\n"""', SHELLCHECK_DISABLE, "mise.toml", line=3),
    Spelling("run: |\n  # shellcheck disable=SC2086", SHELLCHECK_DISABLE, "ci.yml", line=2),
]

IGNORED = "x = f()  # type: ignore\n"


def findings(build_repo: RepoBuilder, files: dict[str, str]) -> list[tuple[str, str]]:
    """The location and fact of each finding of the rule over `files`, which it judged."""
    verdict = rule_verdict(build_repo(files), Rule.SUPPRESSION_COMMENT)
    assert verdict.refusal is None
    return [(finding.location, finding.fact) for finding in verdict.findings]


@pytest.mark.parametrize("case", SPELLINGS, ids=[f"{case.path} {case.source}" for case in SPELLINGS])
def test_each_spelling_of_a_form_is_a_finding_with_its_fact_and_fix(build_repo: RepoBuilder, case: Spelling):
    """SUPPRESS-2, SUPPRESS-3, SUPPRESS-4, SUPPRESS-5, SUPPRESS-9, SUPPRESS-10, SUPPRESS-11, SUPPRESS-12, SUPPRESS-13."""
    verdict = rule_verdict(build_repo({case.path: f"{case.source}\n"}), Rule.SUPPRESSION_COMMENT)
    assert [(finding.location, finding.event, finding.fact, finding.fix) for finding in verdict.findings] == [
        (f"{case.path}:{case.line}", FindingEvent.SUPPRESSION, *case.form)
    ]


def test_every_form_of_every_kind_has_a_case():
    """SUPPRESS-3, SUPPRESS-4, SUPPRESS-10, SUPPRESS-11, SUPPRESS-12, SUPPRESS-13."""
    forms = {form.fact for kind in suppression_comments.KINDS for form in kind.forms}
    assert forms <= {case.form[0] for case in SPELLINGS}


@pytest.mark.parametrize(
    "path",
    [f"src/a{suffix}" for suffix in (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs", ".svelte", ".vue")],
)
def test_every_kind_of_script_is_judged(build_repo: RepoBuilder, path: str):
    """SUPPRESS-8."""
    assert findings(build_repo, {path: "// @ts-ignore\n"}) == [(f"{path}:1", TS_IGNORE[0])]


@pytest.mark.parametrize("path", ["a.sh", "a.toml", "a.yml", "a.yaml", ".sh"])
def test_every_file_that_holds_shell_is_judged_even_one_named_as_its_suffix(build_repo: RepoBuilder, path: str):
    """SUPPRESS-8."""
    assert findings(build_repo, {path: "# shellcheck disable=SC2086\n"}) == [(f"{path}:1", SHELLCHECK_DISABLE[0])]


@pytest.mark.parametrize(
    ("path", "line", "forms"),
    [
        ("src/a.test.ts", "// @ts-expect-error", []),
        ("tests/a.ts", "// @ts-expect-error", []),
        ("src/a.test.ts", "// @ts-ignore", [TS_IGNORE]),
        ("tests/a.ts", "// @ts-nocheck", [TS_NOCHECK]),
    ],
    ids=["expect-error by name", "expect-error by folder", "ignore in a test file", "nocheck in a test folder"],
)
def test_only_ts_expect_error_stands_in_a_test_file(build_repo: RepoBuilder, path: str, line: str, forms: list[Words]):
    """SUPPRESS-10."""
    assert findings(build_repo, {path: f"{line}\n"}) == [(f"{path}:1", fact) for fact, _ in forms]


@pytest.mark.parametrize(
    ("path", "line"),
    [
        ("src/a.ts", "/* why v8 ignore start */"),
        ("src/a.ts", 'const s = "v8 ignore start"'),
        ("src/a.ts", 'const s = "// @ts-ignore"'),
        ("src/a.ts", "const s = `\n// @ts-ignore`"),
    ],
    ids=["start in prose", "start in a string", "an opener in a string", "a line of a template string"],
)
def test_text_that_is_no_comment_counts_too(build_repo: RepoBuilder, path: str, line: str):
    """SUPPRESS-11, SUPPRESS-14."""
    assert len(findings(build_repo, {path: f"{line}\n"})) == 1


@pytest.mark.parametrize(
    ("path", "line"),
    [
        pytest.param(APP, "# pyright: strict", id="a bare strict"),
        pytest.param(APP, "# pyright:strict ", id="a bare strict without a space"),
        pytest.param(APP, "# pyright:\xa0strict", id="a bare strict behind a no-break space"),
        pytest.param(APP, "# pyright: strict\xa0", id="a bare strict before a no-break space"),
        pytest.param(APP, 'x = "# type: ignore"', id="a form in a string"),
        pytest.param(APP, 'x = f"{y} # pragma: no cover"', id="a form in an f-string"),
        pytest.param(APP, 'x = """\n# mypy: strict\n"""', id="a form in a triple-quoted string"),
        pytest.param(APP, "# the type: ignore of the old client is gone", id="prose without its own hash"),
        pytest.param(APP, "# the pyright: ignore of the old client is gone", id="pyright prose without its own hash"),
        pytest.param(APP, "# ruff: ignored paths", id="ruff prose without a bracket"),
        pytest.param(APP, "# ruff: enable[F401]", id="a ruff comment that silences nothing"),
        pytest.param("src/a.ts", "// @ts-check", id="a ts comment that silences nothing"),
        pytest.param("src/a.ts", "// v8 disables inlining here", id="v8 prose"),
        pytest.param("src/a.ts", "// the @ts-ignore of the old client is gone", id="ts-ignore prose"),
        pytest.param("src/a.ts", "// no @ts-nocheck here", id="ts-nocheck prose"),
        pytest.param("src/a.ts", "// no @ts-expect-error here", id="ts-expect-error prose"),
        pytest.param("src/a.ts", "// why v8 ignore next", id="coverage hint prose"),
        pytest.param("src/a.ts", "// why node:coverage disable", id="node coverage prose"),
        pytest.param("src/A.svelte", "<!-- why svelte-ignore x -->", id="svelte-ignore prose"),
        pytest.param("src/A.svelte", "<!-- svelte-ignored -->", id="a word that only starts like svelte-ignore"),
        pytest.param("src/A.vue", "<!-- why @vue-ignore -->", id="vue prose"),
        pytest.param("src/a.ts", "// eslint-disable-next-line", id="eslint"),
        pytest.param("src/a.ts", "// NOSONAR", id="sonar"),
        pytest.param("src/a.ts", "// prettier-ignore", id="a formatter"),
        pytest.param("src/a.ts", "import(/* @vite-ignore */ x)", id="a warning of vite"),
        pytest.param("src/a.ts", "/* istanbul\n   ignore next */", id="a hint split over two lines"),
        pytest.param("src/A.vue", "<!-- @strictTemplates false -->", id="a vue compiler option"),
        pytest.param("src/a.sh", "# shellcheck source=scripts/a.sh", id="a shellcheck source"),
        pytest.param("src/a.sh", "# shellcheck shell=sh", id="a shellcheck shell"),
        pytest.param("src/a.sh", "# see shellcheck disable=SC2086", id="shellcheck prose"),
        pytest.param("a.yml", "# zizmor: ignore[x]", id="zizmor"),
        pytest.param("a.toml", "# gitleaks:allow", id="gitleaks"),
        pytest.param("src/a.css", "/* stylelint-disable */", id="a stylesheet"),
        pytest.param(
            "a.md",
            "// @ts-ignore\n<!-- svelte-ignore x -->\n# shellcheck disable=SC2086",
            id="a document",
        ),
        pytest.param("src/empty.ts", "", id="an empty script"),
    ],
)
def test_a_line_that_silences_and_sets_nothing_is_clean(build_repo: RepoBuilder, path: str, line: str):
    """SUPPRESS-2, SUPPRESS-3, SUPPRESS-4, SUPPRESS-8 to SUPPRESS-13."""
    assert findings(build_repo, {path: f"{line}\n"}) == []


@pytest.mark.parametrize(
    ("path", "line"),
    [
        (APP, "x = 1  # // @ts-ignore"),
        ("src/a.ts", "# shellcheck disable=SC2086"),
        ("src/a.ts", "// # type: ignore"),
        ("src/a.sh", "# type: ignore"),
        ("src/a.sh", "# // @ts-ignore"),
    ],
    ids=["ts in python", "shell in a script", "python in a script", "python in shell", "ts in shell"],
)
def test_a_form_counts_only_in_files_of_its_own_kind(build_repo: RepoBuilder, path: str, line: str):
    """SUPPRESS-8."""
    assert findings(build_repo, {path: f"{line}\n"}) == []


@pytest.mark.parametrize(
    ("source", "line"),
    [
        (b"const a = '\xff';\n// @ts-ignore\n", 2),
        (b"a();\x0cb();\n// @ts-ignore\n", 2),
        (b"a();\r\n// @ts-ignore\r\n", 2),
        (b"const s = 'open\n// @ts-ignore\n", 2),
    ],
    ids=["a byte that is no UTF-8", "below a form feed", "CRLF", "below an unclosed string"],
)
def test_a_script_is_read_line_by_line_and_never_refused(build_repo: RepoBuilder, source: bytes, line: int):
    """SUPPRESS-9."""
    repo = build_repo_with_source(build_repo, {}, "src/a.ts", source)
    verdict = rule_verdict(repo, Rule.SUPPRESSION_COMMENT)
    assert ([finding.location for finding in verdict.findings], verdict.refusal) == ([f"src/a.ts:{line}"], None)


@pytest.mark.parametrize(
    ("path", "line", "forms"),
    [
        (APP, "x = 1  # type: ignore  # pragma: no cover", [TYPE_IGNORE, NO_COVER]),
        (APP, "x = 1  # type: ignore  # type: ignore", [TYPE_IGNORE]),
        ("src/a.ts", "/* v8 ignore next */ // @ts-ignore", [TS_IGNORE, COVERAGE_HINT]),
    ],
    ids=["two forms", "one form twice", "two forms of a script"],
)
def test_a_line_has_one_finding_for_each_form_on_it(build_repo: RepoBuilder, path: str, line: str, forms: list[Words]):
    """SUPPRESS-5."""
    assert findings(build_repo, {path: f"{line}\n"}) == [(f"{path}:1", fact) for fact, _ in forms]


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
