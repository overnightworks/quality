import json
import re
import sys
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import quote

import pytest
import yaml

from quality import gate_calls
from tests.support.workflow_steps import (
    FORMAT_STEP,
    WORKFLOWS,
    Answer,
    FakeGh,
    StepRun,
    run_step,
    step,
    step_environment,
    step_names,
    step_script,
    workflow,
    write_executable,
    write_recording_tool,
)

pytestmark = pytest.mark.integration

REF_STEP = "Refuse any ref but main"
HEAD_STEP = "Refuse unless the commit is still main's head"
TAG_STEP = "Refuse a tag that exists"
TAGGED_STEP = "Refuse a commit that already carries a release tag"
CI_STEP = "Refuse unless CI's newest push run on the commit is green with a green quality verdict"
SLEEP = """\
#!{python}
import json, sys
from pathlib import Path

home = Path(__file__).parent
with (home / "sleeps.log").open("a") as sleeps:
    sleeps.write(sys.argv[1] + "\\n")
plan = home / "later_runs.json"
if plan.exists():
    later = json.loads(plan.read_text())
    taken = len((home / "sleeps.log").read_text().splitlines())
    answers = json.loads((home / "answers.json").read_text())
    answers[later["request"]]["body"] = later["bodies"][min(taken, len(later["bodies"])) - 1]
    (home / "answers.json").write_text(json.dumps(answers))
"""
MERGED_STEP = "Refuse a commit its pull request merged without a green quality verdict"
ADVISORIES_STEP = "Refuse a commit whose dependencies are not clean today"


