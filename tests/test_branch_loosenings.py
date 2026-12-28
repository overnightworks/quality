"""`quality loosenings` lists what the pull request of the checked-out commit would loosen, before one exists."""

import re
from collections.abc import Mapping
from functools import partial
from pathlib import Path

import pytest

from quality import checkout, pin
from quality.baseline_file import BASELINE_PATH
from quality.config_entries import CONFIG_PATH
from tests.support.allowances import RULING, TABLES
from tests.support.architecture import FORBIDDEN, SHOP, contracts_toml, one
from tests.support.door import fixed
from tests.support.git_repositories import git, head_commit, put, shallow_clone
from tests.support.merge import B_REMOVED, Reexecuted, ReexecutionPort, gate_workflow, running_at
from tests.support.verdict import declaration, gate_config, verdict_streams
from tests.support.verdict_renames import MOVABLE_FILE, commit_all, entry

pytestmark = pytest.mark.integration

LAYERS_LINE = 'import contract "Layers" changes layers'
WHEN = "overnightworks/songmaker#1345 of 2026-10-20"
COMMIT_STEP = "next: commit or undo the change, then run quality loosenings again\n"
CONFIG_AT_BASE = "fix it on main first, then merge main into this branch"
CONFIG_AT_HEAD = "fix and commit it, then run quality loosenings again"


def layered(*layers: str) -> str:
    return contracts_toml({"Layers": {"type": "layers", "layers": list(layers)}})


LAYERED = layered("shop.web", "shop.api", "shop.db")
LOWERED = layered("shop.web", "shop.db", "shop.api")
BASE = {**SHOP, "pyproject.toml": LAYERED}


def committed_base(pull_request, files: Mapping[str, str | None]) -> str:
    """Commits `files` as the commit the branch starts from and makes it `origin/main`; None removes a file."""
    repo, commit_base = pull_request
    for name, content in files.items():
        put(repo / name, content)
    sha = commit_base(files.get(BASELINE_PATH))
    git(repo, "update-ref", "refs/remotes/origin/main", sha)
    return sha


def committed_head(repo: Path, files: Mapping[str, str | None], moves: tuple[tuple[str, str], ...] = ()) -> str:
    for old, new in moves:
        (repo / new).parent.mkdir(parents=True, exist_ok=True)
        git(repo, "mv", old, new)
    for name, content in files.items():
        put(repo / name, content)
    commit_all(repo, "head")
    return head_commit(repo)


def moved_main(repo: Path, files: Mapping[str, str | None]) -> str:
    """Commits `files` as `origin/main`'s next commit and leaves the checkout where it was."""
    start = head_commit(repo)
    tip = committed_head(repo, files)
    git(repo, "update-ref", "refs/remotes/origin/main", tip)
    git(repo, "reset", "-q", "--hard", start)
    return tip


def loosenings(capsys, folder: Path, **ports) -> tuple[int, str, str]:
    return fixed(capsys, folder, "loosenings", **ports)


def base_row(base: str, head: str) -> str:
    return f"  · base          compared       merge base with origin/main {base[:7]} · head {head[:7]}\n"


@pytest.mark.parametrize("folder", [".", "src/shop"], ids=["from the top", "from a subfolder"])
def test_a_module_moved_to_a_lower_layer_is_an_undeclared_loosening_before_a_pull_request_exists(capsys, pull_request, folder):
    """LOOSENINGS-1, LOOSENINGS-5: the verdict's line, exit 1, the same from any folder of the checkout."""
    repo, _ = pull_request
    base = committed_base(pull_request, BASE)
    head = committed_head(repo, {"pyproject.toml": LOWERED})
    assert loosenings(capsys, repo / folder) == (
        1,
        base_row(base, head) + f"  ! loosenings    1 undeclared\n    ! {LAYERS_LINE}\n! 1 undeclared loosening · <1s\n",
        "",
    )


