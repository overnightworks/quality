import json
import os
import shlex
import signal
import subprocess
import tempfile
import time
import tomllib
from contextlib import contextmanager
from pathlib import Path

import pytest

from quality import config_entries, deadline, layout, scanners
from quality.report import Example, FindingEvent, NoteEvent
from quality.repository import TomlError
from quality.rules import Area, Rule
from tests.support.check import (
    CopyLine,
    DetailLine,
    FixLine,
    NoteLine,
    area_block,
    area_fact,
    area_finding_rows,
    assert_block_prints,
    assert_every_line_starts_with_the_door,
    assert_finding_vocabulary,
    env_row_stands,
    extent_counts,
    heard,
    leading_count,
    refusals,
    rule_findings,
    rule_notes,
)
from tests.support.door import CHECK_WORD, MODULE_DOOR, STAGED_WORDS, check_door, door_in
from tests.support.git_repositories import stage
from tests.support.scanners import (
    OUTPUTS,
    check_exit_2,
    commit,
    fake_gitleaks,
    flagging,
    run_deadline,
    scan,
    serving,
    vetting,
)
from tests.support.secrets import (
    FAKE_KEY,
    HOSTILE_FILE,
    HYBRID_AGE_RULE,
    NAMES_NOT_PASSWORDS,
    OTHER_KEY,
    PASSWORD_RULE,
    PYTHON_PROJECT,
    WEAK_PASSWORD_PROBES,
    allow_config,
    assert_key_found,
    assert_no_value,
    hybrid_age_key,
    hybrid_age_recipient,
    sha256_of,
)

pytestmark = pytest.mark.integration

RECORDED_SECRET = "PLACEHOLDER-SECRET-VALUE"  # the Secret in the recorded gitleaks-finding.json
RECORDED_RULE = "aws-access-token"
RECORDED_FILE = "deploy/config.txt"
RECORDED_LOCATION = f"{RECORDED_FILE}:3"


RECORDED_COMMIT = json.loads((OUTPUTS / "gitleaks-finding.json").read_text(encoding="utf-8"))[0]["Commit"]
GATE_ONLY = '[gate]\nmandatory_jobs = ["checks"]\n'


def recorded_leak_repo(build_repo, served_scanners, config_text: str | None) -> Path:
    repo = build_repo({"quality/config.toml": config_text} if config_text is not None else {})
    fake_gitleaks(served_scanners, on_scan=f'cp {OUTPUTS / "gitleaks-finding.json"} "$report"; exit 7')
    return repo


def allowed_locations(repo: Path) -> list[str]:
    return [note.location for note in rule_notes(repo, Rule.LEAK) if note.event is NoteEvent.ALLOWED]


@pytest.mark.parametrize(
    ("config_text", "code", "found", "allowed"),
    [
        (None, 1, [RECORDED_LOCATION], []),
        (allow_config((RECORDED_RULE, RECORDED_FILE, "another value", "other value")), 1, [RECORDED_LOCATION], []),
        (allow_config((RECORDED_RULE, "src/app.py", RECORDED_SECRET, "other file")), 1, [RECORDED_LOCATION], []),
        (allow_config(("generic-api-key", RECORDED_FILE, RECORDED_SECRET, "other rule")), 1, [RECORDED_LOCATION], []),
        (allow_config((RECORDED_RULE, RECORDED_FILE, RECORDED_SECRET, "test data")), 0, [], [RECORDED_LOCATION]),
    ],
    ids=[
        "no-config-is-red-not-exit-2",
        "another-value-at-the-same-place-is-red",
        "the-value-in-another-file-is-red",
        "the-value-under-another-rule-is-red",
        "allowed-value-is-green-and-a-note",
    ],
)
def test_a_secret_finding_is_allowed_only_by_rule_file_and_value(build_repo, served_scanners, capsys, config_text, code, found, allowed):
    """SECRET-4, SECRET-16, SECRET-19, SECRET-20: a finding is allowed only when rule, file and the hash of
    its value match one entry; no config, another value, another file or another rule leaves it red."""
    repo = recorded_leak_repo(build_repo, served_scanners, config_text)
    exit_code = check_door(repo)
    assert exit_code == code
    assert [finding.location for finding in rule_findings(repo, Rule.LEAK)] == found
    assert allowed_locations(repo) == allowed
    assert RECORDED_SECRET not in heard(capsys)


def test_a_recorded_leak_is_one_secret_finding_naming_its_rule_and_commit_and_never_its_value(build_repo, served_scanners):
    """ROW-24: the finding carries the secret event, a fact with the rule and the commit's first eight characters."""
    (finding,) = rule_findings(recorded_leak_repo(build_repo, served_scanners, None), Rule.LEAK)
    assert finding.event is FindingEvent.SECRET
    assert (RECORDED_RULE in finding.fact, RECORDED_COMMIT[:8] in finding.fact) == (True, True)
    assert RECORDED_SECRET not in repr(finding)
    assert_finding_vocabulary(finding)


@pytest.mark.parametrize(("start_line", "printed"), [(0, RECORDED_FILE), (3, RECORDED_LOCATION)], ids=["name-only-rule", "line-3"])
def test_a_leak_prints_its_line_unless_the_line_is_0(build_repo, served_scanners, edited_report, start_line, printed):
    """SECRET-29: a leak whose line is 0, as a rule that reads only a file's name reports, has no line; any other line stays."""
    leak = recorded_leak_with(edited_report, StartLine=start_line)
    fake_gitleaks(served_scanners, on_scan=f"cp '{leak}' \"$report\"; exit {scanners.GITLEAKS_LEAKS_FOUND}")
    (finding,) = rule_findings(build_repo({}), Rule.LEAK)
    assert finding.location == printed


