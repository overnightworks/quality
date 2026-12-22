"""The rows the door prints before its attempt and the pair it prints when a step stops it."""

import contextlib
import io
import json

import pytest

from quality import cli
from quality.report import printable
from tests.support.config_refusals import all_refusals
from tests.support.door import RELEASE_ROW
from tests.support.merge import (
    ABSENT,
    B_REMOVED,
    GATE_CONFIG,
    LEGACY_RED,
    MERGE_SHA,
    ONE_JOB,
    REPO,
    SHA,
    SONAR_GREEN,
    TWO_JOBS,
    FakeGh,
    attempt_rows,
    base_row,
    changed_nothing,
    closing_line,
    comment_line,
    declaring,
    door_ports,
    frozen_now,
    head_row,
    no_network,
    restore_line,
    run,
    sonar,
)
from tests.support.merge import pull_row as pull_row_with_line_end
from tests.support.terminal import screen

pytestmark = pytest.mark.integration


def frame(*lines):
    return "".join(f"{line}\n" for line in lines)


def release_row():
    return RELEASE_ROW.removesuffix("\n")


def pull_row():
    return pull_row_with_line_end().removesuffix("\n")


def base_row_text(base="main"):
    return base_row(base=base).removesuffix("\n")


def not_json_row(subject):
    return f"  ✗ {subject:<14}not judged     Expecting value: line 1 column 1 (char 0)"


def not_json_answer(step):
    return {"raw_answers": {step: "not json"}}


def compare_failed_row(why):
    return f"  ✗ base          not judged     cannot compare aaaaaaa with main: {why}"


NO_COUNT_NO_TIP = "GitHub's answer holds no count of commits behind and no tip commit"
UNUSABLE_COMPARISONS = tuple(
    json.dumps({"behind_by": behind_by, "base_commit": {"sha": tip}})
    for behind_by, tip in ((-1, "b" * 40), ("2", "b" * 40), (True, "b" * 40), (1.5, "b" * 40), (0, "tip"), (0, None))
) + (json.dumps({"base_commit": {"sha": "b" * 40}}), json.dumps({"behind_by": 0}), json.dumps(["behind_by"]))
UNUSABLE_COMPARISONS_IDS = (
    "behind_by below zero", "behind_by a string", "behind_by a boolean", "behind_by no whole number", "a tip that is no sha",
    "a tip that is null", "no behind_by", "no base commit", "an answer that is no object",
)


def loosenings_none():
    return "  ✓ loosenings    none"


def legacy_row():
    return "  ! sonar         4 legacy findings on main"


def checks_row(red="quality / sonar and quality / verdict are"):
    return f"  ✓ checks        ok             only {red} red"


def merge_and_landing_rows(work_item="#3"):
    return ["  · merge         merge commit   allowed on main", f"  · landing       work item      {work_item}"]


def head_row_text():
    return head_row().removesuffix("\n")


def rows_before_the_attempt():
    return [release_row(), pull_row(), head_row_text(), base_row_text(), checks_row(), loosenings_none(), legacy_row(), *merge_and_landing_rows()]


DRY_RUN_AT_40 = ["~ dry run · would switch quality_gate off, merge #7, switch it on · nothing changed"]


def verdict_only_checks_row():
    return checks_row("quality / verdict is")


def refused_pair():
    return frame(
        "error: not merged · the door lands only declared loosenings and legacy findings · nothing changed",
        "next: gh pr checks 7 --repo acme/widgets",
    )


def not_judged_pair():
    return frame(
        "error: could not judge · nothing changed",
        "next: fix what the ✗ row names, then run quality merge acme/widgets#7 again",
    )


@pytest.mark.parametrize(
    ("repository", "code", "pair"),
    [
        ("not-a-repo", 2, frame(
            "error: no pull request not-a-repo#7 · a pull request reads OWNER/REPO#N",
            "next: quality merge --help",
        )),
    ],
    ids=["a malformed name"],
)
def test_a_refusal_before_any_read_is_the_pair_alone(repository, code, pair, capsys):
    """HELP-12, HELP-18: a name of another form is the pair alone and nothing is read."""
    gh = FakeGh()
    refused, out, err = run(gh, capsys, repo=repository)
    assert (refused, out, err, gh.calls) == (code, "", pair, [])


