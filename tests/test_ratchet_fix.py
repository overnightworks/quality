"""The ceiling `--fix` builds: what falls, what goes, what stays and what never enters."""

import pytest

from quality.baseline_file import (
    ClonePair,
    JobKey,
    Key,
    Metric,
    Place,
    load_baseline,
    render_baseline,
)
from quality.ratchet import Measured, lower_ceiling
from quality.report import Note, NoteEvent
from tests.support.baselines import ceiling


def size_key(metric: Metric, symbol: str) -> Key:
    return Key(metric, "src/a.py", symbol)


def pair(first: str, second: str) -> ClonePair:
    return ClonePair.of(Place("src/a.py", first), Place(f"src/{second}.py", first))


def fixed(held: dict[Key, int], measured: dict[Key, int | None], pairs=frozenset(), held_pairs=frozenset(), gone=None):
    measurements = {key: Measured(value, 3) for key, value in measured.items() if value is not None}
    return lower_ceiling(ceiling(held, held_pairs), measurements, pairs, gone or {})


@pytest.mark.parametrize(
    ("key", "held", "measured", "expected"),
    [
        pytest.param(size_key(Metric.FUNCTION_LINES, "work"), 90, 75, 75, id="fell"),
        pytest.param(size_key(Metric.FUNCTION_LINES, "work"), 90, 90, 90, id="equal"),
        pytest.param(size_key(Metric.FUNCTION_LINES, "work"), 90, 100, 90, id="grew"),
        pytest.param(size_key(Metric.FUNCTION_LINES, "work"), 90, None, 90, id="no measurement, not gone, stands"),
        pytest.param(size_key(Metric.FUNCTION_LINES, "work"), 90, 59, None, id="below the threshold"),
        pytest.param(size_key(Metric.FUNCTION_LINES, "work"), 90, 0, None, id="zero"),
        pytest.param(size_key(Metric.CCN, "work"), 19, 17, 17, id="ccn"),
        pytest.param(size_key(Metric.CCN, "work"), 17, 15, None, id="ccn below the threshold"),
        pytest.param(size_key(Metric.FUNCTION_LINES, "work"), 70, 62, 62, id="a function"),
    ],
)
def test_each_held_entry_falls_goes_or_stays(key, held, measured, expected):
    """FIX-3, FIX-4, FIX-5, CEILING-8: an entry falls to its measured value, goes below its threshold, stays where it
    grew and stands where nothing measures it."""
    entries = fixed({key: held}, {key: measured}, held_pairs=frozenset()).ceiling.size
    assert entries == ({} if expected is None else {key: expected})


@pytest.mark.parametrize(
    ("key", "held"),
    [
        pytest.param(size_key(Metric.FUNCTION_LINES, "work"), 70, id="a function"),
        pytest.param(size_key(Metric.CCN, "work"), 19, id="ccn"),
    ],
)
@pytest.mark.parametrize(("offset", "written_offset"), [(-1, -1), (0, 0), (1, 0)], ids=["one below", "at it", "one above"])
def test_no_entry_ever_rises(key, held, offset, written_offset):
    """FIX-3, FIX-5: an entry measured one below its held value is written one below, at it stays, and above it stays at
    its held value, in the ceiling and in the TOML it renders."""
    fix = fixed({key: held}, {key: held + offset})
    expected = {key: held + written_offset}
    assert (fix.ceiling.size, load_baseline(render_baseline(fix.ceiling)).size) == (expected, expected)


def test_a_gone_entry_is_dropped_and_noted_with_its_reason():
    """FIX-8: an entry `check` calls gone goes, noted `dropped` with the reason `check` gave."""
    function = size_key(Metric.FUNCTION_LINES, "work")
    fix = fixed({function: 90}, {}, gone={function: "function work is gone"})
    assert (fix.ceiling.size, fix.changes) == ({}, (Note("src/a.py", NoteEvent.DROPPED, "function work is gone"),))


def test_a_dropped_note_follows_the_lowered_ones_and_precedes_the_pairs():
    """FIX-3, FIX-8, FIX-9: a lowered entry, a gone entry and a gone pair each leave a note, in that order."""
    gone, function = size_key(Metric.CCN, "old"), size_key(Metric.FUNCTION_LINES, "work")
    fix = fixed({gone: 19, function: 90}, {function: 62}, held_pairs=frozenset({pair("work", "b")}), gone={gone: "function old is gone"})
    assert [(note.event, note.fact) for note in fix.changes] == [
        (NoteEvent.LOWERED, "function work 90 → 62 lines"),
        (NoteEvent.DROPPED, "function old is gone"),
        (NoteEvent.DROPPED, "pair src/a.py work <-> src/b.py work is gone"),
    ]


def test_a_new_key_never_enters():
    """FIX-6: an entry the ceiling does not hold stays out of it, however far past its threshold."""
    held, new = size_key(Metric.CCN, "work"), size_key(Metric.FUNCTION_LINES, "work")
    assert fixed({held: 19}, {held: 17, new: 90}).ceiling.size == {held: 17}


def test_a_pair_the_tree_lost_goes_and_a_new_one_stays_out():
    """FIX-9, FIX-10: a held pair the tree lost goes with a note, and a pair the tree gained stays out."""
    fix = fixed({}, {}, pairs=frozenset({pair("rest", "c")}), held_pairs=frozenset({pair("work", "b")}))
    assert fix.ceiling.clones == frozenset()
    assert Note("src/a.py", NoteEvent.DROPPED, "pair src/a.py work <-> src/b.py work is gone") in fix.changes


def test_a_file_without_clones_records_its_pairs():
    """FIX-15: a file without `[clones]` records its pairs and notes the recording."""
    fix = lower_ceiling(ceiling({}, None), {}, frozenset({pair("work", "b")}), {})
    assert fix.ceiling.clones == frozenset({pair("work", "b")})
    assert [change.event for change in fix.changes] == [NoteEvent.RECORDED]


def test_a_lowered_entry_is_noted_with_its_fall_and_a_dropped_one_with_its_threshold():
    """FIX-3, FIX-4: a lowered entry is noted with its fall and a dropped one with its fall and its threshold."""
    function, complexity = size_key(Metric.FUNCTION_LINES, "work"), size_key(Metric.CCN, "work")
    fix = fixed({function: 90, complexity: 19}, {function: 59, complexity: 17}, held_pairs=frozenset())
    assert [(note.event, note.fact) for note in fix.changes] == [
        (NoteEvent.LOWERED, "function work CCN 19 → 17"),
        (NoteEvent.DROPPED, "function work 90 → 59 lines · debt from 60 lines"),
    ]


@pytest.mark.parametrize("jobs", [None, {}, {JobKey(".github/workflows/ci.yml", "e2e"): 40}], ids=["no table", "an empty table", "an entry"])
@pytest.mark.parametrize("held_pairs", [None, frozenset()], ids=["no clone table", "a clone table"])
def test_lowering_size_entries_hands_a_held_job_table_on_unchanged(jobs, held_pairs):
    """TIMEOUT-17, FIX-31: a fix that lowers, drops or records leaves the job table as it was held."""
    function = size_key(Metric.FUNCTION_LINES, "work")
    fix = lower_ceiling(ceiling({function: 90}, held_pairs, jobs), {function: Measured(75, 3)}, frozenset(), {})
    assert (fix.ceiling.size, fix.ceiling.job_minutes) == ({function: 75}, jobs)
