"""What `coverage-floor` decides: where coverage.py's floor stands (a configuration's `fail_under`), which calls pass one on the
command line, and which configurations a workflow names."""

from pathlib import Path

import pytest
from coverage import cmdline

from quality import checkout, coverage_config, coverage_floor
from quality.config_entries import CONFIG_PATH
from quality.report import FindingEvent
from quality.rules import Rule, Switch
from tests.support.check import refusals, rule_findings, rule_verdict
from tests.support.coverage_allowances import coverage_allowance
from tests.support.workflow_scripts import BLOCK_LINE, WORKFLOW, block_run, steps_of

pytestmark = pytest.mark.integration

RULE = Rule.COVERAGE_FLOOR
NO_FLOOR, FLOOR_FLAG, INVALID = FindingEvent.NO_FLOOR, FindingEvent.FLOOR_FLAG, FindingEvent.INVALID
PYPROJECT = "pyproject.toml"
INI = "ci/coverage.ini"
MEASURING_CALL = "uv run pytest -n auto --cov"
NO_FAIL_UNDER = "coverage sets no fail_under"
NOT_ABOVE_ZERO = "fail_under is not a number above zero"
NO_CONFIGURATION = "no pyproject.toml or named file configures coverage"
ADD_FLOOR = "add fail_under to [tool.coverage.report] in pyproject.toml"
LOW_FLOOR_FIX = (
    "set fail_under to 100, or declare it in quality/config.toml with [[coverage.allow]]: its path, its floor, a reason, "
    "the item that ends it, and the item and date of the operator's ruling that lets it in"
)
ONE_NUMBER_FIX = "write one number in both; a floor on the [[coverage.allow]] entry falls only with the operator's later ruling"
UNUSED_ENTRY = "[[coverage.allow]] matches no coverage configuration with a floor below 100"
DELETE_ENTRY = "delete its [[coverage.allow]] entry from quality/config.toml"
NESTED = "member/pyproject.toml"
MOVED_INI = "ci/other.ini"
PYTEST_TABLE = "[tool.pytest.ini_options]\n"
MOVE_FLOOR = "move the floor into fail_under of the configuration and drop the flag"
COVERAGE_FLAG = "coverage takes its floor from the command line"
PYTEST_FLAG = "pytest-cov takes its floor from the command line"
ADDOPTS_FLAG = "addopts passes --cov-fail-under"
UNREADABLE = "command cannot be read to its end"
BUILT_AT_RUN_TIME = "command is built at run time, coverage cannot be read"
REPORT_TABLE = "[tool.coverage.report]"
FLOORED_REPORT = f"{REPORT_TABLE}\nfail_under = 100\n"
TABLE_LINE, KEY_LINE = 4, 5
INI_WITHOUT_FLOOR = "[run]\nbranch = true\n\n[{section}]\nshow_missing = true\n"
INI_SECTION_LINE = 4
INI_KEY_LINE = 6


def set_floor_in(table: str) -> str:
    return f"set fail_under to 100 in {table}"


def pyproject(*tables: str, head: str = "") -> str:
    """A pyproject whose first table, after `[project]` and a blank line, is line 4."""
    return f'{head}[project]\nname = "x"\n\n' + "\n".join(tables)


def ini(section: str, floor: str = "") -> str:
    """A configuration whose `section` heading is line 4."""
    return INI_WITHOUT_FLOOR.format(section=section) + floor


def workflow_in(directory: str | None, call: str, *, step: bool = True) -> str:
    """One step that runs `call`, in `directory` set on the step or, with `step` false, as the job's default."""
    default = "" if directory is None or step else f"    defaults:\n      run:\n        working-directory: {directory}\n"
    own = "" if directory is None or not step else f"        working-directory: {directory}\n"
    head = steps_of().replace("    steps:\n", f"{default}    steps:\n")
    return f"{head}      - name: t\n{own}        run: |\n          {call}\n"


def line_of(text: str, fragment: str) -> int:
    return next(number for number, line in enumerate(text.splitlines(), 1) if fragment in line)


