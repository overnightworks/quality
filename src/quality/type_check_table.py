"""What a `[tool.pyright]` table covers and checks of the tracked files, read as pyright finds its files.

pyright walks from each `include` folder and drops `exclude`; below the table's folder it always drops its default names,
and it never walks into a folder that holds a virtual environment's marker."""

import posixpath
import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath, PureWindowsPath
from typing import cast

MODE_KEY = "typeCheckingMode"
# The mode that checks strictly, and the key that lists what a table in another mode checks so.
STRICT = "strict"
PATTERN_CHARACTERS = frozenset("*?\\")
# What the wildcards of a `strict` entry stand for, within one name and, for `**`, as any folders without a leading dot.
WILDCARDS = {"*": "[^/]*", "?": "[^/]"}
ANY_FOLDERS = r"(/[^/.][^/]*)*?"
PYTHON_SUFFIXES = (".py", ".pyi")
SKIPPED_NAMES = frozenset({"node_modules", "__pycache__"})
SKIPPED_PREFIXES = (".", "__editable__.")
ENVIRONMENT_MARKERS = ("pyvenv.cfg", "conda-meta", "bin/activate", "Scripts/activate")


def path_list(value: object) -> tuple[str, ...] | None:
    """The entries of a list of relative paths without a pattern; None for any other value."""
    if not isinstance(value, list):
        return None
    items = cast("list[object]", value)
    entries = tuple(entry for entry in items if isinstance(entry, str) and _is_plain_relative(entry))
    return entries if len(entries) == len(items) else None


@dataclass(frozen=True)
class Reading:
    """A table's Python files: those it checks, those it covers that pyright leaves unchecked, each with the marker, else
    the folder or file, that skips it, and those under each `exclude` entry."""

    checked: frozenset[str]
    skipped: Mapping[str, str]
    excluded: Mapping[str, tuple[str, ...]]


def read_table(
    root: PurePosixPath, folder: str, settings: Mapping[str, object], paths: Collection[str], submodules: Collection[str]
) -> Reading:
    """What the table of `folder` ("." for the repository's own) holding `settings` does with the tracked `paths` of the
    repository that stands at `root`, whose `submodules` are folders of unlisted content; an `include` or `exclude` that is
    no list of relative paths without a pattern counts as absent."""
    home = PurePosixPath(folder)
    python = sorted(path for path in paths if path.endswith(PYTHON_SUFFIXES))
    excluded = {entry: _files_under(python, _resolved(root, home, entry)) for entry in path_list(settings.get("exclude")) or ()}
    includes = [_resolved(root, home, entry) for entry in path_list(settings.get("include")) or ()] or [home]
    present = _with_folders([*paths, *submodules])
    skip_points = {
        path: _marker_on_every_way(starts, PurePosixPath(path), present) or _skipped_name(home, PurePosixPath(path))
        for path, starts in _covered(python, includes, excluded).items()
    }
    checked = frozenset(path for path, point in skip_points.items() if point is None)
    return Reading(checked, {path: str(point) for path, point in skip_points.items() if point is not None}, excluded)


def strictly_checked(
    root: PurePosixPath, folder: str, settings: Mapping[str, object], paths: Collection[str], submodules: Collection[str]
) -> frozenset[str]:
    """The files the table of `folder` checks strictly, its arguments as `read_table`'s: every file it checks in mode
    `strict`, else those of them that an entry of its `strict` list matches, or a folder of theirs."""
    checked = read_table(root, folder, settings, paths, submodules).checked
    if settings.get(MODE_KEY) == STRICT:
        return checked
    patterns = _strict_patterns(root / folder, settings.get(STRICT))
    return frozenset(path for path in checked if any(pattern.match(str(root / path)) for pattern in patterns))


def _strict_patterns(home: PurePosixPath, value: object) -> list[re.Pattern[str]]:
    """The entries of a `strict` list as pyright matches them: unlike `include` and `exclude` here, patterns are read, and an
    entry that is no relative path counts as absent alone."""
    entries = cast("list[object]", value) if isinstance(value, list) else []
    return [_pattern(home, entry) for entry in entries if isinstance(entry, str) and not entry.startswith("/")]


def _pattern(home: PurePosixPath, entry: str) -> re.Pattern[str]:
    """What matches the path `entry` names from `home`, and every path below it."""
    names = posixpath.normpath(home / entry.replace("\\", "/")).split("/")[1:]
    return re.compile(
        "".join(
            ANY_FOLDERS if name == "**" else "/" + "".join(WILDCARDS.get(character, re.escape(character)) for character in name)
            for name in names
        )
        + "(/|$)"
    )


def _files_under(python: list[str], folder: PurePosixPath) -> tuple[str, ...]:
    return tuple(path for path in python if PurePosixPath(path).is_relative_to(folder))


def _covered(
    python: list[str], includes: list[PurePosixPath], excluded: Mapping[str, tuple[str, ...]]
) -> dict[str, list[PurePosixPath]]:
    """Each Python file under an `include` entry and no `exclude` entry, with the entries it is under."""
    left_out = {path for held in excluded.values() for path in held}
    under = {path: [start for start in includes if PurePosixPath(path).is_relative_to(start)] for path in python}
    return {path: starts for path, starts in under.items() if starts and path not in left_out}


def _is_plain_relative(entry: str) -> bool:
    # pyright reads an entry with a drive prefix as rooted on every system.
    rooted = PurePosixPath(entry).is_absolute() or PureWindowsPath(entry).drive
    return not rooted and PATTERN_CHARACTERS.isdisjoint(entry)


def _resolved(root: PurePosixPath, home: PurePosixPath, entry: str) -> PurePosixPath:
    """`entry` of the table of `home` as a path of the repository, read on disk as pyright reads it: a folder that holds the
    repository is ".", and one outside it holds no tracked file."""
    target = PurePosixPath(posixpath.normpath(root / home / entry))
    if root.is_relative_to(target):
        return PurePosixPath()
    return target.relative_to(root) if target.is_relative_to(root) else target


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