@pytest.mark.parametrize(
    ("gh_kwargs", "row", "pair"),
    [
        ({"draft": True}, "  ! #7            draft          head aaaaaaa · into main", frame(
            "error: not merged · a draft does not land · nothing changed", "next: gh pr ready 7 --repo acme/widgets",
        )),
        ({"draft": True, "body": ""}, "  ! #7            draft          head aaaaaaa · into main", frame(
            "error: not merged · a draft does not land · nothing changed", "next: gh pr ready 7 --repo acme/widgets",
        )),
        ({"draft": True, "state": "closed"}, "  ! #7            closed         head aaaaaaa · into main", frame(
            "error: not merged · #7 is closed · nothing changed", "next: gh pr view 7 --repo acme/widgets",
        )),
        ({"state": "closed", "body": ""}, "  ! #7            closed         head aaaaaaa · into main", frame(
            "error: not merged · #7 is closed · nothing changed", "next: gh pr view 7 --repo acme/widgets",
        )),
    ],
    ids=["draft", "a draft without a landing line", "a closed draft", "closed without a landing line"],
)
def test_a_draft_stops_the_door_before_its_body_or_any_check_is_read(gh_kwargs, row, pair, capsys):
    """MERGE-14, MERGE-56, MERGE-57, MERGE-58, PIN-43: a draft or a closed pull request stops the door at its `!` row
    and the pair, before its body, any check or the pin is read."""
    gh = FakeGh(**gh_kwargs)
    code, out, err = run(gh, capsys)
    assert (code, out, err) == (1, frame(row), pair)
    assert gh.requests == [(("api", f"repos/{REPO}"), None), (("api", f"repos/{REPO}/pulls/7"), None)]
    changed_nothing(gh)


def test_the_door_asks_for_the_head_commits_checks_and_statuses_and_the_login_by_these_requests(capsys):
    gh = FakeGh()
    assert run(gh, capsys)[0] == 0
    assert gh.requests[:7] == [
        (("api", f"repos/{REPO}"), None),
        (("api", f"repos/{REPO}/pulls/7"), None),
        (("api", f"repos/{REPO}/contents/.github/workflows?ref={MERGE_SHA}"), None),
        (("api", "-H", "Accept: application/vnd.github.raw", f"repos/{REPO}/contents/.github/workflows/ci.yml?ref={MERGE_SHA}"), None),
        (("api", f"repos/{REPO}/compare/refs/heads/main...{SHA}?per_page=1"), None),
        (("api", "--paginate", f"repos/{REPO}/commits/{SHA}/check-runs?per_page=100", "--jq", ".check_runs[]"), None),
        (("api", "--paginate", f"repos/{REPO}/commits/{SHA}/status?per_page=100", "--jq", ".statuses[]"), None),
    ]
    assert [request for request in gh.requests if request[0][:2] == ("api", "user")] == [(("api", "user", "--jq", ".login"), None)]


@pytest.mark.parametrize("draft", [ABSENT, None, "false"], ids=["missing", "null", "a string"])
def test_a_draft_flag_that_is_no_boolean_cannot_be_judged(draft, capsys):
    """MERGE-16: a draft flag that is no boolean is its `✗` row and the pair."""
    gh = FakeGh(draft=draft)
    code, out, err = run(gh, capsys)
    assert (code, out, err) == (
        2, frame("  ✗ #7            not judged     GitHub's answer for the pull request holds no draft flag"), not_judged_pair(),
    )
    changed_nothing(gh)


