"""Which quality judges here: the running one, where it is the commit the repository's gate pins or quality's own
checkout run from its code; else, once quality's remote showed the pinned commit is the comment's release, that release
prepared through uv, which this process then becomes, once."""

import os
import shlex
import subprocess
import sys
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from enum import Enum, StrEnum, auto
from importlib.metadata import distribution
from pathlib import Path
from typing import NoReturn

from quality import DISTRIBUTION, __version__, checkout, gate_calls, installation, output, process, scanners
from quality.deadline import Deadline
from quality.gate_calls import GatePin, GateState, NoGatePin, OwnGate, UnknownGatePin
from quality.installation import ArchiveOrigin, DirectoryOrigin, VcsOrigin
from quality.output import Glyph, Row
from quality.report import CannotJudge, Command, Instruction, Release, Step

FIRST_RELEASE_WITH_CHECK = "v0.10.0"
FIRST_RELEASE_WITH_WHEEL_SET = "v0.31.0"
ENVIRONMENTS = "environments"
# INSTALL-2's options (docs/gate.md): the wheels the requirements name and no others, each held to its hash, none built.
WHEEL_SET_INSTALL_OPTIONS = ("--no-deps", "--no-build", "--require-hashes")
RUN_AT_PIN_VARIABLE = "QUALITY_RUN_AT_PIN"
PREPARE_TIMEOUT_SECONDS = 600
SCRIPTS_QUESTION = ("python", "-I", "-c", 'import sysconfig; print(sysconfig.get_path("scripts"))')
# git's repository-local variables, which steer uv's git toward the judged repository when a commit hook exports them;
# the three configuration variables stay out because they carry the operator's own configuration.
REPOSITORY_VARIABLES = frozenset(
    {
        "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_OBJECT_DIRECTORY", "GIT_DIR", "GIT_WORK_TREE", "GIT_IMPLICIT_WORK_TREE", "GIT_GRAFT_FILE",
        "GIT_INDEX_FILE", "GIT_NO_REPLACE_OBJECTS", "GIT_REPLACE_REF_BASE", "GIT_PREFIX", "GIT_SHALLOW_FILE", "GIT_COMMON_DIR",
    }
)
COMMENT_STEP = Instruction("make the pin's comment name its commit's own tag, as docs/gate.md shows")


class Fetch(StrEnum):
    """How the re-executed run's release was prepared, the value of `RUN_AT_PIN_VARIABLE`."""

    CACHED = "cached"
    FETCHED = "fetched"


class ReleaseEvent(StrEnum):
    THIS_CHECKOUT = "this checkout"
    INSTALLED = "installed"


@dataclass(frozen=True)
class RunningQuality:
    """The version this process runs, the directory its package was imported from, and where its installer got it."""

    version: str
    package: Path
    origin: VcsOrigin | DirectoryOrigin | ArchiveOrigin | None


@dataclass(frozen=True)
class JudgingRelease:
    """What the release row says: the release (or this checkout) that judges, and why it may."""

    event: Release | ReleaseEvent
    fact: str

    def row(self) -> Row:
        return Row(Glyph.NOTE, "release", self.event, self.fact)


@dataclass(frozen=True)
class ReleaseAtPin:
    """The release the gate pins, to be prepared from its commit."""

    release: Release
    commit: str

    @property
    def has_wheel_set(self) -> bool:
        """Whether the release carries its wheel set, which a release from the first one that does always carries."""
        return checkout.release_order(self.release.tag) >= checkout.release_order(FIRST_RELEASE_WITH_WHEEL_SET)

    def preparation(self, *flags: str) -> list[str]:
        return ["uv", "tool", "run", *flags, "--from", _release_source(self.commit), *SCRIPTS_QUESTION]


@dataclass(frozen=True)
class ThisCheckout:
    """quality's own checkout at `top`, to be prepared from its code."""

    top: Path

    def preparation(self, *flags: str) -> list[str]:
        return ["uv", "run", *flags, "--locked", "--project", str(self.top), *SCRIPTS_QUESTION]


