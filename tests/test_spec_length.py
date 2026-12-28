import re
import shlex
import subprocess
from pathlib import Path

import pytest

from quality import checkout, spec_definitions, spec_length
from quality.baseline_file import BASELINE_PATH
from quality.report import FindingEvent
from quality.rules import Area, Rule
from tests.support.baselines import DEBT_BASELINE_STATES, spec_table
from tests.support.check import assert_row_prints_finding, check_result, finding_rows, rule_findings
from tests.support.door import CHECK_WORD, door_in
from tests.support.git_repositories import git, put, shallow_clone
from tests.support.specs import SPEC, spec_with

pytestmark = pytest.mark.integration

OVER = spec_length.WORD_LIMIT + 1
AT = spec_length.WORD_LIMIT
DEBT = [Area.DEBT]
ORIGIN_MAIN = checkout.DEFAULT_BRANCH_REF
SHORT = "- Y-1: short."


def words(count: int) -> str:
    return " ".join(["word"] * count)


def rule(identifier: str, count: int) -> str:
    """A list item that defines `identifier` with exactly `count` words."""
    return f"- {identifier}: {words(count)}"


def citing(files: dict[str, str | bytes | None]) -> dict[str, str | None]:
    """The test file of each Markdown file in `files` that cites every ID the file defines (None: it needs none), so no
    tree here has an uncited ID that would turn the run red beside the length rule."""
    cites: dict[str, str | None] = {}
    for path, content in files.items():
        if spec_definitions.is_spec_file(path):
            text = content.decode("utf-8", "ignore") if isinstance(content, bytes) else content or ""
            live = [identifier for identifier, found in spec_definitions.define({path: text}).items() if found[0].live]
            tests = "".join(f'def test_{number}():\n    """{identifier}: it."""\n\n\n' for number, identifier in enumerate(live))
            cites[f"tests/test_cites_{re.sub(r'\W', '_', path)}.py"] = tests or None
    return cites


@pytest.fixture
def build_repo(build_repo):
    """The repository builder of every test here, its Markdown files' IDs cited."""

    def build(files: dict[str, str]) -> Path:
        return build_repo({**files, **{name: content for name, content in citing(files).items() if content}})

    return build


def change(repo: Path, files: dict[str, str | bytes | None], message: str = "change") -> None:
    """Writes `files` into `repo` (None deletes one) and commits them, with the citations of their IDs."""
    for name, content in {**files, **citing(files)}.items():
        put(repo / name, content)
    git(repo, "add", "-A", "-f")
    git(repo, "commit", "-q", "-m", message)


@pytest.fixture
def branched(build_repo):
    """`branched(base, changes, committed=True)`: a repository whose `origin/main` is the commit that tracks `base`, with
    `changes` (a name to its new text, None to delete it) committed on top or, where `committed` is False, left in the work tree."""

    def build(base: dict[str, str], changes: dict[str, str | None] | None = None, committed: bool = True) -> Path:
        repo = build_repo(base)
        git(repo, "update-ref", ORIGIN_MAIN, "HEAD")
        if changes and committed:
            change(repo, changes)
        for name, content in ({} if committed else {**(changes or {}), **citing(changes or {})}).items():
            put(repo / name, content)
        return repo

    return build


def judged(repo: Path, capsys: pytest.CaptureFixture[str]) -> tuple[int, str, list[tuple[str, int | None, str]]]:
    """The exit and output of `quality check debt` over `repo` and the length findings it holds as (path, line, fact)."""
    code = door_in(repo, CHECK_WORD, Area.DEBT.value)
    findings = rule_findings(repo, Rule.SPEC_LENGTH)
    return code, capsys.readouterr().out, [(finding.path, finding.line, finding.fact) for finding in findings]


def too_long(*rules: tuple[str, int], line: int = 2) -> list[tuple[str, int, str]]:
    """The findings of rules `(id, words)` that stand one line apart in the spec file from `line` on."""
    return [(SPEC, line + number, spec_length.too_long_fact(identifier, count)) for number, (identifier, count) in enumerate(rules)]