@pytest.mark.parametrize(
    ("gh_kwargs", "sonar_kwargs", "rows"),
    [
        ({"checks": {**LEGACY_RED, "tests": "failure"}}, {}, [release_row(), pull_row(), head_row_text(), base_row_text(), "  ! checks        red            tests (failure) beside quality / verdict"]),
        *(
            ({"checks": {**LEGACY_RED, "tests": conclusion}}, {}, [release_row(), pull_row(), head_row_text(), base_row_text(), f"  ! checks        red            tests ({conclusion}) beside quality / verdict"])
            for conclusion in ("cancelled", "timed_out", "action_required", "stale", "startup_failure")
        ),
        ({"checks": {**LEGACY_RED, "tests": None}}, {}, [release_row(), pull_row(), head_row_text(), base_row_text(), "  ! checks        running        tests"]),
        ({"checks": {**LEGACY_RED, "tests": None, "lint": None}}, {}, [release_row(), pull_row(), head_row_text(), base_row_text(), "  ! checks        running        tests, lint"]),
        (
            {"checks": {**LEGACY_RED, "tests": None}, "statuses": {"external-ci": "pending"}}, {},
            [release_row(), pull_row(), head_row_text(), base_row_text(), "  ! checks        running        tests, external-ci"],
        ),
        (
            {"checks": {**LEGACY_RED, "tests": "failure", "lint": "failure"}}, {},
            [release_row(), pull_row(), head_row_text(), base_row_text(), "  ! checks        red            tests (failure), lint (failure) beside quality / verdict"],
        ),
        (
            {"checks": {**LEGACY_RED, "tests": None, "lint": "failure"}}, {},
            [release_row(), pull_row(), head_row_text(), base_row_text(), "  ! checks        running        tests"],
        ),
        ({"statuses": {"external-ci": "pending"}}, {}, [release_row(), pull_row(), head_row_text(), base_row_text(), "  ! checks        running        external-ci"]),
        (
            {"checks": {"quality / verdict": "failure"}}, {},
            [release_row(), pull_row(), head_row_text(), base_row_text(), "  ! checks        refused        quality / sonar did not run: the door needs it green or failed"],
        ),
        (
            {"checks": {"quality / sonar": "success", "quality / verdict": "success"}}, {},
            [release_row(), pull_row(), head_row_text(), base_row_text(), "  ! checks        refused        no check is red: the door is not the only way, land the pull request normally"],
        ),
        (
            {"checks": {"quality / sonar": "skipped", "quality / verdict": "failure"}}, {},
            [release_row(), pull_row(), head_row_text(), base_row_text(), "  ! checks        refused        quality / sonar is skipped: the door needs it green or failed"],
        ),
        (
            {"checks": {"quality / sonar": "skipped", "quality / verdict": "success"}}, {},
            [release_row(), pull_row(), head_row_text(), base_row_text(), "  ! checks        refused        quality / verdict must have failed for the door to be the only way"],
        ),
        (
            {"checks": {"quality / sonar": "success", "quality / verdict": "skipped"}}, {},
            [release_row(), pull_row(), head_row_text(), base_row_text(), "  ! checks        refused        quality / verdict must have failed for the door to be the only way"],
        ),
        *(
            (
                {"checks": {"quality / sonar": "success", "quality / verdict": "success", "tests": conclusion}}, {},
                [release_row(), pull_row(), head_row_text(), base_row_text(), "  ! checks        refused        no check is red: the door is not the only way, land the pull request normally"],
            )
            for conclusion in ("skipped", "neutral")
        ),
        (
            {"checks": LEGACY_RED, "statuses": {"external-ci": "error"}}, {},
            [release_row(), pull_row(), head_row_text(), base_row_text(), "  ! checks        red            external-ci (error) beside quality / verdict"],
        ),
        (
            {"checks": LEGACY_RED, "statuses": {"external-ci": "success"}}, {"new": 1},
            [
                release_row(), pull_row(), head_row_text(), base_row_text(), checks_row(), loosenings_none(), "  ! sonar         refused        the pull request adds findings:",
                "    ! a.py:3 · s1: bad",
            ],
        ),
        (
            {"checks": {"quality / sonar": "failure"}}, {},
            [release_row(), pull_row(), head_row_text(), base_row_text(), "  ! checks        refused        quality / verdict must have failed for the door to be the only way"],
        ),
        (
            {"checks": SONAR_GREEN}, {},
            [
                release_row(), pull_row(), head_row_text(), base_row_text(), verdict_only_checks_row(),
                "  ! loosenings    refused        quality / verdict is red, but judged again at the merge commit it finds nothing: re-run the verdict",
            ],
        ),
        (
            {"checks": SONAR_GREEN, "base_config": TWO_JOBS, "head_config": ONE_JOB}, {},
            [release_row(), pull_row(), head_row_text(), base_row_text(), verdict_only_checks_row(), "  ! loosenings    red", f"    ! {B_REMOVED}", '    ! B missing · not in the run'],
        ),
        (
            {}, {"new": 1},
            [
                release_row(), pull_row(), head_row_text(), base_row_text(), checks_row(), loosenings_none(), "  ! sonar         refused        the pull request adds findings:",
                "    ! a.py:3 · s1: bad",
            ],
        ),
        (
            {"base_config": GATE_CONFIG, "head_config": '[gate]\nmandatory_jobs = ["checks"]\nlegacy = "report"\n' + declaring("legacy fail → report")}, {},
            [
                release_row(), pull_row(), head_row_text(), base_row_text(), checks_row(), "  ! loosenings    1 declared",
                "    ! legacy fail → report · overnightworks/songmaker#1345 of 2026-10-20", "        reason: ruled",
                ("  ! sonar         refused        legacy = report at the pull request's current merge commit: "
                 "quality / sonar cannot be red on legacy findings"),
            ],
        ),
    ],
    ids=[
        "another red check",
        *(f"a {conclusion.replace('_', ' ')} check" for conclusion in ("cancelled", "timed_out", "action_required", "stale", "startup_failure")),
        "a check running", "two checks running", "a check and a status running", "two other red checks",
        "a check running beside a red one", "a pending status", "sonar did not run", "nothing red",
        "sonar skipped", "sonar skipped beside a green verdict", "verdict skipped beside a green sonar",
        "a skipped check beside green quality checks", "a neutral check beside green quality checks",
        "a status error beside the failed verdict", "a status success beside the failed verdict",
        "the verdict not red", "nothing re-derived", "an undeclared loosening", "an added sonar finding",
        "a declared fail to report loosening with legacy findings",
    ],
)
def test_each_refusal_is_its_row_and_the_pair(gh_kwargs, sonar_kwargs, rows, capsys):
    """MERGE-14, MERGE-15, MERGE-59, MERGE-60, MERGE-61, MERGE-62, MERGE-71, MERGE-72, MERGE-75, MERGE-84, MERGE-86,
    MERGE-87: each refusal is its `!` row and the pair, and the verdict's blocking lines stand below the `loosenings`
    row."""
    gh = FakeGh(**gh_kwargs)
    code, out, err = run(gh, capsys, transport=sonar(**sonar_kwargs))
    assert (code, out, err) == (1, frame(*rows), refused_pair())
    changed_nothing(gh)


