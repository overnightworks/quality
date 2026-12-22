"""What the door prints after its rows: a row per step, the closing line, or the pair and exit 2."""

import os
import shlex
import signal
import sys

import pytest

from tests.support.advisories import allowance_config
from tests.support.merge import (
    B_REMOVED,
    MERGE_SHA,
    ONE_JOB,
    REPO,
    SHA,
    SONAR_GREEN,
    TWO_JOBS,
    FakeGh,
    attempt_rows,
    closing_line,
    comment_line,
    declared_loosening,
    declaring,
    drive,
    gate_request,
    guarded,
    log_body,
    merge_request,
    restore_line,
    rows_before_the_attempt,
    run,
)

pytestmark = pytest.mark.integration

SONGMAKER_RULING = "1 declared loosening(s) on overnightworks/songmaker#1345 of 2026-10-20; "
PRESENTATOR_RULING = "overnightworks/agent-presentator#371 of 2026-10-21"


def off():
    return "  ✓ quality_gate  off            acme/widgets\n"


def on():
    return "  ✓ quality_gate  on\n"


def merged():
    return "  ✓ #7            merged         merge commit\n"


def posted():
    return "  ✓ log comment   posted         on #7\n"


def off_failed_row(detail):
    return f"  ✗ quality_gate  off failed     {detail}\n"


def restore_failed_row(detail="restore broke"):
    return f"  ✗ quality_gate  not restored   {detail}\n"


def merge_failed_row(detail="merge broke"):
    return f"  ✗ #7            not merged     {detail}\n"


def unknown_row(detail):
    return f"  ✗ #7            state unknown  {detail}\n"


def comment_failed_row(detail="comment broke"):
    return f"  ✗ log comment   not posted     {detail}\n"


def not_restored():
    return "NOT restored, it may still be off"


def merge_failed():
    return "merge failed"


def merge_state_unknown():
    return "merge state unknown"


def not_merged():
    return "is not merged"


NOT_SAID_MERGED = "GitHub's answer does not say merged"


def merge_broke():
    return "merge broke"


def unrestored_log_body(outcome="merge"):
    return log_body(outcome=outcome, restored=not_restored())


def all_four():
    return ["gate false", "merge", "gate true", "comment"]


def all_four_but(*left_out):
    return [step for step in all_four() if step not in left_out]


def rerun_pair(fact):
    return f"error: quality_gate on again · #7 {fact}\nnext: quality merge acme/widgets#7 --head {SHA}\n"


def unknown_pair():
    return "error: quality_gate on again · #7 may be merged\nnext: gh pr view 7 --repo acme/widgets\n"


def unrestored_unknown_pair():
    return (
        "error: quality_gate MAY STILL BE OFF on acme/widgets · #7 may be merged\nnext:\n"
        + restore_line()
        + "    gh pr view 7 --repo acme/widgets\n"
    )


def merged_restore_pair():
    return "error: quality_gate MAY STILL BE OFF on acme/widgets · #7 is merged\nnext:\n" + restore_line()


def merged_comment_pair():
    return "error: quality_gate on again · #7 is merged · no log comment on #7\nnext:\n" + comment_line()


def after_the_rows_row(out):
    return out.partition("  · landing ")[2].partition("\n")[2]


def after_the_rows(gh, capsys, **arguments):
    """The exit code, stdout and stderr once the landing row, the last of the rows, was shown."""
    code, out, err = run(gh, capsys, **arguments)
    return code, after_the_rows_row(out), err


def requests_of_the_attempt(gh, repository=REPO):
    return gh.requests[gh.requests.index(gate_request(repository, "false")) :]