def test_the_entry_to_copy_is_lines_that_read_as_one_allowance_once_a_reason_is_added(build_repo, served_scanners):
    """LENGTH-15, ROW-26: the fix is an example, not a sentence; its lines are TOML that holds one secrets allowance."""
    (finding,) = rule_findings(recorded_leak_repo(build_repo, served_scanners, None), Rule.LEAK)
    assert isinstance(finding.fix, Example)
    entries = tomllib.loads("\n".join(finding.fix.lines))["secrets"]["allow"]
    assert len(entries) == 1


@pytest.mark.scanner
def test_one_value_on_two_lines_is_two_rows_and_one_fix(build_repo, installed_scanners, capsys):
    """ROW-3: one value on two lines of one file is two rows under one `fix:` and one entry."""
    repo = build_repo({"config.txt": f"aws_access_key_id = {FAKE_KEY}\nsecond = {FAKE_KEY}\n"})
    assert scan(repo, Area.SECRETS) == 1
    block = area_block(capsys.readouterr().out, "secrets")
    findings = rule_findings(repo, Rule.LEAK)
    assert_block_prints(block, findings, rule_notes(repo, Rule.LEAK))
    assert len(findings) == 2
    assert sum(isinstance(line, FixLine) for line in block) == 1
    assert sum(isinstance(line, CopyLine) for line in block) == len(findings[0].fix.lines)


@pytest.mark.parametrize(
    "entry", ['""', "{ fingerprint = \"x\" }", '{ fingerprint = "x", reason = "reason" }', '"x"'],
    ids=["empty", "no-reason", "fingerprint-form", "bare-string"],
)
def test_an_invalid_allow_entry_is_exit_2(build_repo, capsys, entry):
    """SECRET-24: an allow entry in the fingerprint form is exit 2, and so is any entry that is not a rule, file, hash
    and reason."""
    config = f'[gate]\nmandatory_jobs = ["checks"]\n[secrets]\nallow = [{entry}]\n'
    assert "[secrets] allow entry" in check_exit_2(build_repo({"quality/config.toml": config}), capsys)


@pytest.mark.parametrize(
    "report",
    ['[{"File": "a", "StartLine": 1, "RuleID": "r", "Commit": "c"}]',
     '[{"File": "a", "StartLine": 1, "RuleID": "r", "Commit": "c", "Secret": 5}]'],
    ids=["no-secret", "secret-not-a-string"],
)
def test_a_report_entry_without_a_string_secret_is_exit_2(build_repo, served_scanners, capsys, report):
    """A leak report entry whose Secret is missing or not a string is exit 2, never clean."""
    fake_gitleaks(served_scanners, on_scan=f"echo '{report}' > \"$report\"; exit 7")
    check_exit_2(build_repo({}), capsys)


def test_the_scan_passes_the_gates_own_config(build_repo, served_scanners):
    """SECRET-3: gitleaks is told to use quality's config, not the repository's."""
    fake_gitleaks(served_scanners, on_scan='echo "[]" > "$report"; exit 0')
    repo = build_repo({".gitleaks.toml": "[allowlist]\n"})
    scanners.scan_secrets(repo, {}, layout.test_import_candidates, run_deadline())
    given = (served_scanners / "gitleaks.arguments").read_text().split()
    assert given[given.index("--config") + 1] == str(scanners.GITLEAKS_CONFIG)


@pytest.mark.scanner
def test_a_repository_config_and_ignore_file_do_not_silence_the_scan(build_repo, installed_scanners, capsys):
    """SECRET-3: a committed .gitleaks.toml, a .gitleaksignore holding the real fingerprint and gitleaks:allow have no
    effect."""
    repo = build_repo({"config.txt": f"aws_access_key_id = {FAKE_KEY}  # gitleaks:allow\n"})
    first_commit = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    (repo / ".gitleaks.toml").write_text('[extend]\nuseDefault = true\n[allowlist]\npaths = [\'\'\'config.txt\'\'\']\n')
    (repo / ".gitleaksignore").write_text(f"{first_commit}:config.txt:aws-access-token:1\n")
    commit(repo, "try to silence the scan")
    assert_key_found(repo, capsys)


def allow_fake_key(repo: Path, file: str = "config.txt") -> None:
    (repo / "quality").mkdir(exist_ok=True)
    (repo / "quality" / "config.toml").write_text(allow_config(("aws-access-token", file, FAKE_KEY, "test key")))
    commit(repo, "allow the fixture key")


@pytest.mark.scanner
def test_an_allowed_value_stays_green_at_a_shifted_line_and_across_commits(build_repo, installed_scanners, capsys):
    """SECRET-8, SECRET-18, SECRET-26: an entry holding the hash of the key allows it at line 1, at a later line and in
    every commit that holds it, each as an allowed row."""
    repo = build_repo({"docs/config.txt": f"aws_access_key_id = {FAKE_KEY}\n"})
    (repo / "docs/config.txt").write_text("removed\n")
    commit(repo, "remove the key")
    (repo / "docs/config.txt").write_text(f"# one\n# two\n# three\naws_access_key_id = {FAKE_KEY}\n")
    commit(repo, "key again, three lines further down")
    allow_fake_key(repo, "docs/config.txt")
    assert scan(repo, Area.SECRETS) == 0
    printed = capsys.readouterr().out
    allowed = [note.location for note in rule_notes(repo, Rule.LEAK) if note.event is NoteEvent.ALLOWED]
    assert sorted(allowed) == ["docs/config.txt:1", "docs/config.txt:4"]
    assert extent_counts(area_fact(printed, "secrets"))[-1] == len(allowed)


