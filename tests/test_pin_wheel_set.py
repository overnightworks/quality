"""`quality check` where the gate pins a release that carries its wheel set: its environment installed by a real uv from the
set, placed under the cache directory, found again, and refused with the pair where that fails."""

import hashlib
import shutil
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from quality import checkout, pin, process
from quality.report import CannotJudge, Instruction, Release
from tests.support.clock import Clock
from tests.support.pin_scene import (
    PINNED_IN,
    RECORDING_QUALITY,
    SET_RELEASE,
    Scene,
    build_scene,
    offline_pair,
    path_without_uv,
    release_row,
)
from tests.support.scanners import fake_gitleaks, flagging, vetting
from tests.support.secrets import FAKE_KEY
from tests.support.wheels import sdist_with_local_backend, tiny_wheel

pytestmark = pytest.mark.integration


@pytest.fixture
def wheel_scene(tmp_path) -> Scene:
    """A release with a wheel set, served by a real uv from a wheel whose `quality` records how it was run."""
    return build_scene(tmp_path, SET_RELEASE)


def set_row(scene: Scene, fact: str) -> str:
    return release_row(fact, scene.release)


def test_a_release_below_the_first_with_a_wheel_set_is_built_from_git(tmp_path):
    """PIN-54, PIN-24: the release just below the first one that carries a wheel set is still prepared by `uv tool run`
    from its commit."""
    below = build_scene(tmp_path, "v0.30.9")
    done = below.run("check", "files")
    assert (done.returncode, [call["argv"][:2] for call in below.uv_calls()], below.staged()) == (0, [["tool", "run"]], [])


def test_a_release_with_a_wheel_set_is_installed_from_it_and_nothing_is_built(wheel_scene):
    """PIN-55, PIN-56: uv makes the environment under the cache directory's `environments/<tag>` and installs into it the
    wheels `requirements.txt` names at the release's download address with INSTALL-2's options; the run becomes the
    environment's `quality`, which no build ran for."""
    done = wheel_scene.run("check", "files")
    child, calls = wheel_scene.child(), wheel_scene.uv_calls()
    requirements = checkout.release_download_address(wheel_scene.release, checkout.WHEEL_SET_REQUIREMENTS)
    assert (
        done.returncode, [call["argv"][0] for call in calls], calls[1]["argv"][-1], Path(child["python"]).parent.parent, child["guard"],
        wheel_scene.staged(),
    ) == (0, ["venv", "pip"], requirements, wheel_scene.placed, pin.Fetch.FETCHED, [wheel_scene.release])


def test_a_set_environment_is_moved_into_place_only_once_complete(wheel_scene):
    """PIN-57: a set that leaves no `quality` in its environment is the pair, and nothing is placed or left behind."""
    (wheel_scene.root / "plain").mkdir()
    wheel_scene.serve_wheel(tiny_wheel(wheel_scene.root / "plain"))
    done = wheel_scene.run("check", "files")
    assert (done.returncode, done.stderr.splitlines()[0], wheel_scene.staged()) == (
        2, f"error: cannot prepare quality {wheel_scene.release}, which the gate pins · {pin.Failure.NO_EXECUTABLE.value}", [],
    )


def test_a_release_another_run_placed_first_is_used(wheel_scene):
    """PIN-57: where another run places a complete environment of the release while this one installs, this run takes
    that one, and no staging directory is left."""
    other = RECORDING_QUALITY.format(python=sys.executable, record=str(wheel_scene.root / "child.json"), guard=pin.RUN_AT_PIN_VARIABLE)
    wheel_scene.answer(online=wheel_scene.real_uv(plant={"environment": str(wheel_scene.placed), "quality": other}))
    done = wheel_scene.run("check", "files")
    assert (done.returncode, (wheel_scene.placed / "bin" / "quality").read_text(), wheel_scene.staged()) == (0, other, [wheel_scene.release])


def test_an_environment_whose_python_is_gone_is_moved_aside_and_made_again(wheel_scene):
    """PIN-58: an environment whose Python no longer resolves is replaced by a new one, and nothing of the old one stays."""
    wheel_scene.place("#!/bin/sh\nexit 7\n", python=False)
    pin.keep_record(wheel_scene.records, wheel_scene.commit, wheel_scene.release)
    done = wheel_scene.run("check", "files")
    assert (done.returncode, Path(wheel_scene.child()["python"]).parent.parent, wheel_scene.staged()) == (
        0, wheel_scene.placed, [wheel_scene.release],
    )


def test_a_recorded_release_with_its_environment_runs_without_github_or_uv(wheel_scene):
    """PIN-59: where a record stands and the environment is complete, the run asks nothing and calls no uv, and its row
    names no fetch."""
    wheel_scene.place(wheel_scene.judging_quality())
    pin.keep_record(wheel_scene.records, wheel_scene.commit, wheel_scene.release)
    done = wheel_scene.run("check", "files", PATH=path_without_uv(wheel_scene))
    assert (done.returncode, done.stdout.splitlines()[0], wheel_scene.asks(), wheel_scene.uv_calls()) == (
        0, set_row(wheel_scene, PINNED_IN), 0, [],
    )


