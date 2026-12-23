import re
from pathlib import Path
from urllib.parse import urlparse

import pytest

from quality import output, sonar, sonar_properties, sonar_scanner
from quality.gate_calls import GATE_PATH, INSTALL_PATH
from tests.support.sonar import CLEAN_PROPERTIES, run_properties, unserved_environment
from tests.support.workflow_steps import workflow

pytestmark = pytest.mark.integration

ROOT = Path(__file__).parents[2]
GATE_FILE = Path(GATE_PATH).name
SCANNER_VERSION_EXPRESSION = f"${{{{ env.{sonar_scanner.VERSION_VARIABLE} }}}}"
TOKEN_REFERENCE = "${{ secrets.SONAR_TOKEN }}"
AUTOMATIC_CONFIGURATION_OFF = "-Dsonar.scanner.autoconfig.enabled=false"


@pytest.fixture(scope="module")
def gate() -> dict:
    return workflow(GATE_FILE)


@pytest.fixture(scope="module")
def sonar_steps(gate) -> list[dict]:
    return gate["jobs"]["sonar"]["steps"]


def step_named(steps: list[dict], fragment: str) -> dict:
    return next(step for step in steps if fragment in step["name"])


def test_the_sonar_job_runs_its_steps_in_the_required_order(sonar_steps):
    """SONAR-92, SONAR-95: the coverage download comes before the install action, and the properties check before the scanner install and the scan"""
    kinds = [
        step["uses"].split("@")[0] if "uses" in step else step["run"].removeprefix("quality ").split(" --")[0]
        for step in sonar_steps
    ]
    protected_orders = [
        ["actions/download-artifact", f"$/{INSTALL_PATH}"],
        ["sonar properties", "sonar scanner", "SonarSource/sonarqube-scan-action"],
    ]
    for order in protected_orders:
        positions = [kinds.index(kind) for kind in order]
        assert positions == sorted(positions)


def test_the_sonar_job_is_read_only_and_checks_out_the_caller_without_credentials(gate):
    """SONAR-85: the job's permissions are contents read alone and the caller checkout persists no credentials"""
    job = gate["jobs"]["sonar"]
    assert job["permissions"] == {"contents": "read"}
    assert job["steps"][0]["with"]["persist-credentials"] is False


def test_the_scan_takes_the_scanner_version_the_install_step_installs_and_the_sonarcloud_origin(gate, sonar_steps):
    """SONAR-96, SONAR-97, SONAR-98, SONAR-99, SONAR-122, SONAR-124: the scan reads scannerVersion from the job env variable the install step installs, pins the SonarCloud host, does not wait for the gate and appends the properties step's output"""
    options = step_named(sonar_steps, "Scan")["with"]
    assert options["scannerVersion"] == SCANNER_VERSION_EXPRESSION
    assert sonar_scanner.VERSION_VARIABLE in gate["jobs"]["sonar"]["env"]
    assert sonar_scanner.VERSION_VARIABLE not in step_named(sonar_steps, sonar_scanner.INSTALL_STEP).get("env", {})
    preflight_id = step_named(sonar_steps, "Refuse a token")["id"]
    arguments = f"${{{{ steps.{preflight_id}.outputs.{output.SCANNER_ARGUMENTS_OUTPUT} }}}}"
    assert options["args"].split(" ", 3) == [
        f"-Dsonar.host.url={sonar.SONAR_ORIGIN}",
        "-Dsonar.qualitygate.wait=false",
        AUTOMATIC_CONFIGURATION_OFF,
        arguments,
    ]


def test_the_scan_turns_sonarclouds_automatic_configuration_off(sonar_steps):
    """SONAR-150: the scan passes it as false, so SonarCloud analyses the scope the repository declares even where the project has it on"""
    assert AUTOMATIC_CONFIGURATION_OFF in step_named(sonar_steps, "Scan")["with"]["args"].split()


def test_the_token_reaches_only_properties_scan_and_findings(gate):
    """SONAR-86: no workflow-level env, no job env and no other step sees secrets.SONAR_TOKEN"""
    assert "env" not in gate
    assert not any(TOKEN_REFERENCE in str(job.get("env", {})) for job in gate["jobs"].values())
    holders = [
        (job_name, step["name"])
        for job_name, job in gate["jobs"].items()
        for step in job["steps"]
        if TOKEN_REFERENCE in str(step.get("env", {}))
    ]
    sonar_steps = gate["jobs"]["sonar"]["steps"]
    token_holders = [step_named(sonar_steps, "Refuse a token"), step_named(sonar_steps, "Scan"), step_named(sonar_steps, "Findings")]
    assert [name for _, name in holders] == [step["name"] for step in token_holders]
    assert {job for job, _ in holders} == {"sonar"}


