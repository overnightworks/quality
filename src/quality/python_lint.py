"""The python-security and python-print rules: one run of quality's own pinned ruff reports the `S` and `T20` codes in
every tracked Python file, and quality alone judges each noqa and output owner, so neither the repository's ruff
settings nor its noqa comments switch a code off."""

import io
import json
import os
import re
import subprocess
import tokenize
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from packaging.version import Version

from quality import layout, process, program_owners, ratchet, repository, scanners
from quality.config_allowances import (
    MARKER_ALLOWANCE_HEADING,
    PROCESS_OWNER_CODES,
    PROGRAM_OWNER_HEADING,
    MarkerAllowance,
    MarkerTool,
    ProgramOwner,
)
from quality.config_entries import CONFIG_PATH, delete_entry_fix
from quality.deadline import RunDeadline
from quality.output import SEPARATOR
from quality.report import CannotJudge, Finding, FindingEvent, Note, NoteEvent, RuleResult
from quality.rules import Rule

SECURITY_FAMILY = "S"
PRINT_FAMILY = "T20"
SELECTED_CODES = f"{SECURITY_FAMILY},{PRINT_FAMILY}"
SECRET_SCAN_CODE = "S105"  # a password text at a name is the secret scan's rule `password-literal`
# Exempt in a test: an assert is how a test checks, a password argument there is a fake, a test fixes its own argv, a seeded
# random source is how a test stays deterministic, and an XML document it parses is its own scenario data.
TEST_EXEMPT_CODES = frozenset({"S101", "S106", "S107", "S311", "S314", "S603", "S607"})
PYTHON_SUFFIX = ".py"
ARGUMENT_BYTES_PER_RUN = 100_000  # far below Linux's ARG_MAX, which the argument list shares with the environment
JUDGED_EXIT_CODES = frozenset({0, 1})
SYNTAX_ERROR = "invalid-syntax"
LINT_FAILURE = "Failed to lint"
NOQA_DIRECTIVE = re.compile(r"\s*noqa\b", re.IGNORECASE)
REASONED_NOQA = re.compile(r" ?noqa: (?P<codes>[A-Z]+\d+(?:, [A-Z]+\d+)*) - (?P<reason>[^,]+)", re.ASCII)
OWNER_PREFIX = "# ruff:"
BYTE_ORDER_MARK = "\ufeff"


class LintError(Exception):
    """The rule cannot judge; the message names each file repository-relative."""


class UnparsablePython(LintError):
    """ruff cannot parse a tracked Python file."""


@dataclass(frozen=True)
class PythonFile:
    """A candidate as the repository reader resolved it inside the repository, and its UTF-8 text."""

    path: Path
    text: str


@dataclass(frozen=True)
class RuffFinding:
    """One finding of ruff's report: its file repository-relative, and the line its noqa must stand on."""

    path: str
    code: str
    message: str
    line: int
    noqa_line: int


@dataclass(frozen=True)
class Lint:
    """One ruff run: its findings, the text of every judged file, which of them are test files and which are one-file programs."""

    records: tuple[RuffFinding, ...]
    texts: Mapping[str, str]
    test_files: frozenset[str]
    one_file_programs: frozenset[str]


@dataclass(frozen=True)
class Counted:
    """An allowance with the findings it counts: those of its rule in its file that no exemption or noqa clears."""

    allowance: MarkerAllowance
    records: tuple[RuffFinding, ...]

    def clears(self, today: date) -> bool:
        return not self.allowance.ran_out(today) and len(self.records) <= self.allowance.count


@dataclass(frozen=True)
class ReasonedNoqa:
    codes: frozenset[str]
    reason: str


@dataclass(frozen=True)
class OutputOwner:
    """A file-level `# ruff: noqa: <T20 code>[, ...] - <reason>` on its own line."""

    line: int
    noqa: ReasonedNoqa


def candidates(modes: Mapping[str, str]) -> list[str]:
    """Every tracked regular `.py` file: no link, and nothing inside a gitlink, which the index never lists."""
    return [path for path, mode in modes.items() if mode in process.REGULAR_FILE_MODES and path.endswith(PYTHON_SUFFIX)]


