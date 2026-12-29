"""`quality report`: the fleet file, the listing, the streams and the tables of the measured fleet."""

import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

import pytest
import yaml

from quality import __version__, cli, fleet, fleet_ci_time, web
from quality.fleet import (
    REPORT_DEADLINE_SECONDS,
    ReleaseTagsError,
    parse_fleet,
    read_fleet,
    read_release_tags,
)
from quality.output import SEPARATOR
from quality.report import CannotJudge
from tests.support.clones import function as clone_function
from tests.support.fleet import (
    GITHUB_BASE_VARIABLE,
    GITHUB_REDIRECT,
    MATRIX_HEADING,
    RELEASES,
    TEST_OWNER,
    Listing,
    dated,
    row,
    write_fleet,
)
from tests.support.git_repositories import GIT_IDENTITY, build_repo_with_source, git, head_commit, make_repo
from tests.support.source_code import (
    branchy_function,
    long_file,
    long_function,
    minified_bundle,
    typescript_file,
    typescript_function,
)

pytestmark = pytest.mark.integration

WORKFLOWS = Path(__file__).parent.parent / ".github" / "workflows"
HEADER = (
    "| Repo | Commit | Languages | Lines prod / test | test:prod | Functions ≥ 60 prod / test "
    "| CCN \\> 15 prod / test | Clone pairs prod / test | Strict | Note |"
)
# 3 + 5 * 7 + 2 = 40 tokens: `arguments`, `arg`, `ID`, seven `Assign, Name, ID, Name, ID` and two `Pass`
CLONE = clone_function("copied", "value", "local")


def test_a_public_repo_is_one_row_of_commit_lines_ratio_and_debt(fleet_report, public, remotes):
    """FLEET-78, FLEET-80, FLEET-84: a repository is one row of lines, languages and test:prod ratio."""
    name = public("alpha", {"src/app.py": "a = 1\nb = 2\nc = 3\n", "tests/test_app.py": "x = 1\n" * 5})
    code, output = fleet_report(name)
    assert code == 0, output
    assert row(output, "o/alpha") == [
        name, head_commit(remotes / name)[:7], "Python 8", "3 / 5", "1.67", "0 / 0", "0 / 0", "0 / 0", "0 %", ""
    ]


STRICT_CELL = -2
STRICT_TABLE = '[tool.pyright]\ntypeCheckingMode = "strict"\n'
STANDARD_TABLE = '[tool.pyright]\ntypeCheckingMode = "standard"\n'


def python_files(folder: str, count: int) -> dict[str, str]:
    return {f"{folder}/m{number}.py": "" for number in range(count)}


@pytest.mark.parametrize(
    ("files", "cell"),
    [
        ({"pyproject.toml": STRICT_TABLE, "src/a.py": "", "src/b.pyi": ""}, "100 %"),
        ({"pyproject.toml": STRICT_TABLE + 'include = ["src"]\n', **python_files("src", 199), "tools/a.py": ""}, "99 %"),
        ({"src/a.py": "", "src/b.py": ""}, "0 %"),
        ({"pyproject.toml": STRICT_TABLE, "README.md": "# no python\n"}, "—"),
        ({"pyproject.toml": STRICT_TABLE, "nested/pyproject.toml": STRICT_TABLE, "a.py": "", "nested/b.py": ""}, "100 %"),
        ({"pyproject.toml": STANDARD_TABLE, "nested/pyproject.toml": STRICT_TABLE, "a.py": "", "nested/b.py": ""}, "50 %"),
    ],
    ids=[
        "every file strict, stubs included",
        "199 of 200 files is rounded down, the file outside the table counts",
        "no pyright table",
        "no Python file",
        "a file two tables check counts once",
        "one strict table over a file is enough",
    ],
)
def test_the_strict_cell_is_the_share_of_the_python_files_a_table_checks_strictly(fleet_report, public, files, cell):
    """FLEET-179, FLEET-180, FLEET-181: whole percent rounded down of every tracked `.py` and `.pyi` file."""
    code, output = fleet_report(public("typed", files))
    assert code == 0, output
    assert row(output, "o/typed")[STRICT_CELL] == cell


def test_debt_is_counted_from_the_size_rules_thresholds(fleet_report, public):
    """FLEET-86: functions of 60 lines and CCN 16 are debt, one less is not, and a file of any length is none."""
    name = public(
        "edges",
        {
            "src/file_2000.py": long_file(2000),
            "src/function_59.py": long_function(59),
            "src/function_60.py": long_function(60),
            "src/ccn_15.py": branchy_function(15),
            "src/ccn_16.py": branchy_function(16),
            "tests/test_big.py": long_file(2000),
        },
    )
    code, output = fleet_report(name)
    assert code == 0, output
    assert row(output, "o/edges")[5:7] == ["1 / 0", "1 / 0"]


