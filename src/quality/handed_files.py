"""The files a fleet tool hands to `quality secrets`: quality opens each one itself, copies it into the 0700 scratch
directory under its position, and gitleaks reads only those copies, batch by batch, so a leak maps back to the exact
file by a number and no name or value is ever printed."""

import dataclasses
import errno
import os
import shutil
import stat
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path, PurePosixPath

from quality import process, scanners
from quality.deadline import RunDeadline
from quality.output import (
    SEPARATOR,
    Channels,
    Glyph,
    Row,
    counted,
    format_duration,
    subject_width,
    write_closing_line,
    write_pair,
    write_rows,
    write_scanner_runs,
)
from quality.report import CannotJudge, Command, FindingEvent, Instruction, Step

EXIT_CLEAN = 0
EXIT_FINDINGS = 1
EXIT_CANNOT_JUDGE = 2


class HandedEvent(StrEnum):
    """What a handed-file refusal row says happened."""

    NOT_CHECKED = "not checked"

COMMAND = "quality secrets"
FIX = "rotate it, then remove it from the file"
TREE = "tree"
KIB = 1024
MIB = KIB * KIB
BLOCK_BYTES = 4 * KIB  # tmpfs gives even an 18-byte file a page, and each copy takes two inodes: a folder and a file
# Protective: a batch of copies, and so the space and inodes the scratch directory holds, never exceeds it; a file over it
# cannot be a batch of its own.
COPY_CAP_BYTES = 64 * MIB
OPEN_WITHOUT_FOLLOWING = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY


class Reason(StrEnum):
    """Why a handed file was not copied, and so not checked."""

    LINK = "a link, never followed"
    NOT_REGULAR = "not a regular file"
    GONE = "gone"
    TOO_LARGE = "larger than"
    CANNOT_BE_READ = "cannot be read"
    CANNOT_BE_COPIED = "cannot be copied"


@dataclass(frozen=True)
class NotChecked:
    """A handed file that was not copied; `errno_name` names what failed where a read or a write did."""

    position: int
    reason: Reason
    errno_name: str = ""

    @property
    def fact(self) -> str:
        if self.reason is Reason.TOO_LARGE:
            return f"{self.reason} {_size_words(COPY_CAP_BYTES)}"
        return SEPARATOR.join(filter(None, (self.reason, self.errno_name)))


@dataclass(frozen=True)
class HandedLeak:
    """A leak at a file's position, at a line where its rule reads the content."""

    position: int
    line: int | None
    rule: str

    @property
    def order(self) -> tuple[int, int, str]:
        return self.position, self.line or 0, self.rule


@dataclass(frozen=True)
class HandedScan:
    """What a run of `files` handed files judged: the leaks in order, and the files that were not checked, by position."""

    files: int
    leaks: tuple[HandedLeak, ...]
    not_checked: tuple[NotChecked, ...]


def _size_words(size: int) -> str:
    unit, scale = ("MiB", MIB) if size % MIB == 0 else ("KiB", KIB)
    return f"{size // scale} {unit}"


def _errno_name(error: OSError) -> str:
    return errno.errorcode[error.errno]


def read_names(raw: bytes) -> list[str]:
    """The names on the input, each ended by a NUL byte, the last one's optional; an empty name is a wrong invocation."""
    names = raw.removesuffix(b"\0").split(b"\0") if raw else []
    for position, name in enumerate(names, start=1):
        if not name:
            raise CannotJudge(f"an empty name stands at position {position}{SEPARATOR}nothing checked", (Command(f"{COMMAND} --help"),))
    return [os.fsdecode(name) for name in names]


def _unopened(position: int, error: OSError) -> NotChecked:
    if error.errno == errno.ELOOP:  # O_NOFOLLOW refuses a link at the last step with ELOOP
        return NotChecked(position, Reason.LINK)
    if error.errno == errno.ENOENT:
        return NotChecked(position, Reason.GONE)
    return NotChecked(position, Reason.CANNOT_BE_READ, _errno_name(error))


def read_file(position: int, name: str) -> bytes | NotChecked:
    """The whole content of the regular file `name`, never following a link at its last step, however large it states
    itself to be: read to one byte past the cap."""
    try:
        descriptor = os.open(name, OPEN_WITHOUT_FOLLOWING)
    except OSError as error:
        return _unopened(position, error)
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            return NotChecked(position, Reason.NOT_REGULAR)
        with os.fdopen(descriptor, "rb", closefd=False) as handle:
            content = handle.read(COPY_CAP_BYTES + 1)
    except OSError as error:
        return NotChecked(position, Reason.CANNOT_BE_READ, _errno_name(error))
    finally:
        os.close(descriptor)
    return NotChecked(position, Reason.TOO_LARGE) if len(content) > COPY_CAP_BYTES else content


