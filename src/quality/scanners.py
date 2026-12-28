import hashlib
import json
import os
import re
import shutil
from collections.abc import Callable, Container, Iterable, Mapping
from dataclasses import dataclass
from functools import cache, partial
from pathlib import Path, PurePosixPath

from quality import DISTRIBUTION, checkout, installation, process
from quality.config import SECRETS_ALLOW, Allowance, secret_allowance_entry
from quality.config_entries import CONFIG_PATH, entry_name
from quality.deadline import RunDeadline
from quality.output import SEPARATOR, counted
from quality.report import (
    CannotJudge,
    Choice,
    Command,
    Example,
    Finding,
    FindingEvent,
    Instruction,
    Note,
    NoteEvent,
    OneOf,
    RuleResult,
    ScannerRun,
    printable,
    shell_word,
)
from quality.repository import parse_toml
from quality.rules import Rule

GITLEAKS = "gitleaks"
CLEAN_EXIT = 0
SECRET_FIX_LABEL = f"rotate it; if it is no secret, allow it in {CONFIG_PATH} with a reason"
COMMIT_COUNT_FAILURE = "cannot count the commits gitleaks scans"
GITLEAKS_LEAKS_FOUND = 7  # gitleaks exits 1 on its own errors too, so leaks get a code of their own
GITLEAKS_REPORT_NAME = "report.json"
LEAK_FIELDS = ("File", "StartLine", "RuleID", "Commit", "Secret")
DIRECTORY_LEAK_FIELDS = LEAK_FIELDS[:3]
RULE_ID = re.compile(r"[a-z0-9-]+")  # gitleaks' own rule ids; the one field of a redacted report a value could still reach stdout through
ACTIONLINT = "actionlint"
ZIZMOR = "zizmor"
OSV_SCANNER = "osv-scanner"
ACTIONLINT_FINDINGS = 1
ZIZMOR_FINDINGS = range(10, 15)  # zizmor encodes the worst severity in 10..14
RUFF = "ruff"
VERSION_ARGUMENTS = {GITLEAKS: ["version"], ACTIONLINT: ["-version"], ZIZMOR: ["--version"], OSV_SCANNER: ["--version"], RUFF: ["--version"]}
GIT_FLOOR = (2, 41)  # GIT_ATTR_SOURCE, which hides the repository's attributes from the scan, arrived in 2.41
MANIFEST_DIRECTORY = Path(__file__).with_name("mise")
MANIFEST_FILE = "mise.toml"
MISE = "mise"
MISE_INSTALLATION_PAGE = "https://mise.jdx.dev/installing-mise.html"
MISE_CEILING_VARIABLE = "MISE_CEILING_PATHS"
ACTIONLINT_CONFIG = Path(__file__).with_name("actionlint.yaml")
ZIZMOR_CONFIG = Path(__file__).with_name("zizmor.yml")
GITLEAKS_CONFIG = Path(__file__).with_name("gitleaks.toml")
TREE_TAG = "tree"  # a rule of quality's own config with this tag judges a tree and never history
VET_TIMEOUT_SECONDS = 30  # a stalled gitleaks withholds the text and holds no refusal up
# gitleaks answers clean for a text whose first bytes read as a binary type, so a text never opens with a scanner's bytes.
VET_OPENING = "scanner stderr\n"
NOT_CLEARED = "not cleared by gitleaks"
GITLEAKS_FAILED = "a failing gitleaks is never quoted"

type ScannerLog = Callable[[str, int, str], None]


def no_log(_scanner: str, _exit_code: int, _stderr: str) -> None:
    """A run nobody asked to see: nothing is kept and no vet starts."""


REINSTALL = OneOf(
    "reinstall quality with its dependencies",
    (
        Choice("uv sync --locked --reinstall", "in quality's checkout"),
        Choice(f"uv tool upgrade --reinstall {DISTRIBUTION}", "for a tool install"),
    ),
)


class ScannerError(process.ProcessError):
    """A scanner's output cannot be trusted; this is never a clean result."""


@dataclass(frozen=True)
class PinnedTool:
    """A scanner as the manifest pins it: mise's tool key and the exact version."""

    key: str
    version: str

    @property
    def name(self) -> str:
        """The scanner name, the last part of mise's key."""
        return self.key.rsplit("/", 1)[-1]


