"""The door of `quality check debt --fix`: the frames it prints, what it writes and what it refuses."""

import os
from pathlib import Path

import pytest

from quality import report
from quality.baseline_file import BASELINE_PATH, Key, Metric, load_baseline
from quality.config_entries import CONFIG_PATH
from quality.ratchet import UNKNOWN_TABLE_HINT
from tests.support.architecture import FORBIDDEN, SHOP, contracts_ini
from tests.support.baselines import rendered
from tests.support.check import copy_block, refusal_row
from tests.support.clones import function as clone_function
from tests.support.config_refusals import check_refusals
from tests.support.door import FIX_WORDS, digest, door_in, fixed, restore_step, tree_of
from tests.support.generated_files import gate_declaring, generated_config
from tests.support.git_repositories import git, put, shallow_clone
from tests.support.source_code import branchy_function, long_function
from tests.support.verdict import verdict_streams


def held_ceiling(value: int = 62, clones: bool = True) -> str:
    return rendered(f'[function_lines."src/a.py"]\nlong_one = {value}\n' + ("\n[clones]\n" if clones else ""))


@pytest.mark.integration
def test_a_fix_lowers_each_entry_and_judges_the_tree_against_the_lowered_file(build_repo, capsys):
    """FIX-2, FIX-3: each entry falls to its measured value and the tree is judged clean against the lowered file."""
    held = '[ccn."src/cart.py"]\nbranchy = 19\n\n[function_lines."src/orders.py"]\nlong_one = 70\n\n[clones]\n'
    repo = build_repo({"src/cart.py": branchy_function(17), "src/orders.py": long_function(65), BASELINE_PATH: held})
    printed = (
        "  ✓ debt          lowered        2 entries · quality/baseline.toml\n"
        "    ✓ src/cart.py:1    lowered  function branchy CCN 19 → 17\n"
        "    ✓ src/orders.py:1  lowered  function long_one 70 → 65 lines\n"
        "✓ clean · ceiling lowered by 2 entries · 1 area · <1s\n"
    )
    assert fixed(capsys, repo, *FIX_WORDS) == (0, printed, "")
    assert load_baseline((repo / BASELINE_PATH).read_text()).size == {
        Key(Metric.CCN, "src/cart.py", "branchy"): 17,
        Key(Metric.FUNCTION_LINES, "src/orders.py", "long_one"): 65,
    }


@pytest.mark.integration
def test_a_first_recording_counts_the_entries_it_records_and_runs_clean(build_repo, capsys):
    """FIX-11, FIX-18: a repository with no ceiling gets one recorded, its row counts the entries and the pairs, and
    the run is clean."""
    repo = build_repo({"src/a.py": long_function(62)})
    printed = (
        "  ✓ debt          recorded       1 entry, 0 clone pairs · quality/baseline.toml is new\n"
        "✓ clean · ceiling recorded · 1 area · <1s\n"
    )
    assert fixed(capsys, repo, *FIX_WORDS) == (0, printed, "")


@pytest.mark.integration
def test_a_first_recording_counts_the_clone_pairs_it_records(build_repo, capsys):
    """FIX-11, FIX-18: the row of a first recording counts the clone pairs it records beside the entries."""
    repo = build_repo({"src/a.py": long_function(62), "tests/test_a.py": clone_function("run", "a", "b"), "tests/test_b.py": clone_function("check", "c", "d")})
    printed = (
        "  ✓ debt          recorded       1 entry, 1 clone pair, 0 test twins, 0 copied test helpers · quality/baseline.toml is new\n"
        "✓ clean · ceiling recorded · 1 area · <1s\n"
    )
    assert fixed(capsys, repo, *FIX_WORDS) == (0, printed, "")


@pytest.mark.integration
def test_adopting_the_clones_table_says_the_ceiling_was_recorded(build_repo, capsys):
    """FIX-15, FIX-18: a ceiling without a `[clones]` table takes the pairs, and the row says `recorded` with the pairs
    counted."""
    repo = build_repo({"src/a.py": "use(1)\n", BASELINE_PATH: "", "tests/test_a.py": clone_function("run", "a", "b"), "tests/test_b.py": clone_function("check", "c", "d")})
    printed = (
        "  ✓ debt          recorded       1 clone pair, 0 test twins, 0 copied test helpers · quality/baseline.toml\n"
        "    ✓ quality/baseline.toml  recorded  1 clone pair\n"
        "    ✓ quality/baseline.toml  recorded  0 test twins, 0 copied test helpers\n"
        "✓ clean · ceiling recorded · 1 area · <1s\n"
    )
    assert fixed(capsys, repo, *FIX_WORDS) == (0, printed, "")


