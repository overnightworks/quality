"""What `coverage-join` decides: a job of a pull-request workflow that combines coverage data and reports it is one of the gate's mandatory jobs."""

import json
from pathlib import Path

import pytest

from quality import checkout, coverage_join
from quality.config import read_document
from quality.report import FindingEvent
from quality.rules import Rule, Switch
from tests.support.check import check_output, refusals, rule_findings, rule_verdict

pytestmark = pytest.mark.integration

RULE = Rule.COVERAGE_JOIN
WORKFLOW = ".github/workflows/ci.yml"
CONFIG = "quality/config.toml"
PYPROJECT = "pyproject.toml"
JOB_LINE = 4
COMBINE = "coverage combine .coverage.unit .coverage.e2e"
REPORT = "coverage report"
JOINS_FACT = "job coverage joins coverage data and is not a mandatory job"
ADD_FIX = 'add "Coverage" to [gate] mandatory_jobs'
UNREADABLE_CONFIG = "[gate\n"


def gate(*jobs: str) -> str:
    return f"[gate]\nmandatory_jobs = {json.dumps(list(jobs))}\n"


def workflow(*steps: str, name: str | None = "Coverage", on: str = "pull_request") -> str:
    """A workflow whose job `coverage` (line 4) runs each of `steps` as one `run:` step, a step's lines apart by a line break."""
    label = "" if name is None else f"    name: {name}\n"
    runs = "".join("      - run: |\n          " + step.replace("\n", "\n          ") + "\n" for step in steps)
    return f"on: {on}\npermissions: {{}}\njobs:\n  coverage:\n{label}    runs-on: ubuntu-latest\n    timeout-minutes: 15\n    steps:\n{runs}"


def joining(*steps: str, config: str | None = gate("Coverage"), **kwargs: str | None) -> dict[str, str]:
    """The files of a repository whose workflow runs `steps` (the combine and the report of the base job when none are given)."""
    files = {WORKFLOW: workflow(*(steps or (f"{COMBINE}\n{REPORT}",)), **kwargs)}
    return files if config is None else {**files, CONFIG: config}


def rows(repo: Path) -> list[tuple[str, int | None, FindingEvent, str, str]]:
    return [(found.path, found.line, found.event, found.fact, found.fix) for found in rule_findings(repo, RULE)]


def not_mandatory(fix: str = ADD_FIX) -> list[tuple[str, int | None, FindingEvent, str, str]]:
    return [(WORKFLOW, JOB_LINE, FindingEvent.MISSING, JOINS_FACT, fix)]


@pytest.mark.parametrize(
    ("name", "mandatory", "expected"),
    [
        pytest.param("Coverage", "Coverage", [], id="a join listed by its name is clean"),
        pytest.param(None, "coverage", [], id="a join without a name is listed by its id"),
        pytest.param("Coverage", "Lint", not_mandatory(), id="a join the gate does not list is missing at its job"),
        pytest.param(
            "Coverage ${{ matrix.python }}",
            "Coverage",
            not_mandatory("give job coverage a plain name and add it to [gate] mandatory_jobs"),
            id="a name that holds an expression is no name the run lists",
        ),
    ],
)
def test_the_job_that_combines_and_reports_must_be_listed_as_the_run_lists_it(build_repo, name, mandatory, expected):
    """COVJOIN-1, COVJOIN-3, COVJOIN-4: a joining job is held by its plain `name:`, else its id; any other is `missing` at the job, naming the fix."""
    repo = build_repo(joining(name=name, config=gate(mandatory)))
    assert (rows(repo), rule_verdict(repo, RULE).extent) == (expected, 1)


def test_a_missing_join_is_printed_by_the_door_and_the_run_is_red(build_repo, capsys):
    """COVJOIN-3, COVJOIN-4: the door prints the fact and the fix of a join that is not mandatory, and exits 1."""
    code, output = check_output(capsys, build_repo(joining(config=gate("Lint"))))
    assert (code, JOINS_FACT in output, ADD_FIX in output) == (1, True, True)


