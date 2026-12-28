import contextlib
import hashlib
import io
import json
import os
import re
import stat
import time
import urllib.error
import zipfile
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from functools import partial
from pathlib import Path, PurePosixPath

from packaging.version import InvalidVersion, Version

from quality import checkout, pip_requirements, process, repository, scanners, web
from quality.config import ADVISORY_ALLOWANCE_HEADING, AdvisoryAllowance
from quality.config_entries import CONFIG_PATH
from quality.deadline import Deadline, RunDeadline, RunDeadlineSpent
from quality.output import SEPARATOR
from quality.pip_requirements import Requirement
from quality.report import (
    CannotJudge,
    Finding,
    FindingEvent,
    LockExtent,
    Note,
    NoteEvent,
    Reason,
    RuleResult,
    shell_word,
)
from quality.rules import Rule
from quality.scanners import ScannerError

PYTHON_ECOSYSTEM = "PyPI"
DATABASE_ROOT = "https://osv-vulnerabilities.storage.googleapis.com"  # read at call time; tests point it at a file:// root
DATABASE_ARCHIVE = "all.zip"
CACHE_DIRECTORY = "advisories"
DOWNLOAD_TIMEOUT_SECONDS = 30
# connect, headers and body of all downloads together, enforced from outside the HTTP machinery;
# DOWNLOAD_TIMEOUT_SECONDS bounds each socket wait and the run's end caps the deadline
DATABASE_DOWNLOAD_DEADLINE_SECONDS = 300
OSV_CONFIG = Path(__file__).with_name("osv-scanner.toml")
OSV_FINDINGS_FOUND = 1
RANGE_TYPES_WITH_VERSIONS = ("ECOSYSTEM", "SEMVER")  # a GIT range's `fixed` is a commit, not a version
RETRY_DELAYS_SECONDS = (3, 9, 27)  # after each transient failure; the waits spend the download deadline and add none
NOT_MODIFIED = 304
MD5_ETAG = re.compile(r'"([0-9a-f]{32})"')  # what the server states for an archive; a weak or other ETag states no md5
OSV_URL = "https://osv.dev/vulnerability/"
NO_FIXED_VERSION = "no fixed version listed"  # what osv lists, not a claim that no fix exists
MALICIOUS_PREFIX = "MAL-"  # the ids of the OpenSSF malicious packages records
EMBEDDED_MALICIOUS_CODE = "CWE-506"  # marks an advisory about a malicious release that has no such id
ON_DEFAULT_BRANCH = f" on {checkout.REMOTE_DEFAULT_BRANCH}"  # follows the name of a lock of the default branch's side
DEFAULT_BRANCH_DIRECTORY = "default-branch"  # where in the scratch directory the locks of that side are written


@dataclass(frozen=True)
class LockKind:
    ecosystem: str
    parse_as: str  # the format name osv-scanner is told to read the file as: `--lockfile=<parse_as>:<path>`
    upgrade_hint: str  # {package} is the advisory's package, a fixed version as its floor where one is newer, as a shell word


LOCK_KINDS = {
    "uv.lock": LockKind(PYTHON_ECOSYSTEM, "uv.lock", "uv lock --upgrade-package {package}"),
    "pnpm-lock.yaml": LockKind(
        "npm", "pnpm-lock.yaml",
        "upgrade each listed package, or its parent when it is transitive, or set a pnpm override in package.json;"
        " a version younger than the workspace's minimumReleaseAge first needs name@version in minimumReleaseAgeExclude",
    ),
}
REQUIREMENTS_KIND = LockKind(
    PYTHON_ECOSYSTEM, "requirements.txt", "raise each listed package's pin, and compile the file again when it is generated"
)


@dataclass(frozen=True)
class Floor:
    """What a command that names a floor is made of: `package` as the lock lists it, at `version` or newer."""

    package: str
    version: str

    @property
    def word(self) -> str | None:
        return shell_word(f"{self.package}>={self.version}")


@dataclass(frozen=True)
class Affected:
    """One advisory group that affects one package in one tracked lock file; `package` is its name as its ecosystem
    compares it, `ids` are every id and alias of the group, `fact` is the finding's row, `fix` what a person does, a
    `Floor` where the command is written only once the printed findings of its package are known, and `malicious` whether
    the group lists the package as malware."""

    lock: str
    ecosystem: str
    package: str
    ids: frozenset[str]
    fact: str
    fix: str | Floor
    malicious: bool

    def same_advisory(self, other: Affected) -> bool:
        """Whether `other` is this advisory on this package in this lock, at whatever version: one shared id or alias."""
        here = (self.lock, self.ecosystem, self.package)
        return here == (other.lock, other.ecosystem, other.package) and not self.ids.isdisjoint(other.ids)

    def finding(self, fix: str, *later_facts: str) -> Finding:
        return Finding(
            Rule.ADVISORY, self.lock, None, SEPARATOR.join((self.fact, *later_facts)), fix, event=FindingEvent.AFFECTED
        )


