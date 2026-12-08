"""The clone pairs in quality/baseline.toml: the fix that records or drops a pair and the verdict that lets the table only fall."""

import shlex
import textwrap
from pathlib import Path

import pytest

from quality import cli
from quality.baseline_file import (
    BASELINE_PATH,
    ClonePair,
    Key,
    Metric,
    Place,
    load_baseline,
    read_baseline,
    render_baseline,
)
from quality.check import RuleVerdict
from quality.report import Finding, FindingEvent, printable
from quality.rules import Area, Rule
from tests.support.baselines import ceiling
from tests.support.check import (
    area_fact,
    area_finding_rows,
    assert_every_line_starts_with_the_door,
    assert_finding_vocabulary,
    assert_row_prints_finding,
    check_output,
    check_result,
    extent_counts,
    refusal_row,
    refusals,
    rows_of,
    rule_findings,
)
from tests.support.clones import function as clone_function
from tests.support.door import FIX_WORDS, door_in
from tests.support.git_repositories import head_commit, put
from tests.support.merge import ONE_JOB, SONAR_GREEN, closing_line, declaring, drive
from tests.support.source_code import long_function
from tests.support.verdict import ONLY_DECLARED, declaration, declared, verdict_of
from tests.support.verdict_renames import OLD_ENTRY, commit_all, entry, file_text, moved_in_head, moves_in_head, pulled

FIRST_PAIR = ClonePair.of(Place("tests/test_a.py", "run"), Place("tests/test_b.py", "check"))
SECOND_PAIR = ClonePair.of(Place("tests/test_c.py", "walk"), Place("tests/test_d.py", "stroll"))
FIRST_LABEL = "tests/test_a.py run <-> tests/test_b.py check"
SECOND_LABEL = "tests/test_c.py walk <-> tests/test_d.py stroll"
REVERSED = '[clones."tests/test_b.py"]\ncheck = [["tests/test_a.py", "run"]]\n'
FIRST = '[clones."tests/test_a.py"]\nrun = [["tests/test_b.py", "check"]]\n'
SECOND = '[clones."tests/test_c.py"]\nwalk = [["tests/test_d.py", "stroll"]]\n'
EMPTY_CLONES = "[clones]\n"
LONG_ONE = '[function_lines."src/a.py"]\n"long_one" = 70\n'
SIZE = '[function_lines."src/quality/cli.py"]\n"main" = 82\n'
SIZE_RAISED = SIZE.replace("82", "90")
UNDECLARED = "    ! "
TWO_FILES = {"tests/test_a.py": clone_function("run", "a", "b"), "tests/test_b.py": clone_function("check", "c", "d")}
THREE_FILES = {**TWO_FILES, "tests/test_c.py": clone_function("walk", "e", "f")}
THREE_PAIRS_WRITTEN = (
    '\n[clones."tests/test_a.py"]\nrun = [["tests/test_b.py", "check"], ["tests/test_c.py", "walk"]]\n'
    '\n[clones."tests/test_b.py"]\ncheck = [["tests/test_c.py", "walk"]]\n'
)


def judged(pull_request, capsys, base, head, head_config=None):
    """The verdict of a pull request whose head holds the given clones baseline."""
    repo, commit_base = pull_request
    commit_base(base, ONE_JOB)
    put(repo / BASELINE_PATH, head)
    if head_config is not None:
        put(repo / "quality/config.toml", head_config)
    commit_base.merge()
    code, output = verdict_of(repo, capsys)
    assert "Traceback" not in output
    return code, output


def written(capsys, repo: Path) -> tuple[int, list[str]]:
    code = door_in(repo, *FIX_WORDS)
    captured = capsys.readouterr()
    return code, (captured.out + captured.err).splitlines()


NO_TWINS = "\n[test_twins]\n"


def baseline_text(repo: Path) -> str:
    return (repo / BASELINE_PATH).read_text(encoding="utf-8")


@pytest.mark.integration
@pytest.mark.parametrize(
    ("base", "head", "code", "expected"),
    [
        (FIRST, FIRST + SECOND, 1, UNDECLARED + f"clone baseline adds {SECOND_LABEL}"),
        (FIRST + SECOND, FIRST, 0, "✓ green"),
        (SIZE, SIZE + FIRST, 0, "✓ green"),
        (FIRST, SIZE, 1, UNDECLARED + "clone baseline removed"),
        (FIRST, None, 1, UNDECLARED + f"{BASELINE_PATH} removed"),
        (None, FIRST, 0, "✓ green"),
        (FIRST, FIRST.replace("run", "run2"), 1, UNDECLARED + "clone baseline adds tests/test_a.py run2 <-> tests/test_b.py check"),
        (FIRST, EMPTY_CLONES, 0, "✓ green"),
        (REVERSED, FIRST, 0, "✓ green"),
    ],
    ids=[
        "an added pair", "a removed pair", "adoption of the table", "the table removed", "the file removed",
        "no base file", "a renamed function is an add", "an emptied table is green",
        "a reversed base pair against the canonical head",
    ],
)
def test_the_clone_baseline_only_falls_against_the_base(pull_request, capsys, base, head, code, expected):
    """BASELINE-4, BASELINE-5, BASELINE-6, BASELINE-7, BASELINE-8, BASELINE-9: an added pair (a renamed function
    included), a dropped clone table and a deleted file are red, each in its own line; a removed pair, an emptied
    table, a reversed spelling, an adopted table and no base file are green."""
    actual_code, output = judged(pull_request, capsys, base, head)
    assert (actual_code, expected in output) == (code, True), output
    if expected == UNDECLARED + f"{BASELINE_PATH} removed":
        assert "clone baseline removed" not in output