def read_files(root: Path, modes: Mapping[str, str]) -> dict[str, PythonFile]:
    """Every candidate resolved inside the repository and read the way Python reads it, which must be UTF-8 text; one
    the checkout does not hold cannot be judged, so the rules never certify less."""
    files = {}
    for name in candidates(modes):
        try:
            content = repository.read_bytes(root, name)
            if content is None:
                raise LintError(f"cannot read {name}: the checkout does not hold it")
            files[name] = PythonFile(repository.resolve_file(root, name), source_text(name, content))
        except repository.RepositoryFileError as error:
            raise LintError(str(error)) from error
    return files


def source_text(name: str, content: bytes) -> str:
    """The UTF-8 text ruff reads; a file Python reads differently or cannot read is not judged, since ruff would
    lint other code than Python runs."""
    try:
        python_reads = ratchet.python_text(content)
        ruff_reads = content.decode("utf-8")
    except ratchet.PARSE_ERRORS as error:
        raise LintError(f"cannot read {name}: {error}") from error
    translated = ruff_reads.replace("\r\n", "\n").replace("\r", "\n").removeprefix(BYTE_ORDER_MARK)
    if translated != python_reads:
        raise LintError(f"cannot read {name}: its PEP 263 encoding makes Python read other text than UTF-8")
    return ruff_reads


def lint(
    root: Path, modes: Mapping[str, str], target: Version, locate_ruff: Callable[[], str],
    deadline: RunDeadline, log: scanners.ScannerLog = scanners.no_log,
) -> Lint:
    """ruff's one run over every candidate, which both rules judge."""
    files = read_files(root, modes)
    texts = {name: file.text for name, file in files.items()}
    test_files = frozenset(layout.test_import_candidates(modes))
    if not files:
        return Lint((), texts, test_files, frozenset())  # nothing to lint: skip locating ruff and its version check
    paths = {name: file.path for name, file in files.items()}
    records = tuple(_run_ruff(root, paths, target, locate_ruff, deadline, log))
    return Lint(records, texts, test_files, program_owners.one_file_programs(modes, texts, test_files))


def judged(lint: Lint | CannotJudge, judge: Callable[[Lint], RuleResult]) -> RuleResult | CannotJudge:
    """One rule's verdict on the shared run; a run that cannot judge refuses every rule, a judge's own refusal only its rule."""
    if isinstance(lint, CannotJudge):
        return lint
    try:
        return judge(lint)
    except LintError as error:
        return CannotJudge(str(error))


def judge_security(lint: Lint, allowances: Sequence[MarkerAllowance], owners: Sequence[ProgramOwner], today: date) -> RuleResult:
    """The `S` records that stay red: an exempt code in a test file is green, so is one whose noqa_row carries a
    reasoned noqa naming it, and so are S603 and S606 in a file that owns the processes of its program, by entry or as a
    one-file program, each such file standing as one note and each entry that owns nothing as a finding. An allowance of
    `python-security` clears the records of its rule in its file that none of these clears, all of them when there are
    at most its `count` and `today` is no later than its `until`. Findings are sorted by path, line and code; the extent
    counts every file ruff judged."""
    program = program_owners.ProgramOwners(tuple(owners), lint.one_file_programs)
    uncleared, owned = _without_process_owners(program, _uncleared_security(lint))
    counted = [
        Counted(allowance, tuple(record for record in uncleared if (record.path, record.code) == (allowance.path, allowance.rule)))
        for allowance in allowances
        if allowance.tool is MarkerTool.PYTHON_SECURITY
    ]
    counting = {record: entry for entry in counted for record in entry.records}
    findings: list[Finding] = program.unused(program_owners.PROCESS, Rule.PYTHON_SECURITY, owned)
    notes: list[Note] = list(owned.values())
    for record in uncleared:
        entry = counting.get(record)
        if entry is not None and entry.clears(today):
            held = f"until {entry.allowance.until} ({entry.allowance.item})"
            notes.append(Note(record.path, NoteEvent.ALLOWED, SEPARATOR.join((record.code, held, entry.allowance.reason)), record.line))
        else:
            findings.append(_security_finding(record, entry, today))
    findings += [finding for entry in counted if (finding := _entry_finding(entry, today)) is not None]
    return RuleResult(_sorted(findings), len(lint.texts), False, tuple(notes))


def _without_process_owners(program: program_owners.ProgramOwners, records: Sequence[RuffFinding]) -> tuple[list[RuffFinding], dict[str, Note]]:
    """The records no process owner clears, and the note of each file whose owner cleared one."""
    remaining: list[RuffFinding] = []
    owned: dict[str, Note] = {}
    for record in records:
        note = program.note(program_owners.PROCESS, record.path) if record.code in PROCESS_OWNER_CODES else None
        if note is None:
            remaining.append(record)
        else:
            owned[record.path] = note
    return remaining, owned