def seen(findings) -> list[tuple[FindingEvent, str, int | None, str, object]]:
    return [(finding.event, finding.path, finding.line, finding.fact, finding.fix) for finding in findings]


def flagged(path: str, line: int, fact: str):
    return [(FLOOR_FLAG, path, line, fact, MOVE_FLOOR)]


def unfloored(path: str, line: int, fact: str, table: str):
    return [(NO_FLOOR, path, line, fact, set_floor_in(table))]


def below(path: str, line: int, floor: str):
    return (FindingEvent.LOW_FLOOR, path, line, f"fail_under is {floor}, below 100", LOW_FLOOR_FIX)


def beside_entry(path: str, line: int, floor: str, named: str):
    return (FindingEvent.LOW_FLOOR, path, line, f"fail_under is {floor}, its [[coverage.allow]] entry names {named}", ONE_NUMBER_FIX)


def unused(path: str):
    return (FindingEvent.UNUSED, path, None, UNUSED_ENTRY, DELETE_ENTRY)


def reporting(floor: str) -> str:
    return pyproject(f"{REPORT_TABLE}\nfail_under = {floor}\n")


def floored_repo(build_repo, call: str, extra: dict[str, str] | None = None) -> Path:
    return build_repo({PYPROJECT: pyproject(FLOORED_REPORT), WORKFLOW: block_run(call), **(extra or {})})


@pytest.mark.parametrize(
    "report",
    ["fail_under = 100", "fail_under = 100.0", "fail_under = 101", "precision = 0\nfail_under = 100"],
    ids=["integer", "float", "above 100, which coverage.py refuses itself", "100 without decimals"],
)
def test_a_configuration_with_a_floor_of_100_or_more_and_a_measuring_call_is_clean(build_repo, report):
    """COVFLOOR-1, COVFLOOR-17: the one configuration is judged by its `fail_under`, and a call that passes no floor leaves it clean."""
    repo = build_repo({PYPROJECT: pyproject(f"{REPORT_TABLE}\n{report}\n"), WORKFLOW: block_run(MEASURING_CALL)})
    verdict = rule_verdict(repo, RULE)
    assert (list(verdict.findings), verdict.extent) == ([], 1)


@pytest.mark.parametrize(
    ("tables", "line", "table"),
    [
        ("[tool.coverage.run]\nbranch = true\n", TABLE_LINE, REPORT_TABLE),
        (f"{REPORT_TABLE}\nshow_missing = true\n", TABLE_LINE, REPORT_TABLE),
        (f"[tool.coverage.run]\nbranch = true\n\n{REPORT_TABLE}\nshow_missing = true\n", 7, REPORT_TABLE),
    ],
    ids=["a run table only", "a report table without the key", "the report table, not the first table"],
)
def test_a_coverage_table_without_fail_under_is_one_finding_at_the_report_table_else_the_first_table(build_repo, tables, line, table):
    """COVFLOOR-4, COVFLOOR-5: no key is `no floor` at the report table's line, else the first coverage table's, and the fix names the report table."""
    repo = build_repo({PYPROJECT: pyproject(tables)})
    assert seen(rule_findings(repo, RULE)) == unfloored(PYPROJECT, line, NO_FAIL_UNDER, table)


def ini_files(key: str, section: str = "report") -> dict[str, str]:
    """A named INI whose `section` holds `key` as its line 6, and the workflow that names it."""
    return {INI: ini(section, f"{key}\n"), WORKFLOW: block_run(f"{MEASURING_CALL} --cov-config={INI}")}