@pytest.mark.parametrize("conclusion", ["skipped", "neutral"])
def test_a_skipped_or_neutral_check_beside_the_failed_verdict_leaves_only_the_verdict_and_sonar_red(conclusion, capsys):
    """MERGE-60: a check that was skipped or ended neutral passes, as GitHub counts it for a required check."""
    _, out, _ = run(FakeGh(checks={**LEGACY_RED, "tests": conclusion, "lint": "success"}), capsys)
    assert checks_row() in out.splitlines()


@pytest.mark.parametrize(
    ("gh_kwargs", "sonar_kwargs", "rows"),
    [
        (
            {"admin": False}, {},
            [f"  ✗ #7            not judged     the gh login has no admin permission on {REPO}, which switching quality_gate needs"],
        ),
        ({"fail_on": ["pull"]}, {}, ["  ✗ #7            not judged     pull broke"]),
        (
            {}, {"unreachable": True},
            [release_row(), pull_row(), head_row_text(), base_row_text(), checks_row(), loosenings_none(), "  ✗ sonar         not judged     SonarCloud is down"],
        ),
        (
            {"settings": {"allow_merge_commit": False, "allow_squash_merge": False, "allow_rebase_merge": True}}, {},
            [
                release_row(), pull_row(), head_row_text(), base_row_text(), checks_row(), loosenings_none(), legacy_row(),
                "  ✗ merge         not judged     the repository and its branch rules allow no merge method the door uses (a merge commit or a squash)",
            ],
        ),
        ({"body": ABSENT}, {}, [release_row(), pull_row(), "  ✗ landing       not judged     GitHub's answer holds no 'body'"]),
        (not_json_answer("repository"), {}, [not_json_row("#7")]),
        (not_json_answer("pull"), {}, [not_json_row("#7")]),
        (not_json_answer("checks"), {}, [release_row(), pull_row(), head_row_text(), base_row_text(), not_json_row("checks")]),
        (not_json_answer("statuses"), {}, [release_row(), pull_row(), head_row_text(), base_row_text(), not_json_row("checks")]),
        ({"fail_on": ["compare"]}, {}, [release_row(), pull_row(), head_row_text(), compare_failed_row("compare broke")]),
        (not_json_answer("compare"), {}, [release_row(), pull_row(), head_row_text(), compare_failed_row("GitHub's answer is no JSON")]),
        *(
            ({"raw_answers": {"compare": answer}}, {}, [release_row(), pull_row(), head_row_text(), compare_failed_row(NO_COUNT_NO_TIP)])
            for answer in UNUSABLE_COMPARISONS
        ),
    ],
    ids=[
        "no admin right", "gh fails on the pull request", "sonar unreachable", "no method the door uses",
        "a pull answer without a body", "a repository answer that is no JSON", "a pull answer that is no JSON",
        "a check-run answer that is no JSON", "a status answer that is no JSON", "a comparison that fails",
        "a comparison that is no JSON", *UNUSABLE_COMPARISONS_IDS,
    ],
)
def test_a_step_that_cannot_be_judged_is_its_cross_row_and_the_pair(gh_kwargs, sonar_kwargs, rows, capsys):
    """MERGE-16, MERGE-54, MERGE-55, MERGE-105: a step that cannot be judged is its `✗` row and the pair, a missing admin right
    included."""
    gh = FakeGh(**gh_kwargs)
    code, out, err = run(gh, capsys, transport=sonar(**sonar_kwargs))
    assert (code, out, err) == (2, frame(*rows), not_judged_pair())
    changed_nothing(gh)


