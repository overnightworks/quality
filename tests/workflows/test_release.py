import shlex
import subprocess
import tomllib
from pathlib import Path

import pytest
import yaml
from packaging.specifiers import SpecifierSet
from packaging.version import Version
from verify_release import RELEASE_TAG

from tests.support.git_repositories import git, head_commit, make_repo
from tests.support.workflow_steps import (
    FORMAT_STEP,
    WORKFLOWS,
    FakeGh,
    run_step,
    step,
    step_environment,
    step_names,
    step_script,
    workflow,
    write_executable,
)

pytestmark = pytest.mark.integration

TAG_STEP = "Tag the gated commit in this checkout"
BUILD_STEP = "Build the wheel set and install it from its files"
VERIFY_STEP = "Refuse unless the commit, tagged here, is the release its version names"
KEEP_STEP = "Keep the wheel set for the tag job"
CHECKOUT_STEP = "Check out the dispatched commit with its history and tags"
REFUSE_STEP = "Refuse unless the checkout is the commit the gate judged"


@pytest.fixture(scope="module")
def release() -> dict:
    return workflow("release.yml")


SEEN_BY_PYTHON = """\
#!/bin/sh
echo "$* | $(git tag --list)" >> "$(dirname "$0")/python.seen"
[ "$1" = "{failing}" ] && exit 1
exit 0
"""


def build_arguments(loaded: dict, job: str) -> list[str]:
    """The words of the job's build step after the script."""
    words = shlex.split(step_script(loaded, job, BUILD_STEP))
    return words[words.index("scripts/build_wheel_set.py") + 1 :]


def wheel_set_environment(loaded: dict, runner_temp: Path) -> Path:
    """The directory the build installs the wheel set into, as the build step names it."""
    arguments = build_arguments(loaded, "build")
    return Path(arguments[arguments.index("--venv") + 1].replace("$RUNNER_TEMP", str(runner_temp)))


def checkout_of_gated_commit(directory: Path) -> tuple[Path, str]:
    (directory / "checkout").mkdir()
    checkout = make_repo(directory / "checkout", {"README": "the gated commit\n"})
    return checkout, head_commit(checkout)


def run_tag_step(release: dict, directory: Path, version: str) -> tuple[object, Path, str]:
    checkout, commit = checkout_of_gated_commit(directory)
    environment = step_environment(release, "build", TAG_STEP, VERSION=version, COMMIT=commit)
    return run_step(step_script(release, "build", TAG_STEP), checkout, environment, directory), checkout, commit


def run_verify_step(release: dict, directory: Path, version: str, failing: str = "") -> tuple[object, list[str]]:
    checkout, commit = checkout_of_gated_commit(directory)
    git(checkout, "tag", f"v{version}", commit)
    runner_temp = directory / "runner"
    python = wheel_set_environment(release, runner_temp) / "bin" / "python"
    python.parent.mkdir(parents=True)
    write_executable(python, SEEN_BY_PYTHON.format(failing=failing))
    environment = step_environment(release, "build", VERIFY_STEP, VERSION=version, COMMIT=commit, RUNNER_TEMP=str(runner_temp))
    result = run_step(step_script(release, "build", VERIFY_STEP), checkout, environment, directory)
    seen = python.parent / "python.seen"
    return result, seen.read_text().splitlines() if seen.exists() else []


def test_the_dispatch_takes_only_the_version(release):
    """RELEASE-3, RELEASE-10."""
    dispatch = release[True]
    assert set(dispatch) == {"workflow_dispatch"}
    assert set(dispatch["workflow_dispatch"]["inputs"]) == {"version"}
    version = dispatch["workflow_dispatch"]["inputs"]["version"]
    assert set(version) == {"description", "required", "type"}
    assert (version["required"], version["type"]) == (True, "string")


def test_the_build_runs_only_after_the_gate(release):
    """RELEASE-5."""
    assert release["jobs"]["build"]["needs"] == "gate"


def test_no_job_or_step_is_skippable(release):
    """RELEASE-17."""
    assert all("if" not in job and "continue-on-error" not in job for job in release["jobs"].values())
    assert all(
        "if" not in candidate and "continue-on-error" not in candidate
        for candidate in release["jobs"]["build"]["steps"]
    )


def test_the_build_s_python_satisfies_the_project_s_requires_python(release):
    """RELEASE-19."""
    requires = tomllib.loads((WORKFLOWS.parents[1] / "pyproject.toml").read_text(encoding="utf-8"))["project"][
        "requires-python"
    ]
    python = step(release, "build", "Set up uv")["with"]["python-version"]
    assert Version(python) in SpecifierSet(requires)


def test_the_tag_job_runs_only_after_the_gate_and_the_build(release):
    """RELEASE-8."""
    assert release["jobs"]["tag"]["needs"] == ["gate", "build"]