def pinned_tools() -> tuple[PinnedTool, ...]:
    """Every tool of the manifest."""
    tools = parse_toml((MANIFEST_DIRECTORY / MANIFEST_FILE).read_text(encoding="utf-8"))["tools"]
    return tuple(PinnedTool(key, version) for key, version in tools.items())


def pinned_tool(name: str) -> PinnedTool:
    (tool,) = (tool for tool in pinned_tools() if tool.name == name)
    return tool


def install_command() -> str:
    """The command that installs quality's scanners from its manifest and lock, as one line to copy."""
    directory = str(MANIFEST_DIRECTORY)
    return f"mise --cd {shell_word(directory) or printable(directory)} install --locked"


def located(name: str, run: process.Run) -> Path:
    """The executable of scanner `name` that mise installed from quality's manifest, at exactly the pinned version.

    mise is asked in the manifest directory under a ceiling at the real path of its parent (mise matches the ceiling
    against its canonical working directory), so no mise config of the scanned repository takes part; mise itself is
    found on PATH, and a scanner never is.
    """
    tool = pinned_tool(name)
    install = Command(install_command())
    if shutil.which(MISE) is None:
        raise CannotJudge("mise is not installed", (Instruction(f"install mise: {MISE_INSTALLATION_PAGE}"), install))
    try:
        asked = run(
            [MISE, "--cd", str(MANIFEST_DIRECTORY), "which", name, "--tool", f"{tool.key}@{tool.version}"],
            env=os.environ | {MISE_CEILING_VARIABLE: str(MANIFEST_DIRECTORY.resolve().parent)},
            cwd=MANIFEST_DIRECTORY,
            timeout=process.VERSION_TIMEOUT_SECONDS,
        )
    except process.ProcessError as error:
        raise CannotJudge(str(error), (install,)) from error
    if asked.returncode != 0:
        raise CannotJudge(f"mise could not locate {name} {tool.version}", (install,))
    answer = Path((asked.stdout.splitlines() or [""])[0])
    if not (answer.is_absolute() and answer.is_file()):
        raise CannotJudge(f"mise which printed no {name} executable", (install,))
    try:
        verify_version(answer, name, tool.version, run)
    except process.ProcessError as error:
        raise CannotJudge(str(error), (install,)) from error
    return answer


@dataclass(frozen=True)
class _Scanner[T]:
    name: str
    finding_exits: range | tuple[int, ...]
    read_finding: Callable[[object], T]
    arguments: tuple[str, ...] = ()


# The tracked paths of a tree, read from its modes, that `test-import` judges as a project's tests. The caller above
# `layout` owns that boundary and passes it in.
TestFiles = Callable[[Mapping[str, str]], Iterable[str]]


@dataclass(frozen=True)
class SecretScan:
    """The leaks gitleaks reported that no allowance covers, the notes for the allowed ones, and the notes for the entries
    no leak used, which only a scan of the whole history may report."""

    findings: list[Finding]
    notes: tuple[Note, ...]
    unused: tuple[Note, ...]


def prepare_gitleaks(run: process.Run) -> Path:
    """The pinned gitleaks binary, once it and the git floor are known to hold."""
    binary = located(GITLEAKS, run)
    require_git_floor()
    return binary


def scan_secrets(
    root: Path, allowances: dict[Allowance, str], test_files: TestFiles, deadline: RunDeadline, log: ScannerLog = no_log
) -> RuleResult:
    deadline.ensure_time_left()
    binary = prepare_gitleaks(deadline.run)
    with process.scratch_directory() as scratch:
        git_environment = process.attribute_free_git_environment(scratch / "home")
        # gitleaks also reads <source>/.gitleaksignore, so it scans a mirror clone (bare), which has no work tree to
        # read it from. The verdict judges the history reachable from the scanned HEAD only: the mirror also brings
        # other branches, which are not this verdict's.
        source = scratch / "source"
        process.git(["clone", "--mirror", "--quiet", "--template=", str(root.resolve()), str(source)],
            f"cannot clone {root} for the {GITLEAKS} scan", git_environment)
        head = process.unborn_aware_head_commit(source, git_environment)
        if head is None:
            raise ScannerError(f"cannot resolve HEAD of {source}: it has no commit")
        commits = process.git(["-C", str(source), "rev-list", "--count", head, "--"], COMMIT_COUNT_FAILURE, git_environment).strip()
        if not (commits.isascii() and commits.isdigit()):
            raise ScannerError(f"{COMMIT_COUNT_FAILURE}: git printed no number")
        history = run_gitleaks(binary, scratch, git_environment, source, [f"--log-opts={head}"], deadline, log)
        leaks = [leak for leak in history if leak.allowance.rule not in tree_rules()]
        tree = _head_tree_leaks(binary, scratch, git_environment, source, head, test_files, deadline, log)
        scan = split_by_allowance([*leaks, *tree], allowances)
        return RuleResult(scan.findings, int(commits), False, (*scan.notes, *scan.unused))