@pytest.mark.integration
@pytest.mark.parametrize(
    ("files", "held", "printed", "written"),
    [
        pytest.param(
            {"src/a.py": long_function(71)},
            rendered('[function_lines."src/a.py"]\nlong_one = 64\n\n[clones]\n'),
            "  ! debt          1 finding      nothing lowered\n"
            "    ! src/a.py:1  grew  function long_one has 71 lines · ceiling 64\n"
            "      fix: bring it back to 64 lines or below; a raise is a hand edit and a declared loosening\n"
            "! 1 finding in 1 area · <1s\n",
            None,
            id="grew alone",
        ),
        pytest.param(
            {"src/a.py": long_function(62), "src/orders.py": branchy_function(20)},
            '[function_lines."src/a.py"]\nlong_one = 80\n\n[ccn."src/orders.py"]\nbranchy = 19\n\n[clones]\n',
            "  ! debt          1 finding      1 entry lowered · quality/baseline.toml\n"
            "    ! src/orders.py:1  grew     function branchy has CCN 20 · ceiling 19\n"
            "      fix: bring it back to CCN 19 or below; a raise is a hand edit and a declared loosening\n"
            "    ✓ src/a.py:1       lowered  function long_one 80 → 62 lines\n"
            "! 1 finding in 1 area · ceiling lowered by 1 entry · <1s\n",
            '[ccn."src/orders.py"]\n"branchy" = 19\n\n[function_lines."src/a.py"]\n"long_one" = 62\n\n[clones]\n',
            id="grew beside a fall",
        ),
    ],
)
def test_what_grew_stays_a_finding_and_what_fell_is_the_only_change(build_repo, capsys, files, held, printed, written):
    """FIX-5, FIX-7, CEILING-5: what grew stays a finding whose fix adds that a raise is a hand edit, and the rest still
    falls."""
    repo = build_repo({**files, BASELINE_PATH: held})
    before = (repo / BASELINE_PATH).read_text()
    assert fixed(capsys, repo, *FIX_WORDS) == (1, printed, "")
    assert (repo / BASELINE_PATH).read_text().endswith(before if written is None else written)


@pytest.mark.integration
def test_a_ceiling_that_renders_byte_for_byte_keeps_its_bytes(build_repo, capsys):
    """FIX-31: a ceiling that renders byte for byte keeps its bytes, and the fix says there is nothing to lower."""
    repo = build_repo({"src/a.py": long_function(62), BASELINE_PATH: held_ceiling()})
    before = (repo / BASELINE_PATH).read_bytes()
    code, out, _ = fixed(capsys, repo, *FIX_WORDS)
    assert (code, out.splitlines()[-1], (repo / BASELINE_PATH).read_bytes()) == (0, "✓ clean · nothing to lower · 1 area · <1s", before)


@pytest.mark.integration
def test_a_new_entry_is_never_added_to_a_held_ceiling(build_repo, capsys):
    """FIX-6: a function that is new debt stays a finding and never enters the held ceiling."""
    repo = build_repo({"src/a.py": long_function(62), "src/b.py": branchy_function(20), BASELINE_PATH: held_ceiling()})
    code, out, _ = fixed(capsys, repo, *FIX_WORDS)
    assert (code, "src/b.py" in out, "new debt" in out) == (1, True, True)
    assert "src/b.py" not in (repo / BASELINE_PATH).read_text()


@pytest.mark.integration
def test_the_fixed_ceiling_is_what_the_check_then_holds(build_repo, capsys):
    """FIX-2, FIX-3: the fix judges the tree against the file it wrote, and a later check finds nothing to lower."""
    repo = build_repo({"src/a.py": long_function(62), BASELINE_PATH: '[function_lines."src/a.py"]\nlong_one = 80\n\n[clones]\n'})
    assert fixed(capsys, repo, *FIX_WORDS)[0] == 0
    code, out, _ = fixed(capsys, repo, "check", "debt")
    assert (code, "can fall" in out) == (0, False)


@pytest.mark.integration
def test_a_held_pair_the_tree_lost_is_dropped(build_repo, capsys):
    """FIX-9: a held pair the tree lost is dropped and the ceiling holds no pair."""
    held = '[clones."src/a.py"]\nrun = [["src/gone.py", "run"]]\n'
    repo = build_repo({"src/a.py": "use(1)\n", BASELINE_PATH: held})
    code, out, _ = fixed(capsys, repo, *FIX_WORDS)
    assert (code, "dropped" in out) == (0, True)
    assert load_baseline((repo / BASELINE_PATH).read_text()).clones == frozenset()


def commit_file(repo: Path, name: str, text: str) -> None:
    put(repo / name, text)
    git(repo, "add", "-f", name)
    git(repo, "commit", "-q", "-m", f"write {name}")


def remove_file(repo: Path, name: str) -> None:
    git(repo, "rm", "-q", name)
    git(repo, "commit", "-q", "-m", f"remove {name}")


