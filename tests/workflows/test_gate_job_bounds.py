from pathlib import Path

import pytest

from quality import deadline, gate_calls, scanners, sides, sonar, sonar_scanner, verdict, web
from tests.support.workflow_steps import workflow

pytestmark = pytest.mark.integration

INSTALL_ACTION_CALL = f"$/{gate_calls.INSTALL_PATH}"
SCAN_STEP = "Scan"
SONAR_INSTALL_STEP = sonar_scanner.INSTALL_STEP
START_UP_ALLOWANCE_SECONDS = 10


@pytest.fixture(scope="module")
def jobs() -> dict:
    return workflow("gate.yml")["jobs"]


def limit_seconds(jobs: dict, job: str) -> int:
    return jobs[job]["timeout-minutes"] * 60


def step_limit_seconds(jobs: dict, job: str, name: str) -> int:
    step = next(step for step in jobs[job]["steps"] if step.get("name") == name)
    return step["timeout-minutes"] * 60


def install_action_step(jobs: dict, job: str) -> str:
    """The name of the step of `job` that calls the install action."""
    return next(step["name"] for step in jobs[job]["steps"] if step.get("uses") == INSTALL_ACTION_CALL)


@pytest.mark.parametrize(
    ("name", "job"), [("gate.yml", "check"), ("release-gate.yml", "advisories")], ids=["check", "release gate advisories"]
)
def test_a_job_that_judges_a_checkout_outlasts_its_checkout_install_run_deadline_and_margin(name, job):
    """ADVISORY-34, GATE-34: GitHub cancelling the job would show nothing; the run's own deadline expires first"""
    jobs = workflow(name)["jobs"]
    setup_allowance = 60
    untimed_calls_allowance = 60
    margin = 4 * scanners.VET_TIMEOUT_SECONDS + untimed_calls_allowance
    parts = setup_allowance + step_limit_seconds(jobs, job, install_action_step(jobs, job)) + deadline.RUN_DEADLINE_SECONDS + margin
    assert limit_seconds(jobs, job) >= parts


def test_the_sonar_job_outlasts_its_install_scan_task_wait_findings_wait_and_one_request(jobs):
    """SONAR-85: the job's limit covers the install, the scan, the task wait and the findings wait"""
    setup_allowance = 30
    margin = 60
    install_action = step_limit_seconds(jobs, "sonar", install_action_step(jobs, "sonar"))
    task_wait = sonar.TASK_POLL_ATTEMPTS * sonar.TASK_POLL_INTERVAL_SECONDS
    findings_wait = (sonar.FINDINGS_READ_ATTEMPTS - 1) * sonar.TASK_POLL_INTERVAL_SECONDS
    parts = (
        setup_allowance
        + install_action
        + step_limit_seconds(jobs, "sonar", SONAR_INSTALL_STEP)
        + step_limit_seconds(jobs, "sonar", SCAN_STEP)
        + task_wait
        + findings_wait
        + web.REQUEST_TIMEOUT_SECONDS
        + margin
    )
    assert limit_seconds(jobs, "sonar") >= parts


def test_the_verdict_job_outlasts_its_fetches_rereads_and_one_request(jobs):
    """CALLER-13: the job's limit covers its git fetches, its re-reads of the jobs and one request"""
    setup_allowance = 60
    margin = 120
    fetches = 3 * sides.FETCH_TIMEOUT_SECONDS
    rereads = verdict.MAX_REREADS * verdict.REREAD_INTERVAL_SECONDS
    parts = setup_allowance + step_limit_seconds(jobs, "verdict", install_action_step(jobs, "verdict")) + fetches + rereads + web.REQUEST_TIMEOUT_SECONDS + margin
    assert limit_seconds(jobs, "verdict") >= parts


def test_the_scanner_install_step_outlasts_its_one_deadline_and_the_start_up_of_uv_and_python(jobs):
    """SONAR-120: the command spends at most its deadline (every download, `gpg` call and `unzip` is cut to the time left, so no operation runs past it) plus the start-up of uv and Python, and that is below the step's limit, so the command ends with its own line before the runner cancels the step"""
    worst_case = sonar_scanner.COMMAND_DEADLINE_SECONDS + START_UP_ALLOWANCE_SECONDS
    assert worst_case < step_limit_seconds(jobs, "sonar", SONAR_INSTALL_STEP)


def test_the_fingerprint_and_the_version_stand_in_the_workflow_alone(jobs):
    """SONAR-122: gate.yml names both values, the module holds no copy of either"""
    install = next(step for step in jobs["sonar"]["steps"] if step.get("name") == SONAR_INSTALL_STEP)
    source = Path(sonar_scanner.__file__).read_text(encoding="utf-8")
    values = (install["env"][sonar_scanner.FINGERPRINT_VARIABLE], jobs["sonar"]["env"][sonar_scanner.VERSION_VARIABLE])
    assert not [value for value in values if value in source]


@pytest.mark.parametrize(
    ("workflow_name", "job", "name"),
    [
        ("gate.yml", "check", None),
        ("gate.yml", "verdict", None),
        ("gate.yml", "sonar", None),
        ("gate.yml", "sonar", SONAR_INSTALL_STEP),
        ("gate.yml", "sonar", SCAN_STEP),
        ("release-gate.yml", "advisories", None),
    ],
    ids=[
        "check install action",
        "verdict install action",
        "sonar install action",
        "sonar scanner install",
        "sonar scan",
        "release gate advisories install action",
    ],
)
def test_the_install_and_scan_steps_declare_a_limit_of_their_own(workflow_name, job, name):
    """CALLER-12, GATE-34: a slow download or scan ends before the job does"""
    jobs = workflow(workflow_name)["jobs"]
    step = next(step for step in jobs[job]["steps"] if step.get("name") == (name or install_action_step(jobs, job)))
    assert isinstance(step["timeout-minutes"], int)