def sonar_string_config():
    return '[gate]\nmandatory_jobs = ["checks"]\nsonar = "false"\n'


def unknown_key_config():
    return "[secrets]\nignore = []\n"


def push_step():
    return "push the fix to the pull request's branch, then run quality merge acme/widgets#7 again"


@pytest.mark.parametrize(
    "refusal", [refusal for refusal in all_refusals() if "gate" in refusal.loaders and refusal.text is not None], ids=lambda refusal: refusal.id
)
def test_every_config_refused_at_the_merge_commit_is_its_fact_on_the_row_and_its_example_under_next(refusal, capsys):
    """MERGE-17, MERGE-20, REFUSAL-24: a config refused at the merge commit is its fact on the `✗ loosenings` row, its
    example under `next:` and the push step."""
    gh = FakeGh(merge_config=refusal.text)
    code, out, err = run(gh, capsys)
    lines = err.splitlines()
    row = f"  ✗ loosenings    not judged     {printable(refusal.fact)}"
    assert (code, out, lines[0]) == (2, frame(release_row(), pull_row(), head_row_text(), base_row_text(), checks_row(), row), "error: could not judge · nothing changed")
    if refusal.example is None:
        assert lines[1:] == [f"next: {push_step()}"]
    else:
        steps = [line.strip() for line in lines[2:]]
        assert (lines[1], steps) == ("next:", ["write it in quality/config.toml like this:", *map(printable, refusal.example), push_step()])
    changed_nothing(gh)