@pytest.mark.parametrize(
    ("path", "lines"),
    [
        ("tests/x.py", "0 / 1"),
        ("test/x.py", "0 / 1"),
        ("src/test_a.py", "0 / 1"),
        ("a_test.py", "0 / 1"),
        ("conftest.py", "0 / 1"),
        ("scripts/test_inventory.py", "0 / 1"),
        ("src/testing.py", "1 / 0"),
        ("src/a.test.ts", "0 / 1"),
        ("e2e/login.spec.ts", "0 / 1"),
        ("src/decision.svelte.test.ts", "0 / 1"),
        ("src/__tests__/x.ts", "0 / 1"),
        ("src/a.spec.mjs", "0 / 1"),
        ("tests/Harness.svelte", "0 / 1"),
        ("test/Panel.vue", "0 / 1"),
        ("frontend/e2e/helpers.ts", "1 / 0"),
        ("src/lib/test-utils/x.ts", "1 / 0"),
        ("src/test_x.ts", "1 / 0"),
        ("src/Card.test.svelte", "1 / 0"),
        ("src/__tests__/Card.svelte", "1 / 0"),
    ],
)
def test_the_file_name_decides_production_or_test(fleet_report, public, path, lines):
    """FLEET-83: a file's name decides production or test by the size rule's name rule, per language."""
    code, output = fleet_report(public("named", {path: "x = 1\n"}))
    assert code == 0, output
    assert row(output, "o/named")[3] == lines


@pytest.mark.parametrize(
    "source", ["a = 1\n\n# note\n", "a = 1\r\n\r\n# note\r\n", "a = 1\r\r# note\r"], ids=["LF", "CRLF", "CR"]
)
def test_blank_and_comment_lines_count_whatever_the_line_ending(fleet_report, public, source):
    """FLEET-78: physical lines, blank and comment lines included, whatever the line ending."""
    code, output = fleet_report(public("endings", {"src/a.py": source}))
    assert code == 0, output
    assert row(output, "o/endings")[3] == "3 / 0"


@pytest.mark.parametrize(
    ("files", "cells"),
    [
        ({"tests/test_a.py": "x = 1\n"}, ["0 / 1", "—", "0 / 0", "0 / 0"]),
        ({"README.md": "# no python\n"}, ["0 / 0", "—", "0 / 0", "0 / 0"]),
    ],
    ids=["tests only", "no Python"],
)
def test_without_production_lines_the_ratio_is_a_dash(fleet_report, public, files, cells):
    """FLEET-77, FLEET-85: a file of no size-rule language adds no line, and no production lines gives a dash."""
    code, output = fleet_report(public("sparse", files))
    assert code == 0, output
    assert row(output, "o/sparse")[3:7] == cells


LANGUAGES_CELL = 2
PYTHON_100 = {"src/app.py": long_file(100), "tests/test_app.py": long_file(20)}


@pytest.mark.parametrize(
    ("files", "cell"),
    [
        ({"src/a.py": long_file(3)}, "Python 3"),
        (
            {
                **PYTHON_100,
                "frontend/src/lib/api/types.ts": typescript_file(1210),
                "frontend/src/Card.svelte": typescript_file(30),
                "frontend/legacy.js": typescript_file(5),
                "scripts/deploy.sh": "echo hi\n" * 400,
                "frontend/app.css": "a { color: red; }\n" * 400,
                "frontend/index.html": "<p>hi</p>\n" * 400,
            },
            "TypeScript 1,210 · Python 120 · Svelte 30 · JavaScript 5",
        ),
        ({"a.vue": long_file(5), "b.svelte": long_file(5), "c.js": long_file(5)}, "JavaScript 5 · Svelte 5 · Vue 5"),
        ({"README.md": "# nothing measured\n", "run.sh": "echo hi\n"}, "—"),
    ],
    ids=[
        "a Python-only repository",
        "each language with production and tests together, largest first, no shell, HTML or stylesheet",
        "equal lines are ordered by name",
        "no measured file",
    ],
)
def test_the_languages_cell_lists_each_measured_language_largest_first(fleet_report, public, files, cell):
    """FLEET-77, FLEET-80, FLEET-81, FLEET-82: each size-rule language with its lines, largest first, ties by name."""
    code, output = fleet_report(public("polyglot", files))
    assert code == 0, output
    assert row(output, "o/polyglot")[LANGUAGES_CELL] == cell


def test_the_lines_columns_and_the_function_columns_count_a_typescript_file_like_a_python_one(fleet_report, public):
    """FLEET-77, FLEET-84, FLEET-86: a 1,210-line .ts counts its lines like a Python file, and its 1,208-line
    function is function debt."""
    files = {"src/api.ts": typescript_function(1208) + typescript_file(2), "tests/api.spec.ts": typescript_file(10)}
    code, output = fleet_report(public("typed", files))
    assert code == 0, output
    assert row(output, "o/typed")[3:7] == ["1,210 / 10", "0.01", "1 / 0", "0 / 0"]


