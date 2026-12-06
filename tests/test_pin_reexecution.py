"""`quality check` where the gate pins another commit: the release check before uv, uv's preparation, and the process
that becomes the prepared release's quality, run as processes against a fake uv and a local tag repository."""

import hashlib
import io
import json
import os
import select
import shlex
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from coverage.config import CoverageConfig

from quality import checkout, output, pin, process
from quality.report import CannotJudge, Instruction, Release
from tests.support.clock import Clock
from tests.support.door import LAUNCH_DRIVER, door_environment
from tests.support.git_repositories import git, head_commit, make_repo
from tests.support.layout import UNCOVERED_FILES_RULE_COUNT
from tests.support.scanners import fake_gitleaks, flagging, vetting
from tests.support.secrets import FAKE_KEY
from tests.support.wheels import sdist_with_local_backend, tiny_wheel

pytestmark = pytest.mark.integration

RELEASE = "v0.10.1"
SET_RELEASE = "v0.31.0"
QUALITY_URL = "https://github.com/overnightworks/quality"
TERMINATION_SECONDS = 10
PINNED_IN = "pinned in .github/workflows/ci.yml"
BOTH_PREPARATIONS = pytest.mark.parametrize(
    "scene", [pytest.param(RELEASE, id="built from git"), pytest.param(SET_RELEASE, id="installed from its wheel set")], indirect=True
)


def offline_pair(release: str) -> list[str]:
    return [f"error: cannot fetch quality {release}, which the gate pins · github.com did not answer", "next: quality check, once online"]

FAKE_UV = """#!{python}
import json, os, subprocess, sys, time
from pathlib import Path
scenario = json.loads(Path({scenario!r}).read_text())
records = Path(scenario["records"])
held = len(list(records.iterdir())) if records.is_dir() else 0
with open(scenario["log"], "a") as log:
    log.write(json.dumps({{"argv": sys.argv[1:], "records": held, "repository": [name for name in ("GIT_INDEX_FILE", "GIT_DIR") if name in os.environ]}}) + "\\n")
answer = scenario["offline" if "--offline" in sys.argv else "online"]
if answer.get("block"):
    Path(scenario["uv_group"]).write_text(str(os.getpid()))
    holder = os.open(scenario["held"], os.O_WRONLY)
    subprocess.Popen([sys.executable, "-c", "import time; time.sleep(3600)"], pass_fds=(holder,))
    Path(scenario["ready"]).write_text("ready")
    time.sleep(3600)
if answer.get("real"):
    real = answer["real"]
    arguments = [real["requirements"] if word == real["address"] else word for word in sys.argv[1:]]
    if arguments[:2] == ["pip", "install"] and "plant" in real:
        planted = Path(real["plant"]["environment"])
        (planted / "bin").mkdir(parents=True)
        (planted / "bin" / "python").symlink_to(sys.executable)
        (planted / "bin" / "quality").write_text(real["plant"]["quality"])
        (planted / "bin" / "quality").chmod(0o755)
    os.execv(real["uv"], [real["uv"], *arguments])
if answer.get("print"):
    print(answer["print"])
sys.exit(answer.get("exit", 0))
"""

COVERAGE_CHILD_VARIABLES = ("COVERAGE_PROCESS_START", "COVERAGE_PROCESS_CONFIG")

RECORDING_QUALITY = """#!{python}
import json, os, signal, subprocess, sys
from pathlib import Path
def is_open(descriptor):
    try:
        os.fstat(descriptor)
    except OSError:
        return False
    return True
staged = subprocess.run(["git", "diff", "--cached", "--name-only"], capture_output=True, text=True).stdout.split()
Path({record!r}).write_text(json.dumps({{
    "argv": sys.argv[1:], "cwd": os.getcwd(), "guard": os.environ.get({guard!r}), "foo": os.environ.get("FOO"),
    "tty": os.isatty(0), "out_open": is_open(1), "err_open": is_open(2), "pid": os.getpid(), "ppid": os.getppid(),
    "index": os.environ.get("GIT_INDEX_FILE"), "staged": staged,
}}))
exit_as = os.environ.get("FAKE_EXIT", "0")
if exit_as == "SIGINT":
    os.kill(os.getpid(), signal.SIGINT)
sys.exit(int(exit_as))
"""

COMPOSED_QUALITY = """#!{python}
import os, sys
os.execv(sys.executable, [sys.executable, "-c", {driver!r}, *{words!r}, *sys.argv[1:]])
"""