def sources(build_repo) -> Path:
    repo = build_repo({"src/a.py": long_function(62)})
    git(repo, "branch", "-M", "main")
    return repo


def merged_alone(repo: Path, name: str, text: str) -> None:
    """A merge commit that introduces `name`, which neither parent holds."""
    commit_file(repo, "other.txt", "base\n")
    git(repo, "checkout", "-q", "-b", "side")
    commit_file(repo, "side.txt", "side\n")
    git(repo, "checkout", "-q", "main")
    commit_file(repo, "main.txt", "main\n")
    git(repo, "merge", "-q", "--no-commit", "--no-ff", "side")
    put(repo / name, text)
    git(repo, "add", "-f", name)
    git(repo, "commit", "-q", "-m", "merge")


def removed_from_the_tree(build_repo, text: str) -> Path:
    repo = sources(build_repo)
    commit_file(repo, BASELINE_PATH, text)
    remove_file(repo, BASELINE_PATH)
    return repo


def rm_the_file(build_repo) -> Path:
    repo = sources(build_repo)
    commit_file(repo, BASELINE_PATH, held_ceiling())
    (repo / BASELINE_PATH).unlink()
    return repo


def git_rm_the_file(build_repo) -> Path:
    repo = sources(build_repo)
    commit_file(repo, BASELINE_PATH, held_ceiling())
    git(repo, "rm", "-q", BASELINE_PATH)
    return repo


def a_committed_deletion(build_repo) -> Path:
    return removed_from_the_tree(build_repo, held_ceiling())


def staged_and_never_committed(build_repo) -> Path:
    repo = sources(build_repo)
    put(repo / BASELINE_PATH, held_ceiling())
    git(repo, "add", "-f", BASELINE_PATH)
    (repo / BASELINE_PATH).unlink()
    return repo


def a_merged_side_branch(build_repo) -> Path:
    repo = sources(build_repo)
    git(repo, "checkout", "-q", "-b", "side")
    commit_file(repo, BASELINE_PATH, held_ceiling())
    git(repo, "checkout", "-q", "main")
    commit_file(repo, "main.txt", "main\n")
    git(repo, "merge", "-q", "--no-ff", "-m", "merge", "side")
    remove_file(repo, BASELINE_PATH)
    return repo


def a_branch_a_merge_dropped(build_repo) -> Path:
    repo = sources(build_repo)
    git(repo, "checkout", "-q", "-b", "side")
    commit_file(repo, BASELINE_PATH, held_ceiling())
    git(repo, "checkout", "-q", "main")
    commit_file(repo, "main.txt", "main\n")
    git(repo, "merge", "-q", "-s", "ours", "-m", "merge", "side")
    return repo


def a_merge_that_alone_introduced_it(build_repo) -> Path:
    repo = sources(build_repo)
    merged_alone(repo, BASELINE_PATH, held_ceiling())
    remove_file(repo, BASELINE_PATH)
    return repo


def the_root_commit_then_removed(build_repo) -> Path:
    repo = build_repo({"src/a.py": long_function(62), BASELINE_PATH: held_ceiling()})
    commit_file(repo, "other.txt", "base\n")
    remove_file(repo, BASELINE_PATH)
    return repo


def fix_rows_step() -> str:
    return "fix what the ✗ rows name, then run quality check --fix again"


def refused_pair(next_step: str, found: str = "") -> str:
    return f"error: 1 of 1 area could not check{found}\nnext: {next_step}\n"


@pytest.mark.integration
@pytest.mark.parametrize(
    "arrange",
    [
        rm_the_file,
        git_rm_the_file,
        a_committed_deletion,
        staged_and_never_committed,
        a_merged_side_branch,
        a_branch_a_merge_dropped,
        a_merge_that_alone_introduced_it,
        the_root_commit_then_removed,
    ],
    ids=["rm", "git rm", "committed deletion", "staged and never committed", "a merged side branch", "a branch a merge dropped",
         "a merge that alone introduced it", "the root commit, then removed"],
)
def test_a_ceiling_git_holds_is_no_first_recording(build_repo, capsys, arrange):
    """FIX-11, FIX-12: a ceiling in the index or in any commit `HEAD` reaches is no first recording: the fix refuses
    with the restore step and writes nothing."""
    repo = arrange(build_repo)
    git(repo, "config", "log.showRoot", "false")
    code, out, err = fixed(capsys, repo, *FIX_WORDS)
    assert (code, "  ✗ debt          not fixed      quality/baseline.toml is gone from the tree but git holds it\n" in out) == (2, True)
    assert err == refused_pair(restore_step())
    assert not (repo / BASELINE_PATH).exists()


def lost_by_hand(build_repo) -> Path:
    repo = build_repo({"src/a.py": long_function(62), BASELINE_PATH: held_ceiling()})
    put(repo / BASELINE_PATH, held_ceiling(clones=False))
    return repo