@pytest.mark.integration
@pytest.mark.parametrize(
    ("moved_symbol", "expected"),
    [("run", "✓ green"), ("walk", UNDECLARED + "clone baseline adds tests/test_b.py check <-> tests/test_e.py walk")],
    ids=["a pair whose side only moved is the same pair", "a moved side with a renamed function is a new pair"],
)
def test_a_pair_is_held_under_the_path_its_file_was_renamed_from(pull_request, capsys, moved_symbol, expected):
    """BASELINE-4, BASELINE-12, BASELINE-17: the moved side keeps its symbol, so only a renamed function makes a new
    pair."""
    head = render_baseline(ceiling({}, frozenset({ClonePair.of(Place("tests/test_e.py", moved_symbol), Place("tests/test_b.py", "check"))})))
    moved_in_head(pull_request, FIRST, head, old="tests/test_a.py", new="tests/test_e.py")
    _, output = verdict_of(pull_request[0], capsys)
    assert expected in output


def pairs_text(*pairs):
    return render_baseline(ceiling({}, frozenset(pairs)))


MOVED_PAIR = ClonePair.of(Place("tests/test_e.py", "run"), Place("tests/test_b.py", "check"))
BOTH_MOVED_PAIR = ClonePair.of(Place("tests/test_z.py", "run"), Place("tests/test_y.py", "check"))
NEW_PAIR_LABEL = "tests/test_b.py check <-> tests/test_e.py run"


ONE_MOVE = [("tests/test_a.py", "tests/test_e.py")]
BOTH_MOVES = [("tests/test_a.py", "tests/test_z.py"), ("tests/test_b.py", "tests/test_y.py")]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("base", "head", "moves", "expected"),
    [
        (FIRST, pairs_text(BOTH_MOVED_PAIR), BOTH_MOVES, "✓ green"),
        (entry("tests/test_e.py", 99, "run") + FIRST, pairs_text(MOVED_PAIR), ONE_MOVE, "✓ green"),
        (FIRST, pairs_text(MOVED_PAIR, SECOND_PAIR), ONE_MOVE, UNDECLARED + f"clone baseline adds {SECOND_LABEL}"),
        (FIRST, pairs_text(FIRST_PAIR, MOVED_PAIR), ONE_MOVE, UNDECLARED + f"clone baseline adds {NEW_PAIR_LABEL}"),
    ],
    ids=["both sides moved so the canonical order flips", "a leftover size entry under the target does not block the move",
         "a new pair beside a move is an add", "the head keeps the old pair so the moved one is an add"],
)
def test_a_pair_moves_with_its_files_by_the_rules_of_the_size_entries(pull_request, capsys, base, head, moves, expected):
    """BASELINE-12, BASELINE-13, BASELINE-16, BASELINE-17: a pair moves with its files by the rules of the size
    entries."""
    moves_in_head(pull_request, base, head, moves)
    assert expected in verdict_of(pull_request[0], capsys)[1]


@pytest.mark.integration
def test_a_moved_pair_is_not_copied_into_a_later_pull_request(pull_request, capsys):
    """BASELINE-4: after the move the base holds no pair under the old path, so recreating the old file adds it."""
    repo, commit_base = pull_request
    moves_in_head(pull_request, FIRST, pairs_text(MOVED_PAIR), [("tests/test_a.py", "tests/test_e.py")])
    moved = head_commit(repo)
    put(repo / "tests/test_a.py", file_text("again"))
    put(repo / BASELINE_PATH, pairs_text(FIRST_PAIR, MOVED_PAIR))
    commit_all(repo, "recreates the old file")
    commit_base.merge(moved)
    assert UNDECLARED + f"clone baseline adds {FIRST_LABEL}" in verdict_of(repo, capsys)[1]


MOVED_ENTRY = OLD_ENTRY.replace("old", "new")
GROWN_MOVED_ENTRY = MOVED_ENTRY.replace("70", "90")
MOVED_RAISE = "size baseline raises function_lines src/new.py f 70 -> 90"