def _uncleared_security(lint: Lint) -> list[RuffFinding]:
    comments: dict[str, dict[int, str]] = {}
    uncleared = []
    for record in _family(lint, SECURITY_FAMILY):
        if record.path in lint.test_files and record.code in TEST_EXEMPT_CODES:
            continue
        if record.path not in comments:
            comments[record.path] = _line_comments(_comment_tokens(record.path, lint.texts[record.path]))
        if not _cleared_by_noqa(record.code, comments[record.path].get(record.noqa_line, "")):
            uncleared.append(record)
    return uncleared


def judge_print(lint: Lint, owners: Sequence[ProgramOwner]) -> RuleResult:
    """The `T20` records an output owner of their file or a reasoned noqa at noqa_row does not clear, and each owner:
    a note where it clears a finding, a finding where it clears none. The owner of a file is its comment, an entry of
    `owners` or the file itself as a one-file program; the last two clear what the comment and the noqa leave, and an
    entry that clears nothing is a finding. Only a file with a print record or an owner prefix is tokenized."""
    records: dict[str, list[RuffFinding]] = {}
    for record in _family(lint, PRINT_FAMILY):
        records.setdefault(record.path, []).append(record)
    owning = {name for name, text in lint.texts.items() if OWNER_PREFIX in text}
    program = program_owners.ProgramOwners(tuple(owners), lint.one_file_programs)
    findings: list[Finding] = []
    notes: list[Note] = []
    cleared: set[str] = set()
    for name in sorted(records.keys() | owning):
        owner = program.note(program_owners.OUTPUT, name)
        file_findings, file_notes = _judge_prints(name, _comment_tokens(name, lint.texts[name]), records.get(name, []), owner)
        findings += file_findings
        notes += file_notes
        if owner in file_notes:
            cleared.add(name)
    findings += program.unused(program_owners.OUTPUT, Rule.PYTHON_PRINT, cleared)
    return RuleResult(_sorted(findings), len(lint.texts), False, tuple(notes))


def _judge_prints(
    name: str, tokens: Sequence[tokenize.TokenInfo], records: Sequence[RuffFinding], owner: Note | None
) -> tuple[list[Finding], list[Note]]:
    comment_owners = [comment for token in tokens if (comment := _output_owner(token)) is not None]
    owned = {code for comment in comment_owners for code in comment.noqa.codes}
    comments = _line_comments(tokens)
    findings = [
        _print_finding(record)
        for record in records
        if record.code not in owned and not _cleared_by_noqa(record.code, comments.get(record.noqa_line, ""))
    ]
    found = {record.code for record in records}
    notes = [_owner_note(name, comment) for comment in comment_owners if comment.noqa.codes & found]
    if owner is not None and findings:
        findings, notes = [], [*notes, owner]
    findings += [_stale_owner(name, comment) for comment in comment_owners if not comment.noqa.codes & found]
    return findings, notes


def _owner_note(name: str, owner: OutputOwner) -> Note:
    return Note(name, NoteEvent.ALLOWED, SEPARATOR.join(("output owner", owner.noqa.reason.strip())), owner.line)


def _family(lint: Lint, family: str) -> list[RuffFinding]:
    return [record for record in lint.records if record.code.startswith(family)]


def _sorted(findings: list[Finding]) -> list[Finding]:
    return sorted(findings, key=lambda finding: (finding.path, finding.line or 0, finding.fact))


def _comment_tokens(name: str, text: str) -> list[tokenize.TokenInfo]:
    """The comments as Python's tokenizer reads them, so a `#` inside a string is no comment."""
    readline = io.StringIO(text.removeprefix(BYTE_ORDER_MARK), newline=None).readline
    try:
        return [token for token in tokenize.generate_tokens(readline) if token.type == tokenize.COMMENT]
    except (tokenize.TokenError, SyntaxError) as error:
        raise LintError(f"cannot read the comments of {name} ({error})") from error


def _line_comments(tokens: Sequence[tokenize.TokenInfo]) -> dict[int, str]:
    return {token.start[0]: token.string for token in tokens}


