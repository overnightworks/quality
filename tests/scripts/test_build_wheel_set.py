import hashlib
import json
import os
import subprocess
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path

import pytest
from build_wheel_set import Refused, locked_packages, main, requirements_text, run

from quality import checkout
from tests.support.workflow_steps import recorded_calls

pytestmark = pytest.mark.integration

SCRIPT = Path(__file__).parents[2] / "scripts" / "build_wheel_set.py"

DESIGN_COMMIT = "d1" * 20
LOGLINE_COMMIT = "e2" * 20
DIGESTS = ["a" * 64, "b" * 64]
HASHED = f"click==8.5.0 \\\n    --hash=sha256:{DIGESTS[0]} \\\n    --hash=sha256:{DIGESTS[1]}\n"
GIT_LINES = (
    f"overnightworks-design @ git+https://github.com/overnightworks/design@{DESIGN_COMMIT}\n"
    f"overnightworks-logline @ git+https://github.com/overnightworks/logline@{LOGLINE_COMMIT}\n"
)
MARKED = f"colorama==0.4.6 ; sys_platform == 'win32' \\\n    --hash=sha256:{DIGESTS[1]}\n"
RUNTIME = HASHED + MARKED + GIT_LINES + f"pyyaml==6.0.4 \\\n    --hash=sha256:{DIGESTS[0]}\n"
DEV = f"pytest==9.0.0 \\\n    --hash=sha256:{DIGESTS[0]}\n"
BACKENDS = f"hatchling==1.33.0 \\\n    --hash=sha256:{DIGESTS[0]}\nuv-build==0.13.10 \\\n    --hash=sha256:{DIGESTS[1]}\n"
VERSION = "0.31.0"

FAKE_UV = """#!{python}
import json, sys, zipfile
from pathlib import Path
scenario = json.loads(Path({scenario!r}).read_text())
argv = sys.argv[1:]
with open(scenario["log"], "a") as log:
    log.write(json.dumps(argv) + "\\n")
def option(name):
    return argv[argv.index(name) + 1]
if argv[0] == "export":
    # like uv: the runtime closure and the dev group, unless `--no-dev`; the build group only when it is asked for
    if "--only-group" in argv:
        groups = ["backends"]
    else:
        groups = ["runtime"] + ([] if "--no-dev" in argv else ["dev"]) + (["backends"] if "--all-groups" in argv or "--group" in argv else [])
    sys.stdout.write("".join(scenario[group] for group in groups))
elif argv[0] == "build":
    constraints = Path(option("--build-constraint")) if "--build-constraint" in argv else None
    if constraints is None or "--require-hashes" not in argv:
        sys.exit("error: the build requirements are not held to hashes")
    held = constraints.read_text()
    as_wheels = [argv[at + 1] for at, word in enumerate(argv) if word == "--no-build-package"]
    for line in held.splitlines():
        if line[:1].isalpha() and line.split("==")[0] not in as_wheels:
            sys.exit(f"error: {{line.split('==')[0]}} may be built from its source")
    for requirement in scenario["requires"]:
        if requirement not in held:
            sys.exit(f"error: {{requirement}} is not what the build requirements pin")
    source = Path(argv[-1])
    name = source.name if (source / ".fetched").exists() else "overnightworks-quality"
    version = {{"overnightworks-design": "0.36.0", "overnightworks-logline": "1.13.0"}}.get(name, scenario["version"])
    built = Path(option("--out-dir"))
    if scenario.get("builds_nothing"):
        sys.exit(0)
    wheel = scenario.get("wheel_name") if name == "overnightworks-quality" and scenario.get("wheel_name") else f"{{name.replace('-', '_')}}-{{version}}-py3-none-any.whl"
    with zipfile.ZipFile(built / wheel, "w") as archive:
        archive.writestr(f"{{name.replace('-', '_')}}-{{version}}.dist-info/METADATA", f"Metadata-Version: 2.1\\nName: {{name}}\\nVersion: {{version}}\\n")
        archive.writestr("built-from", (source / ".fetched").read_text() if (source / ".fetched").exists() else "checkout")
elif argv[:2] == ["pip", "install"]:
    scenario_path = Path(scenario["log"]).with_name("installed.txt")
    scenario_path.write_text(Path(option("-r")).read_text())
elif argv[0] == "venv":
    Path(argv[-1], "bin").mkdir(parents=True)
    python = Path(argv[-1], "bin", "python")
    python.write_text("#!/bin/sh\\nexec {python} \\"$@\\"\\n")
    python.chmod(0o755)
"""