@pytest.mark.parametrize(("count", "red"), [(OVER, True), (AT, False)], ids=["over the limit", "at the limit"])
def test_a_rule_a_change_adds_is_too_long_over_the_limit_and_clean_at_it(branched, capsys, count, red):
    """SPECLENGTH-1: a rule over the limit is a `too long` finding at its definition, one at the limit is none."""
    repo = branched(spec_with(SHORT), spec_with(SHORT, rule("X-1", count)))
    code, printed, found = judged(repo, capsys)
    expected = (1, too_long(("X-1", count), line=3)) if red else (0, [])
    actual = (code, found)
    assert actual == expected
    if red:
        finding = rule_findings(repo, Rule.SPEC_LENGTH)[0]
        assert (finding.event, finding.fix) == (FindingEvent.TOO_LONG, spec_length.FIX)
        assert_row_prints_finding(finding_rows(printed, finding.location)[0], finding)


def test_an_edited_rule_over_the_limit_is_a_finding_and_its_untouched_neighbour_is_none(branched, capsys):
    """SPECLENGTH-3: a rule whose text differs from the base's under its ID counts, a long one that no change touches does not."""
    base = spec_with(rule("X-1", OVER), "", rule("X-2", OVER))
    repo = branched(base, spec_with(rule("X-1", OVER + 1), "", rule("X-2", OVER)))
    code, _, found = judged(repo, capsys)
    assert (code, found) == (1, too_long(("X-1", OVER + 1)))


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        pytest.param(["| ID | Text |", "| --- | --- |", f"| X-1 | {words(OVER)} |", f"| X-2 | {words(AT)} |"], [("X-1", OVER)], id="a table row counts alone by its cells after the ID"),
        pytest.param(["| ID | Text |", "| --- | --- |", f"| X-1 | {words(AT // 2 + 5)} |", f"| X-2 | {words(AT // 2 + 5)} |"], [], id="two table rows are two rules"),
        pytest.param([f"- X-1: {words(OVER - 3)} `a b c`"], [("X-1", OVER)], id="inline code counts by its tokens"),
        pytest.param([f"- X-1: {words(OVER - 2)} [two words](https://example.test/page)"], [("X-1", OVER)], id="a link counts by its visible words"),
        pytest.param([f"- X-1: **Title.** {words(OVER - 1)}"], [("X-1", OVER)], id="a bold title counts as written"),
        pytest.param([rule("X-1", 20), f"  - {words(OVER - 20)}"], [("X-1", OVER)], id="a nested item without an ID belongs to its rule"),
        pytest.param([rule("X-1", AT - 2), "  1. one", "  2) two"], [], id="a nested ordered item's marker counts for no word"),
        pytest.param([rule("X-1", 20), f"  {words(OVER - 23)} in 2026. done"], [("X-1", OVER)], id="a number inside a wrapped line counts as a word"),
        pytest.param([rule("X-1", 20), "", f"  {words(OVER - 20)}"], [("X-1", OVER)], id="a paragraph after a blank line belongs to its rule"),
        pytest.param([rule("X-1", AT), f"  - X-2: {words(OVER)}"], [("X-2", OVER)], id="a nested item with an ID is a rule of its own"),
        pytest.param([rule("X-1", AT), "  ```", f"  {words(5)}", "  ```"], [], id="a fenced block counts for no rule"),
        pytest.param(["- X-1 (retired).", f"  {words(OVER)}"], [], id="a retired rule's text counts for no rule"),
        pytest.param(["# Heading", f"  {words(OVER)}"], [], id="text outside every rule counts for no rule"),
    ],
)
def test_a_rule_counts_the_words_of_its_text_and_each_table_row_is_one_rule(branched, capsys, lines, expected):
    """SPECLENGTH-4, SPECLENGTH-5, SPECLENGTH-6: a rule is its item with what stands under it or its row's cells after the ID, and a
    word is a token with a letter or a digit."""
    repo = branched(spec_with(SHORT), spec_with(SHORT, *lines))
    assert [fact for _, _, fact in judged(repo, capsys)[2]] == [spec_length.too_long_fact(identifier, count) for identifier, count in expected]


LONG = rule("X-1", OVER)