@pytest.mark.integration
@pytest.mark.parametrize(
    ("base", "head", "expected"),
    [
        (None, MOVED_ENTRY, "✓ green"),
        (OLD_ENTRY, MOVED_ENTRY + FIRST, "✓ green"),
        (OLD_ENTRY + FIRST, MOVED_ENTRY, UNDECLARED + "clone baseline removed"),
    ],
    ids=["the baseline adopted", "the clone table adopted", "the clone table removed"],
)
def test_adopting_or_dropping_a_table_next_to_a_move_judges_as_without_one(pull_request, capsys, base, head, expected):
    """BASELINE-5, BASELINE-8, BASELINE-9: next to a move, adopting a baseline or a clone table is green and dropping
    the clone table is red."""
    moved_in_head(pull_request, base, head)
    assert expected in verdict_of(pull_request[0], capsys)[1]


@pytest.mark.integration
def test_a_raise_in_a_moved_file_is_declared_under_its_head_path(pull_request, capsys):
    """BASELINE-12, VERDICT-53: the declaration matches the line, which names the head path."""
    moved_in_head(pull_request, OLD_ENTRY, GROWN_MOVED_ENTRY, head_config=ONE_JOB + declaration(MOVED_RAISE))
    assert ONLY_DECLARED in verdict_of(pull_request[0], capsys)[1]


@pytest.mark.integration
def test_a_size_raise_and_a_clone_add_are_both_named_size_first(pull_request, capsys):
    """BASELINE-2, BASELINE-4: a raised size entry and an added pair both stand under the loosenings row, the size line
    first."""
    _, output = judged(pull_request, capsys, SIZE + FIRST, SIZE_RAISED + FIRST + SECOND)
    lines = output.splitlines()
    raised = lines.index(UNDECLARED + "size baseline raises function_lines src/quality/cli.py main 82 -> 90")
    assert lines[raised + 1] == UNDECLARED + f"clone baseline adds {SECOND_LABEL}"


@pytest.mark.integration
def test_two_added_pairs_are_named_in_sorted_order_whatever_the_file_order(pull_request, capsys):
    """BASELINE-4: added pairs stand in sorted order, whatever order the file names them."""
    _, output = judged(pull_request, capsys, EMPTY_CLONES, SECOND + FIRST)
    lines = output.splitlines()
    first = lines.index(UNDECLARED + f"clone baseline adds {FIRST_LABEL}")
    assert lines[first + 1] == UNDECLARED + f"clone baseline adds {SECOND_LABEL}"


@pytest.mark.integration
def test_a_declared_clone_add_is_declared_in_the_verdict(pull_request, capsys):
    """BASELINE-4, VERDICT-53, VERDICT-62, VERDICT-63: the text after `! ` on an added pair's line, written as a
    declaration, declares it: the line no longer stands undeclared and the run is red for declared loosenings only."""
    what = f"clone baseline adds {SECOND_LABEL}"
    code, output = judged(pull_request, capsys, FIRST, FIRST + SECOND, ONE_JOB + declaration(what))
    assert (code, ONLY_DECLARED in output, f"{UNDECLARED}{what}\n" in output) == (1, True, False), output


@pytest.mark.integration
def test_a_declared_clone_add_merges_through_the_door(capsys, tmp_path):
    """BASELINE-4, VERDICT-53, MERGE-82, MERGE-87: the door re-derives an added pair's line from the merge commit, finds
    it declared and merges."""
    what = f"clone baseline adds {SECOND_LABEL}"
    gh = pulled(
        tmp_path, FIRST, FIRST + SECOND, checks=SONAR_GREEN, base_config=ONE_JOB, merge_config=ONE_JOB + declaring(what),
    )
    assert drive(gh) == 0
    assert closing_line() in capsys.readouterr().out
    assert len(gh.merge_calls) == 1


@pytest.mark.integration
def test_a_declaration_for_a_pair_the_head_does_not_add_matches_nothing(pull_request, capsys):
    """VERDICT-31: a declaration for a pair the head does not add matches nothing, and the run is red."""
    what = f"clone baseline adds {SECOND_LABEL}"
    code, output = judged(pull_request, capsys, FIRST, FIRST, ONE_JOB + declaration(what))
    assert (code, declared(what) in output) == (1, True), output


MALFORMED = [
    "clones = 1\n",
    '[clones]\n"tests/test_a.py" = 1\n',
    '[clones."tests/test_a.py"]\nrun = 1\n',
    '[clones."tests/test_a.py"]\nrun = [["tests/test_b.py"]]\n',
    '[clones."tests/test_a.py"]\nrun = [["tests/test_b.py", 1]]\n',
    '[clones."tests/test_a.py"]\nrun = ["tests/test_b.py"]\n',
]
MALFORMED_IDS = ["not a table", "a path that is not a table", "a symbol that is not a list", "one string", "a number", "a bare string"]


