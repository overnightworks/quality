import argparse
import os
import re
import sys
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from functools import partial
from pathlib import Path
from typing import NoReturn, TextIO

from quality import (
    __version__,
    baseline_file,
    branch_loosenings,
    cli_help,
    fleet,
    fleet_twins,
    fleet_twins_format,
    handed_files,
    installation,
    pin,
    process,
    ratchet,
    scanners,
    sonar,
    sonar_properties,
    sonar_scanner,
    staged,
    web,
)
from quality.check import (
    DRY_RUN_COMMAND,
    DRY_RUN_WORD,
    FIX_RUN_COMMAND,
    AreaReport,
    AreaVerdict,
    CheckResult,
    DryRun,
    Fix,
    Measurement,
    Outcome,
    Running,
    judge_repository,
    judge_staged_change,
)
from quality.checkout import COMMIT_SHA, DEFAULT_BRANCH, OutsideWorkTree
from quality.config_entries import REPOSITORY_NAME
from quality.gate_calls import gate_pin
from quality.gate_switch import RESTORE_COMMAND, run_restore
from quality.gh import GhRunner, run_gh
from quality.merge import HEAD_OPTION, RemoteFor, github_remote, run_merge
from quality.output import (
    SEPARATOR,
    Channel,
    Channels,
    ExitCode,
    Glyph,
    LiveLine,
    Row,
    SubLine,
    Verdict,
    counted,
    live_line,
    open_channels,
    set_up_streams,
    write_findings_and_notes,
    write_help,
    write_pair,
    write_rows,
    write_scanner_runs,
    write_verdict,
)
from quality.report import (
    CannotJudge,
    Command,
    Extent,
    Instruction,
    NoteEvent,
    StagedExtent,
    Step,
    TwinExtent,
    printable,
)
from quality.rules import Area, Rule
from quality.sonar import Transport, fetch_json
from quality.verdict import MERGE_COMMAND, PageFetcher, github_fetcher, run_verdict
from quality.web import Sleep

CHECK_EXIT = {
    Outcome.CLEAN: ExitCode.YES,
    Outcome.MEASURED_ONLY: ExitCode.YES,
    Outcome.WOULD_CHANGE: ExitCode.NO,
    Outcome.FINDINGS: ExitCode.NO,
    Outcome.UNPARSABLE: ExitCode.COULD_NOT_ANSWER,
    Outcome.CANNOT_JUDGE: ExitCode.COULD_NOT_ANSWER,
}


INSTALLED_RUFF = partial(installation.installed_executable, scanners.RUFF)
INSTALLED_ZIZMOR = partial(installation.installed_executable, scanners.ZIZMOR)


@dataclass(frozen=True)
class DoorPorts:
    """What the doors judge with: the installed scanners' locators, check's release that judges, the running
    installation the merge door judges as and the re-execution into another release."""

    locate_ruff: Callable[[], str] = INSTALLED_RUFF
    locate_zizmor: Callable[[], str] = INSTALLED_ZIZMOR
    judging: Callable[[Path, str, bool, Mapping[str, str]], pin.JudgingRelease | pin.Reexecution] = pin.judge_here
    running: Callable[[], pin.RunningQuality] = pin.this_installation
    reexecute: Callable[[pin.Reexecution, str, Sequence[str], Mapping[str, str], LiveLine, Callable[[], float]], NoReturn] = pin.reexecute


def read_standard_input() -> bytes:
    return sys.stdin.buffer.read()


def main(
    argv: list[str] | None = None,
    fetcher_for: Callable[[str], PageFetcher] = github_fetcher,
    release_tags: fleet.TagReader = fleet.read_release_tags,
    fetch_listing: fleet.ListingFetch = web.fetch,
    transport: Transport = fetch_json,
    sleep: Sleep = time.sleep,
    gh: GhRunner = run_gh,
    remote_for: RemoteFor = github_remote,
    ports: DoorPorts | None = None,
    clock: Callable[[], float] = time.monotonic,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    environment: Mapping[str, str] = os.environ,
    stdin: Callable[[], bytes] = read_standard_input,
) -> int:
    channels = open_channels(environment)
    try:
        arguments = read_invocation(argv)
    except VersionAsked:
        write_help(version_line(Path(".")))
        return ExitCode.YES
    except CannotJudge as refusal:
        write_pair(refusal.reason.fact, refusal.reason.next_steps, channels.err)
        return ExitCode.COULD_NOT_ANSWER

    ports = ports or DoorPorts()
    words = sys.argv[1:] if argv is None else argv
    reexecute = partial(ports.reexecute, words=words, environment=environment, live=live_line(channels.err), monotonic=clock)
    if arguments.command == "merge":
        return run_merge(
            arguments.pull_request.repository,
            arguments.pull_request.number,
            head=arguments.head,
            dry_run=arguments.dry_run,
            gh=gh,
            transport=transport,
            now=now,
            environment=environment,
            clock=clock,
            channels=channels,
            judging=partial(pin.judging_of, door=MERGE_COMMAND, environment=environment, running=ports.running(), reexecute=reexecute),
            remote_for=remote_for,
        )
    if arguments.command == "restore-gate":
        return run_restore(arguments.repository, gh, channels)
    if arguments.command == "secrets":
        return handed_files.run_secrets(arguments.verbose, stdin, clock, channels)
    if arguments.command == "verdict":
        return run_verdict(fetcher_for, sleep, clock, channels, environment)
    if arguments.command == "loosenings":
        return _run_loosenings_door(ports, reexecute, environment, clock, channels)
    if arguments.command == "report":
        return fleet.run_report(release_tags, fetch_listing, clock, now(), channels, environment, arguments.ci_time_json)
    if arguments.command == "twins":
        return _run_twins_door(arguments, gh, environment, channels)
    if arguments.command == "sonar":
        return _run_sonar_door(arguments, environment, transport, sleep, clock, channels)
    return _run_check_door(arguments, ports, reexecute, environment, clock, channels)