@pytest.mark.parametrize(
    ("base", "head", "expected"),
    [
        pytest.param(spec_with(LONG), spec_with(f"- X-1: {words(10)}", f"  {words(OVER - 10)}"), [], id="re-wrapped"),
        pytest.param({"docs/a.md": f"{LONG}\n"}, {"docs/a.md": "", "docs/b.md": f"{LONG}\n"}, [], id="moved to another file"),
        pytest.param({"docs/a.md": f"{LONG}\n"}, {"docs/a.md": None, "docs/b.md": f"{LONG}\n"}, [], id="moved by deleting the old file"),
        pytest.param({"docs/a.md": f"{LONG}\n", "docs/b.md": "# B\n"}, {"docs/b.md": f"# B\n\n{LONG}\n"}, [], id="copied from a file the change leaves alone"),
        pytest.param(spec_with(LONG), spec_with(rule("X-2", OVER)), [("X-2", OVER)], id="renumbered"),
        pytest.param(spec_with(LONG), spec_with("- X-1 (retired)."), [], id="retired"),
    ],
)
def test_a_rule_with_the_base_text_under_its_id_is_untouched_wherever_it_stands(branched, capsys, base, head, expected):
    """SPECLENGTH-1, SPECLENGTH-3: the same words under the same ID touch nothing, so a re-wrap, a move and a retirement are clean and a renumbering is a new rule."""
    assert judged(branched(base, head), capsys)[2] == too_long(*expected)


HELD = OVER + 2


def numbered(count: int, first: int = 0) -> str:
    """`count` words that differ from one another, from word number `first` on, so a changed, dropped or moved word shows in the text."""
    return " ".join(f"w{number}" for number in range(first, first + count))


LOST_A_WORD = numbered(HELD).replace("w3 ", "", 1)
SWAPPED_WORDS = numbered(HELD).replace("w3 w4", "w4 w3", 1)


@pytest.mark.parametrize(
    ("kept", "expected"),
    [
        pytest.param(LOST_A_WORD, [], id="only loses a word"),
        pytest.param(f"{LOST_A_WORD} extra", [("X-1", HELD)], id="loses one word and gains another"),
        pytest.param(SWAPPED_WORDS, [("X-1", HELD)], id="only reorders words"),
    ],
)
def test_a_long_rule_that_only_loses_words_is_untouched_and_one_that_also_gains_a_word_is_edited(branched, capsys, kept, expected):
    """SPECLENGTH-3: the base words with some removed, in order, touch nothing."""
    repo = branched(spec_with(f"- X-1: {numbered(HELD)}"), spec_with(f"- X-1: {kept}"))
    assert judged(repo, capsys)[2] == too_long(*expected)


def converted(text: str, identifier: str = "X-1") -> str:
    return f"- {identifier}: {text}\n"


def too_long_in(path: str, text: str, identifier: str = "X-1") -> tuple[str, str]:
    return path, spec_length.too_long_fact(identifier, len(text.split()))


UNREAD_FORM_LINES = {
    "a heading": "# {id}: {text}",
    "a bold ID at an item's start": "- **{id}** {text}",
    "an ID in parentheses at a line's end": "{text} ({id})",
}
HELD_TEXT = numbered(HELD)
NEIGHBOUR_TEXT = numbered(HELD, first=HELD)
SWAPPED_TEXT = " ".join([*HELD_TEXT.split()[1::-1], *HELD_TEXT.split()[2:]])


