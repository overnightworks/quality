"""What `type-check` decides: the form of each `[tool.pyright]` table, the files it covers and the lock that pins pyright."""

import itertools
from collections.abc import Callable

import pytest

from quality.report import FindingEvent
from quality.rules import Area, Rule, Switch
from tests.support.check import area_finding_rows, check_streams, refusals, rule_findings, rule_verdict
from tests.support.git_repositories import make_repo
from tests.support.layout import in_index
from tests.support.uv_locks import lock_of

pytestmark = pytest.mark.integration

RULE = Rule.TYPE_CHECK
PYPROJECT = "pyproject.toml"
UV_LOCK = "uv.lock"
PNPM_LOCK = "pnpm-lock.yaml"
FIX = "follow Type checking in overnightworks/quality docs/proof.md"
SKIPS = "pyright skips it although [tool.pyright] covers it"
READS_INSTEAD = "pyright reads it instead of [tool.pyright]"
NO_FILE = "[tool.pyright] checks no tracked file"
NO_LOCK = "no lock holds pyright"
NOT_ENTRIES = "[tool.pyright] executionEnvironments is not a list of entries"
HOLDING_PYRIGHT = lock_of({"pyright": 'registry = "https://pypi.org/simple"'})
WITHOUT_PYRIGHT = lock_of({"ruff": 'registry = "https://pypi.org/simple"'})
# pnpm writes two YAML documents into one lock file.
PNPM_DOCUMENTS = (
    "---\nlockfileVersion: '9.0'\n\nimporters:\n  .:\n    packageManagerDependencies: {}\n"
    "---\nlockfileVersion: '9.0'\n\nimporters:\n  .:\n    devDependencies:\n      pyright:\n        version: 1.1.414\n\n"
    "packages:\n\n  pyright@1.1.414:\n    resolution: {integrity: sha512-x}\n\nsnapshots:\n\n  pyright@1.1.414: {}\n"
)
PNPM_OVERRIDE_ONLY = "lockfileVersion: '9.0'\n\noverrides:\n  pyright@1.1.400: 1.1.414\n"
SOURCES = {"src/shop/__init__.py": "", "src/shop/a.py": ""}

type Row = tuple[str, int | None, FindingEvent, str]
type Judging = Callable[[dict[str, str]], list[Row]]


def table(*lines: str) -> str:
    """A pyproject whose pyright table, its heading on line 1, holds `lines`."""
    return "".join(f"{line}\n" for line in ("[tool.pyright]", *lines))


GREEN_TABLE = table('typeCheckingMode = "strict"', 'include = ["src"]')


def shop(*lines: str, **files: str) -> dict[str, str]:
    """A repository with a lock that holds pyright and a table over `src/`, of `lines` in place of the clean ones."""
    project = table(*lines) if lines else GREEN_TABLE
    return {PYPROJECT: project, UV_LOCK: HOLDING_PYRIGHT, **SOURCES, **files}


@pytest.fixture
def rows(tmp_path) -> Judging:
    """The rule's findings over a repository of its own for each call, so a twin and its edit never share a tree."""
    made = itertools.count()

    def judged(files: dict[str, str]) -> list[Row]:
        directory = tmp_path / str(next(made))
        directory.mkdir()
        found = rule_findings(make_repo(directory, files), RULE)
        assert {finding.fix for finding in found} <= {FIX}
        return [(finding.path, finding.line, finding.event, finding.fact) for finding in found]

    return judged


def invalid(fact: str, line: int | None = 1, path: str = PYPROJECT) -> Row:
    return (path, line, FindingEvent.INVALID, fact)


def not_listed(key: str, line: int) -> Row:
    return invalid(f"[tool.pyright] {key} is not one the standard lists", line)


def test_the_rule_stands_in_the_code_area_and_counts_the_files_its_tables_check(build_repo):
    """TYPECHECK-1: a clean table is judged in the `code` area, and the extent counts the files it checks."""
    verdict = rule_verdict(build_repo(shop()), RULE)
    assert (RULE.area, RULE.release.switch) == (Area.CODE, Switch.ALWAYS)
    assert (verdict.findings, verdict.refusal, verdict.extent) == ((), None, len(SOURCES))