def test_a_complete_environment_without_a_record_asks_once_and_downloads_nothing(wheel_scene):
    """PIN-60: a complete environment no record stands for costs one question to quality's remote and no uv call, leaves
    the record, and its row names no fetch."""
    wheel_scene.place(wheel_scene.judging_quality())
    done = wheel_scene.run("check", "files", PATH=path_without_uv(wheel_scene))
    assert (
        done.returncode, done.stdout.splitlines()[0], wheel_scene.asks(), wheel_scene.uv_calls(),
        pin.is_recorded(wheel_scene.records, wheel_scene.commit, wheel_scene.release),
    ) == (0, set_row(wheel_scene, PINNED_IN), 1, [], True)


def test_a_checked_release_whose_environment_is_gone_is_the_offline_pair(wheel_scene):
    """PIN-28: a release this machine checked but holds no environment of cannot run without github.com."""
    pin.keep_record(wheel_scene.records, wheel_scene.commit, wheel_scene.release)
    done = wheel_scene.run("check", "files", GIT_CONFIG_KEY_0=f"url.{wheel_scene.root / 'absent'}.insteadOf")
    assert (done.returncode, done.stderr.splitlines(), wheel_scene.uv_calls()) == (2, offline_pair(wheel_scene.release), [])


def refusing_directory(scene: Scene) -> dict[str, str]:
    (scene.root / "cache").mkdir(mode=0o500)
    return {}


def without_cache_variables(_scene: Scene) -> dict[str, str]:
    return {"XDG_CACHE_HOME": "", "HOME": ""}


@pytest.mark.parametrize(
    ("arrange", "cause"),
    [
        pytest.param(without_cache_variables, pin.Failure.NO_CACHE_DIRECTORY.value, id="no absolute cache variable"),
        pytest.param(refusing_directory, "cannot make", id="a directory that refuses"),
    ],
)
def test_without_a_writable_cache_directory_a_release_with_a_wheel_set_is_the_pair(wheel_scene, arrange, cause):
    """PIN-61, PIN-62: with no cache directory, or one that refuses the environment, the pair names the cause and asks for
    a writable cache directory, and no uv call is made."""
    done = wheel_scene.run("check", "files", **arrange(wheel_scene))
    assert (done.returncode, done.stderr.splitlines()[0].startswith(f"error: cannot prepare quality {wheel_scene.release}, which the gate pins · {cause}"), done.stderr.splitlines()[-1], wheel_scene.uv_calls()) == (
        2, True, "next: give quality a writable cache directory, then run quality check again", [],
    )


def unhashed_requirement(scene: Scene) -> str:
    return f"tiny @ {tiny_wheel(scene.root / 'plain').as_uri()}\n"


def hashed_source_distribution(scene: Scene) -> str:
    source = sdist_with_local_backend(scene.root / "plain")
    return f"built @ {source.as_uri()} --hash=sha256:{hashlib.sha256(source.read_bytes()).hexdigest()}\n"


@pytest.mark.parametrize(
    "requirements",
    [pytest.param(unhashed_requirement, id="a line without a hash"), pytest.param(hashed_source_distribution, id="a hashed source distribution")],
)
def test_a_set_uv_could_not_install_is_the_pair_and_leaves_nothing(wheel_scene, requirements):
    """PIN-63, PIN-64: where github.com answered but uv exits on the set, the pair names uv's exit and asks to run again,
    and nothing stays in `environments/`."""
    (wheel_scene.root / "plain").mkdir()
    wheel_scene.serve(requirements(wheel_scene))
    done = wheel_scene.run("check", "files")
    lines = done.stderr.splitlines()
    assert (done.returncode, lines[0].startswith(f"error: cannot prepare quality {wheel_scene.release}, which the gate pins · uv exited "), lines[-1], wheel_scene.staged()) == (
        2, True, "next: quality check again", [],
    )


@dataclass
class FakeUv:
    """`process.run_bounded_in_own_group` for a release with a wheel set: quality's remote shows the tag at `commit`, and
    uv's `venv` takes `venv_seconds` of the clock, then `pip install` ends with `exit_code` and `stderr`."""

    commit: str
    clock: Clock
    venv_seconds: float = 0
    exit_code: int = 0
    stderr: str = ""
    calls: list = field(default_factory=list)

    def __call__(self, command, timeout, _environment=None, _encoding="utf-8", *, cwd=None, every_second=None, input_text=None):
        self.calls.append((command[:2], timeout))
        if command[0] == "git":
            return subprocess.CompletedProcess(command, 0, f"{self.commit}\trefs/tags/{SET_RELEASE}\n", "")
        if command[1] == "venv":
            self.clock.now += self.venv_seconds
            Path(command[-1]).mkdir()
            return subprocess.CompletedProcess(command, 0, "", "")
        environment = Path(command[command.index("--python") + 1]).parent.parent
        if self.exit_code == 0:
            (environment / "bin").mkdir(exist_ok=True)
            (environment / "bin" / "python").symlink_to(sys.executable)
            (environment / "bin" / "quality").write_text("#!/bin/sh\n")
            (environment / "bin" / "quality").chmod(0o755)
        return subprocess.CompletedProcess(command, self.exit_code, "", self.stderr)


