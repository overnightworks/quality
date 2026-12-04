import json
import re
import string
import time
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from contextlib import nullcontext
from dataclasses import dataclass
from enum import StrEnum
from importlib.metadata import requires
from pathlib import Path

import pytest

from quality import DISTRIBUTION, check, cli, deadline, env_file, output, report
from quality.baseline_file import BASELINE_PATH, load_baseline
from quality.output import Glyph
from quality.report import Example, Finding, FindingEvent, Note, NoteEvent, printable
from quality.rules import Area, Rule
from tests.support.baselines import DEBT_BASELINE_STATES
from tests.support.door import FIX_WORDS, PinnedJudging, check_door, door_in
from tests.support.git_repositories import make_repo
from tests.support.merge import ONE_JOB
from tests.support.workflow_scripts import WORKFLOW

installed_ruff = cli.INSTALLED_RUFF

CLEAN_VERDICT = "✓ clean · "


def is_clean(output: str) -> bool:
    """The run ended in the clean verdict line, which the door prints only on exit 0 with no finding."""
    return any(line.startswith(CLEAN_VERDICT) for line in output.splitlines())


def refused(output: str, area: str) -> bool:
    """The run named `area` as one it could not check."""
    return any(line.startswith(f"  ✗ {area} ") for line in output.splitlines())


