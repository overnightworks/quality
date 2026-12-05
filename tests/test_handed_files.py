"""`quality secrets --files0-from -`: the files a caller hands over are scanned as copies, and a row names a file by its position."""

import json
import os
import resource
import signal
import subprocess
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from quality import deadline, handed_files, scanners
from quality.cli import AreaEvent
from quality.output import SEPARATOR
from quality.report import FindingEvent
from tests.support.door import MODULE_DOOR, PinnedJudging, door_in
from tests.support.scanners import (
    CLEAN_REPORT,
    NOT_INSTALLED,
    directory_runs,
    fake_gitleaks,
    flagging,
    scanning_directory,
    vetting,
)
from tests.support.secrets import (
    FAKE_KEY,
    HOSTILE_FILE,
    PASSWORD_RULE,
    WEAK_PASSWORD_PROBES,
    assert_no_value,
    multi_line_key,
)

SECRETS_WORDS = ("secrets", "--files0-from", "-")
FIX = "      fix: rotate it, then remove it from the file\n"
REFUSED_NEXT = "next: fix what the ✗ rows name, then run quality secrets again\n"
GENERAL_NEXT = "next: fix what the error names, then run quality secrets again\n"
RULE_FACT = "gitleaks rule {} · value not shown"
KEY_LINE = f"aws_access_key_id = {FAKE_KEY}\n"
KIB = 1024


def row(glyph: str, subject: str, event: object, fact: str) -> str:
    """One row as `output.md` shows it: the subject and the event padded, the fact after one space."""
    return f"  {glyph} {subject:<12}  {event!s:<14} {fact}\n"


def found(subject: str, rule: str = "aws-access-token") -> str:
    return row("!", subject, FindingEvent.SECRET, RULE_FACT.format(rule))


def not_checked(subject: str, reason: str) -> str:
    return row("✗", subject, AreaEvent.NOT_CHECKED, reason)


def listed(*names: Path | str) -> bytes:
    """The names as `find -print0` writes them."""
    return b"".join(os.fsencode(name) + b"\0" for name in names)


def plant(folder: Path, files: dict[str, str | bytes]) -> list[Path]:
    """The files written below `folder`, as paths in the order given."""
    paths = []
    for name, content in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode())
        paths.append(path)
    return paths


def assert_no_secret(*streams: str) -> None:
    """Neither the key nor any line of the private key stands in the streams."""
    printed = "".join(streams)
    for value in (FAKE_KEY, *filter(None, multi_line_key().splitlines())):
        assert_no_value(value, printed)


@pytest.fixture(autouse=True)
def scratch_parent(tmp_path_factory, monkeypatch):
    """Where the scratch directory lies, `$TMPDIR`; every run leaves it empty."""
    parent = tmp_path_factory.mktemp("scratch-parent")
    monkeypatch.setenv("TMPDIR", str(parent))
    monkeypatch.setattr(tempfile, "tempdir", None)
    yield parent
    assert list(parent.iterdir()) == []


@pytest.fixture
def work(tmp_path) -> Path:
    """The working directory a run starts in, with nothing in it."""
    folder = tmp_path / "work"
    folder.mkdir()
    return folder


@pytest.fixture
def home(tmp_path) -> Path:
    return tmp_path / "home"


@pytest.fixture
def handing(work, capsys) -> Callable[..., tuple[int, str, str]]:
    """`handing(names, *words, **keywords)` runs `quality secrets --files0-from -` in `work` with `names` on its
    standard input and returns its exit, stdout and stderr."""

    def hand(names: bytes, *words: str, folder: Path = work, **keywords) -> tuple[int, str, str]:
        keywords.setdefault("clock", lambda: 0.0)
        code = door_in(folder, *SECRETS_WORDS, *words, stdin=lambda: names, **keywords)
        printed = capsys.readouterr()
        return code, printed.out, printed.err

    return hand