@pytest.mark.parametrize(
    ("gh_kwargs", "behind_by", "base"),
    [
        ({"behind_by": 3}, 3, "main"),
        ({"behind_by": 1, "checks": {**LEGACY_RED, "tests": None}}, 1, "main"),
        ({"behind_by": 2, "base_ref": "release/1"}, 2, "release/1"),
    ],
    ids=["three commits behind", "behind while a check still runs", "a base branch with a slash"],
)
def test_a_head_behind_the_base_tip_is_refused_as_base_before_the_checks_and_changes_nothing(gh_kwargs, behind_by, base, capsys):
    """MERGE-103, MERGE-104, MERGE-133, MERGE-134: a head that lacks commits of the base's live tip stops the door at the `base` row, also
    while its checks run, with the update step, exit 1, no write request and no log comment."""
    gh = FakeGh(**gh_kwargs)
    code, out, err = run(gh, capsys)
    assert (code, out, err) == (
        1,
        frame(
            release_row(), f"  · #7            open           head aaaaaaa · into {base}", head_row_text(),
            f"  ! base          behind         {behind_by} commit(s) behind {base}"),
        frame(
            f"error: not merged · the head lacks {behind_by} commit(s) of {base}, so its checks did not run on what would merge · nothing changed",
            "next:",
            "    gh pr update-branch 7 --repo acme/widgets",
            "    wait for the checks, then run quality merge acme/widgets#7 again",
        ),
    )
    changed_nothing(gh)
    assert (gh.comments, [call for call in gh.calls if "-X" in call]) == ([], [])


@pytest.mark.parametrize(
    ("gh_kwargs", "into", "fact", "pair_end"),
    [
        (
            {"merge_config": sonar_string_config()}, "main", "quality/config.toml [gate] sonar must be true or false",
            ["next:", "    write it in quality/config.toml like this:", "        [gate]", "        sonar = false", f"    {push_step()}"],
        ),
        (
            {"merge_config": unknown_key_config()}, "main",
            "quality/config.toml has unknown key ignore in [secrets] - only allow exists", [f"next: {push_step()}"],
        ),
        (
            {"base_config": sonar_string_config(), "base_ref": "release/v0.9"}, "release/v0.9",
            "quality/config.toml [gate] sonar must be true or false",
            ["next:", "    write it in quality/config.toml like this:", "        [gate]", "        sonar = false", "    fix it on release/v0.9 first"],
        ),
        (
            {"base_config": unknown_key_config(), "base_ref": "release/v0.9"}, "release/v0.9",
            "quality/config.toml has unknown key ignore in [secrets] - only allow exists", ["next: fix it on release/v0.9 first"],
        ),
        (
            {"base_config": unknown_key_config(), "base_ref": "release/\u202eevil"}, "release/\\u202eevil",
            "quality/config.toml has unknown key ignore in [secrets] - only allow exists", ["next: fix it on release/\\u202eevil first"],
        ),
    ],
    ids=[
        "the merge commit, with an example", "the merge commit, without an example", "the base, with an example",
        "the base, without an example", "a base branch with a bidi override",
    ],
)
def test_a_config_refusal_at_the_door_reads_as_drawn(gh_kwargs, into, fact, pair_end, capsys):
    """MERGE-17, MERGE-18, MERGE-20, MERGE-22, REFUSAL-24: a config refused at the base or at the merge commit reads as
    drawn, with its step and its text escaped."""
    gh = FakeGh(**gh_kwargs)
    assert run(gh, capsys) == (
        2,
        frame(
            release_row(), f"  · #7            open           head aaaaaaa · into {into}", head_row_text(), base_row_text(into),
            checks_row(),
            f"  ✗ loosenings    not judged     {fact}",
        ),
        frame("error: could not judge · nothing changed", *pair_end),
    )
    changed_nothing(gh)