def loosen_requirement(site: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    """Puts temporary metadata for quality first on the search path, its real requirements with `name`'s `==` turned into `>=`."""
    lines = [line.replace("==", ">=") if line.startswith(f"{name}==") else line for line in requires(DISTRIBUTION) or ()]
    dist_info = site / f"{DISTRIBUTION.replace('-', '_')}-0.dist-info"
    dist_info.mkdir(parents=True)
    requirements = "".join(f"Requires-Dist: {line}\n" for line in lines)
    (dist_info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {DISTRIBUTION}\nVersion: 0\n{requirements}")
    monkeypatch.syspath_prepend(str(site))


def assert_every_line_starts_with_the_door(lines: list[str]) -> None:
    """MASK-6, MASK-7, MASK-11: no line repository text could forge, and no raw control, format or line- or paragraph-separator
    character (categories Cc, Cf, Zl, Zp, listed here by hand from the rule) between the lines."""
    for line in lines:
        assert not line.lstrip().startswith(("::", "File ", "raise ")), line
        assert all(unicodedata.category(character) not in ("Cc", "Cf", "Zl", "Zp") for character in line), line


@dataclass(frozen=True)
class FindingRow:
    """One finding row as printed: its indentation, event and fact, the fix of the `fix:` run it belongs to (the next
    `fix:` line below it), that line's indentation, and whether that line follows it directly."""

    indent: int
    event: FindingEvent
    fact: str
    fix: str | None
    fix_indent: int | None
    fix_follows: bool
    detail: tuple[str, ...] = ()
    copy: tuple[str, ...] = ()


def _indentation(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


@dataclass(frozen=True)
class BlockLine:
    """One printed line of a decoded span, at its place in the printed output."""

    position: int
    text: str


@dataclass(frozen=True)
class FindingLine(BlockLine):
    location: str
    row: FindingRow


@dataclass(frozen=True)
class DetailLine(BlockLine):
    """A line of a finding's detail: everything after the marker's one separator space, leading whitespace included."""

    detail: str


@dataclass(frozen=True)
class FixLine(BlockLine):
    """A `fix:` line."""


@dataclass(frozen=True)
class CopyLine(BlockLine):
    """A line of the entry to copy: it stands deeper than the `fix:` line above it and is no row; `copy` is the line as printed
    after its indentation."""

    copy: str


@dataclass(frozen=True)
class NoteLine(BlockLine):
    location: str
    row: NoteRow


@dataclass(frozen=True)
class OtherLine(BlockLine):
    """Any line that is none of these, such as a refused area's `✗` line."""


def _event_of[Event: StrEnum](remainder: str, events: type[Event]) -> Event | None:
    """The member whose word opens `remainder` followed by a space; the longest wins."""
    matching = [event for event in events if remainder.startswith(f"{event.value} ")]
    return max(matching, key=lambda member: len(member.value)) if matching else None


def _location_and_remainder(stripped: str, locations: Sequence[str]) -> tuple[str, str]:
    """The location a row names and what follows it: a known location first, else the first word."""
    after_glyph = stripped.split(" ", 1)[1] if " " in stripped else ""
    location = next((known for known in locations if after_glyph.startswith(f"{known} ")), after_glyph.split(" ", 1)[0])
    return location, after_glyph[len(location):].lstrip(" ")


def _detail_of(line: str) -> str | None:
    """What a detail line holds after the marker, or None for a line that is none."""
    marker = f"{output.FIX_INDENT}{output.DETAIL_MARKER}"
    if not line.startswith(marker) or line[len(marker):len(marker) + 1] not in ("", " "):
        return None
    return line[len(marker) + 1:]


def _details_below(lines: Sequence[str], number: int) -> tuple[str, ...]:
    """The detail lines standing contiguously directly under the row at `number`."""
    details = []
    for following in lines[number + 1:]:
        if (detail := _detail_of(following)) is None:
            break
        details.append(detail)
    return tuple(details)


def _copy_below(lines: Sequence[str], fix_number: int) -> tuple[str, ...]:
    """The lines to copy directly under the `fix:` line at `fix_number`: each deeper than it, up to the first that is not."""
    copied = []
    for following in lines[fix_number + 1:]:
        if not following.strip() or _indentation(following) <= _indentation(lines[fix_number]):
            break
        copied.append(following.strip())
    return tuple(copied)


def _fix_below(lines: Sequence[str], number: int) -> tuple[str | None, int | None, bool, tuple[str, ...]]:
    """The fix of the `fix:` run a row belongs to: the next `fix:` line below it that is not shallower, its indentation,
    whether it follows the row and its own detail lines directly, and the lines to copy under it. The label of a fix with
    lines to copy is kept without the colon the output prints before them."""
    own = number + len(_details_below(lines, number))
    for later, following in enumerate(lines[number + 1:], start=number + 1):
        if _indentation(following) < _indentation(lines[number]):
            break
        if following.lstrip().startswith(f"{output.FIX_LABEL} "):
            fix = following.lstrip()[len(output.FIX_LABEL) + 1:]
            copy = _copy_below(lines, later)
            return (fix.removesuffix(":") if copy else fix), _indentation(following), later == own + 1, copy
    return None, None, False, ()


def decode_block(lines: Sequence[str], locations: Sequence[str] = (), first_position: int = 0) -> list[BlockLine]:
    """Every line of a span in printed order: a finding row (glyph `!`, a location, a `FindingEvent`, a fact), a `fix:`
    line, a note row (glyph `·`, a location, a `NoteEvent`, a fact) or any other line. A row is found by its glyph and
    its event; the padding between the columns is never rebuilt."""
    decoded: list[BlockLine] = []
    fix_indent: int | None = None
    for number, line in enumerate(lines):
        stripped = line.lstrip()
        position = first_position + number
        if fix_indent is not None and _indentation(line) > fix_indent:
            decoded.append(CopyLine(position, line, stripped))
            continue
        elif stripped.startswith(f"{Glyph.NEEDS_YOU} ") and (found := _finding_line(lines, number, locations, position)):
            decoded.append(found)
        elif (detail := _detail_of(line)) is not None:
            decoded.append(DetailLine(position, line, detail))
        elif stripped.startswith(f"{output.FIX_LABEL} "):
            decoded.append(FixLine(position, line))
            fix_indent = _indentation(line)
            continue
        elif stripped.startswith(f"{Glyph.NOTE} ") and (note := _note_line(line, locations, position)):
            decoded.append(note)
        else:
            decoded.append(OtherLine(position, line))
        fix_indent = None
    return decoded


def _finding_line(lines: Sequence[str], number: int, locations: Sequence[str], position: int) -> FindingLine | None:
    location, remainder = _location_and_remainder(lines[number].lstrip(), locations)
    event = _event_of(remainder, FindingEvent)
    if event is None:
        return None
    fix, fix_indent, fix_follows, copy = _fix_below(lines, number)
    detail = _details_below(lines, number)
    row = FindingRow(_indentation(lines[number]), event, remainder[len(event.value):].strip(), fix, fix_indent, fix_follows, detail, copy)
    return FindingLine(position, lines[number], location, row)


def _note_line(line: str, locations: Sequence[str], position: int) -> NoteLine | None:
    location, remainder = _location_and_remainder(line.lstrip(), locations)
    event = _event_of(remainder, NoteEvent)
    if event is None:
        return None
    return NoteLine(position, line, location, NoteRow(_indentation(line), event, remainder[len(event.value):].strip()))


def finding_rows(printed: str, location: str) -> list[FindingRow]:
    """Every finding row at `location`, in printed order."""
    return [row for _, row in printed_finding_rows(printed, [location])]


def printed_finding_rows(printed: str, locations: list[str]) -> list[tuple[str, FindingRow]]:
    """Every finding row at any of `locations`, each with its location, in the order the output prints them."""
    return [(line.location, line.row) for line in decode_block(printed.splitlines(), locations) if isinstance(line, FindingLine) and line.location in locations]


@dataclass(frozen=True)
class AreaRow:
    """One area row as printed: its glyph, `AreaEvent` and fact."""

    glyph: str
    event: cli.AreaEvent
    fact: str


def area_row(printed: str, area: str) -> AreaRow:
    """`area`'s row, found by the area word and an `AreaEvent`; the padding between the columns is never rebuilt."""
    for line in printed.splitlines():
        words = line.split()
        if len(words) > 2 and words[1] == area:
            remainder = line.split(area, 1)[1].lstrip(" ")
            event = _event_of(remainder, cli.AreaEvent)
            if event is not None:
                return AreaRow(words[0], event, remainder[len(event.value):].strip())
    raise AssertionError(f"no row of {area} in {printed}")


def area_fact(printed: str, area: str) -> str:
    """The fact of `area`'s row."""
    return area_row(printed, area).fact


def leading_count(fact: str) -> int:
    """The integer an extent opens with."""
    return int(fact.split()[0])


def extent_counts(fact: str) -> list[int]:
    """Every integer of an extent, in the order the fact names them."""
    return [int(number) for number in re.findall(r"\d+", fact)]


def area_block(printed: str, area: str) -> list[BlockLine]:
    """Every line under `area`'s row, in printed order with its position: from the row to the next area row, the verdict
    line or `error:`, that is while the lines stay indented under the row."""
    lines = printed.splitlines()
    start = next(number for number, line in enumerate(lines) if line.split()[1:2] == [area])
    end = next((number for number in range(start + 1, len(lines)) if not lines[number].startswith(output.FINDING_INDENT)), len(lines))
    return decode_block(lines[start + 1:end], first_position=start + 1)


def scanner_rows(printed: str, area: str) -> list[tuple[str, str, tuple[str, ...]]]:
    """Each exit row under `area` with its fact and the marked lines directly below it."""
    rows: list[tuple[str, str, list[str]]] = []
    for line in area_block(printed, area):
        if isinstance(line, NoteLine) and line.row.event is NoteEvent.EXITED:
            rows.append((line.location, line.row.fact, []))
        elif isinstance(line, DetailLine) and rows:
            rows[-1][2].append(line.detail)
    return [(scanner, fact, tuple(details)) for scanner, fact, details in rows]


def area_finding_rows(printed: str, area: str) -> list[tuple[str, FindingRow]]:
    """Every finding row standing under `area`'s row, each with its location, in printed order."""
    return [(line.location, line.row) for line in area_block(printed, area) if isinstance(line, FindingLine)]


def _assert_line_in_place(block: Sequence[BlockLine], index: int) -> None:
    """One line of `assert_block_order`: details and the `fix:` follow a row, lines to copy follow their `fix:`, and a `fix:`
    equals its row's fix."""
    line = block[index]
    before = block[index - 1] if index else None
    if isinstance(line, DetailLine):
        assert isinstance(before, FindingLine | DetailLine), line
    if isinstance(line, CopyLine):
        assert isinstance(before, FixLine | CopyLine), line
    if isinstance(line, FixLine):
        assert isinstance(before, FindingLine | DetailLine), line
        owner = next(earlier for earlier in reversed(block[:index]) if isinstance(earlier, FindingLine))
        colon = ":" if owner.row.copy else ""
        assert line.text.strip() == f"{output.FIX_LABEL} {owner.row.fix}{colon}", line
    if isinstance(line, FindingLine) and index:
        assert not any(isinstance(earlier, NoteLine) for earlier in block[:index]), line


def assert_block_order(block: Sequence[BlockLine]) -> None:
    """ROW-5, ROW-6, ROW-42: a finding's detail lines follow its row or another detail line, a line to copy follows a
    `fix:` or another line to copy, a `fix:` follows a row or a detail line and equals the fix of the row above it (with
    a colon where that row has lines to copy), no finding row follows a note, and every note follows the block's last
    `fix:` or line to copy."""
    for index in range(len(block)):
        _assert_line_in_place(block, index)
    last_fix = max((line.position for line in block if isinstance(line, FixLine | CopyLine)), default=-1)
    assert all(line.position > last_fix for line in block if isinstance(line, NoteLine))


def assert_block_prints(block: Sequence[BlockLine], findings: Sequence[Finding], notes: Sequence[Note]) -> None:
    """The decoded block equals what the rule returned: each row its finding with its escaped detail, each note its note,
    in order, and the block keeps the order of `assert_block_order`."""
    rows = [line for line in block if isinstance(line, FindingLine)]
    assert len(rows) == len(findings)
    for line, found in zip(rows, findings, strict=True):
        assert (line.location, line.row.detail) == (found.location, tuple(printable(text) for text in found.detail))
        assert_row_prints_finding(line.row, found)
    printed_notes = [(line.location, line.row.event, line.row.fact) for line in block if isinstance(line, NoteLine)]
    assert printed_notes == [(note.location, note.event, printable(note.fact)) for note in notes]
    assert_block_order(block)


@dataclass(frozen=True)
class NoteRow:
    """One note row as printed: its indentation, event and fact."""

    indent: int
    event: NoteEvent
    fact: str


def note_rows(printed: str, location: str) -> list[NoteRow]:
    """Every note row at `location`, in printed order."""
    return [line.row for line in decode_block(printed.splitlines(), [location]) if isinstance(line, NoteLine) and line.location == location]


def rule_notes(repo: Path, rule: Rule, named: Iterable[Area] = ()) -> list[Note]:
    """The notes `rule` returns over `repo` before the door prints them, over its own area and the areas `named`."""
    return [note for verdict in check_result(repo, named={rule.area, *named}).verdicts if verdict.rule is rule for note in verdict.notes]


def recorded_entries(repo: Path) -> int:
    """How many entries a first `quality check debt --fix` records for `repo`."""
    assert door_in(repo, *FIX_WORDS) == 0
    return len(load_baseline((repo / BASELINE_PATH).read_text(encoding="utf-8")).size)


def rows_of(printed: str, finding: Finding) -> list[FindingRow]:
    """The rows at `finding.location` whose event is the finding's, in printed order: another rule's row at the same location is not it."""
    return [row for row in finding_rows(printed, finding.location) if row.event is finding.event]


def rule_verdict(repo: Path, rule: Rule, named: Iterable[Area] = ()) -> check.RuleVerdict:
    """The verdict `rule` returns over `repo` before the door prints it, over its own area and the areas `named`."""
    (verdict,) = (verdict for verdict in check_result(repo, named={rule.area, *named}).verdicts if verdict.rule is rule)
    return verdict


def rule_findings(repo: Path, rule: Rule, named: Iterable[Area] = ()) -> list[Finding]:
    """The findings `rule` returns over `repo` before the door prints them, over its own area and the areas `named`."""
    return list(rule_verdict(repo, rule, named).findings)


def judge_workflow(rule: Rule) -> Callable[..., list[Finding]]:
    """A function `(build_repo, text)` that gives the findings of `rule` over a repository tracking `text` as the workflow."""

    def judged(build_repo, text: str) -> list[Finding]:
        return rule_findings(build_repo({WORKFLOW: text}), rule)

    return judged


def event_line_fact(findings: Iterable[Finding]) -> list[tuple[FindingEvent, int | None, str]]:
    return [(finding.event, finding.line, finding.fact) for finding in findings]


def fix_label_and_lines(finding: Finding) -> tuple[str, tuple[str, ...]]:
    """The fix as the output prints it, escaped: a sentence with no lines to copy, or an example's label with its lines."""
    if isinstance(finding.fix, Example):
        return printable(finding.fix.label), tuple(printable(line) for line in finding.fix.lines)
    return printable(finding.fix), ()


def assert_row_prints_finding(row: FindingRow, finding: Finding) -> None:
    """The decoded row carries the finding's event, fact, fix and lines to copy as the owners escape them."""
    assert (row.event, row.fact, (row.fix, row.copy)) == (finding.event, printable(finding.fact), fix_label_and_lines(finding))


def _words(text: str) -> set[str]:
    """The whitespace-separated tokens of `text` with the punctuation around each stripped."""
    return {token.strip(string.punctuation) for token in text.split()}


def assert_finding_vocabulary(finding: Finding) -> None:
    """ROW-7, ROW-14: no word of a fact or of a fix label is a rule id that is an identifier by its shape (it holds
    `-`) (ROW-7), and neither a fact nor a fix's sentence or label ends in a full stop (ROW-14). The one-word ids are
    also ordinary words and are judged by review; the lines to copy hold repository values and are never judged."""
    label, _ = fix_label_and_lines(finding)
    assert not finding.fact.endswith(".")
    assert not label.endswith(".")
    identifiers = {rule.value for rule in Rule if "-" in rule.value}
    assert identifiers.isdisjoint(_words(f"{finding.fact} {label}"))


def env_row_stands(printed: str) -> bool:
    """The `.env` finding of the env-file rule stands as a row of the output, with the rule's event and fact."""
    return any(row.event is FindingEvent.TRACKED and row.fact == printable(env_file.ENV_FACT) for row in finding_rows(printed, ".env"))


def check_streams(
    capsys: pytest.CaptureFixture[str], path: Path, locate_ruff: Callable[[], str] = installed_ruff
) -> tuple[int, str, str]:
    """The exit code, stdout after the release row and stderr of the check over `path`, through the real door."""
    judging = PinnedJudging()
    code = check_door(path, locate_ruff=locate_ruff, clock=lambda: 0.0, judging=judging)
    captured = capsys.readouterr()
    return code, judging.frame(captured.out), captured.err


def check_output(
    capsys: pytest.CaptureFixture[str], path: Path, locate_ruff: Callable[[], str] = installed_ruff
) -> tuple[int, str]:
    """The exit code and the whole output of the check over `path`, through the real door."""
    code, out, err = check_streams(capsys, path, locate_ruff)
    return code, out + err


def runs_apart_by_the_note(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], state: str, with_note: dict[str, str], without_note: dict[str, str], word: str
) -> tuple[tuple[int, list[str]], tuple[int, list[str]]]:
    """The exit and lines of the run over `with_note`, its one open note row of `word` left out, and of the run over
    `without_note`, both beside the baseline `DEBT_BASELINE_STATES` holds under `state`; the first run has the note, the second none."""
    baseline = {} if DEBT_BASELINE_STATES[state] is None else {BASELINE_PATH: DEBT_BASELINE_STATES[state]}
    (tmp_path / "with").mkdir()
    (tmp_path / "without").mkdir()
    code, noted = check_output(capsys, make_repo(tmp_path / "with", {**with_note, **baseline}))
    assert note_rows(noted, ".")
    without_code, plain = check_output(capsys, make_repo(tmp_path / "without", {**without_note, **baseline}))
    assert not note_rows(plain, ".")
    kept = [line for line in noted.splitlines() if " open  " not in line or word not in line]
    return (code, kept), (without_code, plain.splitlines())


def compose(*port_lines: str) -> dict[str, str]:
    body = "".join(f"      {line}\n" for line in port_lines)
    return {"compose.yaml": f"services:\n  web:\n    image: x\n    ports:\n{body}"}


def refusal_row(area: str, event: str = "not checked") -> str:
    """What an area row that could not check says before its reason (docs/output.md, Refusals)."""
    return f"  ✗ {area:<12}  {event:<14} "


def check_result(
    repo: Path, locate_ruff: Callable[[], str] = installed_ruff, locate_zizmor: Callable[[], str] | None = None,
    monotonic: Callable[[], float] = time.monotonic, named: Iterable[Area] = (), fix: check.Fix | None = None,
) -> check.CheckResult:
    """What the rule runner judged over `repo` (over the areas `named`, every one without, and under `fix` where one is
    given), before the door prints it."""
    return check.judge_repository(
        repo, locate_ruff, locate_zizmor or cli.INSTALLED_ZIZMOR, lambda _verdict, _tracked_paths: None,
        lambda _area, _scanner: nullcontext(), monotonic=monotonic, named=named, fix=fix,
    )


def clock_past_the_deadline() -> Callable[[], float]:
    """A monotonic clock whose first read starts a run's deadline and whose every later read lies past its end."""
    reads = iter([0.0])
    return lambda: next(reads, deadline.RUN_DEADLINE_SECONDS + 1.0)


def refusal_pair(repo: Path) -> str:
    """The pair a refused run ends with, as its owners spell it."""
    return f"error: {cli.refusal_error(check_result(repo).areas)}\nnext: {cli.REFUSED_AREAS_NEXT.text}\n"


def refusals_of(result: check.CheckResult) -> dict[Rule, str]:
    """Each rule that cannot judge, with its reason, as the rule runner reports it."""
    return {verdict.rule: str(verdict.refusal) for verdict in result.verdicts if verdict.refusal is not None}


def refusals(
    repo: Path, locate_ruff: Callable[[], str] = installed_ruff, locate_zizmor: Callable[[], str] | None = None,
    monotonic: Callable[[], float] = time.monotonic,
) -> dict[Rule, str]:
    """Each rule that cannot judge `repo`, with its reason, as the rule runner reports it."""
    return refusals_of(check_result(repo, locate_ruff, locate_zizmor, monotonic))


def copy_block(example: tuple[str, ...]) -> str:
    """The lone `next:` step that shows `example`, as the run's stderr holds it: the label, then each line four spaces deep."""
    return "\n".join([f"next: {report.CONFIG_EXAMPLE_LABEL}:", *(f"    {line}" for line in example)]) + "\n"


def heard(capsys: pytest.CaptureFixture[str]) -> str:
    """Everything the door printed since the last read, stdout then stderr."""
    captured = capsys.readouterr()
    return captured.out + captured.err


STOP_LINE = re.compile(r"::stop-commands::([0-9a-f]{32})")


def stop_token(stream: str) -> str:
    first_line = stream.splitlines()[0]
    match = STOP_LINE.fullmatch(first_line)
    assert match, first_line
    return match.group(1)


def compose_services(*services: tuple[str, str]) -> dict[str, str]:
    body = "".join(f"  {json.dumps(name)}:\n    image: x\n    ports: [{json.dumps(port)}]\n" for name, port in services)
    return {"compose.yaml": "services:\n" + body}


def frame_run(capsys, path: Path, **keywords) -> tuple[int, list[str], list[str]]:
    """The exit, the stdout lines after the release row and the stderr lines of the check over `path`."""
    judging = PinnedJudging()
    code = check_door(path, clock=lambda: 0.0, **{"judging": judging, **keywords})
    captured = capsys.readouterr()
    return code, judging.frame(captured.out).splitlines(), captured.err.splitlines()


CASE_TWO = {**compose_services(("web", "8080:80"), ("db", "5432")), ".env": "A=1\n"}


ROOT_ALLOWS_ENV = {"quality/config.toml": ONE_JOB + '[[root.allow]]\nentry = ".env"\nreason = "r"\nends = "#2"\n'}