@pytest.mark.parametrize(
    ("settings", "merge_method", "method"),
    [
        ({}, "merge", "merge commit"),
        ({"allow_merge_commit": False, "allow_squash_merge": True}, "squash", "squash"),
    ],
    ids=["a merge commit", "a squash"],
)
def test_a_merge_that_goes_through_is_four_rows_and_the_closing_line(settings, merge_method, method, capsys):
    """MERGE-29, MERGE-30, MERGE-31, MERGE-33, MERGE-34, MERGE-35, MERGE-36, MERGE-46, MERGE-47, MERGE-48, MERGE-50,
    MERGE-132: a merge that goes through switches the gate off, merges, switches it on and logs, as four rows and the closing
    line."""
    gh = FakeGh(settings=settings or None)
    streams = after_the_rows(gh, capsys)
    assert (*streams, requests_of_the_attempt(gh)) == (
        0,
        attempt_rows(method) + closing_line(),
        "",
        [
            gate_request(REPO, "false"),
            merge_request(method=merge_method),
            gate_request(REPO, "true"),
            (("api", "-X", "POST", "repos/acme/widgets/issues/7/comments", "-f", log_body(method=method)), None),
        ],
    )


def gadgets_requests(outcome, restored, *between_restore_and_comment):
    return [
        gate_request("acme/gadgets", "false"),
        merge_request(12, "acme/gadgets"),
        gate_request("acme/gadgets", "true"),
        *between_restore_and_comment,
        (
            ("api", "-X", "POST", "repos/acme/gadgets/issues/12/comments", "-f", log_body(outcome=outcome, restored=restored, findings="", rulings=SONGMAKER_RULING)),
            None,
        ),
    ]


@pytest.mark.parametrize(
    ("gh_kwargs", "code", "out", "err", "requests"),
    [
        (
            {},
            0,
            (
                "  ✓ quality_gate  off            acme/gadgets\n  ✓ #12           merged         merge commit\n  ✓ quality_gate  on\n"
                "  ✓ log comment   posted         on #12\n✓ merged #12 · quality_gate on again · <1s\n"
            ),
            "",
            gadgets_requests("merge", "on"),
        ),
        (
            {"fail_on": ["restore", "merge", "comment"]},
            2,
            (
                "  ✓ quality_gate  off            acme/gadgets\n  ✗ quality_gate  not restored   restore broke\n"
                "  ✗ #12           not merged     merge broke\n  ✗ log comment   not posted     comment broke\n"
            ),
            (
                "error: quality_gate MAY STILL BE OFF on acme/gadgets · #12 is not merged · no log comment on #12\nnext:\n"
                "    quality restore-gate acme/gadgets\n"
                f"    quality merge acme/gadgets#12 --head {SHA}\n"
                "    gh api -X POST repos/acme/gadgets/issues/12/comments -f 'body=quality merge run by @felix at 2026-11-06T12:00:00+00:00: "
                f"head {SHA}; {SONGMAKER_RULING}"
                "merges with a merge commit; quality_gate off → merge failed → NOT restored, it may still be off.'\n"
            ),
            gadgets_requests(merge_failed(), not_restored(), (("api", "repos/acme/gadgets/pulls/12"), None)),
        ),
    ],
    ids=["merged", "the restore, the merge and the comment fail"],
)
def test_the_attempt_names_the_pull_request_asked_for(gh_kwargs, code, out, err, requests, capsys):
    """MERGE-29, MERGE-30, MERGE-35, MERGE-36, MERGE-38, MERGE-39, MERGE-42, MERGE-46, MERGE-130, MERGE-132: the attempt
    names the pull request asked for in its requests, rows, pair and log comment with the head and its ruling."""
    gh = FakeGh(checks=SONAR_GREEN, base_config=TWO_JOBS, head_config=ONE_JOB + declaring(B_REMOVED), **gh_kwargs)
    actual = after_the_rows(gh, capsys, repo="acme/gadgets", pull_request="12")
    assert actual == (code, out, err)
    assert requests_of_the_attempt(gh, "acme/gadgets") == requests