def _run_twins_door(arguments: argparse.Namespace, gh: GhRunner, environment: Mapping[str, str], channels: Channels) -> int:
    return fleet_twins.run_twins(
        arguments.twins_command,
        words=getattr(arguments, "words", ()),
        like=getattr(arguments, "like", None),
        base=getattr(arguments, "base", None),
        kind=arguments.kind,
        as_json=arguments.as_json,
        offline=arguments.offline,
        gh_runner=gh,
        environment=environment,
        channels=channels,
    )


def _run_sonar_door(
    arguments: argparse.Namespace, environment: Mapping[str, str], transport: Transport, sleep: Sleep,
    clock: Callable[[], float], channels: Channels,
) -> int:
    if arguments.sonar_command == "properties":
        return sonar_properties.run_properties(environment, clock, channels)
    if arguments.sonar_command == "scanner":
        return sonar_scanner.run_scanner(environment, clock, channels)
    return sonar.run_findings(environment, transport, sleep, clock, channels)


def _run_loosenings_door(
    ports: DoorPorts, reexecute: Callable[..., NoReturn], environment: Mapping[str, str], clock: Callable[[], float], channels: Channels,
) -> int:
    command = branch_loosenings.COMMAND
    answer = partial(branch_loosenings.write_comparison, Path("."), clock, clock(), channels)
    return run_at_release(partial(ports.judging, Path("."), command, False, environment), partial(reexecute, command=command), command, answer, channels)


def _run_check_door(
    arguments: argparse.Namespace, ports: DoorPorts, reexecute: Callable[..., NoReturn], environment: Mapping[str, str],
    clock: Callable[[], float], channels: Channels,
) -> int:
    if arguments.staged:
        staged_run = partial(judge_staged_change, Path("."), staged.scan_change, verbose=arguments.verbose)
        return run_check(partial(ports.judging, Path("."), staged.COMMAND, True, environment), staged_run, partial(reexecute, command=staged.COMMAND), staged.COMMAND, clock, channels)
    fix = _fix_mode(arguments)
    repository_run = partial(
        judge_repository, Path("."), ports.locate_ruff, ports.locate_zizmor, verbose=arguments.verbose, named=arguments.areas, fix=fix,
        cache=process.user_cache_directory(environment),
    )
    command = RERUN_COMMAND[fix]
    return run_check(partial(ports.judging, Path("."), command, False, environment), repository_run, partial(reexecute, command=command), command, clock, channels)


def _fix_mode(arguments: argparse.Namespace) -> Fix | None:
    if arguments.dry_run:
        return Fix.DRY_RUN
    return Fix.WRITE if arguments.fix else None


class VersionAsked(Exception):
    """`--version` stood among the words: `main` writes the version line in place of any command."""


class VersionAction(argparse.Action):
    def __init__(self, option_strings: Sequence[str], dest: str) -> None:
        super().__init__(option_strings, dest, nargs=0)

    def __call__(self, parser: argparse.ArgumentParser, namespace: argparse.Namespace, values: object, option_string: str | None = None) -> NoReturn:
        raise VersionAsked


def version_line(folder: Path) -> str:
    """The installed version and what the gate of the checkout `folder` lies in pins, escaped as repository text."""
    return f"quality {__version__}{SEPARATOR}{printable(_gate_pin_words(folder))}"


def _gate_pin_words(folder: Path) -> str:
    try:
        pin = gate_pin(folder)
    except OutsideWorkTree:
        return "not inside a repository"
    except CannotJudge as refusal:
        return refusal.reason.fact
    return pin.version_words()