@pytest.mark.integration
@pytest.mark.parametrize("text", MALFORMED, ids=MALFORMED_IDS)
def test_a_malformed_clone_table_cannot_be_judged_by_check(build_repo, capsys, text):
    """CEILING-9: a baseline with a malformed `[clones]` table is exit 2 naming the file, not a traceback."""
    code, output = check_output(capsys, build_repo({"src/a.py": "use(1)\n", BASELINE_PATH: text}))
    assert (code, BASELINE_PATH in output, "Traceback" in output) == (2, True, False), output


@pytest.mark.integration
@pytest.mark.parametrize("text", MALFORMED, ids=MALFORMED_IDS)
def test_a_malformed_clone_table_cannot_be_judged_by_the_verdict(pull_request, capsys, text):
    """BASELINE-20, BASELINE-25: the verdict names the head's file and gives the restore hint."""
    code, output = judged(pull_request, capsys, FIRST, text)
    assert code == 2
    assert f"error: {BASELINE_PATH} at the head: " in output
    assert f"restore {BASELINE_PATH} from git, or repair it by hand" in output


@pytest.mark.integration
def test_a_malformed_clone_table_at_the_base_names_the_base_commit_without_a_rewrite_hint(pull_request, capsys):
    """BASELINE-20, BASELINE-25: a malformed table at the base names the base commit and gives no restore hint."""
    repo, commit_base = pull_request
    base_sha = commit_base(MALFORMED[3], ONE_JOB)
    put(repo / BASELINE_PATH, FIRST)
    commit_base.merge()
    code, output = verdict_of(repo, capsys)
    assert code == 2
    assert f"{BASELINE_PATH} at the base commit {base_sha}" in output
    assert f"restore {BASELINE_PATH}" not in output


def judged_rules(repo: Path) -> dict[Rule, RuleVerdict]:
    return {verdict.rule: verdict for verdict in check_result(repo).verdicts}


def assert_the_debt_block_is_the_findings_in_run_order(repo: Path, output: str) -> None:
    """ROW-19: the debt block decoded once in printed order (several findings at one location included) is exactly the
    size findings then the clone findings the rule runner returned."""
    findings = [finding for rule, verdict in judged_rules(repo).items() if rule.area is Area.DEBT for finding in verdict.findings]
    decoded = [(location, row.event, row.fact, row.fix) for location, row in area_finding_rows(output, Area.DEBT)]
    assert decoded == [(finding.location, finding.event, printable(finding.fact), printable(finding.fix)) for finding in findings]
    assert all(finding.event for finding in findings)


@pytest.mark.integration
def test_check_without_a_clone_table_holds_the_size_and_leaves_the_clone_rule_report_only(build_repo, capsys):
    """CLONE-5: a baseline of size tables alone leaves the clone rule measuring: no finding, and the pairs it found as
    its extent."""
    repo = build_repo({"src/a.py": long_function(71), **TWO_FILES, BASELINE_PATH: LONG_ONE})
    code, output = check_output(capsys, repo)
    rules = judged_rules(repo)
    assert code == 1, output
    assert [finding.event for finding in rules[Rule.SIZE].findings] == [FindingEvent.GREW]
    assert (rules[Rule.CLONE].findings, rules[Rule.CLONE].measured_only, rules[Rule.CLONE].extent) == ((), True, 1)
    assert_the_debt_block_is_the_findings_in_run_order(repo, output)


@pytest.mark.integration
def test_check_with_a_clone_table_holds_the_size_and_the_pairs_without_a_report_line(build_repo, capsys):
    """CLONE-6: with a `[clones]` table the clone rule judges: a held pair the tree has is no finding, and its extent is
    the ceiling file's pairs."""
    repo = build_repo({"src/a.py": long_function(71), **TWO_FILES, BASELINE_PATH: LONG_ONE + FIRST})
    code, output = check_output(capsys, repo)
    clone = judged_rules(repo)[Rule.CLONE]
    assert code == 1, output
    assert (clone.findings, clone.measured_only, clone.extent) == ((), False, len(read_baseline(repo).clones))
    assert_the_debt_block_is_the_findings_in_run_order(repo, output)


@pytest.mark.integration
def test_a_first_recording_writes_both(build_repo, capsys):
    """FIX-11: with no ceiling yet, the fix records the size entries and the pairs."""
    repo = build_repo({"src/a.py": long_function(70), **TWO_FILES})
    assert written(capsys, repo)[0] == 0
    assert baseline_text(repo).endswith(LONG_ONE + "\n" + FIRST + NO_TWINS)