Reexecution = ReleaseAtPin | ThisCheckout


def this_installation() -> RunningQuality:
    return RunningQuality(__version__, installation.package_directory(), installation.origin(distribution(DISTRIBUTION)))


def _source_git(directory: Path, *arguments: str) -> str | None:
    """git's answer about the installation's source directory, every `GIT_` variable removed: a commit hook's
    `GIT_DIR` and `GIT_INDEX_FILE` name the judged repository, not this one. None where git does not answer."""
    environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    try:
        done = process.run(["git", "--no-optional-locks", "-C", str(directory), *arguments], env=environment)
    except process.ProcessError:
        return None
    return done.stdout if done.returncode == 0 else None


def _clean_head(directory: Path) -> str | None:
    """HEAD of `directory` while no tracked file is changed, staged or deleted and no untracked file stands beside."""
    status = _source_git(directory, "status", "--porcelain=v2", "--branch", "--untracked-files=all")
    if status is None:
        return None
    lines = status.splitlines()
    if any(not line.startswith("#") for line in lines):
        return None
    return next((line.removeprefix("# branch.oid ") for line in lines if line.startswith("# branch.oid ")), None)


def _tagged_commit(directory: Path, tag: str) -> str | None:
    """The commit the tag `tag` names in `directory`; the peeled name of an annotated tag wins."""
    names = _source_git(directory, "for-each-ref", "--format=%(objectname) %(*objectname)", f"refs/tags/{tag}")
    words = (names or "").split()
    return words[-1] if words else None


def _runs_from(running: RunningQuality, directory: Path) -> bool:
    return running.package.resolve() == (directory / "src" / "quality").resolve()


def _directory_commit(running: RunningQuality, directory: Path) -> str | None:
    """The commit a directory installation runs: its HEAD, only while its package runs from the directory's own
    `src/quality`, its work tree is clean and the version's release tag names that HEAD."""
    tag = f"v{running.version}"
    if not checkout.RELEASE_TAG.fullmatch(tag) or not _runs_from(running, directory):
        return None
    head = _clean_head(directory)
    return head if head is not None and _tagged_commit(directory, tag) == head else None


def running_commit(running: RunningQuality) -> str | None:
    """The commit the running code was built from, None where it cannot be known."""
    match running.origin:
        case VcsOrigin(commit):
            return checkout.commit_of(commit)
        case DirectoryOrigin(directory):
            return _directory_commit(running, directory)
        case _:
            return None


def _installed_release(running: RunningQuality) -> JudgingRelease:
    tag = f"v{running.version}"
    shown = tag if checkout.RELEASE_TAG.fullmatch(tag) else running.version
    return JudgingRelease(Release(shown), "installed · no gate pins a release here")


def _released_wheel_commit(pin: GatePin, running: RunningQuality, command: str, environment: Mapping[str, str]) -> str | None:
    """The pinned commit where `running` is quality's wheel of the pin's release, fetched from that release's own download
    address, once quality's remote showed the release at the commit, asked and remembered as for a git preparation; None
    for a wheel from any other address or of another release."""
    tag = f"v{running.version}"
    own_address = checkout.release_download_address(tag, checkout.quality_wheel_name(running.version))
    if running.origin != ArchiveOrigin(own_address) or tag != pin.release:
        return None
    reexecution, records = ReleaseAtPin(Release(pin.release), pin.commit), release_records(environment)
    if not is_recorded(records, pin.commit, pin.release):
        try:
            _check_release(reexecution, environment, records)
        except Failed as failed:
            raise preparation_refusal(failed, reexecution, command) from failed
    return pin.commit