@cache
def tree_rules() -> frozenset[str]:
    """The ids of the rules quality's own gitleaks config tags `tree`. The report's tags are never read: a rule of
    gitleaks' defaults that gets the same tag after a pin move must stay a rule of the history."""
    rules = parse_toml(GITLEAKS_CONFIG.read_text(encoding="utf-8")).get("rules", [])
    return frozenset(rule["id"] for rule in rules if TREE_TAG in rule.get("tags", []))


def _head_tree_leaks(
    binary: Path, scratch: Path, git_environment: dict[str, str], source: Path, head: str, test_files: TestFiles,
    deadline: RunDeadline, log: ScannerLog,
) -> list[Finding]:
    """What the tree-tagged rules find in the tree of `head`. A scratch repository with no commit and that tree as its
    index makes gitleaks read every file as an addition, so a finding has its real path and no commit."""
    tree = process.git(["-C", str(source), "rev-parse", "--verify", f"{head}^{{tree}}"], f"cannot resolve the tree of {head}", git_environment).strip()
    repository = scratch_repository(scratch / "tree", source / "objects", None, tree, git_environment)
    leaks = run_gitleaks(binary, scratch, git_environment, repository, ["--pre-commit", "--staged"], deadline, log)
    kept = [leak for leak in leaks if leak.allowance.rule in tree_rules()]
    return without_tree_findings_in_tests(kept, tree_modes(repository, tree, git_environment), test_files)


def scratch_repository(
    destination: Path, object_store: Path, head: str | None, tree: str, git_environment: dict[str, str]
) -> Path:
    """A repository at `destination` that borrows only the objects of `object_store`, with HEAD at `head` (none for an
    unborn one) and `tree` as its index, so nothing of the repository it came from can change what gitleaks reads."""
    def git(*arguments: str) -> None:
        process.git(["-C", str(destination), *arguments], f"git {arguments[0]} failed in the scratch repository", git_environment)

    process.git(["init", "--quiet", "--template=", str(destination)], "cannot create the scratch repository", git_environment)
    alternates = destination / ".git" / "objects" / "info" / "alternates"
    alternates.parent.mkdir(parents=True, exist_ok=True)
    alternates.write_text(f"{object_store}\n", encoding="utf-8")
    if head is not None:
        git("update-ref", "HEAD", head)
    git("read-tree", tree)
    return destination


def tree_modes(repository: Path, tree: str, git_environment: dict[str, str]) -> dict[str, str]:
    """Each path of `tree` with its mode, read under `git_environment`: the modes of the tree gitleaks scans, never
    those of an index the caller's environment names."""
    listing = process.git(["-C", str(repository), "ls-tree", "-r", "-z", "--end-of-options", tree], "cannot list the scanned tree", git_environment, encoding=None)
    try:
        return checkout.modes_of_listing(listing)
    except ValueError:
        raise ScannerError("cannot read the scanned tree: git ls-tree printed a record quality cannot read") from None


def without_tree_findings_in_tests(leaks: list[Finding], modes: Mapping[str, str], test_files: TestFiles) -> list[Finding]:
    """`leaks` without the findings of a tree-tagged rule in a file `test-import` judges; every other rule's finding in
    such a file stays."""
    tests = frozenset(test_files(modes))
    return [leak for leak in leaks if not (leak.allowance.rule in tree_rules() and leak.path in tests)]


def _judging_arguments(scratch: Path, report: Path) -> list[str]:
    """How gitleaks judges for quality in every run: the gate's own config, and no ignore file or inline
    "gitleaks:allow" from what it reads, because only an allowance in quality/config.toml allows a finding."""
    return [
        "--config", str(GITLEAKS_CONFIG), "--gitleaks-ignore-path", str(scratch), "--ignore-gitleaks-allow",
        "--exit-code", str(GITLEAKS_LEAKS_FOUND), "--report-format", "json", "--report-path", str(report),
    ]


