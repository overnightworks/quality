"""A held ceiling entry the tree no longer measures: which can fall and why, and what `--fix` does with each."""

import datetime
from pathlib import Path

import pytest

from quality.baseline_file import BASELINE_PATH, Key, Metric, load_baseline
from quality.config import GeneratedFile
from quality.config_entries import CONFIG_PATH
from quality.ratchet import Measured, gone_entries
from tests.support.baselines import rendered_with_clones
from tests.support.door import CHECK_WORD, FIX_WORDS, digest, fixed
from tests.support.generated_files import MANDATORY_JOB, gate_declaring, generated_config
from tests.support.git_repositories import git, put
from tests.support.source_code import branchy_function, long_file, long_function
from tests.support.verdict import ONLY_DECLARED, gate_config, verdict_streams, verdict_view
from tests.support.verdict import declared as declared_line_of
from tests.support.verdict_renames import commit_all


def entry(metric: Metric, path: str, symbol: str = "") -> Key:
    return Key(metric, path, symbol)


def declared(*paths: str) -> list[GeneratedFile]:
    return [GeneratedFile(path, MANDATORY_JOB, "#1", datetime.date(2026, 1, 1), "written by a generator") for path in paths]


def checked(capsys, repo: Path) -> tuple[int, str, str]:
    return fixed(capsys, repo, CHECK_WORD, "debt")


@pytest.mark.parametrize(
    ("held", "measured", "tracked", "generated", "expected"),
    [
        pytest.param(entry(Metric.FILE_LINES, "src/legacy.py"), [], {"src/a.py"}, [], "file is gone", id="a file the index no longer tracks"),
        pytest.param(entry(Metric.FUNCTION_LINES, "src/legacy.py", "long_one"), [], {"src/a.py"}, [], "function long_one is gone", id="a function of that file"),
        pytest.param(
            entry(Metric.FUNCTION_LINES, "src/a.py", "long_one"),
            [entry(Metric.FILE_LINES, "src/a.py")],
            {"src/a.py"},
            [],
            "function long_one is gone",
            id="a function its Python file lost",
        ),
        pytest.param(
            entry(Metric.CCN, "src/a.py", "branchy"),
            [entry(Metric.FILE_LINES, "src/a.py")],
            {"src/a.py"},
            [],
            "function branchy is gone",
            id="a CCN entry its Python file lost",
        ),
        pytest.param(
            entry(Metric.FILE_LINES, "gen/api.py"),
            [entry(Metric.FILE_LINES, "src/a.py")],
            {"src/a.py", "gen/api.py"},
            declared("gen/api.py"),
            "file is left out as generated",
            id="a declared generated file",
        ),
        pytest.param(
            entry(Metric.FUNCTION_LINES, "gen/api.py", "long_one"),
            [],
            {"gen/api.py"},
            declared("gen/api.py"),
            "function long_one is left out as generated",
            id="a function of a declared generated file",
        ),
        pytest.param(entry(Metric.FILE_LINES, "gen/old.py"), [], {"src/a.py"}, declared("gen/old.py"), "file is gone", id="declared and untracked is gone"),
        pytest.param(entry(Metric.FILE_LINES, "src/a.py"), [], {"src/a.py"}, [], None, id="tracked and off the disk stands"),
        pytest.param(
            entry(Metric.FILE_LINES, "src/a.py"), [], {"src/a.py"}, declared("src/a.py"), "file is left out as generated", id="tracked, off the disk and declared is left out"
        ),
        pytest.param(
            entry(Metric.FUNCTION_LINES, "src/a.ts", "big"),
            [entry(Metric.FILE_LINES, "src/a.ts")],
            {"src/a.ts"},
            [],
            "function big is gone",
            id="a function entry its TypeScript file lost",
        ),
        pytest.param(
            entry(Metric.FUNCTION_LINES, "src/a.tsx", "big"),
            [entry(Metric.FILE_LINES, "src/a.tsx")],
            {"src/a.tsx"},
            [],
            None,
            id="a function entry under a lines-only suffix stands",
        ),
        pytest.param(entry(Metric.FILE_LINES, "docs.md"), [], {"docs.md"}, [], None, id="an undeclared file in no measured language stands"),
        pytest.param(
            entry(Metric.FILE_LINES, "docs.md"), [], {"docs.md"}, declared("docs.md"), "file is left out as generated", id="a declared file in no measured language is left out"
        ),
        pytest.param(entry(Metric.FILE_LINES, "src/a.py"), [entry(Metric.FILE_LINES, "src/a.py")], {"src/a.py"}, [], None, id="a measured entry is not gone"),
    ],
)
def test_a_held_entry_without_a_measurement_is_gone_left_out_or_stands_by_the_index_and_the_declarations(held, measured, tracked, generated, expected):
    """CEILING-1, CEILING-7, CEILING-8, GENERATED-10: an entry whose path the index no longer tracks, or whose Python
    or script file lost the function, is gone; a tracked file off the disk and an entry under no measured function stand; a
    declared file's entry is left out as generated."""
    measurements = {key: Measured(90, 1) for key in measured}
    gone = gone_entries({held: 900}, measurements, frozenset(tracked), generated)
    assert gone == ({} if expected is None else {held: expected})