@pytest.fixture
def reporting(tmp_path_factory) -> Callable[..., str]:
    """`reporting(*leaks, **fields)` is the `on_directory` of a fake that reports each leak (File, StartLine, RuleID) with
    `fields` added to every one, and exits as gitleaks does with leaks."""
    directory = tmp_path_factory.mktemp("reports")

    def write(*leaks: tuple[str, int, str], **fields: str) -> str:
        entries = [{"File": file, "StartLine": line, "RuleID": rule, "Commit": "", "Secret": "REDACTED", **fields} for file, line, rule in leaks]
        report = directory / f"report-{len(list(directory.iterdir()))}.json"
        report.write_text(json.dumps(entries))
        return f"cp '{report}' \"$report\"; exit {scanners.GITLEAKS_LEAKS_FOUND}"

    return write


@pytest.mark.integration
@pytest.mark.scanner
def test_the_keys_in_three_files_are_rows_by_position_and_the_value_stays_in_no_stream_or_file(tmp_path, home, installed_scanners, handing):
    """HANDED-1, HANDED-4, HANDED-5, HANDED-13, HANDED-18: the files named on stdin are scanned with the pinned gitleaks,
    each finding is a row at its file's position and line, and no value is printed or left behind."""
    planted = plant(home, {"aws.txt": KEY_LINE, "private.pem": multi_line_key(), "clean.txt": "nothing here\n"})
    code, out, err = handing(listed(*planted))
    assert (code, out, err) == (1, found("1:1") + found("2:1", "private-key") + FIX + "! 2 findings in 2 files · 1 file clean · <1s\n", "")
    assert_no_secret(out, err)
    for path in (path for path in set(tmp_path.rglob("*")) - set(planted) if path.is_file()):
        assert (FAKE_KEY.encode() in path.read_bytes(), b"PRIVATE KEY" in path.read_bytes()) == (False, False)


@pytest.mark.integration
@pytest.mark.scanner
@pytest.mark.parametrize("folder", ["src", "tests"])
def test_a_handed_python_file_with_a_weak_password_is_red_whatever_folder_it_came_from(home, installed_scanners, handing, folder):
    """HANDED-9, SECRET-39: a copy keeps only its file name, so the weak-password rule judges a handed `.py` file with no tests exemption."""
    (planted,) = plant(home, {f"{folder}/a.py": WEAK_PASSWORD_PROBES["constant named for an admin password"]})
    code, out, err = handing(listed(planted))
    assert (code, out, err) == (1, found("1:1", PASSWORD_RULE) + FIX + "! 1 finding in 1 file · <1s\n", "")


@pytest.mark.integration
@pytest.mark.scanner
def test_a_hostile_file_name_never_reaches_a_stream(home, installed_scanners, handing):
    """HANDED-4: a name that holds the key, an escape, a quote and a bidi override, or a byte that is no UTF-8 and a line
    feed, appears in no stream; its row is its position alone."""
    awkward = os.fsdecode(b"bad-\xff-\nname.txt")
    planted = plant(home, {f"{FAKE_KEY}.txt": KEY_LINE, HOSTILE_FILE: KEY_LINE, awkward: KEY_LINE})
    code, out, err = handing(listed(*planted))
    assert (code, out, err) == (1, found("1:1") + found("2:1") + found("3:1") + FIX + "! 3 findings in 3 files · <1s\n", "")
    assert_no_value(HOSTILE_FILE, out + err)
    assert "bad-" not in out + err
    assert_no_secret(out, err)


@pytest.mark.integration
@pytest.mark.scanner
def test_nothing_a_handed_folder_or_the_working_directory_holds_changes_what_is_found(tmp_path, work, installed_scanners, handing):
    """HANDED-1, HANDED-10: a `.gitleaksignore` or `.gitleaks.toml` in the working directory or in a handed file's
    folder, and `gitleaks:allow` on the line, silence nothing, and a keyed file there that was not handed is not scanned."""
    fingerprints = "\n".join(f"{prefix}{name}:aws-access-token:1" for prefix in ("", f"{handed_files.TREE}/1/", f"{handed_files.TREE}/2/", "1/", "2/") for name in ("a.txt", "b.txt"))
    plant(work, {".gitleaksignore": fingerprints, ".gitleaks.toml": "[allowlist]\npaths = ['''.*''']\n", "unhanded.txt": KEY_LINE})
    first, second = plant(tmp_path / "folders", {"one/a.txt": f"{KEY_LINE.rstrip()}  # gitleaks:allow\n", "two/b.txt": KEY_LINE})
    plant(tmp_path / "folders", {"one/.gitleaksignore": fingerprints, "two/.gitleaksignore": fingerprints})
    code, out, err = handing(listed(first, second))
    assert (code, out, err) == (1, found("1:1") + found("2:1") + FIX + "! 2 findings in 2 files · <1s\n", "")
    assert_no_secret(out, err)