def lost_in_a_commit(build_repo) -> Path:
    repo = sources(build_repo)
    commit_file(repo, BASELINE_PATH, held_ceiling())
    commit_file(repo, BASELINE_PATH, held_ceiling(clones=False))
    return repo


def held_by_the_index_only(build_repo) -> Path:
    repo = sources(build_repo)
    put(repo / BASELINE_PATH, held_ceiling())
    git(repo, "add", "-f", BASELINE_PATH)
    put(repo / BASELINE_PATH, held_ceiling(clones=False))
    return repo


def held_by_a_merge_alone(build_repo) -> Path:
    repo = sources(build_repo)
    merged_alone(repo, BASELINE_PATH, held_ceiling())
    commit_file(repo, BASELINE_PATH, held_ceiling(clones=False))
    return repo


def held_by_the_root_commit(build_repo) -> Path:
    repo = build_repo({"src/a.py": long_function(62), BASELINE_PATH: held_ceiling()})
    commit_file(repo, BASELINE_PATH, held_ceiling(clones=False))
    return repo


@pytest.mark.integration
@pytest.mark.parametrize(
    "arrange",
    [lost_by_hand, lost_in_a_commit, held_by_the_index_only, held_by_a_merge_alone, held_by_the_root_commit],
    ids=["by hand", "committed", "in the index only", "a table only a merge held", "the root commit, then removed"],
)
def test_a_clones_table_git_holds_is_not_recorded_again(build_repo, capsys, arrange):
    """FIX-12: a `[clones]` table git holds and the tree lacks refuses the fix with the restore step and writes
    nothing."""
    repo = arrange(build_repo)
    git(repo, "config", "log.showRoot", "false")
    before = digest(repo)
    code, out, err = fixed(capsys, repo, *FIX_WORDS)
    assert code == 2
    assert "quality/baseline.toml lost its [clones] table, which git holds" in out
    assert (err, digest(repo)) == (refused_pair(restore_step()), before)


@pytest.mark.integration
@pytest.mark.parametrize("held", [None, held_ceiling(value=80, clones=False)], ids=["no ceiling", "no table"])
def test_a_shallow_clone_cannot_prove_a_first_recording(build_repo, elsewhere, capsys, held):
    """FIX-14: a shallow clone that cannot show the ceiling is new refuses and names `git fetch --unshallow`, after
    which the fix runs."""
    origin = build_repo({"src/a.py": long_function(62), **({} if held is None else {BASELINE_PATH: held})})
    commit_file(origin, "second", "2\n")
    clone = shallow_clone(origin, elsewhere)
    code, out, err = fixed(capsys, clone, *FIX_WORDS)
    assert (code, "  ✗ debt          not fixed      this clone is shallow, so git cannot show the ceiling is new\n" in out) == (2, True)
    assert err.endswith("next: git fetch --unshallow\n")
    assert (clone / BASELINE_PATH).exists() == (held is not None)
    git(clone, "fetch", "-q", "--unshallow")
    assert fixed(capsys, clone, *FIX_WORDS)[0] == 0
    assert load_baseline((clone / BASELINE_PATH).read_text()).size == {Key(Metric.FUNCTION_LINES, "src/a.py", "long_one"): 62}


@pytest.mark.integration
def test_a_shallow_clone_lowers_a_ceiling_that_holds_its_table(build_repo, elsewhere, capsys):
    """FIX-3: a shallow clone whose ceiling holds its `[clones]` table lowers it, with no need for the whole history."""
    origin = build_repo({"src/a.py": long_function(62)})
    commit_file(origin, "second", "2\n")
    commit_file(origin, BASELINE_PATH, held_ceiling(value=80))
    commit_file(origin, "third", "3\n")
    clone = shallow_clone(origin, elsewhere, depth=3)
    assert fixed(capsys, clone, *FIX_WORDS)[0] == 0
    assert load_baseline((clone / BASELINE_PATH).read_text()).size == {Key(Metric.FUNCTION_LINES, "src/a.py", "long_one"): 62}


def an_unlisted_history(build_repo) -> tuple[Path, str]:
    repo = build_repo({"src/a.py": long_function(62)})
    put(repo / BASELINE_PATH, held_ceiling(clones=False))
    return repo, "log"


def a_table_the_index_holds(build_repo) -> tuple[Path, str]:
    repo = build_repo({"src/a.py": long_function(62)})
    put(repo / BASELINE_PATH, held_ceiling())
    git(repo, "add", "-f", BASELINE_PATH)
    put(repo / BASELINE_PATH, held_ceiling(clones=False))
    return repo, "cat-file"


def no_ceiling_anywhere(build_repo) -> tuple[Path, str]:
    return build_repo({"src/a.py": long_function(62)}), "rev-parse --is-shallow-repository"