@pytest.mark.parametrize("form", UNREAD_FORM_LINES.values(), ids=list(UNREAD_FORM_LINES))
@pytest.mark.parametrize(
    ("head", "expected"),
    [
        pytest.param({"docs/a.md": converted(HELD_TEXT)}, [], id="converted with the same words is untouched"),
        pytest.param({"docs/a.md": None, "docs/b.md": converted(HELD_TEXT)}, [], id="converted in another file than the base's form is untouched"),
        pytest.param({"docs/b.md": converted(HELD_TEXT)}, [], id="converted in a file where the file with the form is left alone is untouched"),
        pytest.param({"docs/a.md": converted(f"{HELD_TEXT.rsplit(' ', 1)[0]} changed")}, [too_long_in("docs/a.md", HELD_TEXT)], id="converted with one word changed is too long"),
        pytest.param({"docs/a.md": converted(HELD_TEXT.rsplit(" ", 1)[0])}, [too_long_in("docs/a.md", HELD_TEXT.rsplit(" ", 1)[0])], id="converted with the last word dropped is too long"),
        pytest.param({"docs/a.md": converted(HELD_TEXT.split(" ", 1)[1])}, [too_long_in("docs/a.md", HELD_TEXT.split(" ", 1)[1])], id="converted with the first word dropped is too long"),
        pytest.param({"docs/a.md": converted(f"{HELD_TEXT} added")}, [too_long_in("docs/a.md", f"{HELD_TEXT} added")], id="converted with a word added is too long"),
        pytest.param({"docs/a.md": converted(SWAPPED_TEXT)}, [too_long_in("docs/a.md", SWAPPED_TEXT)], id="converted with the same words in another order is too long"),
        pytest.param({"docs/a.md": converted(NEIGHBOUR_TEXT)}, [too_long_in("docs/a.md", NEIGHBOUR_TEXT)], id="converted with another form's words is too long"),
        pytest.param({"docs/a.md": converted(f"{HELD_TEXT} {NEIGHBOUR_TEXT}")}, [too_long_in("docs/a.md", f"{HELD_TEXT} {NEIGHBOUR_TEXT}")], id="converted with the next form's words taken in is too long"),
        pytest.param({"docs/a.md": converted(HELD_TEXT, "X-3")}, [too_long_in("docs/a.md", HELD_TEXT, "X-3")], id="a new ID over the limit is too long"),
        pytest.param({"docs/a.md": None, "docs/b.md": converted(f"{HELD_TEXT.rsplit(' ', 1)[0]} changed")}, [too_long_in("docs/b.md", HELD_TEXT)], id="no base file holding its words makes it too long"),
    ],
)
def test_a_rule_converted_from_an_unread_form_is_untouched_only_with_the_words_of_that_form_in_order(branched, capsys, form, head, expected):
    """SPECLENGTH-3: the base's unread form holds the ID, and a conversion with exactly its text adds and edits nothing."""
    base = form.format(id="X-1", text=HELD_TEXT) + "\n\n" + form.format(id="X-2", text=NEIGHBOUR_TEXT) + "\n"
    repo = branched({"docs/a.md": base, "docs/b.md": "# B\n"}, head)
    assert [(path, fact) for path, _, fact in judged(repo, capsys)[2]] == expected


PLAIN_NEIGHBOURS = {
    "a heading before a heading without an ID": (f"# X-1: {HELD_TEXT}\n\n# Plain\n\n{NEIGHBOUR_TEXT}\n", f"{HELD_TEXT} {NEIGHBOUR_TEXT}"),
    "a bold item before a paragraph at its indent": (f"- **X-1** {HELD_TEXT}\n\n{NEIGHBOUR_TEXT}\n", f"{HELD_TEXT} {NEIGHBOUR_TEXT}"),
    "an ID in parentheses after a paragraph and a blank line": (f"{NEIGHBOUR_TEXT}\n\n{HELD_TEXT} (X-1)\n", f"{NEIGHBOUR_TEXT} {HELD_TEXT}"),
    "an ID in parentheses closing a paragraph of several lines": (f"{NEIGHBOUR_TEXT}\n\n{HELD_TEXT.replace(' ', chr(10), 1)} (X-1)\n", f"{NEIGHBOUR_TEXT} {HELD_TEXT}"),
    "an ID in parentheses after a fenced block": (f"{NEIGHBOUR_TEXT}\n```\ncode\n```\n{HELD_TEXT} (X-1)\n", f"{NEIGHBOUR_TEXT} {HELD_TEXT}"),
}


@pytest.mark.parametrize(("base", "with_neighbour"), PLAIN_NEIGHBOURS.values(), ids=list(PLAIN_NEIGHBOURS))
@pytest.mark.parametrize("taken_in", [False, True], ids=["converted with its own words is untouched", "converted with a plain neighbour's words taken in is too long"])
def test_an_unread_form_holds_only_its_own_text_not_that_of_a_plain_neighbour(branched, capsys, base, with_neighbour, taken_in):
    """SPECLENGTH-3: the form's text ends where a heading, a rule, a line at its indent, a blank line or a fenced block ends it, so a
    neighbour's words that a conversion takes in are an added edit."""
    text = with_neighbour if taken_in else HELD_TEXT
    repo = branched({"docs/a.md": base, "docs/b.md": "# B\n"}, {"docs/a.md": converted(text)})
    assert [(path, fact) for path, _, fact in judged(repo, capsys)[2]] == ([too_long_in("docs/a.md", text)] if taken_in else [])