DEAD = {**FORBIDDEN, "source_modules": ["shop.db", "shop.dead"]}
STRUCK = {**FORBIDDEN, "source_modules": ["shop.db"]}
WITH_DEAD = {**SHOP, "src/shop/dead.py": MOVABLE_FILE, "pyproject.toml": contracts_toml(one(DEAD))}
RENAMED = (("src/shop/dead.py", "src/shop/new.py"),)
ENTRIES = {**SHOP, "src/shop/old.py": MOVABLE_FILE, BASELINE_PATH: entry("src/shop/old.py", 70)}
ROOT, LAYOUT = TABLES["root"], TABLES["layout"]
TWO_JOBS = gate_config("checks", "B")

SAME_COMMITS = {
    "a changed contract": (BASE, {"pyproject.toml": LOWERED}, ()),
    "a raised baseline entry": (
        {**SHOP, BASELINE_PATH: entry("src/shop/db.py", 70)}, {BASELINE_PATH: entry("src/shop/db.py", 71)}, (),
    ),
    "a renamed file with its entry": (ENTRIES, {BASELINE_PATH: entry("src/shop/new.py", 71)}, (("src/shop/old.py", "src/shop/new.py"),)),
    "a deleted module struck from a list": (WITH_DEAD, {"src/shop/dead.py": None, "pyproject.toml": contracts_toml(one(STRUCK))}, ()),
    "a renamed module struck": (WITH_DEAD, {"pyproject.toml": contracts_toml(one(STRUCK))}, RENAMED),
    "an added allowance": (
        SHOP, {CONFIG_PATH: gate_config("checks") + LAYOUT.entry(LAYOUT.first, reason="stands apart", ruling=RULING)}, (),
    ),
    "an added root entry without a ruling": (
        SHOP, {CONFIG_PATH: gate_config("checks") + ROOT.entry(ROOT.first, reason="stands apart", ruling=None)}, (),
    ),
    "a declared job removal": ({CONFIG_PATH: TWO_JOBS}, {CONFIG_PATH: gate_config("checks", declared=(declaration(B_REMOVED),))}, ()),
    "a misquoted declaration": (
        {CONFIG_PATH: TWO_JOBS}, {CONFIG_PATH: gate_config("checks", declared=(declaration("mandatory job B removed"),))}, (),
    ),
}


def judged_rows(out: str) -> list[str]:
    """The `loosenings` and `declarations` rows of `out` with every line below them, the subject column's width aside."""
    rows: list[str] = []
    inside = False
    for line in out.splitlines():
        if not line.startswith("    "):
            words = line.split()
            inside = line.startswith("  ") and words[1] in ("loosenings", "declarations")
        if inside:
            rows.append(re.sub(r"(?<=\S) {2,}", " ", line))
    return rows


@pytest.mark.parametrize(("base_files", "head_files", "moves"), SAME_COMMITS.values(), ids=SAME_COMMITS.keys())
def test_the_rows_are_the_verdicts_for_the_same_two_commits(capsys, pull_request, base_files, head_files, moves):
    """LOOSENINGS-1: the `loosenings` and `declarations` rows are those `quality verdict` prints for the pull request's merge."""
    repo, commit_base = pull_request
    committed_base(pull_request, base_files)
    committed_head(repo, head_files, moves)
    _, before, err = loosenings(capsys, repo)
    commit_base.merge()
    _, verdict, verdict_err = verdict_streams(repo, capsys)
    assert judged_rows(before) == judged_rows(verdict), err + verdict_err
    assert judged_rows(verdict), verdict + verdict_err


def test_what_main_tightened_since_the_branch_left_is_no_loosening_of_the_branch(capsys, pull_request):
    """LOOSENINGS-2, LOOSENINGS-10: `HEAD` is held against its merge base, never against the tip of `origin/main`."""
    repo, _ = pull_request
    base = committed_base(pull_request, {**SHOP, BASELINE_PATH: entry("src/shop/db.py", 70)})
    moved_main(repo, {BASELINE_PATH: entry("src/shop/db.py", 60)})
    head = committed_head(repo, {"README.md": "a note\n"})
    assert loosenings(capsys, repo) == (0, base_row(base, head) + "  ✓ loosenings    none\n✓ no loosening · <1s\n", "")