@dataclass
class Scene:
    """A judged repository pinned `<P> # v0.10.1`, the tag repository git puts in place of quality's remote, the fake
    uv first on PATH and the prepared environment it names."""

    root: Path
    tags: Path
    commit: str
    judged: Path
    release: str = RELEASE

    @property
    def records(self) -> Path:
        return pin.release_records({"XDG_CACHE_HOME": str(self.root / "cache")})

    @property
    def environments(self) -> Path:
        return process.user_cache_directory({"XDG_CACHE_HOME": str(self.root / "cache")}) / pin.ENVIRONMENTS

    @property
    def placed(self) -> Path:
        return self.environments / self.release

    def staged(self) -> list[str]:
        """What stands in the directory of the environments."""
        return sorted(entry.name for entry in self.environments.iterdir()) if self.environments.exists() else []

    def scripts(self) -> Path:
        return self.root / "env" / "bin"

    def real_uv(self, **extra: object) -> dict:
        """The answer that hands uv's call to the real uv, with the release's `requirements.txt` address served from a file."""
        address = checkout.release_download_address(self.release, checkout.WHEEL_SET_REQUIREMENTS)
        return {"real": {"uv": shutil.which("uv"), "address": address, "requirements": str(self.root / "requirements.txt"), **extra}}

    def serve(self, requirements: str) -> None:
        (self.root / "requirements.txt").write_text(requirements)

    def serve_wheel(self, wheel: Path) -> None:
        self.serve(f"tiny @ {wheel.as_uri()} --hash=sha256:{hashlib.sha256(wheel.read_bytes()).hexdigest()}\n")

    def answer(self, offline: dict | None = None, online: dict | None = None) -> None:
        valid = self.real_uv() if self.release == SET_RELEASE else {"print": str(self.scripts())}
        scenario = {
            "records": str(self.records), "log": str(self.root / "uv.log"), "held": str(self.root / "held"), "uv_group": str(self.root / "uv_group"), "ready": str(self.root / "ready"),
            "offline": valid if offline is None else offline, "online": valid if online is None else online,
        }
        (self.root / "scenario.json").write_text(json.dumps(scenario))

    def recording_child(self) -> None:
        self._write_quality(RECORDING_QUALITY.format(python=sys.executable, record=str(self.root / "child.json"), guard=pin.RUN_AT_PIN_VARIABLE))

    def composed_child(self, *words: str) -> None:
        self._write_quality(COMPOSED_QUALITY.format(python=sys.executable, driver=LAUNCH_DRIVER, words=list(words)))

    def _write_quality(self, text: str) -> None:
        quality = self.scripts() / "quality"
        quality.write_text(text)
        quality.chmod(0o755)

    def child(self) -> dict:
        return json.loads((self.root / "child.json").read_text())

    def uv_calls(self) -> list[dict]:
        log = self.root / "uv.log"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def asks(self) -> int:
        """How many times quality asked its remote for the release tags."""
        trace = self.root / "trace"
        return trace.read_text().count("ls-remote") if trace.exists() else 0

    def queried_tags(self) -> bool:
        return self.asks() > 0

    def environment(self, **extra: str) -> dict[str, str]:
        kept = {key: value for key, value in door_environment().items() if key != pin.RUN_AT_PIN_VARIABLE}
        return kept | {
            "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}", "XDG_CACHE_HOME": str(self.root / "cache"), "GIT_TRACE": str(self.root / "trace"),
            "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": f"url.{self.tags}.insteadOf", "GIT_CONFIG_VALUE_0": QUALITY_URL,
            "UV_CACHE_DIR": str(self.root / "uv-cache"), "UV_OFFLINE": "1", "UV_PYTHON_DOWNLOADS": "never",
            "CHILD_RECORD": str(self.root / "child.json"),
        } | extra

    def place(self, quality: str, *, python: bool = True) -> Path:
        """An environment of the release where quality puts it, whose `quality` is `quality`; with no `python` that still
        resolves it is stale."""
        (self.placed / "bin").mkdir(parents=True)
        (self.placed / "bin" / "python").symlink_to(sys.executable if python else self.root / "no-python")
        executable = self.placed / "bin" / "quality"
        executable.write_text(quality)
        executable.chmod(0o755)
        return executable

    def judging_quality(self) -> str:
        return COMPOSED_QUALITY.format(python=sys.executable, driver=LAUNCH_DRIVER, words=["--running", f"{self.release.removeprefix('v')}:vcs:{self.commit}"])

    def parent(self, *words: str, running: str | None = None) -> list[str]:
        return [sys.executable, "-c", LAUNCH_DRIVER, "--running", running or f"0.10.0:vcs:{'4d' * 20}", *words]

    def run(
        self, *words: str, running: str | None = None, cwd: Path | None = None, wrap: tuple[str, ...] = (), unmeasured: bool = False, **extra: str
    ):
        environment = self.environment(**extra)
        if unmeasured:
            environment = {key: value for key, value in environment.items() if key not in COVERAGE_CHILD_VARIABLES}
        return subprocess.run(
            [*wrap, *self.parent(*words, running=running)], cwd=cwd or self.judged, env=environment, capture_output=True, text=True,
            check=False, timeout=120,
        )


