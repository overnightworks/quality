import hashlib
import io
import os
import re
import shutil
import sys
import tarfile
import tomllib
import zipfile
from pathlib import Path

import pytest
from packaging.specifiers import SpecifierSet
from verify_release import RELEASE_TAG, install_action_releases

from quality import checkout, scanners
from tests.support.workflow_steps import (
    INSTALL_ACTION,
    INSTALL_ACTION_JOB,
    install_action,
    recorded_calls,
    run_step,
    step,
    step_environment,
    step_script,
    the_install_action_step_using,
    workflow,
    write_executable,
)

ROOT = Path(__file__).parents[2]
SETUP_UV = "astral-sh/setup-uv"
MISE_ACTION = "jdx/mise-action"
CHECKOUT_STEP = "Install the workspace's checkout of quality from its lock"
DIRECTORIES_STEP = "Create the empty directory uv is set up in"
RELEASE_STEP = "Install the wheels of the release"
FIND_STEP = "Find the scanner manifest of the installed quality"
LINK_STEP = "Link quality into the directory of mise on PATH"
LOCAL_CALL = f"$/{INSTALL_ACTION.parent.relative_to(ROOT)}"
UNSATISFIABLE_UV = ">=99"
EXPRESSION = re.compile(r"\$\{\{ (.*?) \}\}")
FAKE_UV = """\
#!{python}
import json, sys
from pathlib import Path

with (Path(__file__).parent / "calls.jsonl").open("a") as calls:
    calls.write(json.dumps(sys.argv[1:]) + "\\n")
"""
FAKE_CURL = """\
#!{python}
import shutil, sys
from pathlib import Path

home = Path(__file__).parent
arguments = sys.argv[1:]
with (home / "addresses").open("a") as addresses:
    addresses.write(arguments[-1] + "\\n")
shutil.copy(home / "release-requirements.txt", arguments[arguments.index("--output") + 1])
"""


@pytest.fixture(scope="module")
def action() -> dict:
    return install_action()


def evaluated(text: str, temp: Path, workspace: Path | None = None, **outputs: str) -> str:
    """`text` with `runner.temp` as `temp`, `github.workspace` as `workspace` and `steps.<id>.outputs.<name>` as the
    outputs given as `<id>_<name>`."""

    def evaluate(match: re.Match) -> str:
        expression = match[1]
        if expression == "runner.temp":
            return str(temp)
        if expression == "github.workspace":
            return str(workspace)
        found = re.fullmatch(r"steps\.(\w+)\.outputs\.(\w+)", expression)
        assert found, f"the test does not understand the expression {expression!r}"
        return outputs[f"{found[1]}_{found[2]}"]

    return EXPRESSION.sub(evaluate, text)


def written(output: str) -> dict[str, str]:
    return dict(line.split("=", 1) for line in output.splitlines())


def run_action_step(action: dict, name: str, temp: Path, tools: Path, **scenario: str):
    """The action's step `name` as a runner runs it: in its own working directory under `temp`, with its `env` from the
    action overlaid with the scenario; `GITHUB_PATH` is the file the step appends to."""
    the_step = step(action, INSTALL_ACTION_JOB, name)
    directory = Path(evaluated(the_step.get("working-directory", "${{ runner.temp }}"), temp))
    directory.mkdir(parents=True, exist_ok=True)
    environment = {**step_environment(action, INSTALL_ACTION_JOB, name, **scenario), "GITHUB_PATH": str(temp / "github_path")}
    return run_step(step_script(action, INSTALL_ACTION_JOB, name), directory, environment, tools), directory


@pytest.mark.parametrize("job", ["check", "sonar", "verdict"])
def test_every_gate_job_installs_quality_through_the_install_action_of_the_commit_the_caller_pins(job):
    """CALLER-14, SONAR-95: one step per job calls the action by `$/`, from the checkout in quality's own repository and
    from the release elsewhere; no job checks out the tool or points uv at one."""
    gate = workflow("gate.yml")
    steps = gate["jobs"][job]["steps"]
    calls = [candidate for candidate in steps if candidate.get("uses") == LOCAL_CALL]
    assert len(calls) == 1
    source = calls[0]["with"]["from"]
    assert "'checkout'" in source
    assert "'release'" in source
    assert not [candidate for candidate in steps if candidate.get("with", {}).get("repository") == checkout.GATE_REPOSITORY]
    assert "--project" not in str(steps)


def test_the_tests_job_of_quality_installs_its_own_checkout_through_the_install_action_and_runs_no_check():
    """CALLER-4: the job installs the scanners from the workspace's lock and judges nothing itself."""
    steps = workflow("ci.yml")["jobs"]["tests"]["steps"]
    calls = [candidate for candidate in steps if candidate.get("uses") == LOCAL_CALL]
    assert [candidate["with"] for candidate in calls] == [{"from": "checkout"}]
    assert [candidate for candidate in steps if "quality check" in candidate.get("run", "")] == []