def test_a_removal_main_made_too_shows_here_and_not_in_the_verdict(capsys, pull_request):
    """LOOSENINGS-10: the verdict compares with main as it then stands."""
    repo, commit_base = pull_request
    committed_base(pull_request, {CONFIG_PATH: TWO_JOBS})
    tip = moved_main(repo, {CONFIG_PATH: gate_config("checks")})
    committed_head(repo, {CONFIG_PATH: gate_config("checks"), "README.md": "a note\n"})
    code, out, _ = loosenings(capsys, repo)
    assert (code, B_REMOVED in out) == (1, True), out
    commit_base.merge(tip)
    code, verdict, _ = verdict_streams(repo, capsys)
    assert (code, B_REMOVED in verdict) == (0, False), verdict


def edited(repo: Path) -> None:
    put(repo / "src/shop/db.py", "use(2)\n")


def staged_edit(repo: Path) -> None:
    edited(repo)
    git(repo, "add", "src/shop/db.py")


def deleted(repo: Path) -> None:
    (repo / "src/shop/db.py").unlink()


@pytest.mark.parametrize("change", [edited, staged_edit, deleted], ids=["a tracked edit", "a staged edit", "a deleted file"])
def test_a_tracked_file_that_differs_from_the_commit_is_refused(capsys, pull_request, change):
    """LOOSENINGS-3: a pull request holds commits."""
    repo, _ = pull_request
    committed_base(pull_request, BASE)
    change(repo)
    assert loosenings(capsys, repo) == (2, "", "error: src/shop/db.py differs from the checked-out commit\n" + COMMIT_STEP)


def a_contract_file_never_added(pull_request) -> str:
    repo, _ = pull_request
    committed_base(pull_request, BASE)
    committed_head(repo, {"pyproject.toml": None})
    put(repo / ".importlinter", "[importlinter]\nroot_packages = shop\n")
    return ".importlinter"


def a_config_left_ignored_on_disk(pull_request) -> str:
    repo, _ = pull_request
    committed_base(pull_request, BASE)
    git(repo, "rm", "-q", "--cached", CONFIG_PATH)
    put(repo / ".git/info/exclude", f"{CONFIG_PATH}\n")
    commit_all(repo, "head")
    return CONFIG_PATH


@pytest.mark.parametrize("arrange", [a_contract_file_never_added, a_config_left_ignored_on_disk],
                         ids=["a new .importlinter never added", "an ignored config left on disk"])
def test_a_gate_file_on_disk_the_commit_lacks_is_refused(capsys, pull_request, arrange):
    """LOOSENINGS-3: CI's checkout holds no such file, so it is never a clean answer."""
    name = arrange(pull_request)
    assert loosenings(capsys, pull_request[0]) == (2, "", f"error: {name} is not in the checked-out commit\n" + COMMIT_STEP)


def test_untracked_and_ignored_files_that_are_no_gate_file_change_nothing(capsys, pull_request):
    """LOOSENINGS-3: only the gate's and import-linter's files at the root are asked for."""
    repo, _ = pull_request
    base = committed_base(pull_request, BASE)
    put(repo / ".git/info/exclude", "ignored/\n")
    for name in (".venv/lib/pyproject.toml", ".cache/notes", "ignored/pyproject.toml", "loose.txt"):
        put(repo / name, "[project]\n")
    assert loosenings(capsys, repo) == (0, base_row(base, base) + "  ✓ loosenings    none\n✓ no loosening · <1s\n", "")


@pytest.mark.parametrize("files", [{}, {"README.md": "a note\n"}], ids=["HEAD is main's commit", "a commit that changes nothing gated"])
def test_a_branch_that_loosens_nothing_exits_0(capsys, pull_request, files):
    """LOOSENINGS-5."""
    repo, _ = pull_request
    base = committed_base(pull_request, BASE)
    head = committed_head(repo, files) if files else base
    assert loosenings(capsys, repo) == (0, base_row(base, head) + "  ✓ loosenings    none\n✓ no loosening · <1s\n", "")


def test_a_repository_that_calls_no_gate_is_no_answer(capsys, pull_request):
    """LOOSENINGS-7: a missing gate is never nothing to compare."""
    repo, _ = pull_request
    committed_base(pull_request, BASE)
    assert loosenings(capsys, repo, judging=pin.judge_here) == (
        2, "",
        "error: no workflow here calls quality's gate.yml, so no release is pinned\nnext: add the gate as quality's docs/gate.md describes\n",
    )


