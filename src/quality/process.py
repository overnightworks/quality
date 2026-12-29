import os
import re
import signal
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from types import FrameType, MappingProxyType
from typing import NoReturn, Protocol, overload

from quality import DISTRIBUTION

VERSION_TIMEOUT_SECONDS = 30
STDERR_TAIL_LINES = 5
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
CACHE_TEMPORARY_INFIX = ".tmp-"
EXIT_INTERRUPTED = 128 + signal.SIGINT
# A hook runner or `timeout` sends SIGTERM; a closed terminal or a dropped SSH connection sends SIGHUP; SIGQUIT is Ctrl-backslash.
UNWOUND_SIGNALS = (signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT)
# The token GitHub's API gets from the job; git that reaches the network anonymously never holds it.
JOB_TOKEN_VARIABLE = "GITHUB_TOKEN"
NEVER_PROMPT = MappingProxyType({"GIT_TERMINAL_PROMPT": "0"})


class ProcessError(Exception):
    """A process or git call that cannot be trusted: it did not run, did not finish or failed."""


def exit_as_interrupted(send_signal: Callable[[int, int], None]) -> NoReturn:
    """Ends the process the way an unhandled Ctrl-C does: it dies by SIGINT, so a shell reads 130 and a calling loop stops.

    Only after the cleanup has unwound; the self-kill skips finalization. Returns to the fallback exit only when SIGINT is blocked.
    """
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    send_signal(os.getpid(), signal.SIGINT)
    raise SystemExit(EXIT_INTERRUPTED)


class ScratchUnwinder:
    """The handler a scratch directory installs for the `UNWOUND_SIGNALS`: the first signal raises SystemExit, and any
    later one is harmless, for this scratch directory and the ones around it."""

    def __init__(self, enclosing: ScratchUnwinder | None) -> None:
        self.enclosing = enclosing
        self.unwinding = False

    def __call__(self, signal_number: int, _frame: FrameType | None) -> None:
        if self.unwinding:
            return
        unwinder: ScratchUnwinder | None = self
        while unwinder is not None:
            unwinder.unwinding = True
            unwinder = unwinder.enclosing
        raise SystemExit(128 + signal_number)


@contextmanager
def _handlers_installed(handler: Callable[[int, FrameType | None], object], caught: Sequence[signal.Signals]) -> Iterator[None]:
    """`handler` for each of `caught` that is not ignored at start; every exit restores what it replaced."""
    previous: dict[int, Callable[[int, FrameType | None], object] | int | signal.Handlers | None] = {}
    try:
        for number in caught:
            if signal.getsignal(number) != signal.SIG_IGN:
                previous[number] = signal.signal(number, handler)
        yield
    finally:
        for number, replaced in previous.items():
            signal.signal(number, replaced)


@contextmanager
def scratch_directory(parent: Path | None = None) -> Iterator[Path]:
    """A 0700 directory, in the system's temporary directory or in `parent`, removed on every exit path, the
    `UNWOUND_SIGNALS` included.

    Each of those signals raises, so subprocess.run kills its child and the directory goes with the unredacted report in
    it. A signal ignored at start stays ignored. SIGKILL and the out-of-memory kill cannot be caught and leave the
    directory.

    The first of them to arrive makes the others harmless, so a second one pending (systemd sends SIGHUP right after
    SIGTERM) cannot abort a removal; that holds for the scratch directories around this one too, whose handlers stay
    installed until each of them leaves. Every exit restores the handlers the context replaced.
    """
    enclosing = next(
        (handler for caught in UNWOUND_SIGNALS if isinstance(handler := signal.getsignal(caught), ScratchUnwinder)), None
    )
    with _handlers_installed(ScratchUnwinder(enclosing), UNWOUND_SIGNALS), tempfile.TemporaryDirectory(dir=parent) as scratch:
        yield Path(scratch)


class SignalHold:
    """The handler `held_signals` installs: it records a signal and acts on none."""

    def __init__(self) -> None:
        self.first_signal: signal.Signals | None = None
        self._interrupt_unasked = False

    def __call__(self, signal_number: int, _frame: FrameType | None) -> None:
        caught = signal.Signals(signal_number)
        if self.first_signal is None:
            self.first_signal = caught
        if caught is signal.SIGINT:
            self._interrupt_unasked = True

    def interrupted_since_asked(self) -> bool:
        """Whether a SIGINT arrived since this was last asked."""
        asked, self._interrupt_unasked = self._interrupt_unasked, False
        return asked