@pytest.mark.integration
@pytest.mark.parametrize("arrange", [an_unlisted_history, a_table_the_index_holds, no_ceiling_anywhere], ids=["log", "cat-file", "rev-parse"])
def test_a_failing_git_quotes_nothing(build_repo, fake_git, capsys, arrange):
    repo, command = arrange(build_repo)
    fake_git(f'case " $* " in *" {command} "*) echo "SECRET-OF-GIT" >&2; exit 9;; esac')
    command = command.split()[0]
    code, out, err = fixed(capsys, repo, *FIX_WORDS)
    assert code == 2
    assert (f"git {command} exited 9" in out, "SECRET-OF-GIT" in out + err) == (True, False)


@pytest.mark.integration
def test_a_restored_ceiling_lowers_and_keeps_what_grew(build_repo, capsys):
    """FIX-3, FIX-5: a ceiling restored from git is lowered where the tree shrank and keeps the entry that grew."""
    held = '[function_lines."src/a.py"]\nlong_one = 80\n\n[function_lines."src/b.py"]\nlong_one = 64\n\n[clones]\n'
    repo = build_repo({"src/a.py": long_function(62), "src/b.py": long_function(71), BASELINE_PATH: held})
    (repo / BASELINE_PATH).unlink()
    git(repo, "checkout", "--", BASELINE_PATH)
    code, _, _ = fixed(capsys, repo, *FIX_WORDS)
    assert code == 1
    assert load_baseline((repo / BASELINE_PATH).read_text()).size == {
        Key(Metric.FUNCTION_LINES, "src/a.py", "long_one"): 62,
        Key(Metric.FUNCTION_LINES, "src/b.py", "long_one"): 64,
    }


@pytest.mark.integration
def test_a_repository_without_a_commit_takes_a_first_recording(tmp_path, capsys):
    """FIX-11: a repository with no commit has no ceiling in any commit, so the fix records one."""
    repo = tmp_path / "fresh"
    repo.mkdir()
    git(repo, "init", "-q")
    put(repo / "src/a.py", long_function(62))
    git(repo, "add", "src/a.py")
    code, out, _ = fixed(capsys, repo, *FIX_WORDS)
    assert (code, "recorded" in out) == (0, True)
    assert (repo / BASELINE_PATH).is_file()


def a_version_in_history(content: bytes):
    def arrange(build_repo) -> Path:
        repo = build_repo({"src/a.py": long_function(62)})
        put(repo / BASELINE_PATH, content)
        git(repo, "add", "-f", BASELINE_PATH)
        git(repo, "commit", "-q", "-m", "write the ceiling")
        remove_file(repo, BASELINE_PATH)
        return repo

    return arrange


def a_version_in_the_index(build_repo) -> Path:
    repo = build_repo({"src/a.py": long_function(62)})
    put(repo / BASELINE_PATH, "[clones\n")
    git(repo, "add", "-f", BASELINE_PATH)
    return repo


@pytest.mark.integration
@pytest.mark.parametrize(
    "arrange",
    [a_version_in_history(b"[clones\n"), a_version_in_the_index],
    ids=["in history", "in the index"],
)
def test_a_version_no_parser_reads_refuses_and_a_clones_table_by_hand_runs_the_fix(build_repo, capsys, arrange):
    """FIX-13: a version of the ceiling in git that no parser reads and whose bytes name `clones` refuses the fix with
    the restore step and writes nothing; a hand-written `[clones]` table lets it run."""
    repo = arrange(build_repo)
    put(repo / BASELINE_PATH, held_ceiling(clones=False))
    before = digest(repo)
    code, out, err = fixed(capsys, repo, *FIX_WORDS)
    assert (code, "a version of quality/baseline.toml in git cannot be read and names clones" in out, digest(repo)) == (2, True, before)
    assert err.endswith(f"next: {restore_step()}\n")
    put(repo / BASELINE_PATH, held_ceiling())
    assert fixed(capsys, repo, *FIX_WORDS)[0] == 0


@pytest.mark.integration
def test_a_version_no_parser_reads_that_never_names_clones_lets_the_fix_record_the_table(build_repo, capsys):
    """FIX-46: a committed version no parser reads whose bytes never name `clones` holds no table, so the fix records
    `[clones]`."""
    repo = a_version_in_history(b"\xff\xfe")(build_repo)
    put(repo / BASELINE_PATH, held_ceiling(clones=False))
    code, out, _ = fixed(capsys, repo, *FIX_WORDS)
    assert (code, "recorded" in out, load_baseline((repo / BASELINE_PATH).read_text()).clones is not None) == (0, True, True), out


def a_ceiling_with(content: bytes):
    def arrange(build_repo, elsewhere) -> Path:
        repo = build_repo({"src/a.py": long_function(62)})
        put(repo / BASELINE_PATH, content)
        git(repo, "add", "-f", BASELINE_PATH)
        return repo

    return arrange


