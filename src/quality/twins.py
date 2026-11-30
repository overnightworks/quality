"""The `test-twin` rule: tests in one file that differ only in their literals, and test helpers copied into other test
files. The rule only reports, as one `open` note under the debt area, counted per test file: the twins beyond the first of
each group, and each file a copied helper stands in.

A function is the token stream `clones.tokens` gives it. A test is a function whose name starts with `test` in a test
file, wherever it stands; every other function of a test file is a helper. Tests of one file whose streams are equal with
names kept and literals folded, from 12 tokens, are a group. Helpers of two or more files whose streams are equal with
names and literals kept, from 8 tokens, are a group, unless `clone` already counts it: its stream with names and literals
folded holds `clones.MIN_TOKENS`. A case table stands in a decorator, which no stream holds.
"""

import ast
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass

from quality import clones
from quality.output import counted
from quality.report import Note, NoteEvent, RuleResult

MIN_TEST_TOKENS = 12
MIN_HELPER_TOKENS = 8
NOTE_PATH = "."


@dataclass(frozen=True)
class TwinCounts:
    """Per test file, the twins beyond the first of each group and the copied helper groups the file stands in."""

    tests: Mapping[str, int]
    helpers: Mapping[str, int]


def count_twins(sources: dict[str, bytes]) -> TwinCounts:
    """The counts per file over the Python test files among `sources`; a file Python cannot parse has none."""
    test_streams: defaultdict[tuple[str, tuple[str, ...]], int] = defaultdict(int)
    helper_files: defaultdict[tuple[str, ...], set[str]] = defaultdict(set)
    clone_counted: set[tuple[str, ...]] = set()
    for path, tree in clones.python_test_trees(sources):
        for function in (node for node in ast.walk(tree) if isinstance(node, clones.FUNCTION_NODES)):
            if clones.is_test_function(function):
                if len(stream := clones.tokens(function, names_kept=True, literals_kept=False)) >= MIN_TEST_TOKENS:
                    test_streams[path, tuple(stream)] += 1
            elif len(stream := clones.tokens(function, names_kept=True, literals_kept=True)) >= MIN_HELPER_TOKENS:
                helper_files[key := tuple(stream)].add(path)
                if len(clones.tokens(function, names_kept=False, literals_kept=False)) >= clones.MIN_TOKENS:
                    clone_counted.add(key)
    return TwinCounts(_twins_per_file(test_streams), _helper_places_per_file(helper_files, clone_counted))


def _twins_per_file(test_streams: dict[tuple[str, tuple[str, ...]], int]) -> dict[str, int]:
    twins: defaultdict[str, int] = defaultdict(int)
    for (path, _), count in test_streams.items():
        twins[path] += count - 1
    return {path: count for path, count in twins.items() if count}


def _helper_places_per_file(
    helper_files: dict[tuple[str, ...], set[str]], clone_counted: set[tuple[str, ...]]
) -> dict[str, int]:
    places: defaultdict[str, int] = defaultdict(int)
    for stream, files in helper_files.items():
        if len(files) > 1 and stream not in clone_counted:
            for path in files:
                places[path] += 1
    return dict(places)


def check_test_twins(sources: dict[str, bytes]) -> RuleResult:
    """The note with both counts, a count of zero left out and no note when both are zero; no finding, no extent."""
    found = count_twins(sources)
    facts = [
        counted(count, what)
        for count, what in ((sum(found.tests.values()), "test twin"), (sum(found.helpers.values()), "copied test helper"))
        if count
    ]
    notes = (Note(NOTE_PATH, NoteEvent.OPEN, " · ".join(facts)),) if facts else ()
    return RuleResult([], 0, False, notes)