class Replaced(Exception):
    """The process became `quality`."""


@pytest.fixture
def preparing(tmp_path, monkeypatch):
    """Runs `pin.reexecute` at a release with a wheel set against a `FakeUv` and returns what it raised."""
    commit = "5e" * 20
    clock = Clock()

    @contextmanager
    def live(_name, _fact):
        yield lambda _fact: None

    def replaced(executable, _words, _environment):
        raise Replaced(executable)

    monkeypatch.setattr(pin.time, "monotonic", clock)
    monkeypatch.setattr(process, "replace_process", replaced)

    def prepare(**uv) -> tuple[FakeUv, Exception]:
        fake = FakeUv(commit, clock, **uv)
        monkeypatch.setattr(process, "run_bounded_in_own_group", fake)
        with pytest.raises((CannotJudge, Replaced)) as raised:
            pin.reexecute(pin.ReleaseAtPin(Release(SET_RELEASE), commit), "quality check", ["check"], {"XDG_CACHE_HOME": str(tmp_path / "cache")}, live)
        return fake, raised.value

    return prepare


@pytest.mark.parametrize(
    ("venv_seconds", "calls", "fact"),
    [
        pytest.param(100, [(["uv", "venv"], 600), (["uv", "pip"], 500)], "uv exited 1", id="what the first call left, the second gets"),
        pytest.param(
            pin.PREPARE_TIMEOUT_SECONDS, [(["uv", "venv"], 600)], f"uv did not finish within {pin.PREPARE_TIMEOUT_SECONDS} seconds",
            id="the first call used it up",
        ),
    ],
)
def test_one_deadline_bounds_both_uv_calls(preparing, venv_seconds, calls, fact):
    """PIN-66, PIN-64: `uv venv` and `uv pip install` share one time limit, and a run out of time is the set's pair, which
    asks to run again."""
    fake, refusal = preparing(venv_seconds=venv_seconds, exit_code=1)
    uv_calls = [call for call in fake.calls if call[0][0] == "uv"]
    assert (uv_calls, refusal.reason.fact, refusal.reason.next_steps) == (
        calls, f"cannot prepare quality {SET_RELEASE}, which the gate pins · {fact}", (Instruction("quality check again"),),
    )


@pytest.mark.parametrize(
    ("flagging_stderr", "shown"),
    [
        pytest.param(False, ": c\nd\ne\nf\ng", id="uv's last five lines, cleared"),
        pytest.param(True, " · 7 stderr lines withheld · not cleared by gitleaks", id="withheld, not cleared"),
    ],
)
def test_a_failed_preparation_is_its_pair_with_uv_s_stderr_only_once_gitleaks_clears_it(preparing, served_scanners, flagging_stderr, shown):
    """PIN-65: uv's stderr shows as its last five lines only once gitleaks clears all of it, else as the count of lines
    withheld."""
    fake_gitleaks(served_scanners, on_scan=vetting(flagging(FAKE_KEY)))
    lines = ["a", "b", "c", "d", "e", "f", f"aws_access_key_id = {FAKE_KEY}" if flagging_stderr else "g"]
    _, refusal = preparing(exit_code=2, stderr="\n".join(lines))
    assert refusal.reason.fact == f"cannot prepare quality {SET_RELEASE}, which the gate pins · uv exited 2{shown}"


def test_a_stale_environment_is_removed_only_after_the_new_one_stands(preparing, tmp_path, monkeypatch):
    """PIN-58: the old environment goes into the staging directory and is removed with it once the new one is placed, so a
    removal that stops leaves no placed half-deleted environment."""
    placed = tmp_path / "cache" / "overnightworks-quality" / pin.ENVIRONMENTS / SET_RELEASE
    (placed / "bin").mkdir(parents=True)
    (placed / "bin" / "quality").write_text("#!/bin/sh\nexit 7\n")
    (placed / "bin" / "quality").chmod(0o755)
    removed = []
    real_rmtree = shutil.rmtree

    def noting(path, *arguments, **keywords):
        if Path(path).parent == placed.parent:
            removed.append(sorted(entry.name for entry in Path(path).iterdir()) + [(placed / "bin" / "python").exists()])
        return real_rmtree(path, *arguments, **keywords)

    monkeypatch.setattr(shutil, "rmtree", noting)
    _, replaced = preparing()
    assert (replaced.args, removed) == ((placed / "bin" / "quality",), [["stale", True]])