def test_a_repository_without_the_config_is_no_answer(capsys, pull_request):
    """LOOSENINGS-8: a missing config is never nothing to compare."""
    repo, _ = pull_request
    committed_base(pull_request, {**BASE, CONFIG_PATH: None})
    code, out, err = loosenings(capsys, repo)
    assert (code, out, err.startswith(f"error: {CONFIG_PATH} is missing\n"), err.endswith(f"    {CONFIG_AT_HEAD}\n")) == (2, "", True, True), err


def without_origin_main(pull_request, elsewhere: Path) -> Path:
    repo, commit_base = pull_request
    commit_base(None)
    return repo


def shallow_without_the_base(pull_request, elsewhere: Path) -> Path:
    repo, _ = pull_request
    committed_base(pull_request, {})
    moved_main(repo, {"main.txt": "main\n"})
    committed_head(repo, {"branch.txt": "branch\n"})
    git(repo, "branch", "-f", "main", "refs/remotes/origin/main")
    clone = shallow_clone(repo, elsewhere)
    git(clone, "fetch", "-q", "--depth=1", "origin", "main:refs/remotes/origin/main")
    return clone


@pytest.mark.parametrize(
    ("arrange", "step"),
    [(without_origin_main, checkout.FETCH_DEFAULT_BRANCH_STEP), (shallow_without_the_base, checkout.UNSHALLOW_STEP)],
    ids=["no origin/main", "a shallow clone whose history misses the base"],
)
def test_a_missing_merge_base_is_no_answer_with_checkouts_step(capsys, pull_request, elsewhere, arrange, step):
    """LOOSENINGS-4: a missing base is never no base."""
    folder = arrange(pull_request, elsewhere)
    assert loosenings(capsys, folder) == (
        2, "", f"error: the loosenings cannot be compared, HEAD has no merge base with origin/main\nnext: {step}\n",
    )


def jobs_config(undeclared: int = 0, declared: int = 0, unmatched: int = 0) -> tuple[str, str]:
    """A base config and a head config that removes `undeclared` plus `declared` jobs, declaring the latter, and holds
    `unmatched` declarations that bind none."""
    removed = [f"J{number}" for number in range(undeclared + declared)]
    entries = [declaration(f'mandatory job "{name}" removed') for name in removed[:declared]]
    entries += [declaration(f"nothing {number}") for number in range(unmatched)]
    return gate_config("checks", *removed), gate_config("checks", declared=tuple(entries))


@pytest.mark.parametrize(
    ("counts", "closing"),
    [
        ({"undeclared": 1, "unmatched": 1, "declared": 1}, "1 undeclared loosening · 1 declaration unmatched · 1 declared loosening"),
        ({"undeclared": 2, "unmatched": 2, "declared": 2}, "2 undeclared loosenings · 2 declarations unmatched · 2 declared loosenings"),
        ({"undeclared": 1, "declared": 1}, "1 undeclared loosening · 1 declared loosening"),
        ({"declared": 1, "unmatched": 1}, "1 declaration unmatched · 1 declared loosening"),
        ({"unmatched": 1}, "1 declaration unmatched"),
    ],
    ids=["one of each kind", "two of each kind", "undeclared beside declared", "unmatched beside declared", "unmatched alone"],
)
def test_the_closing_line_counts_what_stands_against_the_answer(capsys, pull_request, counts, closing):
    """LOOSENINGS-5: a zero is left out, and an undeclared loosening or an unmatched declaration is exit 1."""
    repo, _ = pull_request
    base, head = jobs_config(**counts)
    committed_base(pull_request, {CONFIG_PATH: base})
    committed_head(repo, {CONFIG_PATH: head})
    code, out, _ = loosenings(capsys, repo)
    assert (code, out.splitlines()[-1]) == (1, f"! {closing} · <1s"), out