class DoorParser(argparse.ArgumentParser):
    """argparse only reads the words: a wrong invocation leaves as the refusal `main` writes, and help and the version
    line leave through `output.py`."""

    commands: Mapping[str, argparse.ArgumentParser] = {}
    ruled_help: str | None = None
    intermixed: bool = False

    def add_subparsers(self, **options: str) -> argparse._SubParsersAction:
        words = super().add_subparsers(metavar="COMMAND", required=True, **options)
        self.commands = words.choices
        return words

    def parse_known_args(
        self, args: Sequence[str] | None = None, namespace: argparse.Namespace | None = None
    ) -> tuple[argparse.Namespace, list[str]]:
        words = sys.argv[1:] if args is None else args
        word = words[0] if words else ""
        if self.commands and not word.startswith("-") and word not in self.commands:
            asked = f"no command {word}" if word else "no command"
            raise CannotJudge(f"{asked}{SEPARATOR}commands: {', '.join(self.commands)}", help_step(self.prog))
        if self.intermixed:
            return self.parse_known_intermixed_args(args, namespace)
        return super().parse_known_args(args, namespace)

    def error(self, message: str) -> NoReturn:
        raise CannotJudge(message, help_step(self.prog))

    def print_help(self, file: TextIO | None = None) -> None:
        write_help(self.ruled_help or self.format_help())


def help_step(prog: str) -> tuple[Step, ...]:
    return (Command(f"{prog} --help"),)


def named_area(word: str) -> Area:
    """The area `word` names; a word that names none is the refusal `main` writes, with the registry's areas."""
    try:
        return Area(word)
    except ValueError as error:
        raise CannotJudge(f"no area {word}{SEPARATOR}areas: {', '.join(Area)}", help_step("quality check")) from error


def named_twins_kind(subcommand: str) -> Callable[[str], fleet_twins_format.TwinsKind]:
    """Validate `--kind` for one `quality twins` subcommand, refusing unknown words with that subcommand's help."""

    def parse(word: str) -> fleet_twins_format.TwinsKind:
        try:
            return fleet_twins_format.TwinsKind(word)
        except ValueError as error:
            kinds = ", ".join(fleet_twins_format.TwinsKind)
            raise CannotJudge(f"no kind {word}{SEPARATOR}kinds: {kinds}", help_step(f"quality twins {subcommand}")) from error

    return parse


@dataclass(frozen=True)
class PullRequestName:
    """The pull request `quality merge` names: its repository as `<owner>/<repo>` and its number."""

    repository: str
    number: int


PULL_REQUEST_NAME = re.compile(rf"(?P<repository>{REPOSITORY_NAME.pattern})#(?P<number>[1-9][0-9]*)")
PULL_REQUEST_SHAPE = "a pull request reads OWNER/REPO#N"


def named_pull_request(word: str) -> PullRequestName:
    """The pull request `word` names as OWNER/REPO#N; any other word is the refusal `main` writes."""
    named = PULL_REQUEST_NAME.fullmatch(word)
    if named is None:
        raise CannotJudge(f"no pull request {word}{SEPARATOR}{PULL_REQUEST_SHAPE}", help_step(MERGE_COMMAND))
    return PullRequestName(named["repository"], int(named["number"]))


REPOSITORY_SHAPE = "a repository reads OWNER/REPO"


def named_repository(word: str) -> str:
    """The repository `word` names as OWNER/REPO; any other word is the refusal `main` writes."""
    if REPOSITORY_NAME.fullmatch(word) is None:
        raise CannotJudge(f"no repository {word}{SEPARATOR}{REPOSITORY_SHAPE}", help_step(RESTORE_COMMAND))
    return word


HEAD_SHAPE = f"{HEAD_OPTION} reads a full commit sha, 40 hexadecimal digits in lower case"


def named_head(word: str) -> str:
    """The commit `word` names as a full sha, exactly as git prints it; any other word is the refusal `main` writes."""
    if COMMIT_SHA.fullmatch(word) is None:
        raise CannotJudge(f"no commit {word}{SEPARATOR}{HEAD_SHAPE}", help_step(MERGE_COMMAND))
    return word


def named_names_source(word: str) -> str:
    """`-`, the only source of names there is; any other word is the refusal `main` writes."""
    if word != "-":
        raise CannotJudge(f"--files0-from reads only -{SEPARATOR}nothing checked", help_step(handed_files.COMMAND))
    return word


def read_invocation(argv: list[str] | None) -> argparse.Namespace:
    """The parsed invocation; whatever the command does not take is a refusal, which names that command's help."""
    parser = build_parser()
    arguments, stray = parser.parse_known_args(argv)
    if stray:
        subcommand = getattr(arguments, "sonar_command", None) or getattr(arguments, "twins_command", None)
        command = " ".join(filter(None, (parser.prog, arguments.command, subcommand)))
        raise CannotJudge(f"unknown argument{SEPARATOR}{' '.join(stray)}", help_step(command))
    if arguments.command == "check":
        _refuse_what_check_does_not_take(arguments)
    if arguments.command == "merge" and arguments.pull_request is None:
        raise CannotJudge(f"no pull request{SEPARATOR}{PULL_REQUEST_SHAPE}", help_step(MERGE_COMMAND))
    if arguments.command == "restore-gate" and arguments.repository is None:
        raise CannotJudge(f"no repository{SEPARATOR}{REPOSITORY_SHAPE}", help_step(RESTORE_COMMAND))
    return arguments