@pytest.mark.integration
@pytest.mark.scanner
def test_a_rule_that_reads_a_name_applies_and_a_rule_that_reads_a_folder_does_not(home, installed_scanners, handing):
    """HANDED-5, HANDED-9, HANDED-20: each copy keeps its file's own name, so a `.p12` is found without a line and a
    keyed image is left out; a key under `.git` or `node_modules` is found, and a file gitleaks reads as an image
    by its content is scanned by its name."""
    planted = plant(
        home,
        {
            "store.p12": "this is a plain text file named like a key store\n",
            "keyed.png": KEY_LINE,
            "x.dat": b"\x89PNG\r\n\x1a\n" + KEY_LINE.encode(),
            "proj/.git/config": KEY_LINE,
            "node_modules/pkg/index.js": KEY_LINE,
        },
    )
    code, out, err = handing(listed(*planted))
    expected = found("1", "pkcs12-file") + found("3:3") + found("4:1") + found("5:1") + FIX + "! 4 findings in 4 files · 1 file clean · <1s\n"
    assert (code, out, err) == (1, expected, "")
    assert_no_secret(out, err)


@pytest.mark.integration
def test_a_file_quality_cannot_copy_is_a_row_with_its_reason_and_nothing_hangs(home, served_scanners, handing):
    """HANDED-6, HANDED-7, HANDED-8, HANDED-14, HANDED-15: a link is never followed, a folder, a named pipe and a missing
    name are not copied, the others are scanned; each is a `✗` row, the run exits 2 with the error and the next step, and
    the link's target is never copied."""
    fake_gitleaks(served_scanners, on_scan=scanning_directory())
    target, clean = plant(home, {"target.txt": KEY_LINE, "clean.txt": "nothing\n"})
    link = home / "link.txt"
    link.symlink_to(target)
    (home / "folder").mkdir()
    os.mkfifo(home / "pipe")
    names = [link, home / "folder", home / "pipe", home / "gone.txt", clean]
    code, out, err = handing(listed(*names))
    assert out == "".join(
        (
            not_checked("1", "a link, never followed"),
            not_checked("2", "not a regular file"),
            not_checked("3", "not a regular file"),
            not_checked("4", "gone"),
        )
    )
    assert (code, err) == (2, f"error: 4 of 5 files could not be checked\n{REFUSED_NEXT}")
    assert_no_secret(out, err)
    (run,) = directory_runs(served_scanners)
    assert run.files == {f"{handed_files.TREE}/5/clean.txt": len("nothing\n")}


@pytest.mark.integration
@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a file with mode 000")
def test_an_unreadable_file_is_a_row_with_its_errno_and_never_its_name(home, served_scanners, handing):
    """HANDED-8: a file quality cannot read is `cannot be read` with its errno name, and its name stays out of the streams."""
    fake_gitleaks(served_scanners, on_scan=scanning_directory())
    (secret_named,) = plant(home, {f"{FAKE_KEY}.txt": KEY_LINE})
    secret_named.chmod(0)
    code, out, err = handing(listed(secret_named))
    assert (code, out, err) == (2, not_checked("1", "cannot be read · EACCES"), f"error: 1 of 1 file could not be checked\n{REFUSED_NEXT}")
    assert_no_secret(out, err)
    assert directory_runs(served_scanners) == []