@pytest.mark.parametrize("count", [1, 2], ids=["one", "two"])
def test_only_declared_loosenings_exit_0_and_name_the_door(capsys, pull_request, count):
    """LOOSENINGS-6: each keeps its `!` line with ruling and reason, and no `✓` says the verdict is green."""
    repo, _ = pull_request
    base_config, head_config = jobs_config(declared=count)
    base = committed_base(pull_request, {CONFIG_PATH: base_config})
    head = committed_head(repo, {CONFIG_PATH: head_config})
    lines = "".join(f'    ! mandatory job "J{number}" removed · {WHEN}\n        reason: ruled\n' for number in range(count))
    closing = "✓ every loosening declared · only the door merges it · <1s\n"
    assert loosenings(capsys, repo) == (0, base_row(base, head) + f"  ! loosenings    {count} declared\n{lines}{closing}", "")


BROKEN = "[gate]\nmandatory_jobs = 3\n"


@pytest.mark.parametrize(
    ("base_config", "head_config", "step"),
    [
        (gate_config("checks"), BROKEN, CONFIG_AT_HEAD),
        (BROKEN, gate_config("checks"), CONFIG_AT_BASE),
        (BROKEN, BROKEN + "\n", CONFIG_AT_BASE),
    ],
    ids=["the head's", "the merge base's", "both, the merge base's read first"],
)
def test_a_config_it_cannot_read_is_no_answer_with_the_example_and_the_sides_step(capsys, pull_request, base_config, head_config, step):
    """LOOSENINGS-8, LOOSENINGS-9."""
    repo, _ = pull_request
    committed_base(pull_request, {CONFIG_PATH: base_config})
    committed_head(repo, {CONFIG_PATH: head_config, "README.md": "a note\n"})
    code, out, err = loosenings(capsys, repo)
    assert (code, out) == (2, ""), err
    assert ('mandatory_jobs = ["checks"]' in err, err.endswith(f"    {step}\n")) == (True, True), err


def test_the_release_the_gate_pins_is_asked_for_before_anything_is_judged(capsys, pull_request):
    """LOOSENINGS-7: another release at the pin answers in place of the running one, a dirty tree included."""
    repo, _ = pull_request
    committed_base(pull_request, {**BASE, ".github/workflows/ci.yml": gate_workflow("v0.34.0")})
    edited(repo)
    port = ReexecutionPort()
    judging = partial(pin.judging_release, running=running_at("0.34.1", "4d" * 20))
    with pytest.raises(Reexecuted):
        loosenings(capsys, repo, judging=judging, reexecute=port)
    (release, command, words), = port.asked
    assert (release.release.tag, command, words) == ("v0.34.0", "quality loosenings", ["loosenings"])
    assert capsys.readouterr().out == ""


def test_it_fetches_nothing_and_asks_no_server(capsys, pull_request, fake_git, elsewhere):
    """LOOSENINGS-11."""
    repo, _ = pull_request
    committed_base(pull_request, BASE)
    committed_head(repo, {"pyproject.toml": LOWERED})
    asked = elsewhere / "asked"
    fake_git(f'for word in "$@"; do case "$word" in fetch|ls-remote) echo "$word" >> {asked}; exit 97;; esac; done')
    code, out, err = loosenings(capsys, repo)
    assert (code, LAYERS_LINE in out, err, asked.exists()) == (1, True, "", False)


def unborn(repo: Path) -> None:
    git(repo, "symbolic-ref", "HEAD", "refs/heads/unborn")


def corrupt(repo: Path) -> None:
    sha = head_commit(repo)
    commit_object = repo / ".git/objects" / sha[:2] / sha[2:]
    commit_object.chmod(0o644)
    commit_object.write_bytes(b"garbage")


@pytest.mark.parametrize(
    ("damage", "refusal"),
    [
        (unborn, f"error: the loosenings cannot be compared, HEAD has no merge base with origin/main\nnext: {checkout.FETCH_DEFAULT_BRANCH_STEP}\n"),
        (corrupt, "error: cannot resolve HEAD of .:"),
    ],
    ids=["a HEAD without a commit", "a commit git cannot read"],
)
def test_a_head_git_cannot_name_is_no_answer(capsys, pull_request, damage, refusal):
    """LOOSENINGS-2, LOOSENINGS-4: the row names both commits, so a head git cannot name is never guessed."""
    repo, _ = pull_request
    committed_base(pull_request, BASE)
    damage(repo)
    code, out, err = loosenings(capsys, repo)
    assert (code, out, err.startswith(refusal)) == (2, "", True), err
