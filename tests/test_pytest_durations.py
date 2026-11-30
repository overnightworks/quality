import json
import shlex
from pathlib import Path

import pytest

from quality import pytest_durations
from quality.report import FindingEvent
from quality.rules import Rule
from tests.support.check import check_result, refusals, rule_findings
from tests.support.workflow_scripts import WORKFLOW, block_run

RULE = Rule.PYTEST_DURATIONS
LIMIT = pytest_durations.UNIT_LIMIT_SECONDS
ADDOPTS_LINE = 5
ONE_FILE = "pyproject.toml"
INI_TABLE, NATIVE_TABLE = "tool.pytest.ini_options", "tool.pytest"
NO_DURATIONS = "pytest lists no per-test durations"
NO_FLOOR = "pytest sets no duration floor"
LISTING = f"--durations=0 --durations-min={LIMIT}"


def slowest(count: int) -> str:
    return f"pytest lists only the {count} slowest phases"


def hidden_under(floor: float) -> str:
    return f"pytest hides phases under {floor:g} s"


def lock(*names: str) -> str:
    packages = "".join(f'\n[[package]]\nname = "{name}"\nversion = "9.2.0"\n' for name in names)
    return f"version = 1\n{packages}"


def pyproject(addopts: str, table: str = INI_TABLE) -> str:
    """A pyproject whose `addopts` key is line 5."""
    return f'[project]\nname = "x"\n\n[{table}]\naddopts = {addopts}\n'


def words(flags: str) -> str:
    return json.dumps(shlex.split(flags))


def judged(build_repo, files: dict[str, str]):
    return rule_findings(build_repo(files), RULE)


def facts(findings) -> list[tuple[FindingEvent, str, int | None, str]]:
    return [(finding.event, finding.path, finding.line, finding.fact) for finding in findings]


def verdict_of(repo: Path):
    (verdict,) = (verdict for verdict in check_result(repo).verdicts if verdict.rule is RULE)
    return verdict


def missing(fact: str, line: int | None = ADDOPTS_LINE, path: str = ONE_FILE):
    return [(FindingEvent.MISSING, path, line, fact)]


@pytest.mark.integration
@pytest.mark.parametrize("table", [INI_TABLE, NATIVE_TABLE], ids=["ini_options table", "native table"])
@pytest.mark.parametrize(
    "quoting",
    [json.dumps, words],
    ids=["string", "list"],
)
@pytest.mark.parametrize(
    "flags",
    [
        LISTING,
        f"--durations 0 --durations-min {LIMIT}",
        f"--durations-min={LIMIT} --durations=0",
        f"--durations=20 --durations=0 --durations-min={LIMIT}",
        f"--durations=0 --durations-min=5 --durations-min={LIMIT}",
        f"--durations=0 --durations-min={LIMIT / 2}",
    ],
    ids=["glued", "next word", "any order", "last count counts", "last floor counts", "floor below the limit"],
)
def test_addopts_that_list_every_phase_above_the_unit_limit_are_clean(build_repo, table, quoting, flags):
    """DURATIONS-1, DURATIONS-2: the two flags in either table, a list or a string, read as pytest reads them; the last of each counts."""
    repo = build_repo({ONE_FILE: pyproject(quoting(flags), table)})
    verdict = verdict_of(repo)
    assert (list(verdict.findings), verdict.extent) == ([], 1)