@pytest.mark.integration
@pytest.mark.parametrize(
    ("files", "held", "checking", "fixing"),
    [
        pytest.param(
            {"src/a.py": "x = 1\n"},
            '[file_lines]\n"src/legacy.py" = 802\n',
            "  ! debt          1 finding\n"
            "    ! src/legacy.py  can fall  file is gone · ceiling 802 lines\n"
            "      fix: quality check --fix\n"
            "! 1 finding in 1 area · <1s\n",
            "  ✓ debt          lowered        1 entry · quality/baseline.toml\n"
            "    ✓ src/legacy.py  dropped  file is gone\n"
            "✓ clean · ceiling lowered by 1 entry · 1 area · <1s\n",
            id="file",
        ),
        pytest.param(
            {"src/a.py": "x = 1\n"},
            '[function_lines."src/a.py"]\nlong_one = 70\n',
            "  ! debt          1 finding\n"
            "    ! src/a.py  can fall  function long_one is gone · ceiling 70 lines\n"
            "      fix: quality check --fix\n"
            "! 1 finding in 1 area · <1s\n",
            "  ✓ debt          lowered        1 entry · quality/baseline.toml\n"
            "    ✓ src/a.py  dropped  function long_one is gone\n"
            "✓ clean · ceiling lowered by 1 entry · 1 area · <1s\n",
            id="function",
        ),
        pytest.param(
            {"src/a.py": "x = 1\n"},
            '[ccn."src/a.py"]\nbranchy = 19\n',
            "  ! debt          1 finding\n"
            "    ! src/a.py  can fall  function branchy is gone · ceiling CCN 19\n"
            "      fix: quality check --fix\n"
            "! 1 finding in 1 area · <1s\n",
            "  ✓ debt          lowered        1 entry · quality/baseline.toml\n"
            "    ✓ src/a.py  dropped  function branchy is gone\n"
            "✓ clean · ceiling lowered by 1 entry · 1 area · <1s\n",
            id="ccn",
        ),
        pytest.param(
            {"gen/types.ts": "export {};\n" * 900, CONFIG_PATH: gate_declaring("gen/types.ts")},
            '[file_lines]\n"gen/types.ts" = 850\n',
            "  ! debt          1 finding\n"
            "    ! gen/types.ts  can fall  file is left out as generated · ceiling 850 lines\n"
            "      fix: quality check --fix\n"
            "! 1 finding in 1 area · <1s\n",
            "  ✓ debt          lowered        1 entry · quality/baseline.toml\n"
            "    ✓ gen/types.ts  dropped  file is left out as generated\n"
            "✓ clean · ceiling lowered by 1 entry · 1 area · <1s\n",
            id="generated file",
        ),
        pytest.param(
            {"gen/api.py": long_function(70), CONFIG_PATH: gate_declaring("gen/api.py")},
            '[function_lines."gen/api.py"]\nlong_one = 70\n',
            "  ! debt          1 finding\n"
            "    ! gen/api.py  can fall  function long_one is left out as generated · ceiling 70 lines\n"
            "      fix: quality check --fix\n"
            "! 1 finding in 1 area · <1s\n",
            "  ✓ debt          lowered        1 entry · quality/baseline.toml\n"
            "    ✓ gen/api.py  dropped  function long_one is left out as generated\n"
            "✓ clean · ceiling lowered by 1 entry · 1 area · <1s\n",
            id="generated function",
        ),
    ],
)
def test_a_gone_entry_can_fall_and_the_fix_drops_it(build_repo, capsys, files, held, checking, fixing):
    """FIX-8, CEILING-7, GENERATED-10, ROW-18: the entry of a gone path or of a declared file is a `can fall` row with
    no line and the fix `quality check --fix`; once the fix drops it, counted among the lowered, the clean row counts no
    entry."""
    repo = build_repo({**files, BASELINE_PATH: rendered_with_clones(held)})
    assert checked(capsys, repo) == (1, checking, "")
    assert fixed(capsys, repo, *FIX_WORDS) == (0, fixing, "")
    assert (repo / BASELINE_PATH).read_text() == "# Measured by `quality check --fix`. Entries only ever go down.\n\n[clones]\n"
    assert checked(capsys, repo) == (0, "  ✓ debt          clean          ceiling held · 0 entries, 0 clone pairs\n✓ clean · 1 area · <1s\n", "")