def test_the_log_comment_names_each_ruling_once_with_the_count_of_its_declarations(capsys):
    """MERGE-132: two declarations on one ruling and one on another are `2 declared loosening(s) on <a>, 1 on <b>` in one
    line, after the head and before the method."""
    allowance = allowance_config(reason="no image input")
    base = '[gate]\nmandatory_jobs = ["checks", "B"]\nlegacy = "fail"\n'
    head = '[gate]\nmandatory_jobs = ["checks"]\nlegacy = "report"\n'
    gh = FakeGh(
        checks=SONAR_GREEN, base_config=base, head_config=head + declaring(B_REMOVED) + declaring("legacy fail → report") + allowance
    )
    assert drive(gh) == 0
    (comment,) = gh.comments
    assert (
        f"head {SHA}; 2 declared loosening(s) on overnightworks/songmaker#1345 of 2026-10-20, 1 on {PRESENTATOR_RULING}; merges with"
        in comment
    )
    assert "\n" not in comment


def test_a_reason_with_a_mention_a_fence_and_a_control_character_stays_out_of_the_log_comment(capsys):
    """MERGE-132: the log comment names the ruling and carries no text a repository wrote, so a reason cannot mention
    anyone, close a fence or break the one-line command."""
    gh = FakeGh(**declared_loosening(reason="``` @someone\x1b[8m hidden ```"))
    assert run(gh, capsys)[0] == 0
    assert gh.comments == [log_body(findings="", rulings=SONGMAKER_RULING)]


def test_the_closing_line_counts_the_seconds_from_the_end_of_the_rows(capsys):
    """MERGE-36: the closing line counts the seconds from the end of the rows, the base comparison after it included."""
    gh = FakeGh()
    seconds = [100.0]

    def merging(arguments, stdin=None):
        if "/compare/" in " ".join(arguments) and gh.compares_read == 1:
            seconds[0] = 110.0
        if list(arguments)[:3] == ["api", "-X", "PUT"]:
            seconds[0] = 114.0
        return gh(arguments, stdin)

    drive(merging, clock=lambda: seconds[0])
    actual = after_the_rows_row(capsys.readouterr().out)
    assert actual == (
        "  ✓ quality_gate  off            acme/widgets\n"
        "  ✓ #7            merged         merge commit\n"
        "  ✓ quality_gate  on\n"
        "  ✓ log comment   posted         on #7\n"
        "✓ merged #7 · quality_gate on again · 14s\n"
    )


