"""The `size` rule: lines and CCN per function of every tracked Python, TypeScript, JavaScript, Svelte and Vue file,
held by a baseline; the baseline file itself, `quality/baseline.toml`, is `baseline_file`'s.

lizard measures; Python's own `ast` only names each function by its qualified symbol (`Class.method`), which
lizard leaves unqualified. Both read the same text, decoded from the file's bytes the way Python reads source.
The script files' functions are `ratchet_scripts`'; a file's physical lines are counted for the report, never judged.
"""

import ast
import io
import tokenize
from collections import Counter
from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass, replace
from enum import Enum
from operator import attrgetter
from pathlib import Path, PurePosixPath

import lizard

from quality import checkout, ratchet_scripts
from quality.baseline_file import (
    BASELINE_PATH,
    FIX_COMMAND,
    Baseline,
    ClonePair,
    Key,
    Metric,
    SizeEntries,
    SizeError,
    UnknownTable,
    key_order,
)
from quality.config import GENERATED_FILE_HEADING, GeneratedFile
from quality.config_entries import delete_entry_fix
from quality.output import SEPARATOR, counted
from quality.report import CannotJudge, Finding, FindingEvent, Instruction, Note, NoteEvent, RuleResult, Unparsable
from quality.rules import Rule

RESTORE_STEP = Instruction(f"restore {BASELINE_PATH} from git, or repair it by hand")
UNKNOWN_TABLE_HINT = f"raise the gate pin to a release that knows the table, or repair {BASELINE_PATH} by hand"
RAISE_IS_BY_HAND = "a raise is a hand edit and a declared loosening"
OCCURRENCE_MARK = "#"
PARSE_ERRORS = (SyntaxError, ValueError, LookupError, RecursionError)
TEST_DIRECTORIES = frozenset({"test", "tests"})
RUNNER_TEST_DIRECTORIES = TEST_DIRECTORIES | {"__tests__"}
RUNNER_TEST_WORDS = frozenset({"test", "spec", "test-d", "spec-d"})

FUNCTION_LINES_FROM = 60
CCN_ABOVE = 15


def debt_from(metric: Metric) -> int:
    return {
        Metric.CCN: CCN_ABOVE + 1,
        Metric.FUNCTION_LINES: FUNCTION_LINES_FROM,
    }[metric]


def is_debt(metric: Metric, value: int) -> bool:
    return value >= debt_from(metric)


def describe_value(metric: Metric, value: int) -> str:
    return f"CCN {value}" if metric is Metric.CCN else f"{value} lines"


def fix_for(metric: Metric) -> str:
    return {
        Metric.CCN: f"split its branches until its CCN is {CCN_ABOVE} or less",
        Metric.FUNCTION_LINES: f"split the function below {FUNCTION_LINES_FROM} lines",
    }[metric]


class Language(Enum):
    """A language whose files the tools read by suffix: the `size` rule measures those whose functions lizard or Python reads."""

    PYTHON = "Python"
    TYPESCRIPT = "TypeScript"
    JAVASCRIPT = "JavaScript"
    SVELTE = "Svelte"
    VUE = "Vue"

    @property
    def suffixes(self) -> frozenset[str]:
        return {
            Language.PYTHON: frozenset({".py"}),
            Language.TYPESCRIPT: frozenset({".ts", ".tsx", ".mts", ".cts"}),
            Language.JAVASCRIPT: frozenset({".js", ".jsx", ".mjs", ".cjs"}),
            Language.SVELTE: frozenset({".svelte"}),
            Language.VUE: frozenset({".vue"}),
        }[self]

    def is_test_file(self, path: PurePosixPath) -> bool:
        """The directory rule is shared; the file name rule is the language's own: Python's pytest names, the
        TypeScript and JavaScript `*.test.*`, `*.spec.*`, their `-d` type-test forms and `__tests__/`, none for Svelte and Vue."""
        runner = self in {Language.TYPESCRIPT, Language.JAVASCRIPT}
        if (RUNNER_TEST_DIRECTORIES if runner else TEST_DIRECTORIES) & set(path.parts[:-1]):
            return True
        if self is Language.PYTHON:
            return path.name == "conftest.py" or is_pytest_file(path)
        return runner and bool(runner_test_words(path.name))