FAKE_GIT = """#!{python}
import sys
from pathlib import Path
argv = sys.argv[1:]
directory = Path(argv[argv.index("-C") + 1]) if "-C" in argv else Path(argv[-1])
if "init" in argv:
    directory.mkdir(parents=True)
elif "fetch" in argv:
    (directory / ".fetched").write_text(argv[-1])
"""


@dataclass
class Tools:
    """A fake `uv` and `git` first on PATH, and what they were asked."""

    root: Path

    def scenario(self, **changes: object) -> None:
        scenario = {
            "log": str(self.root / "uv.log"), "runtime": RUNTIME, "dev": DEV, "backends": BACKENDS, "requires": [], "version": VERSION,
        } | changes
        (self.root / "scenario.json").write_text(json.dumps(scenario))

    def calls(self) -> list[list[str]]:
        return recorded_calls(self.root / "uv.log")

    def installed(self) -> str:
        return (self.root / "installed.txt").read_text()


@pytest.fixture
def tools(tmp_path, monkeypatch) -> Tools:
    bin_directory = tmp_path / "bin"
    bin_directory.mkdir()
    for name, text in (("uv", FAKE_UV), ("git", FAKE_GIT)):
        executable = bin_directory / name
        executable.write_text(text.format(python=sys.executable, scenario=str(tmp_path / "scenario.json")))
        executable.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_directory))
    made = Tools(tmp_path)
    made.scenario()
    return made


