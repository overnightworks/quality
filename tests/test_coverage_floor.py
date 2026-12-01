"""What `coverage-floor` decides: where coverage.py's floor stands (a configuration's `fail_under`), which calls pass one on the
command line, and which configurations a workflow names."""

from pathlib import Path

import pytest
from coverage import cmdline

from quality import checkout, coverage_config, coverage_floor
from quality.report import FindingEvent
from quality.rules import Rule
from tests.support.check import check_result, refusals, rule_findings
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


def set_floor_in(table: str) -> str:
    return f"set fail_under to the measured total in {table}"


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


def verdict_of(repo: Path):
    (verdict,) = (verdict for verdict in check_result(repo).verdicts if verdict.rule is RULE)
    return verdict


def floored_repo(build_repo, call: str, extra: dict[str, str] | None = None) -> Path:
    return build_repo({PYPROJECT: pyproject(FLOORED_REPORT), WORKFLOW: block_run(call), **(extra or {})})


@pytest.mark.parametrize(
    "floor",
    ["100", "100.0", "99.92", "0.5"],
    ids=["integer", "float", "decimals", "a number above zero"],
)
def test_a_configuration_with_a_floor_above_zero_and_a_measuring_call_is_clean(build_repo, floor):
    """COVFLOOR-1, COVFLOOR-4: the one configuration is judged by its `fail_under`, and a call that passes no floor leaves it clean."""
    repo = build_repo({PYPROJECT: pyproject(f"{REPORT_TABLE}\nfail_under = {floor}\n"), WORKFLOW: block_run(MEASURING_CALL)})
    verdict = verdict_of(repo)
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


@pytest.mark.parametrize("value", ["0", '"x"', "-1", "true"], ids=["zero", "a string", "below zero", "a boolean"])
def test_a_fail_under_that_is_no_number_above_zero_is_no_floor_at_the_key(build_repo, value):
    """COVFLOOR-4, COVFLOOR-5: a key whose value is no number above zero is `no floor` at the key's line."""
    repo = build_repo({PYPROJECT: pyproject(f"{REPORT_TABLE}\nfail_under = {value}\n")})
    assert seen(rule_findings(repo, RULE)) == unfloored(PYPROJECT, KEY_LINE, NOT_ABOVE_ZERO, REPORT_TABLE)


@pytest.mark.parametrize(
    "call",
    [
        f"{MEASURING_CALL} --cov-config=ci/coverage.ini",
        f"{MEASURING_CALL} --cov-config ci/coverage.ini",
        "coverage combine --rcfile=ci/coverage.ini a b",
        "coverage combine --rcfile ci/coverage.ini a b",
        "uv run --locked coverage report --data-file .coverage.joined --rcfile ci/coverage.ini",
    ],
    ids=["--cov-config glued", "--cov-config next word", "--rcfile glued", "--rcfile next word", "--rcfile after another option's value"],
)
def test_a_named_ini_without_fail_under_is_no_floor_at_its_report_section(build_repo, call):
    """COVFLOOR-1, COVFLOOR-3, COVFLOOR-12: a call names its configuration by `--rcfile` or `--cov-config`, and an INI holds its floor in `[report]`."""
    repo = build_repo({INI: ini("report"), WORKFLOW: block_run(call), PYPROJECT: pyproject()})
    assert seen(rule_findings(repo, RULE)) == unfloored(INI, INI_SECTION_LINE, NO_FAIL_UNDER, "[report]")


@pytest.mark.parametrize("section", ["report", "coverage:report"], ids=["report", "coverage:report"])
@pytest.mark.parametrize(
    ("floor", "expected"),
    [("", True), ("fail_under = 93\n", False)],
    ids=["without a floor", "with a floor"],
)
def test_a_named_ini_is_judged_in_the_section_coverage_reads(build_repo, section, floor, expected):
    """COVFLOOR-3, COVFLOOR-5: the floor of an INI stands in `[report]` or `[coverage:report]`, and the fix names the section it uses."""
    repo = build_repo({INI: ini(section, floor), WORKFLOW: block_run(f"{MEASURING_CALL} --cov-config={INI}")})
    findings = seen(rule_findings(repo, RULE))
    assert findings == (unfloored(INI, INI_SECTION_LINE, NO_FAIL_UNDER, f"[{section}]") if expected else [])


def test_a_named_pyproject_that_holds_its_floor_is_counted_once_beside_the_root(build_repo):
    """COVFLOOR-1: a pyproject the python-floor rule reads and a call names is one configuration, not two."""
    member = "member/pyproject.toml"
    repo = build_repo(
        {PYPROJECT: pyproject(FLOORED_REPORT), member: pyproject(FLOORED_REPORT), WORKFLOW: block_run(f"{MEASURING_CALL} --cov-config={member}")}
    )
    verdict = verdict_of(repo)
    assert (list(verdict.findings), verdict.extent) == ([], 2)


@pytest.mark.parametrize(
    ("tracked", "directory", "step"),
    [
        ("app/ci/coverage.ini", "app", True),
        ("app/ci/coverage.ini", "app", False),
        (INI, "${{ matrix.directory }}", True),
    ],
    ids=["the step's working directory", "the job's default working directory", "an expression stands for the root"],
)
def test_a_named_file_is_read_in_the_working_directory_of_its_step_else_its_job(build_repo, tracked, directory, step):
    """COVFLOOR-2: the name is read under the step's `working-directory`, else the job's default, else the root, which an expression stands for."""
    text = workflow_in(directory, f"{MEASURING_CALL} --cov-config={INI}", step=step)
    repo = build_repo({tracked: ini("report"), WORKFLOW: text})
    assert seen(rule_findings(repo, RULE)) == unfloored(tracked, INI_SECTION_LINE, NO_FAIL_UNDER, "[report]")


