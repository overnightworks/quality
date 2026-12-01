"""The `test-twin` rule: tests in one file that differ only in their literals, and test helpers copied into other test
files, counted per test file: the twins beyond the first of each group, and each file a copied helper stands in. Without a
`[test_twins]` table in the baseline the rule only reports, as one `open` note under the debt area; with it each file's
counts are held so that they only fall.

A function is the token stream `clones.tokens` gives it. A test is a function whose name starts with `test` in a test
file, wherever it stands; every other function of a test file is a helper. Tests of one file whose streams are equal with
names kept and literals folded, from 12 tokens, are a group. Helpers of two or more files whose streams are equal with
names and literals kept, from 8 tokens, are a group, unless `clone` already counts it: its stream with names and literals
folded holds `clones.MIN_TOKENS`. A case table stands in a decorator, which no stream holds.
"""

import ast
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from quality import clones
from quality.baseline_file import (
    BASELINE_PATH,
    FIX_COMMAND,
    Baseline,
    TwinEntries,
    TwinKey,
    lowered_count_note,
    twin_totals,
)
from quality.output import SEPARATOR, counted
from quality.report import (
    CannotJudge,
    Finding,
    FindingEvent,
    Instruction,
    Note,
    NoteEvent,
    RuleResult,
    TwinExtent,
    TwinKind,
)
from quality.rules import Rule

MIN_TEST_TOKENS = 12
MIN_HELPER_TOKENS = 8
NOTE_PATH = "."
MISSING_FILE_STEP = Instruction("check out the file, or stage its deletion with git rm")
FIXES = {
    TwinKind.TWINS: "make the twins one parametrized test whose case ids name the behaviours",
    TwinKind.HELPERS: "give the helper one home in conftest.py or a support module and import it",
}


@dataclass(frozen=True)
class TwinPlace:
    """A twin or a copied helper: the line it stands at and what a finding says of it."""

    line: int
    fact: str


@dataclass(frozen=True)
class TwinCounts:
    """Per test file, in line order, the twins beyond the first of each group and the copied helper groups the file stands
    in."""

    test_places: Mapping[str, tuple[TwinPlace, ...]]
    helper_places: Mapping[str, tuple[TwinPlace, ...]]

    @property
    def tests(self) -> dict[str, int]:
        return {path: len(places) for path, places in self.test_places.items()}

    @property
    def helpers(self) -> dict[str, int]:
        return {path: len(places) for path, places in self.helper_places.items()}

    def places(self, kind: TwinKind) -> Mapping[str, tuple[TwinPlace, ...]]:
        return self.test_places if kind is TwinKind.TWINS else self.helper_places

    @property
    def entries(self) -> TwinEntries:
        """The counts as the baseline holds them."""
        return {TwinKey(path, kind): len(places) for kind in TwinKind for path, places in self.places(kind).items()}


def count_twins(sources: dict[str, bytes]) -> TwinCounts:
    """The twins and copied helpers per file over the Python test files among `sources`; a file Python cannot parse has none."""
    tests: defaultdict[tuple[str, tuple[str, ...]], list[clones.FUNCTION_NODES]] = defaultdict(list)
    helpers: defaultdict[tuple[str, ...], defaultdict[str, list[clones.FUNCTION_NODES]]] = defaultdict(lambda: defaultdict(list))
    clone_counted: set[tuple[str, ...]] = set()
    for path, tree in clones.python_test_trees(sources):
        for function in (node for node in ast.walk(tree) if isinstance(node, clones.FUNCTION_NODES)):
            if clones.is_test_function(function):
                if len(stream := clones.tokens(function, names_kept=True, literals_kept=False)) >= MIN_TEST_TOKENS:
                    tests[path, tuple(stream)].append(function)
            elif len(stream := clones.tokens(function, names_kept=True, literals_kept=True)) >= MIN_HELPER_TOKENS:
                helpers[key := tuple(stream)][path].append(function)
                if clones.unit_stream(function) is not None:
                    clone_counted.add(key)
    return TwinCounts(_twin_places(tests), _helper_places(helpers, clone_counted))


def _in_line_order(places: Mapping[str, list[TwinPlace]]) -> dict[str, tuple[TwinPlace, ...]]:
    return {path: tuple(sorted(found, key=lambda place: place.line)) for path, found in places.items() if found}


def _twin_places(tests: Mapping[tuple[str, tuple[str, ...]], list[clones.FUNCTION_NODES]]) -> dict[str, tuple[TwinPlace, ...]]:
    places: defaultdict[str, list[TwinPlace]] = defaultdict(list)
    for (path, _), group in tests.items():
        first, *repeats = sorted(group, key=lambda function: function.lineno)
        places[path] += [TwinPlace(function.lineno, f"test {function.name} repeats {first.name}") for function in repeats]
    return _in_line_order(places)


def _helper_places(
    helpers: Mapping[tuple[str, ...], Mapping[str, list[clones.FUNCTION_NODES]]], clone_counted: set[tuple[str, ...]]
) -> dict[str, tuple[TwinPlace, ...]]:
    places: defaultdict[str, list[TwinPlace]] = defaultdict(list)
    for stream, in_files in helpers.items():
        if len(in_files) > 1 and stream not in clone_counted:
            for path, group in in_files.items():
                first = min(group, key=lambda function: function.lineno)
                other = min(name for name in in_files if name != path)
                places[path].append(TwinPlace(first.lineno, f"helper {first.name} is also in {other}"))
    return _in_line_order(places)