@dataclass(frozen=True, slots=True)
class ListedRecord:
    """A record of an advisory database that is not withdrawn, and the exact versions it lists of one package."""

    identifier: str
    versions: tuple[str, ...]  # a set costs some 70 MB more over the PyPI database, and few records are ever looked up


ListedRecords = Mapping[tuple[str, str], tuple[ListedRecord, ...]]  # by ecosystem and package name as it compares


@dataclass(frozen=True)
class OsvReport:
    """What one osv-scanner report says: the advisories, and the distinct packages it lists, counted per tracked name."""

    affected: list[Affected]
    packages: int


@dataclass(frozen=True)
class Handover:
    """One file osv-scanner is told to read; `expected` are the packages it must report for it, None where quality does
    not read the file itself."""

    parse_as: str
    path: Path
    expected: tuple[Requirement, ...] | None = None


def lock_kind(name: str) -> LockKind:
    """The kind of a lock file name; KeyError for a name that is no lock file."""
    file_name = PurePosixPath(name).name
    if file_name.startswith("requirements") and file_name.endswith(".txt"):
        return REQUIREMENTS_KIND
    return LOCK_KINDS[file_name]


def is_lock(name: str) -> bool:
    try:
        lock_kind(name)
    except KeyError:
        return False
    return True


@dataclass(frozen=True)
class Unallowed:
    """A group no allowance allows, and what its row says after the group's own fact."""

    group: Affected
    later_facts: tuple[str, ...] = ()


@dataclass(frozen=True)
class Allowances:
    """What the allowances make of the affected groups: those they leave unallowed, the notes of those they allow, and the
    findings about the allowances themselves."""

    unallowed: tuple[Unallowed, ...]
    notes: tuple[Note, ...]
    findings: tuple[Finding, ...]


@dataclass(frozen=True)
class _Scanner:
    """What the scans of one run share: the osv-scanner, the databases placed below `scratch` and what they list, and how
    a path reads in its words."""

    binary: Path
    scratch: Path
    listed_records: ListedRecords
    known: list[tuple[Path, str]]
    deadline: RunDeadline
    log: scanners.ScannerLog

    def report(
        self, handovers: Sequence[Handover], names_by_path: Mapping[str, list[str]], side: str = ""
    ) -> OsvReport:
        """What osv-scanner says of `handovers`; a refusal and the `-v` log call each lock by its tracked name followed
        by `side`."""
        with _paths_named(names_by_path, self.known, side):
            # cwd is the scratch directory so that nothing in the scanned repository is read by accident.
            command = [
                str(self.binary), "scan", "source", "--offline", f"--local-db-path={self.scratch}",
                f"--config={OSV_CONFIG}", "--format=json", "--all-vulns", "--all-packages", "--allow-no-lockfiles",
                *[f"--lockfile={handover.parse_as}:{handover.path}" for handover in handovers],
            ]
            done = self.deadline.run(command, cwd=self.scratch)
            self.log(scanners.OSV_SCANNER, done.returncode, _without_paths(done.stderr, names_by_path, self.known, side))
            expected = {str(handover.path): handover.expected for handover in handovers if handover.expected is not None}
            return _findings(
                done.returncode, done.stdout, done.stderr, names_by_path, expected, self.listed_records, side
            )


@contextlib.contextmanager
def _paths_named(names_by_path: Mapping[str, list[str]], known: list[tuple[Path, str]], side: str = "") -> Iterator[None]:
    """A scanner or process refusal raised inside names every path as the gate names it."""
    try:
        yield
    except process.ProcessError as error:
        raise ScannerError(_without_paths(str(error), names_by_path, known, side)) from None