@pytest.mark.parametrize(
    ("gh_kwargs", "code", "out", "err", "sequence", "comment"),
    [
        (
            {"fail_on": ["gate"]}, 2,
            off_failed_row("gate broke") + on() + posted(),
            rerun_pair(not_merged()), all_four_but("gate false", "merge"), log_body("not switched off", "no merge"),
        ),
        (
            {"fail_on": ["merge"]}, 2,
            off() + on() + merge_failed_row() + posted(),
            rerun_pair(not_merged()), all_four_but("merge"), log_body(outcome=merge_failed()),
        ),
        (
            {"raw_answers": {"merge": '{"merged": false, "message": "queued"}'}}, 2,
            off() + on() + merge_failed_row(NOT_SAID_MERGED) + posted(),
            rerun_pair(not_merged()), all_four_but("merge"), log_body(outcome=merge_failed()),
        ),
        (
            {"raw_answers": {"merge": ""}}, 2,
            off() + on() + merge_failed_row(NOT_SAID_MERGED) + posted(),
            rerun_pair(not_merged()), all_four_but("merge"), log_body(outcome=merge_failed()),
        ),
        (
            {"raw_answers": {"merge": "{}"}, "merge_lands": True}, 0,
            off() + on() + merged() + posted() + closing_line(),
            "", all_four_but("merge"), log_body(),
        ),
        (
            {"raw_answers": {"merge": "[]", "read back": "[]"}}, 2,
            off() + on() + unknown_row(NOT_SAID_MERGED) + posted(),
            unknown_pair(), all_four_but("merge"), log_body(outcome=merge_state_unknown()),
        ),
        (
            {"fail_on": ["merge"], "merge_lands": True}, 0,
            off() + on() + merged() + posted() + closing_line(),
            "", all_four_but("merge"), log_body(),
        ),
        (
            {"fail_on": ["merge", "read back"]}, 2,
            off() + on() + unknown_row(merge_broke()) + posted(),
            unknown_pair(), all_four_but("merge"), log_body(outcome=merge_state_unknown()),
        ),
        (
            {"fail_on": ["merge"], "interrupt_on": ["read back"]}, 2,
            off() + on() + "\n" + unknown_row(merge_broke()) + posted(),
            unknown_pair(), all_four_but("merge"), log_body(outcome=merge_state_unknown()),
        ),
        (
            {"fail_on": ["merge", "restore"], "raw_answers": {"read back": "[]"}}, 2,
            off() + restore_failed_row() + unknown_row(merge_broke()) + posted(),
            unrestored_unknown_pair(), all_four_but("merge", "gate true"),
            unrestored_log_body(merge_state_unknown()),
        ),
        (
            {"fail_on": ["restore"]}, 2,
            off() + merged() + restore_failed_row() + posted(),
            merged_restore_pair(),
            all_four_but("gate true"), unrestored_log_body(),
        ),
        (
            {"fail_on": ["restore", "merge"]}, 2,
            off() + restore_failed_row() + merge_failed_row() + posted(),
            ("error: quality_gate MAY STILL BE OFF on acme/widgets · #7 is not merged\nnext:\n" + restore_line() + f"    quality merge acme/widgets#7 --head {SHA}\n"),
            all_four_but("merge", "gate true"), unrestored_log_body(merge_failed()),
        ),
        (
            {"signal_on": {"restore": signal.SIGINT}}, 0,
            off() + merged() + "\n" + on() + posted() + closing_line(),
            "", all_four(), log_body(),
        ),
        (
            {"signal_on": {"gate": signal.SIGINT}}, 2,
            "\n" + off() + on() + merge_failed_row("interrupted") + posted(),
            rerun_pair(not_merged()), all_four_but("merge"), log_body(outcome="no merge"),
        ),
        (
            {"signal_on": {"merge": signal.SIGINT}}, 0,
            off() + "\n" + merged() + on() + posted() + closing_line(),
            "", all_four(), log_body(),
        ),
        (
            {"signal_on": {"merge": signal.SIGINT, "restore": signal.SIGINT}}, 0,
            off() + "\n" + merged() + "\n" + on() + posted() + closing_line(),
            "", all_four(), log_body(),
        ),
        (
            {"fail_on": ["merge"], "signal_on": {"merge": signal.SIGINT}}, 2,
            off() + "\n" + on() + merge_failed_row() + posted(),
            rerun_pair(not_merged()), all_four_but("merge"), log_body(outcome=merge_failed()),
        ),
    ],
    ids=[
        "the switch off fails", "the merge fails", "the merge answers merged: false", "the merge answers nothing", "the merge answers nothing but landed",
        "the merge answers nothing and the read back is no object", "the merge fails but landed", "the read back fails",
        "the read back is interrupted", "the read back is no object", "the restore fails", "the restore and the merge fail",
        "sigint while switching on", "sigint while switching off", "sigint while merging", "sigint while merging and switching on",
        "sigint while a merge fails",
    ],
)
def test_each_way_the_attempt_ends_is_its_rows_and_the_pair(gh_kwargs, code, out, err, sequence, comment, capsys):
    """MERGE-30, MERGE-34, MERGE-35, MERGE-36, MERGE-37, MERGE-38, MERGE-39, MERGE-41, MERGE-42, MERGE-43, MERGE-45,
    MERGE-50, MERGE-51, MERGE-52, MERGE-144, MERGE-145, MERGE-146: whichever way the attempt ends (a refused or failed
    merge request, 405 or 409 included, and an answer without `merged: true` are read back, and only GitHub's word makes
    it merged; a Ctrl-C held until the gate is on skips only a merge not yet sent), the gate is set back to true or its
    failure is a `not restored` row, each step is a row, the log comment names the outcome, and a merge that landed with
    the gate on and the comment posted ends with the closing line."""
    gh = FakeGh(**gh_kwargs)
    with guarded(signal.SIGINT):
        assert after_the_rows(gh, capsys) == (code, out, err)
    assert (gh.sequence, gh.comments) == (sequence, [comment])


