"""The dead-code rule: a production name that no production line uses.

vulture's visitor runs over the trees quality parsed from the production half, with no scan, no repository setting and no
whitelist; `dead_reach` clears what Python, a framework or a declared entry point reads. This is the one module that
imports vulture.
"""

import ast
from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from vulture.core import Vulture

from quality import dead_reach, layout, naming, python_imports, ratchet
from quality.config_allowances import (
    DEAD_ALLOWANCE_HEADING,
    DEAD_LIBRARY_HEADING,
    DeadAllowance,
    DeadLibrary,
    DeadTable,
)
from quality.config_entries import CONFIG_PATH, delete_entry_fix, entry_name, toml_string
from quality.dead_reach import DeadKind
from quality.output import SEPARATOR
from quality.report import CannotJudge, Finding, FindingEvent, Instruction, Note, NoteEvent, RuleResult, Unparsable
from quality.rules import Rule

FIX = "delete it or use it from production code"
ALLOWABLE_FIX = f"{FIX}, or declare its reach in a {DEAD_ALLOWANCE_HEADING} entry of {CONFIG_PATH}"
SYNTHETIC_MODULE = "module.py"
LIBRARY_FACT = "library"


class _CreditsNothing(Vulture):
    """vulture's visitor whose `__all__` handling credits no name: a listing in `__all__` is no use."""

    def visit_Assign(self, node: ast.Assign) -> None:
        """Nothing: vulture's own visit credits the names of a list or tuple assigned to `__all__`."""


@dataclass(frozen=True, order=True)
class _Unused:
    path: str
    line: int
    name: str
    kind: DeadKind


def check_dead_code(
    modes: Mapping[str, str], contents: Mapping[str, bytes], pyprojects: Mapping[str, bytes], table: DeadTable
) -> RuleResult:
    """The production names of `contents` that no production file uses, which `modes` (the index) places among the modules
    of its repository and `pyprojects` name as `[project.scripts]` targets, less what the libraries and allowances of
    `[dead]` clear. A file Python cannot parse, or one nested too deeply to walk, is `Unparsable`; an entry that names a
    module or file the repository lacks cannot be judged. Findings are sorted by path, line and name; the extent counts the
    production files."""
    production = _read_production(modes, contents, pyprojects, table.libraries, table.allowances)
    reach = production.reach
    remaining = [item for item in production.unused if not reach.reached(item.path, item.kind, item.name, item.line)]
    allowed = _Allowed(table.allowances, remaining, reach)
    findings = [*(_finding(item, allowed.fix_of(item)) for item in remaining if not allowed.clears(item)), *allowed.entry_findings()]
    notes = [*allowed.notes(), *(_library_note(library, production.library_paths[library.module]) for library in table.libraries)]
    return RuleResult(sorted(findings, key=_order), len(production.judged), False, tuple(notes))


@dataclass(frozen=True, order=True)
class LibraryName:
    """A name only a library's declaration clears: its file, its first line there and `name`, the top-level name or
    `Class.member`."""

    path: str
    line: int
    name: str


def library_names(
    modes: Mapping[str, str], contents: Mapping[str, bytes], pyprojects: Mapping[str, bytes], libraries: Collection[DeadLibrary]
) -> dict[str, list[LibraryName]]:
    """Per declared module, the names the rule would report without its declaration and no other reach clears: one per
    name and file, an import apart from a definition."""
    production = _read_production(modes, contents, pyprojects, libraries, ())
    found: dict[tuple[str, str, bool], LibraryName] = {}
    for item in production.unused:
        name = production.reach.only_library(item.path, item.kind, item.name, item.line)
        if name is not None:
            found.setdefault((item.path, name, item.kind is DeadKind.IMPORT), LibraryName(item.path, item.line, name))
    return {
        library.module: [name for name in found.values() if python_imports.within(production.names[name.path], library.module)]
        for library in libraries
    }


@dataclass(frozen=True)
class _Production:
    """The production half as the rule reads it: the judged files, the module of each file, the file of each declared
    library, what vulture reports, sorted, and the reaches over the same trees."""

    judged: list[str]
    names: Mapping[str, str]
    library_paths: Mapping[str, str]
    unused: list[_Unused]
    reach: dead_reach.Reach


def _read_production(
    modes: Mapping[str, str],
    contents: Mapping[str, bytes],
    pyprojects: Mapping[str, bytes],
    libraries: Collection[DeadLibrary],
    allowances: Collection[DeadAllowance],
) -> _Production:
    judged = sorted(path for path in contents if ratchet.area_of(path) is ratchet.Area.PRODUCTION)
    names = layout.module_names(modes)
    library_paths = _library_paths(libraries, names)
    _require_judged(allowances, judged)
    trees = {path: python_imports.readable(path, contents[path]) for path in judged}
    unused = sorted(_unused(trees))
    classes = {(item.path, item.line) for item in unused if item.kind is DeadKind.CLASS}
    reach = dead_reach.Reach(trees, names, _script_targets(pyprojects), {library.module for library in libraries}, classes)
    return _Production(judged, names, library_paths, unused, reach)


def _order(finding: Finding) -> tuple[str, int]:
    """Where a finding stands; the sort is stable, so findings on one line keep the order of their names."""
    return finding.path, finding.line or 0


def _finding(item: _Unused, fix: str) -> Finding:
    return Finding(Rule.DEAD_CODE, item.path, item.line, f"{item.kind.word} {item.name}", fix, event=FindingEvent.DEAD)