@pytest.mark.integration
@pytest.mark.skipif(not Path("/proc/self/mem").exists(), reason="reading a file that opens and then fails needs procfs")
def test_a_file_that_opens_and_then_fails_to_read_is_a_row_with_its_errno(home, served_scanners, handing):
    """HANDED-8: a regular file whose read fails after it opened is `cannot be read` with its errno name, and nothing is copied."""
    fake_gitleaks(served_scanners, on_scan=scanning_directory())
    code, out, err = handing(listed(Path("/proc/self/mem")))
    assert (code, out, err) == (2, not_checked("1", "cannot be read · EIO"), f"error: 1 of 1 file could not be checked\n{REFUSED_NEXT}")
    assert directory_runs(served_scanners) == []


@pytest.mark.integration
def test_the_copies_are_batched_by_blocks_and_each_batch_is_deleted_before_the_next(home, served_scanners, handing, monkeypatch):
    """HANDED-7, HANDED-8, HANDED-10, HANDED-21: a file over the cap is not copied, one at the cap fills a batch alone,
    a file counts at least one 4 KiB block, a file that states no size is read to its end, and each batch is judged
    with only its own copies on disk."""
    cap = 16 * KIB
    monkeypatch.setattr(handed_files, "COPY_CAP_BYTES", cap)
    fake_gitleaks(served_scanners, on_scan=scanning_directory())
    planted = plant(home, {"over": b"x" * (cap + 1), "at": b"x" * cap, **{f"small{number}": b"y" for number in range(4)}, "empty": b""})
    code, out, err = handing(listed(*planted, "/proc/self/status"))
    assert (code, out, err) == (2, not_checked("1", "larger than 16 KiB"), f"error: 1 of 8 files could not be checked\n{REFUSED_NEXT}")
    runs = directory_runs(served_scanners)
    positions = [{name.split("/")[1] for name in run.files} for run in runs]
    assert positions == [{"2"}, {"3", "4", "5", "6"}, {"7", "8"}]
    assert [{name.partition("/")[0] for name in (*run.files, *run.folders)} for run in runs] == [{handed_files.TREE}] * 3
    assert runs[2].files[f"{handed_files.TREE}/8/status"] > 0
    assert runs[0].files == {f"{handed_files.TREE}/2/at": cap}


def test_the_cap_is_worded_in_the_unit_it_fills():
    """HANDED-8: a file over the cap is `larger than` the cap in MiB, or in KiB where it is no whole MiB."""
    assert handed_files.NotChecked(1, handed_files.Reason.TOO_LARGE).fact == "larger than 64 MiB"