@pytest.mark.integration
def test_a_fix_over_a_file_without_a_clone_table_records_the_pairs_and_keeps_the_entries(build_repo, capsys):
    """FIX-15: a ceiling git never held a `[clones]` table in takes the pairs and no new entry."""
    repo = build_repo({"src/a.py": long_function(70), **TWO_FILES, BASELINE_PATH: LONG_ONE})
    assert written(capsys, repo)[0] == 0
    assert load_baseline(baseline_text(repo)) == ceiling({Key(Metric.FUNCTION_LINES, "src/a.py", "long_one"): 70}, frozenset({FIRST_PAIR}), test_twins={})


@pytest.mark.integration
def test_a_pair_the_tree_lost_leaves_the_ceiling_and_no_new_pair_enters(build_repo, capsys):
    """FIX-9, FIX-10: a held pair the tree lost goes, and a pair the tree gained stays a finding, not in the ceiling."""
    repo = build_repo({**THREE_FILES, BASELINE_PATH: FIRST + SECOND})
    assert written(capsys, repo)[0] == 1
    assert load_baseline(baseline_text(repo)) == ceiling({}, frozenset({FIRST_PAIR}), test_twins={})


@pytest.mark.integration
def test_the_written_file_loads_back_with_each_pair_once_under_its_first_side_sorted(build_repo, capsys):
    """The file the fix writes lists each pair once under its first side, sorted, and loads back as the same
    baseline; a second write leaves it unchanged."""
    repo = build_repo(THREE_FILES)
    assert written(capsys, repo)[0] == 0
    first = baseline_text(repo)
    assert first.endswith(THREE_PAIRS_WRITTEN + NO_TWINS)
    pairs = frozenset({
        ClonePair.of(Place("tests/test_a.py", "run"), Place("tests/test_b.py", "check")),
        ClonePair.of(Place("tests/test_a.py", "run"), Place("tests/test_c.py", "walk")),
        ClonePair.of(Place("tests/test_b.py", "check"), Place("tests/test_c.py", "walk")),
    })
    assert load_baseline(first) == ceiling({}, pairs, test_twins={})
    assert written(capsys, repo)[0] == 0
    assert baseline_text(repo) == first


def test_a_reversed_or_repeated_hand_written_pair_loads_as_its_one_identity():
    """A hand-written pair listed reversed or twice loads as the one pair."""
    repeated = REVERSED + '[clones."tests/test_a.py"]\nrun = [["tests/test_b.py", "check"], ["tests/test_b.py", "check"]]\n'
    assert load_baseline(REVERSED) == ceiling({}, frozenset({FIRST_PAIR}))
    assert load_baseline(repeated) == ceiling({}, frozenset({FIRST_PAIR}))
    assert render_baseline(load_baseline(repeated)).endswith("\n" + FIRST)


@pytest.mark.integration
def test_an_empty_clone_table_is_the_empty_set_and_renders_back_as_the_table(build_repo, capsys):
    """An empty `[clones]` table loads as the empty set, not as an absent one, and a first recording of a tree with
    no pair renders it back."""
    assert load_baseline(EMPTY_CLONES) == ceiling({}, frozenset())
    assert load_baseline("") == ceiling({}, None)
    assert render_baseline(ceiling({}, frozenset())).endswith("\n" + EMPTY_CLONES)
    repo = build_repo({"src/a.py": "use(1)\n"})
    assert written(capsys, repo)[0] == 0
    assert baseline_text(repo).endswith("\n" + EMPTY_CLONES)


@pytest.mark.integration
@pytest.mark.parametrize("class_path, functions_path", [('tests/a"q.py', 'tests/b"r.py'), ('tests/b"r.py', 'tests/a"q.py')])
def test_symbols_and_paths_that_need_quotes_round_trip_through_the_write(build_repo, capsys, class_path, functions_path):
    """A method, a repeated function name, a `"` in a path and a non-ASCII symbol round-trip through the write, on
    the key side and the list side."""
    method = textwrap.indent(clone_function("méthode", "a", "b"), "    ")
    repo = build_repo({
        class_path: "class Holder:\n" + method,
        functions_path: clone_function("f", "c", "d") + "\n\n" + clone_function("f", "e", "g"),
    })
    assert written(capsys, repo)[0] == 0
    first = baseline_text(repo)
    assert '[clones."tests/a\\"q.py"]' in first
    assert 'tests/b\\"r.py' in first
    pairs = frozenset({
        ClonePair.of(Place(class_path, "Holder.méthode"), Place(functions_path, "f")),
        ClonePair.of(Place(class_path, "Holder.méthode"), Place(functions_path, "f#2")),
    })
    assert load_baseline(first) == ceiling({}, pairs, test_twins={})
    assert written(capsys, repo)[0] == 0
    assert baseline_text(repo) == first