def test_a_minified_bundle_counts_its_one_line_and_nothing_is_said_to_be_skipped(fleet_report, public):
    """FLEET-78, FLEET-80: a minified bundle counts its one line."""
    code, output = fleet_report(public("bundled", {"dist/index.js": minified_bundle()}))
    assert code == 0, output
    cells = row(output, "o/bundled")
    assert (cells[LANGUAGES_CELL], cells[3], cells[5], cells[-1]) == ("JavaScript 1", "1 / 0", "0 / 0", "")
    assert "skip" not in output


@pytest.mark.parametrize(
    ("unparsable", "note"),
    [(("src/broken.py",), "1 file not valid Python"), (("src/broken.py", "src/torn.py"), "2 files not valid Python")],
    ids=["one", "two"],
)
def test_a_file_of_another_language_is_never_not_valid_python(fleet_report, public, unparsable, note):
    """FLEET-90: only an unparsable .py is counted in the note."""
    files = {**dict.fromkeys(unparsable, "def (:\n"), "src/api.ts": typescript_file(3), "src/Card.svelte": "<p>{</p>\n"}
    code, output = fleet_report(public("mixed", files))
    assert code == 0, output
    assert row(output, "o/mixed")[-1] == note


@pytest.mark.parametrize(
    ("source", "reason"),
    [(b"export const a = '\xe9';\n", "not UTF-8"), (b"export const a = " + b"(" * 5_000 + b"1" + b")" * 5_000 + b";\n", "nested too deeply to read")],
    ids=["not-utf-8", "nested-too-deeply"],
)
def test_an_unreadable_script_file_is_counted_beside_the_unparsable_python(fleet_report, public, remotes, source, reason):
    """FLEET-90: the note counts a script file that is not UTF-8 or nested too deeply apart from a .py Python cannot parse."""
    name = public("mixed", {"src/broken.py": "def (:\n", "src/api.ts": ""})
    build_repo_with_source(lambda files: remotes / name, {}, "src/api.ts", source)
    git(remotes / name, "commit", "-q", "-am", "unreadable script")
    code, output = fleet_report(name)
    assert code == 0, output
    assert row(output, "o/mixed")[-1] == f"1 file not valid Python, 1 file {reason}"


def test_an_unparsable_file_is_counted_but_never_named(fleet_report, public):
    """FLEET-89, FLEET-90, FLEET-91: an unparsable .py keeps its lines, and the note counts it without naming it."""
    code, output = fleet_report(public("broken", {"src/secret_name.py": "def (:\n", "src/ok.py": "a = 1\n"}))
    assert code == 0, output
    assert row(output, "o/broken")[3] == "2 / 0"
    assert row(output, "o/broken")[-1] == "1 file not valid Python"
    assert "secret_name" not in output


def test_a_file_name_that_is_not_utf8_is_measured(fleet_report, public):
    """FLEET-79: a tracked .py whose name is not UTF-8 is measured."""
    code, output = fleet_report(public("bytes", {"caf\udce9.py": "a = 1\n"}))
    assert code == 0, output
    assert row(output, "o/bytes")[3] == "1 / 0"


@pytest.mark.parametrize(
    ("git_preamble", "label"),
    [
        pytest.param('case " $* " in *" clone "*) sleep 30;; esac', "cannot judge: cannot clone (", id="a clone that outlasts its bound"),
        pytest.param('case " $* " in *" rev-list "*) exit 1;; esac', "cannot judge: cannot read the cloned commit", id="a clone whose commit git cannot name"),
    ],
)
def test_a_repo_whose_git_fails_is_a_cannot_judge_row_with_no_local_path(fleet_report, public, fake_git, monkeypatch, tmp_path, git_preamble, label):
    """FLEET-95, FLEET-96: a clone git does not finish or a cloned commit git cannot name is a `cannot judge` row without
    a path."""
    monkeypatch.setattr(fleet, "CLONE_TIMEOUT_SECONDS", 1)
    name = public("stuck", {"a.py": "a = 1\n"})
    fake_git(git_preamble)
    code, output = fleet_report(name)
    assert (code, row(output, name)[2].startswith(label), str(tmp_path) in output) == (2, True, False), output


def test_a_repo_that_cannot_be_cloned_names_git_exit_and_no_local_path(fleet_report, public, missing, tmp_path):
    """FLEET-46, FLEET-95, FLEET-96: a repository that cannot be cloned is a row with git's exit code, never a path."""
    code, output = fleet_report(missing)
    assert code == 2, output
    assert row(output, "o/gone")[1:3] == ["—", "cannot judge: cannot clone (git exited 128)"]
    assert str(tmp_path) not in output