@pytest.mark.parametrize(
    ("files", "path", "line", "table"),
    [
        *(
            pytest.param({PYPROJECT: pyproject(f"{REPORT_TABLE}\nfail_under = {value}\n")}, PYPROJECT, KEY_LINE, REPORT_TABLE, id=f"toml {name}")
            for value, name in [("0", "zero"), ('"x"', "a string"), ("-1", "below zero"), ("true", "a boolean")]
        ),
        pytest.param({PYPROJECT: pyproject("[tool . coverage . report]\nfail_under = 0\n")}, PYPROJECT, KEY_LINE, REPORT_TABLE, id="toml heading with spaces"),
        pytest.param(ini_files("fail_under = 0"), INI, INI_KEY_LINE, "[report]", id="ini zero"),
        pytest.param(ini_files("fail_under = -1"), INI, INI_KEY_LINE, "[report]", id="ini below zero"),
        pytest.param(ini_files("fail_under = x"), INI, INI_KEY_LINE, "[report]", id="ini no number"),
        pytest.param(ini_files("fail_under: 0"), INI, INI_KEY_LINE, "[report]", id="ini colon, zero"),
        pytest.param(ini_files("fail_under = 0", "coverage:report"), INI, INI_KEY_LINE, "[coverage:report]", id="ini prefixed section, zero"),
    ],
)
def test_a_fail_under_that_is_no_number_above_zero_is_no_floor_at_the_key(build_repo, files, path, line, table):
    """COVFLOOR-4, COVFLOOR-5: a key whose value is no number above zero, in a pyproject or a named INI, is `no floor` at the key's line."""
    assert seen(rule_findings(build_repo(files), RULE)) == unfloored(path, line, NOT_ABOVE_ZERO, table)


@pytest.mark.parametrize("section", [" report ", "coverage: report"], ids=["spaces in the heading", "space in the prefixed name"])
def test_a_named_ini_heading_that_coverage_does_not_read_as_report_holds_no_floor(build_repo, section):
    """COVFLOOR-3, COVFLOOR-4: configparser keeps the spaces of a heading, so coverage.py finds no report section and the key under it sets no floor."""
    files = ini_files("fail_under = 5", section)
    assert seen(rule_findings(build_repo(files), RULE)) == unfloored(INI, 1, NO_FAIL_UNDER, "[report]")


@pytest.mark.parametrize(
    "call",
    [
        f"{MEASURING_CALL} --cov-config=ci/coverage.ini",
        f"{MEASURING_CALL} --cov-config ci/coverage.ini",
        "coverage combine --rcfile=ci/coverage.ini a b",
        "coverage combine --rcfile ci/coverage.ini a b",
        "uv run --locked coverage report --data-file .coverage.joined --rcfile ci/coverage.ini",
        f"{MEASURING_CALL} --cov-config=other.ini --cov-config={INI}",
        f"coverage report --rcfile other.ini --rcfile {INI}",
    ],
    ids=[
        "--cov-config glued",
        "--cov-config next word",
        "--rcfile glued",
        "--rcfile next word",
        "--rcfile after another option's value",
        "--cov-config twice, the last read",
        "--rcfile twice, the last read",
    ],
)
def test_a_named_ini_without_fail_under_is_no_floor_at_its_report_section(build_repo, call):
    """COVFLOOR-1, COVFLOOR-3, COVFLOOR-12: a call names its configuration by `--rcfile` or `--cov-config`, and an INI holds its floor in `[report]`."""
    repo = build_repo({INI: ini("report"), WORKFLOW: block_run(call), PYPROJECT: pyproject()})
    assert seen(rule_findings(repo, RULE)) == unfloored(INI, INI_SECTION_LINE, NO_FAIL_UNDER, "[report]")


@pytest.mark.parametrize("section", ["report", "coverage:report"], ids=["report", "coverage:report"])
@pytest.mark.parametrize(
    ("floor", "expected"),
    [("", True), ("fail_under = 100\n", False)],
    ids=["without a floor", "with a floor"],
)
def test_a_named_ini_is_judged_in_the_section_coverage_reads(build_repo, section, floor, expected):
    """COVFLOOR-3, COVFLOOR-5: the floor of an INI stands in `[report]` or `[coverage:report]`, and the fix names the section it uses."""
    repo = build_repo({INI: ini(section, floor), WORKFLOW: block_run(f"{MEASURING_CALL} --cov-config={INI}")})
    findings = seen(rule_findings(repo, RULE))
    assert findings == (unfloored(INI, INI_SECTION_LINE, NO_FAIL_UNDER, f"[{section}]") if expected else [])