def _counted(size: int) -> int:
    """What a copy takes of the batch: its size in whole blocks, and at least one."""
    return max(BLOCK_BYTES, -(-size // BLOCK_BYTES) * BLOCK_BYTES)


@dataclass
class _Batch:
    """The copies of one scan, in `folder` under the scratch directory, deleted once gitleaks judged them."""

    folder: Path
    counted: int = 0
    positions: set[int] = field(default_factory=set)

    def has_room_for(self, content: bytes) -> bool:
        return not self.positions or self.counted + _counted(len(content)) <= COPY_CAP_BYTES

    def add(self, position: int, name: str, content: bytes) -> NotChecked | None:
        """Copies `content` to `<folder>/<position>/<the file's own name>`; a copy that fails is removed."""
        folder = self.folder / str(position)
        try:
            folder.mkdir(parents=True)
            with os.fdopen(os.open(folder / os.path.basename(name), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as copy:
                copy.write(content)
        except OSError as error:
            shutil.rmtree(folder, ignore_errors=True)
            return NotChecked(position, Reason.CANNOT_BE_COPIED, _errno_name(error))
        self.positions.add(position)
        self.counted += _counted(len(content))
        return None

    def judged(self, binary: Path, scratch: Path, deadline: RunDeadline, log: scanners.ScannerLog) -> list[HandedLeak]:
        """The leaks of the copies, each at its file's position; the copies are deleted before this returns."""
        if not self.positions:
            return []
        folders = {str(position): position for position in self.positions}
        leaks = [_at_position(leak, folders) for leak in scanners.scan_directory(binary, scratch, TREE, deadline, log)]
        shutil.rmtree(self.folder)
        self.counted, self.positions = 0, set()
        return leaks


def _at_position(leak: scanners.DirectoryLeak, folders: dict[str, int]) -> HandedLeak:
    """The leak at the position of the copy it names, `folders` mapping each copy's folder name to its position."""
    parts = PurePosixPath(leak.file).parts
    if len(parts) != 3 or parts[0] != TREE or parts[1] not in folders:
        raise scanners.ScannerError(f"a {scanners.GITLEAKS} leak names a file quality did not copy")
    return HandedLeak(folders[parts[1]], leak.line, leak.rule)


def scan(names: list[str], deadline: RunDeadline, log: scanners.ScannerLog) -> HandedScan:
    """The leaks in the files `names` hand over, judged with gitleaks under quality's own config; with no name no
    scanner is asked for."""
    if not names:
        return HandedScan(0, (), ())
    try:
        return _scan(names, deadline, log)
    except process.ProcessError as error:
        raise CannotJudge(str(error)) from error


def _scan(names: list[str], deadline: RunDeadline, log: scanners.ScannerLog) -> HandedScan:
    binary = scanners.located(scanners.GITLEAKS, deadline.run)
    leaks: list[HandedLeak] = []
    unchecked: list[NotChecked] = []
    with process.scratch_directory() as scratch:
        batch = _Batch(scratch / TREE)
        for position, name in enumerate(names, start=1):
            read = read_file(position, name)
            if isinstance(read, NotChecked):
                unchecked.append(read)
                continue
            if not batch.has_room_for(read):
                leaks += batch.judged(binary, scratch, deadline, log)
            if (refused := batch.add(position, name, read)) is not None:
                unchecked.append(refused)
        leaks += batch.judged(binary, scratch, deadline, log)
    return HandedScan(len(names), tuple(sorted(leaks, key=lambda leak: leak.order)), tuple(unchecked))


def _handed_rows(scan_result: HandedScan) -> tuple[Row, ...]:
    """The finding rows, the last with the fix, then the `✗` rows, each at its file's position."""
    findings = tuple(
        Row(Glyph.NEEDS_YOU, str(leak.position) if leak.line is None else f"{leak.position}:{leak.line}", FindingEvent.SECRET, scanners.leak_fact(leak.rule))
        for leak in scan_result.leaks
    )
    unchecked = tuple(Row(Glyph.COULD_NOT_CHECK, str(file.position), HandedEvent.NOT_CHECKED, file.fact, descriptive=True) for file in scan_result.not_checked)
    return (*findings[:-1], dataclasses.replace(findings[-1], fix=FIX), *unchecked) if findings else unchecked


def _handed_error(scan_result: HandedScan) -> str:
    error = f"{len(scan_result.not_checked)} of {counted(scan_result.files, 'file')} could not be checked"
    return f"{error}{SEPARATOR}{counted(len(scan_result.leaks), 'finding')} in the others" if scan_result.leaks else error


def _handed_closing_parts(scan_result: HandedScan, seconds: float) -> tuple[Glyph, list[str]]:
    flagged = len({leak.position for leak in scan_result.leaks})
    clean = scan_result.files - flagged
    if not scan_result.leaks:
        return Glyph.CLEAN, ["clean", counted(scan_result.files, "file"), format_duration(seconds)]
    parts = [f"{counted(len(scan_result.leaks), 'finding')} in {counted(flagged, 'file')}", f"{counted(clean, 'file')} clean" if clean else "", format_duration(seconds)]
    return Glyph.NEEDS_YOU, list(filter(None, parts))


def _refusal_steps(error: CannotJudge) -> tuple[Step, ...]:
    return error.reason.next_steps or (Instruction(f"fix what the error names, then run {COMMAND} again"),)


def run_secrets(verbose: bool, stdin: Callable[[], bytes], clock: Callable[[], float], channels: Channels) -> int:
    """`quality secrets --files0-from -`: the rows of the handed files' leaks and of the files not checked, then the
    closing line; a run that cannot scan prints the pair alone."""
    started = clock()
    runs, log = scanners.run_log(verbose)
    try:
        scan_result = scan(read_names(stdin()), RunDeadline.starting(clock), log)
    except CannotJudge as error:
        write_scanner_runs(runs, channels.out)
        write_pair(error.reason.fact, _refusal_steps(error), channels.err)
        return EXIT_CANNOT_JUDGE
    rows = _handed_rows(scan_result)
    write_rows(rows, channels.out, subject_width(rows))
    write_scanner_runs(runs, channels.out)
    if scan_result.not_checked:
        write_pair(_handed_error(scan_result), (Instruction(f"fix what the ✗ rows name, then run {COMMAND} again"),), channels.err)
        return EXIT_CANNOT_JUDGE
    write_closing_line(*_handed_closing_parts(scan_result, clock() - started), channels.out)
    return EXIT_FINDINGS if scan_result.leaks else EXIT_CLEAN