def around_the_merge(minutes: int = 0) -> str:
    """A GitHub timestamp this many minutes after the merge (before it when negative)."""
    return (datetime(2026, 11, 6, 10, tzinfo=UTC) + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class Dispatch:
    repository: str
    commit: str
    version: str


@pytest.fixture
def dispatch() -> Dispatch:
    return Dispatch("acme/widgets", "a1" * 20, "1.2.3")


@pytest.fixture(scope="module")
def gate() -> dict:
    return workflow("release-gate.yml")


def gate_caller() -> tuple[str, str]:
    """The file name of the workflow that calls `gate.yml` and the name its caller job gives the check."""
    for path in sorted(WORKFLOWS.glob("*.yml")):
        for job_id, job in yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"].items():
            if job.get("uses", "").endswith("/gate.yml"):
                return path.name, job.get("name", job_id)
    raise AssertionError("no workflow calls gate.yml")


def verdict_check_name() -> str:
    jobs = workflow("gate.yml")["jobs"]
    verdict_job = next(
        job_id for job_id, job in jobs.items() if any("quality verdict" in step.get("run", "") for step in job["steps"])
    )
    return f"{gate_caller()[1]} / {jobs[verdict_job].get('name', verdict_job)}"


def ci_runs(*id_status_conclusion: tuple[int, str, str | None]) -> dict:
    return {
        "workflow_runs": [
            {"id": run, "status": status, "conclusion": conclusion} for run, status, conclusion in id_status_conclusion
        ]
    }


def run_jobs(*name_conclusion: tuple[str, str | None]) -> dict:
    return {"jobs": [{"name": name, "conclusion": conclusion} for name, conclusion in name_conclusion]}


def merged_pull(number: int, head: str, merged_at: str | None, base: str = "main") -> dict:
    return {"number": number, "head": {"sha": head}, "merged_at": merged_at, "base": {"ref": base}}


def check_runs(*id_conclusion_completed_at: tuple[int, str | None, str | None]) -> dict:
    return {
        "check_runs": [
            {"id": run, "conclusion": conclusion, "completed_at": completed}
            for run, conclusion, completed in id_conclusion_completed_at
        ]
    }


def tags(*name_commit: tuple[str, str]) -> list[dict]:
    return [{"name": name, "commit": {"sha": commit}} for name, commit in name_commit]


def requests_of(dispatch: Dispatch) -> dict[str, tuple[str, ...]]:
    api = f"repos/{dispatch.repository}"
    return {
        "main": ("api", f"{api}/commits/main"),
        "refs": ("api", f"{api}/git/matching-refs/tags/v{dispatch.version}"),
        "tags": ("api", "--paginate", f"{api}/tags?per_page=100"),
        "runs": (
            "api",
            f"{api}/actions/workflows/{gate_caller()[0]}/runs?event=push&branch=main&head_sha={dispatch.commit}&per_page=100",
        ),
        "pulls": ("api", f"{api}/commits/{dispatch.commit}/pulls"),
        "check_runs": (
            "api",
            f"{api}/commits/{{head}}/check-runs?check_name={quote(verdict_check_name(), safe='')}&filter=all&per_page=100",
        ),
        "jobs": ("api", f"{api}/actions/runs/{{run}}/jobs?per_page=100"),
    }


def green_answers(dispatch: Dispatch, **replaced: object) -> dict[tuple[str, ...], Answer]:
    """Every read a passing gate makes. `replaced` swaps one body by name; `jobs` and `check_runs` take {id: body}."""
    head = "b2" * 20
    bodies = {
        "main": {"sha": dispatch.commit},
        "refs": [],
        "tags": tags(("v1.2.2", "c3" * 20)),
        "runs": ci_runs((7, "completed", "success")),
        "pulls": [merged_pull(9, head, around_the_merge())],
        "jobs": {7: run_jobs((verdict_check_name(), "success"))},
        "check_runs": {head: check_runs((1, "success", around_the_merge(-60)))},
    } | replaced
    requests = requests_of(dispatch)
    answers = {requests[name]: Answer(body) for name, body in bodies.items() if name not in {"jobs", "check_runs"}}
    answers |= {
        tuple(part.format(run=run) for part in requests["jobs"]): Answer(body) for run, body in bodies["jobs"].items()
    }
    answers |= {
        tuple(part.format(head=pull_head) for part in requests["check_runs"]): Answer(body)
        for pull_head, body in bodies["check_runs"].items()
    }
    return answers


def default_form(gate: dict) -> str:
    return gate[True]["workflow_call"]["inputs"]["form"]["default"]


def grammar_for(gate: dict, dispatch: Dispatch, directory: Path, form: str) -> str:
    """The grammar the format step hands on for `form`, read from its output."""
    valid_version = {"X.Y.Z": "1.2.3", "YYYY.MM.DD.N": "2026.11.06.1"}[form]
    result = run_gate_step(gate, FORMAT_STEP, dispatch, directory / "form", VERSION=valid_version, FORM=form)
    assert result.outputs.startswith("grammar=")
    return result.outputs.removeprefix("grammar=").removesuffix("\n")


def run_gate_step(
    gate: dict,
    name: str,
    dispatch: Dispatch,
    directory: Path,
    answers: dict | None = None,
    later_runs: tuple[dict, ...] = (),
    **scenario: str,
) -> StepRun:
    """Runs one step against the fake `gh`. A `sleep` that only records its argument is on PATH, and each call of it
    makes the next of `later_runs` the answer to CI's runs request, the last one repeating."""
    defaults = {
        "GH_TOKEN": "token",
        "VERSION": dispatch.version,
        "COMMIT": dispatch.commit,
        "GITHUB_REPOSITORY": dispatch.repository,
        "FORM": default_form(gate),
    }
    if name == TAGGED_STEP and "RELEASE_FORM" not in scenario:
        form = scenario.get("FORM", defaults["FORM"])
        defaults["RELEASE_FORM"] = grammar_for(gate, dispatch, directory, form)
    environment = step_environment(gate, "gate", name, **(defaults | scenario))
    fake = FakeGh(directory / "tools", green_answers(dispatch) if answers is None else answers)
    write_executable(fake.directory / "sleep", SLEEP.format(python=sys.executable))
    if later_runs:
        request = json.dumps(list(requests_of(dispatch)["runs"]))
        (fake.directory / "later_runs.json").write_text(json.dumps({"request": request, "bodies": list(later_runs)}))
    work = directory / "work"
    work.mkdir()
    return run_step(step_script(gate, "gate", name), work, environment, fake.directory)


def sleeps_of(directory: Path) -> list[int]:
    """The seconds each `sleep` of the step asked for."""
    record = directory / "tools" / "sleeps.log"
    return [int(seconds) for seconds in record.read_text().split()] if record.exists() else []


def outcome(result: StepRun) -> tuple[int, str, str]:
    """The exit code, stderr and step outputs; the gate prints nothing to stdout in any scenario."""
    assert result.stdout == ""
    return result.returncode, result.stderr, result.outputs


def test_no_gate_job_or_step_is_skippable(gate):
    """GATE-3."""
    parts = [part for job in gate["jobs"].values() for part in (job, *job["steps"])]
    assert not [part for part in parts if "if" in part or "continue-on-error" in part]


def refused(line: str) -> str:
    return f"Refused: {line}\n"


@pytest.mark.parametrize(
    ("reference", "passes"),
    [
        ("refs/heads/main", True),
        ("refs/heads/feature", False),
        ("refs/heads/main2", False),
        ("refs/heads/maintenance", False),
        ("refs/tags/v1.2.3", False),
        ("refs/pull/7/merge", False),
    ],
    ids=[
        "main",
        "another branch",
        "a longer name starting with main",
        "a branch named maintenance",
        "a tag",
        "a pull request ref",
    ],
)
def test_only_a_dispatch_from_main_passes_the_ref_gate(gate, dispatch, tmp_path, reference, passes):
    """GATE-11, GATE-12."""
    result = run_gate_step(gate, REF_STEP, dispatch, tmp_path, DISPATCH_REF=reference)
    expected = (
        (0, "", "") if passes else (1, refused(f"dispatched from {reference}, a release is dispatched from main."), "")
    )
    assert outcome(result) == expected


@pytest.mark.parametrize(
    "version",
    [
        "0.21",
        "v0.21.0",
        "0.21.0-rc1",
        "01.2.3",
        "1.02.3",
        "1.2.03",
        "0.21.0; touch planted",
        "$(touch planted)",
        "",
        "0.21.0\n0.21.0",
        "1x2.3",
        "1.2x3",
        "\u0967.2.3",
        "1.2.\u0969",
        "1.\u0967.3",
        "1\u0967.2.3",
        "1.2\u0967.3",
        "1.2.3\u0967",
    ],
    ids=[
        "two parts",
        "a v",
        "a suffix",
        "leading zero major",
        "leading zero minor",
        "leading zero patch",
        "a command after",
        "a substitution",
        "empty",
        "two lines",
        "a letter for the first dot",
        "a letter for the second dot",
        "a Devanagari digit as major",
        "a Devanagari digit as patch",
        "a Devanagari digit as minor",
        "a Devanagari digit after an ASCII digit in the major",
        "a Devanagari digit after an ASCII digit in the minor",
        "a Devanagari digit after an ASCII digit in the patch",
    ],
)
def test_a_malformed_version_is_refused(gate, dispatch, tmp_path, version):
    """GATE-4, GATE-7, GATE-11, GATE-13."""
    result = run_gate_step(gate, FORMAT_STEP, dispatch, tmp_path, VERSION=version)
    assert outcome(result) == (1, refused("the version is not X.Y.Z, each part a number without leading zeros."), "")
    assert not (tmp_path / "work" / "planted").exists()


@pytest.mark.parametrize("version", ["0.0.0", "0.21.0", "10.200.3000"])
def test_a_full_version_passes_the_format_gate(gate, dispatch, tmp_path, version):
    """GATE-7."""
    result = run_gate_step(gate, FORMAT_STEP, dispatch, tmp_path / "run", VERSION=version)
    assert outcome(result) == (0, "", f"grammar={grammar_for(gate, dispatch, tmp_path, 'X.Y.Z')}\n")


def versions_with_every_digit() -> list[str]:
    """Each leading digit 1-9 followed by every continuation digit, in each of the three parts."""
    parts = [f"{leading}0123456789" for leading in "123456789"]
    return [
        ".".join(part if position == index else "0" for index in range(3)) for position in range(3) for part in parts
    ]


@pytest.mark.parametrize("version", versions_with_every_digit())
def test_every_digit_is_accepted_in_every_part_of_the_version(gate, dispatch, tmp_path, version):
    """GATE-7."""
    result = run_gate_step(gate, FORMAT_STEP, dispatch, tmp_path / "run", VERSION=version)
    assert outcome(result) == (0, "", f"grammar={grammar_for(gate, dispatch, tmp_path, 'X.Y.Z')}\n")


@pytest.mark.parametrize("version", versions_with_every_digit())
def test_a_release_tag_with_every_digit_in_every_part_is_recognised(gate, dispatch, tmp_path, version):
    """GATE-10, GATE-11, GATE-18."""
    answers = green_answers(dispatch, tags=tags((f"v{version}", dispatch.commit)))
    result = run_gate_step(gate, TAGGED_STEP, dispatch, tmp_path, answers)
    assert outcome(result) == (1, refused(f"{dispatch.commit} already carries the release tag v{version}."), "")


@pytest.mark.parametrize("version", ["2026.11.06.1", "2026.12.31.12", "2026.01.01.10", "2026.10.20.1", "2026.11.30.1"])
def test_a_dated_version_passes_the_format_gate(gate, dispatch, tmp_path, version):
    """GATE-8."""
    result = run_gate_step(gate, FORMAT_STEP, dispatch, tmp_path / "run", VERSION=version, FORM="YYYY.MM.DD.N")
    assert outcome(result) == (0, "", f"grammar={grammar_for(gate, dispatch, tmp_path, 'YYYY.MM.DD.N')}\n")


@pytest.mark.parametrize(
    "version",
    [
        "2026.11.06.0",
        "2026.11.06.01",
        "2026.1.06.1",
        "2026.11.6.1",
        "2026.00.06.1",
        "2026.13.06.1",
        "2026.11.00.1",
        "2026.11.32.1",
        "2026.11.40.1",
        "v2026.11.06.1",
        "2026.11.06",
        "1.2.3",
        "2026.11.06.1$(touch planted)",
        "\u0966026.11.06.1",
        "026.11.06.1",
        "02026.11.06.1",
        "2026.11.06.1\n2026.11.06.1",
    ],
    ids=[
        "N is 0",
        "N with a leading zero",
        "a one-digit month",
        "a one-digit day",
        "month 00",
        "month 13",
        "day 00",
        "day 32",
        "day 40",
        "a v",
        "three parts",
        "an X.Y.Z version",
        "a substitution",
        "a Devanagari digit in the year",
        "a three-digit year",
        "a five-digit year",
        "two lines",
    ],
)
def test_a_malformed_dated_version_is_refused(gate, dispatch, tmp_path, version):
    """GATE-4, GATE-8, GATE-11, GATE-15."""
    result = run_gate_step(gate, FORMAT_STEP, dispatch, tmp_path, VERSION=version, FORM="YYYY.MM.DD.N")
    assert outcome(result) == (
        1,
        refused(
            "the version is not YYYY.MM.DD.N, month 01 to 12, day 01 to 31, N a number from 1 without leading zeros."
        ),
        "",
    )
    assert not (tmp_path / "work" / "planted").exists()


def test_a_dated_version_is_refused_under_the_default_form(gate, dispatch, tmp_path):
    """GATE-9, GATE-11, GATE-13."""
    result = run_gate_step(gate, FORMAT_STEP, dispatch, tmp_path, VERSION="2026.11.06.1")
    assert outcome(result) == (1, refused("the version is not X.Y.Z, each part a number without leading zeros."), "")


@pytest.mark.parametrize("form", ["x.y.z", "", "^.*$"], ids=["lower case", "empty", "a regex"])
def test_an_unknown_form_is_refused(gate, dispatch, tmp_path, form):
    """GATE-6, GATE-11, GATE-14."""
    result = run_gate_step(gate, FORMAT_STEP, dispatch, tmp_path, FORM=form)
    assert outcome(result) == (1, refused(f"the form {form} is neither X.Y.Z nor YYYY.MM.DD.N."), "")
    assert result.calls == []


def test_the_form_is_judged_before_any_step_reads_the_repository(gate):
    """GATE-6."""
    names = step_names(gate, "gate")
    reading = [name for name in names if "gh " in step_script(gate, "gate", name)]
    assert reading
    assert all(names.index(FORMAT_STEP) < names.index(name) for name in reading)


def dated_versions_with_every_digit() -> list[str]:
    """Every digit in each year digit, the day's units and each position of N."""
    digits = "0123456789"
    years = [f"{digit * 4}.11.06.1" for digit in digits]
    units = [f"2026.11.1{digit}.1" for digit in digits]
    counts = [f"2026.11.06.{leading}{digit}" for leading in "123456789" for digit in digits]
    return years + units + counts


@pytest.mark.parametrize("version", dated_versions_with_every_digit())
def test_every_digit_is_accepted_in_every_free_part_of_a_dated_version(gate, dispatch, tmp_path, version):
    """GATE-8."""
    result = run_gate_step(gate, FORMAT_STEP, dispatch, tmp_path / "run", VERSION=version, FORM="YYYY.MM.DD.N")
    assert outcome(result) == (0, "", f"grammar={grammar_for(gate, dispatch, tmp_path, 'YYYY.MM.DD.N')}\n")


@pytest.mark.parametrize("case", ["pass", "main moved", "another repository's main"])
def test_the_commit_must_still_be_main_s_head(gate, dispatch, tmp_path, case):
    """GATE-11, GATE-16."""
    moved_to = "d4" * 20
    answers = {
        "pass": green_answers(dispatch),
        "main moved": green_answers(dispatch, main={"sha": moved_to}),
        "another repository's main": green_answers(dispatch),
    }[case]
    foreign = {"GITHUB_REPOSITORY": "other/repo"} if case == "another repository's main" else {}
    result = run_gate_step(gate, HEAD_STEP, dispatch, tmp_path, answers, **foreign)
    expected = {
        "pass": (0, "", ""),
        "main moved": (1, refused(f"main moved from {dispatch.commit} to {moved_to} after the dispatch."), ""),
        "another repository's main": (1, "gh: Not Found (HTTP 404)\n", ""),
    }[case]
    assert outcome(result) == expected


@pytest.mark.parametrize(
    ("existing", "passes"),
    [([], True), (["refs/tags/v1.2.30"], True), (["refs/tags/v1.2.3"], False)],
    ids=["no tag", "a longer tag name", "the tag exists"],
)
def test_a_version_whose_tag_exists_is_refused(gate, dispatch, tmp_path, existing, passes):
    """GATE-11, GATE-17."""
    result = run_gate_step(
        gate, TAG_STEP, dispatch, tmp_path, green_answers(dispatch, refs=[{"ref": ref} for ref in existing])
    )
    expected = (0, "", "") if passes else (1, refused(f"the tag v{dispatch.version} exists."), "")
    assert outcome(result) == expected


@pytest.mark.parametrize(
    ("form", "listed", "refused_tag"),
    [
        ("X.Y.Z", [], None),
        ("X.Y.Z", [("v1.2.2", True)], "v1.2.2"),
        ("X.Y.Z", [("v2026.11.06.1", True), ("v1.2.2", True)], "v1.2.2"),
        ("X.Y.Z", [("v1.2.2", True), ("v2026.11.06.1", True)], "v1.2.2"),
        ("X.Y.Z", [("v1.2.2", False)], None),
        ("X.Y.Z", [("v2026.11.05.1", True)], None),
        ("X.Y.Z", [("1.2.2", True)], None),
        ("X.Y.Z", [("v1.02.2", True)], None),
        ("YYYY.MM.DD.N", [("v2026.11.05.1", True)], "v2026.11.05.1"),
        ("YYYY.MM.DD.N", [("v1.2.2", True)], None),
        ("YYYY.MM.DD.N", [("v2026.11.05.0", True)], None),
    ],
    ids=[
        "no tag at the commit",
        "a release tag at the commit",
        "a dated tag then a release tag at the commit",
        "a release tag then a dated tag at the commit",
        "a release tag at another commit",
        "only a dated tag at the commit",
        "a tag without v",
        "a release tag with a leading zero at the commit",
        "a dated tag at the commit",
        "only an X.Y.Z tag at the commit",
        "a dated tag with N of 0",
    ],
)
def test_a_commit_that_already_carries_a_release_tag_is_refused(gate, dispatch, tmp_path, form, listed, refused_tag):
    """GATE-10, GATE-11, GATE-18."""
    answers = green_answers(
        dispatch, tags=tags(*((name, dispatch.commit if at_commit else "c3" * 20) for name, at_commit in listed))
    )
    result = run_gate_step(gate, TAGGED_STEP, dispatch, tmp_path, answers, FORM=form)
    expected = (
        (1, refused(f"{dispatch.commit} already carries the release tag {refused_tag}."), "")
        if refused_tag
        else (0, "", "")
    )
    assert outcome(result) == expected


def ci_scenarios(verdict: str) -> dict[str, tuple[dict, str | None]]:
    """Each id: what replaces the green reads, and the refusal line (None when the step passes)."""

    def scenario(runs: dict, verdict_conclusion: str | None = "success", run: int = 7) -> dict:
        jobs = run_jobs((verdict, verdict_conclusion)) if verdict_conclusion else run_jobs(("tests", "success"))
        return {"runs": runs, "jobs": {run: jobs}}

    green = ci_runs((7, "completed", "success"))
    return {
        "green": (scenario(green), None),
        "no run": (scenario(ci_runs()), "CI has no push run on {commit}."),
        "failure": (scenario(ci_runs((7, "completed", "failure"))), "CI's push run 7 concluded failure."),
        "cancelled": (scenario(ci_runs((7, "completed", "cancelled"))), "CI's push run 7 concluded cancelled."),
        "the verdict missing": (scenario(green, None), "the quality / verdict of CI's push run 7 is missing."),
        "the verdict failed": (scenario(green, "failure"), "the quality / verdict of CI's push run 7 is failure."),
        "the verdict skipped": (scenario(green, "skipped"), "the quality / verdict of CI's push run 7 is skipped."),
        "the newest run decides, failed run first": (
            scenario(ci_runs((8, "completed", "failure"), (7, "completed", "success"))),
            "CI's push run 8 concluded failure.",
        ),
        "the newest run decides, failed run last": (
            scenario(ci_runs((7, "completed", "success"), (8, "completed", "failure"))),
            "CI's push run 8 concluded failure.",
        ),
        "the newest run is the highest number, not the last in text order": (
            scenario(ci_runs((9, "completed", "success"), (10, "completed", "failure")), run=9),
            "CI's push run 10 concluded failure.",
        ),
        "the newest run decides, green run first": (
            scenario(ci_runs((8, "completed", "success"), (7, "completed", "failure")), run=8),
            None,
        ),
        "the newest run decides, green run last": (
            scenario(ci_runs((7, "completed", "failure"), (8, "completed", "success")), run=8),
            None,
        ),
    }


@pytest.mark.parametrize("case", list(ci_scenarios("")))
def test_the_newest_push_run_must_be_green_with_a_green_verdict(gate, dispatch, tmp_path, case):
    """GATE-11, GATE-19, GATE-21, GATE-22, GATE-27."""
    replaced, refusal = ci_scenarios(verdict_check_name())[case]
    result = run_gate_step(gate, CI_STEP, dispatch, tmp_path, green_answers(dispatch, **replaced))
    expected = (1, refused(refusal.format(commit=dispatch.commit)), "") if refusal else (0, "", "")
    assert outcome(result) == expected


def wait_limit_minutes(gate: dict) -> int:
    return int(step(gate, "gate", CI_STEP)["env"]["WAIT_LIMIT_MINUTES"])


def waits(verdict: str) -> dict[str, tuple[tuple[dict, ...], dict, int, str | None]]:
    """Each id: the runs CI reports after each sleep, what replaces the green reads, the sleeps made and the refusal."""
    queued, running = ci_runs((7, "queued", None)), ci_runs((7, "in_progress", None))
    success, failure = ci_runs((7, "completed", "success")), ci_runs((7, "completed", "failure"))
    red_verdict = {"jobs": {7: run_jobs((verdict, "failure"))}}
    return {
        "a completed run is judged without a wait": ((), {"runs": success}, 0, None),
        "a queued run that completes green passes": ((success,), {"runs": queued}, 1, None),
        "a run that is queued, then running, then green passes": ((running, success), {"runs": queued}, 2, None),
        "a run that completes red is refused as red": (
            (running, failure),
            {"runs": running},
            2,
            "CI's push run 7 concluded failure.",
        ),
        "a run that completes green with a red verdict is refused as red": (
            (success,),
            {"runs": queued} | red_verdict,
            1,
            "the quality / verdict of CI's push run 7 is failure.",
        ),
    }


@pytest.mark.parametrize("case", list(waits("")))
def test_the_gate_waits_for_the_push_run_and_judges_it_once_it_completes(gate, dispatch, tmp_path, case):
    """GATE-21, GATE-22, GATE-28."""
    later_runs, replaced, sleeps, refusal = waits(verdict_check_name())[case]
    answers = green_answers(dispatch, **replaced)
    result = run_gate_step(gate, CI_STEP, dispatch, tmp_path, answers, later_runs)
    assert outcome(result) == ((1, refused(refusal), "") if refusal else (0, "", ""))
    assert len(sleeps_of(tmp_path)) == sleeps
    assert all(seconds >= 60 for seconds in sleeps_of(tmp_path))


@pytest.mark.parametrize("status", ["queued", "in_progress"])
def test_a_push_run_still_open_when_the_limit_runs_out_is_refused_naming_the_run_and_the_limit(
    gate, dispatch, tmp_path, status
):
    """GATE-20, GATE-28."""
    limit = 3
    answers = green_answers(dispatch, runs=ci_runs((7, status, None)))
    result = run_gate_step(gate, CI_STEP, dispatch, tmp_path, answers, WAIT_LIMIT_MINUTES=str(limit))
    assert outcome(result) == (1, refused(f"CI's push run 7 is still {status} after {limit} minutes."), "")
    assert sum(sleeps_of(tmp_path)) == limit * 60
    assert all(seconds >= 60 for seconds in sleeps_of(tmp_path))


def test_the_job_outlasts_the_wait_limit(gate):
    """GATE-28."""
    assert gate["jobs"]["gate"]["timeout-minutes"] > wait_limit_minutes(gate)


@pytest.mark.parametrize("ignored_run", ["another commit's run", "a pull request run"])
def test_a_run_of_another_commit_or_event_is_no_push_run_on_the_commit(gate, dispatch, tmp_path, ignored_run):
    """GATE-11, GATE-19."""
    requests = requests_of(dispatch)
    other_query = {
        "another commit's run": requests["runs"][1].replace(dispatch.commit, "e5" * 20),
        "a pull request run": requests["runs"][1].replace("event=push", "event=pull_request"),
    }[ignored_run]
    answers = green_answers(dispatch, runs=ci_runs()) | {
        ("api", other_query): Answer(ci_runs((7, "completed", "success")))
    }
    result = run_gate_step(gate, CI_STEP, dispatch, tmp_path, answers)
    assert outcome(result) == (1, refused(f"CI has no push run on {dispatch.commit}."), "")


def merged_head() -> str:
    return "b2" * 20


def red_verdict(verdict: str) -> str:
    return (
        f"pull request #9 merged with quality / verdict {verdict}; release the next commit merged with a green verdict."
    )


def merged_scenario(pulls: list[dict] | None = None, runs: tuple = ((1, "success", around_the_merge(-60)),)) -> dict:
    return {
        "pulls": [merged_pull(9, merged_head(), around_the_merge())] if pulls is None else pulls,
        "check_runs": {merged_head(): check_runs(*runs)},
    }


def newest_run_scenarios() -> dict[str, tuple[dict, str | None]]:
    return {
        "the newest check run is the highest number, not the last in text order": (
            merged_scenario(runs=((9, "success", around_the_merge(-60)), (10, "failure", around_the_merge(-30)))),
            red_verdict("failure"),
        ),
        "the newest check run is the highest number, not the last to complete": (
            merged_scenario(runs=((1, "success", around_the_merge(-10)), (2, "failure", around_the_merge(-50)))),
            red_verdict("failure"),
        ),
    }


def merge_scenarios() -> dict[str, tuple[dict, str | None]]:
    """Each id: what replaces the green reads, and the refusal line (None when the step passes)."""
    head = merged_head()
    scenario = merged_scenario
    no_single_pull = "no single pull request merged {commit} into main."
    return {
        "green": (scenario(), None),
        "no pull request": (scenario([]), no_single_pull),
        "an open pull request only": (scenario([merged_pull(9, head, None)]), no_single_pull),
        "merged into another base": (
            scenario([merged_pull(9, head, around_the_merge(), base="develop")]),
            no_single_pull,
        ),
        "two merged pull requests": (
            scenario([merged_pull(9, head, around_the_merge()), merged_pull(10, head, around_the_merge())]),
            no_single_pull,
        ),
        "the verdict failed": (scenario(runs=((1, "failure", around_the_merge(-60)),)), red_verdict("failure")),
        "no verdict check run": (scenario(runs=()), red_verdict("missing")),
        "a re-run after the merge does not lift the refusal": (
            scenario(runs=((1, "failure", around_the_merge(-60)), (2, "success", around_the_merge(30)))),
            red_verdict("failure"),
        ),
        "a re-run before the merge decides": (
            scenario(runs=((1, "failure", around_the_merge(-60)), (2, "success", around_the_merge(-30)))),
            None,
        ),
        "a re-run before the merge decides, listed newest first": (
            scenario(runs=((2, "success", around_the_merge(-30)), (1, "failure", around_the_merge(-60)))),
            None,
        ),
        "a verdict completed at the merge counts": (scenario(runs=((1, "success", around_the_merge()),)), None),
        "a failure completed at the merge overrides an earlier success": (
            scenario(runs=((1, "success", around_the_merge(-60)), (2, "failure", around_the_merge()))),
            red_verdict("failure"),
        ),
        "a run unfinished at the merge does not count": (
            scenario(runs=((1, "success", around_the_merge(-60)), (2, None, None))),
            None,
        ),
        "no check run finished by the merge": (
            scenario(runs=((1, "success", around_the_merge(30)),)),
            red_verdict("missing"),
        ),
    }


@pytest.mark.parametrize("case", list(merge_scenarios() | newest_run_scenarios()))
def test_a_commit_its_pull_request_merged_red_is_never_released(gate, dispatch, tmp_path, case):
    """GATE-2, GATE-11, GATE-23, GATE-24, GATE-25, GATE-27."""
    replaced, refusal = (merge_scenarios() | newest_run_scenarios())[case]
    result = run_gate_step(gate, MERGED_STEP, dispatch, tmp_path, green_answers(dispatch, **replaced))
    if refusal:
        assert outcome(result) == (1, refused(refusal.format(commit=dispatch.commit)), "")
    else:
        assert outcome(result) == (0, "", f"commit={dispatch.commit}\n")


def test_the_gate_asks_for_the_check_the_gate_s_caller_contract_names(gate, dispatch, tmp_path):
    """GATE-26."""
    only_that_name = {7: run_jobs((verdict_check_name(), "success"))}
    result = run_gate_step(gate, CI_STEP, dispatch, tmp_path, green_answers(dispatch, jobs=only_that_name))
    assert outcome(result) == (0, "", "")


def test_the_gate_hands_on_the_commit_its_last_step_wrote(gate):
    """GATE-2."""
    job = gate["jobs"]["gate"]
    last = job["steps"][-1]["id"]
    for name, output in gate[True]["workflow_call"]["outputs"].items():
        assert output["value"] == f"${{{{ jobs.gate.outputs.{name} }}}}"
        assert job["outputs"][name] == f"${{{{ steps.{last}.outputs.{name} }}}}"


def test_the_gate_judges_the_dispatched_commit_and_version(gate):
    """GATE-4."""
    assert gate["jobs"]["gate"]["env"] == {
        "GH_TOKEN": "${{ github.token }}",
        "VERSION": "${{ inputs.version }}",
        "COMMIT": "${{ github.sha }}",
        "FORM": "${{ inputs.form }}",
    }
    assert step(gate, "gate", FORMAT_STEP)["id"] == "form"
    assert step(gate, "gate", TAGGED_STEP)["env"] == {"RELEASE_FORM": "${{ steps.form.outputs.grammar }}"}
    assert "$RELEASE_FORM" in step_script(gate, "gate", TAGGED_STEP)
    patterns = [
        pattern
        for name in step_names(gate, "gate")
        for pattern in re.findall(r"=~\s*(\S+)", step(gate, "gate", name).get("run", ""))
    ]
    assert patterns == ["$grammar", "$RELEASE_FORM"]


def test_the_version_grammar_holds_no_range_whose_meaning_follows_the_locale(gate):
    """GATE-5."""
    grammars = step(gate, "gate", FORMAT_STEP)["env"]
    assert set(grammars) == {"X_Y_Z", "YYYY_MM_DD_N"}
    brackets = [bracket for grammar in grammars.values() for bracket in re.findall(r"\[[^\]]*\]", grammar)]
    assert brackets
    assert not [bracket for bracket in brackets if "-" in bracket]


def test_the_ref_gate_reads_the_dispatch_ref(gate):
    """GATE-4."""
    assert step(gate, "gate", REF_STEP)["env"] == {"DISPATCH_REF": "${{ github.ref }}"}


@pytest.mark.parametrize(
    ("status", "refusal"),
    [
        (0, None),
        (1, "the dependencies of {commit} are not clean today; the rows above name each finding and its fix."),
        (2, "the dependencies of {commit} cannot be judged; the lines above name the cause."),
        (130, "the dependencies of {commit} cannot be judged; the lines above name the cause."),
    ],
    ids=["clean", "a finding", "no judgement", "any other exit"],
)
def test_only_a_commit_whose_dependencies_are_clean_today_passes_the_advisories_step(
    gate, dispatch, tmp_path, status, refusal
):
    """GATE-11, GATE-29, GATE-32, GATE-33."""
    tools = tmp_path / "tools"
    tools.mkdir()
    write_recording_tool(tools / "quality", then=f'print("a row of quality")\nsys.exit({status})\n')
    environment = step_environment(gate, "advisories", ADVISORIES_STEP, COMMIT=dispatch.commit)
    result = run_step(step_script(gate, "advisories", ADVISORIES_STEP), tmp_path, environment, tools)
    assert result.calls == [["check", "dependencies"]]
    returncode, stderr = (1, refused(refusal.format(commit=dispatch.commit))) if refusal else (0, "")
    assert result.returncode == returncode
    assert result.stderr == stderr
    assert result.stdout == "a row of quality\n"


def test_the_advisories_job_judges_the_gated_commit_once_the_gate_passed(gate):
    """GATE-29, GATE-31."""
    job = gate["jobs"]["advisories"]
    assert job["needs"] == "gate"
    assert job["permissions"] == {"contents": "read"}
    checkout, install, judge = job["steps"]
    assert checkout["uses"].startswith("actions/checkout@")
    assert install["uses"] == f"$/{gate_calls.INSTALL_PATH}"
    assert judge["name"] == ADVISORIES_STEP
    dispatched = gate["jobs"]["gate"]["env"]["COMMIT"]
    assert checkout["with"]["ref"] == dispatched
    assert checkout["with"]["persist-credentials"] is False
    assert "repository" not in checkout["with"]
    assert judge["env"] == {"COMMIT": dispatched}
    assert not re.search(r"secrets\.|github\.token", json.dumps(job))


def test_the_gate_holds_only_read_permissions(gate):
    """GATE-1."""
    assert gate["permissions"] == {}
    assert {level for job in gate["jobs"].values() for level in job["permissions"].values()} == {"read"}