def scan(
    locks: Mapping[str, Path], root: Path, allowances: Sequence[AdvisoryAllowance], today: date,
    deadline: RunDeadline, log: scanners.ScannerLog = scanners.no_log,
    *, cache: Path | None, sleep: Callable[[float], None] = time.sleep, fetch: web.BoundedFetch = web.fetch_within,
) -> RuleResult:
    """The advisories that affect the lock files `locks` (tracked name -> absolute path), with the repository's
    allowances applied, and only those the change adds to the default branch's side as findings; no lock needs no
    scanner, and leaves every allowance matching nothing. `cache` is quality's user cache directory, below which a
    verified copy of each archive is kept; None keeps none. `sleep` and `fetch` are the ports a test replaces."""
    if not locks:
        return RuleResult(list(apply_allowances([], allowances, today).findings), LockExtent(0, 0), False)
    binary = scanners.located(scanners.OSV_SCANNER, deadline.run)
    with process.scratch_directory() as scratch:
        known = [(root.resolve(), "<repository>"), (binary.parent.resolve(), "<scanner>"), (scratch, "<scratch>")]
        names_by_path = _names_by_path(locks)
        with _paths_named(names_by_path, known):
            handovers = _handovers(root, locks, scratch, names_by_path, "")
            ecosystems = sorted({lock_kind(name).ecosystem for name in locks})
            listed_records = _place_databases(scratch, ecosystems, cache, deadline, sleep, fetch)
        scanner = _Scanner(binary, scratch, listed_records, known, deadline, log)
        report = scanner.report(handovers, names_by_path)
        matched = apply_allowances(report.affected, allowances, today)
        judged, held, refusal = matched.unallowed, frozenset(), None
        candidates = [entry.group for entry in matched.unallowed if not entry.group.malicious]
        if candidates:
            try:
                held = _held_on_default_branch(scanner, root, candidates)
            except (CannotJudge, process.ProcessError) as error:
                judged = tuple(entry for entry in matched.unallowed if entry.group.malicious)
                refusal = _not_judged(error)
    findings, held_notes = judge_unallowed(judged, held)
    return RuleResult(
        [*findings, *matched.findings], LockExtent(len(locks), report.packages), False, (*matched.notes, *held_notes),
        refusal,
    )


def apply_allowances(affected: Iterable[Affected], allowances: Sequence[AdvisoryAllowance], today: date) -> Allowances:
    """Each group is allowed by the one allowance naming any of its ids in its lock, until that allowance's `until`
    (inclusive); two allowances on one group allow it for neither, and an allowance no group uses is a finding."""
    by_lock: dict[str, list[AdvisoryAllowance]] = {}
    for allowance in allowances:
        by_lock.setdefault(allowance.lock, []).append(allowance)
    unallowed: list[Unallowed] = []
    notes: list[Note] = []
    used: set[AdvisoryAllowance] = set()
    conflicts: dict[tuple[AdvisoryAllowance, ...], None] = {}
    for group in affected:
        matching = tuple(allowance for allowance in by_lock.get(group.lock, ()) if allowance.id in group.ids)
        used.update(matching)
        if len(matching) > 1:
            conflicts.setdefault(matching, None)
        if len(matching) != 1:
            unallowed.append(Unallowed(group))
        elif matching[0].ran_out(today):
            unallowed.append(Unallowed(group, (f"allowance ran out on {matching[0].until} ({matching[0].item})",)))
        else:
            notes.append(_allowed_note(group, matching[0]))
    findings = [_conflict(entries) for entries in conflicts]
    findings += [_orphan(allowance) for allowance in allowances if allowance not in used]
    return Allowances(tuple(unallowed), tuple(notes), tuple(findings))


def judge_unallowed(unallowed: Sequence[Unallowed], held: Collection[Affected]) -> tuple[list[Finding], list[Note]]:
    """A group of `held` is a note, since the default branch's side has it already; every other one is added and a
    finding."""
    findings = _affected_findings([entry for entry in unallowed if entry.group not in held])
    notes = [
        Note(
            entry.group.lock, NoteEvent.AFFECTED,
            SEPARATOR.join((entry.group.fact, *entry.later_facts, f"already on {checkout.DEFAULT_BRANCH}")),
        )
        for entry in unallowed if entry.group in held
    ]
    return findings, notes


def _held_on_default_branch(scanner: _Scanner, root: Path, candidates: Sequence[Affected]) -> frozenset[Affected]:
    """The candidates the default branch's side holds. That side is the merge base of HEAD and origin/main; the default
    branch itself, where that base is HEAD and HEAD is detached or on it, has no other side and holds nothing."""
    base = checkout.merge_base_with_default_branch(root, f"HEAD has no merge base with {checkout.REMOTE_DEFAULT_BRANCH}")
    head = process.unborn_aware_head_commit(root, dict(os.environ))
    if base == head and checkout.checked_out_branch(root) in (None, checkout.DEFAULT_BRANCH):
        return frozenset()
    on_side = _affected_at(scanner, root, base, sorted({candidate.lock for candidate in candidates}))
    return frozenset(
        candidate for candidate in candidates if any(candidate.same_advisory(group) for group in on_side)
    )


def _affected_at(scanner: _Scanner, root: Path, commit: str, names: Sequence[str]) -> list[Affected]:
    """The groups that affect the locks `names` as `commit` holds them, written into a directory of their own; a lock
    the commit does not hold affects nothing."""
    directory = scanner.scratch / DEFAULT_BRANCH_DIRECTORY
    locks = {}
    for name in names:
        link_leaves = f"{name}{ON_DEFAULT_BRANCH} is a link that leads out of the commit"
        content = checkout.file_at(root, commit, name, link_leaves)
        if content is None:
            continue
        target = directory / name
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        except OSError as error:
            raise ScannerError(f"{name}{ON_DEFAULT_BRANCH}: cannot write it for the scan: {error.strerror}") from error
        locks[name] = target
    if not locks:
        return []
    names_by_path = _names_by_path(locks)
    with _paths_named(names_by_path, scanner.known, ON_DEFAULT_BRANCH):
        handovers = _handovers(directory, locks, directory, names_by_path, ON_DEFAULT_BRANCH)
    return scanner.report(handovers, names_by_path, ON_DEFAULT_BRANCH).affected