@pytest.mark.integration
@pytest.mark.parametrize("table", [INI_TABLE, NATIVE_TABLE])
@pytest.mark.parametrize(
    ("flags", "fact"),
    [
        ("-n auto", NO_DURATIONS),
        (f"--durations=abc --durations-min={LIMIT}", NO_DURATIONS),
        (f"--durations --durations-min={LIMIT}", NO_DURATIONS),
        (f"--durations=20 --durations-min={LIMIT}", slowest(20)),
        (f"--durations=0 --durations=20 --durations-min={LIMIT}", slowest(20)),
        ("--durations=0", NO_FLOOR),
        ("--durations=0 --durations-min=abc", NO_FLOOR),
        (f"--durations=0 --durations-min={LIMIT + 0.5}", hidden_under(LIMIT + 0.5)),
        (f"--durations=0 --durations-min={LIMIT + 1}", hidden_under(LIMIT + 1)),
        (f"--durations=20 --durations-min={LIMIT + 1}", slowest(20)),
        (f"--durations=0 --durations-min={LIMIT + 1} --durations-min={LIMIT}", None),
        (f"--durations=0 --durations-min={LIMIT}", None),
    ],
    ids=[
        "no flag",
        "count not a number",
        "count without a value",
        "only the slowest",
        "last count only the slowest",
        "no floor",
        "floor not a number",
        "floor just above the limit",
        "floor above the limit",
        "count and floor, one finding with the count's fact",
        "last floor at the limit",
        "floor exactly at the limit",
    ],
)
def test_addopts_that_do_not_list_every_phase_are_missing_at_the_key_with_the_first_fact_that_holds(build_repo, table, flags, fact):
    """DURATIONS-2, DURATIONS-3, DURATIONS-4: one `missing` finding per file at the `addopts` line, the count's fact before the floor's."""
    expected = [] if fact is None else missing(fact)
    assert facts(judged(build_repo, {ONE_FILE: pyproject(json.dumps(flags), table)})) == expected


@pytest.mark.integration
@pytest.mark.parametrize(
    ("table", "heading"),
    [(INI_TABLE, "[tool.pytest.ini_options]"), (NATIVE_TABLE, "[tool.pytest]")],
    ids=["ini_options table", "native table"],
)
def test_the_fix_names_the_two_flags_and_the_table_found(build_repo, table, heading):
    """DURATIONS-4: the fix is `add --durations=0 --durations-min=<limit> to addopts in <table>`, the table the file holds."""
    (finding,) = judged(build_repo, {ONE_FILE: pyproject('"-q"', table)})
    assert finding.fix == f"add {LISTING} to addopts in {heading}"


@pytest.mark.integration
@pytest.mark.parametrize(
    ("text", "line"),
    [
        ('[project]\nname = "x"\n\n[tool.pytest.ini_options]\nminversion = "9"\n', 4),
        ('[project]\nname = "x"\n\n[tool.pytest]\nminversion = "9"\n', 4),
        ('[tool.pytest]\nini_options.addopts = "-q"\n', 1),
    ],
    ids=["ini_options table without addopts", "native table without addopts", "addopts set by a dotted key"],
)
def test_a_pytest_table_without_a_readable_addopts_line_is_judged_at_the_table(build_repo, text, line):
    """DURATIONS-3: the finding stands at the table's heading when the key's line cannot be told."""
    assert facts(judged(build_repo, {ONE_FILE: text})) == missing(NO_DURATIONS, line)


@pytest.mark.integration
def test_a_locked_pytest_without_a_pytest_table_is_judged_at_the_file_and_the_fix_names_ini_options(build_repo):
    """DURATIONS-1, DURATIONS-3: a pyproject beside a uv.lock that locks pytest is judged though it holds no table."""
    repo = build_repo({"uv.lock": lock("pytest"), ONE_FILE: '[project]\nname = "x"\n'})
    verdict = verdict_of(repo)
    (finding,) = verdict.findings
    assert (finding.path, finding.line, finding.fact) == (ONE_FILE, None, NO_DURATIONS)
    assert finding.fix == f"add {LISTING} to addopts in [tool.pytest.ini_options]"
    assert verdict.extent == 1