def test_one_failing_repo_leaves_every_other_row_complete(fleet_report, public, missing):
    """FLEET-46, FLEET-97: a repository that cannot be cloned leaves every other row complete, and the run exits 2."""
    first = public("first", {"a.py": "a = 1\n"})
    last = public("last", {"tests/test_a.py": "a = 1\n"})
    code, output = fleet_report(first, missing, last)
    assert code == 2, output
    assert [row(output, name)[3] for name in ("o/first", "o/last")] == ["1 / 0", "0 / 1"]
    assert output.index("| o/first |") < output.index("| o/gone |") < output.index("| o/last |")


class AskingForCredentials(BaseHTTPRequestHandler):
    """A git host that answers every request as a private repository does: credentials, please."""

    paths: ClassVar[list[str]] = []
    authorizations: ClassVar[list[str]] = []

    def do_GET(self) -> None:
        type(self).paths.append(self.path)
        if authorization := self.headers.get("Authorization"):
            type(self).authorizations.append(authorization)
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="private"')
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *_: object) -> None:
        """Silent, so the test output carries only the report."""


@pytest.fixture
def private_host(monkeypatch) -> Iterator[None]:
    """`https://github.com/` is served by a local host that asks every caller for credentials."""
    AskingForCredentials.paths = []
    AskingForCredentials.authorizations = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), AskingForCredentials)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv(GITHUB_BASE_VARIABLE, f"http://127.0.0.1:{server.server_port}/")
    try:
        yield
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.fixture
def planted_credentials(tmp_path, monkeypatch) -> Path:
    """Every place git could take a credential from, set up to send one: a helper, an askpass, a `~/.netrc` login and an
    Authorization header in system, global and environment config. Returns the prefix of the files that show one ran."""
    home = tmp_path / "home"
    home.mkdir()
    asked = tmp_path / "asked"
    askpass = home / "askpass"
    askpass.write_text(f"#!/bin/sh\ntouch {asked}-askpass\necho secret\n")
    askpass.chmod(0o755)
    (home / ".gitconfig").write_text(
        f"[credential]\n\thelper = \"!f() {{ touch {asked}-helper; echo username=u; echo password=p; }}; f\"\n"
        "[http]\n\textraHeader = Authorization: Basic global\n"
    )
    (home / ".netrc").write_text("machine 127.0.0.1 login netrc password netrc\n")
    (home / "system.gitconfig").write_text("[http]\n\textraHeader = Authorization: Basic system\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(home / ".gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", str(home / "system.gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "http.extraHeader")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "Authorization: Basic environment")
    monkeypatch.setenv("GIT_ASKPASS", str(askpass))
    monkeypatch.setenv("SSH_ASKPASS", str(askpass))
    return asked


def no_credential_was_used(asked: Path) -> bool:
    return AskingForCredentials.authorizations == [] and not list(asked.parent.glob(f"{asked.name}*"))


def test_no_configured_credential_reaches_a_host_that_asks_for_one(fleet_report, public, private_host, planted_credentials):
    """FLEET-73, FLEET-76, FLEET-94, FLEET-95: a helper, an askpass, a `~/.netrc` login and an Authorization header in
    system, global or environment config are never used, the host sees only the repository's paths, and the repository
    named in the file stays a `cannot judge` row."""
    code, output = fleet_report("overnightworks/edge")
    assert code == 2, output
    assert row(output, "overnightworks/edge")[1:3] == ["—", "cannot judge: cannot clone (git exited 128)"]
    assert AskingForCredentials.paths
    assert all(path.startswith("/overnightworks/edge/") for path in AskingForCredentials.paths)
    assert no_credential_was_used(planted_credentials)


def test_the_release_tags_are_read_without_any_configured_credential(public, private_host, planted_credentials):
    """FLEET-1, FLEET-50, FLEET-76: the tag read at a host that asks for credentials sends none, runs no helper or askpass,
    and is unreadable."""
    with pytest.raises(ReleaseTagsError, match="git exited 128"):
        read_release_tags()
    assert AskingForCredentials.paths
    assert no_credential_was_used(planted_credentials)


def test_only_the_default_branch_tip_is_measured(fleet_report, public, remotes):
    """FLEET-75: the default branch tip is measured; another branch's files do not count."""
    name = public("branches", {"a.py": "a = 1\n"})
    directory = remotes / name
    tip = head_commit(directory)
    git = ["git", "-C", str(directory), *GIT_IDENTITY]
    subprocess.run([*git, "checkout", "-q", "-b", "other"], check=True)
    Path(directory, "b.py").write_text("b = 1\n" * 7)
    subprocess.run([*git, "add", "b.py"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "other"], check=True)
    subprocess.run([*git, "checkout", "-q", "-"], check=True)
    code, output = fleet_report(name)
    assert code == 0, output
    assert row(output, "o/branches")[1:4] == [tip[:7], "Python 1", "1 / 0"]