def is_pytest_file(path: PurePosixPath) -> bool:
    """A file pytest collects tests from by its name: `test_*.py` and `*_test.py`, in any folder."""
    return path.suffix == ".py" and (path.name.startswith("test_") or path.stem.endswith("_test"))


def runner_test_words(name: str) -> frozenset[str]:
    """The words between the first and the last `.` of `name` that a test runner reads as a test: `test`, `spec` and
    their type-test forms."""
    return RUNNER_TEST_WORDS.intersection(name.split(".")[1:-1])


LANGUAGE_OF_SUFFIX = {suffix: language for language in Language for suffix in language.suffixes}


class Area(Enum):
    PRODUCTION = "production"
    TESTS = "tests"


@dataclass(frozen=True)
class Measured:
    value: int
    line: int | None


Measurements = dict[Key, Measured]


class UnparsableSource(SizeError):
    """A tracked Python file that cannot be decoded or parsed, or a script file that is not UTF-8 or nested too deeply
    to read, so its functions cannot be measured."""


def language_of(name: str) -> Language | None:
    return LANGUAGE_OF_SUFFIX.get(PurePosixPath(name).suffix)


def measured_language(name: str) -> Language:
    return LANGUAGE_OF_SUFFIX[PurePosixPath(name).suffix]


def read_sources(root: Path, tracked: list[str]) -> dict[str, bytes]:
    """The tracked files of a table language on disk: a tracked file absent from it (deleted, sparse, a dangling link)
    is not read."""
    return checkout.read_bytes_on_disk(root, [name for name in tracked if language_of(name)])


def area_of(path: str) -> Area:
    """The area of a path in a table language."""
    posix = PurePosixPath(path)
    language = language_of(path)
    return Area.TESTS if language and language.is_test_file(posix) else Area.PRODUCTION


class FunctionSource(Enum):
    """What reads a file's functions, and so why it cannot be read:
    Python's parser or a script's UTF-8 text and nesting depth."""

    PYTHON = "not valid Python"
    SCRIPT = "not UTF-8"
    SCRIPT_TOO_DEEP = "nested too deeply to read"


@dataclass(frozen=True)
class Unparsed:
    source: FunctionSource
    reason: str

    @property
    def fact(self) -> str:
        return f"{self.source.value} ({self.reason})" if self.source is FunctionSource.PYTHON else self.source.value


def function_source(path: str) -> FunctionSource | None:
    """The one answer to whether a file gets functions measured, and by what."""
    if language_of(path) is Language.PYTHON:
        return FunctionSource.PYTHON
    if ratchet_scripts.reads_functions(PurePosixPath(path).suffix):
        return FunctionSource.SCRIPT
    return None


@dataclass(frozen=True)
class TreeMeasurement:
    """Every measured file's physical lines, and the functions of every Python file Python can parse and every script
    file that is UTF-8 and not nested too deeply; `unparsable` maps the rest of those files to why."""

    lines: dict[str, int]
    measurements: Measurements
    unparsable: dict[str, Unparsed]

    def unparsable_count(self, source: FunctionSource) -> int:
        return sum(entry.source is source for entry in self.unparsable.values())

    def complete(self) -> Measurements:
        """Holding or writing a baseline needs every function measured, so an unparsable file cannot be judged."""
        if self.unparsable:
            path = min(self.unparsable)
            raise UnparsableSource(f"{path} is {self.unparsable[path].fact}")
        return self.measurements