@pytest.mark.integration
def test_a_gone_entry_row_follows_the_measured_can_fall_rows(build_repo, capsys):
    """FIX-3, FIX-8, CEILING-6, CEILING-7: the rows of entries the tree measures lower stand first, the row of a gone
    entry after them with no line; the fix lowers the first and drops the second, counted among the lowered."""
    held = '[ccn."src/cart.py"]\nbranchy = 19\n\n[file_lines]\n"src/orders.py" = 826\n"src/legacy.py" = 802\n'
    repo = build_repo({"src/cart.py": branchy_function(17), "src/orders.py": long_file(812), BASELINE_PATH: rendered_with_clones(held)})
    checking = (
        "  ! debt          3 findings\n"
        "    ! src/cart.py:1  can fall  function branchy has CCN 17 · ceiling 19\n"
        "    ! src/orders.py  can fall  file has 812 lines · ceiling 826\n"
        "    ! src/legacy.py  can fall  file is gone · ceiling 802 lines\n"
        "      fix: quality check --fix\n"
        "! 3 findings in 1 area · <1s\n"
    )
    fixing = (
        "  ✓ debt          lowered        3 entries · quality/baseline.toml\n"
        "    ✓ src/cart.py:1  lowered  function branchy CCN 19 → 17\n"
        "    ✓ src/orders.py  lowered  file 826 → 812 lines\n"
        "    ✓ src/legacy.py  dropped  file is gone\n"
        "✓ clean · ceiling lowered by 3 entries · 1 area · <1s\n"
    )
    assert checked(capsys, repo) == (1, checking, "")
    assert fixed(capsys, repo, *FIX_WORDS) == (0, fixing, "")


def moved_with_git(pull_request) -> Path:
    """A pull request whose base holds the old file and its entry, before any move."""
    repo, commit_base = pull_request
    put(repo / "src/old.py", long_function(70))
    commit_base(rendered_with_clones('[function_lines."src/old.py"]\nlong_one = 70\n'))
    return repo


@pytest.mark.integration
def test_a_staged_move_is_gone_beside_new_debt(pull_request, capsys):
    """CEILING-4, CEILING-7, FIX-42, FIX-44: after a staged move `check` reads no history: the new path is new debt and
    the old path is a gone entry that can fall; one fix moves the entry and clears both."""
    repo = moved_with_git(pull_request)
    git(repo, "mv", "src/old.py", "src/new.py")
    checking = (
        "  ! debt          2 findings\n"
        "    ! src/new.py:1  new debt  function long_one has 70 lines · debt from 60 lines\n"
        "      fix: split the function below 60 lines\n"
        "    ! src/old.py    can fall  function long_one is gone · ceiling 70 lines\n"
        "      fix: quality check --fix\n"
        "! 2 findings in 1 area · <1s\n"
    )
    assert checked(capsys, repo) == (1, checking, "")
    code, out, _ = fixed(capsys, repo, *FIX_WORDS)
    assert (code, "moved  function long_one 70 lines from src/old.py" in out, "dropped" in out) == (0, True, False)
    assert checked(capsys, repo)[0] == 0


@pytest.mark.integration
def test_an_untracked_move_destination_keeps_the_entry(pull_request, capsys):
    """CEILING-1, CEILING-4, FIX-41, FIX-42: a moved file the index does not yet track leaves its old entry standing;
    the tracked new path is new debt, and once the move is staged the fix moves the entry."""
    repo = moved_with_git(pull_request)
    (repo / "src/old.py").rename(repo / "src/new.py")
    before = digest(repo)
    assert checked(capsys, repo)[0] == 0
    code, out, _ = fixed(capsys, repo, *FIX_WORDS)
    assert (code, "dropped" in out, digest(repo)) == (0, False, before)
    git(repo, "add", "src/new.py")
    code, out, _ = checked(capsys, repo)
    assert (code, "new debt" in out, "can fall" in out) == (1, True, False)
    git(repo, "add", "-A")
    code, out, _ = fixed(capsys, repo, *FIX_WORDS)
    assert (code, "moved" in out, "dropped" in out) == (0, True, False)