def _output_owner(token: tokenize.TokenInfo) -> OutputOwner | None:
    """The owner a comment declares: on its own line, as ruff requires of a file-level directive, the one directive in
    the comment, reasoned, and naming `T20` codes alone."""
    if token.line[: token.start[1]].strip() or not token.string.startswith(OWNER_PREFIX) or "#" in token.string[1:]:
        return None
    noqa = _reasoned_noqa(token.string.removeprefix(OWNER_PREFIX))
    if noqa is None or not all(code.startswith(PRINT_FAMILY) for code in noqa.codes):
        return None
    return OutputOwner(token.start[0], noqa)


def _cleared_by_noqa(code: str, comment: str) -> bool:
    """Whether the comment's one noqa directive is reasoned and names `code`; the reason runs up to the next `#`, holds a
    letter and no comma. ruff reads only the first directive, so a second one, reasoned or bare, keeps the finding red."""
    directives = [segment for segment in comment.split("#")[1:] if NOQA_DIRECTIVE.match(segment)]
    if len(directives) != 1:
        return False
    noqa = _reasoned_noqa(directives[0])
    return noqa is not None and code in noqa.codes


def _reasoned_noqa(directive: str) -> ReasonedNoqa | None:
    """The codes and reason of a reasoned noqa, None when the directive is not one."""
    reasoned = REASONED_NOQA.fullmatch(directive)
    if reasoned is None or not any(character.isalpha() for character in reasoned["reason"]):
        return None
    return ReasonedNoqa(frozenset(reasoned["codes"].split(", ")), reasoned["reason"])


def _security_finding(record: RuffFinding, entry: Counted | None, today: date) -> Finding:
    fact = f"{record.code} {record.message}"
    fix = (
        f"start the process through the program's one process owner, named in {PROGRAM_OWNER_HEADING} of {CONFIG_PATH}"
        if record.code in PROCESS_OWNER_CODES
        else f"remove the cause, or where it is deliberate end line {record.noqa_line} with "
        f"`# noqa: {record.code} - <reason>`, a reason with a letter and no comma"
    )
    if entry is not None:
        allowance = entry.allowance
        if allowance.ran_out(today):
            fact = SEPARATOR.join((fact, f"exception ran out on {allowance.until} ({allowance.item})"))
            fix = f"remove the cause, or write the operator's ruling for a later until on its {MARKER_ALLOWANCE_HEADING} entry in {CONFIG_PATH}"
        else:
            fix = f"remove the cause so that at most {allowance.count} remain, the count of its {MARKER_ALLOWANCE_HEADING} entry in {CONFIG_PATH}"
    return Finding(Rule.PYTHON_SECURITY, record.path, record.line, fact, fix, event=FindingEvent.INSECURE)


def _entry_finding(entry: Counted, today: date) -> Finding | None:
    """The finding about the allowance itself: unused when it counts nothing, can fall when it clears fewer than its count."""
    allowance, found = entry.allowance, len(entry.records)
    where = f"{allowance.rule} in {allowance.path}"
    if not found:
        return Finding(
            Rule.PYTHON_SECURITY, CONFIG_PATH, None, f"{where} matches no finding", delete_entry_fix(MARKER_ALLOWANCE_HEADING),
            event=FindingEvent.UNUSED,
        )
    if entry.clears(today) and found < allowance.count:
        return Finding(
            Rule.PYTHON_SECURITY, CONFIG_PATH, None, f"{where} allows {allowance.count} and has {found}",
            f"lower count to {found} on its {MARKER_ALLOWANCE_HEADING} entry in {CONFIG_PATH}", event=FindingEvent.CAN_FALL,
        )
    return None


def _print_finding(record: RuffFinding) -> Finding:
    return Finding(
        Rule.PYTHON_PRINT, record.path, record.line, f"{record.code} {record.message}",
        f"write through the program's one output owner, named in {PROGRAM_OWNER_HEADING} of {CONFIG_PATH}; a one-file program owns its output",
        event=FindingEvent.PRINT_CALL,
    )


def _stale_owner(name: str, owner: OutputOwner) -> Finding:
    codes = ", ".join(sorted(owner.noqa.codes))
    return Finding(
        Rule.PYTHON_PRINT, name, owner.line, f"declares an output owner for {codes}, but the file has no such finding",
        "delete the line", event=FindingEvent.UNUSED,
    )