def test_a_long_rule_over_an_unchanged_markdown_symlink_that_leaves_the_repository_is_judged_not_refused(build_repo, elsewhere, capsys):
    """SPECLENGTH-3: a tracked Markdown file the tree cannot read is named unread and holds no form, so the changed long rule is `too long`."""
    repo = build_repo(spec_with(SHORT))
    (elsewhere / "outside.md").write_text("# Outside\n")
    (repo / "docs/link.md").symlink_to(elsewhere / "outside.md")
    git(repo, "add", "-A", "-f")
    git(repo, "commit", "-q", "-m", "link")
    git(repo, "update-ref", ORIGIN_MAIN, "HEAD")
    change(repo, spec_with(SHORT, rule("X-1", OVER)))
    assert judged(repo, capsys)[2] == too_long(("X-1", OVER), line=3)


def test_a_base_file_that_is_not_utf8_defines_no_rule_so_a_long_rule_in_its_place_is_new(branched, capsys):
    """SPECLENGTH-3: a base file that is not text holds no rule of the base's, so the head's long rule is added."""
    repo = branched({"README.md": "x\n"}, {"docs/a.md": b"\xff\xfe\n"})
    git(repo, "update-ref", ORIGIN_MAIN, "HEAD")
    change(repo, {"docs/a.md": f"{LONG}\n"})
    assert judged(repo, capsys)[2] == [("docs/a.md", 1, spec_length.too_long_fact("X-1", OVER))]


@pytest.mark.parametrize(
    ("changes", "committed", "base", "expected"),
    [
        pytest.param(spec_with(SHORT, rule("X-1", OVER)), True, spec_with(SHORT), too_long(("X-1", OVER), line=3), id="committed on the branch"),
        pytest.param(spec_with(SHORT, rule("X-1", OVER)), False, spec_with(SHORT), too_long(("X-1", OVER), line=3), id="uncommitted in the work tree"),
        pytest.param(None, True, spec_with(SHORT, rule("X-1", OVER)), [], id="main's own commit"),
    ],
)
def test_a_change_is_what_the_tree_holds_beyond_the_merge_base_with_origin_main_uncommitted_edits_included(branched, capsys, changes, committed, base, expected):
    """SPECLENGTH-2: the work tree against the merge base of HEAD and origin/main, so main's own commit changes nothing."""
    assert judged(branched(base, changes, committed), capsys)[2] == expected


@pytest.mark.parametrize("merged", [False, True], ids=["a local run on the branch", "the pull request's merge commit"])
def test_what_main_changed_after_the_branch_point_is_not_counted_and_the_branchs_own_edit_is(build_repo, capsys, merged):
    """SPECLENGTH-2: the base is the merge base, which is main's tip in a merge commit, never origin/main's tip as a local run sees it."""
    repo = build_repo({"docs/a.md": f"{rule('R-1', OVER)}\n", "docs/b.md": f"{SHORT}\n"})
    git(repo, "branch", "-M", "trunk")
    git(repo, "checkout", "-q", "-b", "feature")
    change(repo, {"docs/b.md": f"{rule('B-1', OVER)}\n"})
    git(repo, "checkout", "-q", "trunk")
    change(repo, {"docs/a.md": f"{rule('R-1', OVER + 5)}\n"})
    git(repo, "update-ref", ORIGIN_MAIN, "trunk")
    git(repo, "checkout", "-q", "feature")
    if merged:
        git(repo, "merge", "-q", "--no-ff", "-m", "merge", "trunk")
    code, _, found = judged(repo, capsys)
    assert (code, found) == (1, [("docs/b.md", 1, spec_length.too_long_fact("B-1", OVER))])


def a_shallow_clone_that_does_not_reach_the_merge_base(build_repo, elsewhere) -> Path:
    origin = build_repo(spec_with(SHORT))
    git(origin, "branch", "-M", "main")
    git(origin, "checkout", "-q", "-b", "feature")
    change(origin, spec_with(SHORT, rule("X-1", OVER)))
    git(origin, "checkout", "-q", "main")
    change(origin, spec_with(SHORT, "- Y-2: short."))
    git(origin, "checkout", "-q", "feature")
    clone = shallow_clone(origin, elsewhere)
    git(clone, "fetch", "-q", "--depth", "1", "origin", f"main:{ORIGIN_MAIN}")
    return clone