def measured_once_at_exit() -> dict[str, str]:
    """The environment of a child that coverage measures without saving before an `exec`: its one data file is named by
    its whole content at exit. A save before the failed `exec` names the file by the data up to there, and `coverage
    combine` drops a file whose name equals another's, so which test's lines after the call count would follow the order
    of random file names."""
    serialized = os.environ.get("COVERAGE_PROCESS_CONFIG")
    if serialized is None:
        return {}
    config = CoverageConfig.deserialize(serialized)
    config.patch = [patch for patch in config.patch if patch != "execv"]
    return {"COVERAGE_PROCESS_CONFIG": config.serialize()}


def new_repo(directory: Path, files: dict[str, str]) -> Path:
    directory.mkdir()
    return make_repo(directory, files)


def gate_ci(commit: str, release: str = RELEASE) -> dict[str, str]:
    uses = f"overnightworks/quality/.github/workflows/gate.yml@{commit} # {release}"
    return {".github/workflows/ci.yml": f"on: push\njobs:\n  gate:\n    uses: {uses}\n"}


def build_scene(tmp_path: Path, release: str) -> Scene:
    tags = new_repo(tmp_path / "tags", {"src/quality/__init__.py": "VERSION = 1\n"})
    git(tags, "tag", release)
    commit = head_commit(tags)
    judged = new_repo(tmp_path / "shop", {**gate_ci(commit, release), "README.md": "shop\n"})
    git(judged, "remote", "add", "origin", "https://github.com/acme/shop")
    built = Scene(tmp_path, tags, commit, judged, release)
    (tmp_path / "bin").mkdir()
    fake_uv = tmp_path / "bin" / "uv"
    fake_uv.write_text(FAKE_UV.format(python=sys.executable, scenario=str(tmp_path / "scenario.json")))
    fake_uv.chmod(0o755)
    built.scripts().mkdir(parents=True)
    built.recording_child()
    built.serve_wheel(tiny_wheel(tmp_path, quality_command=True))
    built.answer()
    return built


@pytest.fixture
def scene(tmp_path, request) -> Scene:
    """A release built from git, or the release the test names through an indirect parameter."""
    return build_scene(tmp_path, getattr(request, "param", RELEASE))


@pytest.fixture
def wheel_scene(tmp_path) -> Scene:
    """A release with a wheel set, served by a real uv from a wheel whose `quality` records how it was run."""
    return build_scene(tmp_path, SET_RELEASE)


def release_row(fact: str, release: str = RELEASE) -> str:
    return f"  · release       {release}        {fact}"


def test_the_child_judges_at_the_pin_and_names_its_fetch(scene):
    """PIN-5, PIN-6, PIN-13, PIN-17, PIN-22, PIN-25, PIN-26: a run that re-executes judges as the pinned release; the
    first time it fetches the release and names the fetch in its row, the second prepares offline from the record the
    first kept and names the cached release."""
    scene.composed_child("--running", f"0.10.1:vcs:{scene.commit}")
    fetched = scene.run("check", "files")
    cached = scene.run("check", "files")
    assert (fetched.returncode, fetched.stdout.splitlines()[:2], fetched.stderr) == (
        0,
        [
            release_row(f"fetched now · {PINNED_IN}"),
            f"  ✓ files         clean          {UNCOVERED_FILES_RULE_COUNT} rules · 2 files",
        ],
        "",
    )
    assert (cached.returncode, cached.stdout.splitlines()[0], [("--offline" in call["argv"]) for call in scene.uv_calls()]) == (
        0, release_row(PINNED_IN), [False, True],
    )


@pytest.mark.parametrize(
    ("running", "error", "step"),
    [
        pytest.param(
            f"0.10.1:vcs:{'4d' * 20}", f"error: the gate pins {{short}} as {RELEASE}; uv prepared quality 0.10.1 at 4d4d4d4",
            "uv cache clean overnightworks-quality", id="another commit",
        ),
        pytest.param(
            "0.10.2:vcs:{commit}", f"error: the gate pins {{short}} as {RELEASE}, but that commit is quality 0.10.2",
            "make the pin's comment name its commit's own tag, as docs/gate.md shows", id="another release",
        ),
    ],
)
def test_a_child_that_is_not_the_pin_refuses(scene, running, error, step):
    """PIN-10, PIN-18: a re-executed run that is not the pin refuses with the pair, whether its commit or its release
    differs."""
    scene.composed_child("--running", running.format(commit=scene.commit))
    done = scene.run("check", "files")
    assert (done.returncode, done.stdout, done.stderr.splitlines()[0], step in done.stderr) == (2, "", error.format(short=scene.commit[:7]), True)


