"""`quality restore-gate`: the switch-on of a repository's quality_gate, alone."""

import signal

import pytest

from quality import cli
from tests.support.merge import REPO, FakeGh, gate_request, guarded, restore_line

pytestmark = pytest.mark.integration

ON_ROW = "  ✓ quality_gate  on             acme/widgets\n"
SWITCH_ON = gate_request(REPO, "true")


def restore(gh, capsys, *words):
    """The exit, stdout and stderr of `quality restore-gate` through `cli.main`."""
    code = cli.main(["restore-gate", *words], gh=gh)
    streams = capsys.readouterr()
    return code, streams.out, streams.err


def never_asked(arguments, stdin=None):
    raise AssertionError(f"gh was asked: {arguments}")


@pytest.mark.parametrize("words", [[REPO], ["-v", REPO]], ids=["the repository", "verbose"])
def test_restore_gate_switches_the_gate_on_with_one_request_and_prints_its_row(words, capsys):
    """MERGE-148, MERGE-149: `quality restore-gate <owner/repo>` sends the switch-on request alone, reads no pull request
    and prints the gate's `on` row, exit 0."""
    gh = FakeGh()
    assert restore(gh, capsys, *words) == (0, ON_ROW, "")
    assert gh.requests == [SWITCH_ON]


def test_a_failed_switch_on_is_the_not_restored_row_and_the_command_again_exit_2(capsys):
    """MERGE-149: a request that fails is the `not restored` row and the pair `quality_gate MAY STILL BE OFF`, its `next:`
    the same command alone on its line, exit 2."""
    gh = FakeGh(fail_on=["restore"])
    assert restore(gh, capsys, REPO) == (
        2,
        "  ✗ quality_gate  not restored   restore broke\n",
        "error: quality_gate MAY STILL BE OFF on acme/widgets\nnext:\n" + restore_line(),
    )


def test_a_signal_during_the_switch_on_ends_neither_the_request_nor_the_row(capsys):
    """MERGE-148: the switch-on of `quality restore-gate` holds a SIGTERM until GitHub has answered."""
    gh = FakeGh(signal_on={"restore": signal.SIGTERM})
    with guarded(signal.SIGTERM):
        assert restore(gh, capsys, REPO) == (0, ON_ROW, "")
    assert gh.requests == [SWITCH_ON]


def test_a_ctrl_c_during_a_failed_switch_on_ends_the_line_before_the_not_restored_row(capsys):
    """MERGE-41, MERGE-148: a Ctrl-C held while the switch-on fails leaves the terminal's `^C` line, and the `not restored`
    row stands on a line of its own below it."""
    gh = FakeGh(fail_on=["restore"], signal_on={"restore": signal.SIGINT})
    with guarded(signal.SIGINT):
        assert restore(gh, capsys, REPO) == (
            2,
            "\n  ✗ quality_gate  not restored   restore broke\n",
            "error: quality_gate MAY STILL BE OFF on acme/widgets\nnext:\n" + restore_line(),
        )


@pytest.mark.parametrize(
    ("words", "fact"),
    [([REPO.split("/")[0]], "no repository acme"), ([f"{REPO}#7"], "no repository acme/widgets#7"), ([], "no repository")],
    ids=["an owner", "a pull request", "none"],
)
def test_a_word_that_is_no_repository_is_a_usage_refusal_before_any_request(words, fact, capsys):
    """MERGE-150: a word that is no `<owner>/<repo>`, or none, is the refusal naming the shape and `--help`, exit 2."""
    assert restore(never_asked, capsys, *words) == (
        2, "", f"error: {fact} · a repository reads OWNER/REPO\nnext: quality restore-gate --help\n",
    )


def test_the_restore_gate_help_stands_in_its_frame(capsys):
    """HELP-4: the restore-gate help stands in a frame of its own."""
    with pytest.raises(SystemExit) as stopped:
        cli.main(["restore-gate", "--help"])
    assert (stopped.value.code, capsys.readouterr().out) == (
        0,
        (
            "usage: quality restore-gate OWNER/REPO [-v]\n"
            "\n"
            "Switch a repository's quality_gate on again after a merge that was killed or\n"
            "could not switch it back. It sends the door's switch-on request under the gh\n"
            "login, whatever the property holds, and prints the gate's row.\n"
            "\n"
            "Options:\n"
            "  -v          show the raw scanner output; the command runs no scanner\n"
            "  -h, --help  show this help\n"
            "\n"
            "Exit codes: 0 switched on, 2 could not switch it on, 130 interrupted.\n"
        ),
    )