def a_link_out(build_repo, elsewhere) -> Path:
    put(elsewhere / "outside.toml", held_ceiling(clones=False))
    repo = build_repo({"src/a.py": long_function(62)})
    (repo / "quality").mkdir()
    (repo / BASELINE_PATH).symlink_to(elsewhere / "outside.toml")
    git(repo, "add", BASELINE_PATH)
    return repo


def a_directory(build_repo, elsewhere) -> Path:
    return build_repo({"src/a.py": long_function(62), f"{BASELINE_PATH}/inner": held_ceiling()})


def a_file_that_does_not_parse(build_repo, elsewhere) -> Path:
    return build_repo({"src/a.py": long_function(62), "src/broken.py": "def broken(:\n", BASELINE_PATH: held_ceiling(value=80)})


def a_generated_file_python_cannot_parse(build_repo, elsewhere) -> Path:
    return build_repo({
        "src/a.py": long_function(62), "gen/api.py": "def broken(:\n", CONFIG_PATH: gate_declaring("gen/api.py"),
        BASELINE_PATH: held_ceiling(value=80),
    })


def a_config_refusal(build_repo, elsewhere) -> Path:
    return build_repo({"src/a.py": long_function(62), CONFIG_PATH: "nope = 1\n", BASELINE_PATH: held_ceiling(value=80)})


def quality_is_a_file(build_repo, elsewhere) -> Path:
    return build_repo({"src/a.py": long_function(62), "quality": "not a folder\n"})


def a_path_that_is_no_utf8(build_repo, elsewhere) -> Path:
    repo = build_repo({"src/a.py": "use(1)\n"})
    put(repo / os.fsdecode(b"src/\xff.py"), long_function(70))
    git(repo, "add", "-A", "-f")
    return repo


@pytest.mark.integration
@pytest.mark.parametrize(
    ("arrange", "refusal"),
    [
        pytest.param(a_ceiling_with(b"[ccn\n"), refused_pair(restore_step()), id="no TOML"),
        pytest.param(a_ceiling_with(b"\xff\xfe"), refused_pair(restore_step()), id="not UTF-8"),
        pytest.param(a_ceiling_with(b'[ccn."src/a.py"]\nbranchy = "many"\n'), refused_pair(restore_step()), id="not a count"),
        pytest.param(a_ceiling_with(b"[future]\n"), refused_pair(UNKNOWN_TABLE_HINT), id="an unknown table"),
        pytest.param(a_link_out, refused_pair(fix_rows_step()), id="a link out"),
        pytest.param(a_directory, refused_pair(fix_rows_step()), id="a directory"),
        pytest.param(a_file_that_does_not_parse, refused_pair(fix_rows_step()), id="a file that does not parse"),
        pytest.param(a_generated_file_python_cannot_parse, refused_pair(fix_rows_step(), " · 1 finding, 1 of them in those areas"), id="a generated file python cannot parse"),
        pytest.param(a_config_refusal, refused_pair(fix_rows_step()), id="a config refusal"),
        pytest.param(quality_is_a_file, refused_pair(fix_rows_step()), id="quality is a file"),
        pytest.param(a_path_that_is_no_utf8, refused_pair(fix_rows_step()), id="a path that is no UTF-8"),
    ],
)
def test_every_refused_fix_writes_nothing_and_names_its_next_step(build_repo, elsewhere, capsys, arrange, refusal):
    """CEILING-9, GENERATED-11: a config or baseline that cannot be read, or a file Python cannot parse (a declared
    one included), refuses the fix with exit `2` and its next step, and writes nothing."""
    repo = arrange(build_repo, elsewhere)
    before = (tree_of(repo), tree_of(elsewhere))
    code, out, err = fixed(capsys, repo, *FIX_WORDS)
    assert (code, "  ✗ debt          not " in out, (tree_of(repo), tree_of(elsewhere))) == (2, True, before)
    assert err == refusal


def a_size_config_and_a_near_copy(build_repo, elsewhere) -> Path:
    near_copies = {"tests/test_a.py": clone_function("run", "a", "b"), "tests/test_b.py": clone_function("check", "c", "d")}
    return build_repo({
        "src/a.py": long_function(62), **near_copies, CONFIG_PATH: generated_config(path="gen/api.py", job=None),
        BASELINE_PATH: held_ceiling(value=80),
    })


def a_generated_file_and_a_grown_entry(build_repo, elsewhere) -> Path:
    return build_repo({
        "src/a.py": long_function(71), "gen/api.py": "def broken(:\n", CONFIG_PATH: gate_declaring("gen/api.py"),
        BASELINE_PATH: held_ceiling(value=60),
    })


def a_refused_write_and_an_entry_that_can_fall(build_repo, elsewhere) -> Path:
    repo = build_repo({"src/a.py": long_function(62), BASELINE_PATH: held_ceiling(value=80)})
    (repo / BASELINE_PATH).chmod(0o444)
    return repo


