"""The fleet report's library names that no other repository's production half uses: the columns, heading, rows and order
of one table, and what one repository's clone says to it.

A library's names are those only its `[[dead.library]]` declaration clears (`dead_code.library_names`). A method pytest
runs through the class that inherits it goes or stays with that class and is not listed. Another repository uses a name when
a `.py` file of its holds the name's last part as a name token and imports the declared module or one inside it.
"""

import io
import sys
import tokenize
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from enum import IntEnum
from pathlib import Path

from quality import (
    config,
    config_entries,
    dead_code,
    layout,
    output,
    pytest_fixtures,
    python_imports,
    python_lint,
    ratchet,
)
from quality.dead_reach import DeadKind
from quality.report import CannotJudge, Unparsable

COLUMNS = ("Repo", "Library", "Imported by", "Name", "Place", "Tests")
DASH = "—"
NONE = "none"
GUIDE = (
    "The rows that need action stand first. A row that other repositories' tests use needs action too, unless its module is "
    'a test kit: docs/commands.md in overnightworks/quality, "Who acts on the library table".'
)


@dataclass(frozen=True)
class FileUses:
    """One `.py` file as a consumer: its half, the dotted names it imports and its name tokens."""

    area: ratchet.Area
    imports: frozenset[str]
    names: frozenset[str]


@dataclass(frozen=True)
class Reading:
    """What one repository says to the table: the names to list per declared module, why they cannot be judged, or None,
    and its files."""

    libraries: Mapping[str, Sequence[dead_code.LibraryName]]
    refusal: str | None
    files: tuple[FileUses, ...]


class _Group(IntEnum):
    """A row's place in the order; every group before `OTHER` needs action as it stands."""

    CANNOT_JUDGE = 0
    UNUSED = 1
    OTHER = 2


@dataclass(frozen=True)
class LibraryRow:
    group: _Group
    repository: str
    library: str = DASH
    importers: str = DASH
    name: str = DASH
    path: str = ""
    line: int = 0
    tests: str = DASH

    @property
    def order(self) -> tuple[_Group, str, str, str, int, str]:
        return self.group, self.repository.lower(), self.library, self.path, self.line, self.name

    @property
    def cells(self) -> tuple[str, ...]:
        place = f"{self.path}:{self.line}" if self.path else DASH
        return self.repository, self.library, self.importers, self.name, place, self.tests


def read_repository(clone: Path, modes: Mapping[str, str], sources: Mapping[str, bytes]) -> Reading:
    """The reading of the clone: its declared libraries' names and, for every `.py` file, what it could use of another's."""
    contents = {path: sources[path] for path in python_lint.candidates(modes) if path in sources}
    files = tuple(uses for path, content in contents.items() if (uses := _file_uses(path, content)) is not None)
    try:
        libraries = config.read_document(clone).dead().libraries
        names = dead_code.library_names(modes, contents, layout.pyproject_contents(clone, modes), libraries) if libraries else {}
    except config_entries.ConfigError as error:
        return Reading({}, error.fact, files)
    except CannotJudge as error:
        return Reading({}, error.reason.fact, files)
    return Reading(names, None, files)


def _file_uses(path: str, content: bytes) -> FileUses | None:
    """None for a file Python cannot read: it adds no use."""
    try:
        statements = python_imports.import_statements(path, content)
        tokens = tokenize.generate_tokens(io.StringIO(ratchet.python_text(content)).readline)
        names = frozenset(sys.intern(token.string) for token in tokens if token.type == tokenize.NAME)
    except (Unparsable, tokenize.TokenError):
        return None
    imports = frozenset(sys.intern(dotted) for statement in statements for dotted in python_imports.imported_names(statement))
    return FileUses(ratchet.area_of(path), imports, names)


def rows(readings: Mapping[str, Reading]) -> list[LibraryRow]:
    """The rows over the readings by repository: those that cannot be judged, then those no tests use and the libraries no
    repository imports, then the rest."""
    found: list[LibraryRow] = []
    for repository, reading in readings.items():
        if reading.refusal is not None:
            found.append(LibraryRow(_Group.CANNOT_JUDGE, repository, name=f"cannot judge: {reading.refusal}"))
        for library, names in reading.libraries.items():
            found.extend(_library_rows(repository, library, names, _importers(readings, repository, library)))
    return sorted(found, key=lambda row: row.order)


def _importers(readings: Mapping[str, Reading], owner: str, library: str) -> dict[str, list[FileUses]]:
    """By each other repository that has one, its files that import the module or one inside it."""
    importing = {
        repository: [file for file in reading.files if any(python_imports.within(dotted, library) for dotted in file.imports)]
        for repository, reading in readings.items()
        if repository != owner
    }
    return {repository: files for repository, files in importing.items() if files}


def _library_rows(
    repository: str, library: str, names: Collection[dead_code.LibraryName], importers: Mapping[str, Sequence[FileUses]]
) -> list[LibraryRow]:
    count = str(len(importers))
    found = []
    for name in names:
        member = name.name.rpartition(".")[2]
        if name.kind is DeadKind.METHOD and member.startswith(pytest_fixtures.TEST_PREFIX):
            continue
        using = {(consumer, file.area) for consumer, files in importers.items() for file in files if member in file.names}
        if any(area is ratchet.Area.PRODUCTION for _, area in using):
            continue
        tests = ", ".join(sorted(consumer.partition("/")[2] for consumer, _ in using))
        group = _Group.OTHER if tests else _Group.UNUSED
        found.append(LibraryRow(group, repository, library, count, name.name, name.path, name.line, tests or NONE))
    return found or [LibraryRow(_Group.OTHER if importers else _Group.UNUSED, repository, library, count, NONE)]


def heading(found: Collection[LibraryRow], read: int, selected: int) -> str:
    listed = output.counted(sum(bool(row.path) for row in found), "name")
    needing = output.counted(sum(row.group is not _Group.OTHER for row in found), "row needs action", "rows need action")
    repositories = output.counted(selected, "repository", "repositories")
    return f"**Library names no other repository's production uses{output.SEPARATOR}{listed}{output.SEPARATOR}{needing}{output.SEPARATOR}{read} of {repositories} read**"