@pytest.mark.parametrize(
    ("files", "path", "line", "floor"),
    [
        pytest.param({PYPROJECT: reporting("99.99")}, PYPROJECT, KEY_LINE, "99.99", id="toml just below"),
        pytest.param({PYPROJECT: reporting("98.5")}, PYPROJECT, KEY_LINE, "98.5", id="toml"),
        pytest.param({PYPROJECT: reporting("0.5")}, PYPROJECT, KEY_LINE, "0.5", id="toml just above zero"),
        pytest.param(ini_files("fail_under = 98.70"), INI, INI_KEY_LINE, "98.7", id="ini"),
    ],
)
def test_a_floor_below_100_is_a_low_floor_at_its_key(build_repo, files, path, line, floor):
    """COVFLOOR-17, COVFLOOR-18: a number above zero and below 100 is `low floor` at the key, and the fix names the target and the entry."""
    assert seen(rule_findings(build_repo(files), RULE)) == [below(path, line, floor)]


@pytest.mark.parametrize(
    ("written", "judged"),
    [("98.70", None), ("98.5", "98.5"), ("99.1", "99.1")],
    ids=["the entry's number, written otherwise", "a floor below the entry's", "a floor above the entry's"],
)
def test_an_entry_lets_in_exactly_its_number(build_repo, written, judged):
    """COVFLOOR-17, COVFLOOR-18, COVFLOOR-19: the entry clears its own number; any other floor below 100 is red, naming both."""
    repo = build_repo(ini_files(f"fail_under = {written}") | {CONFIG_PATH: coverage_allowance()})
    assert seen(rule_findings(repo, RULE)) == ([] if judged is None else [beside_entry(INI, INI_KEY_LINE, judged, "98.7")])


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        pytest.param(
            {PYPROJECT: reporting("98.7"), NESTED: reporting("60"), CONFIG_PATH: coverage_allowance(path=PYPROJECT)},
            [below(NESTED, KEY_LINE, "60")], id="a second configuration beside the one let in",
        ),
        pytest.param(
            {
                MOVED_INI: ini("report", "fail_under = 98.7\n"), WORKFLOW: block_run(f"{MEASURING_CALL} --cov-config={MOVED_INI}"),
                CONFIG_PATH: coverage_allowance(),
            },
            [below(MOVED_INI, INI_KEY_LINE, "98.7"), unused(INI)], id="the configuration moved to another name",
        ),
    ],
)
def test_an_entry_clears_only_the_file_it_names(build_repo, files, expected):
    """COVFLOOR-17, COVFLOOR-20: an entry lets in one file's floor, never another configuration with the same or another number."""
    assert seen(rule_findings(build_repo(files), RULE)) == expected


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        pytest.param(ini_files("fail_under = 100"), [unused(INI)], id="a floor of 100"),
        pytest.param(
            {INI: ini("report", "fail_under = 98.7\n"), PYPROJECT: pyproject(), WORKFLOW: block_run(MEASURING_CALL)},
            [unused(INI), (NO_FLOOR, WORKFLOW, BLOCK_LINE, NO_CONFIGURATION, ADD_FLOOR)], id="no call names the file",
        ),
        pytest.param(ini_files(""), unfloored(INI, INI_SECTION_LINE, NO_FAIL_UNDER, "[report]"), id="a missing floor is no unused entry"),
    ],
)
def test_an_entry_that_lets_nothing_in_is_unused(build_repo, files, expected):
    """COVFLOOR-4, COVFLOOR-20: an entry whose path is no configuration, or one with a floor of 100 or more, is `unused` at that path."""
    assert seen(rule_findings(build_repo(files | {CONFIG_PATH: coverage_allowance()}), RULE)) == expected