def _at_the_pin(
    pin: GatePin, running: RunningQuality, command: str, fetch: Fetch | None, door: str, environment: Mapping[str, str]
) -> JudgingRelease | ReleaseAtPin:
    commit = _released_wheel_commit(pin, running, command, environment) or running_commit(running)
    if commit == pin.commit and pin.release == f"v{running.version}":
        fetched = "fetched now · " if fetch is Fetch.FETCHED else ""
        return JudgingRelease(Release(pin.release), f"{fetched}pinned in " + ", ".join(pin.workflows))
    if commit == pin.commit:
        fact = f"the gate pins {pin.commit[:7]} as {pin.release}, but that commit is quality {running.version}"
        raise CannotJudge(fact, (COMMENT_STEP,))
    if checkout.release_order(pin.release) < checkout.release_order(FIRST_RELEASE_WITH_CHECK):
        fact = f"the gate pins quality {pin.release}, which has no {door}"
        raise CannotJudge(fact, (Instruction(f"raise the gate pin to {FIRST_RELEASE_WITH_CHECK} or later"),))
    if fetch is None:
        return ReleaseAtPin(Release(pin.release), pin.commit)
    at = "an unknown commit" if commit is None else commit[:7]
    fact = f"the gate pins {pin.commit[:7]} as {pin.release}; uv prepared quality {running.version} at {at}"
    raise CannotJudge(fact, (Command(f"uv cache clean {DISTRIBUTION}"), Instruction(f"then run {command} again")))


def _run_at_pin(environment: Mapping[str, str], command: str) -> Fetch | None:
    """The guard a re-executed run carries; None in the run the operator started."""
    value = environment.get(RUN_AT_PIN_VARIABLE)
    if value is None:
        return None
    try:
        return Fetch(value)
    except ValueError:
        fact = f"{RUN_AT_PIN_VARIABLE} holds {value}, which quality never sets"
        raise CannotJudge(fact, (Instruction(f"unset {RUN_AT_PIN_VARIABLE}, then run {command} again"),)) from None


def judging_release(
    root: Path, command: str, staged: bool, environment: Mapping[str, str], *, running: RunningQuality
) -> JudgingRelease | Reexecution:
    """The release that judges `command` run at `root` by `running`, the one to re-execute into, or the refusal that
    names why none may; the commit hook's `staged` run judges with the installed release where no gate pins one. A run
    the guard in `environment` marks as re-executed never re-executes again."""
    fetch = _run_at_pin(environment, command)
    top = checkout.work_tree_top(root)
    pin = gate_calls.gate_pin(top)
    match pin:
        case NoGatePin() if staged:
            return _installed_release(running)
        case NoGatePin():
            fact = "no workflow here calls quality's gate.yml, so no release is pinned"
            raise CannotJudge(fact, (Instruction("add the gate as quality's docs/gate.md describes"),))
        case UnknownGatePin(reason):
            raise CannotJudge(reason.fact, reason.next_steps)
        case OwnGate() if _runs_from(running, top):
            return JudgingRelease(ReleaseEvent.THIS_CHECKOUT, f"{running.version} · quality judges itself")
        case OwnGate() if fetch is None:
            return ThisCheckout(top.absolute())
        case OwnGate():
            raise CannotJudge(f"this is quality {running.version}, not this checkout's code", (Command(f"uv run {command}"),))
    return _at_the_pin(pin, running, command, fetch, "quality check", environment)


def judging_of(
    state: GateState, repository: str, command: str, environment: Mapping[str, str], *, door: str, running: RunningQuality,
    reexecute: Callable[[ReleaseAtPin, str], NoReturn],
) -> JudgingRelease:
    """The release that judges `door` for `repository` from its gate's pin `state`, read elsewhere than a checkout, or
    the refusal that names why none may; a pinned release `running` is not, it becomes through `reexecute`. quality's own
    gate pins no release, so the installed quality judges it, never the code of the pull request."""
    fetch = _run_at_pin(environment, command)
    match state:
        case NoGatePin():
            fact = f"no workflow of {repository} at the pull request's merge commit calls quality's gate.yml, so no release is pinned"
            raise CannotJudge(fact, (Instruction("add the gate as quality's docs/gate.md describes"),))
        case UnknownGatePin(reason):
            raise CannotJudge(reason.fact, reason.next_steps)
        case OwnGate() if fetch is None:
            return JudgingRelease(ReleaseEvent.INSTALLED, f"{running.version} · quality's gate pins no release")
        case OwnGate():
            fact = f"the gate of {repository} pins no release, but this is quality {running.version} prepared by uv"
            raise CannotJudge(fact, (Instruction(f"run {command} again"),))
    release = _at_the_pin(state, running, command, fetch, door, environment)
    if isinstance(release, ReleaseAtPin):
        reexecute(release, command)
    return release


