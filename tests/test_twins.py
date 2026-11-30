import os
from pathlib import Path

import pytest

from quality import twins
from quality.report import NoteEvent
from quality.rules import Area, Rule
from tests.support.baselines import DEBT_BASELINE_STATES
from tests.support.check import check_output, check_result, note_rows, refusals, rule_notes, runs_apart_by_the_note
from tests.support.twins import helper, twin_test

BASELINE_PATH = "quality/baseline.toml"
A, B, C = "tests/test_a.py", "tests/test_b.py", "tests/test_c.py"


def counts(files: dict[str, str]) -> twins.TwinCounts:
    """The test twins and the copied helper places per file among `files`."""
    return twins.count_twins({path: text.encode() for path, text in files.items()})


def joined(*sources: str) -> str:
    return "\n\n".join(sources)


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ({A: joined(twin_test("test_one", "a"), twin_test("test_two", "x"))}, {A: 1}),
        ({A: joined(twin_test("test_one", 1), twin_test("test_two", 2), twin_test("test_three", 3))}, {A: 2}),
        (
            {
                A: joined(
                    twin_test("test_one", 1),
                    twin_test("test_two", 2),
                    twin_test("test_five", 5),
                    twin_test("test_three", 3, passes=4),
                    twin_test("test_four", 3, passes=4),
                )
            },
            {A: 3},
        ),
        ({A: joined(twin_test("test_one", 1, passes=2), twin_test("test_two", 2, passes=2))}, {}),
        ({A: joined(twin_test("test_one"), twin_test("test_two").replace("run", "other"))}, {}),
        ({A: twin_test("test_one"), B: twin_test("test_two")}, {}),
        (
            {
                A: joined(twin_test("test_one"), twin_test("test_two")),
                B: joined(twin_test("test_one"), twin_test("test_two")),
            },
            {A: 1, B: 1},
        ),
        ({"src/a.py": joined(twin_test("test_one"), twin_test("test_two"))}, {}),
        ({"tests/a.ts": joined(twin_test("test_one"), twin_test("test_two"))}, {}),
        ({A: joined(twin_test("check_one"), twin_test("check_two"))}, {}),
        ({A: joined(twin_test("test_one", decorator="@one\n"), twin_test("test_two", decorator="@two\n"))}, {A: 1}),
        (
            {
                A: "class TestA:\n"
                + "".join(f"    {line}\n" for line in joined(twin_test("test_one"), twin_test("test_two")).splitlines())
            },
            {A: 1},
        ),
        (
            {
                A: "def test_outer():\n"
                + "".join(f"    {line}\n" for line in joined(twin_test("test_one"), twin_test("test_two")).splitlines())
            },
            {A: 1},
        ),
        ({A: joined(twin_test("test_one"), twin_test("test_two")), B: "def broken(:\n"}, {A: 1}),
        (
            {
                A: joined(
                    twin_test("test_one").replace("def", "async def"), twin_test("test_two").replace("def", "async def")
                )
            },
            {A: 1},
        ),
    ],
    ids=[
        "two twins count one in their file",
        "three twins in one group count two",
        "a group of three and a group of two count three",
        "a test of 11 tokens is below the floor",
        "tests that call different names are no twins",
        "tests in two files are no test twins",
        "a twin pair in each of two files counts one in each",
        "a function of a non-test file is no test",
        "a file of another language under tests is skipped",
        "a function not named test is no test",
        "decorators are not compared",
        "a method of a class is a test",
        "a nested test is a test",
        "a file Python cannot parse is skipped",
        "an async test is a test",
    ],
)
def test_a_file_counts_the_twins_beyond_the_first_of_each_group(files, expected):
    """TWIN-1, TWIN-2, TWIN-7: from 12 tokens, names kept and literals folded, a group of n twins counts n - 1 in its file."""
    assert counts(files).tests == expected


def nested_helper(name: str, passes: int) -> str:
    """A helper whose nested `def` name only the kept stream holds: `passes + 10` tokens kept, one fewer folded."""
    return f"def {name}():\n    def inner():\n        return run(1)\n" + "    pass\n" * passes


def folded_helper(name: str, tokens: int) -> str:
    """A helper of `tokens` tokens once names and literals are folded, as `clone` measures it."""
    return helper(name, passes=tokens - 7)


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ({A: helper("first"), B: helper("second")}, {A: 1, B: 1}),
        ({A: helper("first"), B: helper("second"), C: helper("third")}, {A: 1, B: 1, C: 1}),
        ({A: joined(helper("first"), helper("again")), B: helper("second")}, {A: 1, B: 1}),
        ({A: helper("first"), B: helper("second", "other")}, {}),
        ({A: helper("first", passes=0), B: helper("second", passes=0)}, {}),
        ({A: joined(helper("first"), helper("second"))}, {}),
        ({A: helper("first"), "src/b.py": helper("second")}, {}),
        (
            {"tests/conftest.py": helper("first"), "tests/support/b.py": helper("second")},
            {"tests/conftest.py": 1, "tests/support/b.py": 1},
        ),
        ({A: twin_test("test_one"), B: twin_test("test_two")}, {}),
        ({A: folded_helper("first", 39), B: folded_helper("second", 39)}, {A: 1, B: 1}),
        ({A: folded_helper("first", 40), B: folded_helper("second", 40)}, {}),
        ({A: nested_helper("first", 30), B: nested_helper("second", 30)}, {A: 1, B: 1}),
    ],
    ids=[
        "a helper in two files counts once in each",
        "a helper in three files counts once in each",
        "a helper twice in one file and once in another counts once in each",
        "a helper that returns another constant is no copy",
        "a helper of 7 tokens is below the floor",
        "a helper twice in one file is no copy",
        "a helper of a non-test file is no helper",
        "a conftest and a support module are test files",
        "a test is no helper",
        "a helper of 39 folded tokens is counted here",
        "a helper of 40 folded tokens is left to clone",
        "a helper of 40 kept tokens and 39 folded is counted here",
    ],
)
def test_a_file_counts_each_copied_helper_group_it_stands_in_below_clones_floor(files, expected):
    """TWIN-1, TWIN-3, TWIN-7, TWIN-8: from 8 tokens, whatever the functions are called, once per file; clone's 40 folded tokens leave it out."""
    assert counts(files).helpers == expected