def test_a_config_refused_at_both_commits_is_fixed_on_the_base_first(capsys):
    """MERGE-18, MERGE-19: a config refused at both commits is fixed on the base first."""
    gh = FakeGh(base_config=sonar_string_config(), merge_config=unknown_key_config(), base_ref="release/v0.9")
    code, out, err = run(gh, capsys)
    assert (code, out.splitlines()[-1], err.splitlines()[1:]) == (
        2,
        "  ✗ loosenings    not judged     quality/config.toml [gate] sonar must be true or false",
        ["next:", "    write it in quality/config.toml like this:", "        [gate]", "        sonar = false", "    fix it on release/v0.9 first"],
    )
    assert [call for call in gh.calls if any(f"?ref={MERGE_SHA}" in argument and "/.github/workflows" not in argument for argument in call)] == []


def test_the_rows_name_the_pull_requests_base_not_the_default_branch(capsys):
    """MERGE-1, MERGE-4, MERGE-35, MERGE-36: the rows name the pull request's base, not the default branch, before
    and after the attempt."""
    gh = FakeGh(base_ref="release/1")
    shown = run(gh, capsys)
    assert shown == (
        0,
        frame(
            release_row(), "  · #7            open           head aaaaaaa · into release/1", head_row_text(), base_row_text("release/1"),
            checks_row(),
            loosenings_none(),
            legacy_row(),
            "  · merge         merge commit   allowed on release/1",
            "  · landing       work item      #3",
            *attempt_rows().splitlines(),
            closing_line().rstrip("\n"),
        ),
        "",
    )


def at_a_terminal(gh, window, columns, transport=None, words=("--dry-run",)):
    """What the door shows on a terminal of `columns`, read off the screen, with its exit and stderr."""
    terminal = window(columns)
    errors = io.StringIO()
    with contextlib.redirect_stdout(terminal.stream), contextlib.redirect_stderr(errors):
        code = cli.main(
            ["merge", f"{REPO}#7", "--head", SHA, *words], gh=gh, transport=transport or sonar(),
            remote_for=no_network, environment={"TERM": "xterm"}, now=frozen_now, ports=door_ports(),
        )
    return code, screen(terminal.read()).splitlines(), errors.getvalue()


@pytest.mark.parametrize(
    ("gh_kwargs", "sonar_kwargs", "code", "lines", "err"),
    [
        (
            {
                "checks": SONAR_GREEN, "base_config": TWO_JOBS, "head_config": ONE_JOB + declaring(B_REMOVED, reason="a reason that runs on past the window"),
            },
            {}, 0,
            [
                release_row(), pull_row(), head_row_text(), base_row_text(), verdict_only_checks_row(), "  ! loosenings    1 declared",
                f'    ! {B_REMOVED} · overnightworks/songmaker#1345 of 2026-10-20',
                "        reason: a reason that runs on past the window",
                *merge_and_landing_rows(), *DRY_RUN_AT_40,
            ],
            "",
        ),
        (
            {"body": "Work-Item: #123456789"}, {}, 0,
            [
                release_row(), pull_row(), head_row_text(), base_row_text(), checks_row(), loosenings_none(), legacy_row(), *merge_and_landing_rows("#123456789"),
                *DRY_RUN_AT_40,
            ],
            "",
        ),
        (
            {"checks": SONAR_GREEN, "base_config": TWO_JOBS, "head_config": ONE_JOB},
            {}, 1,
            [
                release_row(), pull_row(), head_row_text(), base_row_text(), verdict_only_checks_row(), "  ! loosenings    red", f"    ! {B_REMOVED}",
                '    ! B missing · not in the run',
            ],
            refused_pair(),
        ),
        (
            {},
            {"added": [{"component": "k:a.py", "line": 3, "rule": "s1", "message": "a message that runs on past the window"}]}, 1,
            [
                release_row(), pull_row(), head_row_text(), base_row_text(), checks_row(), loosenings_none(), "  ! sonar         refused        the pu…",
                "    ! a.py:3 · s1: a message that runs on past the window",
            ],
            refused_pair(),
        ),
    ],
    ids=["a declaration", "a long item number", "an undeclared loosening", "an added finding"],
)
def test_what_the_operator_must_read_stands_whole_at_a_terminal(gh_kwargs, sonar_kwargs, code, lines, err, window):
    """LENGTH-7, MERGE-2, MERGE-3, MERGE-5: a declaration and the landing line stand whole at a terminal,
    and no legacy row shows where Sonar is green."""
    assert at_a_terminal(FakeGh(**gh_kwargs), window, 40, sonar(**sonar_kwargs)) == (code, lines, err)