def a_shallow_clone_on_main_itself(build_repo, elsewhere) -> Path:
    origin = build_repo(spec_with(SHORT, rule("X-1", OVER)))
    git(origin, "branch", "-M", "main")
    return shallow_clone(origin, elsewhere)


@pytest.mark.parametrize(
    ("start", "step"),
    [
        pytest.param(lambda build_repo, elsewhere: build_repo(spec_with(rule("X-1", OVER))), checkout.FETCH_DEFAULT_BRANCH_STEP, id="no origin/main ref"),
        pytest.param(a_shallow_clone_that_does_not_reach_the_merge_base, checkout.UNSHALLOW_STEP, id="a shallow clone that does not reach the merge base"),
    ],
)
def test_a_long_rule_and_no_merge_base_with_origin_main_cannot_be_judged_and_names_the_next_step(build_repo, elsewhere, capsys, start, step):
    """SPECLENGTH-7, SPECLENGTH-8: exit 2 with the refusal and the step that fetches the base, never a pass that judged nothing."""
    repo = start(build_repo, elsewhere)
    refusal = next(verdict.refusal for verdict in check_result(repo, named=DEBT).verdicts if verdict.rule is Rule.SPEC_LENGTH)
    assert (door_in(repo, CHECK_WORD, Area.DEBT.value), refusal.reason.fact, refusal.reason.next_steps) == (2, spec_length.NO_BASE_FACT, (step,))


def test_running_the_printed_fetch_step_in_a_single_branch_clone_lets_the_next_run_judge(build_repo, elsewhere):
    """SPECLENGTH-8: a single-branch clone has no refspec that creates `origin/main`, so the printed step names that ref."""
    origin = build_repo(spec_with(SHORT))
    git(origin, "branch", "-M", "main")
    git(origin, "checkout", "-q", "-b", "feature")
    change(origin, spec_with(SHORT, rule("X-1", OVER)))
    clone = elsewhere / "single-branch"
    git(origin, "clone", "-q", "--single-branch", "--branch", "feature", f"file://{origin}", str(clone))
    refusal = next(verdict.refusal for verdict in check_result(clone, named=DEBT).verdicts if verdict.rule is Rule.SPEC_LENGTH)
    (step,) = refusal.reason.next_steps
    subprocess.run(shlex.split(step.text), cwd=clone, check=True, capture_output=True, timeout=60)
    assert door_in(clone, CHECK_WORD, Area.DEBT.value) == 1


@pytest.mark.parametrize(
    "start",
    [
        pytest.param(lambda build_repo, elsewhere: build_repo(spec_with(SHORT)), id="no long rule asks git for nothing"),
        pytest.param(a_shallow_clone_on_main_itself, id="a depth-1 clone on main's own commit"),
    ],
)
def test_a_tree_with_no_long_rule_or_on_main_itself_needs_no_fetch_and_is_clean(build_repo, elsewhere, start):
    """SPECLENGTH-9: the base is asked only where a live rule is over the limit, and on main's own commit it is HEAD."""
    repo = start(build_repo, elsewhere)
    assert (door_in(repo, CHECK_WORD, Area.DEBT.value), rule_findings(repo, Rule.SPEC_LENGTH)) == (0, [])


@pytest.mark.parametrize("baseline", [DEBT_BASELINE_STATES["a baseline held"], None, spec_table("Y-1")], ids=["a baseline held", "no baseline", "a spec table"])
def test_the_rule_is_red_with_and_without_a_baseline_file_whatever_tables_it_holds(branched, capsys, baseline):
    """SPECLENGTH-10: it needs no baseline and no config, so it judges every repository the same."""
    files = {} if baseline is None else {BASELINE_PATH: baseline}
    repo = branched({**spec_with(SHORT), **files}, spec_with(SHORT, rule("X-1", OVER)))
    code, _, found = judged(repo, capsys)
    assert (code, found) == (1, too_long(("X-1", OVER), line=3))