@contextmanager
def held_signals() -> Iterator[SignalHold]:
    """SIGINT and the `UNWOUND_SIGNALS` are recorded and acted on by nothing while the context is open; the first one is
    the hold's `first_signal`.

    The handler returns, so Python retries the wait a signal interrupted (PEP 475) and a running call ends with its own
    answer or its deadline. A signal ignored at start stays ignored, and every exit restores the handlers the context
    replaced. Nothing inside it opens a `scratch_directory`, whose handlers would replace the hold's.
    """
    hold = SignalHold()
    with _handlers_installed(hold, (signal.SIGINT, *UNWOUND_SIGNALS)):
        yield hold


def user_cache_directory(environment: Mapping[str, str]) -> Path | None:
    """Where quality keeps what outlives a run for its user: `$XDG_CACHE_HOME` where it is an absolute path, else
    `~/.cache`, below `overnightworks-quality`; None where neither is, which keeps nothing."""
    for variable, below in (("XDG_CACHE_HOME", ()), ("HOME", (".cache",))):
        base = Path(environment.get(variable, ""))
        if base.is_absolute():
            return base.joinpath(*below, DISTRIBUTION)
    return None


def keep_cache_file(path: Path, content: bytes) -> None:
    """Replaces the cache file at `path` by `content` whole, through a temporary file beside it (named by `path` and
    `CACHE_TEMPORARY_INFIX`), creating missing directories with mode 0700; a filesystem that refuses keeps no file,
    because a cache is a speed-up and no answer depends on it."""
    temporary = None
    try:
        for level in reversed([directory for directory in (path.parent, *path.parent.parents) if not directory.exists()]):
            level.mkdir(mode=0o700)
        descriptor, temporary = tempfile.mkstemp(prefix=f"{path.name}{CACHE_TEMPORARY_INFIX}", dir=path.parent)
        with os.fdopen(descriptor, "wb") as file:
            file.write(content)
        os.replace(temporary, path)
        temporary = None
    except OSError:
        pass
    finally:
        if temporary is not None:
            with suppress(OSError):
                os.unlink(temporary)


def attribute_free_git_environment(empty_home: Path) -> dict[str, str]:
    """The environment git runs in so that no .gitattributes line can turn a diff into "Binary files differ".

    This cuts off the repository and tree attributes, the system file, the user's global file
    (`$XDG_CONFIG_HOME/git/attributes`) and any `core.attributesFile`, the repository's own config included, since
    the forced command-line value wins. It does not cut off `$GIT_DIR/info/attributes`: git reads it from disk whatever
    the environment says. The secret scan stays clear of it by scanning a fresh template-less mirror, which copies
    none; a caller that runs git in the real repository must deal with it itself.
    """
    empty_home.mkdir(parents=True)
    inherited = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    return inherited | {
        "GIT_ATTR_SOURCE": EMPTY_TREE,
        "GIT_ATTR_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "core.attributesFile",
        "GIT_CONFIG_VALUE_0": os.devnull,
        "HOME": str(empty_home),
        "XDG_CONFIG_HOME": str(empty_home),
    }


@dataclass(frozen=True)
class Anonymous:
    """git with no configuration it could authenticate from, and none of the job's token."""


@dataclass(frozen=True)
class ThroughHelper:
    """git whose only source of credentials is `helper`, with `settings` as the variables the helper needs set."""

    helper: str
    settings: Mapping[str, str]


@dataclass(frozen=True)
class AsOperator:
    """git in `environment`, the operator's own configuration included."""

    environment: Mapping[str, str]


type GitAccess = Anonymous | ThroughHelper | AsOperator


@dataclass(frozen=True)
class NetworkGit:
    """The environment git that reaches the network runs in, and the configuration its commands start with."""

    environment: dict[str, str]
    configuration: tuple[str, ...]

    def command(self, *arguments: str) -> list[str]:
        return ["git", *self.configuration, *arguments]