def test_each_projects_table_is_judged_on_its_own(rows):
    """TYPECHECK-1: the table of every Python project is judged."""
    files = shop(**{"sub/pyproject.toml": table("ignore = []"), "sub/x.py": ""})
    assert rows(files) == [("sub/pyproject.toml", 2, FindingEvent.INVALID, "[tool.pyright] ignore is not one the standard lists")]


def test_a_repository_without_a_table_has_only_the_other_files_finding(rows):
    """TYPECHECK-1, TYPECHECK-13: without a table, only a tracked `pyrightconfig.json` is a finding, and no lock is asked for."""
    files = {PYPROJECT: "[project]\nname = 'shop'\n", "pyrightconfig.json": "{}\n", **SOURCES}
    assert rows(files) == [invalid(READS_INSTEAD, None, "pyrightconfig.json")]


def left_out(entry: str, count: int, line: int = 3) -> Row:
    return invalid(f'exclude "{entry}" leaves {count} Python files unchecked', line)


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        pytest.param(('include = ["../checkout/src"]',), [], id="include out of the repository and back in"),
        pytest.param(('include = [".."]',), [], id="include of a folder that holds the repository"),
        pytest.param(('include = ["../other"]',), [invalid(NO_FILE)], id="include beside the repository"),
        pytest.param(
            ('include = ["src"]', 'exclude = ["../checkout/src"]'),
            [invalid(NO_FILE), left_out("../checkout/src", 2)],
            id="exclude out of the repository and back in",
        ),
        pytest.param(
            ('include = ["src"]', 'exclude = [".."]'),
            [invalid(NO_FILE), left_out("..", 2)],
            id="exclude of a folder that holds the repository",
        ),
    ],
)
def test_an_entry_that_leaves_the_repository_covers_what_it_covers_on_disk(tmp_path, lines, expected):
    """TYPECHECK-2, TYPECHECK-11, TYPECHECK-12: an entry is read from the table's folder on disk, as pyright reads it."""
    directory = tmp_path / "checkout"
    directory.mkdir()
    found = rule_findings(make_repo(directory, shop(*lines)), RULE)
    assert [(finding.path, finding.line, finding.event, finding.fact) for finding in found] == expected


def test_a_submodule_that_marks_an_environment_takes_its_folder_out(build_repo):
    """TYPECHECK-4, TYPECHECK-5: a submodule checked out as `conda-meta` marks its folder like any other."""
    repo = build_repo(shop())
    (repo / "src/conda-meta").mkdir()
    in_index(repo, "update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},src/conda-meta")
    assert [(found.path, found.fact) for found in rule_findings(repo, RULE)] == [(PYPROJECT, NO_FILE), ("src/conda-meta", SKIPS)]


OTHER_TABLE = {"src/other/pyproject.toml": table('include = ["."]'), "src/other/x.py": ""}
EXCLUDING = ('typeCheckingMode = "strict"', 'include = ["src"]', 'exclude = ["src/other"]')
HIDDEN = {"src/.x/a.py": ""}


def test_a_skipped_folder_is_one_finding_however_many_files_and_tables_it_holds(rows):
    """TYPECHECK-5: one finding at the marker, else at the skipped folder or file, once for each."""
    files = shop(**{
        "src/shop/pyvenv.cfg": "",
        "src/shop/b.py": "",
        "src/ok.py": "",
        "src/.h/a.py": "",
        "src/.h/b.py": "",
        "src/pyproject.toml": table('include = ["."]'),
    })
    assert rows(files) == [invalid(SKIPS, None, "src/.h"), invalid(SKIPS, None, "src/shop/pyvenv.cfg")]