@pytest.mark.scanner
@pytest.mark.parametrize(
    ("write", "placed"),
    [
        (lambda repo: (repo / "config.txt").write_text("aws_access_key_id = " + OTHER_KEY + "\n"), "config.txt:1"),
        (lambda repo: (repo / "src.txt").write_text(f"aws_access_key_id = {FAKE_KEY}\n"), "src.txt:1"),
    ],
    ids=["another-value-at-the-same-place", "the-value-in-another-file"],
)
def test_an_allowance_never_spreads_to_another_value_or_file(build_repo, installed_scanners, capsys, write, placed):
    """SECRET-19, SECRET-20: the allowed value stays allowed only in its file; another value in its place is red."""
    repo = build_repo({"config.txt": f"aws_access_key_id = {FAKE_KEY}\n"})
    allow_fake_key(repo)
    write(repo)
    commit(repo, "a second leak")
    assert scan(repo, Area.SECRETS) == 1
    assert [finding.location for finding in rule_findings(repo, Rule.LEAK)] == [placed]
    assert FAKE_KEY not in heard(capsys)


@pytest.mark.scanner
def test_a_key_on_an_allowance_line_of_the_config_stays_red(build_repo, installed_scanners, capsys):
    """A real key on the same line as an allowance in quality/config.toml is still found: that file has no exemption."""
    line = f'# {FAKE_KEY} secret_sha256 = "{sha256_of(FAKE_KEY)}"\n'
    repo = build_repo({"quality/config.toml": allow_config() + line})
    assert scan(repo, Area.SECRETS) == 1
    assert [finding.path for finding in rule_findings(repo, Rule.LEAK)] == [config_entries.CONFIG_PATH]
    assert FAKE_KEY not in heard(capsys)


@pytest.mark.scanner
def test_a_repository_without_quality_config_is_scanned_and_its_key_is_red(build_repo, installed_scanners, capsys):
    """SECRET-4: no quality/config.toml means no allowances, and the scan still judges."""
    repo = build_repo({"config.txt": f"aws_access_key_id = {FAKE_KEY}\n"})
    assert not (repo / "quality").exists()
    assert scan(repo, Area.SECRETS) == 1
    assert [finding.location for finding in rule_findings(repo, Rule.LEAK)] == ["config.txt:1"]
    assert FAKE_KEY not in heard(capsys)


FAILING_REPORTS = {
    "gitleaks-fails": f'printf \'[{{"Secret":"{FAKE_KEY}"}}]\' > "$report"; exit 1',
    "gitleaks-stalls": f'printf \'[{{"Secret":"{FAKE_KEY}"}}]\' > "$report"; exec sleep 30',
    "parsing-raises": f'printf \'[{{"Secret":"{FAKE_KEY}"}}]\' > "$report"; exit 7',
    "report-not-utf8": f'printf \'[{{"Secret":"{FAKE_KEY}"}}]\\342\\202\' > "$report"; exit 7',
    "stderr-without-report": f'echo "aws_access_key_id = {FAKE_KEY}" >&2; exit 3',
    "stderr-beside-a-report": f'printf \'[{{"Secret":"{FAKE_KEY}"}}]\' > "$report"; echo "aws_access_key_id = {FAKE_KEY}" >&2; exit 3',
}


def leak_scan_words(words: tuple[str, ...], repo: Path) -> list[str]:
    """The words of a command that scans `repo` for secrets; the staged one gets a staged copy of the key to find."""
    if words == STAGED_WORDS:
        stage(repo, {"staged.txt": f"aws_access_key_id = {FAKE_KEY}\n"})
    return list(words)


SECRET_COMMANDS = [pytest.param((CHECK_WORD,), id="check"), pytest.param(STAGED_WORDS, id="staged")]


@pytest.fixture
def scratch_parent(tmp_path):
    parent = tmp_path / "scratch-parent"
    parent.mkdir()
    return parent


@pytest.mark.scanner
@pytest.mark.parametrize("words", SECRET_COMMANDS)
@pytest.mark.parametrize("failure", ["none", *FAILING_REPORTS])
def test_the_key_reaches_no_output_and_no_file_and_the_scratch_directory_is_gone(
    keyed_repo, installed_scanners, use_mise, tmp_path, scratch_parent, monkeypatch, capsys, failure, words
):
    """SECRET-9, SECRET-10: after a normal run, a gitleaks failure, a stall and a parse error nothing holds the key and
    the scratch directory is gone. The whole door runs: no area of a full check may print the key."""
    monkeypatch.setattr(tempfile, "tempdir", str(scratch_parent))
    if failure == "gitleaks-stalls":
        monkeypatch.setattr(deadline, "RUN_DEADLINE_SECONDS", 1)
    if failure != "none":
        failing = tmp_path / "failing"
        failing.mkdir()
        fake_gitleaks(failing, on_scan=FAILING_REPORTS[failure])
        use_mise(serving(failing))
    exit_code = door_in(keyed_repo, *leak_scan_words(words, keyed_repo))
    assert exit_code == (1 if failure == "none" else 2)
    heard = capsys.readouterr()
    assert FAKE_KEY not in heard.out + heard.err
    assert list(scratch_parent.iterdir()) == []