def git_that_signals(directory: Path, signal_name: str) -> Path:
    """A directory whose `git` serves github.com from the remotes like the `public` fixture, runs the real one, but first
    sends `signal_name` to its caller on `rev-list`.

    The report runs `rev-list` once the clone exists, so the signal arrives while the clone is on disk.
    """
    directory.mkdir()
    fake = directory / "git"
    fake.write_text(
        f'#!/bin/sh\n{GITHUB_REDIRECT}\ncase " $* " in *" rev-list "*) kill -{signal_name} $PPID;; esac\nexec {shlex.quote(shutil.which("git"))} "$@"\n'
    )
    fake.chmod(0o755)
    return directory


def report_signalled(fleet: Path, scratch: Path, fake_git: Path) -> int:
    """The exit status of `quality report` run in `fleet` in its own process, its temporary directories made in `scratch`."""
    environment = {**os.environ, "PATH": f"{fake_git}{os.pathsep}{os.environ['PATH']}", "TMPDIR": str(scratch)}
    program = (
        "import datetime, sys; from quality import cli; from quality.checkout import DatedReleases\n"
        "def unreachable(url, headers, unreadable): raise unreadable(OSError())\n"
        f"sys.exit(cli.main(sys.argv[1:], release_tags=lambda: {dated(RELEASES)!r}, fetch_listing=unreachable))"
    )
    return subprocess.run(
        [sys.executable, "-c", program, "report"],
        cwd=fleet, env=environment, capture_output=True, check=False, timeout=60,
    ).returncode


@pytest.mark.parametrize("outcome", ["measured", "cannot judge"])
def test_no_temporary_clone_outlives_the_run(fleet_report, public, missing, scratch, outcome):
    """FLEET-74: the temporary directory goes after a measured repository and after one that cannot be judged."""
    fleet_report(missing if outcome == "cannot judge" else public("cleaned", {"a.py": "a = 1\n"}))
    assert list(scratch.iterdir()) == []


@pytest.mark.parametrize("stop", [signal.SIGINT, signal.SIGTERM], ids=["Ctrl-C", "SIGTERM"])
def test_no_temporary_clone_outlives_a_stopped_run(public, scratch, tmp_path, stop):
    """FLEET-74: the temporary directory goes when Ctrl-C, a cancelled job or `timeout` stops the run."""
    name = public("cleaned", {"a.py": "a = 1\n"})
    fleet = write_fleet(tmp_path / "fleet", [name])
    status = report_signalled(fleet, scratch, git_that_signals(tmp_path / "bin", stop.name.removeprefix("SIG")))
    assert status in {-stop, 128 + stop}
    assert list(scratch.iterdir()) == []


def test_the_heading_names_date_and_version(fleet_report, public):
    """FLEET-41: the date of the run and the quality version."""
    before = datetime.now(UTC).date()
    _, output = fleet_report(public("dated", {}))
    after = datetime.now(UTC).date()
    heading, blank, header, separator, *_ = output.splitlines()
    match = re.fullmatch(rf"\*\*Fleet report, (\S+), quality {re.escape(__version__)}\*\*", heading)
    assert match, heading
    assert match.group(1) in {before.isoformat(), after.isoformat()}
    assert (blank, header, separator) == ("", HEADER, "|---" * 10 + "|")


def test_the_table_goes_to_stdout_and_identically_to_the_step_summary(fleet_report, public, tmp_path, monkeypatch):
    """FLEET-43: with GITHUB_STEP_SUMMARY the same text is appended there."""
    summary = tmp_path / "summary.md"
    summary.write_text("earlier step\n")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    _, output = fleet_report(public("summed", {"a.py": "a = 1\n"}))
    assert MATRIX_HEADING in output
    assert summary.read_text() == "earlier step\n" + output
    assert not any(line.lstrip().startswith("· fleet") for line in summary.read_text().splitlines())


def test_without_a_step_summary_nothing_is_written(fleet_report, public, tmp_path, monkeypatch):
    """FLEET-43: without GITHUB_STEP_SUMMARY only stdout carries the table."""
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    before = sorted(tmp_path.rglob("*"))
    _, output = fleet_report(public("quiet", {}))
    assert "| o/quiet |" in output
    assert [path for path in sorted(tmp_path.rglob("*")) if path not in before and not {"remotes", "fleet"} & set(path.parts)] == []