def gate_run_release(version: str) -> JudgingRelease:
    """The release a gate run judges at: the release the install action installed, or quality's own checkout."""
    tag = f"v{version}"
    if checkout.RELEASE_TAG.fullmatch(tag):
        return JudgingRelease(Release(tag), "this gate run")
    return JudgingRelease(ReleaseEvent.THIS_CHECKOUT, f"{version} · quality judges itself")


def judge_here(root: Path, command: str, staged: bool, environment: Mapping[str, str]) -> JudgingRelease | Reexecution:
    return judging_release(root, command, staged, environment, running=this_installation())


def release_records(environment: Mapping[str, str]) -> Path | None:
    """Where quality keeps one empty file per release its remote showed at its commit; None keeps none, so every run asks."""
    cache = process.user_cache_directory(environment)
    return None if cache is None else cache / "releases"


def is_recorded(records: Path | None, commit: str, release: str) -> bool:
    """Both parts come validated from `gate_calls.gate_pin`, so the name holds no path character."""
    return records is not None and (records / f"{commit}-{release}").exists()


def keep_record(records: Path | None, commit: str, release: str) -> None:
    """Only after quality's remote showed `release` at `commit`; a directory that refuses the record keeps none."""
    if records is None:
        return
    with suppress(OSError):
        records.mkdir(parents=True, exist_ok=True)
        (records / f"{commit}-{release}").touch()


def _release_source(commit: str) -> str:
    return f"{DISTRIBUTION} @ git+{checkout.GATE_URL}@{commit}"


def preparation_command(reexecution: Reexecution, *flags: str) -> list[str]:
    """uv's command that prepares `reexecution` and asks the prepared environment for its scripts directory."""
    return reexecution.preparation(*flags)


def _runnable(executable: Path) -> bool:
    return executable.is_file() and os.access(executable, os.X_OK)


def prepared_quality(stdout: str) -> Path | None:
    """The `quality` executable the prepared environment's one-line answer names, None where the answer is no such path."""
    lines = stdout.splitlines()
    if len(lines) != 1 or not Path(lines[0]).is_absolute():
        return None
    executable = Path(lines[0], "quality")
    return executable if _runnable(executable) else None


def wheel_set_commands(tag: str, environment: Path) -> tuple[list[str], list[str]]:
    """uv's two commands that make `environment` with the Python this quality runs on and install into it only the wheels
    the requirements file of release `tag` names at its download address."""
    requirements = checkout.release_download_address(tag, checkout.WHEEL_SET_REQUIREMENTS)
    return (
        ["uv", "venv", "--relocatable", "--python", sys.executable, str(environment)],
        ["uv", "pip", "install", "--python", str(environment / "bin" / "python"), *WHEEL_SET_INSTALL_OPTIONS, "--requirement", requirements],
    )


def _quality_in(environment: Path) -> Path | None:
    """The `quality` of `environment` where it is complete: an executable beside a Python that still resolves."""
    executable = environment / "bin" / "quality"
    return executable if _runnable(executable) and (environment / "bin" / "python").exists() else None