@pytest.mark.parametrize(
    ("twin", "lines", "expected"),
    [
        pytest.param((), ("ignore = []",), [not_listed("ignore", 3)], id="a key off the list"),
        pytest.param((), ('"ignore" = []',), [not_listed("ignore", 3)], id="a quoted key off the list"),
        pytest.param(
            ("exclude = [", '  "ignore.py",', "]"),
            ("exclude = [", '  "ignore.py",', "]", "ignore = []"),
            [not_listed("ignore", 6)],
            id="a key below a list element that starts with its name",
        ),
        pytest.param(
            ('reportPrivateUsage = "error"',),
            ('reportPrivateUsage = "warning"',),
            [invalid('[tool.pyright] reportPrivateUsage is not "error"', 3)],
            id="a report that is not an error",
        ),
        pytest.param((), ('strict = ["src"]',), [], id="strict is allowed"),
        pytest.param(
            (),
            (
                'extraPaths = ["lib"]',
                'stubPath = "stubs"',
                'venvPath = "."',
                'venv = ".venv"',
                'pythonVersion = "3.13"',
                'pythonPlatform = "Linux"',
            ),
            [],
            id="the keys that say where files, interpreter and stubs are",
        ),
        pytest.param(
            ('executionEnvironments = [{ root = "src" }]',),
            ('executionEnvironments = [{ root = "src", reportPrivateUsage = "error" }]',),
            [not_listed("executionEnvironments.reportPrivateUsage", 3)],
            id="a report key in an environment",
        ),
        pytest.param((), ('executionEnvironments = [{ root = "src", extraPaths = ["lib"] }]',), [], id="root and extraPaths are allowed"),
        pytest.param(
            ('executionEnvironments = [{ root = "src" }]',),
            ('executionEnvironments = { root = "src" }',),
            [invalid(NOT_ENTRIES, 3)],
            id="environments that are no list",
        ),
        pytest.param(
            ('executionEnvironments = [{ root = "src" }]',),
            ('executionEnvironments = ["src"]',),
            [invalid(NOT_ENTRIES, 3)],
            id="environments whose entries are no tables",
        ),
    ],
)
def test_a_table_holds_only_the_keys_and_reports_the_standard_lists(rows, twin, lines, expected):
    """TYPECHECK-6, TYPECHECK-7, TYPECHECK-8: the keys, the report values and the entries of the environments."""
    assert rows(shop('include = ["src"]', *twin)) == []
    assert rows(shop('include = ["src"]', *lines)) == expected


def test_a_bad_key_stands_at_its_line_under_its_heading(rows):
    """TYPECHECK-6, TYPECHECK-8: a key of an environment's own heading stands at its line, a subtable at its heading."""
    files = shop(
        'include = ["src"]',
        "[[tool.pyright.executionEnvironments]]",
        'root = "src"',
        'venv = "x"',
        "[tool.pyright.defineConstant]",
        "DEBUG = true",
    )
    assert rows(files) == [not_listed("executionEnvironments.venv", 5), not_listed("defineConstant", 6)]


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        pytest.param(
            ("executionEnvironments = [", '  { root = "src" },', '  { root = "tests", venv = "x" },', "]"),
            [not_listed("executionEnvironments.venv", 5)],
            id="a key inside the inline value",
        ),
        pytest.param(
            ("executionEnvironments = [", '  { root = "src" },', '  { root = "tests", defineConstant."a b" = 1 },', "]"),
            [not_listed("executionEnvironments.defineConstant", 5)],
            id="a dotted key with a quoted part inside the inline value",
        ),
        pytest.param(
            ("executionEnvironments = [", '  { root = "src", "ven\\u0076" = "x" },', "]"),
            [not_listed("executionEnvironments.venv", 3)],
            id="a key the inline value does not show",
        ),
        pytest.param(
            (
                "executionEnvironments = [",
                '  { root = "src", extraPaths = ["venv.d"] },',
                '  { root = "tests", "ven\\u0076" = "x" },',
                "]",
                "[tool.other]",
                'venv = "x"',
            ),
            [not_listed("executionEnvironments.venv", 3)],
            id="a key the inline value does not show, beside lines that hold its name",
        ),
        pytest.param(
            (
                "executionEnvironments = [",
                '  { root = "src\u2028" },',
                '  { root = "tests", venv = "x" },',
                "]",
            ),
            [not_listed("executionEnvironments.venv", 5)],
            id="a key inside an inline value behind a line separator in a string",
        ),
        pytest.param(
            ('stubPath = "lib\u2028"', 'executionEnvironments = [{ root = "tests", venv = "x" }]'),
            [not_listed("executionEnvironments.venv", 4)],
            id="environments assigned behind a line separator in a string",
        ),
        pytest.param(
            ("executionEnvironments = [", '  { root = "src" },  # venv = "y"', '  { root = "a#b", venv = "x" },', "]"),
            [not_listed("executionEnvironments.venv", 5)],
            id="a key behind a number sign in a string, past a comment that holds it",
        ),
        pytest.param(
            ("executionEnvironments = [", '''  { root = """''', '''a#b""", venv = "x" },''', "]"),
            [not_listed("executionEnvironments.venv", 5)],
            id="a key behind a number sign in a string over two lines",
        ),
        pytest.param(
            ("executionEnvironments = [", '  { root = "venv = 1" },', '  { root = "a", venv = "x" },', "]"),
            [not_listed("executionEnvironments.venv", 5)],
            id="a key behind a string that holds its assignment",
        ),
        pytest.param(
            (
                "executionEnvironments = [\r",
                '  { root = "src", "ven\\u0076" = "x" },\r',
                "]\r",
                "[tool.other]\r",
                'venv = "x"\r',
            ),
            [not_listed("executionEnvironments.venv", 3)],
            id="a key the inline value does not show, in lines that end as CRLF",
        ),
        pytest.param(
            ('stubPath = """', "executionEnvironments = ", '"""', 'executionEnvironments = [{ root = "tests", venv = "x" }]'),
            [not_listed("executionEnvironments.venv", 6)],
            id="environments named first by a line inside an earlier string",
        ),
        pytest.param(
            ("[[tool.pyright.executionEnvironments]]", 'root = "src"', "[tool.pyright.executionEnvironments.defineConstant]", "A = 1"),
            [not_listed("executionEnvironments.defineConstant", 5)],
            id="a subtable of an environment",
        ),
        pytest.param(
            ("[tool.pyright.executionEnvironments]", 'root = "src"'),
            [invalid(NOT_ENTRIES, 3)],
            id="environments that are one subtable",
        ),
    ],
)
def test_a_bad_environment_stands_at_the_line_that_shows_it(rows, lines, expected):
    """TYPECHECK-6, TYPECHECK-8: the key's line, else the line that assigns the environments, else the subtable's heading."""
    assert rows(shop('include = ["src"]', *lines)) == expected