@pytest.mark.parametrize(
    ("arguments", "stray"),
    [(["--private", "https://github.com/o/p"], "--private https://github.com/o/p"), (["https://github.com/o/r"], "https://github.com/o/r")],
    ids=["--private", "a path"],
)
def test_a_fleet_given_on_the_command_line_is_a_usage_error(capsys, arguments, stray):
    """FLEET-29, HELP-20: a path or `--private` is a wrong invocation, so no URL reaches git."""
    code = cli.main(["report", *arguments])
    printed = capsys.readouterr()
    assert (code, printed.out, printed.err) == (
        2,
        "",
        f"error: unknown argument{SEPARATOR}{stray}\nnext: quality report --help\n",
    )


def test_the_fleet_file_is_read_from_the_working_directory_by_default(capsys, public, tmp_path, monkeypatch):
    """FLEET-28: `quality report` reads `./quality/fleet.toml` where it runs."""
    monkeypatch.chdir(write_fleet(tmp_path / "checkout", [public("here", {"a.py": "a = 1\n"})]))
    assert cli.main(["report"], release_tags=lambda: dated(RELEASES), fetch_listing=Listing({})) == 0
    assert row(capsys.readouterr().out, "o/here")[3] == "1 / 0"


def test_rows_sort_by_lower_cased_name_in_both_tables_whatever_the_file_order(fleet_report, public):
    """FLEET-34, FLEET-93: both tables sort by lower-cased name whatever the file order; a named row keeps its case."""
    later = public("Zeta", {"a.py": "a = 1\n"}, owner="b")
    earlier = public("alpha", {"a.py": "a = 1\n"}, owner="C")
    first = public("alpha", {"a.py": "a = 1\n"}, owner="a")
    _, output = fleet_report(later, earlier, first)
    for table in (output.partition(MATRIX_HEADING)[0], output.partition(MATRIX_HEADING)[2]):
        assert table.index("| a/alpha |") < table.index("| b/Zeta |") < table.index("| C/alpha |")


def written(content: str | bytes) -> Callable[[Path], None]:
    return lambda path: path.write_bytes(content.encode() if isinstance(content, str) else content)


def a_directory(path: Path) -> None:
    path.mkdir()


def a_dangling_link(path: Path) -> None:
    path.symlink_to("nowhere.toml")


def nothing(_: Path) -> None:
    """No fleet file at all."""


def toml_error(prefix: str) -> str:
    """The fact of a TOML error: its words are tomllib's, so only quality's frame around them is pinned."""
    return rf"{re.escape(prefix)} \(.+\)"


@pytest.mark.parametrize(
    ("arrange", "fact"),
    [
        (nothing, re.escape("quality/fleet.toml is missing")),
        (a_directory, re.escape("quality/fleet.toml is not a file")),
        (a_dangling_link, re.escape("cannot read quality/fleet.toml: it leads to nothing")),
        (written(b"\xff"), re.escape("cannot read quality/fleet.toml: 'utf-8' codec can't decode byte 0xff in position 0: invalid start byte")),
        (written('repositories = ["o/a"'), toml_error("quality/fleet.toml is not valid TOML")),
        (written(f"repositories = {'9' * 5000}"), toml_error("quality/fleet.toml is not valid TOML")),
        (written(f"repositories = {'[' * 5000}{']' * 5000}"), toml_error("quality/fleet.toml is not valid TOML")),
        (written('public = ["o/a"]\n'), re.escape("quality/fleet.toml has a key other than organizations, repositories and exclude: public")),
        (written('repositories = ["o/a"]\nprivate = []\n'), re.escape("quality/fleet.toml has a key other than organizations, repositories and exclude: private")),
        (written('repositories = ["o/a"]\nextra = 1\n'), re.escape("quality/fleet.toml has a key other than organizations, repositories and exclude: extra")),
        (written(""), re.escape("quality/fleet.toml selects no repository")),
        (written('repositories = "o/a"\n'), re.escape("quality/fleet.toml needs repositories as a list of strings")),
        (written("repositories = [1]\n"), re.escape("quality/fleet.toml needs repositories as a list of strings")),
        (written("repositories = []\n"), re.escape("quality/fleet.toml selects no repository")),
        (written("organizations = [1]\n"), re.escape("quality/fleet.toml needs organizations as a list of strings")),
        (written('organizations = ["o"]\nexclude = "o/a"\n'), re.escape("quality/fleet.toml needs exclude as a list of strings")),
        (written('exclude = ["o/a"]\n'), re.escape("quality/fleet.toml selects no repository")),
    ],
    ids=["missing file", "a directory", "a dangling link", "not UTF-8", "invalid TOML", "oversized integer", "nested too deep",
         "public", "private", "unknown key", "no selection", "not a list", "not a string", "empty list",
         "organization not a string", "exclude not a list", "exclude alone"],
)
@pytest.mark.usefixtures("public")
def test_a_fleet_file_that_cannot_be_used_is_the_pair_with_the_shape_to_copy(capsys, tmp_path, monkeypatch, arrange, fact):
    """FLEET-51, FLEET-52, FLEET-53, FLEET-55, FLEET-58: a fleet file that cannot be used is exit 2, the fact naming
    quality/fleet.toml, the file's shape under `next:` and no table."""
    (tmp_path / "quality").mkdir()
    arrange(tmp_path / "quality" / "fleet.toml")
    monkeypatch.chdir(tmp_path)
    code = cli.main(["report"])
    printed = capsys.readouterr()
    assert (code, printed.out) == (2, ""), printed.err
    shape = '\nnext: write it in quality/fleet.toml like this:\n    organizations = ["overnightworks"]\n'
    assert re.fullmatch(f"error: {fact}{re.escape(shape)}", printed.err), printed.err