class Failure(Enum):
    TAG_ELSEWHERE = auto()
    CANNOT_START = auto()
    CACHE_REFUSES = auto()
    UNREACHABLE = "github.com did not answer"
    UV_MISSING = "uv is not installed"
    UV_CANNOT_RUN = "cannot run uv"
    UV_EXITED = "uv exited"
    UV_TIMED_OUT = f"uv did not finish within {PREPARE_TIMEOUT_SECONDS} seconds"
    NO_EXECUTABLE = "uv's environment holds no quality executable"
    NO_CACHE_DIRECTORY = "there is no cache directory to keep the environment in"


@dataclass
class Failed(Exception):
    """What went wrong on the way to the prepared release; `detail` is the other commit, the exit or the reason."""

    failure: Failure
    detail: str = ""

    @classmethod
    def of(cls, error: process.ProcessError) -> Failed:
        """A uv that did not start has a cause; one that did not finish within its bound has none."""
        match error.__cause__:
            case FileNotFoundError():
                return cls(Failure.UV_MISSING)
            case None:
                return cls(Failure.UV_TIMED_OUT)
            case cause:
                return cls(Failure.UV_CANNOT_RUN, str(cause))

    def what(self) -> str:
        match self.failure:
            case Failure.UV_CANNOT_RUN | Failure.UV_EXITED:
                return f"{self.failure.value}{':' if self.failure is Failure.UV_CANNOT_RUN else ''} {self.detail}"
            case Failure.CANNOT_START | Failure.CACHE_REFUSES:
                return self.detail
            case _:
                return self.failure.value


def preparation_refusal(failed: Failed, reexecution: Reexecution, command: str) -> CannotJudge:
    """The pair of a preparation that failed: what happened, and the next step that answers it."""
    if isinstance(reexecution, ThisCheckout):
        return CannotJudge(f"cannot prepare this checkout · {failed.what()}", (Command(f"uv run {command}"),))
    release, commit = reexecution.release.tag, reexecution.commit
    again = Instruction(f"{command} again")
    git_preparation = shlex.join(["uv", "tool", "run", "--from", _release_source(commit), "quality", "--version"])
    uv_command = Command("uv --version" if reexecution.has_wheel_set else git_preparation)
    match failed.failure:
        case Failure.TAG_ELSEWHERE:
            other = f"quality's {release} is {failed.detail[:7]}" if failed.detail else f"quality has no release {release}"
            return CannotJudge(f"the gate pins {commit[:7]} as {release}, but {other}", (COMMENT_STEP,))
        case Failure.UNREACHABLE:
            steps: tuple[Step, ...] = (Instruction(f"{command}, once online"),)
        case Failure.UV_MISSING:
            steps = (Instruction(f"install uv, then run {command} again"),)
        case Failure.UV_CANNOT_RUN:
            steps = (uv_command,)
        case Failure.CANNOT_START:
            return CannotJudge(f"cannot start quality {release} · {failed.what()}", (again,))
        case Failure.NO_CACHE_DIRECTORY | Failure.CACHE_REFUSES:
            cache_step = Instruction(f"give quality a writable cache directory, then run {command} again")
            return CannotJudge(f"cannot prepare quality {release}, which the gate pins · {failed.what()}", (cache_step,))
        case _:
            steps = (again,) if reexecution.has_wheel_set else (uv_command, again)
            return CannotJudge(f"cannot prepare quality {release}, which the gate pins · {failed.what()}", steps)
    return CannotJudge(f"cannot fetch quality {release}, which the gate pins · {failed.what()}", steps)


def _preparation_environment(environment: Mapping[str, str]) -> dict[str, str]:
    return {name: value for name, value in environment.items() if name not in REPOSITORY_VARIABLES}


def _run_uv(
    command: list[str], timeout: float, environment: Mapping[str, str], scratch: Path, every_second: Callable[[int], None] | None
) -> subprocess.CompletedProcess:
    """uv's `command` run in `scratch` with its output captured; a uv that did not start or finish is `Failed`."""
    try:
        return process.run_bounded_in_own_group(
            command, timeout, _preparation_environment(environment), cwd=scratch, every_second=every_second
        )
    except process.ProcessError as error:
        raise Failed.of(error) from error


