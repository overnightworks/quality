"""The test-layout rule: what may lie under a Python project's `tests/`."""

import pytest

from quality.output import FIX_LABEL
from quality.report import FindingEvent
from quality.rules import Rule
from tests.support.check import check_output, refusals, rows_of, rule_findings
from tests.support.layout import CONFIG, GUIDANCE, assert_row_is_kind, declaring, in_index, red
from tests.support.merge import ONE_JOB

pytestmark = pytest.mark.integration

RULE = Rule.TEST_LAYOUT
ROOT_PROJECT = {**GUIDANCE, "pyproject.toml": "", "src/p/cli.py": "use(1)\n"}


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ({"tests/test_cli.py": "", "tests/conftest.py": "", "tests/support/x.py": ""}, []),
        ({"tests/advisory_support.py": "", "tests/support/advisories.py": ""}, ["tests/advisory_support.py"]),
        ({"tests/data/x.yml": "", "tests/fixtures/x.yml": "", "tests/a/fixtures/x.json": ""}, ["tests/data/x.yml"]),
        ({"tests/e2e/flow/helper.py": "", "tests/e2e/data.json": "", "tests/x/e2e/helper.py": ""}, ["tests/x/e2e/helper.py"]),
        ({"tests/conftest.py": "", "tests/api/conftest.py": ""}, []),
        ({"tests/foo.test.mjs": "", "tests/check.sh": ""}, ["tests/check.sh", "tests/foo.test.mjs"]),
        ({"tests/test_cli.py": "", "tests/fixtures/test_x.py": ""}, []),
        ({"tests/Support/x.py": ""}, ["tests/Support/x.py"]),
    ],
    ids=["clean", "helper beside tests", "data folder", "e2e only at the top", "conftest at any depth",
         "other languages", "a test file", "exact case"],
)
def test_only_tests_conftests_helpers_and_top_level_e2e_may_lie_under_tests(build_repo, files, expected):
    """LAYOUT-5, LAYOUT-9: tests, conftests, support/fixtures at any depth and top-level e2e pass; case counts."""
    assert red(build_repo({**ROOT_PROJECT, **files}), RULE) == expected


@pytest.mark.parametrize(
    ("init_files", "expected"),
    [
        (["tests/__init__.py", "tests/support/__init__.py", "tests/e2e/__init__.py", "tests/e2e/support/__init__.py"],
         ["tests/__init__.py", "tests/e2e/__init__.py", "tests/e2e/support/__init__.py", "tests/support/__init__.py"]),
        (["tests/fixtures/pkg/__init__.py", "tests/support/fixtures/__init__.py"], []),
    ],
    ids=["red anywhere", "data inside fixtures"],
)
def test_an_init_file_under_tests_is_red_unless_it_is_fixture_data(build_repo, init_files, expected):
    """LAYOUT-6, LAYOUT-7: an __init__.py under tests/ is a stray finding, except as fixture data."""
    repo = build_repo({**ROOT_PROJECT, **dict.fromkeys(init_files, "")})
    assert red(repo, RULE) == expected
    assert {finding.event for finding in rule_findings(repo, RULE)} == ({FindingEvent.STRAY} if expected else set())


def test_an_init_file_and_a_stray_helper_are_strays_with_a_fix_line_each(build_repo, capsys):
    """LAYOUT-7, LAYOUT-10, ROW-3, ROW-7, ROW-14: an __init__.py and a stray helper are two stray rows, each with its
    own fix line."""
    repo = build_repo({**ROOT_PROJECT, "tests/__init__.py": "", "tests/helpers.py": ""})
    code, output = check_output(capsys, repo)
    init, helper = rule_findings(repo, RULE)
    assert_row_is_kind(output, init, FindingEvent.STRAY)
    rows = [row for finding in (init, helper) for row in rows_of(output, finding)]
    assert (code, [finding.event for finding in (init, helper)]) == (1, [FindingEvent.STRAY] * 2)
    assert ([row.fix_follows for row in rows], sum(output.count(f" {FIX_LABEL} {finding.fix}") for finding in (init, helper))) == ([True, True], 2)
    assert init.fix != helper.fix


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ({"pyproject.toml": "", "tests/helpers.py": ""}, []),
        ({"tests/helpers.py": "", "src/p/x.py": ""}, []),
        ({"pyproject.toml": "", "src/static/logo.svg": "", "tests/helpers.py": ""}, []),
        ({"pyproject.toml": "", "src/p/x.py": "", "tests/helpers.py": ""}, ["tests/helpers.py"]),
        ({"pyproject.toml": "[tool.x]\n", "src/p/deep/x.py": "", "tests/helpers.py": ""}, ["tests/helpers.py"]),
        ({"m/pyproject.toml": "", "m/src/p/x.py": "", "m/tests/helpers.py": ""}, ["m/tests/helpers.py"]),
        ({"pyproject.toml": "", "src/p/x.py": "", "tools/tests/helper.py": ""}, []),
        ({"pyproject.toml": "", "src/p/x.py": "", "tests/fixtures/app/pyproject.toml": "",
          "tests/fixtures/app/src/a/x.py": "", "tests/fixtures/app/tests/helpers.py": ""}, []),
        ({"pyproject.toml": "", "tests/pyproject.toml": "", "tests/src/a/x.py": "", "tests/tests/helpers.py": ""},
         []),
        ({"pyproject.toml": "", "src/modules.py": "", "tests/helpers.py": ""}, []),
    ],
    ids=["no src", "no pyproject", "src without python", "namespace package", "empty project table", "member",
         "tests elsewhere", "pyproject inside tests makes no project", "pyproject directly in tests", "src holding only a module"],
)
def test_only_a_project_with_a_package_is_judged(build_repo, files, expected):
    """LAYOUT-1, LAYOUT-2, LAYOUT-3, LAYOUT-4: only a project with a package is judged, and a manifest inside another
    project's tests/ makes no project."""
    assert red(build_repo({**GUIDANCE, **files}), RULE) == expected