def measure(sources: dict[str, bytes]) -> TreeMeasurement:
    """The files whose functions are read are measured; a file's lines are counted in its bytes, so a file Python
    cannot decode still has them."""
    measured = {path: source for path, source in sources.items() if function_source(path)}
    lines = {path: len(source.splitlines()) for path, source in measured.items()}
    measurements: Measurements = {}
    unparsable: dict[str, Unparsed] = {}
    for path, source in measured.items():
        kind = function_source(path)
        try:
            functions = dict(_functions_of(path, source))
        except _unreadable_errors(kind) as error:
            too_deep = kind is FunctionSource.SCRIPT and isinstance(error, RecursionError)
            unparsable[path] = Unparsed(FunctionSource.SCRIPT_TOO_DEEP if too_deep else kind, str(error))
            continue
        measurements.update(functions)
    return TreeMeasurement(lines, measurements, unparsable)


def _unreadable_errors(source: FunctionSource | None) -> tuple[type[Exception], ...]:
    """A script file is unreadable only as non-UTF-8 text or as nested too deeply; any other error from it escapes."""
    if source is FunctionSource.SCRIPT:
        return (UnicodeDecodeError, RecursionError)
    return PARSE_ERRORS


def _functions_of(path: str, source: bytes) -> Iterator[tuple[Key, Measured]]:
    """The file's functions, once its text is read; lizard's own errors surface when the result is consumed."""
    if function_source(path) is FunctionSource.PYTHON:
        text = python_text(source)
        return _function_measurements(path, text, ast.parse(text, filename=path))
    return _script_measurements(path, PurePosixPath(path).suffix, source.decode("utf-8"))


def _script_measurements(path: str, suffix: str, text: str) -> Iterator[tuple[Key, Measured]]:
    occurrences: Counter[str] = Counter()
    for function in ratchet_scripts.script_functions(suffix, text):
        occurrences[function.name] += 1
        symbol = nth(function.name, occurrences[function.name])
        yield Key(Metric.FUNCTION_LINES, path, symbol), Measured(function.lines, function.line)
        yield Key(Metric.CCN, path, symbol), Measured(function.ccn, function.line)


def python_text(source: bytes) -> str:
    """Python's own source reading: newlines are translated on the bytes first, as CPython's tokenizer does, so
    a CR-only file has the lines Python sees both for its PEP 263 cookie and for lizard; then a cookie or a
    UTF-8 BOM names the encoding, UTF-8 otherwise."""
    source = source.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    encoding, _ = tokenize.detect_encoding(io.BytesIO(source).readline)
    return source.decode(encoding)


def _function_measurements(path: str, text: str, tree: ast.Module) -> Iterator[tuple[Key, Measured]]:
    symbols = qualified_symbols(tree)
    functions = sorted(lizard.analyze_file.analyze_source_code(path, text).function_list, key=attrgetter("start_line"))
    occurrences: Counter[str] = Counter()
    for function in functions:
        qualified = symbols.get(function.start_line, function.name)
        occurrences[qualified] += 1
        symbol = nth(qualified, occurrences[qualified])
        yield Key(Metric.FUNCTION_LINES, path, symbol), Measured(function.length, function.start_line)
        yield Key(Metric.CCN, path, symbol), Measured(function.cyclomatic_complexity, function.start_line)


def nth(symbol: str, occurrence: int) -> str:
    """A property's getter and setter, or a conditionally redefined function, share one qualified symbol; each
    keeps its own entry, numbered in source order, so the longer one cannot hide the shorter one growing."""
    return symbol if occurrence == 1 else f"{symbol}{OCCURRENCE_MARK}{occurrence}"


def qualified_symbols(tree: ast.Module) -> dict[int, str]:
    """Each function and class by its first line, named by its enclosing scopes; walked without recursion, since a tree can be
    deeper than the interpreter recurses."""
    symbols: dict[int, str] = {}
    pending: list[tuple[ast.AST, str]] = [(tree, "")]
    while pending:
        node, prefix = pending.pop()
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                symbols[child.lineno] = f"{prefix}{child.name}"
                pending.append((child, f"{prefix}{child.name}."))
            else:
                pending.append((child, prefix))
    return symbols