@pytest.mark.parametrize(
    "steps",
    [
        pytest.param(("uv run --locked coverage combine .a .b", "python -m coverage xml"), id="a runner's combine and a module's report in two steps"),
        *(pytest.param((f"{COMBINE}\ncoverage {word}",), id=f"a combine and its {word}") for word in ("report", "xml", "json", "lcov", "html")),
        pytest.param((f"{COMBINE}\n{REPORT}", "echo done"), id="a report that another step follows"),
        pytest.param(("env -S 'coverage combine .a .b'\nenv -S 'coverage report'",), id="calls whose command is the value of an env -S"),
    ],
)
def test_a_combine_followed_by_a_report_in_any_step_is_a_join(build_repo, steps):
    """COVJOIN-1: the calls are read behind runners and `python -m`, across steps, and each of the five report commands ends the join."""
    repo = build_repo(joining(*steps, config=gate("Lint")))
    assert rows(repo) == not_mandatory()


@pytest.mark.parametrize(
    "files",
    [
        pytest.param(joining("coverage run -m pytest\ncoverage combine --append"), id="a combine with nothing reported after it"),
        pytest.param(joining(f"{COMBINE}\ncoverage erase"), id="a combine followed by a command that reports nothing"),
        pytest.param(joining(REPORT, COMBINE), id="the report before the combine"),
        pytest.param(joining(on="push"), id="a workflow no pull request triggers"),
    ],
)
def test_a_job_that_is_no_joining_job_is_not_judged_and_the_config_is_not_read(build_repo, files):
    """COVJOIN-1, COVJOIN-2, COVJOIN-6: the extent is the joining jobs, and a config that cannot be read refuses the rule only where one stands."""
    repo = build_repo({**files, CONFIG: UNREADABLE_CONFIG})
    verdict = rule_verdict(repo, RULE)
    assert (list(verdict.findings), verdict.extent, verdict.refusal) == ([], 0, None)


def test_a_config_that_cannot_be_read_refuses_the_rule_where_a_join_stands(build_repo, capsys):
    """COVJOIN-6: a config that is no TOML refuses the rule naming the file, and the run is exit 2."""
    repo = build_repo(joining(config=UNREADABLE_CONFIG))
    assert CONFIG in refusals(repo)[RULE]
    assert check_output(capsys, repo)[0] == 2


def test_a_config_without_a_gate_lists_no_job(build_repo):
    """COVJOIN-3, COVJOIN-6: a config that holds no `[gate]` lists no mandatory job, so a join is missing, as for `render-pass`."""
    assert rows(build_repo(joining(config="# no gate\n"))) == not_mandatory()


def test_a_line_the_reader_cannot_finish_is_invalid_under_coverage_floor_alone(build_repo):
    """COVJOIN-5: `coverage report "` cannot be read to its end, which `coverage-floor` reports and `coverage-join` leaves to it while it reads on past the line."""
    repo = build_repo({**joining(f'{COMBINE}\ncoverage report "\ncoverage xml'), PYPROJECT: "[tool.coverage.report]\nfail_under = 100\n"})
    judged = {rule: [finding.event for finding in rule_findings(repo, rule)] for rule in (RULE, Rule.COVERAGE_FLOOR)}
    assert (judged, rule_verdict(repo, RULE).extent) == ({RULE: [], Rule.COVERAGE_FLOOR: [FindingEvent.INVALID]}, 1)


def test_a_workflow_that_cannot_be_read_refuses_the_rule_naming_the_file(build_repo, capsys):
    """COVJOIN-5: a workflow that is no YAML refuses the rule naming the file, and the run is exit 2."""
    repo = build_repo({**joining(), WORKFLOW: "on: pull_request\njobs: [\n"})
    assert WORKFLOW in refusals(repo)[RULE]
    assert check_output(capsys, repo)[0] == 2


def test_the_checkout_of_quality_holds_no_finding_of_the_rule_and_no_switch_turns_it_off():
    """COVJOIN-7: quality's own workflows hold no finding of the rule, and the rule is judged in every run."""
    root = Path(__file__).parents[1]
    result = coverage_join.check_coverage_join(root, checkout.tracked_files(root), lambda: read_document(root).mandatory_jobs())
    assert (result.findings, RULE.release.switch) == ([], Switch.ALWAYS)