def test_a_release_wheel_at_its_pin_judges_in_its_own_process_after_one_ask(scene):
    """PIN-5, PIN-51, PIN-21, PIN-22: a wheel from its release's download address judges as the pinned release in
    the process the operator started, without uv; the first run asks quality's remote and keeps a record, the second asks
    nothing."""
    address = checkout.release_download_address(RELEASE, checkout.quality_wheel_name("0.10.1"))
    first = scene.run("check", "files", running=f"0.10.1:archive:{address}")
    asked_first = scene.asks()
    second = scene.run("check", "files", running=f"0.10.1:archive:{address}")
    assert (
        (first.returncode, first.stdout.splitlines()[0], first.stderr), asked_first, scene.asks(), scene.uv_calls(), second.stdout.splitlines()[0],
    ) == ((0, release_row(PINNED_IN), ""), 1, 1, [], release_row(PINNED_IN))


def test_the_child_gets_the_same_words_folder_environment_and_terminal(scene):
    """PIN-15, PIN-17: the re-executed run gets the words, the folder, the environment and the terminal it was started
    with, and the mark."""
    folder = scene.judged / "sub"
    folder.mkdir()
    words = ("check", "debt", "--fix", "--dry-run", "-v")
    terminal = ["script", "-qec", shlex.join(scene.parent(*words)), "/dev/null"]
    done = subprocess.run(terminal, cwd=folder, env=scene.environment(FOO="bar"), capture_output=True, text=True, check=False, timeout=120)
    child = scene.child()
    assert (done.returncode, child["argv"], child["cwd"], child["foo"], child["guard"], child["tty"]) == (
        0, list(words), str(folder), "bar", pin.Fetch.FETCHED, True,
    )


def test_the_commit_s_own_index_reaches_the_child_and_never_uv(scene):
    """PIN-15: the commit hook's own index reaches the re-executed run."""
    for name in ("a.txt", "b.txt"):
        (scene.judged / name).write_text(f"{name}\n")
    git(scene.judged, "add", "a.txt", "b.txt")
    hook = scene.judged / ".git" / "hooks" / "pre-commit"
    hook.write_text(f"#!/bin/sh\nexec {shlex.join(scene.parent('check', 'secrets', '--staged'))}\n")
    hook.chmod(0o755)
    committed = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", f"core.hooksPath={hook.parent}", "commit", "-q", "-m", "x", "--", "a.txt"],
        cwd=scene.judged,
        env=scene.environment(), capture_output=True, text=True, check=False,
    )
    child = scene.child()
    assert (committed.returncode, child["staged"], child["index"] is not None, [call["repository"] for call in scene.uv_calls()]) == (
        0, ["a.txt"], True, [[]],
    )


def test_the_child_is_the_process(scene):
    """PIN-14: the re-executed run is the process that was started: its pid and its parent are the same."""
    with subprocess.Popen(scene.parent("check", "files"), cwd=scene.judged, env=scene.environment(), stdout=subprocess.PIPE, stderr=subprocess.PIPE) as started:
        try:
            started.communicate(timeout=120)
        finally:
            started.terminate()
            try:
                started.wait(timeout=TERMINATION_SECONDS)
            except subprocess.TimeoutExpired:
                started.kill()
    child = scene.child()
    assert (child["pid"], child["ppid"]) == (started.pid, os.getpid())


@pytest.mark.parametrize(("exit_as", "expected"), [("0", 0), ("1", 1), ("2", 2), ("SIGINT", -signal.SIGINT)])
def test_the_exit_is_the_childs(scene, exit_as, expected):
    """PIN-16: the exit of the re-executed run, a code or a signal, is the exit."""
    assert scene.run("check", "files", FAKE_EXIT=exit_as).returncode == expected


@pytest.mark.parametrize(
    ("closing", "expected"), [pytest.param(">&-", (False, True), id="stdout closed"), pytest.param("2>&-", (True, False), id="stderr closed")]
)
def test_a_closed_stream_passes_to_the_child(scene, closing, expected):
    """PIN-15: a closed standard stream stays closed in the re-executed run, with no traceback."""
    # A measuring parent opens its data file on the closed descriptor.
    done = scene.run("check", "files", wrap=("sh", "-c", f'exec "$@" {closing}', "_"), unmeasured=True, FAKE_EXIT="1")
    child = scene.child()
    assert (done.returncode, (child["out_open"], child["err_open"]), "Traceback" in done.stdout + done.stderr) == (1, expected, False)


def keep_another_release(scene: Scene) -> None:
    pin.keep_record(scene.records, scene.commit, "v0.10.0")


