"""CLI parsing, help frames, wrong invocations and dispatch for `quality twins`."""

import json

import pytest

from quality import cli, cli_help, fleet_twins
from quality.fleet_twins_format import TwinsKind

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    ("words", "expected"),
    [
        pytest.param(["twins"], cli_help.TWINS_HELP, id="twins"),
        pytest.param(["twins", "find"], cli_help.TWINS_FIND_HELP, id="twins find"),
        pytest.param(["twins", "diff"], cli_help.TWINS_DIFF_HELP, id="twins diff"),
        pytest.param(["twins", "scan"], cli_help.TWINS_SCAN_HELP, id="twins scan"),
    ],
)
def test_each_twins_help_frame_matches_and_wraps_within_80_columns(capsys, words, expected):
    for flag in ("--help", "-h"):
        with pytest.raises(SystemExit) as stopped:
            cli.main([*words, flag])
        printed = capsys.readouterr()
        assert (stopped.value.code, printed.out, printed.err) == (0, expected, "")
    assert max(len(line) for line in expected.splitlines()) <= 80


@pytest.mark.parametrize(
    ("argv", "expected_err"),
    [
        pytest.param(["twins"], "error: no command · commands: find, diff, scan\nnext: quality twins --help\n", id="no subcommand"),
        pytest.param(["twins", "bogus"], "error: no command bogus · commands: find, diff, scan\nnext: quality twins --help\n", id="unknown subcommand"),
        pytest.param(["twins", "find", "--bogus"], "error: unknown argument · --bogus\nnext: quality twins find --help\n", id="stray option on find"),
        pytest.param(["twins", "diff", "a", "b"], "error: unknown argument · b\nnext: quality twins diff --help\n", id="extra positional on diff"),
        pytest.param(["twins", "scan", "extra"], "error: unknown argument · extra\nnext: quality twins scan --help\n", id="stray positional on scan"),
        pytest.param(["twins", "find"], "error: no query · pass WORDS or --like FILE[:NAME]\nnext: quality twins find --help\n", id="find with neither words nor like"),
        pytest.param(
            ["twins", "find", "cert", "--like", "src/a.py"],
            "error: use either WORDS or --like, not both\nnext: quality twins find --help\n",
            id="find with both words and like",
        ),
        pytest.param(
            ["twins", "find", "--kind", "bogus", "cert"],
            "error: no kind bogus · kinds: all, functions, shapes\nnext: quality twins find --help\n",
            id="invalid kind on find",
        ),
        pytest.param(
            ["twins", "diff", "--kind", "bogus"],
            "error: no kind bogus · kinds: all, functions, shapes\nnext: quality twins diff --help\n",
            id="invalid kind on diff",
        ),
        pytest.param(
            ["twins", "scan", "--kind", "bogus"],
            "error: no kind bogus · kinds: all, functions, shapes\nnext: quality twins scan --help\n",
            id="invalid kind on scan",
        ),
    ],
)
def test_wrong_twins_invocations_refuse_with_exit_2_on_stderr(capsys, argv, expected_err):
    code = cli.main(argv, environment={})
    printed = capsys.readouterr()
    assert (code, printed.out, printed.err) == (2, "", expected_err)


@pytest.mark.parametrize(
    ("argv", "reason_substring"),
    [
        pytest.param(["twins", "find", "--json"], "no query", id="neither words nor like as json"),
        pytest.param(["twins", "find", "--json", "cert", "--like", "src/a.py"], "not both", id="both words and like as json"),
    ],
)
def test_find_refusals_emit_json_on_stdout_when_json_flag_set(capsys, argv, reason_substring):
    code = cli.main(argv, environment={})
    printed = capsys.readouterr()
    payload = json.loads(printed.out)
    assert (code, printed.err, payload["ok"], reason_substring in payload["reason"]) == (2, "", False, True)
    assert payload["next"] == ["quality twins find --help"]


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        pytest.param(["twins", "find", "--offline", "self", "signed", "--json"], ("find", ["self", "signed"], None, None, TwinsKind.ALL, True, True), id="find intermixed"),
        pytest.param(["twins", "find", "--like", "src/a.py:foo", "--kind", "shapes", "-v"], ("find", [], "src/a.py:foo", None, TwinsKind.SHAPES, False, False), id="find like shapes"),
        pytest.param(["twins", "diff", "--offline", "--kind", "functions", "origin/dev"], ("diff", (), None, "origin/dev", TwinsKind.FUNCTIONS, False, True), id="diff with base and kind"),
        pytest.param(["twins", "scan", "--kind", "shapes", "--json"], ("scan", (), None, None, TwinsKind.SHAPES, True, False), id="scan json shapes"),
    ],
)
def test_cli_dispatches_twins_arguments_to_fleet_twins(monkeypatch, argv, expected):
    recorded: list[tuple[object, ...]] = []

    def fake_run(subcommand, *, words=(), like=None, base=None, kind=TwinsKind.ALL, as_json=False, offline=False, **_kwargs):
        recorded.append((subcommand, words, like, base, kind, as_json, offline))
        return 0

    monkeypatch.setattr(fleet_twins, "run_twins", fake_run)
    assert cli.main(argv, environment={}) == 0
    assert recorded == [expected]
