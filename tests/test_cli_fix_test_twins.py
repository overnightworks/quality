"""`quality check debt --fix` records the `[test_twins]` table where git never held one and the tree holds a Python test
file, lowers its counts, follows a renamed file and refuses while a tracked test file is missing; `--dry-run` plans the
same rows."""

from pathlib import Path

import pytest

from quality.baseline_file import BASELINE_PATH, TwinKey, TwinKind, load_baseline
from tests.support.baselines import rendered, twin_table
from tests.support.door import (
    DRY_RUN_WORDS,
    FIX_WORDS,
    assert_refused_with_restore_step,
    both,
    digest,
    fixed,
    squashed,
    tree_of,
)
from tests.support.git_repositories import git, put
from tests.support.twins import helper, twin_test

pytestmark = pytest.mark.integration

A, B, C = "tests/test_a.py", "tests/test_b.py", "tests/test_c.py"
HELD = "[file_lines]\n\n[clones]\n"
TWINS, HELPERS = TwinKind.TWINS, TwinKind.HELPERS
STEP = "check out the file, or stage its deletion with git rm"


def joined(*sources: str) -> str:
    return "\n\n".join(sources)


TWO_TWINS = joined(twin_test("test_a", 1), twin_test("test_b", 2))
THREE_TWINS = joined(twin_test("test_a", 1), twin_test("test_b", 2), twin_test("test_c", 3))
ONE_TWIN_AND_TWO_COPIES = {A: TWO_TWINS, B: helper("make_b"), C: helper("make_c")}


def written(repo: Path) -> dict[TwinKey, int] | None:
    return load_baseline((repo / BASELINE_PATH).read_text()).test_twins


def counts_in(repo: Path) -> dict[tuple[str, str], int]:
    return {(key.path, key.kind.value): count for key, count in (written(repo) or {}).items()}


def test_a_first_fix_with_no_baseline_file_records_the_table_last_and_counts_it(build_repo, capsys):
    """TWIN-18, TWIN-19, TWIN-10: the first recording names the test twins and copied test helpers after the entries and the pairs,
    and the table holds one line per file with its positive counts."""
    repo = build_repo(ONE_TWIN_AND_TWO_COPIES)
    planned, done = both(capsys, repo)
    assert (done[0], planned[0]) == (0, 0)
    assert counts_in(repo) == {(A, "twins"): 1, (B, "helpers"): 1, (C, "helpers"): 1}
    assert f'"{A}" = {{ twins = 1 }}' in (repo / BASELINE_PATH).read_text()
    assert ", 1 test twin, 2 copied test helpers · quality/baseline.toml is new" in done[1]
    assert ", 1 test twin, 2 copied test helpers · quality/baseline.toml would be new" in planned[1]


def test_a_first_fix_over_a_tree_without_twin_or_copy_records_the_header_alone_and_counts_zeros(build_repo, capsys):
    """TWIN-18, TWIN-19, TWIN-10: a Python test file and no twin, so the table stands as its header alone and its row names both zeros."""
    repo = build_repo({A: twin_test("test_a")})
    _, done = both(capsys, repo)
    assert ", 0 test twins, 0 copied test helpers · quality/baseline.toml is new" in done[1]
    assert (repo / BASELINE_PATH).read_text().endswith("\n[test_twins]\n")
    assert written(repo) == {}


RECORDINGS = {
    "a twin and copies": (ONE_TWIN_AND_TWO_COPIES, "1 test twin, 2 copied test helpers", {(A, "twins"): 1, (B, "helpers"): 1, (C, "helpers"): 1}),
    "no twin or copy": ({A: twin_test("test_a")}, "0 test twins, 0 copied test helpers", {}),
}


@pytest.mark.parametrize(("files", "fact", "counts"), RECORDINGS.values(), ids=RECORDINGS.keys())
def test_the_fix_records_the_table_where_the_baseline_lacks_it_and_git_never_held_it(build_repo, capsys, files, fact, counts):
    """TWIN-18, TWIN-19: the row names both counts, zeros included, the dry run plans it, and a second fix changes nothing."""
    repo = build_repo({**files, BASELINE_PATH: rendered(HELD)})
    planned, done = both(capsys, repo)
    assert (planned[0], done[0], counts_in(repo)) == (0, 0, counts)
    assert f"debt recorded {fact} · quality/baseline.toml" in done[1]
    assert f"debt to record {fact} · quality/baseline.toml" in planned[1]
    first = digest(repo)
    code, out, _ = fixed(capsys, repo, *FIX_WORDS)
    assert (code, digest(repo), "recorded" in out) == (0, first, False)


def test_a_tree_without_a_python_test_file_gets_no_table_and_git_is_not_asked(build_repo, capsys):
    """TWIN-18: with nothing to count nothing is recorded, so a table git held and the file lost does not refuse."""
    repo = build_repo({"src/a.py": "x = 1\n", BASELINE_PATH: rendered(HELD + twin_table({}))})
    put(repo / BASELINE_PATH, rendered(HELD))
    code, out, _ = fixed(capsys, repo, *FIX_WORDS)
    assert (code, "test_twins" in (repo / BASELINE_PATH).read_text()) == (0, False), out