def _refuse_what_check_does_not_take(arguments: argparse.Namespace) -> None:
    if arguments.dry_run and not arguments.fix:
        raise CannotJudge(f"{DRY_RUN_WORD} needs --fix{SEPARATOR}nothing checked", (Command(DRY_RUN_COMMAND),))
    dry_run = f" {DRY_RUN_WORD}" if arguments.dry_run else ""
    if arguments.fix and arguments.staged:
        rerun = RERUN_COMMAND[_fix_mode(arguments)]
        raise CannotJudge(f"--fix does not take --staged{SEPARATOR}nothing checked", (Command(rerun),))
    if arguments.fix and arguments.areas and Area.DEBT not in arguments.areas:
        raise CannotJudge(f"--fix changes only the debt ceiling{SEPARATOR}nothing checked", (Command(f"quality check debt --fix{dry_run}"),))
    if arguments.staged and set(arguments.areas) != {Area.SECRETS}:
        raise CannotJudge(f"--staged checks only secrets{SEPARATOR}nothing checked", (Command(staged.COMMAND),))


def build_parser() -> DoorParser:
    parser = DoorParser(prog="quality", color=False)
    parser.ruled_help = cli_help.QUALITY_HELP
    parser.add_argument("--version", action=VersionAction)
    commands = parser.add_subparsers(dest="command")
    check_parser = commands.add_parser("check", allow_abbrev=False)
    check_parser.ruled_help = cli_help.CHECK_HELP
    check_parser.intermixed = True
    check_parser.add_argument("areas", nargs="*", type=named_area, metavar="AREA")
    check_parser.add_argument("--staged", action="store_true")
    check_parser.add_argument("--fix", action="store_true")
    check_parser.add_argument(DRY_RUN_WORD, dest="dry_run", action="store_true")
    check_parser.add_argument("-v", dest="verbose", action="store_true")
    loosenings_parser = commands.add_parser("loosenings", allow_abbrev=False)
    loosenings_parser.ruled_help = cli_help.LOOSENINGS_HELP
    loosenings_parser.add_argument("-v", dest="verbose", action="store_true")
    secrets_parser = commands.add_parser("secrets", allow_abbrev=False)
    secrets_parser.ruled_help = cli_help.SECRETS_HELP
    secrets_parser.add_argument("--files0-from", dest="names_source", required=True, type=named_names_source, metavar="-")
    secrets_parser.add_argument("-v", dest="verbose", action="store_true")
    merge_parser = commands.add_parser("merge", allow_abbrev=False)
    merge_parser.ruled_help = cli_help.MERGE_HELP
    merge_parser.intermixed = True
    merge_parser.add_argument("pull_request", nargs="?", type=named_pull_request, metavar="OWNER/REPO#N")
    merge_parser.add_argument(HEAD_OPTION, type=named_head, metavar="SHA")
    merge_parser.add_argument(DRY_RUN_WORD, dest="dry_run", action="store_true")
    merge_parser.add_argument("-v", dest="verbose", action="store_true")
    restore_parser = commands.add_parser("restore-gate", allow_abbrev=False)
    restore_parser.ruled_help = cli_help.RESTORE_HELP
    restore_parser.intermixed = True
    restore_parser.add_argument("repository", nargs="?", type=named_repository, metavar="OWNER/REPO")
    restore_parser.add_argument("-v", dest="verbose", action="store_true")
    report_parser = commands.add_parser("report", allow_abbrev=False)
    report_parser.ruled_help = cli_help.REPORT_HELP
    report_parser.add_argument("--ci-time-json", dest="ci_time_json", action="store_true")
    report_parser.add_argument("-v", dest="verbose", action="store_true")
    _add_twins_parser(commands)
    verdict_parser = commands.add_parser("verdict", allow_abbrev=False)
    verdict_parser.ruled_help = cli_help.VERDICT_HELP
    verdict_parser.add_argument("-v", dest="verbose", action="store_true")
    sonar_parser = commands.add_parser("sonar", allow_abbrev=False)
    sonar_parser.ruled_help = cli_help.SONAR_HELP
    sonar_commands = sonar_parser.add_subparsers(dest="sonar_command")
    for word, ruled_help in (("properties", cli_help.SONAR_PROPERTIES_HELP), ("scanner", cli_help.SONAR_SCANNER_HELP), ("findings", cli_help.SONAR_FINDINGS_HELP)):
        step_parser = sonar_commands.add_parser(word, allow_abbrev=False)
        step_parser.ruled_help = ruled_help
        step_parser.add_argument("-v", dest="verbose", action="store_true")
    return parser