def _run_ruff(
    root: Path, paths: Mapping[str, Path], target: Version, locate_ruff: Callable[[], str], deadline: RunDeadline,
    log: scanners.ScannerLog,
) -> list[RuffFinding]:
    """ruff's findings in `paths` (name to resolved path), in batches the argument list holds."""
    binary = str(scanners.pinned_installed(scanners.RUFF, locate_ruff, deadline.run))
    names = _report_names(paths)
    return [
        record
        for batch in _batches(sorted(paths), ARGUMENT_BYTES_PER_RUN)
        for record in read_report(_ruff_report(binary, root, batch, target, deadline, log), names)
    ]


def _report_names(paths: Mapping[str, Path]) -> dict[str, str]:
    """Each resolved path as ruff's report prints it, as UTF-8 with U+FFFD for a byte that is none, to its name; two
    paths printed alike cannot be told apart."""
    names: dict[str, str] = {}
    for name, path in paths.items():
        printed = os.fsencode(path).decode("utf-8", "replace")
        if printed in names:
            raise LintError(f"ruff's report cannot tell {names[printed]} from {name}")
        names[printed] = name
    return names


def _batches(names: Sequence[str], limit: int) -> Iterator[list[str]]:
    batch: list[str] = []
    size = 0
    for name in names:
        length = len(os.fsencode(name)) + 1
        if batch and size + length > limit:
            yield batch
            batch, size = [], 0
        batch.append(name)
        size += length
    yield batch


def _ruff_report(
    binary: str, root: Path, names: Sequence[str], target: Version, deadline: RunDeadline, log: scanners.ScannerLog
) -> str:
    """ruff's JSON report on `names`, run from the repository's resolved top so every warning names a file as the
    repository does; any file ruff fails to lint makes the run untrustworthy, since ruff then reports nothing for it."""
    arguments = [
        "check", "--isolated", "--no-cache", "--ignore-noqa", "--select", SELECTED_CODES,
        "--ignore", SECRET_SCAN_CODE,
        "--target-version", f"py{target.major}{target.minor}", "--output-format", "json", "--", *names,
    ]
    done = _ruff(binary, arguments, Path(os.path.realpath(root)), deadline)
    log(scanners.RUFF, done.returncode, done.stderr)
    if done.returncode not in JUDGED_EXIT_CODES:
        raise LintError(f"ruff exited {done.returncode}{scanners.vetted_tail(done.stderr)}")
    failures = [line for line in done.stderr.splitlines() if LINT_FAILURE in line]
    if failures:
        raise LintError(f"ruff could not lint every file{scanners.vetted_quote(done.stderr, f': {failures[0]}')}")
    return done.stdout


def _ruff(
    binary: str, arguments: list[str], cwd: Path | None, deadline: RunDeadline
) -> subprocess.CompletedProcess[str]:
    try:
        return deadline.run([binary, *arguments], cwd=cwd)
    except process.ProcessError as error:
        raise LintError(str(error)) from error


def read_report(report: str, names: Mapping[str, str]) -> list[RuffFinding]:
    """ruff's JSON report, each file named through `names` (ruff's resolved path to the repository-relative name)."""
    try:
        entries = json.loads(report)
    except (ValueError, RecursionError) as error:
        raise LintError(f"ruff printed a report quality cannot read ({error})") from error
    if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
        raise LintError("ruff printed a report quality cannot read (not a list of records)")
    unparsable = sorted({_name(entry, names) for entry in entries if entry.get("code") == SYNTAX_ERROR})
    if unparsable:
        raise UnparsablePython(f"ruff cannot parse {', '.join(unparsable)}")
    return [_record(entry, names) for entry in entries]


def _record(entry: dict, names: Mapping[str, str]) -> RuffFinding:
    location = entry.get("location")
    row = location.get("row") if isinstance(location, dict) else None
    code, message, noqa_row = entry.get("code"), entry.get("message"), entry.get("noqa_row")
    selected = isinstance(code, str) and code.startswith((SECURITY_FAMILY, PRINT_FAMILY))
    if not (selected and isinstance(message, str) and _is_line(row) and _is_line(noqa_row)):
        raise LintError(f"ruff printed a record quality cannot read in its report on {_name(entry, names)}")
    return RuffFinding(_name(entry, names), code, message, row, noqa_row)


def _is_line(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _name(entry: dict, names: Mapping[str, str]) -> str:
    filename = entry.get("filename")
    if not isinstance(filename, str) or filename not in names:
        raise LintError("ruff reported a file quality did not give it")
    return names[filename]