def run_gitleaks(
    binary: Path, scratch: Path, git_environment: dict[str, str], source: Path, scope: list[str],
    deadline: RunDeadline, log: ScannerLog = no_log,
) -> list[Finding]:
    # No --redact: the report must carry Secret to be hashed. It lives only in the 0700 scratch directory.
    report = scratch / GITLEAKS_REPORT_NAME
    command = [str(binary), "git", "--no-banner", "--no-color", *scope, *_judging_arguments(scratch, report), "--", str(source)]
    scan = deadline.run_in_own_group(command, git_environment)
    log(GITLEAKS, scan.returncode, scan.stderr)
    leaks = _reported_leaks(GITLEAKS_SCANNER, report, scan.returncode)
    report.unlink()
    return leaks


def _reported_leaks[T](scanner: _Scanner[T], report: Path, exit_code: int) -> list[T]:
    # gitleaks' stderr may echo what it scanned, so no refusal quotes it.
    if not report.is_file():
        raise ScannerError(f"{GITLEAKS} exited {exit_code} without writing its report")
    return scanner_findings(scanner, _read_report(report), exit_code)


@dataclass(frozen=True)
class DirectoryLeak:
    """A leak of a redacted `dir` report: the three fields quality reads, and no value."""

    file: str
    line: int | None
    rule: str


def scan_directory(binary: Path, scratch: Path, source: str, deadline: RunDeadline, log: ScannerLog) -> list[DirectoryLeak]:
    """The leaks gitleaks reports for the folder `source` below `scratch`, where it stands: `dir` with several paths scans
    its working directory, and gitleaks reads `.gitleaksignore` from there, so `scratch` holds only what quality put in
    it. `--redact` keeps every value out of the report, and a handed file has no allowance to hash one by."""
    report = scratch / GITLEAKS_REPORT_NAME
    command = [str(binary), "dir", "--no-banner", "--no-color", "--redact", *_judging_arguments(scratch, report), "--", source]
    scan = deadline.run(command, cwd=scratch)
    log(GITLEAKS, scan.returncode, scan.stderr)
    leaks = _reported_leaks(GITLEAKS_DIRECTORY_SCANNER, report, scan.returncode)
    report.unlink()
    return leaks


# A terminal code can stand against a value without the word boundary gitleaks' rules need, and `printable` leaves the rest of it, so no scan can clear such a text.
TERMINAL_CODE_OPENERS = frozenset(chr(code) for code in (0x1B, *range(0x80, 0xA0)))


def _stderr_lines(stderr: str) -> list[str]:
    """A scanner's stderr as it wrote its lines: split on the newline alone, so `printable` still sees every other separator."""
    return stderr.removesuffix("\n").split("\n") if stderr else []


def _cleared_by_gitleaks(text: str) -> bool:
    """Whether quality's secret scan finds nothing in `text`, under the rules it judges a repository by; anything but
    that clean answer is no."""
    if not TERMINAL_CODE_OPENERS.isdisjoint(text):
        return False
    try:
        binary = located(GITLEAKS, process.run)
        with process.scratch_directory() as scratch:
            report = scratch / GITLEAKS_REPORT_NAME
            # cwd: gitleaks reads .gitleaksignore from the folder it stands in, whatever --gitleaks-ignore-path names.
            vet = process.run(
                [str(binary), "stdin", "--no-banner", "--no-color", "--log-level", "error", "--redact", *_judging_arguments(scratch, report)],
                cwd=scratch, timeout=VET_TIMEOUT_SECONDS, input_text=f"{VET_OPENING}{text}",
            )
            return not scanner_findings(GITLEAKS_SCANNER, _read_report(report), vet.returncode)
    except (CannotJudge, process.ProcessError, OSError):
        return False


def vetted_quote(stderr: str, quote: str) -> str:
    """`quote`, the part of `stderr` a fact would print, once gitleaks has cleared all of `stderr`, else how many lines
    are withheld. All of it, so no line leaves unseen and a key across lines stays whole; no quote starts no process."""
    if not quote or _cleared_by_gitleaks(stderr):
        return quote
    return f"{SEPARATOR}{_withheld(_stderr_lines(stderr), NOT_CLEARED)}"


def _withheld(lines: list[str], reason: str) -> str:
    return SEPARATOR.join((f"{counted(len(lines), 'stderr line')} withheld", reason))