@pytest.mark.integration
def test_a_pyproject_without_a_table_beside_a_lock_without_pytest_is_not_judged(build_repo):
    """DURATIONS-1: a project that does not lock pytest and holds no pytest table is clean at extent 0."""
    repo = build_repo({"uv.lock": lock("pytest-cov"), ONE_FILE: '[project]\nname = "x"\n'})
    verdict = verdict_of(repo)
    assert (list(verdict.findings), verdict.extent) == ([], 0)


@pytest.mark.integration
def test_a_workspace_root_that_locks_pytest_is_judged_beside_the_member_that_holds_the_table(build_repo):
    """DURATIONS-1: the root's lock makes the root's pyproject a judged file; the member with a good table is clean; the extent is 2."""
    repo = build_repo(
        {
            "uv.lock": lock("pytest"),
            ONE_FILE: '[project]\nname = "root"\n',
            "svc/pyproject.toml": pyproject(json.dumps(LISTING)),
        }
    )
    verdict = verdict_of(repo)
    assert (facts(verdict.findings), verdict.extent) == (missing(NO_DURATIONS, None), 2)


@pytest.mark.integration
def test_a_pyproject_that_holds_a_table_and_sits_beside_a_pytest_lock_is_judged_once(build_repo):
    """DURATIONS-1: the table and the lock name one file, which counts once."""
    repo = build_repo({"uv.lock": lock("pytest"), ONE_FILE: pyproject('"-q"')})
    verdict = verdict_of(repo)
    assert (len(verdict.findings), verdict.extent) == (1, 1)


@pytest.mark.integration
def test_a_fixture_project_below_tests_is_not_judged(build_repo):
    """DURATIONS-1: the pyproject set is the python-floor rule's, so a fixture project under `tests/` stays out."""
    files = {
        "svc/pyproject.toml": pyproject('"-q"'),
        "tests/fixture/pyproject.toml": pyproject('"-q"'),
        ONE_FILE: '[project]\nname = "root"\n',
    }
    assert [finding.path for finding in judged(build_repo, files)] == ["svc/pyproject.toml"]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("files", "reason"),
    [
        ({ONE_FILE: "x = [\n"}, "pyproject.toml is not UTF-8 TOML"),
        ({ONE_FILE: pyproject("3")}, "pyproject.toml: addopts is not a string or a list of strings"),
        ({ONE_FILE: pyproject("\"-k 'a\"")}, "pyproject.toml: addopts is not shell words"),
        ({"uv.lock": "version = [\n"}, "uv.lock is not UTF-8 TOML"),
    ],
    ids=["pyproject no TOML", "addopts number", "addopts quote", "lock no TOML"],
)
def test_a_file_the_rule_cannot_read_refuses_it_naming_the_file(build_repo, files, reason):
    """DURATIONS-6: a pyproject or lock that cannot be read is exit 2 naming the file, never clean."""
    assert reason in refusals(build_repo(files))[RULE]


@pytest.mark.integration
@pytest.mark.parametrize(
    "build",
    [
        lambda: {WORKFLOW: block_run(f"pytest {LISTING} -n auto"), ONE_FILE: pyproject('"-n auto"')},
        lambda: {ONE_FILE: '[project]\nname = "x"\n\n[tool.pytest.ini_options]\n# pytest-durations: flow tests only\naddopts = "-n auto"\n'},
    ],
    ids=["a call that lists durations", "a marker above the key"],
)
def test_neither_a_call_nor_a_marker_clears_the_finding_of_addopts(build_repo, build):
    """DURATIONS-5: `addopts` holds for every call and every layer, so a pytest call's flags and a marker clear nothing."""
    assert len(judged(build_repo, build())) == 1


def test_the_checkout_of_quality_holds_no_finding_of_the_rule():
    """DURATIONS-7: quality's own addopts list every phase above the unit limit; the rule has no switch to hold that off."""
    root = Path(__file__).parents[1]
    result = pytest_durations.check_pytest_durations(root, ["uv.lock"], {ONE_FILE: (root / ONE_FILE).read_bytes()})
    assert (result.findings, result.extent) == ([], 1)
