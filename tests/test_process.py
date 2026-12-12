"""process.run and process.git: bytes on request, one failure path, and no child outliving its command."""

import os
import signal
import subprocess
import sys
import time
from contextlib import suppress

import pytest

from quality import process
from quality.process import ProcessError
from tests.support.processes import process_is_gone


@pytest.mark.integration
def test_git_keeps_bytes_when_asked_and_reads_as_text_otherwise():
    assert process.git(["--version"], "no git", encoding=None).startswith(b"git version")
    assert process.git(["--version"], "no git").startswith("git version")


@pytest.mark.integration
@pytest.mark.parametrize("encoding", ["utf-8", None])
def test_a_failing_git_is_a_process_error_of_the_failure_and_its_own_words(tmp_path, encoding):
    with pytest.raises(ProcessError, match=r"^cannot read: .*not a git repository"):
        process.git(["-C", str(tmp_path), "rev-parse", "HEAD"], "cannot read", {"PATH": os.environ["PATH"]}, encoding=encoding)


@pytest.mark.integration
def test_a_bounded_command_that_runs_out_of_time_takes_its_children_with_it(tmp_path):
    child = tmp_path / "child-pid"
    with pytest.raises(ProcessError, match="sh did not finish within 0.5 seconds"):
        process.run_bounded_in_own_group(["sh", "-c", f'sleep 300 & echo $! > "{child}"; wait'], 0.5)
    assert process_is_gone(int(child.read_text()))


@pytest.mark.integration
def test_a_bounded_command_returns_at_its_bound_though_a_descendant_left_the_group(tmp_path):
    escaped = tmp_path / "escaped-pid"
    started = time.monotonic()
    try:
        with pytest.raises(ProcessError, match="did not finish within 1 seconds"):
            process.run_bounded_in_own_group(["sh", "-c", f'setsid sleep 6 & echo $! > "{escaped}"; sleep 30'], 1)
        assert time.monotonic() - started < 4
    finally:
        if escaped.exists():
            escaped_pid = int(escaped.read_text())
            with suppress(ProcessLookupError):
                os.kill(escaped_pid, signal.SIGKILL)
            assert process_is_gone(escaped_pid)


@pytest.mark.integration
def test_a_bounded_command_that_runs_out_of_time_while_the_seconds_are_reported_ends_at_its_bound():
    seconds = []
    with process.scratch_directory(), pytest.raises(ProcessError, match="sleep did not finish within 1.5 seconds"):
        process.run_bounded_in_own_group(["sleep", "30"], 1.5, every_second=seconds.append)
    assert seconds == [1]


@pytest.mark.integration
def test_a_bound_that_cuts_a_utf8_character_reports_the_timeout():
    with pytest.raises(ProcessError, match="did not finish within 0.5 seconds"):
        process.run_bounded_in_own_group(["sh", "-c", r"printf '\303'; sleep 30"], 0.5)


@pytest.mark.integration
def test_a_bounded_command_keeps_bytes_when_asked():
    done = process.run_bounded_in_own_group(["printf", "caf\\351"], 5, encoding=None)
    assert done.stdout == b"caf\xe9"


SIGTERM_OUTSIDE_SCRATCH = """
import sys
from quality import process
process.run(["sh", "-c", f'sleep 300 & echo $! > "{sys.argv[1]}"; wait'])
"""


@pytest.mark.integration
def test_a_sigterm_to_the_process_group_leaves_no_scanner_running(tmp_path):
    """A caller outside a scratch directory has no SIGTERM handler: its scanner stays in the group the signal reaches."""
    child = tmp_path / "child-pid"
    caller = subprocess.Popen([sys.executable, "-c", SIGTERM_OUTSIDE_SCRATCH, str(child)], start_new_session=True)
    try:
        deadline = time.monotonic() + 30
        while not (child.exists() and child.read_text().strip()):
            assert time.monotonic() < deadline, "the scanner never started"
            time.sleep(0.05)
        os.killpg(caller.pid, signal.SIGTERM)
        caller.wait(timeout=30)
    finally:
        with suppress(ProcessLookupError):
            os.killpg(caller.pid, signal.SIGKILL)
    assert process_is_gone(int(child.read_text()))


def test_the_git_environment_cuts_off_every_attributes_source(tmp_path, monkeypatch):
    """SECRET-15: the git environment excludes the system file, forces an empty attributes file, drops other GIT_*."""
    monkeypatch.setenv("GIT_DIR", "/elsewhere")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "5")
    environment = process.attribute_free_git_environment(tmp_path / "home")
    assert {name: value for name, value in environment.items() if name.startswith("GIT_")} == {
        "GIT_ATTR_NOSYSTEM": "1",
        "GIT_ATTR_SOURCE": process.EMPTY_TREE,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "core.attributesFile",
        "GIT_CONFIG_VALUE_0": os.devnull,
    }