def _add_twins_parser(commands: argparse._SubParsersAction) -> None:
    twins_parser = commands.add_parser("twins", allow_abbrev=False)
    twins_parser.ruled_help = cli_help.TWINS_HELP
    twins_commands = twins_parser.add_subparsers(dest="twins_command")
    find_parser = twins_commands.add_parser("find", allow_abbrev=False)
    find_parser.ruled_help = cli_help.TWINS_FIND_HELP
    find_parser.intermixed = True
    find_parser.add_argument("words", nargs="*", metavar="WORDS")
    find_parser.add_argument("--like", default=None, metavar="FILE[:NAME]")
    diff_parser = twins_commands.add_parser("diff", allow_abbrev=False)
    diff_parser.ruled_help = cli_help.TWINS_DIFF_HELP
    diff_parser.intermixed = True
    diff_parser.add_argument("base", nargs="?", default=None, metavar="BASE")
    scan_parser = twins_commands.add_parser("scan", allow_abbrev=False)
    scan_parser.ruled_help = cli_help.TWINS_SCAN_HELP
    for name, subparser in (("find", find_parser), ("diff", diff_parser), ("scan", scan_parser)):
        subparser.add_argument("--kind", default=fleet_twins_format.TwinsKind.ALL, type=named_twins_kind(name), metavar="KIND")
        subparser.add_argument("--json", dest="as_json", action="store_true")
        subparser.add_argument("--offline", action="store_true")
        subparser.add_argument("-v", dest="verbose", action="store_true")


class AreaEvent(StrEnum):
    """What an area row says happened."""

    CLEAN = "clean"
    FINDING = "finding"
    LOWERED = "lowered"
    MOVED = "moved"
    NOT_CHECKED = "not checked"
    NOT_FIXED = "not fixed"
    NOT_RECORDED = "not recorded"
    NOT_SET_UP = "not set up"
    RECORDED = "recorded"
    REWRITTEN = "rewritten"
    TO_LOWER = "to lower"
    TO_MOVE = "to move"
    TO_RECORD = "to record"
    TO_REWRITE = "to rewrite"


CEILING_HELD = "ceiling held"
OFFLINE_AUDITS = "offline audits only"
NO_CONFIG_FACT = "no import-linter config"
MEASURED_ONLY_EVENT = {Area.DEBT: AreaEvent.NOT_RECORDED, Area.IMPORTS: AreaEvent.NOT_SET_UP}
CHECK_COMMAND = "quality check"
RERUN_COMMAND = {None: CHECK_COMMAND, **FIX_RUN_COMMAND}
CLONE_PAIR = "clone pair"
STAGED_CHANGE = "staged change"


def refused_next(command: str) -> Instruction:
    return Instruction(f"fix what the ✗ rows name, then run {command} again")


REFUSED_AREAS_NEXT = refused_next(CHECK_COMMAND)


def _in_file(fact: str) -> str:
    return SEPARATOR.join((fact, baseline_file.BASELINE_PATH))


def _made(ceiling: ratchet.CeilingFix | DryRun) -> tuple[ratchet.CeilingFix, bool]:
    """The fix the run made of the ceiling, and whether a dry run only planned it."""
    return (ceiling.fix, True) if isinstance(ceiling, DryRun) else (ceiling, False)


def _lowered_fact(ceiling: ratchet.CeilingFix | DryRun) -> str:
    fix, planned = _made(ceiling)
    if fix.fell:
        return _in_file(f"{fix.fell} to lower" if planned else f"{counted(fix.fell, 'entry', 'entries')} lowered")
    if fix.moved:
        return _in_file(f"{fix.moved} to move" if planned else f"{counted(fix.moved, 'entry', 'entries')} moved")
    if fix.text_differs:
        return _in_file("to rewrite" if planned else "rewritten")
    return "nothing to lower" if planned else "nothing lowered"


def _recorded_extent(fix: ratchet.CeilingFix) -> str:
    """What a first recording holds: its entries and clone pairs, its job limits and adapter import
    exceptions when it holds them, and the test twins and copied test helpers of the table it records, zeros included."""
    parts = [counted(len(fix.ceiling.size), "entry", "entries"), counted(len(fix.ceiling.clones), CLONE_PAIR)]
    if fix.ceiling.job_minutes:
        parts.append(counted(len(fix.ceiling.job_minutes), baseline_file.JOB_LIMIT))
    if fix.ceiling.adapter_imports:
        parts.append(counted(sum(fix.ceiling.adapter_imports.values()), baseline_file.ADAPTER_EXCEPTION))
    if fix.ceiling.test_twins is not None:
        parts.extend(baseline_file.counted_twins(fix.ceiling.test_twins))
    return ", ".join(parts)


def _recorded_facts(fix: ratchet.CeilingFix) -> str:
    """What the fix recorded in a ceiling it did not make: the facts of its `recorded` notes, in the order they stand."""
    return _in_file(", ".join(change.fact for change in fix.changes if change.event is NoteEvent.RECORDED))