def _not_judged(error: CannotJudge | process.ProcessError) -> CannotJudge:
    reason = error.reason if isinstance(error, CannotJudge) else Reason(str(error))
    return CannotJudge(f"advisories cannot be judged, {reason.fact}", reason.next_steps)


def _affected_findings(printed: Sequence[Unallowed]) -> list[Finding]:
    """The findings of the printed groups with their later facts. Those of one package and lock that need a floor stand
    together under one command, at the highest of their floors."""
    blocks: dict[tuple[str, str] | int, list[Unallowed]] = {}
    for position, entry in enumerate(printed):
        group = entry.group
        key = (group.lock, group.package) if isinstance(group.fix, Floor) else position
        blocks.setdefault(key, []).append(entry)
    findings = []
    for block in blocks.values():
        floors = [entry.group.fix for entry in block if isinstance(entry.group.fix, Floor)]
        highest = max(floors, key=lambda floor: Version(floor.version), default=None)
        findings += [
            entry.group.finding(
                _upgrade(entry.group.lock, highest.word) if highest else entry.group.fix, *entry.later_facts
            )
            for entry in block
        ]
    return findings


def _allowed_note(group: Affected, allowance: AdvisoryAllowance) -> Note:
    return Note(group.lock, NoteEvent.ALLOWED, SEPARATOR.join((group.fact, f"until {allowance.until} ({allowance.item})", allowance.reason)))


def _conflict(entries: tuple[AdvisoryAllowance, ...]) -> Finding:
    names = " and ".join(entry.id for entry in entries)
    return Finding(
        Rule.ADVISORY, CONFIG_PATH, None, SEPARATOR.join((f"{names} in {entries[0].lock} match one advisory", "none allows it")),
        f"keep one {ADVISORY_ALLOWANCE_HEADING} entry per advisory", event=FindingEvent.CONFLICT,
    )


def _orphan(allowance: AdvisoryAllowance) -> Finding:
    return Finding(
        Rule.ADVISORY, CONFIG_PATH, None, f"{allowance.id} in {allowance.lock} matches no advisory",
        f"delete the {ADVISORY_ALLOWANCE_HEADING} entry; deleting an allowance is no loosening and needs no door",
        event=FindingEvent.UNUSED,
    )


def _handovers(
    root: Path, locks: Mapping[str, Path], scratch: Path, names_by_path: dict[str, list[str]], side: str
) -> list[Handover]:
    """What osv-scanner reads for each lock. A requirements file is read by it as written, and the wheel lines it
    skips are handed over beside it as a scratch file of `name==version` lines, judged under the same tracked name."""
    handovers = []
    for name, path in locks.items():
        kind = lock_kind(name)
        if not path.stat().st_size:
            raise ScannerError(f"{name}{side} is empty")
        if kind is not REQUIREMENTS_KIND:
            handovers.append(Handover(kind.parse_as, path))
            continue
        requirements = _read_requirements(root, name, side)
        wheels = tuple(requirement for requirement in requirements if requirement.is_wheel)
        handovers.append(Handover(kind.parse_as, path, tuple(requirement for requirement in requirements if not requirement.is_wheel)))
        if wheels:
            wheel_file = scratch / f"wheels-{len(handovers)}.txt"
            try:
                wheel_file.write_text("".join(f"{wheel.name}=={wheel.version}\n" for wheel in wheels))
            except OSError as error:
                raise ScannerError(f"{name}{side}: cannot write the wheel pins for the scan: {error.strerror}") from error
            names_by_path[str(wheel_file)] = [name]
            handovers.append(Handover(kind.parse_as, wheel_file, wheels))
    return handovers


def _read_requirements(root: Path, name: str, side: str) -> tuple[Requirement, ...]:
    try:
        return pip_requirements.read(repository.read_text(root, name) or "")
    except (pip_requirements.RequirementsError, repository.RepositoryFileError) as error:
        raise ScannerError(f"{name}{side}: {error}") from error


def _names_by_path(locks: Mapping[str, Path]) -> dict[str, list[str]]:
    """Every tracked name of each resolved lock path: `uv.lock` and `speech/uv.lock -> ../uv.lock` share one."""
    names_by_path: dict[str, list[str]] = {}
    for name, path in locks.items():
        names_by_path.setdefault(str(path), []).append(name)
    return names_by_path


