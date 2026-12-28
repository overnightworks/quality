"""What a `[tool.pyright]` table covers and checks of the tracked files, read as pyright finds its files.

pyright walks from each `include` folder and drops `exclude`; below the table's folder it always drops its default names,
and it never walks into a folder that holds a virtual environment's marker."""

import posixpath
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath

PATTERN_CHARACTERS = frozenset("*?\\")
PYTHON_SUFFIXES = (".py", ".pyi")
SKIPPED_NAMES = frozenset({"node_modules", "__pycache__"})
SKIPPED_PREFIXES = (".", "__editable__.")
ENVIRONMENT_MARKERS = ("pyvenv.cfg", "conda-meta", "bin/activate", "Scripts/activate")


def path_list(value: object) -> tuple[str, ...] | None:
    """The entries of a list of relative paths without a pattern; None for any other value."""
    if not isinstance(value, list) or not all(isinstance(entry, str) and _is_plain_relative(entry) for entry in value):
        return None
    return tuple(value)


@dataclass(frozen=True)
class Reading:
    """A table's Python files: those it checks, those it covers that pyright leaves unchecked, each with the marker, else
    the folder or file, that skips it, and those under each `exclude` entry."""

    checked: frozenset[str]
    skipped: Mapping[str, str]
    excluded: Mapping[str, tuple[str, ...]]


def read_table(folder: str, settings: Mapping[str, object], paths: Collection[str]) -> Reading:
    """What the table of `folder` ("." for the root) holding `settings` does with the tracked `paths`; an `include` or
    `exclude` that is no list of relative paths without a pattern counts as absent."""
    home = PurePosixPath(folder)
    includes = [_resolved(home, entry) for entry in path_list(settings.get("include")) or ()] or [home]
    excludes = {entry: _resolved(home, entry) for entry in path_list(settings.get("exclude")) or ()}
    present = _with_folders(paths)
    checked: set[str] = set()
    skipped: dict[str, str] = {}
    excluded: dict[str, list[str]] = {entry: [] for entry in excludes}
    for path in sorted(path for path in paths if path.endswith(PYTHON_SUFFIXES)):
        file = PurePosixPath(path)
        holding = [entry for entry, target in excludes.items() if file.is_relative_to(target)]
        for entry in holding:
            excluded[entry].append(path)
        starts = [start for start in includes if file.is_relative_to(start)]
        if holding or not starts:
            continue
        skipped_at = _marker_on_every_way(starts, file, present) or _skipped_name(home, file)
        if skipped_at is None:
            checked.add(path)
        else:
            skipped[path] = str(skipped_at)
    return Reading(frozenset(checked), skipped, {entry: tuple(files) for entry, files in excluded.items()})


def _is_plain_relative(entry: str) -> bool:
    return not PurePosixPath(entry).is_absolute() and PATTERN_CHARACTERS.isdisjoint(entry)


def _resolved(home: PurePosixPath, entry: str) -> PurePosixPath:
    return PurePosixPath(posixpath.normpath(home / entry))


def _with_folders(paths: Collection[str]) -> frozenset[str]:
    """Each path and every folder above it."""
    return frozenset(paths) | {str(folder) for path in paths for folder in PurePosixPath(path).parents}


def _marker_on_every_way(starts: list[PurePosixPath], file: PurePosixPath, present: frozenset[str]) -> PurePosixPath | None:
    """The marker that stops the first start, when every start is stopped by one before it reaches the file."""
    markers = [_marker_between(start, file, present) for start in starts]
    return None if None in markers else markers[0]


def _marker_between(start: PurePosixPath, file: PurePosixPath, present: frozenset[str]) -> PurePosixPath | None:
    """The first marker in the folders pyright walks from `start` down to the file's; a start that is the file walks none."""
    if file == start:
        return None
    folder = start
    for part in ("", *file.relative_to(start).parts[:-1]):
        folder = folder / part
        for marker in ENVIRONMENT_MARKERS:
            if str(folder / marker) in present:
                return folder / marker
    return None


def _skipped_name(home: PurePosixPath, file: PurePosixPath) -> PurePosixPath | None:
    """The first folder or file below the table's folder whose name pyright skips."""
    if not file.is_relative_to(home):
        return None
    reached = home
    for part in file.relative_to(home).parts:
        reached = reached / part
        if part in SKIPPED_NAMES or part.startswith(SKIPPED_PREFIXES):
            return reached
    return None