def _planned_row(area: Area, fix: ratchet.CeilingFix) -> Row | None:
    """A dry run's debt row: the recording it would write, else what would fall, counted, else what would move."""
    if fix.first:
        new = SEPARATOR.join((_recorded_extent(fix), f"{baseline_file.BASELINE_PATH} would be new"))
        return Row(Glyph.WILL_CHANGE, area, AreaEvent.TO_RECORD, new)
    if fix.recorded:
        return Row(Glyph.WILL_CHANGE, area, AreaEvent.TO_RECORD, _recorded_facts(fix))
    for count, event in ((fix.fell, AreaEvent.TO_LOWER), (fix.moved, AreaEvent.TO_MOVE)):
        if count:
            return Row(Glyph.WILL_CHANGE, area, event, baseline_file.BASELINE_PATH, count=count, counts_plural=False)
    if fix.text_differs:
        return Row(Glyph.WILL_CHANGE, area, AreaEvent.TO_REWRITE, SEPARATOR.join(("text differs", baseline_file.BASELINE_PATH)))
    return None


def _ceiling_row(area: Area, ceiling: ratchet.CeilingFix | DryRun) -> Row | None:
    """The debt row: what the fix recorded, else what it lowered, moved or rewrote."""
    fix, planned = _made(ceiling)
    if planned:
        return _planned_row(area, fix)
    if fix.first:
        return Row(Glyph.CLEAN, area, AreaEvent.RECORDED, SEPARATOR.join((_recorded_extent(fix), f"{baseline_file.BASELINE_PATH} is new")))
    if fix.recorded:
        return Row(Glyph.CLEAN, area, AreaEvent.RECORDED, _recorded_facts(fix))
    if fix.fell:
        return Row(Glyph.CLEAN, area, AreaEvent.LOWERED, _in_file(counted(fix.fell, "entry", "entries")))
    if fix.moved:
        return Row(Glyph.CLEAN, area, AreaEvent.MOVED, _in_file(counted(fix.moved, "entry", "entries")))
    if fix.text_differs:
        return Row(Glyph.CLEAN, area, AreaEvent.REWRITTEN, baseline_file.BASELINE_PATH)
    return None


def _ceiling_words(ceiling: ratchet.CeilingFix | DryRun | None, findings: int) -> str:
    """The verdict's words for the ceiling, done or, under a dry run, what would be done."""
    if ceiling is None:
        return ""
    fix, planned = _made(ceiling)
    if fix.fell:
        return f"{counted(fix.fell, 'ceiling entry', 'ceiling entries')} would fall" if planned else f"ceiling lowered by {counted(fix.fell, 'entry', 'entries')}"
    if fix.moved:
        return f"{counted(fix.moved, 'ceiling entry', 'ceiling entries')} would move" if planned else f"ceiling moved {counted(fix.moved, 'entry', 'entries')}"
    if fix.text_differs:
        return "ceiling would be rewritten" if planned else "ceiling rewritten"
    if fix.changed:
        return "ceiling would be recorded" if planned else "ceiling recorded"
    return "" if findings else "nothing to lower"


def _refused_row(verdict: AreaVerdict, facts: tuple[str, ...]) -> Row:
    if len(facts) == 1:
        event = AreaEvent.NOT_FIXED if verdict.only_the_fix_refused else AreaEvent.NOT_CHECKED
        return Row(Glyph.COULD_NOT_CHECK, verdict.area, event, facts[0], descriptive=True)
    sub_lines = tuple(SubLine(Glyph.COULD_NOT_CHECK, fact) for fact in facts)
    return Row(Glyph.COULD_NOT_CHECK, verdict.area, AreaEvent.NOT_CHECKED, f"{len(facts)} reasons", sub_lines=sub_lines)


def _finding_row(verdict: AreaVerdict, extent: str) -> Row:
    fact = extent if _judged_a_staged_change(verdict) else ""
    if isinstance(verdict.ceiling, ratchet.CeilingFix | DryRun):
        fact = _lowered_fact(verdict.ceiling)
    return Row(Glyph.NEEDS_YOU, verdict.area, AreaEvent.FINDING, fact, count=len(verdict.findings))


def _measured_row(verdict: AreaVerdict, extent: str) -> Row:
    """The note row of an area whose rules only measured; its fix is the one that records."""
    if MEASURED_ONLY_EVENT[verdict.area] is AreaEvent.NOT_SET_UP:
        return Row(Glyph.NOTE, verdict.area, AreaEvent.NOT_SET_UP, extent)
    partly = "" if verdict.measurement is Measurement.MEASURED_ONLY else "partly "
    mode = f"{partly}{Outcome.MEASURED_ONLY.value}"
    fix = baseline_file.FIX_COMMAND if any(judged.measured_only for judged in verdict.verdicts) else ""
    return Row(Glyph.NOTE, verdict.area, AreaEvent.NOT_RECORDED, SEPARATOR.join(filter(None, (extent, mode))), fix=fix)