@pytest.mark.integration
@pytest.mark.parametrize(
    "on_directory",
    [
        pytest.param(("elsewhere/a.txt", 1, "aws-access-token"), id="a file outside the copies"),
        pytest.param((FAKE_KEY, 1, "aws-access-token"), id="a file that is the key"),
        pytest.param((f"{handed_files.TREE}/{FAKE_KEY}/a.txt", 1, "aws-access-token"), id="a position that is the key"),
        pytest.param((f"{handed_files.TREE}/0/a.txt", 1, "aws-access-token"), id="position 0"),
        pytest.param((f"{handed_files.TREE}/3/a.txt", 1, "aws-access-token"), id="the position after the last"),
        pytest.param((f"{handed_files.TREE}/2/a.txt", 1, "aws-access-token"), id="a position that was not copied"),
        pytest.param((f"{handed_files.TREE}/1/a.txt", 1, FAKE_KEY), id="a rule id that is the key"),
        pytest.param((f"{handed_files.TREE}/1/a.txt", 1, "no such rule"), id="a rule id with a space"),
        pytest.param((f"{handed_files.TREE}/1/a.txt", 1, "Aws-Token"), id="a rule id in upper case"),
        pytest.param(f'printf \'[{{"File":"{handed_files.TREE}/1/a.txt"}}\\342\\202\' > "$report"; exit 7', id="a report that is not UTF-8"),
        pytest.param(f'printf \'[{{"File":"{FAKE_KEY}"\' > "$report"; exit 7', id="a report that is no JSON"),
        pytest.param('echo "[]" > "$report"; exit 7', id="exit 7 with no leak"),
        pytest.param(f'printf \'[{{"File":"{handed_files.TREE}/1/a.txt","StartLine":1,"RuleID":"a-rule"}}]\' > "$report"; exit 0', id="exit 0 with a leak"),
        pytest.param(f'echo "aws_access_key_id = {FAKE_KEY}" >&2; exit 3', id="a failing gitleaks with the key on stderr"),
        pytest.param(f'printf \'["{FAKE_KEY}"]\' > "$report"; exit 7', id="a leak that is the key"),
        pytest.param(f'printf \'[{{"File":"{handed_files.TREE}/1/a.txt","StartLine":"{FAKE_KEY}","RuleID":"a-rule"}}]\' > "$report"; exit 7', id="a line that is the key"),
    ],
)
def test_a_report_gitleaks_or_quality_cannot_trust_is_exit_2_with_the_pair_alone(home, served_scanners, handing, reporting, on_directory):
    """HANDED-11, HANDED-12, HANDED-16, HANDED-18: a leak (given as file, line and rule) in a file quality did not copy or
    with a rule id that is not lower-case letters, digits and `-`, and a report that cannot be read, disagrees with
    gitleaks' exit or comes with a failed gitleaks, end the run with the pair alone: no row, no value."""
    script = reporting(on_directory) if isinstance(on_directory, tuple) else on_directory
    fake_gitleaks(served_scanners, on_scan=scanning_directory(script))
    (planted,) = plant(home, {"a.txt": "one\n"})
    code, out, err = handing(listed(planted, home / "gone.txt"))
    assert (code, out) == (2, "")
    assert err.startswith("error: ")
    assert err.endswith(GENERAL_NEXT)
    assert_no_secret(out, err)


@pytest.mark.integration
def test_what_gitleaks_writes_to_its_streams_is_never_echoed_without_v(home, served_scanners, handing):
    """HANDED-18, HANDED-19: without `-v` neither stream of gitleaks reaches the output, and no vet starts."""
    fake_gitleaks(served_scanners, on_scan=vetting(flagging(FAKE_KEY), on_git=scanning_directory(f'echo {FAKE_KEY}; echo {FAKE_KEY} >&2; {CLEAN_REPORT}')))
    (planted,) = plant(home, {"a.txt": "one\n"})
    code, out, err = handing(listed(planted))
    assert (code, out, err) == (0, "✓ clean · 1 file · <1s\n", "")
    assert_no_secret(out, err)
    assert not (served_scanners / "gitleaks.vetted").exists()


@pytest.mark.integration
def test_a_value_in_the_report_beyond_the_three_fields_is_never_read_or_printed(home, served_scanners, handing, reporting):
    """HANDED-11, HANDED-18: with `Secret` and `Match` holding the key, the row prints from `File`, `StartLine` and
    `RuleID` alone."""
    fake_gitleaks(served_scanners, on_scan=scanning_directory(reporting((f"{handed_files.TREE}/1/a.txt", 4, "aws-access-token"), Secret=FAKE_KEY, Match=FAKE_KEY)))
    (planted,) = plant(home, {"a.txt": "one\n"})
    code, out, err = handing(listed(planted))
    assert (code, out, err) == (1, found("1:4") + FIX + "! 1 finding in 1 file · <1s\n", "")
    assert_no_secret(out, err)