@pytest.mark.integration
def test_a_pair_across_production_and_tests_round_trips(build_repo, capsys):
    """A pair across production and tests is written and loads back."""
    repo = build_repo({"src/shop.py": clone_function("price", "a", "b"), "tests/test_shop.py": clone_function("cost", "c", "d")})
    assert written(capsys, repo)[0] == 0
    pair = ClonePair.of(Place("src/shop.py", "price"), Place("tests/test_shop.py", "cost"))
    assert load_baseline(baseline_text(repo)) == ceiling({}, frozenset({pair}), test_twins={})


def test_a_size_entry_and_a_pair_load_into_one_baseline():
    key = Key(Metric.FUNCTION_LINES, "src/quality/cli.py", "main")
    assert load_baseline(SIZE + FIRST) == ceiling({key: 82}, frozenset({FIRST_PAIR}))


def enforced(capsys, build_repo, files, table=EMPTY_CLONES):
    repo = build_repo({**files, BASELINE_PATH: table})
    return repo, *check_output(capsys, repo)


def clone_findings(repo: Path) -> list[Finding]:
    return rule_findings(repo, Rule.CLONE)


def assert_new_pair(finding: Finding, location: str, other: Place, symbol: str) -> None:
    """A near copy at its second side, naming its own symbol and the other side's path and symbol."""
    assert (finding.location, finding.event) == (location, FindingEvent.NEAR_COPY)
    assert all(word in finding.fact for word in (symbol, other.path, other.symbol)), finding.fact
    assert_finding_vocabulary(finding)


def assert_gone_pair(finding: Finding, pair: ClonePair) -> None:
    """A held pair the tree lost, named by the one wording of write and verdict, at its first side."""
    assert (finding.path, finding.event) == (pair.first.path, FindingEvent.CAN_FALL)
    assert pair.label in finding.fact, finding.fact
    assert_finding_vocabulary(finding)


@pytest.mark.integration
def test_an_empty_clone_table_makes_a_new_cross_file_pair_red_at_its_second_side(build_repo, capsys):
    """CLONE-6: an empty `[clones]` table makes a new pair across two files a `near copy` finding at its second side."""
    repo, code, output = enforced(capsys, build_repo, TWO_FILES)
    (finding,) = clone_findings(repo)
    assert code == 1, output
    assert_new_pair(finding, "tests/test_b.py:1", FIRST_PAIR.first, "check")
    (row,) = rows_of(output, finding)
    assert_row_prints_finding(row, finding)


@pytest.mark.integration
def test_a_pair_across_production_and_tests_is_judged_like_any_other(build_repo, capsys):
    """CLONE-4, CLONE-6: a pair between production and a test file is a `near copy` finding like any other."""
    files = {"src/a.py": clone_function("run", "a", "b"), "tests/test_b.py": clone_function("check", "c", "d")}
    repo, code, output = enforced(capsys, build_repo, files)
    (finding,) = clone_findings(repo)
    assert code == 1, output
    assert_new_pair(finding, "tests/test_b.py:1", Place("src/a.py", "run"), "check")


@pytest.mark.integration
def test_a_held_pair_whose_side_file_was_deleted_is_red_at_the_first_side_and_its_fix_clears_it(build_repo, capsys):
    """CLONE-7: a held pair whose second file was deleted is a `can fall` finding at its first side, and the fix it
    prints is a command of this door that clears it."""
    repo, code, output = enforced(capsys, build_repo, {"tests/test_a.py": TWO_FILES["tests/test_a.py"]}, FIRST)
    (finding,) = clone_findings(repo)
    assert code == 1, output
    assert_gone_pair(finding, FIRST_PAIR)
    command = shlex.split(finding.fix)
    assert command[0] == cli.build_parser().prog
    assert door_in(repo, *command[1:]) == 0
    assert check_output(capsys, repo)[0] == 0


@pytest.mark.integration
def test_a_renamed_function_makes_the_held_pair_stale_and_the_new_name_a_new_pair(build_repo, capsys):
    """CLONE-6, CLONE-7, CLONE-11: a renamed function leaves the held pair gone at its first side, and the new name is a
    new pair at its second side."""
    files = {**TWO_FILES, "tests/test_b.py": clone_function("renamed", "c", "d")}
    repo, code, output = enforced(capsys, build_repo, files, FIRST)
    stale, new = sorted(clone_findings(repo), key=lambda finding: finding.event is FindingEvent.NEAR_COPY)
    assert code == 1, output
    assert_gone_pair(stale, FIRST_PAIR)
    assert_new_pair(new, "tests/test_b.py:1", FIRST_PAIR.first, "renamed")
    assert_the_debt_block_is_the_findings_in_run_order(repo, output)