@pytest.mark.parametrize(
    ("files", "place"),
    [
        pytest.param({PYPROJECT: pyproject(PYTEST_TABLE), WORKFLOW: block_run(MEASURING_CALL)}, (WORKFLOW, BLOCK_LINE), id="a measuring call comes first"),
        pytest.param({PYPROJECT: pyproject(PYTEST_TABLE), WORKFLOW: block_run("uv run pytest -n auto")}, (PYPROJECT, TABLE_LINE), id="a call without --cov"),
        pytest.param({PYPROJECT: pyproject(PYTEST_TABLE)}, (PYPROJECT, TABLE_LINE), id="no workflow call at all"),
        pytest.param({PYPROJECT: pyproject(), NESTED: pyproject(PYTEST_TABLE)}, (NESTED, TABLE_LINE), id="the first project that holds a pytest table"),
        pytest.param({PYPROJECT: pyproject(), WORKFLOW: block_run("uv run pytest -n auto")}, None, id="no pytest table and no coverage"),
    ],
)
def test_a_repository_without_a_configuration_is_red_at_its_measuring_call_else_its_pytest_table(build_repo, files, place):
    """COVFLOOR-6: a repository with tests holds a floor, so a coverage table removed together with `--cov` is still `no floor`."""
    expected = [] if place is None else [(NO_FLOOR, *place, NO_CONFIGURATION, ADD_FLOOR)]
    assert seen(rule_findings(build_repo(files), RULE)) == expected


def test_a_malformed_coverage_entry_refuses_this_rule_alone(build_repo):
    """COVFLOOR-21, COVFLOOR-22: `check` reads `[coverage]` as its own table, so the other rules over the pyprojects still judge."""
    repo = build_repo({PYPROJECT: reporting("100") + PYTEST_TABLE, CONFIG_PATH: coverage_allowance(floor=100)})
    refused = refusals(repo)
    assert {rule for rule, reason in refused.items() if "[[coverage.allow]]" in reason} == {RULE}
    assert not {Rule.PYTEST_RANDOM, Rule.PYTEST_DURATIONS} & refused.keys()


def test_a_named_pyproject_that_holds_its_floor_is_counted_once_beside_the_root(build_repo):
    """COVFLOOR-1: a pyproject the python-floor rule reads and a call names is one configuration, not two."""
    member = "member/pyproject.toml"
    repo = build_repo(
        {PYPROJECT: pyproject(FLOORED_REPORT), member: pyproject(FLOORED_REPORT), WORKFLOW: block_run(f"{MEASURING_CALL} --cov-config={member}")}
    )
    verdict = rule_verdict(repo, RULE)
    assert (list(verdict.findings), verdict.extent) == ([], 2)


@pytest.mark.parametrize(
    ("tracked", "directory", "step"),
    [
        ("app/ci/coverage.ini", "app", True),
        ("app/ci/coverage.ini", "app", False),
        ("app/ci/coverage.ini", "|\n          app", True),
        (INI, "${{ matrix.directory }}", True),
    ],
    ids=["the step's working directory", "the job's default working directory", "a step's working directory written as a block scalar", "an expression stands for the root"],
)
def test_a_named_file_is_read_in_the_working_directory_of_its_step_else_its_job(build_repo, tracked, directory, step):
    """COVFLOOR-2: the name is read under the step's `working-directory`, else the job's default, else the root, which an expression stands for."""
    text = workflow_in(directory, f"{MEASURING_CALL} --cov-config={INI}", step=step)
    repo = build_repo({tracked: ini("report"), WORKFLOW: text})
    assert seen(rule_findings(repo, RULE)) == unfloored(tracked, INI_SECTION_LINE, NO_FAIL_UNDER, "[report]")


