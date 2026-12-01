"""The verdict's door: the variables gate.yml's verdict step sets, every refusal as the `error:`/`next:` pair, and the
step summary as one code block of the lines the run printed."""

import json
import sys

import pytest

from quality import cli
from quality.baseline_file import BASELINE_PATH
from quality.config_entries import CONFIG_PATH
from tests.support.git_repositories import head_commit
from tests.support.verdict import CHECKS_GREEN, DEFAULT_BRANCH, join_pull_request, without_standing_rows

pytestmark = pytest.mark.integration

SET_BY_THE_GATE = "next: quality verdict runs as gate.yml's verdict step, which sets it"
OFF_THE_DEFAULT_BRANCH = (
    "error: a run without a pull request is judged only on the default branch\n"
    "next: run it on the default branch, or let the pull request's own run judge it\n"
)
QUEUE_REF = "gh-readonly-queue/trunk/pr-7-0a1b2c"
PUSH_GREEN = (
    "  · base          none           no pull request: no loosening judged\n"
    "  ✓ jobs          success        1 mandatory job · 1 gate job\n"
    "✓ green · 1 mandatory job · <1s\n"
)


@pytest.fixture
def door(capsys, run_env):
    """`quality verdict <words>` over a fetcher that answers every read with `page`: its exit, both streams and the
    step summary as written (None where it was not)."""
    _, summary = run_env

    def run(*words: str, page: str = CHECKS_GREEN) -> tuple[int, str, str, str | None]:
        code = cli.main(["verdict", *words], fetcher_for=lambda token: lambda url: (page, None), sleep=lambda seconds: None, clock=lambda: 0.0)
        printed = capsys.readouterr()
        return code, without_standing_rows(printed.out), printed.err, without_standing_rows(summary.read_text()) if summary.is_file() else None

    return run


def refused(pair: str) -> tuple[int, str, str, str]:
    """A refusal before any judged line: nothing on stdout, the pair on stderr and, in a code block, in the summary."""
    return 2, "", pair, f"```\n{pair}```\n"


@pytest.fixture
def git_calls(fake_git, elsewhere):
    """The file that records each git command the verdict runs."""
    calls = elsewhere / "git-calls"
    fake_git(f'echo "$@" >> "{calls}"')
    return calls


@pytest.mark.parametrize(
    ("name", "value"),
    [
        *(pytest.param(name, None, id=name) for name in (
            "GATE_NEEDS", "GITHUB_RUN_ATTEMPT", "GITHUB_REPOSITORY", "GITHUB_RUN_ID", "GITHUB_TOKEN", "GITHUB_EVENT_NAME",
            "GITHUB_BASE_REF", "GATE_PULL_REQUEST", "GATE_HEAD_SHA",
        )),
        pytest.param("GITHUB_TOKEN", "", id="an empty token"),
    ],
)
def test_a_variable_the_gate_sets_that_is_missing_is_its_pair_before_git_is_asked(
    request, monkeypatch, run_env, door, name, value
):
    """CALLER-10, VERDICT-43: on a pull request's run, no git runs before every variable is valid."""
    repo, _ = run_env
    join_pull_request(monkeypatch, repo, head_commit(repo))
    git_calls = request.getfixturevalue("git_calls")  # recorded only from here, after the setup's own git calls
    if value is None:
        monkeypatch.delenv(name)
    else:
        monkeypatch.setenv(name, value)
    assert door() == refused(f"error: {name} is not set\n{SET_BY_THE_GATE}\n")
    assert not git_calls.exists()


@pytest.mark.parametrize(
    ("event", "ref", "default_branch"),
    [
        pytest.param("push", "feat/a", DEFAULT_BRANCH, id="a push on a feature branch"),
        pytest.param("workflow_dispatch", "claude/issue-805-lane", DEFAULT_BRANCH, id="a dispatch on a lane branch"),
        pytest.param("workflow_dispatch", "v1.2.0", DEFAULT_BRANCH, id="a dispatch on a tag"),
        pytest.param("workflow_dispatch", "main", DEFAULT_BRANCH, id="a dispatch on main when the default branch is another"),
        pytest.param("pull_request_review", "7/merge", DEFAULT_BRANCH, id="a pull request review on its merge ref"),
    ],
)
def test_a_run_without_a_pull_request_off_the_default_branch_cannot_be_judged(monkeypatch, door, git_calls, event, ref, default_branch):
    """VERDICT-91, VERDICT-92, VERDICT-93, VERDICT-45, CALLER-16: no job is judged, no git runs and the pair prints
    neither the ref nor the default branch."""
    monkeypatch.setenv("GITHUB_EVENT_NAME", event)
    monkeypatch.setenv("GITHUB_REF_NAME", ref)
    monkeypatch.setenv("DEFAULT_BRANCH", default_branch)
    assert door() == refused(OFF_THE_DEFAULT_BRANCH)
    assert not git_calls.exists()