def test_a_merge_answered_during_ctrl_c_needs_no_read_back(capsys):
    """MERGE-146: a merge request that ends with GitHub's answer while Ctrl-C is held is not read back."""
    gh = FakeGh(signal_on={"merge": signal.SIGINT})
    with guarded(signal.SIGINT):
        assert run(gh, capsys)[0] == 0
    after_the_merge = gh.calls[gh.calls.index(merge_request()[0]) + 1 :]
    assert ("api", "repos/acme/widgets/pulls/7") not in after_the_merge


@pytest.mark.parametrize(
    ("gh_kwargs", "out", "err"),
    [
        (
            {"fail_on": ["merge"], "signal_on": {"read back": signal.SIGINT}},
            off() + on() + "\n" + unknown_row(merge_broke()) + posted(),
            unknown_pair(),
        ),
        (
            {"signal_on": {"comment": signal.SIGINT}},
            off() + merged() + on() + "\n" + comment_failed_row("interrupted"),
            merged_comment_pair(),
        ),
    ],
    ids=["the read back", "the log comment"],
)
def test_a_ctrl_c_after_the_switch_on_stops_only_its_step(gh_kwargs, out, err, capsys):
    """MERGE-146, MERGE-147: a Ctrl-C sent once the switch-on has answered is no longer held, so it stops the read back or
    the log comment it meets and nothing else, the handler the hold replaced being back."""
    gh = FakeGh(**gh_kwargs)
    with guarded(signal.SIGINT, instead=signal.default_int_handler):
        assert after_the_rows(gh, capsys) == (2, out, err)


@pytest.mark.parametrize("held", [signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT], ids=["sigterm", "sighup", "sigquit"])
def test_a_signal_that_unwinds_the_door_is_held_until_the_gate_is_on(held, capsys):
    """MERGE-144, MERGE-147: a SIGTERM, SIGHUP or SIGQUIT while the gate is switched on ends neither the run nor the
    gate's row, and the handler the hold replaced is back once the switch-on has answered."""
    gh = FakeGh(signal_on={"restore": held})
    with guarded(held):
        streams = after_the_rows(gh, capsys)
    assert (streams, gh.sequence) == ((0, attempt_rows() + closing_line(), ""), all_four())


def test_a_signal_ignored_when_the_door_starts_stays_ignored(capsys):
    """MERGE-147: a hang-up ignored at the start is no held signal, so the merge goes through, and it is ignored after."""
    gh = FakeGh(signal_on={"gate": signal.SIGHUP})
    with guarded(signal.SIGHUP, instead=signal.SIG_IGN):
        streams = after_the_rows(gh, capsys)
    assert (streams, gh.sequence) == ((0, attempt_rows() + closing_line(), ""), all_four())


def test_an_unexpected_exception_of_the_merge_still_leaves_the_gate_on(capsys):
    """MERGE-34: whatever ends the merge, an exception nobody expected included, the gate is switched on again."""
    gh = FakeGh()

    def breaking(arguments, stdin=None):
        if gh.moment_of(arguments, stdin) == "merge":
            raise ZeroDivisionError
        return gh(arguments, stdin)

    with pytest.raises(ZeroDivisionError):
        drive(breaking)
    assert gh.gate_values == ["false", "true"]