def area_row(verdict: AreaVerdict, extent: str) -> Row:
    facts = tuple(dict.fromkeys(reason.fact for reason in verdict.reasons))
    if facts:
        return _refused_row(verdict, facts)
    if verdict.findings:
        return _finding_row(verdict, extent)
    if isinstance(verdict.ceiling, ratchet.CeilingFix | DryRun) and (row := _ceiling_row(verdict.area, verdict.ceiling)):
        return row
    if verdict.outcome is Outcome.MEASURED_ONLY:
        return _measured_row(verdict, extent)
    allowed = sum(note.event is NoteEvent.ALLOWED for note in verdict.notes)
    affected = sum(note.event is NoteEvent.AFFECTED for note in verdict.notes)
    facts = [
        extent, f"{allowed} {NoteEvent.ALLOWED}" if allowed else "",
        f"{affected} {NoteEvent.AFFECTED} on {DEFAULT_BRANCH}" if affected else "",
    ]
    return Row(Glyph.CLEAN, verdict.area, AreaEvent.CLEAN, SEPARATOR.join(fact for fact in facts if fact))


def _judged_a_staged_change(verdict: AreaVerdict) -> bool:
    return any(isinstance(judged.extent, StagedExtent) for judged in verdict.verdicts)


def _imports_extent(verdict: AreaVerdict, extents: Mapping[Rule, Extent | None]) -> str:
    return NO_CONFIG_FACT if verdict.measurement is Measurement.MEASURED_ONLY else counted(extents[Rule.IMPORT_CONTRACT], "contract")


def _secrets_extent(verdict: AreaVerdict, extents: Mapping[Rule, Extent | None]) -> str:
    judged = extents[Rule.LEAK]
    if isinstance(judged, StagedExtent):
        return SEPARATOR.join((STAGED_CHANGE, counted(judged.files, "file")))
    return counted(judged, "commit")


def _dependencies_extent(verdict: AreaVerdict, extents: Mapping[Rule, Extent | None]) -> str:
    judged = extents[Rule.ADVISORY]
    return SEPARATOR.join((counted(judged.lockfiles, "lockfile"), counted(judged.packages, "package")))


@dataclass(frozen=True)
class _DebtCounts:
    entries: str
    pairs: str
    limits: list[str]
    held_parts: list[str]


_DEBT_EXTENT: dict[Measurement, Callable[[_DebtCounts], str]] = {
    Measurement.MEASURED_ONLY: lambda counts: f"{counts.entries} over the thresholds",
    Measurement.PARTLY_MEASURED_ONLY: lambda counts: ", ".join([counts.pairs, *counts.held_parts]),
    Measurement.ENFORCED: lambda counts: (
        f"{CEILING_HELD}{SEPARATOR}{', '.join([counts.entries, counts.pairs, *counts.limits, *counts.held_parts])}"
    ),
}


def _debt_extent(verdict: AreaVerdict, extents: Mapping[Rule, Extent | None]) -> str:
    entries, pairs = counted(extents[Rule.SIZE], "entry", "entries"), counted(extents[Rule.CLONE], CLONE_PAIR)
    limits = [counted(extents[Rule.JOB_TIMEOUT], baseline_file.JOB_LIMIT)] if extents[Rule.JOB_TIMEOUT] else []
    held_twins = extents[Rule.TEST_TWIN]
    held_parts = [counted(total, kind.noun) for kind, total in held_twins.totals.items() if total] if isinstance(held_twins, TwinExtent) else []
    return _DEBT_EXTENT[verdict.measurement](_DebtCounts(entries, pairs, limits, held_parts))


def _workflows_extent(verdict: AreaVerdict, extents: Mapping[Rule, Extent | None]) -> str:
    return SEPARATOR.join((counted(extents[Rule.WORKFLOW_LINT], "workflow"), OFFLINE_AUDITS))


def _code_extent(verdict: AreaVerdict, extents: Mapping[Rule, Extent | None]) -> str:
    return SEPARATOR.join((counted(len(verdict.verdicts), "rule"), counted(extents[Rule.PYTHON_SECURITY], "Python file")))


JUDGED_EXTENT: dict[Area, Callable[[AreaVerdict, Mapping[Rule, Extent | None]], str]] = {
    Area.DEBT: _debt_extent,
    Area.IMPORTS: _imports_extent,
    Area.SECRETS: _secrets_extent,
    Area.DEPENDENCIES: _dependencies_extent,
    Area.WORKFLOWS: _workflows_extent,
    Area.CODE: _code_extent,
}


def area_extent(verdict: AreaVerdict, tracked_paths: int) -> str:
    """What an area's row says it covered: the rules and files of `files`, then what the area's rules judged;
    nothing for an area that could not check."""
    if verdict.area is Area.FILES:
        return SEPARATOR.join((counted(len(verdict.verdicts), "rule"), counted(tracked_paths, "file")))
    extents = {rule_verdict.rule: rule_verdict.extent for rule_verdict in verdict.verdicts}
    if verdict.reasons or None in extents.values():
        return ""
    return JUDGED_EXTENT[verdict.area](verdict, extents)


def measured_notes(areas: tuple[AreaVerdict, ...]) -> tuple[str, ...]:
    """What the verdict says of an area whose rules only measured: it is not enforced, and measured where it measured something."""
    words = {Measurement.MEASURED_ONLY: "ceiling measured", Measurement.PARTLY_MEASURED_ONLY: "ceiling partly measured"}
    return tuple(
        f"{verdict.area} not enforced" if MEASURED_ONLY_EVENT[verdict.area] is AreaEvent.NOT_SET_UP
        else f"{verdict.area} {words[verdict.measurement]}, not enforced"
        for verdict in areas if verdict.measurement in words
    )