@pytest.mark.parametrize("words", [FIX_WORDS, DRY_RUN_WORDS], ids=["the fix", "the dry run"])
def test_a_table_git_holds_is_not_recorded_again_where_the_fix_would_record_it(build_repo, capsys, words):
    """TWIN-19: a baseline that lost the table although git holds it refuses with the restore step, exit 2, and nothing is written."""
    repo = build_repo({A: TWO_TWINS, BASELINE_PATH: rendered(HELD + twin_table({A: {"twins": 1}}))})
    put(repo / BASELINE_PATH, rendered(HELD))
    assert_refused_with_restore_step(capsys, repo, words, "quality/baseline.toml lost its [test_twins] table, which git holds")


def test_the_fix_lowers_a_fallen_count_drops_a_kind_at_zero_and_a_gone_file_and_never_adds_or_raises(build_repo, capsys):
    """TWIN-20: each held count falls to the measured one, a kind at zero and a file git no longer tracks go, a grown count
    stays as it is and a file without an entry gets none."""
    files = {A: THREE_TWINS, B: twin_test("test_b"), C: THREE_TWINS, "tests/test_d.py": TWO_TWINS}
    table = {A: {"twins": 3}, B: {"helpers": 1}, C: {"twins": 1}, "tests/test_gone.py": {"twins": 2}}
    repo = build_repo({**files, BASELINE_PATH: rendered(HELD + twin_table(table))})
    planned, done = both(capsys, repo)
    assert (planned[0], done[0]) == (1, 1)
    assert counts_in(repo) == {(A, "twins"): 2, (C, "twins"): 1}
    assert f"{A} lowered 3 → 2 test twins" in done[1]
    assert f"{B} dropped 1 → 0 copied test helpers" in done[1]
    assert "tests/test_gone.py dropped file is gone · was 2 test twins" in done[1]
    assert f"{A} lower 3 → 2 test twins" in planned[1]


def moved(pull_request, committed: dict[str, dict[str, int]], held: dict[str, dict[str, int]], files: dict[str, str]) -> Path:
    """The base commit holds `files` at their old paths and the table `committed`; the index then moves A to B and the
    baseline holds `held`."""
    repo, commit_base = pull_request
    for name, text in files.items():
        put(repo / name, text)
    commit_base(rendered(HELD + twin_table(committed)))
    git(repo, "mv", A, B)
    put(repo / BASELINE_PATH, rendered(HELD + twin_table(held)))
    return repo


def test_a_renamed_test_file_takes_its_counts_and_drops_what_the_target_left_behind(pull_request, capsys):
    """TWIN-20, TWIN-23: the counts move to the new path with a `moved` row, and an entry the committed table holds under
    the target that its carry lacks goes as left from before the move, whatever its kind."""
    repo = moved(pull_request, {A: {"twins": 2}, B: {"helpers": 1}}, {A: {"twins": 2}, B: {"helpers": 1}}, {A: THREE_TWINS})
    code, out, _ = fixed(capsys, repo, *FIX_WORDS)
    printed = squashed(out)
    assert (code, counts_in(repo)) == (0, {(B, "twins"): 2})
    assert f"{B} moved 2 test twins from {A}" in printed
    assert f"{B} dropped 1 copied test helper · left from before the move" in printed


def test_an_entry_git_cannot_place_refuses_and_writes_nothing(pull_request, capsys):
    """TWIN-20: a count raised by hand under a renamed file is no lineage the fix can show; it refuses with the restore step."""
    repo = moved(pull_request, {A: {"twins": 1}}, {A: {"twins": 2}}, {A: THREE_TWINS})
    before = digest(repo)
    code, out, err = fixed(capsys, repo, *FIX_WORDS)
    assert (code, A in out, digest(repo)) == (2, True, before)
    assert "restore quality/baseline.toml from git" in err


def delete_from_disk(repo: Path, name: str) -> None:
    (repo / name).unlink()


@pytest.mark.parametrize("words", [FIX_WORDS, DRY_RUN_WORDS], ids=["the fix", "the dry run"])
def test_a_tracked_test_file_the_tree_lacks_refuses_the_fix_with_the_table_and_writes_nothing(build_repo, capsys, words):
    """TWIN-17, TWIN-21: the rule cannot judge, naming the file, with its step, exit 2, in the dry run too."""
    repo = build_repo({A: TWO_TWINS, B: helper("make_b"), BASELINE_PATH: rendered(HELD + twin_table({A: {"twins": 2}}))})
    delete_from_disk(repo, B)
    tree = tree_of(repo)
    code, out, err = fixed(capsys, repo, *words)
    assert (code, f"test twins cannot be judged, {B} is not on disk" in squashed(out), STEP in err, tree_of(repo)) == (2, True, True, tree)


def test_a_tracked_test_file_the_tree_lacks_keeps_the_fix_from_recording_without_the_table(build_repo, capsys):
    """TWIN-21: nothing is recorded, the note stays and the exit is as without the fix."""
    repo = build_repo({A: TWO_TWINS, B: helper("make_b"), BASELINE_PATH: rendered(HELD)})
    delete_from_disk(repo, B)
    before = digest(repo)
    code, out, _ = fixed(capsys, repo, *FIX_WORDS)
    assert (code, digest(repo), "1 test twin" in out) == (0, before, True)


def test_a_test_file_python_cannot_parse_refuses_the_area_and_leaves_the_table_untouched(build_repo, capsys):
    """SIZE-10: the unparsable file refuses the area through `size`, so the fix writes nothing."""
    repo = build_repo({A: TWO_TWINS, B: "def broken(:\n", BASELINE_PATH: rendered(HELD + twin_table({A: {"twins": 1}}))})
    before = digest(repo)
    code, _, _ = fixed(capsys, repo, *FIX_WORDS)
    assert (code, digest(repo)) == (2, before)