@pytest.mark.integration
@pytest.mark.parametrize(
    ("stderr_line", "leaks", "exit_row", "shown"),
    [
        pytest.param(f"aws_access_key_id = {FAKE_KEY}", True, "7 · 1 stderr line withheld · not cleared by gitleaks", False, id="a key on stderr"),
        pytest.param("scanned 1 file", False, "0", True, id="clean stderr"),
    ],
)
def test_verbose_shows_the_exit_and_the_stderr_gitleaks_cleared(home, served_scanners, handing, reporting, stderr_line, leaks, exit_row, shown):
    """HANDED-19: under `-v` each run's exit stands as a row, and its stderr only once gitleaks cleared it."""
    report = reporting((f"{handed_files.TREE}/1/a.txt", 1, "aws-access-token")) if leaks else CLEAN_REPORT
    fake_gitleaks(served_scanners, on_scan=vetting(flagging(FAKE_KEY), on_git=scanning_directory(f'echo "{stderr_line}" >&2; {report}')))
    (planted,) = plant(home, {"a.txt": "one\n"})
    code, out, err = handing(listed(planted), "-v")
    exits = [" ".join(line.split()) for line in out.splitlines() if line.lstrip().startswith("· gitleaks")]
    assert (code, exits, stderr_line in out, err) == (1 if leaks else 0, [f"· gitleaks exited {exit_row}"], shown, "")
    assert_no_secret(out, err)


@pytest.mark.integration
@pytest.mark.parametrize("terminator", [signal.SIGTERM, signal.SIGINT], ids=["SIGTERM", "SIGINT"])
def test_an_interrupt_while_gitleaks_stalls_ends_the_run_and_deletes_every_copy(home, served_scanners, scratch_parent, terminator):
    """HANDED-18: SIGTERM (143) and Ctrl-C (dies by SIGINT, which a shell reads as 130) end a run while gitleaks stalls,
    and the scratch directory goes with every copy."""
    fake_gitleaks(served_scanners, on_scan=scanning_directory("exec sleep 30"))
    (planted,) = plant(home, {"a.txt": KEY_LINE})
    process = subprocess.Popen([*MODULE_DOOR, *SECRETS_WORDS], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=os.environ)
    try:
        process.stdin.write(listed(planted))
        process.stdin.close()
        started = time.monotonic()
        while not list(scratch_parent.glob(f"*/{handed_files.TREE}/1/a.txt")):
            assert time.monotonic() - started < 30, "gitleaks never started"
            time.sleep(0.05)
        process.send_signal(terminator)
        returned = process.wait(timeout=30)
    finally:
        process.kill()
        out, err = process.communicate()
    assert returned == (128 + signal.SIGTERM if terminator == signal.SIGTERM else -signal.SIGINT)
    assert_no_secret(out.decode(), err.decode())


@pytest.mark.integration
def test_a_scan_that_outlasts_the_runs_time_is_the_pair_alone(home, served_scanners, handing, monkeypatch):
    """HANDED-16: gitleaks still running when the run's time ends is stopped, and the run prints the pair alone."""
    monkeypatch.setattr(deadline, "RUN_DEADLINE_SECONDS", 1)
    fake_gitleaks(served_scanners, on_scan=scanning_directory("exec sleep 30"))
    (planted,) = plant(home, {"a.txt": KEY_LINE})
    code, out, err = handing(listed(planted), clock=time.monotonic)
    assert (code, out) == (2, "")
    assert err == f"error: {deadline.RunDeadlineSpent.cut('gitleaks').reason.fact}\n{GENERAL_NEXT}"
    assert_no_secret(out, err)


@pytest.mark.integration
@pytest.mark.parametrize("scanner", ["not installed", "another version"])
def test_a_gitleaks_that_cannot_be_located_is_the_pair_with_the_install_command(home, served_scanners, handing, use_mise, scanner):
    """HANDED-16: gitleaks missing or at another version is exit 2 with the pair alone, naming the command that installs it."""
    if scanner == "not installed":
        use_mise(NOT_INSTALLED)
    if scanner == "another version":
        fake_gitleaks(served_scanners, version="1.0.0")
    assert_install_command_pair(home, handing)


@pytest.mark.integration
def test_a_machine_without_mise_is_the_pair_with_the_install_command(home, handing, path_without_mise):
    """HANDED-16: a machine without mise is exit 2 with the pair alone, naming mise's page and the command that installs it."""
    assert scanners.MISE_INSTALLATION_PAGE in assert_install_command_pair(home, handing)