@pytest.mark.parametrize("step", [True, False], ids=["step directory", "job directory"])
@pytest.mark.parametrize(
    ("tracked", "untracked"),
    [(INI, None), (None, "app/" + INI)],
    ids=["tracked only at the root", "present in the working directory but not tracked"],
)
def test_a_named_file_not_tracked_in_the_working_directory_is_not_tracked(build_repo, step, tracked, untracked):
    """COVFLOOR-2: a name tracked at the root but not in the call's working directory, or present there but untracked, is `invalid`, at the call's line, and its fix names `fail_under`."""
    text = workflow_in("app", f"{MEASURING_CALL} --cov-config={INI}", step=step)
    repo = build_repo({WORKFLOW: text, **({tracked: ini("report", "fail_under = 93\n")} if tracked else {})})
    if untracked:
        (repo / untracked).parent.mkdir(parents=True)
        (repo / untracked).write_text(ini("report", "fail_under = 93\n"))
    findings = [(finding.event, finding.path, finding.line, finding.fact, "fail_under" in finding.fix) for finding in rule_findings(repo, RULE)]
    assert findings == [(INVALID, WORKFLOW, line_of(text, MEASURING_CALL), f"coverage configuration {INI} is not tracked", True)]


@pytest.mark.parametrize(
    ("call", "is_finding"),
    [
        ("pytest -n auto --cov=src", True),
        ("coverage report", True),
        ("pytest -n auto", False),
        ("pip install coverage", False),
    ],
    ids=["a pytest call with --cov", "a coverage call", "a pytest call without --cov", "installing coverage"],
)
def test_a_repository_that_measures_coverage_without_a_configuration_is_one_finding_at_the_first_call(build_repo, call, is_finding):
    """COVFLOOR-6, COVFLOOR-7: a measuring call and no configuration is `no floor` at the call; no measuring call leaves the extent at zero."""
    repo = build_repo({WORKFLOW: block_run(call)})
    verdict = rule_verdict(repo, RULE)
    expected = [(NO_FLOOR, WORKFLOW, BLOCK_LINE, NO_CONFIGURATION, ADD_FLOOR)] if is_finding else []
    assert (seen(verdict.findings), verdict.extent) == (expected, 0)


@pytest.mark.parametrize(
    ("call", "fact"),
    [
        ("coverage report --fail-under=100", COVERAGE_FLAG),
        ("coverage report --fail-under 0", COVERAGE_FLAG),
        ("uv run --locked coverage xml --fail-under=0 -o c.xml", COVERAGE_FLAG),
        ("python -m coverage report --fail-under=1", COVERAGE_FLAG),
        ("coverage report --data-file .coverage.joined --fail-under 0", COVERAGE_FLAG),
        ("coverage report -m --fail-under=0", COVERAGE_FLAG),
        ("coverage xml -o c.xml --fail-under=0", COVERAGE_FLAG),
        ("coverage xml -oc.xml --fail-under=0", COVERAGE_FLAG),
        ("pytest --cov --cov-fail-under=0", PYTEST_FLAG),
        ("uv run pytest --cov-fail-under 100", PYTEST_FLAG),
        ("coverage run -m pytest --cov-fail-under=0", PYTEST_FLAG),
        ("uv run coverage run -m pytest -n auto --cov-fail-under 5", PYTEST_FLAG),
    ],
    ids=[
        "coverage glued",
        "coverage next word, zero",
        "behind uv run, after -o's neighbour",
        "behind python -m",
        "after an option whose value is the next word",
        "after -m, a flag",
        "after -o and its value",
        "after -o with its value glued",
        "pytest-cov, zero",
        "pytest-cov next word",
        "behind coverage run",
        "behind uv run coverage run",
    ],
)
def test_a_call_that_passes_a_floor_on_the_command_line_is_a_floor_flag_at_its_line(build_repo, call, fact):
    """COVFLOOR-8, COVFLOOR-10, COVFLOOR-11, COVFLOOR-12: whatever the value, zero included, the call is one `floor flag` at its line."""
    repo = floored_repo(build_repo, call)
    assert seen(rule_findings(repo, RULE)) == flagged(WORKFLOW, BLOCK_LINE, fact)