def test_the_install_step_runs_where_the_scan_runs_and_holds_no_token(sonar_steps):
    """SONAR-114, SONAR-86: the install step has the Scan's `if:` so [gate] sonar = false skips it, and no secret in its environment"""
    install = step_named(sonar_steps, sonar_scanner.INSTALL_STEP)
    assert install["if"] == step_named(sonar_steps, "Scan")["if"]
    assert "secrets." not in str(install)


def test_the_scan_cannot_download_a_scanner_of_its_own(sonar_steps):
    """SONAR-119: scannerBinariesUrl names a host under .invalid, so a cache miss fails at the download and never reaches a key server"""
    host = urlparse(step_named(sonar_steps, "Scan")["with"]["scannerBinariesUrl"]).hostname
    assert host.endswith(".invalid")


def test_the_install_step_gets_its_values_through_env_and_no_expression_stands_inside_its_script(sonar_steps):
    """SONAR-122, SONAR-124: the fingerprint is named in the step's env, the version comes from the job env, and no ${{ }} is in the script"""
    install = step_named(sonar_steps, sonar_scanner.INSTALL_STEP)
    assert re.fullmatch("[0-9A-F]{40}", install["env"][sonar_scanner.FINGERPRINT_VARIABLE])
    assert "${{" not in install["run"]


def test_no_step_of_the_sonar_job_asks_a_key_server(sonar_steps):
    """SONAR-121: neither a script nor an option of the sonar job names a key server or fetches a key"""
    assert not [step["name"] for step in sonar_steps if re.search(r"keyserver|recv-keys", str(step), re.IGNORECASE)]


def test_the_verdict_needs_every_other_job_of_the_gate(gate):
    """VERDICT-14: verdict.needs holds every other job of gate.yml, so the gate fails closed on any of them"""
    assert set(gate["jobs"]["verdict"]["needs"]) == set(gate["jobs"]) - {"verdict"}


def test_only_the_findings_step_binds_the_pull_request_number(gate):
    """SONAR-87: PULL_REQUEST_NUMBER is set on the findings step alone and not in the job's env"""
    binders = [
        (job_name, step["name"])
        for job_name, job in gate["jobs"].items()
        for step in job["steps"]
        if "PULL_REQUEST_NUMBER" in step.get("env", {})
    ]
    findings = step_named(gate["jobs"]["sonar"]["steps"], "Findings")
    assert binders == [("sonar", findings["name"])]
    assert "PULL_REQUEST_NUMBER" not in gate["jobs"]["sonar"].get("env", {})


def test_the_sonar_job_and_its_properties_step_run_for_every_actor(gate, sonar_steps):
    """SONAR-68: no if: on the sonar job or its properties step, so a Dependabot or fork run is never skipped"""
    assert "if" not in gate["jobs"]["sonar"]
    assert "if" not in step_named(sonar_steps, "Refuse a token")


@pytest.mark.parametrize(
    ("properties", "environment", "files"),
    [
        pytest.param(None, {}, {"quality/config.toml": '[gate]\nmandatory_jobs = ["check"]\nsonar = false\n'}, id="sonar switched off"),
        pytest.param(CLEAN_PROPERTIES, unserved_environment("workflow_dispatch", "claude/lane"), {}, id="a run SonarCloud serves nothing of"),
    ],
)
def test_the_scan_and_findings_skip_on_exactly_the_output_the_door_writes(
    monkeypatch, capsys, build_repo, tmp_path, sonar_steps, properties, environment, files
):
    """CALLER-9, SONAR-129: every token-holding step after the properties step skips only on the output and value the real door
    writes for a switched-off Sonar and for a run SonarCloud serves nothing of, and only through `!=`, so a missing output runs the scan."""
    step_output = tmp_path / "github_output"
    run_properties(
        monkeypatch, capsys, build_repo, properties=properties, environment=environment, step_output=step_output, extra_files=files
    )
    name, value = step_output.read_text().strip().split("=")
    preflight_id = step_named(sonar_steps, "Refuse a token")["id"]
    after = [step for step in sonar_steps if TOKEN_REFERENCE in str(step.get("env", {})) and step["name"] != step_named(sonar_steps, "Refuse a token")["name"]]
    assert [step["name"] for step in after] == [step_named(sonar_steps, "Scan")["name"], step_named(sonar_steps, "Findings")["name"]]
    assert [step.get("if") for step in after] == [f"steps.{preflight_id}.outputs.{name} != '{value}'"] * 2


def test_quality_passes_the_gate_exactly_the_secrets_it_declares_by_name(gate):
    """SONAR-83, SONAR-84: the caller job uses gate.yml and passes each secret the gate declares, and no other, as secrets.<the same name>"""
    caller = workflow("ci.yml")["jobs"]["quality"]
    assert caller["uses"] == f"$/{GATE_PATH}"
    assert caller["secrets"] == {name: f"${{{{ secrets.{name} }}}}" for name in gate[True]["workflow_call"]["secrets"]}