def _place_databases(
    scratch: Path, ecosystems: Sequence[str], cache: Path | None, deadline: RunDeadline, sleep: Callable[[float], None],
    fetch: web.BoundedFetch,
) -> ListedRecords:
    """Each ecosystem's advisory database where osv-scanner looks for it with --local-db-path, and what their records
    list; one deadline spans their requests, and the run's end cuts it short. Reading and hashing a copy spends only the
    run's time, never the requests' own."""
    listed_records = {}
    ends_at = min(deadline.monotonic() + DATABASE_DOWNLOAD_DEADLINE_SECONDS, deadline.ends_at)
    for ecosystem in ecosystems:
        copy_path = None if cache is None else cached_archive(cache, ecosystem)
        reading_started = deadline.monotonic()
        copy = None if copy_path is None else _read_copy(copy_path)
        ends_at = min(ends_at + deadline.monotonic() - reading_started, deadline.ends_at)
        listed_records |= _place_database(
            scratch, ecosystem, copy_path, copy, Deadline(ends_at, deadline.monotonic), deadline, sleep, fetch
        )
    return listed_records


def _place_database(
    scratch: Path, ecosystem: str, copy_path: Path | None, copy: _Copy | None, download: Deadline, deadline: RunDeadline,
    sleep: Callable[[float], None], fetch: web.BoundedFetch,
) -> ListedRecords:
    """The archive is the server's, whole: either a download whose md5 is the one the server states, or the copy the
    server confirmed. Only the bytes checked here reach the scratch directory, never the cache file itself."""
    url = f"{DATABASE_ROOT}/{ecosystem}/{DATABASE_ARCHIVE}"
    fetched = _fetch_database(url, ecosystem, copy, download, deadline, sleep, fetch)
    archive = fetched.archive
    listed_records: dict[tuple[str, str], tuple[ListedRecord, ...]] = {}
    try:
        with zipfile.ZipFile(io.BytesIO(archive)) as database:
            entries = [entry for entry in database.namelist() if entry.endswith(".json")]
            for entry in entries:
                for package, record in _listed_records(json.loads(database.read(entry)), ecosystem):
                    listed_records[package] = (*listed_records.get(package, ()), record)
    except zipfile.BadZipFile as error:
        raise ScannerError(f"the {ecosystem} advisory database is not a valid zip: {error}") from error
    except ValueError as error:
        raise ScannerError(f"the {ecosystem} advisory database holds an entry that is not valid JSON: {error}") from error
    except TypeError as error:
        raise ScannerError(f"the {ecosystem} advisory database holds a record with a field of the wrong type: {error}") from error
    if not entries:
        raise ScannerError(f"the {ecosystem} advisory database holds no advisory")
    if copy_path is not None and fetched.downloaded:
        process.keep_cache_file(copy_path, archive)
    destination = scratch / "osv-scalibr" / ecosystem
    try:
        destination.mkdir(parents=True)
        (destination / DATABASE_ARCHIVE).write_bytes(archive)
    except OSError as error:
        raise ScannerError(f"cannot place the {ecosystem} advisory database in the scratch directory: {error}") from error
    return listed_records


def _listed_records(record: object, ecosystem: str) -> Iterator[tuple[tuple[str, str], ListedRecord]]:
    """The exact versions `record` lists of each package of `ecosystem`; a withdrawn record lists none."""
    fields = _typed(record, dict)
    if "withdrawn" in fields:
        _typed(fields["withdrawn"], str)
        return
    if "id" in fields:
        _typed(fields["id"], str)
    for entry in _dicts(fields.get("affected", [])):
        named_ecosystem, name = _entry_package(entry)
        versions = _strings(entry.get("versions", []))
        if named_ecosystem == ecosystem and "versions" in entry:
            listed = ListedRecord(_typed(fields.get("id"), str), tuple(versions))
            yield (ecosystem, _comparable(name, ecosystem)), listed


@dataclass(frozen=True)
class _Copy:
    archive: bytes
    md5: str


@dataclass(frozen=True)
class _Fetched:
    """An archive the server stands behind; `downloaded` is true where it came as a body whose md5 the server stated,
    which is the only archive worth keeping as the copy."""

    archive: bytes
    downloaded: bool


@dataclass(frozen=True)
class _Answer:
    not_modified: bool
    etag: str | None
    body: bytes


def _read_copy(path: Path) -> _Copy | None:
    """The bytes of the regular file at `path`, read once; anything else, or a file that cannot be read, is no copy."""
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK)  # a FIFO opens at once and is refused below
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            return None
        with open(descriptor, "rb", closefd=False) as file:
            archive = file.read()
    except OSError:
        return None
    finally:
        os.close(descriptor)
    return _Copy(archive, md5_digest(archive))