@pytest.mark.parametrize(
    ("gh_kwargs", "code", "lines", "err"),
    [
        ({"checks": {"quality / verdict": "failure"}}, 1, [release_row(), pull_row(), head_row_text(), base_row_text(), "  ! checks        refused        qualit…"], refused_pair()),
        ({"admin": False}, 2, ["  ✗ #7            not judged     the gh…"], not_judged_pair()),
        (
            {"checks": {**LEGACY_RED, "a_long_running_check": None}}, 1,
            [release_row(), pull_row(), head_row_text(), base_row_text(), "  ! checks        running        a_long…"], refused_pair(),
        ),
        (
            {"checks": {**LEGACY_RED, "a_long_red_check": "failure"}}, 1,
            [release_row(), pull_row(), head_row_text(), base_row_text(), "  ! checks        red            a_long…"], refused_pair(),
        ),
        (
            {"merge_config": sonar_string_config()}, 2, [release_row(), pull_row(), head_row_text(), base_row_text(), checks_row(), "  ✗ loosenings    not judged     qualit…"],
            frame(
                "error: could not judge · nothing changed", "next:", "    write it in quality/config.toml like this:",
                "        [gate]", "        sonar = false", f"    {push_step()}",
            ),
        ),
    ],
    ids=["a refused fact", "a cross fact", "a running check", "a red check", "a config refusal"],
)
def test_a_refused_or_cross_fact_ends_at_the_window(gh_kwargs, code, lines, err, window):
    assert at_a_terminal(FakeGh(**gh_kwargs), window, 40) == (code, lines, err)


@pytest.mark.parametrize(
    ("gh_kwargs", "lines", "pair_end"),
    [
        (
            {"fail_on": ["gate"]},
            ["  ✗ quality_gate  off failed     gate b…", "  ✓ quality_gate  on", "  ✓ log comment   posted         on #7"],
            ["error: quality_gate on again · #7 is not merged", f"next: quality merge acme/widgets#7 --head {SHA}"],
        ),
        (
            {"fail_on": ["merge"]},
            [
                "  ✓ quality_gate  off            acme/widgets", "  ✓ quality_gate  on",
                "  ✗ #7            not merged     merge …", "  ✓ log comment   posted         on #7",
            ],
            ["error: quality_gate on again · #7 is not merged", f"next: quality merge acme/widgets#7 --head {SHA}"],
        ),
        (
            {"fail_on": ["restore"]},
            [
                "  ✓ quality_gate  off            acme/widgets", "  ✓ #7            merged         merge commit",
                "  ✗ quality_gate  not restored   restor…", "  ✓ log comment   posted         on #7",
            ],
            [
                "error: quality_gate MAY STILL BE OFF on acme/widgets · #7 is merged", "next:",
                *restore_line().splitlines(),
            ],
        ),
        (
            {"fail_on": ["comment"]},
            [
                "  ✓ quality_gate  off            acme/widgets", "  ✓ #7            merged         merge commit",
                "  ✓ quality_gate  on", "  ✗ log comment   not posted     commen…",
            ],
            ["error: quality_gate on again · #7 is merged · no log comment on #7", "next:", *comment_line().splitlines()],
        ),
    ],
    ids=["the switch off fails", "the merge fails", "the restore fails", "the comment fails"],
)
def test_an_attempts_cross_fact_ends_at_the_window(gh_kwargs, lines, pair_end, window):
    """LENGTH-1, LENGTH-6, MERGE-37, MERGE-39: at a terminal a `✗` row of the attempt ends at the window, and the pair
    and its commands stand whole."""
    code, shown, err = at_a_terminal(FakeGh(**gh_kwargs), window, 40, words=())
    assert (code, shown, err) == (2, rows_before_the_attempt() + lines, "".join(f"{line}\n" for line in pair_end))