def debt(measurements: Measurements) -> SizeEntries:
    return {key: measured.value for key, measured in measurements.items() if is_debt(key.metric, measured.value)}


@dataclass(frozen=True)
class AreaSummary:
    """One area's physical lines and, per metric, how many functions are debt."""

    lines: int
    debt: dict[Metric, int]


def summarise(tree: TreeMeasurement) -> dict[Area, AreaSummary]:
    lines: Counter[Area] = Counter()
    debts: Counter[tuple[Area, Metric]] = Counter()
    for path, count in tree.lines.items():
        lines[area_of(path)] += count
    for key, measured in tree.measurements.items():
        if is_debt(key.metric, measured.value):
            debts[area_of(key.path), key.metric] += 1
    return {area: AreaSummary(lines[area], {metric: debts[area, metric] for metric in Metric}) for area in Area}


def language_lines(tree: TreeMeasurement) -> dict[Language, int]:
    """Every measured language with its lines, production and tests together, largest first and by name on a tie."""
    lines: Counter[Language] = Counter()
    for path, count in tree.lines.items():
        lines[measured_language(path)] += count
    return dict(sorted(lines.items(), key=lambda entry: (-entry[1], entry[0].value)))


def gone_entries(
    held: SizeEntries, tree: TreeMeasurement, tracked: frozenset[str], generated: Collection[GeneratedFile]
) -> dict[Key, str]:
    """Each held entry with no measurement that can fall, and what became of its subject; any other entry with no
    measurement stands unjudged: a path the index tracks and the disk lacks, a key no measurement makes."""
    declared = {file.path for file in generated}
    gone = {}
    for key in held.keys() - tree.measurements.keys():
        if key.path not in tracked or key.path in tree.lines:
            gone[key] = f"{subject(key)} is gone"
        elif key.path in declared:
            gone[key] = f"{subject(key)} is left out as generated"
    return gone


def compare(measurements: Measurements, baseline: SizeEntries, gone: Mapping[Key, str]) -> list[Finding]:
    """The tree on disk against the baseline; after the measured findings, each entry `gone` names can fall."""
    findings = []
    for key in sorted(measurements, key=key_order):
        measured, held = measurements[key], baseline.get(key)
        if held is None and is_debt(key.metric, measured.value):
            limit = f"debt from {describe_value(key.metric, debt_from(key.metric))}"
            findings.append(_finding(key, measured, FindingEvent.NEW_DEBT, limit, fix_for(key.metric)))
        elif held is not None and measured.value > held:
            fix = f"bring it back to {describe_value(key.metric, held)} or below"
            findings.append(_finding(key, measured, FindingEvent.GREW, f"ceiling {held}", fix))
        elif held is not None and measured.value < held:
            findings.append(_finding(key, measured, FindingEvent.CAN_FALL, f"ceiling {held}", FIX_COMMAND))
    for key in sorted(gone, key=key_order):
        fact = SEPARATOR.join((gone[key], f"ceiling {describe_value(key.metric, baseline[key])}"))
        findings.append(Finding(Rule.SIZE, key.path, None, fact, FIX_COMMAND, event=FindingEvent.CAN_FALL))
    return findings


@dataclass(frozen=True)
class Renames:
    """What git renamed between two commits: `moves` maps a source path to its target, `targets` holds every target.

    A target whose source no baseline key can name (not UTF-8) is a target without a move. `marked` holds the targets
    that are test modules carrying the registered `imports_adapter` mark at the head.
    """

    moves: Mapping[str, str]
    targets: frozenset[str]
    marked: frozenset[str] = frozenset()

    def marked_moves(self) -> dict[str, str]:
        """The moves whose target carries the registered mark."""
        return {old: new for old, new in self.moves.items() if new in self.marked}


NO_RENAMES = Renames({}, frozenset())