@pytest.mark.parametrize(
    ("event", "ref", "variables_set"),
    [
        pytest.param("push", DEFAULT_BRANCH, True, id="a push on the default branch"),
        pytest.param("merge_group", QUEUE_REF, True, id="a merge group on its queue ref"),
        pytest.param("merge_group", QUEUE_REF, False, id="a merge group without the variables"),
        pytest.param("schedule", DEFAULT_BRANCH, True, id="a schedule on the default branch"),
        pytest.param("workflow_dispatch", DEFAULT_BRANCH, True, id="a dispatch on the default branch"),
        pytest.param("pull_request_target", DEFAULT_BRANCH, True, id="a pull request target on the default branch"),
    ],
)
def test_a_run_without_a_pull_request_on_the_default_branch_or_a_merge_group_is_judged_without_a_base(
    monkeypatch, door, event, ref, variables_set
):
    """VERDICT-94, VERDICT-95: judged like a push, and a merge group needs neither variable."""
    monkeypatch.setenv("GITHUB_EVENT_NAME", event)
    if variables_set:
        monkeypatch.setenv("GITHUB_REF_NAME", ref)
    else:
        monkeypatch.delenv("GITHUB_REF_NAME")
        monkeypatch.delenv("DEFAULT_BRANCH")
    code, out, err, _ = door()
    assert (code, out, err) == (0, PUSH_GREEN, "")


@pytest.mark.parametrize("event", ["workflow_dispatch", "push"])
@pytest.mark.parametrize("name", ["DEFAULT_BRANCH", "GITHUB_REF_NAME"])
@pytest.mark.parametrize("value", [None, ""], ids=["unset", "empty"])
def test_a_run_without_a_pull_request_whose_ref_or_default_branch_is_missing_is_its_pair_before_git_is_asked(
    monkeypatch, door, git_calls, event, name, value
):
    """VERDICT-43, VERDICT-95: the missing variable is named, never the off-the-default-branch fact."""
    monkeypatch.setenv("GITHUB_EVENT_NAME", event)
    monkeypatch.setenv("GITHUB_REF_NAME", "feat/a")
    if value is None:
        monkeypatch.delenv(name, raising=False)
    else:
        monkeypatch.setenv(name, value)
    assert door() == refused(f"error: {name} is not set\n{SET_BY_THE_GATE}\n")
    assert not git_calls.exists()


@pytest.mark.parametrize("variables_set", [True, False], ids=["variables set", "variables unset"])
def test_a_pull_request_is_judged_with_the_ref_and_the_default_branch_set_or_not(monkeypatch, pull_request, door, variables_set):
    """VERDICT-95: a pull request's run needs neither variable and its ref is no reason to refuse it."""
    _, commit_base = pull_request
    base = commit_base(None)
    head = commit_base.merge()
    if variables_set:
        monkeypatch.setenv("GITHUB_REF_NAME", "7/merge")
    else:
        monkeypatch.delenv("GITHUB_REF_NAME")
        monkeypatch.delenv("DEFAULT_BRANCH")
    code, out, _, _ = door()
    assert (code, out.splitlines()[0]) == (0, f"  · base          compared       main {base[:7]} · head {head[:7]}")


@pytest.mark.parametrize(
    ("name", "value", "fact"),
    [
        pytest.param("GITHUB_REPOSITORY", "widgets", "GITHUB_REPOSITORY is not an owner/name", id="repository without an owner"),
        pytest.param("GITHUB_REPOSITORY", "\u0430cme/widgets", "GITHUB_REPOSITORY is not an owner/name", id="repository with a lookalike letter"),
        pytest.param("GITHUB_REPOSITORY", "acme/wid gets", "GITHUB_REPOSITORY is not an owner/name", id="repository with a space"),
        pytest.param("GITHUB_RUN_ID", "first", "GITHUB_RUN_ID is not a run id", id="run id as a word"),
        pytest.param("GITHUB_RUN_ID", "0", "GITHUB_RUN_ID is not a run id", id="run id 0"),
        pytest.param("GITHUB_RUN_ATTEMPT", "first", "GITHUB_RUN_ATTEMPT is not a run attempt", id="attempt as a word"),
        pytest.param("GITHUB_RUN_ATTEMPT", "1" * 5000, "GITHUB_RUN_ATTEMPT is not a run attempt", id="attempt past the integer digit limit"),
        pytest.param("GITHUB_RUN_ATTEMPT", "0", "GITHUB_RUN_ATTEMPT is not a run attempt", id="attempt 0"),
        pytest.param("GITHUB_RUN_ATTEMPT", "\u0661", "GITHUB_RUN_ATTEMPT is not a run attempt", id="attempt as an Arabic-Indic digit"),
        pytest.param("GATE_NEEDS", "[1]", "GATE_NEEDS is not the needs of gate.yml's verdict job", id="needs as a list"),
        pytest.param("GATE_NEEDS", '{"check": "success"}', "GATE_NEEDS is not the needs of gate.yml's verdict job", id="a need as text"),
        pytest.param("GATE_NEEDS", '{"check": {}}', "GATE_NEEDS is not the needs of gate.yml's verdict job", id="a need without result"),
        pytest.param("GATE_NEEDS", "{", "GATE_NEEDS is not the needs of gate.yml's verdict job", id="needs not JSON"),
        pytest.param("GITHUB_BASE_REF", "a b", "GITHUB_BASE_REF is not a branch name", id="base ref with a space"),
    ],
)
def test_a_malformed_variable_is_its_pair_and_never_its_value(monkeypatch, run_env, door, name, value, fact):
    """VERDICT-44, VERDICT-45."""
    repo, _ = run_env
    token = "hunter2-token"
    monkeypatch.setenv("GITHUB_TOKEN", token)
    join_pull_request(monkeypatch, repo, head_commit(repo))
    monkeypatch.setenv(name, value)
    result = door()
    assert result == refused(f"error: {fact}\n{SET_BY_THE_GATE}\n")
    assert token not in "".join(result[1:])