def a_shallow_clone_and_a_grown_entry(build_repo, elsewhere) -> Path:
    return shallow_clone(build_repo({"src/a.py": long_function(71), BASELINE_PATH: held_ceiling(value=60, clones=False)}), elsewhere)


@pytest.mark.integration
@pytest.mark.parametrize(
    ("arrange", "rows"),
    [
        pytest.param(
            a_size_config_and_a_near_copy,
            ["  ! tests/test_b.py:1  near copy  function check and tests/test_a.py run\n"],
            id="a size config, a near copy",
        ),
        pytest.param(
            a_generated_file_and_a_grown_entry,
            ["  ✗ debt          not checked    gen/api.py is not valid Python (invalid syntax (api.py, line 1))\n",
             "    ! src/a.py:1  grew  function long_one has 71 lines · ceiling 60\n"],
            id="a generated file, a grown entry",
        ),
        pytest.param(
            a_refused_write_and_an_entry_that_can_fall,
            ["  ✗ debt          not fixed      cannot write quality/baseline.toml: [Errno 13] Permission denied\n",
             "    ! src/a.py:1  can fall  function long_one has 62 lines · ceiling 80\n"],
            marks=pytest.mark.skipif(os.geteuid() == 0, reason="root writes a mode-0444 file"),
            id="a refused write, can fall",
        ),
        pytest.param(
            a_shallow_clone_and_a_grown_entry,
            ["  ✗ debt          not fixed      this clone is shallow, so git cannot show the ceiling is new\n",
             "    ! src/a.py:1  grew  function long_one has 71 lines · ceiling 60\n"],
            id="a shallow clone, a grown entry",
        ),
    ],
)
def test_a_refused_fix_keeps_what_each_rule_judged(build_repo, elsewhere, capsys, arrange, rows):
    """FIX-28, FIX-32, CLONE-6, SIZE-10: a refused fix keeps what each rule judged: a near copy, a file Python cannot
    parse beside a grown entry, an entry that can fall beside a read-only ceiling, a grown entry beside a shallow
    clone."""
    repo = arrange(build_repo, elsewhere)
    before = tree_of(repo)
    code, out, _ = fixed(capsys, repo, *FIX_WORDS)
    assert (code, [row in out for row in rows], tree_of(repo)) == (2, [True] * len(rows), before)


@pytest.mark.integration
@pytest.mark.parametrize("refusal", [refusal for refusal in check_refusals() if "debt" in refusal.areas], ids=lambda refusal: refusal.id)
def test_a_config_refusal_keeps_its_fact_and_its_example_apart(build_repo, capsys, refusal):
    repo = build_repo({"src/a.py": long_function(62), BASELINE_PATH: held_ceiling(value=80)})
    if refusal.directory:
        (repo / CONFIG_PATH).mkdir(parents=True)
    else:
        put(repo / CONFIG_PATH, refusal.text)
    code, out, err = fixed(capsys, repo, *FIX_WORDS)
    assert (code, f"{refusal_row('debt')}{refusal.fact}\n" in out) == (2, True)
    if refusal.example is None:
        assert f"next: {report.CONFIG_EXAMPLE_LABEL}:" not in err
    else:
        indented = {f"    {line}" for line in refusal.example}
        assert (err.count(copy_block(refusal.example)), indented & set(out.splitlines())) == (1, set())


def a_compose_file_that_does_not_parse(build_repo, elsewhere) -> Path:
    repo = build_repo({"src/a.py": long_function(62), BASELINE_PATH: held_ceiling(value=80)})
    put(repo / "compose.yaml", "services: [\n")
    git(repo, "add", "compose.yaml")
    return repo


def an_import_contract_config_linked_out(build_repo, elsewhere) -> Path:
    put(elsewhere / "outside.ini", contracts_ini({"guarded": FORBIDDEN}))
    repo = build_repo({**SHOP, "src/a.py": long_function(62), BASELINE_PATH: held_ceiling(value=80)})
    (repo / ".importlinter").symlink_to(elsewhere / "outside.ini")
    git(repo, "add", "-f", ".importlinter")
    return repo


@pytest.mark.integration
@pytest.mark.parametrize(
    ("areas", "arrange"),
    [(("files", "debt"), a_compose_file_that_does_not_parse), (("debt", "imports"), an_import_contract_config_linked_out)],
    ids=["files", "imports"],
)
def test_another_areas_refusal_leaves_the_fix_standing(build_repo, elsewhere, capsys, areas, arrange):
    """FIX-33: another area's refusal leaves the fix standing: the ceiling is written, its row stays, the exit is 2."""
    repo = arrange(build_repo, elsewhere)
    code, out, _ = fixed(capsys, repo, "check", *areas, "--fix")
    assert code == 2
    assert "  ✓ debt          lowered        1 entry · quality/baseline.toml\n" in out
    assert load_baseline((repo / BASELINE_PATH).read_text()).size == {Key(Metric.FUNCTION_LINES, "src/a.py", "long_one"): 62}


