"""`quality check` where the gate pins another commit: the release check before uv, uv's preparation, and the process
that becomes the prepared release's quality, run as processes against a fake uv and a local tag repository."""

import io
import os
import select
import shlex
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

import pytest
from coverage.config import CoverageConfig

from quality import checkout, output, pin, process
from quality.report import CannotJudge, Release
from tests.support.git_repositories import git, head_commit
from tests.support.layout import UNCOVERED_FILES_RULE_COUNT
from tests.support.pin_scene import (
    PINNED_IN,
    QUALITY_URL,
    RELEASE,
    Scene,
    build_scene,
    new_repo,
    offline_pair,
    path_without_uv,
    release_row,
)

pytestmark = pytest.mark.integration

TERMINATION_SECONDS = 10


@pytest.fixture
def scene(tmp_path) -> Scene:
    """A release with a wheel set, whose install leaves a `quality` that records how it was run."""
    built = build_scene(tmp_path, RELEASE)
    built.serve_quality(built.recording_quality())
    return built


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


def test_the_child_judges_at_the_pin_and_names_its_fetch(scene):
    """PIN-5, PIN-6, PIN-13, PIN-17, PIN-22, PIN-54, PIN-59: a run that re-executes judges as the pinned release; the
    first time it installs the release and names the fetch in its row, the second uses the environment the first placed
    and names the cached release."""
    scene.serve_quality(scene.judging_quality())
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
    assert (cached.returncode, cached.stdout.splitlines()[0], [call["argv"][0] for call in scene.uv_calls()]) == (
        0, release_row(PINNED_IN), ["venv", "pip"],
    )


@pytest.mark.parametrize(
    ("running", "error", "step"),
    [
        pytest.param(
            f"{{version}}:vcs:{'4d' * 20}", f"error: the gate pins {{short}} as {RELEASE}; uv prepared quality {{version}} at 4d4d4d4",
            "remove {placed} from the user's cache directory", id="another commit",
        ),
        pytest.param(
            "0.31.1:vcs:{commit}", f"error: the gate pins {{short}} as {RELEASE}, but that commit is quality 0.31.1",
            "make the pin's comment name its commit's own tag, as docs/gate.md shows", id="another release",
        ),
    ],
)
def test_a_child_that_is_not_the_pin_refuses(scene, running, error, step):
    """PIN-10, PIN-18: a re-executed run that is not the pin refuses with the pair, whether its commit or its release
    differs."""
    scene.serve_quality(scene.judging_quality(running=running.format(commit=scene.commit, version=scene.version)))
    done = scene.run("check", "files")
    assert (done.returncode, done.stdout, done.stderr.splitlines()[0], step.format(placed=scene.placed) in done.stderr) == (
        2, "", error.format(short=scene.commit[:7], version=scene.version), True,
    )


def test_a_release_wheel_at_its_pin_judges_in_its_own_process_after_one_ask(scene):
    """PIN-5, PIN-51, PIN-21, PIN-22: a wheel from its release's download address judges as the pinned release in
    the process the operator started, without uv; the first run asks quality's remote and keeps a record, the second asks
    nothing."""
    address = checkout.release_download_address(RELEASE, checkout.quality_wheel_name(scene.version))
    first = scene.run("check", "files", running=f"{scene.version}:archive:{address}")
    asked_first = scene.asks()
    second = scene.run("check", "files", running=f"{scene.version}:archive:{address}")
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
        0, ["a.txt"], True, [[], []],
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
    pin.keep_record(scene.records, scene.commit, "v0.32.0")


def place_with_a_record(scene: Scene) -> None:
    scene.place(scene.recording_quality())
    pin.keep_record(scene.records, scene.commit, RELEASE)


def keep_a_record_only(scene: Scene) -> None:
    pin.keep_record(scene.records, scene.commit, RELEASE)


@pytest.mark.parametrize(
    ("arrange", "calls", "queried", "guard"),
    [
        pytest.param(lambda scene: None, [("venv", 1), ("pip", 1)], True, pin.Fetch.FETCHED, id="no record, online"),
        pytest.param(place_with_a_record, [], False, pin.Fetch.CACHED, id="a record and its environment, cached"),
        pytest.param(keep_a_record_only, [("venv", 1), ("pip", 1)], True, pin.Fetch.FETCHED, id="a record, its environment gone"),
        pytest.param(keep_another_release, [("venv", 2), ("pip", 2)], True, pin.Fetch.FETCHED, id="a record of another release"),
    ],
)
def test_the_release_check_comes_before_any_uv_call(scene, arrange, calls, queried, guard):
    """PIN-17, PIN-21, PIN-22, PIN-59: quality's remote is asked where no record of the commit and release stands, the
    answer leaves the record, the mark names whether the release was fetched, and uv is called only where no complete
    environment of the release stands."""
    arrange(scene)
    done = scene.run("check", "files")
    seen = [(call["argv"][0], call["records"]) for call in scene.uv_calls()]
    assert (done.returncode, seen, scene.queried_tags(), pin.is_recorded(scene.records, scene.commit, RELEASE)) == (0, calls, queried, True)
    assert scene.child()["guard"] == guard