def _prepare(command: list[str], environment: Mapping[str, str], every_second: Callable[[int], None] | None = None) -> Path:
    """The prepared `quality`, its uv's output captured and dropped; a uv that fails is `Failed`."""
    with process.scratch_directory() as scratch:
        done = _run_uv(command, PREPARE_TIMEOUT_SECONDS, environment, scratch, every_second)
    if done.returncode != 0:
        raise Failed(Failure.UV_EXITED, str(done.returncode))
    executable = prepared_quality(done.stdout)
    if executable is None:
        raise Failed(Failure.NO_EXECUTABLE)
    return executable


def _check_release(
    pin: ReleaseAtPin, environment: Mapping[str, str], records: Path | None, every_second: Callable[[int], None] | None = None
) -> None:
    """quality's remote must show the comment's tag at the pinned commit before uv builds or runs any of it."""
    try:
        tagged = checkout.read_release_tags(process.AsOperator(_preparation_environment(environment)), every_second).get(pin.release.tag)
    except process.ProcessError:
        raise Failed(Failure.UNREACHABLE) from None
    if tagged != pin.commit:
        raise Failed(Failure.TAG_ELSEWHERE, tagged or "")
    keep_record(records, pin.commit, pin.release.tag)


def _prepared_offline(reexecution: Reexecution, environment: Mapping[str, str], records: Path | None) -> Path | None:
    """A recorded release or the checkout from uv's cache; uv missing or not able to start is its pair at once."""
    if isinstance(reexecution, ReleaseAtPin) and not is_recorded(records, reexecution.commit, reexecution.release.tag):
        return None
    try:
        return _prepare(preparation_command(reexecution, "--offline", "--quiet"), environment)
    except Failed as failed:
        if failed.failure in {Failure.UV_MISSING, Failure.UV_CANNOT_RUN}:
            raise
        return None


@contextmanager
def _seconds_counted(live: output.LiveLine, shown: str, event: str) -> Iterator[tuple[Callable[[int], None], Callable[[int], None]]]:
    """The live line of a preparation, and the two counters that carry its seconds on: the release check's, then uv's."""
    with live("release", event) as show:
        queried = 0
        show(f"{shown} · 0s")

        def show_query(seconds: int) -> None:
            nonlocal queried
            queried = seconds
            show(f"{shown} · {seconds}s")

        def show_preparation(seconds: int) -> None:
            show(f"{shown} · {queried + seconds}s")

        yield show_query, show_preparation


def _prepared_online(reexecution: Reexecution, environment: Mapping[str, str], records: Path | None, live: output.LiveLine) -> Path:
    shown = reexecution.release.tag if isinstance(reexecution, ReleaseAtPin) else "this checkout"
    with _seconds_counted(live, shown, "syncing" if isinstance(reexecution, ThisCheckout) else "fetching") as (show_query, show_preparation):
        if isinstance(reexecution, ReleaseAtPin):
            _check_release(reexecution, environment, records, show_query)
        return _prepare(preparation_command(reexecution, "--quiet"), environment, show_preparation)


def _after(offset: int, every_second: Callable[[int], None]) -> Callable[[int], None]:
    return lambda seconds: every_second(offset + seconds)


def _install_wheel_set(
    pin: ReleaseAtPin, built: Path, environment: Mapping[str, str], scratch: Path, every_second: Callable[[int], None],
    deadline: Deadline,
) -> None:
    """uv's two commands under one deadline: the second gets the time the first left. A uv that exits is `Failed` with
    the vetted tail of its stderr."""
    for command in wheel_set_commands(pin.release.tag, built):
        left = deadline.left()
        if left <= 0:
            raise Failed(Failure.UV_TIMED_OUT)
        done = _run_uv(command, left, environment, scratch, _after(round(PREPARE_TIMEOUT_SECONDS - left), every_second))
        if done.returncode != 0:
            raise Failed(Failure.UV_EXITED, f"{done.returncode}{scanners.vetted_tail(done.stderr)}")


