"""`test-twin` against a held `[test_twins]` table: a file above its count, a count above the measured one, the refusal for
a test file the tree lacks, and the debt row."""

import pytest

from quality.baseline_file import BASELINE_PATH
from quality.report import FindingEvent
from quality.rules import Rule
from tests.support.baselines import SIZE_AND_CLONES, rendered, twin_table
from tests.support.check import area_fact, event_line_fact, rule_findings
from tests.support.door import fixed, squashed
from tests.support.git_repositories import git
from tests.support.twins import THREE_TWINS, TWO_TWINS, A, B, C, deleted_from_disk, helper, joined

pytestmark = pytest.mark.integration

TWIN_FIX = "make the twins one parametrized test whose case ids name the behaviours"
HELPER_FIX = "give the helper one home in conftest.py or a support module and import it"
FIX_COMMAND = "quality check --fix"


def held(counts: dict[str, dict[str, int]]) -> dict[str, str]:
    return {BASELINE_PATH: rendered(SIZE_AND_CLONES + twin_table(counts))}


def line_of(text: str, declaration: str) -> int:
    return text.splitlines().index(declaration) + 1


def findings_of(repo):
    return rule_findings(repo, Rule.TEST_TWIN)


def test_a_file_above_its_held_twin_count_grows_at_its_last_twin(build_repo, capsys):
    """TWIN-12, TWIN-13: the finding names the file's last twin and the first test of its group, the measured count and
    the held one, with the fix; the run is red."""
    repo = build_repo({A: THREE_TWINS, **held({A: {"twins": 1}})})
    fact = "test test_c repeats test_a · 2 test twins · ceiling 1"
    assert event_line_fact(findings_of(repo)) == [(FindingEvent.GREW, line_of(THREE_TWINS, "def test_c():"), fact)]
    assert findings_of(repo)[0].path == A and findings_of(repo)[0].fix == TWIN_FIX
    code, out, _ = fixed(capsys, repo, "check", "debt")
    assert (code, f"{fact}" in squashed(out)) == (1, True)


def test_a_file_without_an_entry_is_new_debt_at_ceiling_zero(build_repo):
    """TWIN-12."""
    repo = build_repo({A: TWO_TWINS, **held({})})
    fact = "test test_b repeats test_a · 1 test twin · ceiling 0"
    assert event_line_fact(findings_of(repo)) == [(FindingEvent.NEW_DEBT, line_of(TWO_TWINS, "def test_b():"), fact)]


def test_a_file_at_its_held_counts_has_no_finding(build_repo):
    """TWIN-12."""
    repo = build_repo({A: TWO_TWINS, **held({A: {"twins": 1}})})
    assert findings_of(repo) == []


def test_a_helper_copied_into_a_file_grows_it_and_names_the_first_other_file_of_its_group(build_repo):
    """TWIN-12, TWIN-14: the finding stands at the file's last copied helper and names the copy's first other file."""
    first, second = helper("h_one", 1), helper("h_two", 2)
    files = {A: joined(first, second), B: helper("h_one_b", 1), C: helper("h_two_c", 2)}
    repo = build_repo({**files, **held({A: {"helpers": 1}, B: {"helpers": 1}, C: {"helpers": 1}})})
    fact = f"helper h_two is also in {C} · 2 copied test helpers · ceiling 1"
    assert event_line_fact(findings_of(repo)) == [(FindingEvent.GREW, line_of(files[A], "def h_two():"), fact)]
    assert findings_of(repo)[0].fix == HELPER_FIX


def test_a_helper_copied_into_three_files_names_the_first_other_file_in_path_order_from_each(build_repo):
    """TWIN-14: of three files holding the copy, the second and third name the first, and the first names the second."""
    repo = build_repo({A: helper("make_a"), B: helper("make_b"), C: helper("make_c"), **held({})})
    facts = {finding.path: finding.fact for finding in findings_of(repo)}
    expected = {A: B, B: A, C: A}
    assert facts == {
        path: f"helper make_{path[-4]} is also in {other} · 1 copied test helper · ceiling 0" for path, other in expected.items()
    }


def test_a_held_count_above_the_measured_one_can_fall_at_the_baseline(build_repo):
    """TWIN-15."""
    repo = build_repo({A: TWO_TWINS, **held({A: {"twins": 2}})})
    (found,) = findings_of(repo)
    assert (found.event, found.path, found.line, found.fact, found.fix) == (
        FindingEvent.CAN_FALL, BASELINE_PATH, None, f"{A} · 1 test twin · ceiling 2", FIX_COMMAND,
    )