@pytest.mark.parametrize("step", [True, False], ids=["step directory", "job directory"])
def test_a_named_file_tracked_only_outside_the_working_directory_is_not_tracked(build_repo, step):
    """COVFLOOR-2: a name tracked at the root but not in the call's working directory is `invalid`, at the call's line."""
    text = workflow_in("app", f"{MEASURING_CALL} --cov-config={INI}", step=step)
    repo = build_repo({INI: ini("report", "fail_under = 93\n"), WORKFLOW: text})
    findings = [(finding.event, finding.path, finding.line, finding.fact) for finding in rule_findings(repo, RULE)]
    assert findings == [(INVALID, WORKFLOW, line_of(text, MEASURING_CALL), f"coverage configuration {INI} is not tracked")]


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
    verdict = verdict_of(repo)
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
    ("lines", "start"),
    [(("coverage report \\", "  --fail-under=0"), BLOCK_LINE), (("coverage report", "coverage report --fail-under=0"), BLOCK_LINE + 1)],
    ids=["a backslash continuation", "the second call of the script"],
)
def test_a_floor_flag_is_reported_at_the_first_line_of_its_call(build_repo, lines, start):
    """COVFLOOR-8: a call that spans lines is one finding, at the line it starts on."""
    repo = build_repo({PYPROJECT: pyproject(FLOORED_REPORT), WORKFLOW: block_run(*lines)})
    assert [(finding.line, finding.fact) for finding in rule_findings(repo, RULE)] == [(start, COVERAGE_FLAG)]


def test_a_folded_call_whose_flag_stands_on_its_second_line_is_reported_at_the_first_line(build_repo):
    """COVFLOOR-8: a folded `>-` call is one line of the scalar, and the finding stands where the scalar's text starts."""
    repo = build_repo({PYPROJECT: pyproject(FLOORED_REPORT), WORKFLOW: block_run("coverage report", "--fail-under=0", style=">-")})
    assert [(finding.line, finding.fact) for finding in rule_findings(repo, RULE)] == [(BLOCK_LINE, COVERAGE_FLAG)]


@pytest.mark.parametrize(
    "call",
    [
        "coverage report --precision=2",
        "coverage run -m pytest -n auto",
        "coverage run --branch -m pytest -n auto --cov-report=xml",
        "coverage run script.py --fail-under=0",
        "coverage report -m",
        "pytest --collect-only --cov-fail-under=0",
        "echo --fail-under=0",
    ],
    ids=[
        "an option that is no floor",
        "a run of pytest",
        "options of run and of pytest",
        "an option after the script, the script's own",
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
    assert [(finding.event, finding.line, finding.fact) for finding in rule_findings(repo, RULE)] == [(INVALID, line, fact)]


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
    ],
    ids=["a pyproject that is no TOML", "a named INI that is no INI", "a named TOML file that is no TOML"],
)
def test_a_file_the_rule_cannot_read_refuses_it_naming_the_file(build_repo, files, named):
    """COVFLOOR-15: a pyproject or a named configuration that cannot be parsed is exit 2 naming the file, never no configuration."""
    assert named in refusals(build_repo(files))[RULE]


def test_a_workflow_the_rule_cannot_read_refuses_it_naming_the_file(build_repo):
    """COVFLOOR-15: a workflow that is no YAML is exit 2 naming it."""
    assert WORKFLOW in refusals(build_repo({PYPROJECT: pyproject(FLOORED_REPORT), WORKFLOW: "on: [\n"}))[RULE]


def test_the_checkout_of_quality_holds_no_finding_of_the_rule():
    """COVFLOOR-16, COVFLOOR-4: quality's own configuration holds its floor as a TOML float, and the rule has no switch to hold that off."""
    root = Path(__file__).parents[1]
    result = coverage_floor.check_coverage_floor(root, checkout.tracked_files(root), {PYPROJECT: (root / PYPROJECT).read_bytes()})
    assert (result.findings, result.extent) == ([], 1)


def test_a_workflow_that_judges_two_floors_from_its_own_variables_is_clean_beside_one_fail_under(build_repo):
    """COVFLOOR-1, COVFLOOR-4: a floor an environment variable names is no coverage option, and the named INI's `fail_under` is the one floor."""
    script = (f"coverage combine --rcfile={INI} shard-a shard-b", f"coverage report --rcfile={INI}", 'python ci/judge.py "$LINE_FLOOR" "$BRANCH_FLOOR"')
    judging = block_run(*script).replace("      - name: t\n", "      - name: t\n        env:\n          LINE_FLOOR: 93\n          BRANCH_FLOOR: 97\n")
    repo = build_repo({INI: ini("report", "fail_under = 94\n"), WORKFLOW: judging, PYPROJECT: pyproject()})
    verdict = verdict_of(repo)
    assert (list(verdict.findings), verdict.extent) == ([], 1)


def test_the_option_table_of_a_coverage_call_is_the_one_coverage_declares():
    """COVFLOOR-12: the options that take a value, short and long, are the ones every command's parser and the global options declare."""
    options = [option for parser in cmdline.COMMANDS.values() for option in parser.option_list] + list(cmdline.GLOBAL_ARGS)
    valued = {name for option in options if option.takes_value() for name in str(option).split("/")}
    flags = {name for option in options if not option.takes_value() for name in str(option).split("/")}
    declared = set(coverage_config.LONG_VALUE_OPTIONS) | {f"-{letter}" for letter in coverage_config.VALUE_LETTERS}
    assert (declared, valued & flags) == (valued, set())