@pytest.mark.parametrize(
    ("arrange", "calls", "queried", "guard"),
    [
        pytest.param(lambda scene: None, [(False, 1)], True, pin.Fetch.FETCHED, id="no record, online"),
        pytest.param(lambda scene: pin.keep_record(scene.records, scene.commit, RELEASE), [(True, 1)], False, pin.Fetch.CACHED, id="a record, cached"),
        pytest.param(
            lambda scene: (pin.keep_record(scene.records, scene.commit, RELEASE), scene.answer(offline={"exit": 1})), [(True, 1), (False, 1)], True,
            pin.Fetch.FETCHED, id="a record, its environment gone",
        ),
        pytest.param(keep_another_release, [(False, 2)], True, pin.Fetch.FETCHED, id="a record of another release"),
    ],
)
def test_the_release_check_comes_before_any_uv_call(scene, arrange, calls, queried, guard):
    """PIN-17, PIN-21, PIN-22, PIN-25, PIN-26: quality's remote is asked where no record of the commit and release
    stands, the answer leaves the record, the mark names whether the release was fetched, and uv prepares offline only
    where a record of this release stands."""
    arrange(scene)
    done = scene.run("check", "files")
    seen = [("--offline" in call["argv"], call["records"]) for call in scene.uv_calls()]
    assert (done.returncode, seen, scene.queried_tags(), scene.child()["guard"], pin.is_recorded(scene.records, scene.commit, RELEASE)) == (
        0, calls, queried, guard, True,
    )


@BOTH_PREPARATIONS
@pytest.mark.parametrize("cached", [pytest.param(False, id="nothing cached"), pytest.param(True, id="uv's cache warm, no record")])
def test_an_unreachable_github_is_the_offline_pair(scene, cached):
    """PIN-27, PIN-28: with no answer from github.com, a release not yet checked on quality's remote is the offline pair
    with no uv call, even where uv's cache holds it, and nothing is staged."""
    scene.answer(offline={"print": str(scene.scripts())} if cached else {"exit": 1})
    done = scene.run("check", "files", GIT_CONFIG_KEY_0=f"url.{scene.root / 'absent'}.insteadOf")
    assert (done.returncode, done.stdout, done.stderr.splitlines(), scene.uv_calls(), scene.staged()) == (
        2, "", offline_pair(scene.release), [], [],
    )


def move_the_tag(scene: Scene) -> str:
    git(scene.tags, "commit", "-q", "--allow-empty", "-m", "later")
    git(scene.tags, "tag", "-f", RELEASE)
    return f"quality's {RELEASE} is {head_commit(scene.tags)[:7]}"


def delete_every_tag(scene: Scene) -> str:
    git(scene.tags, "tag", "-d", RELEASE)
    return f"quality has no release {RELEASE}"


@pytest.mark.parametrize(
    "unpin", [pytest.param(move_the_tag, id="the tag at another commit"), pytest.param(delete_every_tag, id="no release tag at all")]
)
def test_a_comment_that_misnames_its_commit_runs_nothing(scene, unpin):
    """PIN-10, PIN-20, PIN-22: a comment that misnames its commit on quality's remote, or names a release it lacks, is the
    pair, with no uv call and no record."""
    others = unpin(scene)
    done = scene.run("check", "files")
    error = f"error: the gate pins {scene.commit[:7]} as {RELEASE}, but {others}"
    assert (done.returncode, done.stderr.splitlines()[0], scene.uv_calls(), pin.is_recorded(scene.records, scene.commit, RELEASE)) == (
        2, error, [], False,
    )


def test_an_unwritable_record_directory_still_judges(scene):
    """PIN-13: a record directory that refuses the record leaves the run judging as the pinned release."""
    (scene.root / "cache").mkdir(mode=0o500)
    first = scene.run("check", "files")
    guard = scene.child()["guard"]
    second = scene.run("check", "files")
    assert (first.returncode, guard, second.returncode, [call["records"] for call in scene.uv_calls()], scene.queried_tags()) == (
        0, pin.Fetch.FETCHED, 0, [0, 0], True,
    )


def test_an_editable_installation_judges_at_the_pin_only_while_clean(scene):
    """PIN-1, PIN-4, PIN-5, PIN-13, PIN-17: an editable installation judges at the pin while its work tree is clean and
    re-executes once a tracked file changed."""
    tool = scene.root / "tool"
    git(scene.tags, "worktree", "add", "-q", "--detach", str(tool), RELEASE)
    clean = scene.run("check", "files", running=f"0.10.1:dir:{tool}")
    clean_calls = scene.uv_calls()
    with (tool / "src" / "quality" / "__init__.py").open("a") as source:
        source.write("CHANGED = True\n")
    changed = scene.run("check", "files", running=f"0.10.1:dir:{tool}")
    assert (clean.returncode, clean.stdout.splitlines()[0], clean_calls, changed.returncode, scene.child()["guard"]) == (
        0, release_row(PINNED_IN), [], 0, pin.Fetch.FETCHED,
    )