def network_git(access: GitAccess, scratch: Path) -> NetworkGit:
    """The one place a git that reaches the network gets its credentials decided, and none of the three accesses ever
    prompts on the terminal. The isolated accesses run with an empty home below `scratch`, so no `.netrc` or other file git
    reads there exists, and git's fallback to `SSH_ASKPASS` for an http password is cut off."""
    match access:
        case AsOperator(environment):
            return NetworkGit({**environment, **NEVER_PROMPT}, ())
        case Anonymous():
            helpers: tuple[str, ...] = ()
            withheld, settings = {"SSH_ASKPASS", JOB_TOKEN_VARIABLE}, {}
        case _:
            helpers = ("-c", f"credential.helper={access.helper}")
            withheld, settings = {"SSH_ASKPASS"}, access.settings
    isolated = {name: value for name, value in attribute_free_git_environment(scratch / "home").items() if name not in withheld}
    return NetworkGit({**isolated, **settings, **NEVER_PROMPT}, ("-c", "credential.helper=", *helpers, "-c", "core.askPass="))


def parse_git_version(version_output: str) -> str | None:
    """The first `major.minor[.patch]` number in `git --version` output, wherever it sits in a word.

    Digit runs and the text between them are tokenised once, so a long run of digits cannot backtrack.
    """
    tokens = re.findall(r"\d+|\D+", version_output)
    for start in range(len(tokens) - 2):
        major, dot, minor = tokens[start : start + 3]
        if major.isdigit() and dot == "." and minor.isdigit():
            patch = tokens[start + 3 : start + 5]
            if len(patch) == 2 and patch[0] == "." and patch[1].isdigit():
                return f"{major}.{minor}.{patch[1]}"
            return f"{major}.{minor}"
    return None


def unborn_aware_head_commit(repository: Path, git_environment: dict[str, str]) -> str | None:
    """The commit HEAD names; None when the repository has no commit yet."""
    # --ignore-missing: a HEAD without a commit lists nothing and exits 0, where rev-parse would fail.
    listed = git(["-C", str(repository.resolve()), "rev-list", "--no-walk", "--ignore-missing", "HEAD", "--"],
                 f"cannot resolve HEAD of {repository}", git_environment)
    return listed.strip() or None


@overload
def git(
    arguments: list[str], failure: str, env: dict[str, str] | None = ..., encoding: str = ...,
) -> str: ...
@overload
def git(
    arguments: list[str], failure: str, env: dict[str, str] | None = ..., *, encoding: None,
) -> bytes: ...
def git(
    arguments: list[str], failure: str, env: dict[str, str] | None = None, encoding: str | None = "utf-8",
) -> str | bytes:
    """git's output, bytes for `encoding=None`; a git that fails is a ProcessError of `failure` and git's own words."""
    done = run(["git", *arguments], env=env, encoding=encoding)
    if done.returncode != 0:
        stderr = done.stderr if isinstance(done.stderr, str) else done.stderr.decode("utf-8", "replace")
        raise ProcessError(f"{failure}{stderr_tail(stderr)}")
    return done.stdout


REGULAR_FILE_MODES = frozenset({"100644", "100755"})


def regular_files(modes: Mapping[str, str], suffixes: str | tuple[str, ...]) -> list[str]:
    """The tracked paths of `modes`, the index, that end in one of `suffixes` and are regular files: no link and no gitlink."""
    return [path for path, mode in modes.items() if mode in REGULAR_FILE_MODES and path.endswith(suffixes)]


def read_blob(
    repository: Path, revision: str, path: str, unlisted: str, unreadable: str, env: dict[str, str] | None = None
) -> str | None:
    """The UTF-8 text of `path` at `revision`, None when the tree there lacks it.

    Each caller words its own failures: `unlisted` when the tree cannot be listed, `unreadable` when the file cannot.
    """
    in_repository = ["-C", str(repository.resolve())]
    listed = run(["git", *in_repository, "ls-tree", "--end-of-options", revision, "--", path], env=env)
    if listed.returncode != 0:
        raise ProcessError(f"{unlisted}: git exited {listed.returncode}")
    if not listed.stdout.strip():
        return None
    if listed.stdout.split()[0] not in REGULAR_FILE_MODES:
        raise ProcessError(f"{unreadable}: not a regular file")
    shown = run(["git", *in_repository, "show", "--end-of-options", f"{revision}:{path}"], env=env, encoding=None)
    if shown.returncode != 0:
        raise ProcessError(f"{unreadable}: git exited {shown.returncode}")
    try:
        return shown.stdout.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ProcessError(f"{unreadable}: {error}") from error


@contextmanager
def _failures_as_process_errors(command: list[str]) -> Iterator[None]:
    try:
        yield
    except UnicodeDecodeError as error:
        raise ProcessError(f"{command[0]} printed output that is not UTF-8") from error
    except (OSError, ValueError) as error:  # ValueError: an argument the OS refuses, such as an embedded null byte
        raise ProcessError(f"cannot run {command[0]}: {error}") from error