@pytest.mark.integration
def test_a_staged_deletion_with_an_untracked_destination_drops_the_entry_until_the_file_is_tracked(pull_request, capsys):
    """FIX-8, CEILING-4, CEILING-7, FIX-42: an entry whose path a staged deletion leaves the index is gone while the
    file stands untracked elsewhere and the fix drops it; tracking the new path makes it new debt, and with the
    committed ceiling restored the fix moves the entry instead."""
    repo = moved_with_git(pull_request)
    (repo / "src/old.py").rename(repo / "src/new.py")
    git(repo, "rm", "-q", "--cached", "src/old.py")
    assert "function long_one is gone" in checked(capsys, repo)[1]
    code, out, _ = fixed(capsys, repo, *FIX_WORDS)
    assert (code, "dropped  function long_one is gone" in out, "src/old.py" in (repo / BASELINE_PATH).read_text()) == (0, True, False)
    git(repo, "add", "src/new.py")
    code, out, _ = checked(capsys, repo)
    assert (code, "new debt" in out) == (1, True)
    git(repo, "checkout", "HEAD", "--", BASELINE_PATH)
    code, out, _ = fixed(capsys, repo, *FIX_WORDS)
    assert (code, "moved" in out, "dropped" in out) == (0, True, False)


@pytest.mark.integration
def test_a_sparse_checkout_keeps_the_entries_it_does_not_hold(build_repo, capsys):
    """CEILING-1: a sparse checkout leaves the entries of the files it does not hold standing, unchanged by the fix."""
    held = rendered_with_clones('[function_lines."src/out/b.py"]\nlong_one = 70\n')
    repo = build_repo({"src/in/a.py": "x = 1\n", "src/out/b.py": long_function(70), BASELINE_PATH: held})
    git(repo, "sparse-checkout", "set", "src/in", "quality")
    before = digest(repo)
    assert (repo / "src/out/b.py").exists() is False
    assert checked(capsys, repo)[0] == 0
    code, out, _ = fixed(capsys, repo, *FIX_WORDS)
    assert (code, "dropped" in out, digest(repo)) == (0, False, before)


@pytest.mark.integration
def test_a_deletion_on_disk_only_stands_until_it_is_staged(build_repo, capsys):
    """FIX-8, CEILING-1, CEILING-7: a file deleted on disk only stands, its entry kept by the fix, until the deletion is
    staged; then its entry is gone and the fix drops it."""
    repo = build_repo({"src/a.py": long_function(70), BASELINE_PATH: rendered_with_clones('[function_lines."src/a.py"]\nlong_one = 70\n')})
    (repo / "src/a.py").unlink()
    before = digest(repo)
    assert checked(capsys, repo)[0] == 0
    code, out, _ = fixed(capsys, repo, *FIX_WORDS)
    assert (code, "dropped" in out, digest(repo)) == (0, False, before)
    git(repo, "add", "-A")
    assert "function long_one is gone" in checked(capsys, repo)[1]
    assert fixed(capsys, repo, *FIX_WORDS)[0] == 0
    assert load_baseline((repo / BASELINE_PATH).read_text()).size == {}


@pytest.mark.integration
def test_an_unparsable_file_refuses_before_anything_is_gone(build_repo, capsys):
    """SIZE-10, SIZE-11: a file Python cannot parse refuses the check and the fix before any entry is judged gone, and
    the fix writes nothing."""
    held = rendered_with_clones('[file_lines]\n"src/legacy.py" = 802\n')
    repo = build_repo({"src/bad.py": "def broken(:\n", BASELINE_PATH: held})
    before = digest(repo)
    for words in ((CHECK_WORD, "debt"), FIX_WORDS):
        code, out, _ = fixed(capsys, repo, *words)
        assert (code, "not valid Python" in out, "is gone" in out, digest(repo)) == (2, True, False, before)


@pytest.mark.integration
def test_a_dropped_generated_entry_beside_its_new_declaration_prints_only_the_declaration(pull_request, capsys):
    """GENERATED-10, VERDICT-68: declaring a file and dropping its entry with the fix in one change shows only the
    declaration under the verdict; the dropped entry loosens nothing."""
    repo, commit_base = pull_request
    put(repo / "gen/api.py", long_function(70))
    commit_base(rendered_with_clones('[function_lines."gen/api.py"]\nlong_one = 70\n'))
    put(repo / CONFIG_PATH, gate_config(MANDATORY_JOB) + generated_config(path="gen/api.py"))
    assert fixed(capsys, repo, *FIX_WORDS)[0] == 0
    assert "gen/api.py" not in (repo / BASELINE_PATH).read_text()
    commit_all(repo, "declare and drop")
    commit_base.merge()
    code, out, err = verdict_streams(repo, capsys)
    declared_line = declared_line_of("size leaves out generated file gen/api.py", "#174 of 2026-10-30")
    assert (code, verdict_view(out), err) == (1, [declared_line, ONLY_DECLARED], "next: quality merge o/r#7\n")