@contextmanager
def scan_holding_report(repo, scanners, scratch_parent, words, launcher=()):
    """A scan of `repo` stopped while gitleaks holds its report in a scratch directory below `scratch_parent`, ended
    with the process on exit."""
    fake_gitleaks(scanners, on_scan=FAILING_REPORTS["gitleaks-stalls"])
    argv = [*launcher, *MODULE_DOOR, *leak_scan_words(words, repo)]
    scanner = subprocess.Popen(argv, cwd=repo, env=os.environ | {"TMPDIR": str(scratch_parent)}, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        deadline = time.monotonic() + 30
        while not list(scratch_parent.glob("*/report.json")):
            assert time.monotonic() < deadline, "gitleaks never wrote its report"
            time.sleep(0.05)
        yield scanner
    finally:
        scanner.kill()
        scanner.communicate()


@pytest.mark.parametrize("words", SECRET_COMMANDS)
@pytest.mark.parametrize("caught", [signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT], ids=lambda caught: caught.name)
def test_a_catchable_termination_mid_scan_leaves_no_scratch_directory(keyed_repo, served_scanners, scratch_parent, words, caught):
    """SECRET-9, SECRET-30: a SIGTERM, SIGHUP or SIGQUIT while gitleaks holds the unredacted report deletes the scratch
    directory and ends the scan with 128 plus the signal."""
    with scan_holding_report(keyed_repo, served_scanners, scratch_parent, words) as scanner:
        scanner.send_signal(caught)
        assert scanner.wait(timeout=30) == 128 + caught
    assert list(scratch_parent.iterdir()) == []


def children_of(parent_pid: int) -> list[int]:
    listed = subprocess.run(["pgrep", "-P", str(parent_pid)], capture_output=True, text=True, check=False)
    return [int(pid) for pid in listed.stdout.split()]


@pytest.mark.parametrize("words", SECRET_COMMANDS)
@pytest.mark.parametrize(
    ("first", "second"),
    [(signal.SIGTERM, signal.SIGHUP), (signal.SIGHUP, signal.SIGTERM), (signal.SIGQUIT, signal.SIGHUP)],
    ids=lambda caught: caught.name,
)
def test_two_catchable_terminations_in_a_burst_leave_no_scratch_directory_and_no_gitleaks(
    keyed_repo, served_scanners, scratch_parent, words, first, second
):
    """SECRET-30: a second unwound signal arriving while the first unwinds does not abort the removal of the scratch
    directory or the kill of gitleaks' process group. The exit is 128 plus a signal handled, or the second signal's own
    default action when it lands after the unwind finished and the handlers are back."""
    with scan_holding_report(keyed_repo, served_scanners, scratch_parent, words) as scanner:
        gitleaks_groups = children_of(scanner.pid)
        assert gitleaks_groups
        scanner.send_signal(first)
        scanner.send_signal(second)
        assert scanner.wait(timeout=30) in {128 + first, 128 + second, -second}
    assert list(scratch_parent.iterdir()) == []
    for group in gitleaks_groups:
        with pytest.raises(ProcessLookupError):
            os.killpg(group, 0)


def test_a_hangup_ignored_at_start_does_not_end_the_scan(keyed_repo, served_scanners, scratch_parent):
    """SECRET-31: a scan started with SIGHUP ignored, as under `nohup`, outlives a hangup; its SIGTERM still unwinds."""
    with scan_holding_report(keyed_repo, served_scanners, scratch_parent, (CHECK_WORD,), launcher=["nohup"]) as scanner:
        scanner.send_signal(signal.SIGHUP)
        with pytest.raises(subprocess.TimeoutExpired):
            scanner.wait(timeout=1)
        scanner.send_signal(signal.SIGTERM)
        assert scanner.wait(timeout=30) == 128 + signal.SIGTERM
    assert list(scratch_parent.iterdir()) == []


STALE_FILE = "no\x1bthere.txt"


@pytest.mark.scanner
def test_an_allowance_no_finding_used_is_one_unused_note_at_the_config(build_repo, installed_scanners, capsys):
    """SECRET-27: an entry that matches nothing is one unused row at the config, naming its rule and file."""
    repo = build_repo({"quality/config.toml": allow_config(("aws-access-token", "no\\u001bthere.txt", FAKE_KEY, "stale entry"))})
    code = door_in(repo, CHECK_WORD, Area.SECRETS)
    streams = capsys.readouterr()
    printed = streams.out
    notes = rule_notes(repo, Rule.LEAK)
    block = area_block(printed, Area.SECRETS)
    (note,) = notes
    assert (code, note.event, note.path) == (0, NoteEvent.UNUSED, config_entries.CONFIG_PATH)
    assert ("aws-access-token" in note.fact, STALE_FILE in note.fact) == (True, True)
    assert_block_prints(block, [], notes)
    assert FAKE_KEY not in streams.out + streams.err
    assert_every_line_starts_with_the_door(printed.splitlines())


@pytest.mark.scanner
@pytest.mark.parametrize("name", ["docs/config.txt", f"docs/{HOSTILE_FILE}"], ids=["plain-path", "esc-quote-and-bidi-path"])
def test_the_printed_entry_with_a_reason_allows_exactly_that_finding(build_repo, installed_scanners, capsys, name):
    """LENGTH-15: the lines under `fix:`, with a reason added and committed, turn the finding into one allowed
    row."""
    repo = build_repo({name: f"aws_access_key_id = {FAKE_KEY}\n", config_entries.CONFIG_PATH: GATE_ONLY})
    assert scan(repo, Area.SECRETS) == 1
    first = capsys.readouterr()
    (finding,) = rule_findings(repo, Rule.LEAK)
    entry = [line.copy for line in area_block(first.out, "secrets") if isinstance(line, CopyLine)]
    with (repo / config_entries.CONFIG_PATH).open("a", encoding="utf-8") as allowing:
        allowing.write("\n".join(entry) + '\nreason = "scenario reason"\n')
    commit(repo, "allow what the door printed")
    assert scan(repo, Area.SECRETS) == 0
    second = capsys.readouterr()
    assert (rule_findings(repo, Rule.LEAK), allowed_locations(repo)) == ([], [finding.location])
    assert FAKE_KEY not in first.out + first.err + second.out + second.err


@pytest.mark.scanner
def test_the_clean_secrets_row_counts_the_commits_the_scenario_made(build_repo, installed_scanners, capsys):
    """ROW-37: one commit reads as one."""
    assert scan(build_repo({"docs/notes.txt": "nothing here\n"}), Area.SECRETS) == 0
    assert leading_count(area_fact(capsys.readouterr().out, "secrets")) == 1


@pytest.mark.scanner
def test_the_clean_secrets_row_counts_every_commit_and_every_allowed_leak(build_repo, installed_scanners, capsys):
    """ROW-42, ROW-37: three commits with a key removed in the second; the clean row counts them and ends with the allowed
    count."""
    repo = build_repo({"docs/config.txt": f"aws_access_key_id = {FAKE_KEY}\n"})
    (repo / "docs/config.txt").write_text("removed\n")
    commit(repo, "remove the key")
    allow_fake_key(repo, "docs/config.txt")
    assert scan(repo, Area.SECRETS) == 0
    counts = extent_counts(area_fact(capsys.readouterr().out, "secrets"))
    assert (counts[0], counts[-1]) == (3, len(allowed_locations(repo)))


@pytest.mark.scanner
def test_nothing_about_secrets_prints_before_the_area_rows(build_repo, installed_scanners, capsys):
    """ROW-42, SECRET-26, SECRET-27: an allowed row with its rule and reason, an unused row and a red key print as rows
    under the secrets row, none before the first area row of the whole door."""
    entries = (("aws-access-token", "config.txt", FAKE_KEY, "test key"), ("aws-access-token", "nothere.txt", FAKE_KEY, "stale entry"))
    repo = build_repo({
        "config.txt": f"aws_access_key_id = {FAKE_KEY}\n", "other.txt": f"aws_access_key_id = {OTHER_KEY}\n",
        config_entries.CONFIG_PATH: allow_config(*entries),
    })
    assert check_door(repo) == 1
    streams = capsys.readouterr()
    lines = streams.out.splitlines()
    printed = streams.out + streams.err
    assert [key in printed for key in (FAKE_KEY, OTHER_KEY)] == [False, False]
    prelude = lines[:next(number for number, line in enumerate(lines) if line.split()[1:2] == ["files"])]
    assert [line for line in prelude if line.lstrip().startswith(Rule.LEAK)] == []
    found, notes = rule_findings(repo, Rule.LEAK), rule_notes(repo, Rule.LEAK)
    assert ([finding.location for finding in found], [note.event for note in notes]) == (["other.txt:1"], [NoteEvent.ALLOWED, NoteEvent.UNUSED])
    allowed = notes[0]
    assert ("aws-access-token" in allowed.fact, "test key" in allowed.fact) == (True, True)
    assert_block_prints(area_block("\n".join(lines), "secrets"), found, notes)


@pytest.mark.parametrize(
    "answer", ["echo 'fatal: refused' >&2; exit 1", "echo many; exit 0"], ids=["git-fails", "git-prints-no-number"]
)
def test_a_commit_count_git_cannot_give_refuses_the_secret_rule_alone(build_repo, served_scanners, fake_git, capsys, answer):
    """SECRET-25: a commit count git cannot give refuses the secret rule alone and the other rows stand."""
    repo = build_repo({".env": "KEY=1\n"})
    fake_git(f'case "$*" in *rev-list*--count*) {answer};; esac')
    out = check_exit_2(repo, capsys)
    assert set(refusals(repo)) == {Rule.LEAK}
    assert env_row_stands(out)


def assert_no_value_or_summary(value: str, printed: str, summary: Path) -> None:
    """Neither `value` nor its escaped form stands in `printed`, and no step summary was written."""
    assert_no_value(value, printed)
    assert not summary.exists()


def gitleaks_exit_rows(printed: str) -> list[tuple[str, str]]:
    """Each `check` exit row under the secrets row, as its scanner and fact."""
    return [(line.location, line.row.fact) for line in area_block(printed, Area.SECRETS) if isinstance(line, NoteLine) and line.row.event is NoteEvent.EXITED]


def recorded_leak_with(edited_report, **fields: object) -> Path:
    """The recorded gitleaks report with these fields of its one leak set."""
    return edited_report("gitleaks-finding.json", lambda report: report[0].update(fields))


def leak_with_stderr(report: Path, *lines: str) -> str:
    """Shell for a gitleaks scan that reports the leak in `report`, writes `lines` to stderr and exits with leaks found."""
    return f"cp '{report}' \"$report\"; printf '%s\\n' {shlex.join(lines)} >&2; exit {scanners.GITLEAKS_LEAKS_FOUND}"


@pytest.mark.parametrize(
    ("id_", "allowed", "expected", "vetted"),
    [
        ("a finding", False, (1, "7 · 2 stderr lines withheld · not cleared by gitleaks"), True),
        ("an allowed finding", True, (0, "7 · 2 stderr lines withheld · not cleared by gitleaks"), True),
        ("gitleaks failing with stderr", False, (2, "3 · 1 stderr line withheld · a failing gitleaks is never quoted"), False),
        ("gitleaks failing silently", False, (2, "3"), False),
        ("stderr beside a report", False, (2, "3 · 1 stderr line withheld · a failing gitleaks is never quoted"), False),
        ("a report that is not UTF-8", False, (2, "7"), False),
        ("a report that is no JSON", False, (2, "7"), False),
        ("the value on gitleaks' stdout", False, (0, "0"), False),
        ("a value in a commit message", False, (1, "7"), False),
    ],
)
def test_a_planted_value_reaches_no_stream_of_a_verbose_run(
    build_repo, served_scanners, edited_report, summary, capsys, id_, allowed, expected, vetted
):
    """The row's cases under `-v`: the value stands in no stream and no summary, and gitleaks' own row stands with its exit."""
    leak = recorded_leak_with(edited_report, Secret=FAKE_KEY)
    git_scans = {
        "a finding": leak_with_stderr(leak, "3:14PM INF scanned", f"ERR [git] {FAKE_KEY}"),
        "gitleaks failing with stderr": FAILING_REPORTS["stderr-without-report"],
        "gitleaks failing silently": "exit 3",
        "stderr beside a report": FAILING_REPORTS["stderr-beside-a-report"],
        "a report that is not UTF-8": FAILING_REPORTS["report-not-utf8"],
        "a report that is no JSON": f'printf \'[{{"Secret":"{FAKE_KEY}"\' > "$report"; exit 7',
        "the value on gitleaks' stdout": f'echo "[]" > "$report"; echo {FAKE_KEY}',
        "a value in a commit message": f"cp '{recorded_leak_with(edited_report, Message=FAKE_KEY)}' \"$report\"; exit 7",
    }
    git_scans["an allowed finding"] = git_scans["a finding"]
    config_text = allow_config((RECORDED_RULE, RECORDED_FILE, FAKE_KEY, "a planted value")) if allowed else None
    fake_gitleaks(served_scanners, on_scan=vetting(flagging(FAKE_KEY), on_git=git_scans[id_]))
    repo = build_repo({"quality/config.toml": config_text} if config_text is not None else {})
    code = door_in(repo, CHECK_WORD, "-v", clock=lambda: 0.0)
    printed = capsys.readouterr()
    runs = 1 if expected[0] == 2 else 2  # the history run and the tree pass each print their row; a run that fails ends the scan
    assert (code, gitleaks_exit_rows(printed.out)) == (expected[0], [(scanners.GITLEAKS, expected[1])] * runs)
    assert_no_value_or_summary(FAKE_KEY, printed.out + printed.err, summary)
    assert (served_scanners / "gitleaks.vetted").exists() == vetted


@pytest.mark.parametrize("flags", [(), ("-v",)], ids=["plain", "-v"])
@pytest.mark.parametrize(
    ("id_", "allowed", "code", "fragment"),
    [
        ("a finding", False, 1, "1 finding"),
        ("an allowed finding", True, 0, "clean"),
        ("gitleaks failing with stderr", False, 2, "gitleaks exited 3 without writing its report"),
        ("stderr beside a report", False, 2, "gitleaks exited 3, neither 'clean' nor 'findings'"),
        ("a report that is not UTF-8", False, 2, "cannot read the gitleaks report: not UTF-8 at byte"),
        ("a report that is no JSON", False, 2, "cannot read the gitleaks report: JSONDecodeError("),
        ("the value on gitleaks' stdout", False, 0, "clean"),
        ("git diff failing with stderr", False, 2, "git diff exited 129"),
    ],
)
def test_a_planted_value_reaches_no_stream_of_the_staged_door(
    build_repo, served_scanners, edited_report, summary, fake_git, capsys, id_, allowed, code, fragment, flags
):
    """The value stands in no stream and no summary, with or without `-v`, whatever the staged scan or its file count writes."""
    leak = recorded_leak_with(edited_report, Secret=FAKE_KEY)
    on_git = {
        "a finding": leak_with_stderr(leak, "3:14PM INF scanned", f"ERR [git] {FAKE_KEY}"),
        "gitleaks failing with stderr": FAILING_REPORTS["stderr-without-report"],
        "stderr beside a report": FAILING_REPORTS["stderr-beside-a-report"],
        "a report that is not UTF-8": FAILING_REPORTS["report-not-utf8"],
        "a report that is no JSON": f'printf \'[{{"Secret":"{FAKE_KEY}"\' > "$report"; exit 7',
        "the value on gitleaks' stdout": f'echo "[]" > "$report"; echo {FAKE_KEY}',
    }
    on_git["an allowed finding"] = on_git["a finding"]
    fake_gitleaks(served_scanners, on_scan=vetting(flagging(FAKE_KEY), on_git=on_git.get(id_, 'echo "[]" > "$report"')))
    if id_ == "git diff failing with stderr":
        fake_git(f'case "$3" in diff) echo "{FAKE_KEY}" >&2; exit 129;; esac')
    config_text = allow_config((RECORDED_RULE, RECORDED_FILE, FAKE_KEY, "a planted value")) if allowed else None
    repo = build_repo({"quality/config.toml": config_text} if config_text is not None else {"README.md": "x\n"})
    stage(repo, {"docs/a.md": "a\n"})
    exit_code = door_in(repo, *STAGED_WORDS, *flags, clock=lambda: 0.0)
    printed = capsys.readouterr()
    (row,) = [line for line in printed.out.splitlines() if line.split()[1:2] == [Area.SECRETS]]
    assert (exit_code, fragment in row, "1 allowed" in row or not allowed) == (code, True, True)
    assert_no_value_or_summary(FAKE_KEY, printed.out + printed.err, summary)
    if flags and id_ in {"a finding", "an allowed finding"}:
        assert gitleaks_exit_rows(printed.out) == [(scanners.GITLEAKS, "7 · 2 stderr lines withheld · not cleared by gitleaks")]


def test_a_value_in_a_file_name_stands_no_more_often_under_v(build_repo, served_scanners, edited_report, capsys):
    """A file's name in a finding's row is a route older than `-v`; a stderr line naming the file adds none."""
    name = f"docs/{FAKE_KEY}.txt"
    leak = recorded_leak_with(edited_report, File=name)
    fake_gitleaks(served_scanners, on_scan=vetting(flagging(FAKE_KEY), on_git=leak_with_stderr(leak, f"WRN leak in {name}")))
    repo = build_repo({})
    door_in(repo, CHECK_WORD, clock=lambda: 0.0)
    plain = capsys.readouterr().out
    door_in(repo, CHECK_WORD, "-v", clock=lambda: 0.0)
    assert capsys.readouterr().out.count(FAKE_KEY) == plain.count(FAKE_KEY)


@pytest.mark.scanner
@pytest.mark.parametrize(
    ("words", "files", "fact", "said"),
    [
        pytest.param((CHECK_WORD, Area.SECRETS), {"docs/a.md": "nothing\n"}, "0", "no leaks found", id="clean"),
        pytest.param((CHECK_WORD, Area.SECRETS), {"config.txt": f"aws_access_key_id = {FAKE_KEY}\n"}, "7", "leaks found: 1", id="a finding"),
        pytest.param(STAGED_WORDS, {"docs/a.md": "nothing\n"}, "0", "no leaks found", id="staged clean"),
        pytest.param(STAGED_WORDS, {"config.txt": f"aws_access_key_id = {FAKE_KEY}\n"}, "7", "leaks found: 1", id="staged finding"),
    ],
)
def test_gitleaks_real_stderr_stands_whole_under_v(build_repo, installed_scanners, capsys, words, files, fact, said):
    """A bump of gitleaks that changes what it writes to stderr turns this red."""
    repo = build_repo({"README.md": "x\n"} if words == STAGED_WORDS else files)
    if words == STAGED_WORDS:
        stage(repo, files)
    door_in(repo, *words, "-v", clock=lambda: 0.0)
    printed = capsys.readouterr()
    block = area_block(printed.out, Area.SECRETS)
    details = [line.detail for line in block if isinstance(line, DetailLine)]
    runs = 1 if words == STAGED_WORDS else 2  # the check also runs the tree pass
    assert gitleaks_exit_rows(printed.out) == [(scanners.GITLEAKS, fact)] * runs
    assert any(said in detail for detail in details)
    assert FAKE_KEY not in printed.out + printed.err


def secret_findings(repo: Path) -> list[tuple[str, str, str]]:
    """The secret findings of the repository as (rule, location, fact)."""
    return [(finding.allowance.rule, finding.location, finding.fact) for finding in rule_findings(repo, Rule.LEAK)]


@pytest.mark.scanner
@pytest.mark.parametrize("source", WEAK_PASSWORD_PROBES.values(), ids=WEAK_PASSWORD_PROBES.keys())
def test_a_weak_password_written_into_committed_python_is_a_secret_finding_without_a_commit(build_repo, installed_scanners, source):
    """SECRET-32, ROW-25: a quoted text at a name whose last word is password, token or secret is found in a `.py` file of
    HEAD's tree, and its row names no commit."""
    ((rule, location, fact),) = secret_findings(build_repo({"src/a.py": source}))
    assert (rule, location, "commit" in fact) == (PASSWORD_RULE, "src/a.py:1", False)


@pytest.mark.scanner
@pytest.mark.parametrize("source", NAMES_NOT_PASSWORDS.values(), ids=NAMES_NOT_PASSWORDS.keys())
def test_a_name_or_a_pattern_at_a_keyword_is_no_weak_password(build_repo, installed_scanners, source):
    """SECRET-33: a value that joins the keyword to another word, a pattern, or a bare keyword holding itself is clean."""
    assert secret_findings(build_repo({"src/a.py": source})) == []


@pytest.mark.scanner
def test_a_weak_password_in_a_markdown_file_is_clean(build_repo, installed_scanners):
    """SECRET-32: the rule reads `.py` files alone."""
    assert secret_findings(build_repo({"docs/a.md": WEAK_PASSWORD_PROBES["constant named for an admin password"]})) == []


@pytest.mark.scanner
@pytest.mark.parametrize(
    ("path", "content", "found"),
    [
        ("tests/test_a.py", WEAK_PASSWORD_PROBES["constant named for an admin password"], []),
        ("tests/fixtures/a.py", WEAK_PASSWORD_PROBES["constant named for an admin password"], [PASSWORD_RULE]),
        ("tests/test_a.py", f"KEY = '{FAKE_KEY}'\n", ["aws-access-token"]),
    ],
    ids=["a weak password in a project's test file is clean", "a weak password in a project's fixture is red", "an aws key in a project's test file is red"],
)
def test_the_tests_exemption_is_test_imports_boundary_and_covers_the_tree_tagged_rule_only(build_repo, installed_scanners, path, content, found):
    """SECRET-36, SECRET-38: `tests/fixtures/` is judged, and the exemption covers the tree-tagged rule only."""
    repo = build_repo({**PYTHON_PROJECT, path: content})
    assert [rule for rule, _, _ in secret_findings(repo)] == found


@pytest.mark.scanner
def test_the_files_test_import_judges_are_those_of_the_scanned_tree_not_of_the_index(build_repo, installed_scanners):
    """SECRET-38: a project file staged and not committed makes no committed test file a project's, so the probe stays red."""
    repo = build_repo({"tests/test_a.py": WEAK_PASSWORD_PROBES["constant named for an admin password"]})
    stage(repo, PYTHON_PROJECT)
    assert [rule for rule, _, _ in secret_findings(repo)] == [PASSWORD_RULE]


@pytest.mark.scanner
def test_a_weak_password_removed_in_a_later_commit_is_clean_and_a_key_in_an_old_commit_stays_red(build_repo, installed_scanners):
    """SECRET-1, SECRET-34, SECRET-35: the weak-password rule judges HEAD's tree, never history; every other rule still judges the history."""
    repo = build_repo({"src/a.py": WEAK_PASSWORD_PROBES["constant named for an admin password"], "old.txt": f"aws_access_key_id = {FAKE_KEY}\n"})
    (repo / "src/a.py").write_text("PASSWORD_FILE = 'none'\n")
    (repo / "old.txt").write_text("removed\n")
    commit(repo, "remove both")
    assert [(rule, location) for rule, location, _ in secret_findings(repo)] == [("aws-access-token", "old.txt:1")]


@pytest.mark.scanner
def test_an_allowance_for_a_weak_password_is_used_by_the_tree_pass_and_never_reported_unused(build_repo, installed_scanners):
    """SECRET-37: one split over both passes, so an entry the tree needs prints one allowed row and no unused row."""
    value = "sommer2026"
    repo = build_repo({"src/a.py": f"ADMIN_PASSWORD = '{value}'\n", "quality/config.toml": allow_config((PASSWORD_RULE, "src/a.py", value, "scenario"))})
    assert (secret_findings(repo), [(note.event, note.location) for note in rule_notes(repo, Rule.LEAK)]) == ([], [(NoteEvent.ALLOWED, "src/a.py:1")])


def committed_key(build_repo, key: str) -> Path:
    return build_repo({"keys.txt": f"{key}\n"})


def removed_key(build_repo, key: str) -> Path:
    repo = committed_key(build_repo, key)
    (repo / "keys.txt").write_text("removed\n")
    commit(repo, "remove the key")
    return repo


def staged_key(build_repo, key: str) -> Path:
    repo = build_repo({"README.md": "x\n"})
    stage(repo, {"keys.txt": f"{key}\n"})
    return repo


@pytest.mark.scanner
@pytest.mark.parametrize(
    ("arrange", "words"),
    [(committed_key, (CHECK_WORD, Area.SECRETS)), (removed_key, (CHECK_WORD, Area.SECRETS)), (staged_key, STAGED_WORDS)],
    ids=["alone on its line", "in a commit that later removed it", "in the staged change"],
)
def test_a_hybrid_age_private_key_is_one_secret_finding(build_repo, installed_scanners, capsys, arrange, words):
    """SECRET-40: the hybrid private key is found in the tree, in the history and in the staged change, by one rule."""
    key = hybrid_age_key()
    repo = arrange(build_repo, key)
    assert door_in(repo, *words) == 1
    printed = capsys.readouterr().out
    rows = area_finding_rows(printed, "secrets")
    assert [(location, row.event, HYBRID_AGE_RULE in row.fact) for location, row in rows] == [
        ("keys.txt:1", FindingEvent.SECRET, True)
    ]
    assert_no_value(key, printed)


@pytest.mark.scanner
def test_a_hybrid_age_recipient_is_no_secret_finding(build_repo, installed_scanners):
    """SECRET-40: the public recipient, which stands in `.sops.yaml` and in every encrypted file, is clean."""
    repo = build_repo({".sops.yaml": f"creation_rules:\n  - age: {hybrid_age_recipient()}\n"})
    assert secret_findings(repo) == []


def test_a_default_rule_a_report_tags_tree_stays_judged_in_the_history(build_repo, served_scanners, edited_report):
    """SECRET-35: the history run drops the rules quality's own config tags, never those a report's tags name."""
    leak = recorded_leak_with(edited_report, Tags=[scanners.TREE_TAG])
    fake_gitleaks(served_scanners, on_scan=f'cp \'{leak}\' "$report"; exit {scanners.GITLEAKS_LEAKS_FOUND}')
    (finding,) = rule_findings(build_repo({}), Rule.LEAK)
    assert (RECORDED_RULE in finding.fact, RECORDED_COMMIT[:8] in finding.fact) == (True, True)


def test_a_gitleaks_config_that_does_not_parse_is_a_toml_error(tmp_path, monkeypatch):
    broken = tmp_path / "gitleaks.toml"
    broken.write_text("[[rules\n", encoding="utf-8")
    monkeypatch.setattr(scanners, "GITLEAKS_CONFIG", broken)
    scanners.tree_rules.cache_clear()
    with pytest.raises(TomlError):
        scanners.tree_rules()


def test_a_scanner_manifest_that_does_not_parse_is_a_toml_error(tmp_path, monkeypatch):
    (tmp_path / scanners.MANIFEST_FILE).write_text("[tools\n", encoding="utf-8")
    monkeypatch.setattr(scanners, "MANIFEST_DIRECTORY", tmp_path)
    with pytest.raises(TomlError):
        scanners.pinned_tool("gitleaks")


def test_two_manifest_keys_of_one_scanner_name_are_both_listed_and_refused_as_its_pin(tmp_path, monkeypatch):
    keys = ("aqua:google/osv-scanner", "ubi:google/osv-scanner")
    (tmp_path / scanners.MANIFEST_FILE).write_text("[tools]\n" + "".join(f'"{key}" = "1.0.0"\n' for key in keys), encoding="utf-8")
    monkeypatch.setattr(scanners, "MANIFEST_DIRECTORY", tmp_path)
    assert len(scanners.pinned_tools()) == len(keys)
    with pytest.raises(ValueError):
        scanners.pinned_tool("osv-scanner")