def scanner_run(scanner: str, exit_code: int, stderr: str) -> ScannerRun:
    """A scanner's exit and its stderr as it wrote it, once gitleaks has cleared all of it. A gitleaks that failed
    relays git's stderr line by line, where a value cut across lines passes any vet, so it is counted unread."""
    lines = _stderr_lines(stderr)
    if lines and scanner == GITLEAKS and exit_code not in (CLEAN_EXIT, GITLEAKS_LEAKS_FOUND):
        return ScannerRun(scanner, exit_code, (), _withheld(lines, GITLEAKS_FAILED))
    if not lines or _cleared_by_gitleaks(stderr):
        return ScannerRun(scanner, exit_code, tuple(lines))
    return ScannerRun(scanner, exit_code, (), _withheld(lines, NOT_CLEARED))


def keep_run(runs: list[ScannerRun], scanner: str, exit_code: int, stderr: str) -> None:
    runs.append(scanner_run(scanner, exit_code, stderr))


def run_log(verbose: bool) -> tuple[list[ScannerRun], ScannerLog]:
    """Where a command's scanner runs go: a list under `-v`; without it no run is read, so nothing is kept and no vet starts."""
    runs: list[ScannerRun] = []
    return runs, (partial(keep_run, runs) if verbose else no_log)


def vetted_tail(stderr: str) -> str:
    return vetted_quote(stderr, process.stderr_tail(stderr))


def _read_report(report: Path) -> str:
    # Never format the caught error: a decode error carries the unredacted bytes.
    try:
        return report.read_bytes().decode("utf-8")
    except OSError as error:
        raise ScannerError(f"cannot read the {GITLEAKS} report: {type(error).__name__}") from None
    except UnicodeDecodeError as error:
        raise ScannerError(f"cannot read the {GITLEAKS} report: not UTF-8 at byte {error.start}") from None


def split_by_allowance(leaks: list[Finding], allowances: dict[Allowance, str]) -> SecretScan:
    used = {leak.allowance for leak in leaks}
    allowed = [
        Note(leak.path, NoteEvent.ALLOWED, f"{leak.allowance.rule}{SEPARATOR}{allowances[leak.allowance]}", leak.line)
        for leak in leaks if leak.allowance in allowances
    ]
    unused = [
        Note(CONFIG_PATH, NoteEvent.UNUSED, SEPARATOR.join((f"{entry_name(SECRETS_ALLOW, place)} matches no secret", f"{entry.rule} in {entry.file}")))
        for place, entry in enumerate(allowances, start=1) if entry not in used
    ]
    return SecretScan([leak for leak in leaks if leak.allowance not in allowances], tuple(allowed), tuple(unused))


def require_git_floor() -> None:
    unreadable = "cannot read the git version"
    version = process.parse_git_version(process.git(["--version"], unreadable))
    if version is None:
        raise ScannerError(unreadable)
    if tuple(int(part) for part in version.split("."))[:2] < GIT_FLOOR:
        required = ".".join(map(str, GIT_FLOOR))
        raise ScannerError(
            f"git {version} cannot hide .gitattributes from the {GITLEAKS} scan, it needs git {required}"
        )


def verify_version(binary: Path, scanner_name: str, pinned: str, run: process.Run) -> None:
    asked = run([str(binary), *VERSION_ARGUMENTS[scanner_name]], timeout=process.VERSION_TIMEOUT_SECONDS)
    if asked.returncode != 0:
        # The vet is gitleaks itself, and no refusal quotes gitleaks' stderr.
        said = "" if scanner_name == GITLEAKS else vetted_tail(asked.stderr)
        raise ScannerError(f"{scanner_name} version exited {asked.returncode}{said}")
    reported = (asked.stdout.strip().splitlines() or [""])[0].split(" ")[-1]  # "zizmor 1.2.3", or just "1.2.3"
    if not reported:
        raise ScannerError(f"{scanner_name} reports no version, the release pins {pinned}")
    if reported != pinned:
        raise ScannerError(f"{scanner_name} {reported} found, the release pins {pinned}")


def _leak_fields(entry: object, names: tuple[str, ...]) -> tuple[object, ...]:
    try:
        return tuple(entry[name] for name in names)
    except (KeyError, TypeError) as error:
        raise ScannerError(f"cannot read the {GITLEAKS} report: {error!r}") from error