@pytest.mark.parametrize(
    ("placed", "staged"),
    [pytest.param(False, [], id="nothing prepared"), pytest.param(True, [RELEASE], id="prepared, not yet checked on quality's remote")],
)
def test_an_unreachable_github_is_the_offline_pair(scene, placed, staged):
    """PIN-27, PIN-28: with no answer from github.com, a release not yet checked on quality's remote is the offline pair
    with no uv call, even where its environment is placed, and nothing is installed."""
    if placed:
        scene.place(scene.judging_quality())
    done = scene.run("check", "files", GIT_CONFIG_KEY_0=f"url.{scene.root / 'absent'}.insteadOf")
    assert (done.returncode, done.stdout, done.stderr.splitlines(), scene.uv_calls(), scene.staged()) == (
        2, "", offline_pair(scene.release), [], staged,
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


def test_an_editable_installation_judges_at_the_pin_only_while_clean(scene):
    """PIN-1, PIN-4, PIN-5, PIN-13, PIN-17: an editable installation judges at the pin while its work tree is clean and
    re-executes once a tracked file changed."""
    tool = scene.root / "tool"
    git(scene.tags, "worktree", "add", "-q", "--detach", str(tool), RELEASE)
    clean = scene.run("check", "files", running=f"{scene.version}:dir:{tool}")
    clean_calls = scene.uv_calls()
    with (tool / "src" / "quality" / "__init__.py").open("a") as source:
        source.write("CHANGED = True\n")
    changed = scene.run("check", "files", running=f"{scene.version}:dir:{tool}")
    assert (clean.returncode, clean.stdout.splitlines()[0], clean_calls, changed.returncode, scene.child()["guard"]) == (
        0, release_row(PINNED_IN), [], 0, pin.Fetch.FETCHED,
    )


@pytest.mark.parametrize("recorded", [pytest.param(False, id="no record"), pytest.param(True, id="a record, its environment gone")])
def test_uv_missing_is_the_pair(scene, recorded):
    """PIN-30: a uv that is not installed is the pair that asks to install it."""
    if recorded:
        pin.keep_record(scene.records, scene.commit, RELEASE)
    done = scene.run("check", "files", PATH=path_without_uv(scene))
    assert (done.returncode, done.stderr.splitlines()) == (
        2, [f"error: cannot fetch quality {RELEASE}, which the gate pins · uv is not installed", "next: install uv, then run quality check again"],
    )


def test_a_vanished_environment_is_the_pair(scene):
    """PIN-32: a prepared quality that cannot start is the pair that names the cause and asks to run again."""
    scene.serve_quality("#!/vanished/python\n")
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
    """PIN-63: where github.com answered but uv exited or left no `quality` executable, the run is the pair that names
    the cause, with no row."""
    scene.answer(online=uv_answer)
    done = scene.run("check", "files")
    assert (done.returncode, done.stdout, done.stderr.splitlines()[0]) == (
        2, "", f"error: cannot prepare quality {RELEASE}, which the gate pins · {cause}",
    )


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
    scene.serve_quality(scene.judging_quality("--block-ruff", str(scene.root / "ready")))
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
        scene.serve_quality(scene.judging_quality("--block-ruff", str(scene.root / "ready")))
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
    scene.recording_checkout_child()
    prepared = {"print": str(scene.scripts())}
    scene.answer(offline=prepared if cached else {"exit": 1}, online=prepared)
    done = scene.run("check", "files", cwd=checkout)
    calls = [call["argv"][: len(wanted) + 4] for call, wanted in zip(scene.uv_calls(), flags, strict=True)]
    assert (done.returncode, calls, scene.queried_tags(), scene.child()["guard"]) == (
        0, [["run", *wanted, "--locked", "--project", str(checkout)] for wanted in flags], False, guard,
    )


@pytest.mark.parametrize(
    ("uv_unavailable", "cause"),
    [
        pytest.param(True, "uv is not installed", id="uv missing"),
        pytest.param(False, pin.Failure.NO_EXECUTABLE.value, id="uv left no quality executable"),
    ],
)
def test_a_checkout_uv_cannot_prepare_is_the_pair(scene, uv_unavailable, cause):
    """PIN-35: where uv is missing or left no `quality` executable in quality's checkout, the run is the pair that names
    the cause and asks to run the command through `uv run`."""
    checkout = new_repo(scene.root / "quality", own_gate_ci())
    git(checkout, "remote", "add", "origin", QUALITY_URL)
    prepared = {"print": str(scene.scripts())}
    scene.answer(offline=prepared, online=prepared)
    extra = {"PATH": path_without_uv(scene)} if uv_unavailable else {}
    done = scene.run("check", "files", cwd=checkout, **extra)
    assert (done.returncode, done.stdout, done.stderr.splitlines()) == (
        2, "", [f"error: cannot prepare this checkout · {cause}", "next: uv run quality check"],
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
        show("v0.34.1 · 4s")
    assert stream.getvalue() == (
        "  ⠋ release       fetching\r" "\r\x1b[K  ⠋ release       fetching       v0.34.1 · 4s\r" "\r\x1b[K"
    )


def test_a_stream_without_a_window_shows_no_fact():
    """COLOUR-7: a stream with no window shows no fact."""
    stream = io.StringIO()
    with output.live_line(output.Channel(stream, False, None))("release", "fetching") as show:
        show("v0.34.1 · 4s")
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
        pin.reexecute(pinned, "quality check", ["check"], {"XDG_CACHE_HOME": str(tmp_path)}, live, time.monotonic)
    assert shown == [f"{RELEASE} · {seconds}s" for seconds in (0, 1, 2, 3)]
