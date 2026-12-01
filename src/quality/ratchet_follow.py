"""How the `size` rule's ceiling follows what git renamed: the carry of the base's entries to their new paths, the
comparison of the head against that carried base, and the `--fix` that moves the held entries with their files.

The ceiling's own table and its fix are `ratchet`'s; the file `quality/baseline.toml` is `baseline_file`'s.
"""

import copy
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, replace

from quality.baseline_file import (
    BASELINE_PATH,
    AdapterCounts,
    Baseline,
    ClonePair,
    DirectoryKey,
    JobKey,
    JobMinutes,
    Key,
    SizeEntries,
    TwinEntries,
    TwinKey,
    key_order,
    moved_adapter_counts,
)
from quality.output import SEPARATOR, counted
from quality.ratchet import RESTORE_STEP, CeilingFix, Renames, describe_value, subject
from quality.report import CannotJudge, Note, NoteEvent


@dataclass(frozen=True)
class RaisedEntry:
    """A baseline entry the head holds higher than the base; `base` is None when the head adds the entry."""

    key: Key | JobKey | DirectoryKey | TwinKey
    base: int | None
    head: int

    def describe(self) -> str:
        """The raise as a person reads it, one wording for the fix and the verdict."""
        if self.base is None:
            return f"adds {self.key.label} {self.head}"
        return f"raises {self.key.label} {self.base} -> {self.head}"


def named_paths(baseline: Baseline) -> frozenset[str]:
    """Every path a baseline names, by a size entry, a pair side, a job limit or a test twin count."""
    sides = {place.path for pair in baseline.clones or () for place in (pair.first, pair.second)}
    workflows = {key.path for key in baseline.job_minutes or ()}
    tests = {key.path for key in baseline.test_twins or ()}
    return frozenset({key.path for key in baseline.size} | sides | workflows | tests)


def _rekeyed[Entry: (Key, JobKey, TwinKey)](
    entries: dict[Entry, int], new_path: Callable[[str], str | None]
) -> dict[Entry, int]:
    """The entries with each key under the path `new_path` gives it; an entry whose path it drops is dropped."""
    return {key._replace(path=path): value for key, value in entries.items() if (path := new_path(key.path))}


def moved_path(path: str, renames: Renames, kept: Collection[str]) -> str | None:
    """Where what the base holds under `path` goes in the head's reading, None when it is dropped.

    What sits under a rename's target is a leftover of a file the base no longer has and is dropped. What sits under the
    old path moves to the target unless `kept`, the paths the head still names, holds the old path.
    """
    if path in renames.targets:
        return None
    return path if path in kept else renames.moves.get(path, path)


def carried_base(base: Baseline, renames: Renames, kept: Collection[str]) -> Baseline:
    """The base as `renames` read it, each path as `moved_path` gives it."""

    def new_path(path: str) -> str | None:
        return moved_path(path, renames, kept)

    size = _rekeyed(base.size, new_path)
    limits = base.job_minutes and _rekeyed(base.job_minutes, new_path)
    twins = base.test_twins and _rekeyed(base.test_twins, new_path)
    pairs = base.clones and {
        ClonePair.of(pair.first._replace(path=first), pair.second._replace(path=second))
        for pair in base.clones
        if (first := new_path(pair.first.path)) and (second := new_path(pair.second.path))
    }
    adapters = None if base.adapter_imports is None else moved_adapter_counts(base.adapter_imports, renames.marked_moves())[0]
    return copy.replace(
        base, size=size, job_minutes=limits, clones=None if pairs is None else frozenset(pairs), adapter_imports=adapters,
        test_twins=twins,
    )


def raised_entries(base: SizeEntries, head: SizeEntries) -> list[RaisedEntry]:
    """One baseline against another: an entry may fall or go, never rise or appear; a renamed symbol is a new one."""
    return _raised(base, head, sorted(head, key=key_order))


def raised_job_limits(base: JobMinutes, head: JobMinutes) -> list[RaisedEntry]:
    """The same for job limits, in the order the head file holds them; a renamed job is a new one."""
    return _raised(base, head, head)


def _raised[Entry: (Key, JobKey, TwinKey)](base: Mapping[Entry, int], head: Mapping[Entry, int], order: Iterable[Entry]) -> list[RaisedEntry]:
    return [RaisedEntry(key, base.get(key), head[key]) for key in order if key not in base or head[key] > base[key]]