def _fetch_database(
    url: str, ecosystem: str, copy: _Copy | None, download: Deadline, deadline: RunDeadline,
    sleep: Callable[[float], None], fetch: web.BoundedFetch,
) -> _Fetched:
    """The archive at `url`, asked for with the hash of `copy` when there is one, tried again after each transient
    failure (after `RETRY_DELAYS_SECONDS`) while `download` allows; a permanent failure or the last transient one is
    the refusal. The run's end, when it is the earlier, is the refusal in the run's words. A not-modified answer that
    names another copy than the one sent costs one attempt and is asked again without the copy."""
    delays = iter(RETRY_DELAYS_SECONDS)
    attempts = 0
    asking = copy

    def attempt() -> _Answer:
        nonlocal attempts
        attempts += 1
        deadline.ensure_time_left()
        return _requested(url, asking, download, fetch)

    while True:
        try:
            answer = download.retried(attempt, web.is_transient, delays, sleep)
        except web.FETCH_FAILURES as error:
            raise _refusal(url, ecosystem, error, attempts, deadline) from error
        fetched = _settled(answer, ecosystem, copy, asking is not None)
        if fetched is not None:
            return fetched
        asking = None
        if next(delays, None) is None:
            contradiction = ValueError("not modified, but not the archive of the copy sent")
            raise _cannot_download(ecosystem, url, contradiction, f" after {attempts} attempts")


def _requested(url: str, copy: _Copy | None, download: Deadline, fetch: web.BoundedFetch) -> _Answer:
    """The server's answer at `url`, to a request that names `copy` by its md5 when there is one."""
    headers = {} if copy is None else {"If-None-Match": f'"{copy.md5}"'}
    try:
        body, answered = fetch(url, headers, download, DOWNLOAD_TIMEOUT_SECONDS)
    except urllib.error.HTTPError as error:
        if error.code != NOT_MODIFIED:
            raise
        return _Answer(True, error.headers.get("ETag"), b"")
    return _Answer(False, answered.get("ETag"), body)


def _refusal(
    url: str, ecosystem: str, error: Exception, attempts: int, deadline: RunDeadline
) -> ScannerError | RunDeadlineSpent:
    """What a download that ended in `error` is refused with; the checks run in this order, so a transient failure on
    the last attempt names the attempts even where the time ran out with it."""
    run_spent = deadline.left() <= 0
    if isinstance(error, web.CutAtDeadline):
        if run_spent:
            return RunDeadlineSpent.cut(f"the {ecosystem} advisory database download")
        return _deadline_exceeded(ecosystem)
    if isinstance(error, web.StoppedUnexpectedly):
        return ScannerError(f"the {ecosystem} advisory database download stopped on an unexpected error")
    if not web.is_transient(error):
        return _cannot_download(ecosystem, url, error, "")
    if attempts > len(RETRY_DELAYS_SECONDS):
        return _cannot_download(ecosystem, url, error, f" after {attempts} attempts")
    return RunDeadlineSpent.not_started() if run_spent else _deadline_exceeded(ecosystem)


def _settled(answer: _Answer, ecosystem: str, copy: _Copy | None, asked_with_copy: bool) -> _Fetched | None:
    """The archive `answer` stands for, or None where the server said not modified for another copy than the one sent.
    Every answer that cannot be compared with the copy is a refusal; with no copy, a body without an md5 ETag is used
    and kept nowhere."""
    name = f"the {ecosystem} advisory database"
    stated = MD5_ETAG.fullmatch(answer.etag or "")
    stated_md5 = stated[1] if stated else None
    if answer.not_modified:
        if copy is None or not asked_with_copy:
            raise ScannerError(f"{name} was answered as not modified to a request that sent no copy")
        if stated_md5 is None:
            raise ScannerError(f"{name} was answered as not modified without an md5 ETag, so the copy cannot be compared")
        return _Fetched(copy.archive, False) if stated_md5 == copy.md5 else None
    if stated_md5 is None:
        if copy is not None:
            raise ScannerError(f"{name} came without an md5 ETag, so the copy cannot be compared")
        return _Fetched(answer.body, False)
    if stated_md5 != md5_digest(answer.body):
        raise ScannerError(f"{name} came as a body that is not the md5 its ETag states")
    return _Fetched(answer.body, True)


def _cannot_download(ecosystem: str, url: str, error: BaseException, after: str) -> ScannerError:
    return ScannerError(f"cannot download the {ecosystem} advisory database from {url}: {error}{after}")


def cached_archive(cache: Path, ecosystem: str) -> Path:
    """Where the copy of `ecosystem`'s archive lives below quality's user cache directory `cache`."""
    return cache / CACHE_DIRECTORY / ecosystem / DATABASE_ARCHIVE


def md5_digest(data: bytes) -> str:
    """The hex md5 of `data`, the only hash the advisory server states for an archive (its ETag and `x-goog-hash` carry
    md5 and crc32c), so no other hash can be compared with the server's."""
    return hashlib.md5(data).hexdigest()  # NOSONAR(S4790) - the server states only md5 in its ETag and x-goog-hash so no other hash can be compared; an integrity check against the server's own statement, never a signature