@pytest.mark.integration
@pytest.mark.parametrize(
    ("files", "note"),
    [
        (
            {
                A: joined(twin_test("test_one", 1), twin_test("test_two", 2)),
                "tests/b.py": helper("a"),
                "tests/c.py": helper("b"),
            },
            "1 test twin · 2 copied test helpers",
        ),
        ({A: joined(twin_test("test_one", 1), twin_test("test_two", 2))}, "1 test twin"),
        ({"tests/b.py": helper("a"), "tests/c.py": helper("b")}, "2 copied test helpers"),
        (
            {
                A: joined(twin_test("test_one", 1), twin_test("test_two", 2)),
                B: joined(twin_test("test_one", 1), twin_test("test_two", 2)),
            },
            "2 test twins",
        ),
        (
            {A: joined(twin_test("test_one", 1), twin_test("test_two", 2), twin_test("test_three", 3))},
            "2 test twins",
        ),
        (
            {
                "tests/b.py": joined(helper("a"), helper("x", literal="s")),
                "tests/c.py": joined(helper("b"), helper("y", literal="s")),
            },
            "4 copied test helpers",
        ),
    ],
    ids=[
        "both",
        "twins only",
        "copies only",
        "plural",
        "a group of three in one file sums to two",
        "a file standing in two helper groups counts two",
    ],
)
def test_the_debt_area_gets_one_open_note_at_the_repository(build_repo, capsys, files, note):
    """TWIN-4, TWIN-7: the note sums the files; a count of zero leaves its half out."""
    repo = build_repo(files)
    (found,) = rule_notes(repo, Rule.TEST_TWIN)
    _, output = check_output(capsys, repo)
    assert (found.path, found.line, found.event, found.fact) == (".", None, NoteEvent.OPEN, note)
    assert [(row.event, row.fact) for row in note_rows(output, ".")] == [("open", note)]


@pytest.mark.integration
def test_no_note_prints_when_both_counts_are_zero(build_repo):
    """TWIN-4."""
    assert rule_notes(build_repo({A: twin_test("test_one")}), Rule.TEST_TWIN) == []


@pytest.mark.integration
def test_the_rule_stands_in_the_debt_area_after_the_job_timeouts_and_only_reports(build_repo):
    """TWIN-9, TWIN-6: the rule's result holds no finding and is not measured only; its release switch is report-only."""
    result = check_result(build_repo({A: joined(twin_test("test_one"), twin_test("test_two"))}))
    debt = next(area for area in result.areas if area.area is Area.DEBT)
    rules = [verdict.rule for verdict in debt.verdicts]
    verdict = debt.verdicts[rules.index(Rule.TEST_TWIN)]
    assert (verdict.findings, verdict.measured_only, verdict.extent) == ((), False, 0)
    assert rules.index(Rule.TEST_TWIN) == rules.index(Rule.JOB_TIMEOUT) + 1


@pytest.mark.integration
@pytest.mark.parametrize("state", DEBT_BASELINE_STATES, ids=list(DEBT_BASELINE_STATES))
def test_every_other_line_and_the_exit_stay_as_the_same_run_without_the_rule(tmp_path, capsys, state):
    """TWIN-9: the note is the only line the rule adds, in every state of the baseline. The second repository has the same
    size and clone rows, because those streams fold names and literals, and no twin or copied helper."""
    twins_files = {
        A: joined(twin_test("test_one"), twin_test("test_two")),
        "tests/b.py": helper("a"),
        "tests/c.py": helper("b"),
    }
    plain_files = {
        A: joined(twin_test("test_one"), twin_test("test_two").replace("run", "other")),
        "tests/b.py": helper("a"),
        "tests/c.py": helper("b", literal=2),
    }
    with_rule, without_rule = runs_apart_by_the_note(tmp_path, capsys, state, twins_files, plain_files, "test twin")
    assert with_rule == without_rule


@pytest.mark.integration
def test_a_baseline_that_cannot_be_read_refuses_size_and_clone_and_the_note_still_prints(build_repo):
    """TWIN-5, CLONE-9."""
    repo = build_repo({A: joined(twin_test("test_one"), twin_test("test_two")), BASELINE_PATH: "[size\n"})
    assert set(refusals(repo)) == {Rule.SIZE, Rule.CLONE, Rule.JOB_TIMEOUT}
    assert len(rule_notes(repo, Rule.TEST_TWIN)) == 1


@pytest.mark.integration
@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every file")
def test_sources_that_cannot_be_read_refuse_the_area_and_print_no_note(build_repo):
    """TWIN-5."""
    repo = build_repo({A: joined(twin_test("test_one"), twin_test("test_two"))})
    Path(repo, A).chmod(0)
    assert Rule.TEST_TWIN in refusals(repo)
    assert rule_notes(repo, Rule.TEST_TWIN) == []