@overload
def run(
    command: list[str], cwd: Path | None = ..., env: dict[str, str] | None = ..., timeout: float | None = ...,
    encoding: str = ..., *, input_text: str | None = ...,
) -> subprocess.CompletedProcess[str]: ...
@overload
def run(
    command: list[str], cwd: Path | None = ..., env: dict[str, str] | None = ..., timeout: float | None = ..., *,
    encoding: None, input_text: str | bytes | None = ...,
) -> subprocess.CompletedProcess[bytes]: ...
def run(
    command: list[str], cwd: Path | None = None, env: dict[str, str] | None = None, timeout: float | None = None,
    encoding: str | None = "utf-8", *, input_text: str | bytes | None = None,
) -> subprocess.CompletedProcess[str] | subprocess.CompletedProcess[bytes]:
    """`command`'s exit and output, decoded as UTF-8 whatever the locale; `encoding=None` keeps the bytes; `input_text`
    is written to its stdin, bytes where `encoding=None`."""
    with _failures_as_process_errors(command):
        try:
            return subprocess.run(
                command, capture_output=True, encoding=encoding, check=False, cwd=cwd, env=env, timeout=timeout,
                input=input_text,
            )
        except subprocess.TimeoutExpired:
            raise ProcessError(f"{command[0]} did not finish within {timeout} seconds") from None


class Run(Protocol):
    """The call that starts a process: `run`, or the run's deadline wrapped around it."""

    def __call__(
        self, command: list[str], cwd: Path | None = None, env: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> subprocess.CompletedProcess: ...


def run_bounded_in_own_group(
    command: list[str], timeout: float, env: Mapping[str, str] | None = None, encoding: str | None = "utf-8", *,
    cwd: Path | None = None, every_second: Callable[[int], None] | None = None, input_text: str | None = None,
) -> subprocess.CompletedProcess:
    """`run` for a command that must not outlive its bound or an interruption: it leads its own process group, which
    is killed when the bound passes or an exception (the signals of `scratch_directory`) unwinds the caller. Where a
    signal ends quality without unwinding, the group finishes alone.
    `every_second` hears the whole seconds passed, once a second while the command runs. `input_text` is written to its
    stdin, which is the caller's own where there is none.
    """
    with _failures_as_process_errors(command), subprocess.Popen(
        command, stdin=None if input_text is None else subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        encoding=encoding, env=env, cwd=cwd, start_new_session=True,
    ) as process:
        try:
            stdout, stderr = _communicate(process, timeout, every_second, input_text)
        except subprocess.TimeoutExpired:
            _kill_group(process)
            process.wait()  # not communicate(): a descendant that left the group would hold the pipes open
            raise ProcessError(f"{command[0]} did not finish within {timeout} seconds") from None
        except BaseException:
            _kill_group(process)
            raise
        return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)


def _communicate(process: subprocess.Popen, timeout: float, every_second: Callable[[int], None] | None, input_text: str | None) -> tuple:
    """`communicate` in steps of at most a second where `every_second` listens; a retried `communicate` loses no output
    and takes no input again."""
    if every_second is None:
        return process.communicate(input_text, timeout=timeout)
    started = time.monotonic()
    while True:
        left = timeout - (time.monotonic() - started)
        try:
            return process.communicate(input_text, timeout=max(0.0, min(1.0, left)))
        except subprocess.TimeoutExpired:
            if left <= 1.0:
                raise
            input_text = None
            every_second(round(time.monotonic() - started))


def replace_process(executable: Path, arguments: Sequence[str], environment: Mapping[str, str]) -> NoReturn:
    """The process becomes `executable`: the same pid, process group, working directory, standard streams and terminal;
    its exit and its death by a signal are the exit. Python opens every other descriptor close-on-exec (PEP 446), so
    only the standard streams pass, each as it is. Nothing is flushed here: the caller's streams are the caller's."""
    try:
        os.execve(executable, [str(executable), *arguments], dict(environment))
    except OSError as error:
        raise ProcessError(error.strerror or str(error)) from error


def _kill_group(process: subprocess.Popen) -> None:
    with suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)


def stderr_tail(stderr: str) -> str:
    tail = "\n".join(stderr.strip().splitlines()[-STDERR_TAIL_LINES:])
    return f": {tail}" if tail else ""