def refusal_error(areas: tuple[AreaVerdict, ...]) -> str:
    refused = [verdict for verdict in areas if verdict.reasons]
    found = sum(len(verdict.findings) for verdict in areas)
    held = sum(len(verdict.findings) for verdict in refused)
    error = f"{len(refused)} of {counted(len(areas), 'area')} could not check"
    if not found:
        return error
    return f"{error} · {counted(found, 'finding')}, {held} of them in those areas" if held else f"{error} · {counted(found, 'finding')} in the others"


def next_steps(areas: tuple[AreaVerdict, ...], general: Instruction = REFUSED_AREAS_NEXT) -> tuple[Step, ...]:
    """Each distinct step of the run's refusals once, in row order; the general instruction last where a refusal carries
    no step, and alone where none does."""
    reasons = [reason for verdict in areas for reason in verdict.reasons]
    steps = tuple(dict.fromkeys(step for reason in reasons for step in reason.next_steps))
    return steps if reasons and all(reason.next_steps for reason in reasons) else (*steps, general)


def write_area(out: Channel, verdict: AreaVerdict, tracked_paths: int) -> None:
    write_rows((area_row(verdict, area_extent(verdict, tracked_paths)),), out)
    write_findings_and_notes(verdict.findings, verdict.notes, out)
    write_scanner_runs(verdict.scanner_runs, out)


def _spoken_folder(folder: Path) -> str:
    home = Path(os.path.expanduser("~"))
    return str(Path("~", folder.relative_to(home))) if folder.is_relative_to(home) else str(folder)


def refusal_steps(refusal: CannotJudge, command: str) -> tuple[Step, ...]:
    """The steps the refusal carries, or the general one: fix what the error names, then run `command` again."""
    return refusal.reason.next_steps or (Instruction(f"fix what the error names, then run {command} again"),)


def run_at_release(
    judging: Callable[[], pin.JudgingRelease | pin.Reexecution], reexecute: Callable[[pin.Reexecution], NoReturn], command: str,
    answer: Callable[[], int], channels: Channels,
) -> int:
    """Writes the release row and runs `answer`, after `judging` names the release that judges, or becomes the release
    `judging` names through `reexecute` before any row; it writes the pair of what it cannot judge; `command` is what a
    person runs to ask again."""
    try:
        release = judging()
        if not isinstance(release, pin.JudgingRelease):
            reexecute(release)
        write_rows((release.row(),), channels.out)
        return answer()
    except OutsideWorkTree as error:
        write_pair(f"not inside a git work tree · {_spoken_folder(error.path.absolute())}", (Instruction(f"run {command} inside a repository"),), channels.err)
        return ExitCode.COULD_NOT_ANSWER
    except CannotJudge as error:
        write_pair(error.reason.fact, refusal_steps(error, command), channels.err)
        return ExitCode.COULD_NOT_ANSWER


def run_check(
    judging: Callable[[], pin.JudgingRelease | pin.Reexecution], judged: Callable[[AreaReport, Running], CheckResult],
    reexecute: Callable[[pin.Reexecution], NoReturn], command: str, clock: Callable[[], float], channels: Channels,
) -> int:
    """Runs `judged`, the repository's judging or the staged change's, at the release `judging` names; it writes its
    rows, its verdict and its pair."""
    answer = partial(_checked, judged, command, clock, clock(), channels)
    return run_at_release(judging, reexecute, command, answer, channels)


def _checked(
    judged: Callable[[AreaReport, Running], CheckResult], command: str, clock: Callable[[], float], started: float, channels: Channels,
) -> int:
    result = judged(partial(write_area, channels.out), live_line(channels.err))
    exit_code = CHECK_EXIT[result.worst]
    if exit_code == ExitCode.COULD_NOT_ANSWER:
        write_pair(refusal_error(result.areas), next_steps(result.areas, refused_next(command)), channels.err)
    else:
        outcomes = Counter(verdict.outcome for verdict in result.areas)
        write_verdict(
            Verdict(
                findings=len(result.findings),
                areas_with_findings=outcomes[Outcome.FINDINGS],
                clean_areas=outcomes[Outcome.CLEAN],
                areas=len(result.areas),
                notes=measured_notes(result.areas),
                seconds=clock() - started,
                ceiling=_ceiling_words(result.ceiling, len(result.findings)),
                would_change=isinstance(result.ceiling, DryRun) and result.ceiling.would_change,
            ),
            channels.out,
        )
    return exit_code


def run(
    door: Callable[[], int] = main, environment: Mapping[str, str] = os.environ, send_signal: Callable[[int, int], None] = os.kill,
) -> None:
    set_up_streams(environment)
    try:
        exit_code = door()
    except KeyboardInterrupt:
        process.exit_as_interrupted(send_signal)
    sys.exit(exit_code)


if __name__ == "__main__":
    run()