def not_paths(key: str) -> Row:
    return invalid(f"[tool.pyright] {key} is not a list of relative paths without a pattern", 2)


NOT_A_MODE = invalid("[tool.pyright] typeCheckingMode is not strict, standard or basic", 2)


@pytest.mark.parametrize(
    ("twin", "line", "expected"),
    [
        pytest.param('include = ["src"]', 'include = "lib"', [not_paths("include")], id="a string"),
        pytest.param('strict = ["src"]', 'strict = ["src/*"]', [not_paths("strict")], id="a pattern"),
        pytest.param('strict = ["src"]', 'strict = ["sr?"]', [not_paths("strict")], id="a pattern of one character"),
        pytest.param('include = ["src/shop"]', "include = ['src\\shop']", [not_paths("include")], id="a backslash"),
        pytest.param('include = ["src"]', 'include = ["/src"]', [not_paths("include")], id="an absolute path"),
        pytest.param('include = ["src"]', 'include = ["a:/../src"]', [not_paths("include")], id="a drive prefix"),
        pytest.param('typeCheckingMode = "strict"', 'typeCheckingMode = "Strict"', [NOT_A_MODE], id="the mode Strict"),
        pytest.param('typeCheckingMode = "basic"', 'typeCheckingMode = "off"', [NOT_A_MODE], id="the mode off"),
    ],
)
def test_a_value_pyright_would_skip_or_misread_is_refused_and_counts_as_absent(rows, twin, line, expected):
    """TYPECHECK-9, TYPECHECK-10, TYPECHECK-17: a path list or mode of the wrong form is one finding, and no other finding reads it."""
    assert rows(shop(twin)) == []
    assert rows(shop(line)) == expected


@pytest.mark.parametrize(
    ("twin", "files", "expected"),
    [
        pytest.param(
            shop(*EXCLUDING, **OTHER_TABLE),
            shop(*EXCLUDING, **{"src/other/x.py": ""}),
            [invalid('exclude "src/other" leaves 1 Python files unchecked', 4)],
            id="the other table checks the excluded file",
        ),
        pytest.param(
            shop(**HIDDEN, **{"tools/pyproject.toml": table('include = ["../src"]')}),
            shop(**HIDDEN),
            [invalid(SKIPS, None, "src/.x")],
            id="the other table checks the skipped file",
        ),
        pytest.param(
            shop('include = ["src"]', 'exclude = ["src/shop/old"]'),
            shop('include = ["src"]', 'exclude = ["src/shop/old"]', **{"src/shop/old/a.py": "", "src/shop/old/b.pyi": ""}),
            [invalid('exclude "src/shop/old" leaves 2 Python files unchecked', 3)],
            id="an exclusion hole",
        ),
    ],
)
def test_a_file_left_out_is_a_finding_only_where_no_other_table_checks_it(rows, twin, files, expected):
    """TYPECHECK-5, TYPECHECK-11: a skipped or excluded file counts only where no other table checks it."""
    assert rows(twin) == []
    assert rows(files) == expected


