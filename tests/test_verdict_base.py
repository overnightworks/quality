"""The base the verdict compares a pull request against: the first parent of the merge GitHub built of the pull
request's head, never the base the event names."""

import pytest

from quality.baseline_file import BASELINE_PATH
from quality.config_entries import CONFIG_PATH
from tests.support.git_repositories import git, head_commit, stage
from tests.support.verdict import declaration, gate_config, join_pull_request, verdict_streams, without_standing_rows

pytestmark = pytest.mark.integration

B_REMOVED = 'mandatory job "B" removed'
SIZE_82 = '[function_lines."src/quality/cli.py"]\n"main" = 82\n'
SIZE_90 = SIZE_82.replace("82", "90")
SIZE_RAISE = "    ! size baseline raises function_lines src/quality/cli.py main 82 -> 90"
NO_LOOSENINGS = "  ✓ loosenings    none"
STEP = "next: quality verdict runs in gate.yml's verdict job, which checks out the pull request's merge\n"


def commit_files(repo, files: dict[str, str], message: str) -> str:
    stage(repo, files)
    git(repo, "commit", "-q", "-m", message)
    return head_commit(repo)


@pytest.fixture
def moved_base(monkeypatch, run_env):
    """History in which the base moved after the pull request branched: B0 holds two mandatory jobs, the landing B1 on
    the base branch removes one and declares it, the head H branches from B0. `checkout(head_files)` commits H and
    returns the repository with `(B1, H)`, HEAD still H."""
    repo, _ = run_env
    commit_files(repo, {CONFIG_PATH: gate_config("checks", "B"), BASELINE_PATH: SIZE_82}, "B0")
    git(repo, "branch", "head")
    landed = commit_files(repo, {CONFIG_PATH: gate_config("checks", declared=(declaration(B_REMOVED),))}, "B1")
    git(repo, "checkout", "-q", "head")

    def checkout(head_files: dict[str, str]) -> tuple[str, str]:
        return landed, commit_files(repo, head_files, "H")

    return repo, checkout


def merge_the_head_onto(monkeypatch, repo, base: str) -> str:
    head = join_pull_request(monkeypatch, repo, base)
    git(repo, "reset", "-q", "--hard")
    return head


def test_a_base_that_moved_after_the_pull_request_was_updated_gives_it_no_loosening_of_its_own(monkeypatch, capsys, moved_base):
    """VERDICT-85, VERDICT-87, VERDICT-25: the base is the merge's first parent, so the landing it holds is not the pull request's."""
    repo, checkout = moved_base
    landed, head = checkout({"docs/notes.md": "an unrelated change\n"})
    merge_the_head_onto(monkeypatch, repo, landed)
    code, out, err = verdict_streams(repo, capsys)
    assert (code, f"  · base          compared       main {landed[:7]} · head {head[:7]}" in out, NO_LOOSENINGS in out, err) == (0, True, True, "")


def test_a_loosening_the_pull_request_adds_is_red_on_a_base_that_moved_and_names_only_that_one(monkeypatch, capsys, moved_base):
    """VERDICT-85, VERDICT-87: only the head's raise is listed; the base's declared removal is not the pull request's."""
    repo, checkout = moved_base
    landed, _ = checkout({BASELINE_PATH: SIZE_90})
    merge_the_head_onto(monkeypatch, repo, landed)
    code, out, _ = verdict_streams(repo, capsys)
    assert (code, [line for line in out.splitlines() if line.startswith("    ! ")]) == (1, [SIZE_RAISE])


def own_merge_of_the_base(repo, landed, head):
    """HEAD is the pull request's branch with the base merged into it: the parents are `[head, base]`."""
    git(repo, "merge", "-q", "--no-ff", "-m", "merge the base", landed)
    return f"{head[:7]}, {landed[:7]}"


def head_itself(repo, landed, head):
    """HEAD is the head commit: one parent, which is not the base."""
    return git(repo, "rev-parse", "--short=7", "HEAD^").stdout.strip()


def a_root_commit(repo, landed, head):
    """HEAD is a commit without parents."""
    git(repo, "checkout", "-q", "--orphan", "root")
    git(repo, "commit", "-q", "--allow-empty", "-m", "root")
    return "none"


def a_merge_of_three_parents(repo, landed, head):
    """HEAD merges the base, the head and the head's own parent: its second parent is the head all the same."""
    first = git(repo, "rev-parse", "--short=7", f"{head}^").stdout.strip()
    tree = git(repo, "rev-parse", "HEAD^{tree}").stdout.strip()
    octopus = git(repo, "commit-tree", tree, "-p", landed, "-p", head, "-p", first, "-m", "three parents").stdout.strip()
    git(repo, "reset", "-q", "--hard", octopus)
    return f"{landed[:7]}, {head[:7]}, {first}"


@pytest.mark.parametrize(
    "arrange",
    [head_itself, own_merge_of_the_base, a_root_commit, a_merge_of_three_parents],
    ids=["head checked out", "a lane's own merge", "a root commit", "a merge of three parents"],
)
def test_a_checkout_that_is_not_the_merge_of_the_pull_requests_head_cannot_be_judged(monkeypatch, capsys, moved_base, run_env, arrange):
    """VERDICT-86, VERDICT-88, VERDICT-89: exit 2 with the head and the parents the checkout has, before any side is read, in the step summary too."""
    repo, checkout = moved_base
    _, summary = run_env
    landed, head = checkout({"docs/notes.md": "an unrelated change\n"})
    parents = arrange(repo, landed, head)
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    monkeypatch.setenv("GATE_HEAD_SHA", head)
    pair = f"error: the checked-out commit is not the merge of the pull request's head {head[:7]} · its parents: {parents}\n{STEP}"
    code, out, err = verdict_streams(repo, capsys)
    assert (code, out, err, without_standing_rows(summary.read_text())) == (2, "", pair, f"```\n{pair}```\n")