def assert_install_command_pair(home, handing):
    (planted,) = plant(home, {"a.txt": KEY_LINE})
    code, out, err = handing(listed(planted))
    assert (code, out) == (2, "")
    assert err.startswith("error: ")
    assert scanners.install_command() in err
    assert_no_secret(out, err)
    return err


@pytest.mark.integration
def test_no_name_on_the_input_is_clean_and_asks_for_no_scanner(handing, use_mise):
    """HANDED-17: an empty input prints `✓ clean · 0 files` and locates no scanner."""
    use_mise(NOT_INSTALLED)
    assert handing(b"") == (0, "✓ clean · 0 files · <1s\n", "")


@pytest.mark.integration
def test_the_last_name_may_end_without_a_nul_and_each_file_is_a_position(work, served_scanners, handing):
    """HANDED-2, HANDED-3, HANDED-13: names with no final NUL are read, relative ones from the working directory."""
    fake_gitleaks(served_scanners, on_scan=scanning_directory())
    plant(work, {"a": "one\n", "b": "two\n"})
    assert handing(b"a\0b") == (0, "✓ clean · 2 files · <1s\n", "")
    assert sorted(directory_runs(served_scanners)[0].files) == [f"{handed_files.TREE}/1/a", f"{handed_files.TREE}/2/b"]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("names", "fact"),
    [
        pytest.param(b"a\0\0b\0", f"an empty name stands at position 2{SEPARATOR}nothing checked", id="an empty name between two"),
        pytest.param(b"\0a\0", f"an empty name stands at position 1{SEPARATOR}nothing checked", id="a leading NUL"),
    ],
)
def test_an_empty_name_is_a_wrong_invocation_that_scans_nothing(work, served_scanners, handing, names, fact):
    """HANDED-2: an empty name on the input is a wrong invocation: the pair, exit 2, and no scanner is run."""
    fake_gitleaks(served_scanners, on_scan=scanning_directory())
    plant(work, {"a": "one\n"})
    code, out, err = handing(names)
    assert (code, out) == (2, "")
    assert err == f"error: {fact}\nnext: quality secrets --help\n"
    assert directory_runs(served_scanners) == []


@pytest.mark.integration
@pytest.mark.parametrize("folder", ["repository", "elsewhere"])
def test_a_run_needs_no_repository_and_no_release(served_scanners, handing, build_repo, elsewhere, folder):
    """HANDED-3: any folder serves, inside a repository or not; the installed release judges and no release row stands."""
    fake_gitleaks(served_scanners, on_scan=scanning_directory())
    start = build_repo({"a.txt": "one\n"}) if folder == "repository" else elsewhere
    plant(start, {"b.txt": "two\n"})
    judging = PinnedJudging()
    assert handing(b"b.txt\0", folder=start, judging=judging) == (0, "✓ clean · 1 file · <1s\n", "")
    assert not judging.asked
    assert [run.cwd.parent for run in directory_runs(served_scanners)] == [Path(os.environ["TMPDIR"]).resolve()]


@pytest.mark.integration
def test_findings_stand_first_by_position_line_and_rule_and_the_unchecked_files_after(home, served_scanners, handing, reporting):
    """HANDED-6, HANDED-14: the findings stand in the order of positions, a file's by line and then rule, each leak a row
    with no line where the rule reads only the name; the `✗` rows follow, and the error counts the findings of the others."""
    leaks = [
        (f"{handed_files.TREE}/4/c", 9, "zeta"),
        (f"{handed_files.TREE}/3/b", 5, "z-rule"),
        (f"{handed_files.TREE}/3/b", 5, "a-rule"),
        (f"{handed_files.TREE}/3/b", 1, "m-rule"),
        (f"{handed_files.TREE}/3/b", 0, "name-rule"),
        (f"{handed_files.TREE}/1/a", 2, "a-rule"),
    ]
    fake_gitleaks(served_scanners, on_scan=scanning_directory(reporting(*leaks)))
    a, b, c = plant(home, {"a": "x\n", "b": "x\n", "c": "x\n"})
    code, out, err = handing(listed(a, home / "gone", b, c))
    assert out == "".join(
        (
            found("1:2", "a-rule"),
            found("3", "name-rule"),
            found("3:1", "m-rule"),
            found("3:5", "a-rule"),
            found("3:5", "z-rule"),
            found("4:9", "zeta"),
            FIX,
            not_checked("2", "gone"),
        )
    )
    assert (code, err) == (2, f"error: 1 of 4 files could not be checked · 6 findings in the others\n{REFUSED_NEXT}")