@pytest.mark.integration
def test_a_held_same_file_pair_and_a_held_self_pair_are_stale(build_repo, capsys):
    """CLONE-7: a held pair inside one file and a held pair of a function with itself are gone, since the detector never
    produces them."""
    table = '[clones."tests/test_a.py"]\nrun = [["tests/test_a.py", "other"], ["tests/test_a.py", "run"]]\n'
    repo, code, output = enforced(capsys, build_repo, {"tests/test_a.py": TWO_FILES["tests/test_a.py"]}, table)
    assert code == 1, output
    held = sorted(read_baseline(repo).clones)
    assert len(held) == 2
    for finding, pair in zip(clone_findings(repo), held, strict=True):
        assert_gone_pair(finding, pair)
    assert_the_debt_block_is_the_findings_in_run_order(repo, output)


@pytest.mark.integration
def test_a_copy_fixed_in_place_leaves_the_held_pair_stale(build_repo, capsys):
    """CLONE-7: a held pair whose two functions remain but are no longer similar is gone."""
    files = {**TWO_FILES, "tests/test_b.py": "def check(a):\n    return a\n"}
    repo, code, output = enforced(capsys, build_repo, files, FIRST)
    (finding,) = clone_findings(repo)
    assert code == 1, output
    assert_gone_pair(finding, FIRST_PAIR)


@pytest.mark.integration
def test_a_second_side_moved_down_is_named_at_its_new_line(build_repo, capsys):
    """CLONE-6: a new pair is named at the line its second side stands on."""
    files = {**TWO_FILES, "tests/test_b.py": "import os\n\n\n" + TWO_FILES["tests/test_b.py"]}
    repo, code, output = enforced(capsys, build_repo, files)
    (finding,) = clone_findings(repo)
    assert code == 1, output
    assert_new_pair(finding, "tests/test_b.py:4", FIRST_PAIR.first, "check")


@pytest.mark.integration
def test_new_pairs_print_in_sorted_order_across_locations_and_at_one_location(build_repo, capsys):
    """CLONE-6, ROW-19: three new pairs are three findings, in sorted order across locations and at one location, printed
    in that order."""
    repo, code, output = enforced(capsys, build_repo, THREE_FILES)
    assert code == 1, output
    findings = clone_findings(repo)
    assert [finding.location for finding in findings] == ["tests/test_b.py:1", "tests/test_c.py:1", "tests/test_c.py:1"]
    first_at_c, second_at_c = findings[1:]
    assert ("tests/test_a.py" in first_at_c.fact, "tests/test_b.py" in first_at_c.fact) == (True, False)
    assert ("tests/test_a.py" in second_at_c.fact, "tests/test_b.py" in second_at_c.fact) == (False, True)
    assert_the_debt_block_is_the_findings_in_run_order(repo, output)


@pytest.mark.integration
def test_a_size_can_fall_row_and_a_clone_can_fall_row_share_one_fix(build_repo, capsys):
    """CLONE-7, ROW-3: the fix of a size row and a clone row that can fall is printed once, after the clone row."""
    files = {"src/a.py": long_function(65), "tests/test_a.py": TWO_FILES["tests/test_a.py"]}
    _, _, output = enforced(capsys, build_repo, files, LONG_ONE + FIRST)
    size_row, clone_row = (row for _, row in area_finding_rows(output, Area.DEBT))
    assert (size_row.event, clone_row.event) == (FindingEvent.CAN_FALL, FindingEvent.CAN_FALL)
    assert (size_row.fix_follows, clone_row.fix_follows, size_row.fix == clone_row.fix) == (False, True, True), output


@pytest.mark.integration
def test_no_line_before_the_first_area_row_opens_with_a_rule_of_the_debt_area(build_repo, capsys):
    """ROW-42: the size and clone counts are the debt row's extent, never a prelude line."""
    repo = build_repo(TWO_FILES)
    _, output = check_output(capsys, repo)
    lines = output.splitlines()
    prelude = lines[: next(number for number, line in enumerate(lines) if line.split()[1:2] == [Area.FILES])]
    assert [line for line in prelude if line.startswith(tuple(rule.value for rule in Rule if rule.area is Area.DEBT))] == []


@pytest.mark.integration
def test_a_file_python_cannot_parse_leaves_the_enforced_clone_rule_unable_to_judge(build_repo, capsys):
    """CLONE-8, SIZE-10, SECURITY-18, SECURITY-28: with a `[clones]` table a file Python cannot parse refuses the size
    and clone rules for one reason in the `debt` row, and python-security and python-print with `ruff cannot parse` in
    the `code` row, where private-name and dead-code add theirs."""
    repo = build_repo({**TWO_FILES, "src/broken.py": "def broken(:\n", BASELINE_PATH: EMPTY_CLONES})
    code, output = check_output(capsys, repo)
    refusing = refusals(repo)
    assert code == 2, output
    assert set(refusing) == {Rule.SIZE, Rule.CLONE, Rule.PYTHON_SECURITY, Rule.PYTHON_PRINT, Rule.PRIVATE_NAME, Rule.DEAD_CODE}
    assert refusing[Rule.SIZE] == refusing[Rule.CLONE]
    assert f"{refusal_row('debt')}src/broken.py is not valid Python" in output
    assert f"{refusal_row('code')}2 reasons" in output
    assert "✗ ruff cannot parse src/broken.py" in output