def renames_of(name_status: bytes) -> Renames:
    """`git diff --name-status -z` records: a status, then one path, or two for a rename or a copy.

    Only a rename counts, and a source git lists as renamed twice cannot be judged. Only a rename's two paths are decoded,
    as UTF-8 without newline translation, so a path holding a carriage return stays the path git named. A rename whose
    target is not UTF-8 is skipped, since no baseline key can name it; one whose source is not UTF-8 still clears its
    target of leftovers and carries nothing.
    """
    renamed = list(_renamed_paths(name_status))
    sources = [old_bytes for old_bytes, _ in renamed]
    if len(set(sources)) != len(sources):
        raise CannotJudge("git listed one source as renamed twice")
    moves: dict[str, str] = {}
    unnamed_sources: set[str] = set()
    for old_bytes, new_bytes in renamed:
        try:
            new = new_bytes.decode("utf-8")
        except UnicodeDecodeError:
            continue
        try:
            moves[old_bytes.decode("utf-8")] = new
        except UnicodeDecodeError:
            unnamed_sources.add(new)
    return Renames(moves, frozenset(moves.values()) | unnamed_sources)


def _renamed_paths(name_status: bytes) -> Iterator[tuple[bytes, bytes]]:
    """The (source, target) bytes of each rename record; a record cut short cannot be judged."""
    fields = name_status.split(b"\0")
    if fields.pop() != b"":
        raise CannotJudge("git's list of renamed files ended inside a record")
    records = iter(fields)
    for status in records:
        try:
            paths = [next(records), *([next(records)] if status.startswith((b"R", b"C")) else [])]
        except StopIteration:
            raise CannotJudge("git's list of renamed files ended inside a record") from None
        if status.startswith(b"R"):
            yield paths[0], paths[1]


def _finding(key: Key, measured: Measured, event: FindingEvent, limit: str, fix: str) -> Finding:
    fact = SEPARATOR.join((f"{subject(key)} has {describe_value(key.metric, measured.value)}", limit))
    return Finding(Rule.SIZE, key.path, measured.line, fact, fix, event=event)


def subject(key: Key) -> str:
    return f"function {key.symbol}"


def _fall(key: Key, held: int, value: int) -> str:
    amounts = f"CCN {held} → {value}" if key.metric is Metric.CCN else f"{held} → {value} lines"
    return f"{subject(key)} {amounts}"


FELL = frozenset({NoteEvent.LOWERED, NoteEvent.DROPPED})


@dataclass(frozen=True)
class CeilingFix:
    """What `--fix` made of the ceiling; a first recording lists no change, because every entry is new."""

    ceiling: Baseline
    changes: tuple[Note, ...]
    first: bool = False
    text_differs: bool = False  # the file's bytes are not the ceiling's rendering although no entry changed

    @property
    def changed(self) -> bool:
        return self.first or bool(self.changes) or self.text_differs

    @property
    def fell(self) -> int:
        return sum(change.event in FELL for change in self.changes)

    @property
    def moved(self) -> int:
        return sum(change.event is NoteEvent.MOVED for change in self.changes)

    @property
    def recorded(self) -> bool:
        return any(change.event is NoteEvent.RECORDED for change in self.changes)


def lower_ceiling(
    held: Baseline, measurements: Measurements, pairs: frozenset[ClonePair], gone: Mapping[Key, str]
) -> CeilingFix:
    """Each held entry falls to its measured value and goes where it is no debt; one `gone` names goes, any other with
    no measurement stands, and nothing rises or enters. A held pair the tree lost goes. A file without `[clones]`
    records its pairs: the caller has seen that git never held the table."""
    size, changes = {key: value for key, value in held.size.items() if key not in gone}, []
    for key in sorted(held.size, key=key_order):
        ceiling, measured = held.size[key], measurements.get(key)
        if measured is None or measured.value >= ceiling:
            continue
        fall = _fall(key, ceiling, measured.value)
        if is_debt(key.metric, measured.value):
            size[key] = measured.value
            changes.append(Note(key.path, NoteEvent.LOWERED, fall, measured.line))
        else:
            del size[key]
            limit = f"debt from {describe_value(key.metric, debt_from(key.metric))}"
            changes.append(Note(key.path, NoteEvent.DROPPED, SEPARATOR.join((fall, limit)), measured.line))
    changes += [Note(key.path, NoteEvent.DROPPED, gone[key]) for key in sorted(gone, key=key_order)]
    if held.clones is None:
        recorded = Note(BASELINE_PATH, NoteEvent.RECORDED, counted(len(pairs), "clone pair"))
        return CeilingFix(replace(held, size=size, clones=pairs), (*changes, recorded))
    changes += [Note(pair.first.path, NoteEvent.DROPPED, f"pair {pair.label} is gone") for pair in sorted(held.clones - pairs)]
    return CeilingFix(replace(held, size=size, clones=held.clones & pairs), tuple(changes))