@pytest.mark.parametrize(
    ("lines", "style", "start"),
    [
        (("coverage report \\", "  --fail-under=0"), "|", BLOCK_LINE),
        (("coverage report", "coverage report --fail-under=0"), "|", BLOCK_LINE + 1),
        (("coverage report", "--fail-under=0"), ">-", BLOCK_LINE),
    ],
    ids=["a backslash continuation", "the second call of the script", "a folded call whose flag stands on its second line"],
)
def test_a_floor_flag_is_reported_at_the_first_line_of_its_call(build_repo, lines, style, start):
    """COVFLOOR-8: a call that spans lines is one finding, at the line it starts on; a folded `>-` call is one line of the scalar."""
    repo = build_repo({PYPROJECT: pyproject(FLOORED_REPORT), WORKFLOW: block_run(*lines, style=style)})
    assert [(finding.line, finding.fact) for finding in rule_findings(repo, RULE)] == [(start, COVERAGE_FLAG)]


@pytest.mark.parametrize(
    "call",
    [
        "coverage report --precision=2",
        "coverage run -m pytest -n auto",
        "coverage run --branch -m pytest -n auto --cov-report=xml",
        "coverage run script.py --fail-under=0",
        "coverage report -- --fail-under=0",
        "coverage report - --fail-under=0",
        "coverage report -m",
        "pytest --collect-only --cov-fail-under=0",
        "echo --fail-under=0",
    ],
    ids=[
        "an option that is no floor",
        "a run of pytest",
        "options of run and of pytest",
        "an option after the script, the script's own",
        "an option after the separator",
        "an option after a lone dash",
        "show missing",
        "a call that only lists tests",
        "a word of another command",
    ],
)
def test_a_call_without_a_floor_flag_is_clean(build_repo, call):
    """COVFLOOR-12: the options of a coverage call end at the first word that is no option and no value, and only the floor flags are findings."""
    repo = floored_repo(build_repo, call)
    assert rule_findings(repo, RULE) == []


@pytest.mark.parametrize(
    "pyproject_text",
    [
        pyproject(FLOORED_REPORT, '[tool.pytest.ini_options]\naddopts = "--cov --cov-fail-under=100"\n'),
        pyproject(FLOORED_REPORT, '[tool.pytest.ini_options]\naddopts = ["--cov", "--cov-fail-under=100"]\n'),
        pyproject(FLOORED_REPORT, "[tool.pytest]\naddopts = [\"--cov-fail-under\", \"100\"]\n"),
    ],
    ids=["a string", "a list", "the native table"],
)
def test_addopts_that_pass_a_floor_are_a_floor_flag_at_the_addopts_line(build_repo, pyproject_text):
    """COVFLOOR-9, COVFLOOR-10: `--cov-fail-under` in `addopts` is a `floor flag` at the key's line, whatever its value."""
    repo = build_repo({PYPROJECT: pyproject_text})
    findings = seen(rule_findings(repo, RULE))
    assert findings == flagged(PYPROJECT, line_of(pyproject_text, "addopts"), ADDOPTS_FLAG)


@pytest.mark.parametrize(
    ("script", "line", "fact"),
    [
        (("coverage report \"",), BLOCK_LINE, UNREADABLE),
        (("coverage run -m pytest -n auto \"",), BLOCK_LINE, UNREADABLE),
        (("coverage report", "$TOOL xml"), BLOCK_LINE + 1, BUILT_AT_RUN_TIME),
    ],
    ids=["a coverage call the reader cannot finish", "a pytest call behind coverage run it cannot finish", "a command built at run time"],
)
def test_a_line_with_the_word_coverage_that_cannot_be_read_is_invalid(build_repo, script, line, fact):
    """COVFLOOR-13, COVFLOOR-14: a line the reader cannot finish, or a command built at run time in a script that names coverage, is `invalid`."""
    repo = build_repo({PYPROJECT: pyproject(FLOORED_REPORT), WORKFLOW: block_run(*script)})
    findings = [(finding.event, finding.line, finding.fact, "fail_under" in finding.fix) for finding in rule_findings(repo, RULE)]
    assert findings == [(INVALID, line, fact, True)]