def test_a_base_branch_in_a_step_prints_escaped(monkeypatch, pull_request, door):
    """VERDICT-41."""
    repo, commit_base = pull_request
    commit_base(None, '[gate]\nmandatory_jobs = ["checks"]\nsonar = "false"\n')
    (repo / CONFIG_PATH).write_text('[gate]\nmandatory_jobs = ["checks"]\n')
    commit_base.merge()
    monkeypatch.setenv("GITHUB_BASE_REF", "ma\u202ein")
    _, out, err, _ = door()
    step = "    fix it on ma\\u202ein first, then update the pull request's branch with ma\\u202ein"
    assert err.splitlines()[-1] == step
    assert "\u202e" not in out + err


def test_a_head_baseline_that_cannot_be_read_names_its_restore_step_apart(run_env, door):
    """VERDICT-38."""
    repo, _ = run_env
    (repo / BASELINE_PATH).write_text("[ccn")
    code, out, err, _ = door()
    fact, step = err.splitlines()
    assert (code, out, fact.startswith(f"error: {BASELINE_PATH} at the head: {BASELINE_PATH} is not valid TOML"), step) == (
        2, "", True, f"next: restore {BASELINE_PATH} from git, or repair it by hand",
    )


def missing_frame(name: str) -> str:
    """A push whose second mandatory job, `name`, is missing from the run."""
    return (
        "  · base             none           no pull request: no loosening judged\n"
        "  ✓ checks           success\n"
        f"  ! {name:15}  missing        not in the run\n"
        "  ✓ quality / check  success\n"
        "! red · 1 of 2 mandatory jobs failed · <1s\n"
    )


@pytest.mark.parametrize(
    ("job", "earlier", "summary"),
    [
        pytest.param(
            "<!-- a", None, "```\n" + missing_frame("<!-- a") + "```\n", id="a comment",
        ),
        pytest.param(
            "a```b", None, "````\n" + missing_frame("a```b") + "````\n", id="a backtick run",
        ),
        pytest.param(None, "earlier\n", f"earlier\n```\n{PUSH_GREEN}```\n", id="an earlier summary ending its line"),
        pytest.param(None, "earlier", f"earlier\n```\n{PUSH_GREEN}```\n", id="an earlier summary without a final line feed"),
    ],
)
def test_the_step_summary_is_one_code_block_no_line_can_close(run_env, door, job, earlier, summary):
    """VERDICT-35, VERDICT-48."""
    repo, written = run_env
    if job is not None:
        (repo / CONFIG_PATH).write_text(f"[gate]\nmandatory_jobs = {json.dumps(['checks', job])}\n")
    if earlier is not None:
        written.write_text(earlier)
    assert door()[3] == summary


def test_an_unwritable_step_summary_adds_its_pair_after_the_run(monkeypatch, run_env, door, tmp_path):
    """VERDICT-38, VERDICT-49."""
    unwritable = tmp_path / "a-directory"
    unwritable.mkdir()
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(unwritable))
    assert door() == (
        2,
        PUSH_GREEN,
        (
            f"error: GITHUB_STEP_SUMMARY is not writable · [Errno 21] Is a directory: '{unwritable}'\n"
            "next: fix what the error names, then re-run this run's failed jobs\n"
        ),
        None,
    )


def test_the_verdict_takes_v_and_prints_the_same(run_env, door):
    """VERDICT-50."""
    _, summary = run_env
    plain = door()
    summary.unlink()
    assert door("-v") == plain


def test_a_closed_stderr_moves_no_refusal_to_stdout(monkeypatch, door):
    """STREAM-9: a closed stderr takes the refusal and none of it moves to stdout."""
    monkeypatch.delenv("GATE_NEEDS")
    monkeypatch.setattr(sys, "stderr", None)
    assert door()[:2] == (2, "")