@pytest.mark.parametrize("entry", ["overnightworks/quality", "O/My.repo_x-1", "a/b", "a-b/...x", "o/.hidden"])
def test_an_owner_slash_name_is_a_fleet_entry(entry):
    """FLEET-56: GitHub's owner and repository name syntax is a fleet entry."""
    assert parse_fleet(f'repositories = ["{entry}"]').repositories == (entry,)


@pytest.mark.parametrize(
    "entry",
    [
        "lonelyword", "a/b/c", "/nameless", "ownerless/", "https://user:hunter2@github.com/o/r", "git@github.com:o/r",
        "ssh://git@github.com/o/r", "--upload-pack=x/y", "o/..", "o/.", "-owner/name", "o/name\\n", "o/na me",
    ],
    ids=["no slash", "two slashes", "empty owner", "empty name", "URL with a password", "scp-like", "ssh", "option",
         "dots only", "single dot", "leading hyphen", "trailing line break", "space"],
)
@pytest.mark.parametrize("key", ["repositories", "exclude"])
def test_an_entry_that_is_no_owner_slash_name_is_named_by_its_place_never_its_text(key, entry):
    """FLEET-56, FLEET-59: a bad entry, a pasted URL with a password included, is named by its place, never by its
    text."""
    with pytest.raises(CannotJudge) as refused:
        parse_fleet(f'organizations = ["o"]\n{key} = ["o/fine", "{entry}"]')
    fact = refused.value.reason.fact
    assert f"{key}[1] is no owner/name" in fact
    assert entry not in fact
    assert "hunter2" not in fact


@pytest.mark.usefixtures("public")
def test_every_entry_problem_of_a_fleet_file_is_named_in_one_exit_2_message(capsys, tmp_path, monkeypatch):
    """FLEET-54, FLEET-56, FLEET-59: two malformed entries and a repeat across case are reported together, by their
    places."""
    monkeypatch.chdir(write_fleet(tmp_path / "fleet", ["o/a", "nope", "O/A", "https://user:hunter2@github.com/o/r"]))
    code = cli.main(["report"])
    printed = capsys.readouterr()
    assert (code, printed.out, printed.err) == (
        2,
        "",
        ("error: quality/fleet.toml repositories[1] is no owner/name · repositories[2] repeats repositories[0]"
        " · repositories[3] is no owner/name\n"
        "next: write it in quality/fleet.toml like this:\n"
        '    organizations = ["overnightworks"]\n'),
    )


def test_the_fleet_lives_once_in_the_fleet_file():
    """FLEET-49: the real fleet file parses into owner/names and the workflow carries no URL."""
    fleet = read_fleet(Path(__file__).parent.parent)
    assert fleet.organizations
    assert "github.com/overnightworks" not in (WORKFLOWS / "report.yml").read_text()


def workflow(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text())


def pinned_actions(document: dict) -> set[str]:
    return {step["uses"] for job in document["jobs"].values() for step in job.get("steps", []) if "uses" in step}