def _deadline_exceeded(ecosystem: str) -> ScannerError:
    return ScannerError(f"the {ecosystem} advisory database download exceeded {DATABASE_DOWNLOAD_DEADLINE_SECONDS} seconds")


def _without_paths(
    text: str, names_by_path: Mapping[str, list[str]], directories: list[tuple[Path, str]], side: str
) -> str:
    """`text` with every lock, the checkout and the scanner and scratch directories named as the gate names them.

    osv-scanner prints some paths without the leading slash, so both forms are replaced, the longest first."""
    replacements = [(path, f"{names[0]}{side}") for path, names in names_by_path.items()]
    replacements += [(str(directory), label) for directory, label in directories]
    replacements += [(path.lstrip("/"), label) for path, label in replacements]
    for path, label in sorted(replacements, key=lambda replacement: len(replacement[0]), reverse=True):
        text = text.replace(path, label)
    return text


def _findings(
    exit_code: int, report_text: str, stderr: str, names_by_path: Mapping[str, list[str]],
    expected: Mapping[str, tuple[Requirement, ...]], listed_records: ListedRecords, side: str,
) -> OsvReport:
    return scanners.agreeing_report(
        scanners.OSV_SCANNER, (OSV_FINDINGS_FOUND,), exit_code, stderr,
        partial(_read_report, report_text, names_by_path, expected, listed_records, side), lambda report: len(report.affected),
    )


def _read_report(
    report_text: str, names_by_path: Mapping[str, list[str]], expected: Mapping[str, tuple[Requirement, ...]],
    listed_records: ListedRecords, side: str,
) -> OsvReport:
    """The findings of the report and the packages it lists; for each file in `expected`, the packages the report lists
    for it must be exactly those, and no record of `listed_records` that lists a package's version may be missing."""
    try:
        affected = []
        listed: dict[str, set[tuple[str, str]]] = {}
        counted: dict[str, set[tuple[str, str, str]]] = {}
        for result in _dicts(json.loads(report_text)["results"]):
            source = _typed(_typed(result["source"], dict)["path"], str)
            if source not in names_by_path:
                raise ScannerError(f"the {scanners.OSV_SCANNER} report names a lock file quality did not pass")
            packages = _dicts(result["packages"])
            listed[source] = {_name_and_version(package) for package in packages}
            affected += [
                group for name in names_by_path[source] for package in packages
                for group in _package_findings(name, package)
            ]
            for package in packages:
                _check_reported(f"{names_by_path[source][0]}{side}", package, listed_records)
            identities = {_package_identity(package) for package in packages}
            for name in names_by_path[source]:
                counted.setdefault(name, set()).update(identities)
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise ScannerError(f"cannot read the {scanners.OSV_SCANNER} report: {error!r}") from error
    for path, requirements in expected.items():
        _check_listed(f"{names_by_path[path][0]}{side}", requirements, listed.get(path, set()))
    return OsvReport(list(dict.fromkeys(affected)), sum(len(found) for found in counted.values()))


def _name_and_version(package: dict) -> tuple[str, str]:
    named = _typed(package["package"], dict)
    return pip_requirements.normalised_name(_typed(named["name"], str)), _typed(named["version"], str)


def _package_identity(package: dict) -> tuple[str, str, str]:
    named = _typed(package["package"], dict)
    ecosystem, name, version = (_typed(named[field], str) for field in ("ecosystem", "name", "version"))
    return ecosystem, _comparable(name, ecosystem), version


def _check_listed(name: str, requirements: tuple[Requirement, ...], listed: set[tuple[str, str]]) -> None:
    """osv-scanner skips a line it cannot parse and still reports clean, so a clean run counts only when it read what quality read."""
    for requirement in requirements:
        if (requirement.name, requirement.version) not in listed:
            raise ScannerError(f"{scanners.OSV_SCANNER} did not read line {requirement.line} of {name}")
    if listed - {(requirement.name, requirement.version) for requirement in requirements}:
        raise ScannerError(f"{scanners.OSV_SCANNER} reported a package of {name} that quality did not read")


def _check_reported(lock: str, package: dict, listed_records: ListedRecords) -> None:
    """osv-scanner drops a record it cannot parse without a word, so every record that lists a package's version has to
    be among the ones it reports for it."""
    ecosystem, name, version = _package_identity(package)
    reported = _records_by_id(package)
    for record in listed_records.get((ecosystem, name), ()):
        if version in record.versions and record.identifier not in reported:
            raise ScannerError(
                f"{scanners.OSV_SCANNER} did not report {record.identifier} for {name} {version} in {lock},"
                f" though the {ecosystem} advisory database lists it"
            )


def _records_by_id(package: dict) -> dict[str, dict]:
    return {_typed(record["id"], str): record for record in _dicts(package.get("vulnerabilities", []))}