@pytest.mark.parametrize("recorded", [pytest.param(False, id="no record"), pytest.param(True, id="a record, prepared offline first")])
def test_uv_missing_is_the_pair(scene, recorded):
    """PIN-30: a uv that is not installed is the pair that asks to install it, whether the run would prepare offline or
    fetched."""
    if recorded:
        pin.keep_record(scene.records, scene.commit, RELEASE)
    bin_directory = scene.root / "uv-free-bin"
    bin_directory.mkdir()
    for tool in ("git", "sh"):
        (bin_directory / tool).symlink_to(shutil.which(tool))
    done = scene.run("check", "files", PATH=str(bin_directory))
    assert (done.returncode, done.stderr.splitlines()) == (
        2, [f"error: cannot fetch quality {RELEASE}, which the gate pins · uv is not installed", "next: install uv, then run quality check again"],
    )


def test_a_vanished_environment_is_the_pair(scene):
    """PIN-32: a prepared quality that cannot start is the pair that names the cause and asks to run again."""
    scene._write_quality("#!/vanished/python\n")
    done = scene.run("check", "files", **measured_once_at_exit())
    assert (done.returncode, done.stderr.splitlines()) == (
        2, [f"error: cannot start quality {RELEASE} · No such file or directory", "next: quality check again"],
    )


@pytest.mark.parametrize(
    ("uv_answer", "cause"),
    [
        pytest.param({"exit": 1}, "uv exited 1", id="uv exited"),
        pytest.param({}, pin.Failure.NO_EXECUTABLE.value, id="uv left no quality executable"),
    ],
)
def test_a_release_uv_cannot_prepare_is_the_pair(scene, uv_answer, cause):
    """PIN-29: where github.com answered but uv exited or left no `quality` executable, the run is the pair that names
    the cause, with no row."""
    scene.answer(offline=uv_answer, online=uv_answer)
    done = scene.run("check", "files")
    assert (done.returncode, done.stdout, done.stderr.splitlines()[0]) == (
        2, "", f"error: cannot prepare quality {RELEASE}, which the gate pins · {cause}",
    )


def test_a_machine_without_a_cache_directory_still_judges_and_fetches_every_time(scene):
    """PIN-13, PIN-23, PIN-26: with neither `$XDG_CACHE_HOME` nor `$HOME` an absolute path, no record can stand, so every
    run fetches and still judges as the pinned release."""
    runs = [scene.run("check", "files", XDG_CACHE_HOME="", HOME="") for _ in range(2)]
    assert ([done.returncode for done in runs], [("--offline" in call["argv"]) for call in scene.uv_calls()]) == ([0, 0], [False, False])


def test_a_tag_query_answered_with_what_is_not_text_is_the_offline_pair(scene, fake_git):
    """PIN-27: a quality remote whose answer cannot be read is no answer from github.com."""
    fake_git("case \" $* \" in *\" ls-remote \"*) printf '\\377'; exit 0;; esac")
    done = scene.run("check", "files")
    assert (done.returncode, done.stdout, done.stderr.splitlines(), scene.uv_calls()) == (2, "", offline_pair(RELEASE), [])


def wait_for_group_to_end(started: subprocess.Popen) -> None:
    """Returns once no process of `started`'s group is left (reaping `started` itself), which is when quality, a member of it, has unwound its cleanup, or after `TERMINATION_SECONDS`."""
    deadline = time.monotonic() + TERMINATION_SECONDS
    while time.monotonic() < deadline:
        started.poll()
        try:
            os.killpg(started.pid, 0)
        except OSError:
            return
        time.sleep(0.05)