@pytest.mark.integration
@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize("verbosity", [(), ("-v",)], ids=["quiet", "-v"])
def test_an_interrupted_fix_leaves_the_old_file_or_the_new_one(build_repo, monkeypatch, capsys, when, verbosity):
    """FIX-24, FIX-25: an interrupt before the replacement leaves the old ceiling, one after it leaves the new one."""
    repo = build_repo({"src/a.py": long_function(62), BASELINE_PATH: held_ceiling(value=80)})
    before = (repo / BASELINE_PATH).read_bytes()
    real_replace = os.replace

    def interrupted(*arguments, **keywords):
        if when == "before":
            raise KeyboardInterrupt
        real_replace(*arguments, **keywords)
        raise KeyboardInterrupt

    monkeypatch.setattr(os, "replace", interrupted)
    with pytest.raises(KeyboardInterrupt):
        door_in(repo, "check", "debt", "secrets", "--fix", *verbosity)
    assert ((repo / BASELINE_PATH).read_bytes() == before) == (when == "before")
    assert "debt" not in capsys.readouterr().out


@pytest.mark.integration
@pytest.mark.parametrize("verbosity", [(), ("-v",)], ids=["quiet", "-v"])
def test_under_v_a_fix_keeps_its_write_and_exit(build_repo, capsys, verbosity):
    """VERBOSE-10: under -v a fix keeps its write, its row and its exit."""
    repo = build_repo({"src/a.py": long_function(62), BASELINE_PATH: held_ceiling(value=80)})
    code, out, _ = fixed(capsys, repo, *FIX_WORDS, *verbosity)
    assert (code, "  ✓ debt          lowered        1 entry · quality/baseline.toml\n" in out) == (0, True)
    assert (repo / BASELINE_PATH).read_text().endswith('[function_lines."src/a.py"]\n"long_one" = 62\n\n[clones]\n')


@pytest.mark.integration
@pytest.mark.parametrize(
    ("sources", "base", "head", "exit_code"),
    [
        pytest.param({"src/a.py": long_function(62)}, held_ceiling(value=80), '"long_one" = 62\n\n[clones]\n', 0, id="lowered"),
        pytest.param(
            {"src/a.py": long_function(62), "src/orders.py": branchy_function(20)},
            held_ceiling(value=80) + '\n[ccn."src/orders.py"]\nbranchy = 19\n',
            '[ccn."src/orders.py"]\n"branchy" = 19\n\n[function_lines."src/a.py"]\n"long_one" = 62\n\n[clones]\n',
            1,
            id="grew beside a fall",
        ),
        pytest.param({"src/a.py": long_function(62)}, None, '[function_lines."src/a.py"]\n"long_one" = 62\n\n[clones]\n', 0, id="first recording"),
        pytest.param(
            {"src/a.py": "use(1)\n", "tests/test_a.py": clone_function("run", "a", "b"), "tests/test_b.py": clone_function("check", "c", "d")},
            "",
            '[clones."tests/test_a.py"]\nrun = [["tests/test_b.py", "check"]]\n\n[test_twins]\n',
            0,
            id="clones recorded",
        ),
        pytest.param(
            {"src/a.py": "use(1)\n"},
            '[clones."tests/test_a.py"]\nrun = [["tests/test_b.py", "check"]]\n',
            "[clones]\n",
            0,
            id="a pair dropped",
        ),
        pytest.param(
            {"src/a.py": long_function(62)},
            held_ceiling(62, clones=False) + '\n[function_lines."src/gone.py"]\nlong_one = 90\n\n[clones]\n',
            '[function_lines."src/a.py"]\n"long_one" = 62\n\n[clones]\n',
            0,
            id="a gone entry dropped",
        ),
    ],
)
def test_a_fix_passes_the_verdict(pull_request, capsys, sources, base, head, exit_code):
    """FIX-3, FIX-5, FIX-7, FIX-8, FIX-9, FIX-11, FIX-15: each ceiling the fix writes (lowered, grown beside a
    fall, first recording, clones recorded, pair dropped, gone entry dropped) passes the verdict of a pull request."""
    repo, commit_base = pull_request
    for name, text in sources.items():
        put(repo / name, text)
    commit_base(base)
    assert fixed(capsys, repo, *FIX_WORDS)[0] == exit_code
    written = (repo / BASELINE_PATH).read_text()
    assert (written.endswith(head), "src/gone.py" in written) == (True, False)
    code, out, err = verdict_streams(repo, capsys)
    assert (code, "✓ green" in out, err) == (0, True, ""), out