def test_only_the_tag_job_may_write(release):
    """RELEASE-1, RELEASE-9."""
    assert release["permissions"] == {}
    assert [name for name, job in release["jobs"].items() if "write" in job.get("permissions", {}).values()] == ["tag"]
    assert release["jobs"]["tag"]["permissions"] == {"contents": "write"}


def test_a_release_never_cancels_a_running_release(release):
    """RELEASE-20."""
    group = release["concurrency"]["group"]
    assert release["concurrency"]["cancel-in-progress"] is False
    assert isinstance(group, str)
    assert group
    assert "${{" not in group


def test_the_gate_call_is_this_repository_s_own_and_gets_the_version(release):
    """RELEASE-2, RELEASE-7, RELEASE-11, GATE-2."""
    call = release["jobs"]["gate"]
    called = call["uses"].removeprefix("$/")
    assert called != call["uses"]
    gate = yaml.safe_load((WORKFLOWS.parents[1] / called).read_text(encoding="utf-8"))
    inputs = gate[True]["workflow_call"]["inputs"]
    assert {name for name, declared in inputs.items() if declared["required"]} <= set(call["with"]) <= set(inputs)
    assert "outputs.commit" in release["jobs"]["build"]["env"]["COMMIT"]
    assert "commit" in gate[True]["workflow_call"]["outputs"]
    assert call["with"] == {"version": "${{ inputs.version }}"}
    assert call["permissions"] == {"actions": "read", "checks": "read", "contents": "read", "pull-requests": "read"}


def test_the_tag_call_is_this_repository_s_own_and_gets_the_gated_commit(release):
    """RELEASE-11, RELEASE-21, GATE-2."""
    call = release["jobs"]["tag"]
    called = call["uses"].removeprefix("$/")
    assert called != call["uses"]
    tag = yaml.safe_load((WORKFLOWS.parents[1] / called).read_text(encoding="utf-8"))
    inputs = tag[True]["workflow_call"]["inputs"]
    assert {name for name, spec in inputs.items() if spec["required"]} <= set(call["with"]) <= set(inputs)
    assert call["with"] == {
        "version": "${{ inputs.version }}", "commit": "${{ needs.gate.outputs.commit }}", "artifact": step(release, "build", KEEP_STEP)["with"]["name"],
    }
    assert "commit" in workflow("release-gate.yml")[True]["workflow_call"]["outputs"]


def test_the_build_checks_out_the_dispatched_commit_without_a_ref(release):
    """RELEASE-4, RELEASE-6, RELEASE-7, RELEASE-18."""
    assert release["jobs"]["build"]["env"] == {
        "VERSION": "${{ inputs.version }}",
        "COMMIT": "${{ needs.gate.outputs.commit }}",
    }
    checkout = step(release, "build", CHECKOUT_STEP)
    assert checkout["uses"].startswith("actions/checkout@")
    assert "ref" not in checkout["with"]
    assert "repository" not in checkout["with"]
    assert checkout["with"]["persist-credentials"] is False


def test_nothing_runs_between_the_checkout_and_the_refusal(release):
    """RELEASE-7."""
    names = step_names(release, "build")
    assert names[:2] == [CHECKOUT_STEP, REFUSE_STEP]


def run_refusal_step(release: dict, directory: Path, checkout: Path, gated: str) -> subprocess.CompletedProcess[str]:
    environment = step_environment(release, "build", REFUSE_STEP, VERSION="0.21.0", COMMIT=gated)
    return run_step(step_script(release, "build", REFUSE_STEP), checkout, environment, directory / "tools")


def test_the_checkout_of_the_gated_commit_passes_silently(release, tmp_path):
    """RELEASE-7."""
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    make_repo(checkout, {"README": "the checkout\n"})
    result = run_refusal_step(release, tmp_path, checkout, head_commit(checkout))
    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")


def test_a_checkout_of_another_commit_is_refused_naming_both_commits(release, tmp_path):
    """RELEASE-7."""
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    make_repo(checkout, {"README": "the checkout\n"})
    head = head_commit(checkout)
    gated = "b2" * 20
    result = run_refusal_step(release, tmp_path, checkout, gated)
    assert result.returncode == 1
    assert result.stderr.startswith("Refused:")
    assert head in result.stderr
    assert gated in result.stderr


def test_without_a_checkout_the_refusal_step_fails(release, tmp_path):
    """RELEASE-7."""
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    result = run_refusal_step(release, tmp_path, checkout, "b2" * 20)
    assert result.returncode != 0


def test_the_build_tags_the_gated_commit_in_its_own_checkout(release, tmp_path):
    """RELEASE-12."""
    result, checkout, commit = run_tag_step(release, tmp_path, "0.21.0")
    assert (result.returncode, git(checkout, "tag", "--points-at", commit).stdout) == (0, "v0.21.0\n")