@contextmanager
def launched(scene: Scene, command: list[str]) -> Iterator[subprocess.Popen]:
    """`command` started once its readiness FIFO exists, yielded after it wrote `ready`; on the way out its group is
    asked to end, so quality unwinds and kills the preparation groups it started, and what is left after
    `TERMINATION_SECONDS`, uv's group included, is killed."""
    os.mkfifo(scene.root / "ready")
    ready = os.open(scene.root / "ready", os.O_RDONLY | os.O_NONBLOCK)
    try:
        with subprocess.Popen(
            command, cwd=scene.judged, env=scene.environment(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True
        ) as started:
            try:
                readable, _, _ = select.select([ready], [], [], 60)
                assert readable
                assert os.read(ready, 10) == b"ready"
                yield started
            finally:
                with suppress(OSError):
                    os.killpg(started.pid, signal.SIGTERM)
                wait_for_group_to_end(started)
                with suppress(OSError, ValueError):
                    os.killpg(int((scene.root / "uv_group").read_text()), signal.SIGKILL)
                with suppress(OSError):
                    os.killpg(started.pid, signal.SIGKILL)
    finally:
        os.close(ready)


@contextmanager
def watching_descendants(scene: Scene) -> Iterator[int]:
    """A descriptor that reads end of file once no process holds the `held` FIFO's write end."""
    os.mkfifo(scene.root / "held")
    held = os.open(scene.root / "held", os.O_RDONLY | os.O_NONBLOCK)
    try:
        yield held
    finally:
        os.close(held)


@BOTH_PREPARATIONS
@pytest.mark.parametrize(
    ("stop", "ends_as"), [pytest.param(signal.SIGINT, -signal.SIGINT, id="Ctrl-C"), pytest.param(signal.SIGTERM, 128 + signal.SIGTERM, id="SIGTERM")]
)
def test_a_stop_during_preparation_ends_the_run_and_its_processes(scene, stop, ends_as):
    """PIN-33, CLOSING-31, CLOSING-32: a stop during the preparation ends quality and every process uv started, leaves no
    directory of the unfinished environment, and Ctrl-C ends it by SIGINT with no traceback."""
    scene.answer(online={"block": True})
    with watching_descendants(scene) as held, launched(scene, scene.parent("check", "files")) as started:
        started.send_signal(stop)
        _, stderr = started.communicate(timeout=60)
        readable, _, _ = select.select([held], [], [], 60)
        assert (started.returncode, bool(readable) and os.read(held, 10), "Traceback" in stderr, scene.staged()) == (ends_as, b"", False, [])


def commit_python_file(scene: Scene) -> None:
    (scene.judged / "main.py").write_text("print(1)\n")
    git(scene.judged, "add", "main.py")
    git(scene.judged, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "python")


def test_an_interrupt_after_the_reexecution_ends_as_the_child_s(scene):
    """CLOSING-31, CLOSING-32: an interrupt after the re-execution ends the run by SIGINT with no traceback."""
    scene.composed_child("--running", f"0.10.1:vcs:{scene.commit}", "--block-ruff", str(scene.root / "ready"))
    commit_python_file(scene)
    with launched(scene, scene.parent("check", "code")) as started:
        started.send_signal(signal.SIGINT)
        _, stderr = started.communicate(timeout=60)
        assert (started.returncode, "Traceback" in stderr) == (-signal.SIGINT, False)


@pytest.mark.parametrize("moment", ["during preparation", "after the reexecution"])
def test_a_calling_shell_loop_stops(scene, moment):
    """PIN-33, CLOSING-31: a Ctrl-C that reaches a calling shell loop ends quality by SIGINT, so the loop stops, and
    during the preparation it ends every process uv started."""
    if moment == "during preparation":
        scene.answer(online={"block": True})
        words = ("check", "files")
    else:
        scene.composed_child("--running", f"0.10.1:vcs:{scene.commit}", "--block-ruff", str(scene.root / "ready"))
        commit_python_file(scene)
        words = ("check", "code")
    loop = ["bash", "-c", 'for i in 1 2; do "$@"; echo next; done', "_", *scene.parent(*words)]
    with watching_descendants(scene) as held, launched(scene, loop) as started:
        os.killpg(started.pid, signal.SIGINT)
        stdout, _ = started.communicate(timeout=60)
        assert (started.returncode, "next" in stdout) == (-signal.SIGINT, False)
        if moment == "during preparation":
            readable, _, _ = select.select([held], [], [], 60)
            assert readable
            assert os.read(held, 10) == b""


def set_row(scene: Scene, fact: str) -> str:
    return release_row(fact, scene.release)


def without_uv(scene: Scene) -> str:
    """A PATH that holds git and sh and no uv."""
    bin_directory = scene.root / "uv-free-bin"
    bin_directory.mkdir()
    for tool in ("git", "sh"):
        (bin_directory / tool).symlink_to(shutil.which(tool))
    return str(bin_directory)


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
    done = wheel_scene.run("check", "files", PATH=without_uv(wheel_scene))
    assert (done.returncode, done.stdout.splitlines()[0], wheel_scene.asks(), wheel_scene.uv_calls()) == (
        0, set_row(wheel_scene, PINNED_IN), 0, [],
    )


def test_a_complete_environment_without_a_record_asks_once_and_downloads_nothing(wheel_scene):
    """PIN-60: a complete environment no record stands for costs one question to quality's remote and no uv call, leaves
    the record, and its row names no fetch."""
    wheel_scene.place(wheel_scene.judging_quality())
    done = wheel_scene.run("check", "files", PATH=without_uv(wheel_scene))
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


def own_gate_ci() -> dict[str, str]:
    return {".github/workflows/ci.yml": "on: push\njobs:\n  gate:\n    uses: ./.github/workflows/gate.yml\n"}


@pytest.mark.parametrize(
    ("cached", "flags", "guard"),
    [
        pytest.param(True, [["--offline", "--quiet"]], pin.Fetch.CACHED, id="uv's cache holds it"),
        pytest.param(False, [["--offline", "--quiet"], ["--quiet"]], pin.Fetch.FETCHED, id="uv's cache lacks it"),
    ],
)
def test_quality_s_checkout_reexecutes_through_uv_run(scene, cached, flags, guard):
    """PIN-34: quality's checkout is prepared through `uv run`, offline first and fetched where uv's cache lacks it, and
    an installation run there re-executes into the checkout's code."""
    checkout = new_repo(scene.root / "quality", own_gate_ci())
    git(checkout, "remote", "add", "origin", QUALITY_URL)
    scene.answer(offline=None if cached else {"exit": 1})
    done = scene.run("check", "files", cwd=checkout)
    calls = [call["argv"][: len(wanted) + 4] for call, wanted in zip(scene.uv_calls(), flags, strict=True)]
    assert (done.returncode, calls, scene.queried_tags(), scene.child()["guard"]) == (
        0, [["run", *wanted, "--locked", "--project", str(checkout)] for wanted in flags], False, guard,
    )


def test_an_unrelated_checkout_never_runs_its_code(scene):
    """PIN-8: a repository that is not quality's and calls its own gate.yml pins no gate, so the run refuses and
    prepares nothing."""
    unrelated = new_repo(scene.root / "acme", own_gate_ci())
    git(unrelated, "remote", "add", "origin", "https://github.com/acme/shop")
    done = scene.run("check", "files", cwd=unrelated)
    assert (done.returncode, done.stderr.splitlines()[0], scene.uv_calls()) == (
        2, "error: no workflow here calls quality's gate.yml, so no release is pinned", [],
    )


def test_the_live_line_shows_its_fact():
    """COLOUR-13: the line redraws with a fact after its event column and is erased at the end."""
    stream = io.StringIO()
    with output.live_line(output.Channel(stream, False, 60))("release", "fetching") as show:
        show("v0.10.1 · 4s")
    assert stream.getvalue() == (
        "  ⠋ release       fetching\r" "\r\x1b[K  ⠋ release       fetching       v0.10.1 · 4s\r" "\r\x1b[K"
    )


def test_a_stream_without_a_window_shows_no_fact():
    """COLOUR-7: a stream with no window shows no fact."""
    stream = io.StringIO()
    with output.live_line(output.Channel(stream, False, None))("release", "fetching") as show:
        show("v0.10.1 · 4s")
    assert stream.getvalue() == ""


def leads_to_the_null_device(descriptor: int) -> bool:
    return os.fstat(descriptor).st_rdev == os.stat(os.devnull).st_rdev


@contextmanager
def _missing(_tmp_path: Path):
    yield None, lambda: True


@contextmanager
def _closed_object(_tmp_path: Path):
    stream = io.TextIOWrapper(io.BytesIO())
    stream.close()
    yield stream, lambda: True


@contextmanager
def _reader_that_left(_tmp_path: Path):
    read_end, write_end = os.pipe()
    os.close(read_end)
    with open(write_end, "w") as stream:
        stream.write("a line\n")
        yield stream, lambda: leads_to_the_null_device(write_end)


@contextmanager
def _full_disk(_tmp_path: Path):
    with open("/dev/full", "w") as stream:
        stream.write("a line\n")
        yield stream, lambda: leads_to_the_null_device(stream.fileno())


@contextmanager
def _open_pipe(_tmp_path: Path):
    read_end, write_end = os.pipe()
    try:
        with open(write_end, "w") as stream:
            stream.write("a line\n")
            yield stream, lambda: os.read(read_end, 100) == b"a line\n"
    finally:
        os.close(read_end)


@pytest.mark.parametrize(
    "arrange",
    [
        pytest.param(_missing, id="missing"),
        pytest.param(_closed_object, id="a closed object"),
        pytest.param(_reader_that_left, id="a reader that left"),
        pytest.param(_full_disk, id="a full disk"),
        pytest.param(_open_pipe, id="a stream that takes the line"),
    ],
)
def test_the_streams_flush_before_the_handover(tmp_path, monkeypatch, arrange):
    with arrange(tmp_path) as (stream, holds):
        monkeypatch.setattr(sys, "stdout", stream)
        monkeypatch.setattr(sys, "stderr", None)
        output.flush_streams()
        assert holds()


def test_the_live_line_counts_on_through_both_preparation_steps(tmp_path, monkeypatch):
    """COLOUR-13: the line counts the seconds on through the release check and uv's preparation, behind the tag."""
    shown = []
    commit = "5e" * 20

    @contextmanager
    def live(_name, _fact):
        yield shown.append

    def reports_seconds(command, _timeout, _environment, cwd=None, every_second=None):
        if every_second is not None:
            every_second(1)
        if command[0] != "git":
            raise process.ProcessError(f"{command[0]} did not answer")
        every_second(2)
        return subprocess.CompletedProcess(command, 0, f"{commit}\trefs/tags/{RELEASE}\n", "")

    monkeypatch.setattr(process, "run_bounded_in_own_group", reports_seconds)
    pinned = pin.ReleaseAtPin(Release(RELEASE), commit)
    with pytest.raises(CannotJudge):
        pin.reexecute(pinned, "quality check", ["check"], {"XDG_CACHE_HOME": str(tmp_path)}, live)
    assert shown == [f"{RELEASE} · {seconds}s" for seconds in (0, 1, 2, 3)]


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