def test_a_removed_twin_does_not_pay_for_a_new_copy_in_the_same_file(build_repo, capsys):
    """TWIN-12, TWIN-15: the two counts are held apart, so a fallen twin count can fall while the helper count grew."""
    files = {A: joined(TWO_TWINS, helper("h_one", 1), helper("h_two", 2)), B: helper("h_one_b", 1), C: helper("h_two_c", 2)}
    repo = build_repo({**files, **held({A: {"twins": 2, "helpers": 1}, B: {"helpers": 1}, C: {"helpers": 1}})})
    assert sorted((finding.event.value, finding.fact) for finding in findings_of(repo)) == [
        ("can fall", f"{A} · 1 test twin · ceiling 2"),
        ("grew", f"helper h_two is also in {C} · 2 copied test helpers · ceiling 1"),
    ]
    assert fixed(capsys, repo, "check", "debt")[0] == 1


DEBT_ROWS = {
    "twins and helpers": ({A: TWO_TWINS, B: helper("make_b"), C: helper("make_c")}, {A: {"twins": 1}, B: {"helpers": 1}, C: {"helpers": 1}}, "1 test twin, 2 copied test helpers"),
    "twins alone": ({A: TWO_TWINS}, {A: {"twins": 1}}, "1 test twin"),
}


@pytest.mark.parametrize(("files", "table", "expected"), DEBT_ROWS.values(), ids=DEBT_ROWS.keys())
def test_the_debt_row_counts_the_held_twins_and_helpers_and_leaves_a_part_at_zero_out(build_repo, capsys, files, table, expected):
    """TWIN-16: with the table the row adds the held counts after the others, a part at zero left out."""
    code, out, _ = fixed(capsys, build_repo({**files, **held(table)}), "check", "debt")
    assert (code, area_fact(out, "debt").endswith(f", {expected}")) == (0, True), out


def test_an_empty_table_adds_nothing_to_the_debt_row(build_repo, capsys):
    """TWIN-16."""
    code, out, _ = fixed(capsys, build_repo({"src/a.py": "x = 1\n", **held({})}), "check", "debt")
    assert (code, "test" in area_fact(out, "debt")) == (0, False), out


MISSING = {
    "one file": ([B], f"test twins cannot be judged, {B} is not on disk"),
    "three files": ([B, C, "tests/test_d.py"], f"test twins cannot be judged, {B} and 2 more are not on disk"),
}


@pytest.mark.parametrize(("names", "fact"), MISSING.values(), ids=MISSING.keys())
def test_a_tracked_test_file_the_tree_lacks_cannot_be_judged_with_the_table(build_repo, capsys, names, fact):
    """TWIN-17, TWIN-27: the first missing file in path order is named and the rest counted, with the step; exit 2."""
    files = {A: TWO_TWINS, **{name: helper("make_x") for name in (B, C, "tests/test_d.py")}}
    repo = build_repo({**files, **held({A: {"twins": 1}})})
    deleted_from_disk(repo, *names)
    code, out, err = fixed(capsys, repo, "check", "debt")
    assert (code, fact in squashed(out)) == (2, True), out
    assert "check out the file, or stage its deletion with git rm" in err


def test_a_test_file_whose_deletion_is_staged_is_no_missing_file(build_repo):
    """TWIN-17, TWIN-21: `git rm` takes the file out of the tracked set, so the rule judges what is left."""
    repo = build_repo({A: TWO_TWINS, B: helper("make_b"), **held({A: {"twins": 1}})})
    git(repo, "rm", "-q", B)
    assert findings_of(repo) == []


def test_a_malformed_twin_table_is_the_malformed_baseline_refusal_with_exit_2(build_repo, capsys):
    """TWIN-11: a count that is no positive whole number refuses the baseline, naming the entry, and `check` exits 2."""
    repo = build_repo({A: TWO_TWINS, BASELINE_PATH: SIZE_AND_CLONES + f'[test_twins]\n"{A}" = {{ twins = 0 }}\n'})
    code, out, err = fixed(capsys, repo, "check", "debt")
    assert (code, f"test_twins.{A}.twins as a positive count" in out + err) == (2, True), out + err