@pytest.mark.parametrize(
    ("include", "expected"),
    [
        pytest.param('["gone"]', [invalid(NO_FILE)], id="an empty table"),
        pytest.param('["src", "gone"]', [], id="a stale entry beside a live one"),
    ],
)
def test_only_a_table_that_checks_no_tracked_file_is_a_finding(rows, include, expected):
    """TYPECHECK-12: an entry whose files are gone, beside one that holds a file, is no finding."""
    assert rows(shop('include = ["src"]')) == []
    assert rows(shop(f"include = {include}")) == expected


@pytest.mark.parametrize(
    ("files", "added"),
    [
        pytest.param(shop(), "pyrightconfig.json", id="beside a table"),
        pytest.param({PYPROJECT: "", **SOURCES}, "sub/pyrightconfig.json", id="without a table"),
    ],
)
def test_a_tracked_pyrightconfig_is_a_finding_with_or_without_a_table(rows, files, added):
    """TYPECHECK-1, TYPECHECK-13: pyright reads a `pyrightconfig.json` instead of the table."""
    assert rows(files) == []
    assert rows({**files, added: "{}\n"}) == [invalid(READS_INSTEAD, None, added)]


@pytest.mark.parametrize(
    ("locks", "expected"),
    [
        pytest.param({UV_LOCK: HOLDING_PYRIGHT}, [], id="uv.lock"),
        pytest.param({f"frontend/{PNPM_LOCK}": PNPM_DOCUMENTS}, [], id="a nested pnpm-lock.yaml with pnpm's two documents"),
        pytest.param(
            {PNPM_LOCK: PNPM_OVERRIDE_ONLY, UV_LOCK: WITHOUT_PYRIGHT},
            [(PYPROJECT, 1, FindingEvent.UNPINNED, NO_LOCK)],
            id="pyright only under overrides",
        ),
        pytest.param({}, [(PYPROJECT, 1, FindingEvent.UNPINNED, NO_LOCK)], id="no lock"),
    ],
)
def test_a_table_needs_a_lock_that_holds_pyright(rows, locks, expected):
    """TYPECHECK-14, TYPECHECK-15: a table without a tracked lock that holds pyright is one unpinned finding at the first table."""
    files = {PYPROJECT: GREEN_TABLE, "sub/pyproject.toml": table('include = ["."]'), "sub/x.py": "", **SOURCES, **locks}
    assert rows(files) == expected


@pytest.mark.parametrize(
    ("files", "refused"),
    [
        pytest.param(shop(**{PYPROJECT: "[tool\n"}), "pyproject.toml is not UTF-8 TOML", id="an unreadable pyproject.toml"),
        pytest.param(shop(**{UV_LOCK: "[[package\n"}), "uv.lock is not UTF-8 TOML", id="an unreadable lock"),
    ],
)
def test_a_pyproject_or_lock_that_cannot_be_read_cannot_be_judged(build_repo, files, refused):
    """TYPECHECK-17: the refusal names the file."""
    repo = build_repo(files)
    assert refused in refusals(repo)[RULE]


def test_without_a_table_no_lock_is_read(build_repo):
    """TYPECHECK-17: an unreadable lock is no refusal where no table needs a pin."""
    verdict = rule_verdict(build_repo({PYPROJECT: "", UV_LOCK: "[[package\n", **SOURCES}), RULE)
    assert (verdict.findings, verdict.refusal) == ((), None)


def test_no_comment_clears_a_finding(build_repo, capsys):
    """TYPECHECK-16, TYPECHECK-18: the door prints the finding with its fix, though a comment on the key's line asks to be ignored."""
    repo = build_repo(shop('include = ["src"]', "ignore = []  # quality: ignore type-check  # noqa"))
    code, out, _ = check_streams(capsys, repo)
    printed = [(location, row.fix) for location, row in area_finding_rows(out, Area.CODE)]
    assert (code, printed) == (1, [(f"{PYPROJECT}:3", FIX)])