def test_the_workflow_measures_read_only_and_only_publish_writes_pages_and_only_the_watch_writes_issues():
    """FLEET-50, FLEET-111: contents: read for the workflow, the report job's token in the measuring step alone, no
    persisted credentials, pinned actions, timeouts, concurrency; Pages and id-token write in the publish job alone,
    which deploys only from the default branch; issues write in the scanner-releases job alone."""
    report_workflow = workflow("report.yml")
    text = (WORKFLOWS / "report.yml").read_text()
    job, publish = report_workflow["jobs"]["report"], report_workflow["jobs"]["publish"]
    watch = report_workflow["jobs"]["scanner-releases"]
    assert set(report_workflow["jobs"]) == {"report", "publish", "scanner-releases"}
    triggers = report_workflow[True]  # YAML 1.1 reads the key `on` as True
    assert set(triggers) == {"workflow_dispatch", "schedule"}
    assert triggers["schedule"] == [{"cron": "17 5 * * 1"}]
    assert report_workflow["permissions"] == {"contents": "read"}
    assert "permissions" not in job
    assert publish["permissions"] == {"pages": "write", "id-token": "write"}
    assert watch["permissions"] == {"contents": "read", "issues": "write"}
    assert "timeout-minutes" in watch
    watched_checkout, install, watching = watch["steps"]
    assert watched_checkout["with"] == {"persist-credentials": False, "fetch-depth": 0}
    assert install["uses"] == "$/.github/actions/install"
    assert install["with"] == {"from": "checkout"}
    assert watching["env"] == {"GITHUB_TOKEN": "${{ github.token }}"}
    interpreter, script = watching["run"].split()
    assert interpreter == ".venv/bin/python"
    assert (WORKFLOWS.parents[1] / script).is_file()
    assert "secrets." not in text
    carriers = [step["name"] for step in job["steps"] if "GITHUB_TOKEN" in step.get("env", {})]
    assert carriers == ["Measure the fleet"]
    assert "GITHUB_TOKEN" not in str(publish)
    assert job["timeout-minutes"] == 15
    assert "timeout-minutes" in publish
    assert "concurrency" in report_workflow
    checkout = next(step for step in job["steps"] if step.get("uses", "").startswith("actions/checkout@"))
    assert checkout["with"]["persist-credentials"] is False
    assert publish["needs"] == "report"
    assert "github.ref_name == github.event.repository.default_branch" in publish["if"]
    assert publish["environment"]["name"] == "github-pages"
    used = pinned_actions(report_workflow) - {install["uses"]}
    assert {action.split("@")[0] for action in used} == {"actions/checkout", "astral-sh/setup-uv", "actions/upload-pages-artifact", "actions/deploy-pages"}
    assert {action for action in used if action.split("@")[0] in {"actions/checkout", "astral-sh/setup-uv"}} <= pinned_actions(workflow("ci.yml"))
    assert all(re.fullmatch(r"[0-9a-f]{40}", action.split("@")[1]) for action in used)
    pinned_lines = sum(step.get("uses", "").count("@") for each in report_workflow["jobs"].values() for step in each.get("steps", []))
    assert len(re.findall(r"uses: \S+@[0-9a-f]{40} # v\d+\.\d+\.\d+", text)) == pinned_lines
    upload = next(step for step in job["steps"] if step.get("uses", "").startswith("actions/upload-pages-artifact@"))
    measuring = next(step for step in job["steps"] if step["name"] == "Measure the fleet")
    assert re.search(r"quality report --ci-time-json$", measuring["run"].strip())
    assert f"hashFiles('{fleet_ci_time.DOCUMENT_PATH}')" in upload["if"]
    assert fleet_ci_time.DOCUMENT_PATH.parent == Path(upload["with"]["path"])


def test_the_report_job_outlasts_its_setup_deadline_one_request_and_tail():
    """FLEET-127: the job's limit covers its setup, the report's deadline, one request in flight and the tail."""
    setup_allowance, tail_allowance = 60, 90
    job = workflow("report.yml")["jobs"]["report"]
    parts = setup_allowance + REPORT_DEADLINE_SECONDS + web.REQUEST_TIMEOUT_SECONDS + tail_allowance
    assert job["timeout-minutes"] * 60 >= parts


@pytest.mark.parametrize(
    ("files", "pairs"),
    [
        ({"src/one.py": CLONE, "src/two.py": CLONE}, "1 / 0"),
        ({"tests/test_one.py": CLONE, "tests/test_two.py": CLONE}, "0 / 1"),
        ({"src/one.py": CLONE, "tests/test_two.py": CLONE}, "1 / 0"),
    ],
    ids=["two production files", "two test files", "a test copying production"],
)
def test_the_clone_pairs_cell_counts_a_pair_as_test_only_when_both_sides_are_tests(fleet_report, public, files, pairs):
    """FLEET-87, FLEET-88: a function copied between two files is one pair; it is a test pair if both are tests."""
    code, output = fleet_report(public("twins", files))
    assert code == 0, output
    assert row(output, "o/twins")[7] == pairs


def test_a_public_repo_with_an_unreadable_tracked_file_cannot_be_measured(fleet_report, public, remotes, tmp_path):
    """FLEET-95: a tracked symlink to a folder is refused as a read, and the row names the file, never the clone."""
    directory = remotes / TEST_OWNER / "linked"
    directory.mkdir(parents=True)
    os.symlink("docs", directory / "x.py")
    code, output = fleet_report(f"{TEST_OWNER}/{make_repo(directory, {'docs/a.md': 'text\n'}).name}")
    assert code == 2, output
    assert row(output, "o/linked")[1:3] == ["—", "cannot judge: cannot measure (x.py is not a file)"]
    assert str(tmp_path) not in output