def _read_leak(entry: object) -> tuple[str, int, str, str, str]:
    path, line, rule, commit, secret = _leak_fields(entry, LEAK_FIELDS)
    if not (isinstance(path, str) and isinstance(line, int) and isinstance(rule, str) and isinstance(commit, str)
            and isinstance(secret, str)):
        raise ScannerError(f"a {GITLEAKS} leak has fields of the wrong type")
    return path, line, rule, commit, secret


def _leak_finding(entry: object) -> Finding:
    path, line, rule, commit, secret = _read_leak(entry)
    allowance = Allowance(rule, path, hashlib.sha256(secret.encode("utf-8")).hexdigest())
    where = (f"commit {commit[:8]}",) if commit else ()
    fix = Example(SECRET_FIX_LABEL, secret_allowance_entry(allowance))
    return Finding(Rule.LEAK, path, _leak_line(line), leak_fact(rule, *where), fix, allowance, event=FindingEvent.SECRET)


def _leak_line(line: int) -> int | None:
    """A rule that reads only a file's name reports line 0, which is no line."""
    return line or None


def leak_fact(rule: str, *where: str) -> str:
    """What a secret's row says of it: the rule that found it, where, and that its value is never shown."""
    return SEPARATOR.join((f"{GITLEAKS} rule {rule}", *where, "value not shown"))


def _directory_leak(entry: object) -> DirectoryLeak:
    path, line, rule = _leak_fields(entry, DIRECTORY_LEAK_FIELDS)
    if not (isinstance(path, str) and isinstance(line, int) and isinstance(rule, str)):
        raise ScannerError(f"a {GITLEAKS} leak has fields of the wrong type")
    if RULE_ID.fullmatch(rule) is None:
        raise ScannerError(f"a {GITLEAKS} leak has a rule id of the wrong form")
    return DirectoryLeak(path, _leak_line(line), rule)


GITLEAKS_SCANNER = _Scanner(GITLEAKS, (GITLEAKS_LEAKS_FOUND,), _leak_finding)
GITLEAKS_DIRECTORY_SCANNER = _Scanner(GITLEAKS, (GITLEAKS_LEAKS_FOUND,), _directory_leak)


def pinned_installed(name: str, locate: Callable[[], str], run: process.Run) -> Path:
    """The executable of quality's own installation for `name`, at the version quality's metadata pins."""
    try:
        executable = Path(locate())
        pinned = installation.required_version(name)
    except FileNotFoundError as error:
        raise CannotJudge(f"quality's installation holds no {name}", (REINSTALL,)) from error
    except installation.UnpinnedDependency as error:
        raise CannotJudge(str(error)) from error
    try:
        verify_version(executable, name, pinned, run)
    except process.ProcessError as error:
        raise CannotJudge(str(error), (REINSTALL,)) from error
    return executable


def scan_workflows(
    root: Path, rule: Rule, workflows: list[str], locate_zizmor: Callable[[], str],
    deadline: RunDeadline, log: ScannerLog = no_log,
) -> list[Finding]:
    """The findings of the one scanner that judges `rule`; nothing to scan needs no scanner."""
    if not workflows:
        return []
    scanner = WORKFLOW_SCANNERS[rule]
    if scanner.name == ZIZMOR:
        binary = pinned_installed(ZIZMOR, locate_zizmor, deadline.run)
    else:
        binary = located(scanner.name, deadline.run)
    scan = deadline.run([str(binary), *scanner.arguments, *workflows], cwd=root)
    log(scanner.name, scan.returncode, scan.stderr)
    return scanner_findings(scanner, scan.stdout, scan.returncode, scan.stderr)


def check_secrets(
    root: Path, allowances: dict[Allowance, str], test_files: TestFiles, deadline: RunDeadline, log: ScannerLog
) -> RuleResult:
    try:
        return scan_secrets(root, allowances, test_files, deadline, log)
    except process.ProcessError as error:
        raise CannotJudge(str(error)) from error


def check_workflows(
    root: Path, rule: Rule, tracked: list[str], locate_zizmor: Callable[[], str],
    deadline: RunDeadline, log: ScannerLog,
) -> RuleResult:
    workflows = checkout.on_disk(root, [name for name in tracked if checkout.is_workflow(PurePosixPath(name))])
    judged = workflows
    if rule is Rule.WORKFLOW_SECURITY:
        judged = [*workflows, *checkout.on_disk(root, [name for name in tracked if checkout.is_action(PurePosixPath(name))])]
    try:
        return RuleResult(scan_workflows(root, rule, judged, locate_zizmor, deadline, log), len(workflows), False)
    except process.ProcessError as error:
        raise CannotJudge(str(error)) from error