def _library_note(library: DeadLibrary, path: str) -> Note:
    return Note(path, NoteEvent.ALLOWED, SEPARATOR.join((LIBRARY_FACT, library.reason)))


def _library_paths(libraries: Collection[DeadLibrary], names: Mapping[str, str]) -> dict[str, str]:
    """The file of each declared module, by its dotted name; a module the repository lacks cannot be judged."""
    files = {module: path for path, module in names.items()}
    for library in libraries:
        if library.module not in files:
            raise _refusal(DEAD_LIBRARY_HEADING, library.position, f"module = {toml_string(library.module)}", "a module of the repository")
    return files


def _require_judged(allowances: Collection[DeadAllowance], judged: Collection[str]) -> None:
    for allowance in allowances:
        if allowance.path not in judged:
            raise _refusal(DEAD_ALLOWANCE_HEADING, allowance.position, f"path = {toml_string(allowance.path)}", "a tracked production .py file")


def _refusal(heading: str, position: int, key: str, wanted: str) -> CannotJudge:
    return CannotJudge(
        f"{CONFIG_PATH} {entry_name(heading, position)} names {key}, which is not {wanted}",
        (Instruction(f"name {wanted}, or delete the entry"),),
    )


@dataclass(frozen=True)
class _Cover:
    """One allowance and the findings it covers: the definitions its name reaches that no reach or library cleared."""

    allowance: DeadAllowance
    items: tuple[_Unused, ...]

    @property
    def clears(self) -> bool:
        return 0 < len(self.items) <= self.allowance.count


class _Allowed:
    """What the `[[dead.allow]]` entries do to the findings that stand: each entry clears the findings it covers when they
    number at most its count, and is a finding itself when it covers none or fewer."""

    def __init__(self, allowances: Collection[DeadAllowance], remaining: Sequence[_Unused], reach: dead_reach.Reach) -> None:
        self._reach = reach
        self._covers = [_Cover(allowance, tuple(item for item in remaining if self._covers_item(allowance, item))) for allowance in allowances]

    def _covers_item(self, allowance: DeadAllowance, item: _Unused) -> bool:
        allowable = self._reach.allowable(item.path, item.kind, item.name, item.line)
        if allowable is None:
            return False
        return allowance.key in allowable.classes or (item.path, allowable.name) == allowance.key

    def clears(self, item: _Unused) -> bool:
        return any(cover.clears and item in cover.items for cover in self._covers)

    def fix_of(self, item: _Unused) -> str:
        """The way out of a finding that stands: the count that bounds it where an entry covers it, else the allowance that could."""
        for cover in self._covers:
            if item in cover.items:
                return (
                    f"remove the cause so that at most {cover.allowance.count} remain, the count of its "
                    f"{DEAD_ALLOWANCE_HEADING} entry in {CONFIG_PATH}"
                )
        return ALLOWABLE_FIX if self._reach.allowable(item.path, item.kind, item.name, item.line) is not None else FIX

    def notes(self) -> list[Note]:
        cleared: set[_Unused] = set()
        notes = []
        for cover in self._covers:
            if cover.clears:
                for item in (found for found in cover.items if found not in cleared):
                    cleared.add(item)
                    notes.append(Note(item.path, NoteEvent.ALLOWED, SEPARATOR.join((cover.allowance.name, cover.allowance.reached_by)), item.line))
        return notes

    def entry_findings(self) -> list[Finding]:
        """The finding about each entry that clears nothing, or fewer than its count."""
        return [finding for cover in self._covers if (finding := _entry_finding(cover)) is not None]


def _entry_finding(cover: _Cover) -> Finding | None:
    allowance, found = cover.allowance, len(cover.items)
    where = f"{allowance.name} in {allowance.path}"
    if not found:
        return Finding(Rule.DEAD_CODE, CONFIG_PATH, None, f"{where} matches no finding", delete_entry_fix(DEAD_ALLOWANCE_HEADING), event=FindingEvent.UNUSED)
    if cover.clears and found < allowance.count:
        return Finding(
            Rule.DEAD_CODE, CONFIG_PATH, None, f"{where} allows {allowance.count} and has {found}",
            f"lower count to {found} on its {DEAD_ALLOWANCE_HEADING} entry in {CONFIG_PATH}", event=FindingEvent.CAN_FALL,
        )
    return None


def _script_targets(pyprojects: Mapping[str, bytes]) -> Collection[naming.Target]:
    return {
        script.target
        for path, content in pyprojects.items()
        for script in naming.scripts(naming.parsed_pyproject(path, content))
        if script.target is not None
    }


def _unused(trees: Mapping[str, ast.Module]) -> list[_Unused]:
    """vulture's report over `trees`, each file under a synthetic rooted name, so neither where the checkout lies nor a
    `test*` folder or file name makes vulture take a production file for a test; only its `__init__.py` import convention
    stays."""
    vulture = _CreditsNothing()
    vulture.noqa_lines = defaultdict(set)
    paths: dict[Path, str] = {}
    for index, (path, tree) in enumerate(trees.items()):
        is_package = PurePosixPath(path).name == layout.INIT_FILE
        vulture.filename = Path("/", str(index), layout.INIT_FILE if is_package else SYNTHETIC_MODULE)
        paths[vulture.filename] = path
        try:
            vulture.visit(tree)
        except RecursionError as error:
            raise Unparsable(f"{path} is {ratchet.FunctionSource.SCRIPT_TOO_DEEP.value}") from error
    return [_Unused(paths[item.filename], item.first_lineno, item.name, DeadKind(item.typ)) for item in vulture.get_unused_code()]