def raised_twin_counts(base: TwinEntries, head: TwinEntries) -> list[RaisedEntry]:
    """The same for the test twin and copied test helper counts, in the order the head file holds them; a file the base
    lacks holds none."""
    return _raised(base, head, head)


def raised_adapter_counts(base: AdapterCounts, head: AdapterCounts) -> list[RaisedEntry]:
    """The same for adapter import counts, in directory order; a directory the base lacks holds 0."""
    return [RaisedEntry(DirectoryKey(path), base.get(path), head[path]) for path in sorted(head) if head[path] > base.get(path, 0)]


def added_pairs(base: frozenset[ClonePair], head: frozenset[ClonePair]) -> list[ClonePair]:
    """The pairs only the head holds, in the order the file and the lines name them; a removed pair is no loosening."""
    return sorted(head - base)


LEFT_BEHIND = "left from before the move"


def _followed_note(held: str, entry_path: str, source: str | None, target: str) -> Note:
    if entry_path == source:
        return Note(target, NoteEvent.MOVED, f"{held} from {source}")
    return Note(target, NoteEvent.DROPPED, SEPARATOR.join((held, LEFT_BEHIND)))


def _unexplained(path: str) -> CannotJudge:
    return CannotJudge(f"{BASELINE_PATH} holds entries under {path} its last commit does not explain", (RESTORE_STEP,))


@dataclass(frozen=True)
class EntryKind[Entry: (Key, JobKey, TwinKey)]:
    """How one table of the ceiling words a held entry when a rename moves it, and which entries of a rename it moves."""

    held: Callable[[Entry, int], str]
    to_move: Callable[
        [Mapping[Entry, int], Mapping[Entry, int] | None, Mapping[Entry, int] | None, str | None, str],
        tuple[dict[Entry, int], dict[Entry, int]],
    ]


def _require_placed[Entry: (Key, JobKey, TwinKey)](
    entries: Mapping[Entry, int], committed: Mapping[Entry, int], tracked: frozenset[str]
) -> None:
    """An entry the committed ceiling lacks under a path git no longer tracks has no lineage."""
    unplaced = sorted({key.path for key in entries if key.path not in tracked and key not in committed})
    if unplaced:
        raise _unexplained(unplaced[0])


def _holds[Entry: (Key, JobKey, TwinKey)](table: Mapping[Entry, int] | None, key: Entry, value: int) -> bool:
    """The table holds the entry at this value or higher."""
    return table is not None and key in table and value <= table[key]


def _group_to_move(
    held: Mapping[Key, int], committed: Mapping[Key, int], carried: Mapping[Key, int], source: str | None, target: str
) -> tuple[dict[Key, int], dict[Key, int]]:
    """The size entries under a rename's source and target, judged as one group: all of them stay when the carry holds
    them, no higher; otherwise the source's move and the target's go, and an entry the committed table does not explain
    refuses."""
    mine = {key: value for key, value in held.items() if key.path in (source, target)}
    if not raised_entries(carried, mine):
        return {}, {}
    if outside := raised_entries(committed, mine):
        raise _unexplained(outside[0].key.path)
    source_first = sorted(mine, key=lambda key: (key.path != source, key_order(key)))
    moving = {key: mine[key] for key in source_first if key.path == source}
    return moving, {key: mine[key] for key in source_first if key.path != source}


def _entries_to_move[Entry: (Key, JobKey, TwinKey)](
    held: Mapping[Entry, int],
    committed: Mapping[Entry, int] | None,
    carried: Mapping[Entry, int] | None,
    source: str | None,
    target: str,
) -> tuple[dict[Entry, int], dict[Entry, int]]:
    """The held entries a rename moves from its source and the held entries under its target that go, each judged on
    its own: a target entry the carry holds, no higher, stays unless a moved entry takes its key; any other entry the
    committed table does not explain refuses. Without a committed table nothing is compared, so the target's entries
    stay but those a moved entry takes."""
    here = {key: value for key, value in held.items() if key.path in (source, target)}
    moving: dict[Entry, int] = {}
    leftovers: dict[Entry, int] = {}
    for key, value in here.items():
        carried_already = key.path == target and _holds(carried, key, value)
        if committed is not None and not carried_already and not _holds(committed, key, value):
            raise _unexplained(key.path)
        if key.path == source:
            moving[key] = value
        elif committed is not None and not carried_already:
            leftovers[key] = value
    taken = {key._replace(path=target) for key in moving}
    leftovers.update({key: value for key, value in here.items() if key in taken})
    return moving, leftovers