@pytest.mark.parametrize(
    ("access", "keeps_token"),
    [
        pytest.param(process.Anonymous(), False, id="anonymous git never holds the job token"),
        pytest.param(process.ThroughHelper("!helper", {"LOGIN": "/login"}), True, id="git through a helper keeps the token gh may log in with"),
        pytest.param(process.AsOperator({process.JOB_TOKEN_VARIABLE: "operator", "GIT_TERMINAL_PROMPT": "1"}), True, id="the operator's git keeps its own"),
    ],
)
def test_no_network_git_ever_prompts_and_only_anonymous_git_drops_the_job_token(tmp_path, monkeypatch, access, keeps_token):
    """FLEET-50, MERGE-97: the job's token is for GitHub's API alone, so only anonymous git is without it, and none of the
    three accesses can ask for a password."""
    monkeypatch.setenv(process.JOB_TOKEN_VARIABLE, "job")
    network = process.network_git(access, tmp_path)
    assert (process.JOB_TOKEN_VARIABLE in network.environment, network.environment["GIT_TERMINAL_PROMPT"]) == (keeps_token, "0")


@pytest.mark.integration
@pytest.mark.parametrize(
    ("access", "helpers"),
    [
        pytest.param(process.Anonymous(), [""], id="anonymous git has no helper"),
        pytest.param(process.ThroughHelper("!helper", {}), ["", "!helper"], id="git through a helper has only that one"),
    ],
)
def test_a_network_git_asks_only_the_helper_its_access_names(tmp_path, monkeypatch, access, helpers):
    """FLEET-76, MERGE-92, MERGE-96: configured helpers are reset, and a helper the access names is the only one left."""
    home = tmp_path / "configured"
    home.mkdir()
    (home / ".gitconfig").write_text("[credential]\n\thelper = configured\n")
    monkeypatch.setenv("HOME", str(home))
    network = process.network_git(access, tmp_path / "scratch")
    listed = process.run(network.command("config", "--get-all", "credential.helper"), env=network.environment)
    assert listed.stdout.splitlines() == helpers


def test_git_through_a_helper_runs_with_the_variables_its_access_sets(tmp_path):
    """MERGE-95: the access's settings reach git's environment, an empty home beside them."""
    network = process.network_git(process.ThroughHelper("!helper", {"LOGIN": "/login"}), tmp_path / "scratch")
    assert (network.environment["LOGIN"], network.environment["HOME"]) == ("/login", str(tmp_path / "scratch" / "home"))


@pytest.mark.parametrize(
    ("version_output", "expected"),
    [
        ("git version 2.39.3 (Apple Git-146)", "2.39.3"),
        ("git version 2.41.0.windows.1", "2.41.0"),
        ("git version 2.40", "2.40"),
        ("git version 2.9.5", "2.9.5"),
        ("git version 2.53.0", "2.53.0"),
        ("git version 2.0000041", "2.0000041"),
        ("git version 12345.6", "12345.6"),
        ("git version 2.41.0-rc0", "2.41.0"),
        ("git version v2.41.0", "2.41.0"),
        ("git version 2.43.0-rc1", "2.43.0"),
        ("git version 2.41.0.dirty", "2.41.0"),
        ("git version 2.41.x", "2.41"),
        ("git version unknown", None),
        ("", None),
        ("9" * 50_000, None),
    ],
)
def test_the_git_version_is_the_first_dotted_number_in_the_output(version_output, expected):
    """The version is found in any word of the output and on any digit length; output with no dotted number has none."""
    assert process.parse_git_version(version_output) == expected


@pytest.mark.integration
def test_output_that_is_not_utf8_is_named_without_the_decoders_words():
    with pytest.raises(ProcessError) as raised:
        process.run(["sh", "-c", "printf '\\377'"])
    assert str(raised.value) == "sh printed output that is not UTF-8"


@pytest.mark.integration
def test_replace_process_becomes_the_command():
    program = (
        "import os, sys; from pathlib import Path; from quality import process; print(os.getpid(), flush=True); "
        "process.replace_process(Path('/bin/sh'), ['-c', 'echo $$ \"$FOO\"'], {'FOO': 'bar'})"
    )
    done = subprocess.run([sys.executable, "-c", program], capture_output=True, text=True, check=True)
    before, after = done.stdout.splitlines()
    assert after == f"{before} bar"


@pytest.mark.integration
def test_a_command_that_cannot_start_is_a_process_error(tmp_path):
    with pytest.raises(ProcessError):
        process.replace_process(tmp_path / "missing", [], {})


@pytest.mark.integration
def test_the_bounded_run_reports_each_second(tmp_path):
    fifo = tmp_path / "go"
    os.mkfifo(fifo)
    seconds = []

    def release(passed: int) -> None:
        seconds.append(passed)
        if passed == 1:
            fifo.write_text("go\n")

    with process.scratch_directory():
        done = process.run_bounded_in_own_group(["cat", str(fifo)], 30, every_second=release)
    assert (done.returncode, done.stdout, seconds) == (0, "go\n", [1])