@pytest.mark.integration
@pytest.mark.parametrize(
    ("source", "refused"),
    [("release", False), ("checkout", False), ("x", True), ("", True), ("Release", True)],
    ids=["release", "checkout", "another word", "empty", "another case"],
)
def test_a_source_other_than_release_or_checkout_is_refused_before_anything_is_installed(action, tmp_path, source, refused):
    """INSTALL-6."""
    first = action["jobs"][INSTALL_ACTION_JOB]["steps"][0]["name"]
    done, _ = run_action_step(action, first, tmp_path, tmp_path, FROM=source)
    assert (done.returncode != 0) is refused
    assert done.stderr == (f"Refused: from is {source}, not release or checkout.\n" if refused else "")


def tiny_wheel(directory: Path) -> Path:
    """A wheel that asks for a distribution nothing provides, so installing it without its dependencies is the proof."""
    wheel = directory / "tiny-1.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr("tiny.py", "ANSWER = 1\n")
        archive.writestr("tiny-1.0.dist-info/METADATA", "Metadata-Version: 2.1\nName: tiny\nVersion: 1.0\nRequires-Dist: absent-distribution\n")
        archive.writestr("tiny-1.0.dist-info/WHEEL", "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
        archive.writestr("tiny-1.0.dist-info/RECORD", "")
    return wheel


def sdist_with_local_backend(directory: Path) -> Path:
    """A source distribution whose in-tree build backend needs no network, so building it succeeds offline unless the
    install forbids builds."""
    backend = (
        "import zipfile\n"
        "def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):\n"
        "    name = 'built-1.0-py3-none-any.whl'\n"
        "    with zipfile.ZipFile(wheel_directory + '/' + name, 'w') as archive:\n"
        "        archive.writestr('built.py', 'ANSWER = 1\\n')\n"
        "        archive.writestr('built-1.0.dist-info/METADATA', 'Metadata-Version: 2.1\\nName: built\\nVersion: 1.0\\n')\n"
        "        archive.writestr('built-1.0.dist-info/WHEEL', 'Wheel-Version: 1.0\\nGenerator: test\\nRoot-Is-Purelib: true\\nTag: py3-none-any\\n')\n"
        "        archive.writestr('built-1.0.dist-info/RECORD', '')\n"
        "    return name\n"
        "def get_requires_for_build_wheel(config_settings=None):\n"
        "    return []\n"
    )
    files = {
        "built-1.0/pyproject.toml": '[project]\nname = "built"\nversion = "1.0"\n[build-system]\nrequires = []\nbuild-backend = "backend"\nbackend-path = ["."]\n',
        "built-1.0/backend.py": backend,
    }
    source = directory / "built-1.0.tar.gz"
    with tarfile.open(source, "w:gz") as archive:
        for name, text in files.items():
            data = text.encode()
            member = tarfile.TarInfo(name)
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
    return source


CALLER_CONFIGURATION = {
    "a uv.toml": ("uv.toml", f'required-version = "{UNSATISFIABLE_UV}"\n'),
    "a pyproject.toml tool.uv table": ("pyproject.toml", f'[project]\nname = "caller"\nversion = "0"\n[tool.uv]\nrequired-version = "{UNSATISFIABLE_UV}"\n'),
}


class Runner:
    """The release step's world: the release's `requirements.txt` served by a fake `curl`, a real uv, and the working
    directory the action names under a runner temp."""

    def __init__(self, action: dict, temp: Path) -> None:
        self.action = action
        self.temp = temp
        self.tools = temp / "tools"
        self.tools.mkdir()
        write_executable(self.tools / "curl", FAKE_CURL.format(python=sys.executable))
        # the interpreter this run uses, found by uv as `python3.14` on PATH
        (self.tools / f"python{sys.version_info.major}.{sys.version_info.minor}").symlink_to(Path(sys.base_prefix) / "bin" / f"python{sys.version_info.major}.{sys.version_info.minor}")
        self.wheel = tiny_wheel(temp)

    def serve(self, requirement_line: str) -> None:
        (self.tools / "release-requirements.txt").write_text(requirement_line.format(wheel=self.wheel.as_uri(), digest=hashlib.sha256(self.wheel.read_bytes()).hexdigest()))

    def plant(self, name: str, text: str) -> None:
        directory = Path(evaluated(step(self.action, INSTALL_ACTION_JOB, RELEASE_STEP)["working-directory"], self.temp))
        directory.mkdir(parents=True, exist_ok=True)
        (directory / name).write_text(text, encoding="utf-8")

    def install(self):
        uv = shutil.which("uv")
        assert uv
        return run_action_step(self.action, RELEASE_STEP, self.temp, self.tools, UV=uv, UV_CACHE_DIR=str(self.temp / "uv-cache"), UV_OFFLINE="1")

    def addresses(self) -> list[str]:
        record = self.tools / "addresses"
        return record.read_text().splitlines() if record.exists() else []


@pytest.fixture
def release(action, tmp_path) -> Runner:
    return Runner(action, tmp_path)


@pytest.mark.integration
@pytest.mark.parametrize("planted", [None, *CALLER_CONFIGURATION], ids=["no caller file", *CALLER_CONFIGURATION])
def test_the_release_installs_its_wheels_without_their_dependencies_whatever_configuration_the_caller_holds(release, planted):
    """INSTALL-2, INSTALL-3, SONAR-92: the working directory's uv.toml or pyproject.toml takes no part in the install."""
    release.serve("tiny @ {wheel} --hash=sha256:{digest}\n")
    if planted:
        release.plant(*CALLER_CONFIGURATION[planted])
    done, directory = release.install()
    assert (done.returncode, done.stderr.count("absent-distribution")) == (0, 0), done.stderr
    venv = Path(written(done.outputs)["venv"])
    assert venv.is_relative_to(directory)
    assert list(venv.glob("lib/python*/site-packages/tiny.py"))


def unhashed_wheel_requirement(_directory: Path) -> str:
    return "tiny @ {wheel}\n"


def hashed_source_distribution_requirement(directory: Path) -> str:
    source = sdist_with_local_backend(directory)
    return f"built @ {source.as_uri()} --hash=sha256:{hashlib.sha256(source.read_bytes()).hexdigest()}\n"


@pytest.mark.integration
@pytest.mark.parametrize(
    ("requirement", "module"),
    [(unhashed_wheel_requirement, "tiny"), (hashed_source_distribution_requirement, "built")],
    ids=["a requirement without a hash", "a hashed source distribution"],
)
def test_the_release_refuses_a_requirement_it_cannot_verify_or_would_build_and_installs_nothing(release, tmp_path, requirement, module):
    """INSTALL-2: a requirement without a hash, or one that would need a build, is refused, so nothing is installed and no
    build code runs in the caller's job."""
    release.serve(requirement(tmp_path))
    done, directory = release.install()
    assert done.returncode != 0, done.stderr
    assert not list((directory / "venv").glob(f"lib/python*/site-packages/{module}.py"))


@pytest.mark.integration
def test_the_release_names_its_requirements_at_the_address_the_gate_repository_serves_them(release):
    """INSTALL-1, INSTALL-7: the request goes to the release download address of the one release the action names."""
    release.serve("tiny @ {wheel} --hash=sha256:{digest}\n")
    release.install()
    named = install_action_releases(INSTALL_ACTION.read_text(encoding="utf-8"))
    assert release.addresses() == [checkout.release_download_address(named[0], "requirements.txt")]


def test_the_action_names_one_release_which_is_a_release_tag():
    """INSTALL-7: one line of the action names the release; `verify_release.py` holds it to the tag."""
    named = install_action_releases(INSTALL_ACTION.read_text(encoding="utf-8"))
    assert len(named) == 1
    assert RELEASE_TAG.fullmatch(named[0])


@pytest.mark.integration
def test_the_checkout_is_installed_from_its_lock_in_the_workspace(action, tmp_path):
    """INSTALL-5: the workspace's quality is synced from its `uv.lock`, which no change of the lock may escape."""
    tools = tmp_path / "tools"
    tools.mkdir()
    write_executable(tools / "uv", FAKE_UV.format(python=sys.executable))
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    the_step = step(action, INSTALL_ACTION_JOB, CHECKOUT_STEP)
    scenario = {"UV": str(tools / "uv"), "UV_CACHE_DIR": str(tmp_path / "uv-cache")}
    environment = {**step_environment(action, INSTALL_ACTION_JOB, CHECKOUT_STEP, **scenario), "GITHUB_WORKSPACE": str(workspace)}
    done = run_step(step_script(action, INSTALL_ACTION_JOB, CHECKOUT_STEP), workspace, environment, tools)
    assert evaluated(the_step["working-directory"], tmp_path, workspace) == str(workspace)
    assert recorded_calls(tools / "calls.jsonl") == [["sync", "--locked", "--python", the_step["env"]["PYTHON"]]]
    assert written(done.outputs) == {"venv": f"{workspace}/.venv"}


def test_the_python_the_action_installs_into_satisfies_what_quality_requires(action):
    """INSTALL-1: both install steps name one Python, which pyproject.toml's `requires-python` allows."""
    pythons = {
        step(action, INSTALL_ACTION_JOB, name)["env"]["PYTHON"] for name in (RELEASE_STEP, CHECKOUT_STEP)
    }
    requires = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["requires-python"]
    assert len(pythons) == 1
    assert SpecifierSet(requires).contains(pythons.pop())


def test_the_action_writes_no_environment_variable_of_its_own_and_none_that_steers_sonar_or_python(action):
    """INSTALL-4: no script writes `GITHUB_ENV`, no `SONAR_` name appears and uv is set up without a Python, which would export `UV_PYTHON`."""
    text = INSTALL_ACTION.read_text(encoding="utf-8")
    scripts = [candidate.get("run", "") for candidate in action["jobs"][INSTALL_ACTION_JOB]["steps"]]
    assert not [script for script in scripts if "GITHUB_ENV" in script]
    assert "SONAR_" not in text
    assert not re.search(r"\bUV_PYTHON\b", text)
    assert "python-version" not in the_install_action_step_using(SETUP_UV)["with"]


@pytest.mark.integration
def test_the_uv_setup_works_outside_the_workspace_with_no_cache_and_leaves_uv_off_path(action, tmp_path):
    """INSTALL-3, INSTALL-4: the setup's working directory is an empty directory under the runner's temp that the step before creates; it restores and saves no cache and does not modify `PATH`."""
    setup = the_install_action_step_using(SETUP_UV)
    done, _ = run_action_step(action, DIRECTORIES_STEP, tmp_path, tmp_path)
    working_directory = Path(evaluated(setup["with"]["working-directory"], tmp_path))
    assert done.returncode == 0, done.stderr
    assert (working_directory.is_dir(), list(working_directory.iterdir()), working_directory.is_relative_to(tmp_path)) == (True, [], True)
    assert (setup["with"]["ignore-empty-workdir"], setup["with"]["enable-cache"]) == (True, False)
    assert "UV_NO_MODIFY_PATH" in setup["env"]


def test_every_uv_setup_of_the_gate_and_the_action_restores_and_saves_no_actions_cache(action):
    """CALLER-15: no entry an earlier job or run saved reaches a step that runs quality, and the job saves none."""
    steps = [
        candidate
        for loaded in (workflow("gate.yml"), action)
        for job in loaded["jobs"].values()
        for candidate in job["steps"]
        if str(candidate.get("uses", "")).startswith(f"{SETUP_UV}@")
    ]
    assert steps
    assert [candidate["with"].get("enable-cache") for candidate in steps] == [False] * len(steps)


@pytest.mark.integration
def test_mise_is_started_in_the_installed_manifest_directory_under_a_ceiling_at_its_parent(action, tmp_path):
    """INSTALL-3, CALLER-3: the scanners come from the manifest of the installed quality and no `mise.toml` above its parent takes part."""
    done, _ = run_action_step(action, FIND_STEP, tmp_path, tmp_path, VENV=sys.prefix)
    assert done.returncode == 0, done.stderr
    outputs = written(done.outputs)
    manifest = Path(scanners.MANIFEST_DIRECTORY).resolve()
    assert (Path(outputs["manifest"]), Path(outputs["ceiling"])) == (manifest, manifest.parent)
    mise = the_install_action_step_using(MISE_ACTION)
    values = {f"{step(action, INSTALL_ACTION_JOB, FIND_STEP)['id']}_{name}": value for name, value in outputs.items()}
    assert evaluated(mise["with"]["working_directory"], tmp_path, **values) == outputs["manifest"]
    assert evaluated(mise["env"]["MISE_CEILING_PATHS"], tmp_path, **values) == outputs["ceiling"]


@pytest.mark.integration
def test_quality_is_linked_into_the_directory_of_mise_and_nowhere_else(action, tmp_path):
    """INSTALL-4: the only directory the action adds to `PATH` is mise's, which then holds one link to `quality`; the step is repeatable."""
    mise_directory = tmp_path / "mise-bin"
    mise_directory.mkdir()
    write_executable(mise_directory / "mise", "#!/bin/sh\n")
    venv = tmp_path / "venv"
    runs = [run_action_step(action, LINK_STEP, tmp_path, mise_directory, VENV=str(venv))[0] for _ in range(2)]
    assert [done.returncode for done in runs] == [0, 0]
    assert sorted(os.listdir(mise_directory)) == ["mise", "quality"]
    assert os.readlink(mise_directory / "quality") == f"{venv}/bin/quality"
    assert not (tmp_path / "github_path").exists()


@pytest.mark.integration
def test_without_mise_on_path_nothing_is_linked(action, tmp_path):
    """INSTALL-4: a link is never made in the directory the step runs in."""
    tools = tmp_path / "tools"
    tools.mkdir()
    done, directory = run_action_step(action, LINK_STEP, tmp_path, tools, VENV=str(tmp_path / "venv"))
    assert done.returncode != 0
    assert not list(directory.glob("quality"))