def test_the_build_verifies_the_release_in_the_environment_the_wheel_set_was_installed_into(release, tmp_path):
    """RELEASE-12, RELEASE-28: `scripts/verify_release.py` runs under the python of the environment the build installed
    the wheel set into, in the checkout where the tag stands."""
    result, seen = run_verify_step(release, tmp_path, "0.21.0")
    assert (result.returncode, seen) == (0, ["scripts/verify_release.py | v0.21.0"])


def test_a_failed_verification_fails_the_build(release, tmp_path):
    """RELEASE-12."""
    result, _ = run_verify_step(release, tmp_path, "0.21.0", failing="scripts/verify_release.py")
    assert result.returncode == 1


def test_the_build_tags_then_builds_then_verifies_then_keeps_the_set(release):
    """RELEASE-12, RELEASE-26, RELEASE-28: the set is built at the tag, verified from the installed files and kept for the
    tag job, in that order, after the refusal of another commit."""
    assert step_names(release, "build")[2:] == ["Set up uv", TAG_STEP, BUILD_STEP, VERIFY_STEP, KEEP_STEP]


def test_the_tag_job_publishes_the_files_the_build_uploaded_from_no_cache(release):
    """RELEASE-26, TAG-3, TAG-4: the artifact the tag job takes is the one the build uploads, from the directory the
    build wrote the set to, and the build reads no cache."""
    upload = step(release, "build", KEEP_STEP)
    assert upload["uses"].startswith("actions/upload-artifact@")
    assert (
        release["jobs"]["tag"]["with"]["artifact"], upload["with"]["path"], upload["with"]["if-no-files-found"],
        step(release, "build", "Set up uv")["with"]["enable-cache"],
    ) == (upload["with"]["name"], build_arguments(release, "build")[0], "error", False)


def test_the_build_job_never_syncs_the_project_that_it_builds_the_wheel_set_from(release):
    """RELEASE-27: a project sync builds quality, design and logline with backends fetched without a hash, so every command
    of the job that writes the set that holds a `uv` or `uvx` word is one `uv run` alone, with no option but the two that
    keep the project and the cache out, and so none syncs the project or adds a package to the environment."""
    lexers = [
        shlex.shlex(candidate["run"].replace("\n", " ; "), posix=True, punctuation_chars=True)
        for candidate in release["jobs"]["build"]["steps"] if "run" in candidate
    ]
    for lexer in lexers:
        lexer.whitespace_split = True
    uv_commands = [words for words in map(list, lexers) if {"uv", "uvx"} & set(words)]
    assert uv_commands
    assert [
        (words[:2], {"&&", "||", ";", "|", "&"} & set(words), sorted(words[2 : words.index("python")])) for words in uv_commands
    ] == [(["uv", "run"], set(), ["--isolated", "--no-project"])] * len(uv_commands)


def test_ci_builds_the_wheel_set_and_installs_it_as_the_release_does(release):
    """RELEASE-29: CI's `tests` job runs the release build's own build command, then asks the installed quality its version."""
    tests = workflow("ci.yml")["jobs"]["tests"]["steps"]
    environment = wheel_set_environment(release, Path("$RUNNER_TEMP"))
    builds = [candidate["run"] for candidate in tests if "build_wheel_set.py" in candidate.get("run", "")]
    asks = [candidate["run"] for candidate in tests if candidate.get("run", "").endswith("--version")]
    assert (builds, asks) == ([step_script(release, "build", BUILD_STEP)], [f'"{environment}/bin/quality" --version'])


@pytest.mark.parametrize("version", ["0.0.0", "0.21.0", "10.200.3000"])
def test_a_version_the_gate_accepts_is_a_tag_verify_release_accepts(tmp_path, version):
    """RELEASE-13, GATE-7."""
    gate = workflow("release-gate.yml")
    form = gate[True]["workflow_call"]["inputs"]["form"]["default"]
    environment = step_environment(
        gate, "gate", FORMAT_STEP, VERSION=version, FORM=form, GH_TOKEN="token", COMMIT="a1" * 20
    )
    accepted = run_step(
        step_script(gate, "gate", FORMAT_STEP), tmp_path, environment, FakeGh(tmp_path / "tools", {}).directory
    )
    assert accepted.returncode == 0
    assert RELEASE_TAG.fullmatch(f"v{version}")


@pytest.mark.parametrize("name", ["release.yml", "release-gate.yml", "release-tag.yml"])
def test_no_run_value_of_a_release_workflow_interpolates_an_expression(name):
    """RELEASE-4, GATE-4, TAG-16."""
    scripts = [
        candidate["run"]
        for job in workflow(name)["jobs"].values()
        for candidate in job.get("steps", [])
        if "run" in candidate
    ]
    assert scripts
    assert all("${{" not in script for script in scripts)