NESTED_SCRATCHES_UNWOUND_TWICE = """
import os, shutil, signal
from quality import process

real_rmtree = shutil.rmtree
outer = []

def rmtree_hit_by_a_hangup(path, *args, **kwargs):
    if outer and os.fspath(path) == outer[0]:
        os.kill(os.getpid(), signal.SIGHUP)
    return real_rmtree(path, *args, **kwargs)

shutil.rmtree = rmtree_hit_by_a_hangup
handlers_before = [signal.getsignal(caught) for caught in process.UNWOUND_SIGNALS]
try:
    with process.scratch_directory():
        os.kill(os.getpid(), signal.SIGTERM)
except SystemExit:
    print([signal.getsignal(caught) for caught in process.UNWOUND_SIGNALS] == handlers_before)
try:
    with process.scratch_directory() as outermost:
        outer.append(str(outermost))
        (outermost / "report.json").write_text("unredacted")
        with process.scratch_directory():
            os.kill(os.getpid(), signal.SIGTERM)
except SystemExit:
    print([signal.getsignal(caught) for caught in process.UNWOUND_SIGNALS] == handlers_before)
    raise
"""


@pytest.mark.integration
def test_nested_scratch_directories_survive_a_second_unwound_signal_and_give_the_handlers_back(tmp_path):
    """SECRET-30: a nested scratch directory that unwound leaves the enclosing one's removal safe from a second unwound
    signal, and every outermost one gives the original handlers back, one that unwound included."""
    parent = tmp_path / "scratch-parent"
    parent.mkdir()
    ended = subprocess.run(
        [sys.executable, "-I", "-c", NESTED_SCRATCHES_UNWOUND_TWICE],
        env={**os.environ, "TMPDIR": str(parent)}, capture_output=True, text=True, check=False,
    )
    assert (ended.returncode, ended.stdout.split(), list(parent.iterdir())) == (128 + signal.SIGTERM, ["True", "True"], [])


UNWOUND_UNDER_A_PARENT = """
import os, signal, sys
from pathlib import Path
from quality import process

with process.scratch_directory(parent=Path(sys.argv[1])) as scratch:
    (scratch / "environment").write_text("half made")
    os.kill(os.getpid(), signal.SIGTERM)
"""


@pytest.mark.parametrize("ending", [pytest.param(None, id="done"), pytest.param(RuntimeError("stop"), id="an error")])
def test_a_scratch_directory_under_a_given_parent_is_made_there_and_goes_on_every_exit(tmp_path, ending):
    """The directory is made inside the parent, so a rename out of it stays on the parent's filesystem, and
    it is gone once the context leaves, by return or by an error."""
    with suppress(RuntimeError), process.scratch_directory(parent=tmp_path) as scratch:
        assert list(tmp_path.iterdir()) == [scratch]
        if ending:
            raise ending
    assert list(tmp_path.iterdir()) == []


@pytest.mark.integration
def test_a_scratch_directory_under_a_given_parent_goes_on_an_unwound_signal(tmp_path):
    """SECRET-30: a SIGTERM that unwinds the context removes the directory under the parent with what it holds."""
    ended = subprocess.run(
        [sys.executable, "-I", "-c", UNWOUND_UNDER_A_PARENT, str(tmp_path)], capture_output=True, text=True, check=False
    )
    assert (ended.returncode, list(tmp_path.iterdir())) == (128 + signal.SIGTERM, [])


HELD_BY_THE_PARENT = """
from quality import process

with process.held_signals() as hold:
    done = process.run_bounded_in_own_group(["sh", "-c", {command!r}], 10)
    print(done.stdout.strip(), hold.first_signal.name)
"""


@pytest.mark.integration
@pytest.mark.parametrize(
    ("command", "held"),
    [("kill -s TERM $PPID; echo finished", "SIGTERM"), ("kill -s INT -- -$PPID; echo finished", "SIGINT")],
    ids=["a SIGTERM to the parent", "a SIGINT to the parent's group"],
)
def test_a_signal_to_the_door_is_held_while_a_bounded_command_runs_and_its_output_comes_back(command, held):
    """MERGE-144: inside the hold a SIGTERM, or a SIGINT sent to the door's process group, ends neither the door nor the
    command it waits for, and the hold names the signal. The parent leads a session of its own, so the group signal
    reaches only it."""
    ended = subprocess.run(
        [sys.executable, "-I", "-c", HELD_BY_THE_PARENT.format(command=command)],
        capture_output=True, text=True, check=False, start_new_session=True,
    )
    assert (ended.returncode, ended.stdout) == (0, f"finished {held}\n")


def test_a_cache_file_replaces_the_old_one_whole_in_new_0700_directories(tmp_path):
    path = tmp_path / "below" / "deeper" / "entry.json"
    process.keep_cache_file(path, b"first")
    process.keep_cache_file(path, b"second")
    assert (path.read_bytes(), list(path.parent.iterdir()), path.parent.stat().st_mode & 0o777) == (b"second", [path], 0o700)


def test_a_cache_file_that_the_filesystem_refuses_leaves_nothing_and_raises_nothing(tmp_path, monkeypatch):
    def refused(source, destination):
        raise OSError("refused")

    monkeypatch.setattr(os, "replace", refused)
    process.keep_cache_file(tmp_path / "entry.json", b"content")
    assert list(tmp_path.iterdir()) == []