@pytest.mark.integration
@pytest.mark.parametrize("text", ["[size\n", *MALFORMED], ids=["no clone table, not TOML", *MALFORMED_IDS])
def test_a_malformed_baseline_leaves_the_debt_rules_unable_to_judge_and_names_one_restore_step(build_repo, capsys, text):
    """CLONE-9, CEILING-9: a baseline that cannot be read, with a `[clones]` table or without one, leaves the size, clone
    and job-timeout rules all unable to judge, and the restore step stands once on `next:`."""
    repo = build_repo({"src/a.py": "use(1)\n", BASELINE_PATH: text})
    code, output = check_output(capsys, repo)
    assert code == 2, output
    assert set(refusals(repo)) == {Rule.SIZE, Rule.CLONE, Rule.JOB_TIMEOUT}
    assert output.count(f"restore {BASELINE_PATH} from git, or repair it by hand") == 1, output
    assert f"next: restore {BASELINE_PATH} from git, or repair it by hand" in output.splitlines()


@pytest.mark.integration
def test_the_write_and_the_rule_agree(build_repo, capsys):
    """FIX-11: after a first recording the clone rule finds nothing and the debt row counts the entries and the pairs
    written."""
    repo = build_repo(THREE_FILES)
    assert written(capsys, repo)[0] == 0
    code, output = check_output(capsys, repo)
    held = read_baseline(repo)
    assert (code, clone_findings(repo)) == (0, []), output
    assert extent_counts(area_fact(output, Area.DEBT)) == [len(held.size), len(held.clones)] == [0, 3]


@pytest.mark.integration
def test_a_control_character_and_undecodable_bytes_in_a_new_pair_print_escaped(build_repo, capsys):
    """CLONE-6, MASK-2, MASK-5: a new pair whose paths hold a control character and undecodable bytes prints them
    escaped."""
    new = {"src/a\x01.py": clone_function("run", "a", "b"), "src/b\udcff.py": clone_function("check", "c", "d")}
    repo, code, output = enforced(capsys, build_repo, new)
    (finding,) = clone_findings(repo)
    assert code == 1, output
    assert (finding.location, rows_of(output, finding)[0].fact) == ("src/b\\udcff.py:1", printable(finding.fact))
    assert_every_line_starts_with_the_door(output.splitlines())


@pytest.mark.integration
def test_a_control_character_in_a_held_pair_prints_escaped(build_repo, capsys):
    """CLONE-7, MASK-2, MASK-6: a held pair whose path holds a control character is gone, and its location and fact
    print escaped."""
    pair = ClonePair.of(Place("src/a\x01.py", "run"), Place("src/b.py", "check"))
    stale = render_baseline(ceiling({}, frozenset({pair})))
    repo, code, output = enforced(capsys, build_repo, {"src/c.py": "use(1)\n"}, stale)
    (finding,) = clone_findings(repo)
    assert code == 1, output
    assert_gone_pair(finding, pair)
    assert (finding.location, rows_of(output, finding)[0].fact) == ("src/a\\x01.py", printable(finding.fact))
    assert_every_line_starts_with_the_door(output.splitlines())


@pytest.mark.integration
@pytest.mark.parametrize(
    ("merge_config", "code", "expected"),
    [
        (ONE_JOB, 1, UNDECLARED + f"clone baseline adds {SECOND_LABEL}"),
        (ONE_JOB + declaring(f"clone baseline adds {SECOND_LABEL}"), 0, closing_line()),
        (ONE_JOB + declaring(f"clone baseline adds {NEW_PAIR_LABEL}"), 1, UNDECLARED + f"clone baseline adds {SECOND_LABEL}"),
    ],
    ids=["undeclared is refused", "declared goes on", "a declaration of another pair is refused"],
)
def test_the_door_judges_a_new_pair_beside_a_move_as_the_verdict_does(capsys, tmp_path, merge_config, code, expected):
    """BASELINE-12, BASELINE-17, BASELINE-19, MERGE-84, MERGE-85, MERGE-87: the door judges a moved pair as the verdict
    does: the moved pair is the same pair, the new one needs its own declaration."""
    gh = pulled(
        tmp_path, FIRST, pairs_text(MOVED_PAIR, SECOND_PAIR), ONE_MOVE, checks=SONAR_GREEN, base_config=ONE_JOB,
        merge_config=merge_config,
    )
    assert drive(gh) == code
    assert expected.replace(UNDECLARED, "") in capsys.readouterr().out
    assert (len(gh.merge_calls) == 1) == (code == 0)