@pytest.mark.parametrize(
    ("gh_kwargs", "out", "err"),
    [
        (
            {"fail_on": ["comment"]},
            off() + merged() + on() + comment_failed_row(),
            merged_comment_pair(),
        ),
        (
            {"interrupt_on": ["comment"]},
            off() + merged() + on() + "\n" + comment_failed_row("interrupted"),
            merged_comment_pair(),
        ),
        (
            {"fail_on": ["restore", "comment"]},
            off() + merged() + restore_failed_row() + comment_failed_row(),
            (
                "error: quality_gate MAY STILL BE OFF on acme/widgets · #7 is merged · no log comment on #7\nnext:\n"
                + restore_line()
                + comment_line(restored=not_restored())
            ),
        ),
    ],
    ids=["it fails", "it is interrupted", "and the restore fails"],
)
def test_a_log_comment_not_posted_is_its_cross_row_and_its_command(gh_kwargs, out, err, capsys):
    """MERGE-37, MERGE-38, MERGE-39, MERGE-41: a log comment not posted is its `✗` row and the pair, with the
    comment's own command alone below `next:`."""
    gh = FakeGh(**gh_kwargs)
    assert after_the_rows(gh, capsys) == (2, out, err)
    (comment_argv,) = [argv for argv, _ in gh.requests if argv[-2:-1] == ("-f",)]
    assert shlex.split(err.splitlines()[-1]) == ["gh", *comment_argv]


def test_the_door_names_the_restore_command_alone_on_its_line_where_the_gate_is_not_on(capsys):
    """MERGE-39, MERGE-151: where the door could not switch the gate on, the gate's step under `next:` is `quality
    restore-gate <owner/repo>`, alone on its line."""
    gh = FakeGh(fail_on=["restore"])
    _, _, err = after_the_rows(gh, capsys)
    assert shlex.split(err.splitlines()[2]) == ["quality", "restore-gate", REPO]


@pytest.mark.parametrize(
    "gh_kwargs", [{"fail_on": ["restore"]}, {"fail_on": ["restore", "merge"]}, {"fail_on": ["restore", "merge", "read back"]}],
    ids=["merged", "read back", "read back fails"],
)
def test_the_gate_row_stands_before_any_further_request(gh_kwargs, capsys):
    """MERGE-40: a gate not switched on is its row before the door makes any further request."""
    gh = FakeGh(**gh_kwargs)
    shown, requests = "", []

    def watching(arguments, stdin=None):
        nonlocal shown
        shown += capsys.readouterr().out
        requests.append((gh.moment_of(arguments, stdin), shown))
        return gh(arguments, stdin)

    drive(watching)
    not_restored = restore_failed_row()
    later = requests[[moment for moment, _ in requests].index("restore") + 1 :]
    assert later[0][1].endswith(not_restored)
    assert all(not_restored in text for _, text in later)


def workflow_reads():
    """The release's reads, which a pull request refused from its own read never makes."""
    return [
        ("api", f"repos/acme/widgets/contents/.github/workflows?ref={MERGE_SHA}"),
        ("api", "-H", "Accept: application/vnd.github.raw", f"repos/acme/widgets/contents/.github/workflows/ci.yml?ref={MERGE_SHA}"),
    ]


@pytest.mark.parametrize("draft", [False, True], ids=["at the first row", "at a stopped row"])
def test_a_stdout_that_refuses_a_row_stops_the_door_before_the_gate_is_touched(draft, capsys, monkeypatch):
    """MERGE-44, PIN-37, PIN-40, PIN-43: a stdout that refuses a row before the attempt stops the door with exit 2, the
    pair and no change, after the release was read at the merge commit; a stopped pull request reads none."""
    gh = FakeGh(draft=draft)
    with open("/dev/full", "w", buffering=1) as full:
        monkeypatch.setattr(sys, "stdout", full)
        code = drive(gh)
    assert (code, capsys.readouterr().err, gh.calls) == (
        2,
        (
            "error: stdout refused a row · nothing changed\n"
            "next: send stdout where it can be written, then run quality merge acme/widgets#7 again\n"
        ),
        [("api", "repos/acme/widgets"), ("api", "repos/acme/widgets/pulls/7"), *([] if draft else workflow_reads())],
    )