def _typed[T](value: object, kind: type[T]) -> T:
    """`value` if it is a `kind`: every field the reader consumes passes here, so a malformed one is never read as clean."""
    if not isinstance(value, kind):
        raise TypeError(f"expected a {kind.__name__}, got {type(value).__name__}")
    return value


def _strings(value: object) -> list[str]:
    return [_typed(item, str) for item in _typed(value, list)]


def _package_findings(lock: str, package: dict) -> list[Affected]:
    affected = _typed(package["package"], dict)
    name, version, ecosystem = (_typed(affected[field], str) for field in ("name", "version", "ecosystem"))
    if ("vulnerabilities" in package) != ("groups" in package):
        raise ValueError("a package lists either both of vulnerabilities and groups or neither")
    records = _records_by_id(package)
    groups = []
    for group in _dicts(package.get("groups", [])):
        named, *others = _strings(group["ids"])
        ids = frozenset({named, *others, *_strings(group["aliases"])})
        records_of_group = [records[identifier] for identifier in [named, *others] if identifier in records]
        state, fix = _remedy(lock, name, version, named, ecosystem, records_of_group)
        groups.append(Affected(
            lock, ecosystem, _comparable(name, ecosystem), ids,
            SEPARATOR.join(filter(None, (f"{name} {version}", named, state))), fix, _malicious(ids, records_of_group),
        ))
    return groups


def _malicious(ids: frozenset[str], records: list[dict]) -> bool:
    """Whether a group of these ids and records lists its package as malware."""
    weaknesses = [
        weakness for record in records
        for weakness in _strings(_typed(record.get("database_specific", {}), dict).get("cwe_ids", []))
    ]
    return any(identifier.startswith(MALICIOUS_PREFIX) for identifier in ids) or EMBEDDED_MALICIOUS_CODE in weaknesses


def _remedy(
    lock: str, package: str, locked: str, advisory: str, ecosystem: str, records: list[dict]
) -> tuple[str, str | Floor]:
    """What the row says of a fix (what osv lists), and the `fix:` (what a person does)."""
    entries = [
        entry for record in records for entry in _dicts(record.get("affected", []))
        if _names_package(entry, package, ecosystem)
    ]
    if not entries:
        return "", f"see {OSV_URL}{advisory}"
    fixed = list(dict.fromkeys(version for entry in entries for version in _fixed_versions(entry)))
    if not fixed:
        return NO_FIXED_VERSION, f"remove or replace {package}; see {OSV_URL}{advisory}"
    fact = f"fixed in {', '.join(fixed)}"
    version = _floor_version(locked, fixed)
    floor = Floor(package, version) if version else None
    word = floor.word if floor else shell_word(package)
    if not word:
        return fact, _in_lock_directory(lock, f"see {OSV_URL}{advisory}")
    if floor and "{package}" in lock_kind(lock).upgrade_hint:
        return fact, floor
    return fact, _upgrade(lock, word)


def _upgrade(lock: str, word: str | None) -> str:
    return _in_lock_directory(lock, lock_kind(lock).upgrade_hint.format(package=word))


def _in_lock_directory(lock: str, action: str) -> str:
    directory = PurePosixPath(lock).parent
    return action if str(directory) == "." else f"in {directory}/: {action}"


def _floor_version(locked: str, fixed: list[str]) -> str | None:
    """The smallest version of `fixed` newer than `locked`, so a resolver that cannot reach it fails; None where none is
    newer or one of them cannot be compared."""
    try:
        current = Version(locked)
        newer = [version for version in fixed if Version(version) > current]
    except InvalidVersion:
        return None
    return min(newer, key=Version) if newer else None


def _dicts(value: object) -> list[dict]:
    return [_typed(item, dict) for item in _typed(value, list)]


def _entry_package(entry: dict) -> tuple[str, str]:
    """The ecosystem and package name an `affected` entry of a record names, empty where it names none."""
    named = _typed(entry.get("package", {}), dict)
    return _typed(named.get("ecosystem", ""), str), _typed(named.get("name", ""), str)


def _names_package(entry: dict, package: str, ecosystem: str) -> bool:
    named_ecosystem, name = _entry_package(entry)
    return named_ecosystem == ecosystem and _comparable(name, ecosystem) == _comparable(package, ecosystem)


def _comparable(name: str, ecosystem: str) -> str:
    """The name as its ecosystem compares it: Python's rule applies to PyPI only, an npm name is exact."""
    return pip_requirements.normalised_name(name) if ecosystem == PYTHON_ECOSYSTEM else name


def _fixed_versions(entry: dict) -> list[str]:
    events = [
        event for versions in _dicts(entry.get("ranges", [])) if _typed(versions.get("type", ""), str) in RANGE_TYPES_WITH_VERSIONS
        for event in _dicts(versions.get("events", []))
    ]
    return [_typed(event["fixed"], str) for event in events if "fixed" in event]