def test_nested_projects_each_judge_their_own_tests(build_repo):
    """LAYOUT-1: `speech/tests` belongs to speech, `speech/providers/qwen/tests` to qwen."""
    files = {
        "speech/pyproject.toml": "", "speech/src/s/x.py": "", "speech/tests/support/x.py": "",
        "speech/providers/qwen/pyproject.toml": "", "speech/providers/qwen/src/q/x.py": "",
        "speech/providers/qwen/tests/helpers.py": "",
    }
    assert red(build_repo({**GUIDANCE, **files}), RULE) == ["speech/providers/qwen/tests/helpers.py"]


def test_a_symlink_and_a_gitlink_under_tests_are_judged_by_their_own_name(build_repo):
    """LAYOUT-8: a symlink and a gitlink under tests/ are judged by their own names, never followed."""
    repo = build_repo({**ROOT_PROJECT, "tests/support/x.py": ""})
    (repo / "tests" / "helper.py").symlink_to("support/x.py")
    in_index(repo, "add", "--", "tests/helper.py")
    in_index(repo, "update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},tests/vendor")
    assert red(repo, RULE) == ["tests/helper.py", "tests/vendor"]


@pytest.mark.parametrize(
    ("tracked", "declarations", "expected"),
    [
        (["tests/helpers.py"], [("tests/helpers.py", RULE)], []),
        (["tests/helpers.py"], [("tests/helpers.py", "file-suffix")], ["tests/helpers.py"]),
        ([], [("tests/gone.py", RULE)], ["tests/gone.py"]),
        (["tests/test_cli.py"], [("tests/test_cli.py", RULE)], ["tests/test_cli.py"]),
        (["tests/test_restart_wait.py", "tests/support/restart.py"], [("tests/test_restart_wait.py", RULE)], ["tests/test_restart_wait.py"]),
    ],
    ids=["declared", "declared under another rule", "not tracked", "already complying", "a test named after its helper"],
)
def test_a_declaration_stops_only_a_finding_of_its_own_rule_and_one_stopping_none_is_a_finding(build_repo, tracked, declarations, expected):
    """SUFFIX-10, SUFFIX-12, SUFFIX-21: a declaration covers only its own rule, a stale or needless one is a finding."""
    config = ONE_JOB + "".join(declaring(path, rule=rule) for path, rule in declarations)
    repo = build_repo({**ROOT_PROJECT, **dict.fromkeys(tracked, ""), CONFIG: config})
    assert red(repo, RULE) == expected


def test_a_declared_test_of_a_project_without_a_package_is_unused_since_the_project_is_not_judged(build_repo):
    """LAYOUT-4, SUFFIX-21."""
    repo = build_repo({**GUIDANCE, "pyproject.toml": "", "tests/test_x.py": "", CONFIG: ONE_JOB + declaring("tests/test_x.py", rule=RULE)})
    (finding,) = rule_findings(repo, RULE)
    assert (finding.path, finding.event, finding.fact) == ("tests/test_x.py", FindingEvent.UNUSED, "[[layout.allow]] stops no test-layout finding")


def test_a_malformed_layout_table_cannot_be_judged_for_test_layout(build_repo, capsys):
    """SUFFIX-18: a malformed [layout] table (a duplicate entry) cannot be judged for test-layout."""
    duplicate = declaring("tests/helpers.py", rule=RULE) * 2
    repo = build_repo({**ROOT_PROJECT, "tests/helpers.py": "", CONFIG: ONE_JOB + duplicate})
    code, _ = check_output(capsys, repo)
    assert (code, RULE in refusals(repo)) == (2, True)


def test_an_index_record_that_cannot_be_read_cannot_be_judged(build_repo, capsys, fake_git):
    """SUFFIX-6: an index record that cannot be read cannot be judged."""
    repo = build_repo(GUIDANCE)
    fake_git(r"""case " $* " in *" -s "*) printf 'not-a-mode abc 0\tAGENTS.md\0'; exit 0;; esac""")
    code, _ = check_output(capsys, repo)
    assert (code, RULE in refusals(repo)) == (2, True)