def after_fix(result: RuleResult, fix: CeilingFix) -> RuleResult:
    findings = [
        replace(finding, fix=f"{finding.fix}; {RAISE_IS_BY_HAND}") if finding.event is FindingEvent.GREW else finding
        for finding in result.findings
    ]
    return RuleResult(findings, result.extent, result.measured_only, (*result.notes, *fix.changes))


def head_step(error: SizeError) -> Instruction:
    """What the head can do about its own unreadable baseline; the base is not the pull request's to rewrite."""
    return Instruction(UNKNOWN_TABLE_HINT) if isinstance(error, UnknownTable) else RESTORE_STEP


def complete(tree: TreeMeasurement) -> Measurements:
    """Holding a baseline needs every function measured, so an unparsable file cannot be judged."""
    try:
        return tree.complete()
    except UnparsableSource as error:
        raise Unparsable(str(error)) from error


def without_generated(tree: TreeMeasurement, generated: Collection[GeneratedFile]) -> TreeMeasurement:
    """The tree the size rule judges and the baseline records: the declared files' measurements and unparsable
    entries are left out."""
    declared = {file.path for file in generated}
    return TreeMeasurement(
        {path: count for path, count in tree.lines.items() if path not in declared},
        {key: measured for key, measured in tree.measurements.items() if key.path not in declared},
        {path: entry for path, entry in tree.unparsable.items() if path not in declared},
    )


def _stale_declarations(tree: TreeMeasurement, generated: Collection[GeneratedFile]) -> list[Finding]:
    """A declaration that leaves out no debt exempts nothing. What an unreadable file leaves out is unknown, so its
    declaration stands."""
    indebted_or_unread = {key.path for key in debt(tree.measurements)} | tree.unparsable.keys()
    return [
        Finding(
            Rule.SIZE,
            file.path,
            None,
            f"{GENERATED_FILE_HEADING} "
            + ("leaves out no debt" if file.path in tree.lines else "matches no tracked file in a measured language"),
            delete_entry_fix(GENERATED_FILE_HEADING),
            event=FindingEvent.UNUSED,
        )
        for file in generated
        if file.path not in indebted_or_unread
    ]


def _unmeasured_notes(unparsable: Mapping[str, Unparsed]) -> tuple[Note, ...]:
    return tuple(Note(path, NoteEvent.NOT_MEASURED, unparsable[path].source.value) for path in sorted(unparsable))


def check_size(
    tree: TreeMeasurement, baseline: Baseline | None, generated: Collection[GeneratedFile], tracked: frozenset[str]
) -> RuleResult:
    """Report-only without a baseline; with one, the tree on disk must hold it. A declared file is left out of
    either, and a declaration that leaves out no debt is a finding."""
    stale = _stale_declarations(tree, generated)
    judged = without_generated(tree, generated)
    if baseline is None:
        return RuleResult(stale, len(debt(judged.measurements)), True, _unmeasured_notes(judged.unparsable))
    measurements = complete(judged)
    gone = gone_entries(baseline.size, judged, tracked, generated)
    return RuleResult([*stale, *compare(measurements, baseline.size, gone)], len(baseline.size), False)