def test_a_pytest_line_that_cannot_be_read_is_invalid_under_pytest_workers_alone(build_repo):
    """COVFLOOR-14: a pytest line without the word coverage that the reader cannot finish is `pytest-workers`' finding, not this rule's."""
    repo = build_repo({PYPROJECT: pyproject(FLOORED_REPORT), WORKFLOW: block_run('pytest -n auto "')})
    judged = {rule: [finding.event for finding in rule_findings(repo, rule)] for rule in (RULE, Rule.PYTEST_WORKERS)}
    assert judged == {RULE: [], Rule.PYTEST_WORKERS: [INVALID]}


@pytest.mark.parametrize(
    ("files", "named"),
    [
        ({PYPROJECT: "[project\nname = "}, PYPROJECT),
        ({PYPROJECT: pyproject(), INI: "no section heading\n", WORKFLOW: block_run(f"{MEASURING_CALL} --cov-config={INI}")}, INI),
        ({PYPROJECT: pyproject(), "ci/coverage.toml": "[tool.coverage\n", WORKFLOW: block_run(f"{MEASURING_CALL} --cov-config=ci/coverage.toml")}, "ci/coverage.toml"),
        ({PYPROJECT: pyproject(FLOORED_REPORT), WORKFLOW: "on: [\n"}, WORKFLOW),
    ],
    ids=["a pyproject that is no TOML", "a named INI that is no INI", "a named TOML file that is no TOML", "a workflow that is no YAML"],
)
def test_a_file_the_rule_cannot_read_refuses_it_naming_the_file(build_repo, files, named):
    """COVFLOOR-15: a pyproject, a named configuration or a workflow that cannot be parsed is exit 2 naming the file, never no configuration."""
    assert named in refusals(build_repo(files))[RULE]


def test_the_checkout_of_quality_holds_no_finding_of_the_rule():
    """COVFLOOR-16, COVFLOOR-17: quality's own configuration holds a floor of 100 with no entry, and the rule has no switch to hold it off."""
    root = Path(__file__).parents[1]
    pyprojects = {PYPROJECT: (root / PYPROJECT).read_bytes()}
    result = coverage_floor.check_coverage_floor(root, checkout.tracked_files(root), pyprojects, allowances=lambda: ())
    assert (result.findings, result.extent, RULE.release.switch) == ([], 1, Switch.ALWAYS)


def test_a_workflow_that_judges_two_floors_from_its_own_variables_is_clean_beside_one_fail_under(build_repo):
    """COVFLOOR-1, COVFLOOR-4: a floor an environment variable names is no coverage option, and the named INI's `fail_under` is the one floor."""
    script = (f"coverage combine --rcfile={INI} shard-a shard-b", f"coverage report --rcfile={INI}", 'python ci/judge.py "$LINE_FLOOR" "$BRANCH_FLOOR"')
    judging = block_run(*script).replace("      - name: t\n", "      - name: t\n        env:\n          LINE_FLOOR: 93\n          BRANCH_FLOOR: 97\n")
    repo = build_repo({INI: ini("report", "fail_under = 100\n"), WORKFLOW: judging, PYPROJECT: pyproject()})
    verdict = rule_verdict(repo, RULE)
    assert (list(verdict.findings), verdict.extent) == ([], 1)


def test_the_option_table_of_a_coverage_call_is_the_one_coverage_declares():
    """COVFLOOR-12: the options that take a value, short and long, are the ones every command's parser and the global options declare."""
    options = [option for parser in cmdline.COMMANDS.values() for option in parser.option_list] + list(cmdline.GLOBAL_ARGS)
    valued = {name for option in options if option.takes_value() for name in str(option).split("/")}
    flags = {name for option in options if not option.takes_value() for name in str(option).split("/")}
    declared = set(coverage_config.LONG_VALUE_OPTIONS) | {f"-{letter}" for letter in coverage_config.VALUE_LETTERS}
    assert (declared, valued & flags) == (valued, set())