@pytest.mark.integration
def test_gitleaks_judges_one_folder_of_copies_as_the_scratch_directory_with_no_value_in_the_report(home, served_scanners, scratch_parent, handing):
    """HANDED-10, HANDED-11, HANDED-23: gitleaks runs `dir` under quality's config with `--redact`, never trusting a
    `gitleaks:allow`, standing in the scratch directory under `$TMPDIR`, which is also its ignore path, with the folder of
    the batch's copies as its one source."""
    fake_gitleaks(served_scanners, on_scan=scanning_directory())
    (planted,) = plant(home, {"a.txt": KEY_LINE})
    code, out, err = handing(listed(planted))
    assert code == 0
    assert_no_secret(out, err)
    (run,) = directory_runs(served_scanners)
    given = run.arguments

    def after(flag: str) -> str:
        return given[given.index(flag) + 1]

    assert given[0] == "dir"
    assert {"--redact", "--ignore-gitleaks-allow"} <= set(given)
    assert after("--config") == str(scanners.GITLEAKS_CONFIG)
    assert after("--gitleaks-ignore-path") == str(run.cwd)
    assert run.cwd.parent == scratch_parent.resolve()
    assert given[-2:] == ["--", handed_files.TREE]


@pytest.mark.integration
def test_a_batch_that_fails_after_a_batch_that_found_something_prints_no_row(home, served_scanners, handing, monkeypatch):
    """HANDED-16, HANDED-22: rows print only once the last batch is judged; a second batch that writes no report leaves
    stdout empty and the pair alone on stderr, whatever the first found."""
    cap = 16 * KIB
    monkeypatch.setattr(handed_files, "COPY_CAP_BYTES", cap)
    leaking_once = (
        'if [ "$(grep -c "^run$" "$0.runs")" = 1 ]; then\n'
        f'  printf \'[{{"File":"{handed_files.TREE}/1/a","StartLine":1,"RuleID":"a-rule","Commit":"","Secret":"REDACTED"}}]\' > "$report"; exit 7\n'
        "fi\n"
        "exit 7"
    )
    fake_gitleaks(served_scanners, on_scan=scanning_directory(leaking_once))
    first, second = plant(home, {"a": b"x" * cap, "b": b"x" * cap})
    code, out, err = handing(listed(first, second))
    assert (code, out) == (2, "")
    assert err == f"error: gitleaks exited 7 without writing its report\n{GENERAL_NEXT}"
    assert len(directory_runs(served_scanners)) == 2


@pytest.mark.integration
def test_a_copy_that_cannot_be_written_is_a_row_and_leaves_no_partial_file(tmp_path, home, served_scanners, scratch_parent):
    """HANDED-8, HANDED-10, HANDED-18: a write that fails (a file size limit) is `cannot be copied` with its errno name, and
    the partial copy is removed, so the batch of the next file holds that copy alone."""
    fake_gitleaks(served_scanners, on_scan=scanning_directory())
    big, small = plant(home, {"big": b"x" * (3 * 1024 * KIB), "small": b"x" * 10})
    limit = 2 * 1024 * KIB

    def limited() -> None:
        resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))

    done = subprocess.run(
        [*MODULE_DOOR, *SECRETS_WORDS], input=listed(big, small), capture_output=True, env=os.environ, preexec_fn=limited, check=False
    )
    assert (done.returncode, done.stdout.decode()) == (2, not_checked("1", "cannot be copied · EFBIG"))
    assert done.stderr.decode() == f"error: 1 of 2 files could not be checked\n{REFUSED_NEXT}"
    assert [run.files for run in directory_runs(served_scanners)] == [{f"{handed_files.TREE}/2/small": 10}]