def test_quality_binds_its_own_scan_to_its_own_project(build_repo):
    """SONAR-59, SONAR-91: quality's own sonar-project.properties passes its own properties check once the tests job's report is there"""
    checkout = build_repo({sonar_properties.PROPERTIES_FILE: (ROOT / sonar_properties.PROPERTIES_FILE).read_text(encoding="utf-8"), "coverage.xml": "<coverage/>"})
    sonar_properties.check_properties(checkout, {"GITHUB_REPOSITORY": "overnightworks/quality", sonar.TOKEN_VARIABLE: "t"})


def test_a_missing_coverage_artifact_fails_the_download_the_job_and_so_the_verdict(gate):
    """SONAR-94: no step or job may continue on error, so a named artifact the run does not have fails the download, the sonar job and the verdict"""
    assert not any("continue-on-error" in step for step in gate["jobs"]["sonar"]["steps"])
    assert "continue-on-error" not in gate["jobs"]["sonar"]


def test_the_download_reads_the_declared_coverage_input_and_quality_passes_it_like_any_caller(gate):
    """SONAR-56, SONAR-90, SONAR-93: the download's condition and name read the one declared input, it has no repository special case, no run script reads an input and quality passes only declared inputs"""
    declared = set(gate[True]["workflow_call"]["inputs"])
    download = next(s for s in gate["jobs"]["sonar"]["steps"] if s.get("uses", "").startswith("actions/download-artifact"))
    read_by_condition, read_by_name = (set(re.findall(r"inputs\.([\w-]+)", str(download[key]))) for key in ("if", "with"))
    assert read_by_condition == read_by_name
    assert len(read_by_name) == 1
    assert read_by_name <= declared
    assert "overnightworks/quality" not in str(download)
    assert not any("inputs." in step.get("run", "") for job in gate["jobs"].values() for step in job["steps"])
    assert set(workflow("ci.yml")["jobs"]["quality"]["with"]) <= declared


def test_the_coverage_the_tests_upload_is_the_report_the_scan_reads():
    """SONAR-88, SONAR-89, SONAR-90, SONAR-91: the artifact ci.yml uploads is the one it hands the gate, the quality job needs the uploading job and the properties name the file inside it"""
    ci = workflow("ci.yml")
    uploads = [
        (job_name, step["with"])
        for job_name, job in ci["jobs"].items()
        for step in job.get("steps", [])
        if step.get("uses", "").startswith("actions/upload-artifact")
    ]
    assert [options["name"] for _, options in uploads] == [ci["jobs"]["quality"]["with"]["coverage-artifact"]]
    uploader, options = uploads[0]
    assert uploader in ci["jobs"]["quality"]["needs"]
    assert f"sonar.python.coverage.reportPaths={options['path']}" in (ROOT / "sonar-project.properties").read_text().splitlines()


def test_only_the_verdict_step_and_the_sonar_steps_bind_the_default_branch_from_the_event(gate):
    """SONAR-30, SONAR-31, SONAR-129, VERDICT-95: the properties step, the findings step and the verdict step read the default branch name from the event, never assume main, and no other step sees it"""
    binders = [
        (job_name, step["name"])
        for job_name, job in gate["jobs"].items()
        for step in job["steps"]
        if "DEFAULT_BRANCH" in step.get("env", {})
    ]
    deciders = [
        (job_name, step_named(gate["jobs"][job_name]["steps"], name))
        for job_name, name in (("sonar", "Refuse a token"), ("sonar", "Findings"), ("verdict", "Verdict"))
    ]
    assert binders == [(job_name, step["name"]) for job_name, step in deciders]
    assert len({step["env"]["DEFAULT_BRANCH"] for _, step in deciders}) == 1
    assert all("main" not in str(step) for _, step in deciders)


GUARDED_EXPRESSION = re.compile(r"\$\{\{ github\.event_name == '(?P<event>\w+)' && (?P<value>[\w.]+) \|\| '' \}\}")


@pytest.mark.parametrize("variable", ["GATE_PULL_REQUEST", "GATE_HEAD_SHA"])
def test_the_pull_requests_number_and_head_are_set_only_on_a_pull_request(gate, variable):
    """CALLER-10: on a pull request the step sets its number and head, each guarded by the pull_request event and naming a field
    of that pull request."""
    guarded = GUARDED_EXPRESSION.fullmatch(step_named(gate["jobs"]["verdict"]["steps"], "Verdict")["env"][variable])
    assert (guarded["event"], guarded["value"].startswith("github.event.pull_request.")) == ("pull_request", True)


def test_the_verdict_step_never_reads_the_events_base_sha(gate):
    """VERDICT-87: no variable of the verdict step names the event's base sha, which can still name the base of the pull request's last update."""
    env = step_named(gate["jobs"]["verdict"]["steps"], "Verdict")["env"]
    assert [name for name, value in env.items() if "pull_request.base.sha" in str(value)] == []