SIZE_ENTRIES = EntryKind(lambda key, value: f"{subject(key)} {describe_value(key.metric, value)}", _group_to_move)
JOB_ENTRIES = EntryKind(lambda key, value: f"job {key.job} {value} minutes", _entries_to_move)
TWIN_ENTRIES = EntryKind(lambda key, value: counted(value, key.kind.noun), _entries_to_move)


def _followed_entries[Entry: (Key, JobKey, TwinKey)](
    kind: EntryKind[Entry],
    held: Mapping[Entry, int],
    committed: Mapping[Entry, int] | None,
    carried: Mapping[Entry, int] | None,
    renames: Renames,
    tracked: frozenset[str],
) -> tuple[dict[Entry, int], list[Note]]:
    """Per rename, the table's reading picks the held entries that leave the source for the target and the target's
    leftovers that go; the rest stay. Anything it cannot explain from the committed table, and an entry that table lacks
    under a path git no longer tracks, has no lineage git can show: the fix refuses before it writes. Without a
    committed table the verdict compares nothing, so the source's entries move and no leftover is judged."""
    sources = {target: source for source, target in renames.moves.items()}
    entries, changes = dict(held), []
    for target in sorted(renames.targets):
        source = sources.get(target)
        moving, leftovers = kind.to_move(held, committed, carried, source, target)
        for key in (*moving, *leftovers):
            del entries[key]
        entries.update({key._replace(path=target): value for key, value in moving.items()})
        changes += [
            _followed_note(kind.held(key, value), key.path, source, target)
            for key, value in (*moving.items(), *leftovers.items())
        ]
    if committed is not None:
        _require_placed(entries, committed, tracked)
    return entries, changes


def follow_renames(held: Baseline, committed: Baseline, renames: Renames, tracked: frozenset[str]) -> CeilingFix:
    """The held ceiling as the verdict will carry the committed one, for the size entries, the clone pairs, the job
    entries and the test twin counts alike; a table the held ceiling lacks stays lacking. The adapter import counts follow in
    `fixed_adapter_counts`, which the contract that carries the id gates."""
    carried = carried_base(committed, renames, ())  # git renamed every source out of the index, so the fix keeps none
    size, changes = _followed_entries(SIZE_ENTRIES, held.size, committed.size, carried.size, renames, tracked)
    pairs = held.clones
    if held.clones is not None:
        pairs, pair_changes = _followed_pairs(held.clones, carried.clones, renames)
        changes += pair_changes
    limits = held.job_minutes
    if held.job_minutes is not None:
        limits, limit_changes = _followed_entries(
            JOB_ENTRIES, held.job_minutes, committed.job_minutes, carried.job_minutes, renames, tracked
        )
        changes += limit_changes
    twins = held.test_twins
    if held.test_twins is not None:
        twins, twin_changes = _followed_entries(
            TWIN_ENTRIES, held.test_twins, committed.test_twins, carried.test_twins, renames, tracked
        )
        changes += twin_changes
    return CeilingFix(replace(held, size=size, clones=pairs, job_minutes=limits, test_twins=twins), tuple(changes))


def _followed_pairs(
    held: frozenset[ClonePair], carried: frozenset[ClonePair] | None, renames: Renames
) -> tuple[frozenset[ClonePair], list[Note]]:
    """Each held pair a rename touches, under its sides' new paths where the carry holds it so (any, without a
    committed table, which the verdict does not compare); one the carry lacks is a leftover and goes."""
    touched = {*renames.moves, *renames.targets}
    pairs, notes = set(), []
    for pair in sorted(held):
        if not touched & {pair.first.path, pair.second.path}:
            pairs.add(pair)
            continue
        sides = (place._replace(path=renames.moves.get(place.path, place.path)) for place in (pair.first, pair.second))
        followed = ClonePair.of(*sides)
        if carried is not None and followed not in carried:
            notes.append(Note(pair.first.path, NoteEvent.DROPPED, SEPARATOR.join((f"pair {pair.label}", LEFT_BEHIND))))
            continue
        pairs.add(followed)
        if followed != pair:
            notes.append(Note(followed.first.path, NoteEvent.MOVED, f"pair {followed.label} · was {pair.label}"))
    return frozenset(pairs), notes