def agreeing_report[R](
    name: str, finding_exits: Container[int], exit_code: int, stderr: str,
    read_report: Callable[[], R], count_findings: Callable[[R], int],
) -> R:
    """The scanner's report, refused unless its exit is clean or findings and the report agrees with it."""
    if exit_code != CLEAN_EXIT and exit_code not in finding_exits:
        raise ScannerError(f"{name} exited {exit_code}, neither 'clean' nor 'findings'{vetted_tail(stderr)}")
    report = read_report()
    if bool(count_findings(report)) != (exit_code != CLEAN_EXIT):
        raise ScannerError(f"{name} exited {exit_code} but its report holds {count_findings(report)} finding(s)")
    return report


def _report_entries(name: str, report_text: str) -> list[object]:
    try:
        entries = json.loads(report_text)
    except ValueError as error:
        raise ScannerError(f"cannot read the {name} report: {error!r}") from error
    if not isinstance(entries, list):
        raise ScannerError(f"the {name} report is not a list of findings")
    return entries


def scanner_findings[T](scanner: _Scanner[T], report_text: str, exit_code: int, stderr: str = "") -> list[T]:
    entries = agreeing_report(
        scanner.name, scanner.finding_exits, exit_code, stderr,
        partial(_report_entries, scanner.name, report_text), len,
    )
    return [scanner.read_finding(entry) for entry in entries]


WORKFLOW_LINT_FIX = "correct the workflow as the message says"


def actionlint_finding(entry: object) -> Finding:
    try:
        message, path, line = entry["message"], entry["filepath"], entry["line"]
    except (KeyError, TypeError) as error:
        raise ScannerError(f"cannot read the {ACTIONLINT} report: {error!r}") from error
    if not (isinstance(message, str) and isinstance(path, str) and isinstance(line, int)):
        raise ScannerError(f"an {ACTIONLINT} finding has fields of the wrong type")
    return Finding(Rule.WORKFLOW_LINT, path, line, ACTIONLINT, WORKFLOW_LINT_FIX, detail=(message,), event=FindingEvent.INVALID)


def zizmor_finding(entry: object) -> Finding:
    try:
        rule, description, url = entry["ident"], entry["desc"], entry["url"]
        primary = next(place for place in entry["locations"] if place["symbolic"]["kind"] == "Primary")
        path = primary["symbolic"]["key"]["Local"]["verbatim_path"]
        row = primary["concrete"]["location"]["start_point"]["row"]
    except (KeyError, TypeError, StopIteration) as error:
        raise ScannerError(f"cannot read the {ZIZMOR} report: {error!r}") from error
    if not (isinstance(rule, str) and isinstance(description, str) and isinstance(url, str)
            and isinstance(path, str) and isinstance(row, int)):
        raise ScannerError(f"a {ZIZMOR} finding has fields of the wrong type")
    return Finding(
        Rule.WORKFLOW_SECURITY, path, row + 1, SEPARATOR.join((f"{ZIZMOR} {rule}", description)), f"see {url}", event=FindingEvent.INSECURE
    )


WORKFLOW_SCANNERS = {
    # No shellcheck or pyflakes: actionlint would run whichever it finds on PATH, an unpinned scanner in the verdict.
    Rule.WORKFLOW_LINT: _Scanner(
        name=ACTIONLINT, finding_exits=(ACTIONLINT_FINDINGS,), read_finding=actionlint_finding,
        arguments=("-config-file", str(ACTIONLINT_CONFIG), "-shellcheck=", "-pyflakes=", "-format", "{{json .}}"),
    ),
    # The tool's config and no ignore comments: what the scanned repository says never silences a finding.
    Rule.WORKFLOW_SECURITY: _Scanner(
        name=ZIZMOR, finding_exits=ZIZMOR_FINDINGS, read_finding=zizmor_finding,
        arguments=(
            "--config", str(ZIZMOR_CONFIG), "--no-ignores",
            "--format", "json", "--offline", "--strict-collection", "--no-progress", "--",
        ),
    ),
}