def missing_tests(sources: Mapping[str, bytes], tracked: Iterable[str]) -> list[str]:
    """The tracked Python test files the tree lacks, in path order."""
    return sorted(path for path in tracked if clones.is_python_test(path) and path not in sources)


def require_read(sources: Mapping[str, bytes], tracked: Iterable[str]) -> None:
    """With the table a test file the tree lacks can hide the copy partner of another file's helper, so it is not judged around."""
    if missing := missing_tests(sources, tracked):
        names = missing[0] if len(missing) == 1 else f"{missing[0]} and {len(missing) - 1} more"
        raise CannotJudge(f"test twins cannot be judged, {names} {'is' if len(missing) == 1 else 'are'} not on disk", (MISSING_FILE_STEP,))


def recordable(sources: Mapping[str, bytes], tracked: list[str]) -> TwinEntries | None:
    """The counts a recording holds, None where the tree holds no Python test file or lacks one of them."""
    if not any(clones.is_python_test(path) for path in tracked) or missing_tests(sources, tracked):
        return None
    return count_twins(dict(sources)).entries


def lowered(held: TwinEntries, tracked: Iterable[str], sources: dict[str, bytes]) -> tuple[TwinEntries, list[Note]]:
    """The held counts each fallen to the measured one, with a note for every change; a kind at zero and a file git no
    longer tracks go, and a count never rises."""
    measured, kept, notes = count_twins(sources).entries, frozenset(tracked), []
    entries: TwinEntries = {}
    for key in sorted(held, key=lambda entry: (entry.path, entry.kind.value)):
        count = held[key]
        if key.path not in kept:
            notes.append(Note(key.path, NoteEvent.DROPPED, SEPARATOR.join(("file is gone", f"was {counted(count, key.kind.noun)}"))))
            continue
        now = min(count, measured.get(key, 0))
        if now < count:
            notes.append(lowered_count_note(key.path, count, now, f"{key.kind.noun}s"))
        if now:
            entries[key] = now
    return entries, notes


def check_test_twins(sources: dict[str, bytes], tracked: list[str], baseline: Baseline | None) -> RuleResult:
    """Without a `[test_twins]` table the note with both counts, a count of zero left out and no note when both are zero; no
    finding, extent 0. With it the findings and an extent of the held counts, and a tracked test file the tree lacks
    refuses the rule."""
    found = count_twins(sources)
    held = None if baseline is None else baseline.test_twins
    if held is None:
        facts = [
            counted(total, kind.noun)
            for kind, counts in ((TwinKind.TWINS, found.tests), (TwinKind.HELPERS, found.helpers))
            if (total := sum(counts.values()))
        ]
        notes = (Note(NOTE_PATH, NoteEvent.OPEN, " · ".join(facts)),) if facts else ()
        return RuleResult([], 0, False, notes)
    require_read(sources, tracked)
    extent = TwinExtent(twin_totals(held))
    return RuleResult(_findings(found, held), extent, False)


def _findings(found: TwinCounts, held: TwinEntries) -> list[Finding]:
    """A file above its count is `grew`, one without an entry `new debt`, at its last twin or copied helper; a held count
    above the measured one is `can fall` at the baseline."""
    grown: list[Finding] = []
    can_fall: list[Finding] = []
    for kind in TwinKind:
        places = found.places(kind)
        ceilings = {key.path: count for key, count in held.items() if key.kind is kind}
        grown += _grown(kind, places, ceilings)
        can_fall += _can_fall(kind, places, ceilings)
    return [*sorted(grown, key=lambda finding: (finding.path, finding.line or 0)), *can_fall]


def _grown(kind: TwinKind, places: Mapping[str, tuple[TwinPlace, ...]], ceilings: dict[str, int]) -> list[Finding]:
    grown: list[Finding] = []
    for path, in_file in sorted(places.items()):
        if (ceiling := ceilings.get(path, 0)) < len(in_file):
            event = FindingEvent.GREW if path in ceilings else FindingEvent.NEW_DEBT
            fact = SEPARATOR.join((in_file[-1].fact, counted(len(in_file), kind.noun), f"ceiling {ceiling}"))
            grown.append(Finding(Rule.TEST_TWIN, path, in_file[-1].line, fact, FIXES[kind], event=event))
    return grown


def _can_fall(kind: TwinKind, places: Mapping[str, tuple[TwinPlace, ...]], ceilings: dict[str, int]) -> list[Finding]:
    can_fall: list[Finding] = []
    for path, ceiling in sorted(ceilings.items()):
        if (measured := len(places.get(path, ()))) < ceiling:
            fact = SEPARATOR.join((path, counted(measured, kind.noun), f"ceiling {ceiling}"))
            can_fall.append(Finding(Rule.TEST_TWIN, BASELINE_PATH, None, fact, FIX_COMMAND, event=FindingEvent.CAN_FALL))
    return can_fall