def test_a_closed_stdout_takes_the_rows_and_the_attempt_runs(capsys, monkeypatch):
    """STREAM-9: a closed stdout takes the rows and the attempt runs."""
    gh = FakeGh()
    monkeypatch.setattr(sys, "stdout", None)
    code = drive(gh)
    assert (code, capsys.readouterr().err, gh.sequence) == (0, "", all_four())


def test_a_closed_stderr_takes_the_pair_after_the_attempt_and_the_run_keeps_its_exit(capsys, monkeypatch):
    """MERGE-37: a closed stderr takes the pair of a step not done, and the run keeps its exit."""
    monkeypatch.setattr(sys, "stderr", None)
    gh = FakeGh(fail_on=["restore"])
    code = drive(gh)
    assert (code, capsys.readouterr().out, gh.sequence) == (
        2,
        rows_before_the_attempt() + off() + merged() + restore_failed_row() + posted(),
        all_four_but("gate true"),
    )


class RefusingGh(FakeGh):
    """A `FakeGh` that points the descriptor of `stream` at a full device at the first request of `moment`."""

    def __init__(self, moment, stream, **arguments):
        super().__init__(**arguments)
        self.moment, self.stream, self.refusing = moment, stream, False

    def __call__(self, arguments, stdin=None):
        if not self.refusing and self.moment_of(arguments, stdin) == self.moment:
            self.refusing = True
            with open("/dev/full", "wb") as full:
                os.dup2(full.fileno(), self.stream.fileno())
        return super().__call__(arguments, stdin)


@pytest.mark.parametrize(
    ("moment", "gh_kwargs", "code", "written", "err", "sequence"),
    [
        ("gate", {}, 0, "", "", all_four()),
        ("gate", {"fail_on": ["gate"]}, 2, "", rerun_pair(not_merged()), all_four_but("gate false", "merge")),
        ("merge", {}, 0, off(), "", all_four()),
        ("merge", {"signal_on": {"merge": signal.SIGINT}}, 0, off(), "", all_four()),
        ("restore", {}, 0, off() + merged(), "", all_four()),
        (
            "restore", {"fail_on": ["restore"]}, 2, off() + merged(),
            merged_restore_pair(), all_four_but("gate true"),
        ),
        ("read back", {"fail_on": ["merge"], "merge_lands": True}, 0, off() + on(), "", all_four_but("merge")),
        ("comment", {}, 0, off() + merged() + on(), "", all_four()),
        (
            "comment", {"fail_on": ["comment"]}, 2, off() + merged() + on(),
            merged_comment_pair(), all_four_but("comment"),
        ),
    ],
    ids=[
        "at the first row", "off failed", "merged", "at an interrupted line", "on", "at the not-restored row", "the read back", "posted",
        "not posted",
    ],
)
def test_a_stdout_that_refuses_a_row_after_the_rows_leaves_the_attempt_whole(moment, gh_kwargs, code, written, err, sequence, capsys, monkeypatch, tmp_path):
    """MERGE-45: a stdout that refuses a row after the rows takes no further row or closing line, and the steps, the
    pair and the exit stay the run's own."""
    shown = tmp_path / "stdout"
    with shown.open("w", buffering=1) as stream:
        monkeypatch.setattr(sys, "stdout", stream)
        gh = RefusingGh(moment, stream, **gh_kwargs)
        with guarded(signal.SIGINT):
            result = drive(gh)
    actual = (result, shown.read_text(), capsys.readouterr().err, gh.sequence)
    assert actual == (code, rows_before_the_attempt() + written, err, sequence)