def wheel_in(directory: Path, name: str, version: str, file_name: str | None = None) -> Path:
    wheel = directory / (file_name or f"{name.replace('-', '_')}-{version}-py3-none-any.whl")
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr(f"{name.replace('-', '_')}-{version}.dist-info/METADATA", f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n")
    return wheel


def wheels_of(directory: Path) -> dict[str, Path]:
    return {
        "overnightworks-design": wheel_in(directory, "overnightworks-design", "0.36.0"),
        "overnightworks-logline": wheel_in(directory, "overnightworks-logline", "1.13.0"),
        "overnightworks-quality": wheel_in(directory, "overnightworks-quality", VERSION),
    }


def sha256_of(wheel: Path) -> str:
    return hashlib.sha256(wheel.read_bytes()).hexdigest()


def run_build(tmp_path: Path, capsys) -> tuple[int, Path, str]:
    dist = tmp_path / "dist"
    code = main([str(dist), "--venv", str(tmp_path / "venv")])
    return code, dist, capsys.readouterr().err


def test_the_requirements_name_every_runtime_package_by_its_hashes_and_the_fleet_by_its_release_address(tmp_path):
    """RELEASE-26: each runtime package is on one line with its hashes, and the three fleet packages are named by their
    release download address and the hash of their built file."""
    wheels = wheels_of(tmp_path)
    lines = requirements_text(
        locked_packages(RUNTIME), wheels, lambda wheel: checkout.release_download_address(f"v{VERSION}", wheel.name)
    ).splitlines()
    fleet = {
        name: f"{name} @ {checkout.release_download_address(f'v{VERSION}', wheel.name)} --hash=sha256:{sha256_of(wheel)}"
        for name, wheel in wheels.items()
    }
    assert lines == [
        f"click==8.5.0 --hash=sha256:{DIGESTS[0]} --hash=sha256:{DIGESTS[1]}",
        f"colorama==0.4.6 ; sys_platform == 'win32' --hash=sha256:{DIGESTS[1]}",
        fleet["overnightworks-design"], fleet["overnightworks-logline"], fleet["overnightworks-quality"],
        f"pyyaml==6.0.4 --hash=sha256:{DIGESTS[0]}",
    ]


def test_a_locked_package_without_a_hash_is_refused_by_name(tmp_path):
    """RELEASE-26: a package the lock gives no hash is never written unhashed."""
    packages, wheels = locked_packages("click==8.5.0\n"), wheels_of(tmp_path)
    with pytest.raises(Refused, match="click==8.5.0"):
        requirements_text(packages, wheels, str)


def test_a_package_from_git_without_a_built_wheel_is_refused_by_name(tmp_path):
    """RELEASE-26: every fleet package the lock takes from git has its wheel in the set."""
    wheels = wheels_of(tmp_path)
    del wheels["overnightworks-logline"]
    packages = locked_packages(RUNTIME)
    with pytest.raises(Refused, match="overnightworks-logline"):
        requirements_text(packages, wheels, str)


def test_the_built_set_is_the_three_wheels_and_the_requirements_built_from_the_locked_commits(tools, tmp_path, capsys):
    """RELEASE-26, RELEASE-27: the build holds uv to the backends the lock pins by hash, builds each fleet package from the
    commit the lock pins, and leaves the three wheels and `requirements.txt` in `dist`."""
    code, dist, error = run_build(tmp_path, capsys)
    built_from = {
        wheel.name: zipfile.ZipFile(wheel).read("built-from").decode() for wheel in dist.glob("*.whl") if "quality" not in wheel.name
    }
    assert (code, error, sorted(file.name for file in dist.iterdir())) == (
        0, "",
        sorted([
            checkout.quality_wheel_name(VERSION), "overnightworks_design-0.36.0-py3-none-any.whl",
            "overnightworks_logline-1.13.0-py3-none-any.whl", checkout.WHEEL_SET_REQUIREMENTS,
        ]),
    )
    assert built_from == {
        "overnightworks_design-0.36.0-py3-none-any.whl": DESIGN_COMMIT, "overnightworks_logline-1.13.0-py3-none-any.whl": LOGLINE_COMMIT,
    }


def test_the_built_requirements_hold_the_runtime_packages_with_their_markers_the_fleet_at_its_release_address_and_no_dev_or_build_package(
    tools, tmp_path, capsys
):
    """RELEASE-26: `requirements.txt` names the runtime closure only, each requirement with its environment marker, and
    names the three fleet packages by their release address and the hash of the built wheel."""
    code, dist, _ = run_build(tmp_path, capsys)
    lines = (dist / checkout.WHEEL_SET_REQUIREMENTS).read_text().splitlines()
    assert code == 0
    fleet = [
        f"{wheel.name.split('-')[0].replace('_', '-')} @ {checkout.release_download_address(f'v{VERSION}', wheel.name)} --hash=sha256:{sha256_of(wheel)}"
        for wheel in dist.glob("*.whl")
    ]
    assert f"colorama==0.4.6 ; sys_platform == 'win32' --hash=sha256:{DIGESTS[1]}" in lines
    assert not [line for line in lines if line.startswith(("pytest", "hatchling", "uv-build"))]
    assert (len(fleet), [line for line in fleet if line not in lines]) == (3, [])


def test_a_backend_the_environment_does_not_satisfy_refuses_the_build_naming_package_and_requirement(tools, tmp_path, capsys):
    """RELEASE-27: a package whose `build-system` requirement the pinned backends do not satisfy stops the build, and
    nothing of the set is installed."""
    tools.scenario(requires=["hatchling==1.34.0"])
    code, _, error = run_build(tmp_path, capsys)
    assert code == 1
    assert error.startswith("Refused:")
    assert "hatchling==1.34.0" in error
    assert not (tmp_path / "venv").exists()


def test_a_build_that_leaves_no_wheel_is_refused(tools, tmp_path, capsys):
    """RELEASE-26: a package whose build leaves no wheel stops the build."""
    tools.scenario(builds_nothing=True)
    code, _, error = run_build(tmp_path, capsys)
    assert (code, "0 wheels" in error) == (1, True)


def test_a_dist_that_holds_files_is_refused(tools, tmp_path, capsys):
    """RELEASE-26: the set is built into an empty directory, so no file of an earlier build is in it."""
    (tmp_path / "dist").mkdir()
    (tmp_path / "dist" / "left-over.whl").write_text("")
    code, _, error = run_build(tmp_path, capsys)
    assert (code, "not empty" in error) == (1, True)


def test_a_quality_wheel_of_another_name_than_its_version_names_refuses_the_build(tools, tmp_path, capsys):
    """RELEASE-26: the wheel the build made of quality carries the name its version gives."""
    wheel_name = "overnightworks_quality-0.31.0-py3-none-macosx_11_0_arm64.whl"
    tools.scenario(wheel_name=wheel_name)
    code, dist, error = run_build(tmp_path, capsys)
    assert (code, wheel_name in error, checkout.quality_wheel_name(VERSION) in error) == (1, True, True)
    assert not dist.exists()


def test_a_refusal_after_the_wheels_are_built_leaves_a_dist_that_a_rerun_accepts(tools, tmp_path, capsys):
    """A refusal removes the files this build made, so the same command can run again."""
    (tmp_path / "dist").mkdir()
    tools.scenario(wheel_name="overnightworks_quality-0.31.0-py3-none-macosx_11_0_arm64.whl")
    code, dist, _ = run_build(tmp_path, capsys)
    assert (code, list(dist.iterdir())) == (1, [])


def test_a_build_without_uv_on_the_path_is_refused_and_creates_no_dist(tmp_path, monkeypatch, capsys):
    """A missing `uv` is a refusal naming it, not a traceback, and no `dist` is left behind."""
    monkeypatch.setenv("PATH", str(tmp_path))
    code, dist, error = run_build(tmp_path, capsys)
    assert (code, error.startswith("Refused:"), "uv" in error, dist.exists()) == (1, True, True, False)


def test_a_failed_command_is_named_with_all_its_words():
    """A refusal tells which command ran, whole, so its subcommand is not cut off."""
    with pytest.raises(Refused, match=r" fetch` exited 3"):
        run([sys.executable, "-c", "raise SystemExit(3)", "fetch"])


def test_the_set_installs_from_the_built_files_without_dependencies_builds_or_unhashed_requirements(tools, tmp_path, capsys):
    """RELEASE-28: the set is installed from its built files with `--no-deps --no-build --require-hashes --no-config`, no
    release address left and the hashes unchanged, and the installation is checked afterwards."""
    code, dist, _ = run_build(tmp_path, capsys)
    pip_calls = [call for call in tools.calls() if call[0] == "pip"]
    written, installed = (dist / checkout.WHEEL_SET_REQUIREMENTS).read_text(), tools.installed()
    files = [Path(line.split(" @ ")[1].split()[0]) for line in installed.splitlines() if " @ " in line]
    assert (code, [call[1] for call in pip_calls], {"--no-deps", "--no-build", "--require-hashes", "--no-config"} <= set(pip_calls[0])) == (
        0, ["install", "check"], True,
    )
    assert checkout.GATE_URL not in installed
    assert sorted(path.name for path in files) == sorted(wheel.name for wheel in dist.glob("*.whl"))
    assert all(path.parent == dist for path in files)
    assert [line.split(" --hash=", 1)[1:] for line in installed.splitlines()] == [line.split(" --hash=", 1)[1:] for line in written.splitlines()]


def test_the_set_is_built_by_a_python_that_cannot_import_quality(tools, tmp_path):
    """RELEASE-27: the build runs in an environment with nothing installed, so the project is never synced to run it; what
    needs quality's code is asked of the quality installed in the set's own environment."""
    interpreter = [sys.executable, "-I", "-S"]
    cannot = subprocess.run([*interpreter, "-c", "import quality.checkout"], capture_output=True, text=True, check=False)
    dist = tmp_path / "dist"
    done = subprocess.run(
        [*interpreter, str(SCRIPT), str(dist), "--venv", str(tmp_path / "venv")],
        capture_output=True, text=True, check=False, env={"PATH": os.environ["PATH"]},
    )
    assert (cannot.returncode != 0, done.returncode, done.stderr) == (True, 0, "")
    assert checkout.GATE_URL in (dist / checkout.WHEEL_SET_REQUIREMENTS).read_text()


def test_the_script_run_as_a_program_names_its_arguments_and_builds_nothing_for_help():
    """RELEASE-26: `-h` prints the usage and exits 0 before any build."""
    done = subprocess.run([sys.executable, "-I", str(SCRIPT), "-h"], capture_output=True, text=True, check=False)
    assert (done.returncode, "--venv" in done.stdout) == (0, True)