def _complete_quality(environment: Path) -> Path:
    executable = _quality_in(environment)
    if executable is None:
        raise Failed(Failure.NO_EXECUTABLE)
    return executable


def _place(built: Path, placed: Path, scratch: Path) -> Path:
    """`built` moved to `placed` once it is complete. A stale environment there goes into `scratch` first, whose removal
    ends the run, so a removal cut short never leaves a placed one half deleted. Another run's complete one is used."""
    _complete_quality(built)
    if _quality_in(placed) is None:
        with suppress(FileNotFoundError):
            placed.rename(scratch / "stale")
    with suppress(OSError):
        built.rename(placed)
    return _complete_quality(placed)


def _installed_wheel_set(
    pin: ReleaseAtPin, environment: Mapping[str, str], environments: Path, every_second: Callable[[int], None],
    monotonic: Callable[[], float],
) -> Path:
    """The `quality` of the release's wheel set, installed beside its place in `environments` and moved there."""
    try:
        environments.mkdir(parents=True, exist_ok=True)
        with process.scratch_directory(parent=environments) as scratch:
            built = scratch / "environment"
            deadline = Deadline(monotonic() + PREPARE_TIMEOUT_SECONDS, monotonic)
            _install_wheel_set(pin, built, environment, scratch, every_second, deadline)
            return _place(built, environments / pin.release.tag, scratch)
    except OSError as error:
        raise Failed(Failure.CACHE_REFUSES, f"cannot make {environments}: {error.strerror or error}") from error


def _prepared_from_wheel_set(
    pin: ReleaseAtPin, environment: Mapping[str, str], records: Path | None, live: output.LiveLine, monotonic: Callable[[], float]
) -> tuple[Path, Fetch]:
    """A complete environment of the release where a record stands, without github.com or uv; else one question to
    quality's remote, then that environment or the release's wheel set installed."""
    cache = process.user_cache_directory(environment)
    if cache is None:
        raise Failed(Failure.NO_CACHE_DIRECTORY)
    environments = cache / ENVIRONMENTS
    placed = _quality_in(environments / pin.release.tag)
    if placed is not None and is_recorded(records, pin.commit, pin.release.tag):
        return placed, Fetch.CACHED
    with _seconds_counted(live, pin.release.tag, "fetching") as (show_query, show_preparation):
        _check_release(pin, environment, records, show_query)
        if placed is not None:
            return placed, Fetch.CACHED
        return _installed_wheel_set(pin, environment, environments, show_preparation, monotonic), Fetch.FETCHED


def _prepared(
    reexecution: Reexecution, environment: Mapping[str, str], records: Path | None, live: output.LiveLine, monotonic: Callable[[], float]
) -> tuple[Path, Fetch]:
    if isinstance(reexecution, ReleaseAtPin) and reexecution.has_wheel_set:
        return _prepared_from_wheel_set(reexecution, environment, records, live, monotonic)
    executable = _prepared_offline(reexecution, environment, records)
    if executable is not None:
        return executable, Fetch.CACHED
    return _prepared_online(reexecution, environment, records, live), Fetch.FETCHED


def reexecute(
    reexecution: Reexecution, command: str, words: Sequence[str], environment: Mapping[str, str], live: output.LiveLine,
    monotonic: Callable[[], float] = time.monotonic,
) -> NoReturn:
    """Prepares `reexecution` and becomes its `quality` with the same `words` and `environment` plus the guard; every
    failure on the way is a refusal raised in this process."""
    records = release_records(environment)
    try:
        executable, fetch = _prepared(reexecution, environment, records, live, monotonic)
        output.flush_streams()
        try:
            process.replace_process(executable, words, {**environment, RUN_AT_PIN_VARIABLE: fetch.value})
        except process.ProcessError as error:
            raise Failed(Failure.CANNOT_START, str(error)) from error
    except Failed as failed:
        raise preparation_refusal(failed, reexecution, command) from failed
