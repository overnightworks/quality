import json
import os
import re
import subprocess
from collections.abc import Sequence
from datetime import date, timedelta
from pathlib import Path

import pytest

from quality import check, deadline, installation, program_owners, python_lint, scanners
from quality.config_allowances import PROGRAM_OWNER_HEADING, MarkerAllowance, MarkerTool, ProgramOwner
from quality.config_entries import CONFIG_PATH
from quality.output import SEPARATOR
from quality.python_lint import LintError, RuffFinding, UnparsablePython
from quality.report import FindingEvent, Note, NoteEvent, RuleResult
from quality.rules import Rule
from tests.support.check import check_output as run
from tests.support.check import (
    check_result,
    env_row_stands,
    installed_ruff,
    is_clean,
    loosen_requirement,
    refusal_row,
    refusals,
)
from tests.support.layout import in_index
from tests.support.marker_allowances import MARKER, TODAY, marker_allowance
from tests.support.python_lint import EVAL, OWNER, PRINT, PRINT_REASON, fake_ruff, program_owner, ruff_entry
from tests.support.scanners import never_located, nothing_installed

GREEN_NOQA_LINES = [
    "run(argv)  # noqa: S603 - argv is fixed words",
    "run(argv)  # noqa: S603, S607 - argv is fixed words",
    "run(argv)  # noqa: S603 - argv is fixed words  # a closing remark",
]
CODE_IN_SECOND_DIRECTIVE = "run(argv)  # noqa: S607 - argv is fixed words  # noqa: S603 - argv is fixed words"


def record(code: str = "S603", line: int = 1, noqa_line: int = 1, path: str = "src/p/a.py") -> RuffFinding:
    return RuffFinding(path, code, "`subprocess` call: check for execution of untrusted input", line, noqa_line)


def print_record(text: str, path: str = "src/p/a.py") -> RuffFinding:
    """The T201 finding ruff reports on the first line of `text` that calls print."""
    line = next(number for number, content in enumerate(text.splitlines(), 1) if content.startswith("print("))
    return RuffFinding(path, "T201", "`print` found", line, line)


def linted(
    records: list[RuffFinding], texts: dict[str, str], test_files: frozenset[str] = frozenset(), one_file: frozenset[str] = frozenset()
) -> python_lint.Lint:
    return python_lint.Lint(tuple(records), texts, test_files, one_file)


def secured(
    lint: python_lint.Lint, allowances: Sequence[MarkerAllowance] = (), today: date = TODAY, owners: Sequence[ProgramOwner] = ()
) -> RuleResult:
    return python_lint.judge_security(lint, allowances, owners, today)


def printing(lint: python_lint.Lint, owners: Sequence[ProgramOwner] = ()) -> RuleResult:
    return python_lint.judge_print(lint, owners)


def judged(text: str, finding: RuffFinding, test_files: frozenset[str] = frozenset()) -> list[str]:
    """The security findings of one ruff finding, as location and fact."""
    findings = secured(linted([finding], {finding.path: text}, test_files)).findings
    return [f"{item.location} {item.fact}" for item in findings]


def judged_prints(text: str, records: list[RuffFinding]) -> tuple[list[str], tuple[Note, ...]]:
    """The python-print findings as `<location> <fact>`, and the notes."""
    result = printing(linted(records, {"src/p/a.py": text}))
    return [f"{item.location} {item.fact}" for item in result.findings], result.notes


def rule_verdict(repo: Path, rule: Rule = Rule.PYTHON_SECURITY) -> check.RuleVerdict:
    return next(verdict for verdict in check_result(repo, installed_ruff, never_located).verdicts if verdict.rule == rule)


def flagged_paths(repo: Path, rule: Rule = Rule.PYTHON_SECURITY) -> list[str]:
    verdict = rule_verdict(repo, rule)
    assert verdict.refusal is None, verdict.refusal
    return [finding.path for finding in verdict.findings]


@pytest.mark.parametrize("line", GREEN_NOQA_LINES)
def test_a_reasoned_noqa_naming_the_code_at_noqa_row_is_green(line):
    """SECURITY-13, SECURITY-14: the canonical form names the code, and its reason holds a letter and no comma."""
    assert judged(f"{line}\n", record()) == []


@pytest.mark.parametrize(
    "line",
    [
        "run(argv)",
        "run(argv)  # noqa: S603",
        "run(argv)  # noqa",
        "run(argv)  # type: ignore[x]  # noqa: S603",
        "run(argv)  # noqa: S603  # pragma: no cover",
        "run(argv)  # noqa: S603: argv is fixed words",
        "run(argv)  # noqa: S603 - fixed argv, never a shell",
        "run(argv)  # noqa: S607 - argv is fixed words",
        "run(argv)  # noqa: S603 - 42",
        "run(argv)  # noqa:S603 - argv is fixed words",
        "run(argv)  # noqa: S603 - argv is fixed words  # noqa: E501",
        CODE_IN_SECOND_DIRECTIVE,
        "run(argv)  # noqa: S603 - argv is fixed words  # noqa: S607 - argv is fixed words",
        'run("# noqa: S603 - argv is fixed words")',
    ],
    ids=["none", "no reason", "blanket", "type ignore as reason", "pragma as reason", "colon form", "comma in reason",
         "wrong code", "no letter in reason", "no space after colon", "second bare directive",
         "code in second reasoned directive", "second reasoned directive", "inside a string"],
)
def test_every_other_noqa_form_is_red(line):
    """SECURITY-8, SECURITY-13, SECURITY-14, SECURITY-15, SECURITY-16: only the canonical form is green and a red
    finding's fact is ruff's code and message; ruff reads only a line's first directive, so a second one, bare or
    reasoned, is not hidden."""
    assert judged(f"{line}\n", record()) == ["src/p/a.py:1 S603 `subprocess` call: check for execution of untrusted input"]


@pytest.mark.parametrize(
    ("text", "line"),
    [("run(argv)\n# noqa: S603 - argv is fixed words\n", 1), ("# ruff: noqa: S603 - argv is fixed words\nrun(argv)\n", 2)],
    ids=["noqa on another line", "file-level noqa"],
)
def test_a_noqa_away_from_noqa_row_is_red(text, line):
    """SECURITY-13, SECURITY-15: a noqa on another line, or a file-level directive, clears nothing; only the line at
    ruff's noqa_row can carry it."""
    assert judged(text, record(line=line, noqa_line=line)) != []


@pytest.mark.parametrize(
    ("text", "is_red"),
    [
        ("run(\n    argv,\n)  # noqa: S603 - argv is fixed words\n", False),
        ("run(  # noqa: S603 - argv is fixed words\n    argv,\n)\n", True),
    ],
    ids=["noqa at noqa_row", "noqa at the finding's own line"],
)
def test_a_finding_spanning_lines_is_judged_at_noqa_row(text, is_red):
    """SECURITY-13: a finding whose noqa_row is not its own line is judged at noqa_row, not at its own line."""
    assert bool(judged(text, record(line=1, noqa_line=3))) is is_red


@pytest.mark.integration
@pytest.mark.parametrize(
    ("source", "noqa_rows"),
    [
        ('path = """/tmp/a\nb\n"""  # noqa: S108 - a fixture value\n', []),
        ('path = """/tmp/a\nb\n"""\n', ["3"]),
        ('x = eval(\n    "1"\n)  # noqa: S307 - a fixture value\n', ["1"]),
    ],
    ids=["noqa at a string's last line", "no noqa on a string", "noqa at a call's last line"],
)
def test_ruff_reports_noqa_row_at_the_last_line_of_a_multi_line_string_and_not_of_a_call(build_repo, source, noqa_rows):
    """SECURITY-13: ruff reports noqa_row at the last line of a multi-line string, not at the last line of a call."""
    verdict = rule_verdict(build_repo({"src/p/a.py": source}))
    assert verdict.refusal is None, verdict.refusal
    assert [re.search(r"end line (\d+)", finding.fix)[1] for finding in verdict.findings] == noqa_rows


@pytest.mark.integration
def test_a_password_text_at_a_name_is_no_python_security_finding(build_repo):
    """SECURITY-31: S105 is not judged; a password text at a name is the secret scan's."""
    assert flagged_paths(build_repo({"src/p/a.py": 'password = "hunter2"\n'})) == []


@pytest.mark.parametrize("code", ["S101", "S106", "S107", "S311", "S314", "S603", "S607"])
@pytest.mark.parametrize(("in_tests", "is_red"), [(True, False), (False, True)], ids=["test file", "other file"])
def test_the_exempt_codes_are_green_only_in_a_test_file(code, in_tests, is_red):
    """SECURITY-10: S101, S106, S107, S311, S314, S603 and S607 are exempt in the files test-import judges alone."""
    finding = record(code=code, path="tests/test_a.py")
    test_files = frozenset({finding.path}) if in_tests else frozenset()
    assert bool(judged("x\n", finding, test_files)) is is_red


@pytest.mark.parametrize("code", ["S108", "S301", "S310"])
def test_a_shared_path_a_pickle_load_or_an_url_open_stays_red_in_a_test_file(code):
    """SECURITY-11: S108, S301 and S310 are not exempt in tests."""
    finding = record(code=code, path="tests/test_a.py")
    assert judged("x\n", finding, frozenset({finding.path})) != []


THE_FILE, ANOTHER_FILE, CONFIG_ROW = "src/p/a.py", "src/p/b.py", "quality/config.toml"
PLAIN_LINES = "run(argv)\nrun(argv)\n"
NOQA_ON_LINE_ONE = "run(argv)  # noqa: S307 - argv is fixed words\nrun(argv)\n"


def found(line: int = 1, path: str = THE_FILE) -> RuffFinding:
    """The finding of the code `MARKER` allows."""
    return record(code=MARKER.rule, line=line, noqa_line=line, path=path)


YESTERDAY = TODAY - timedelta(days=1)
INSECURE_1, INSECURE_2 = (f"{THE_FILE}:1", FindingEvent.INSECURE), (f"{THE_FILE}:2", FindingEvent.INSECURE)
SECOND_RECORD = found(2)
CLEARING = {
    "count met": (PLAIN_LINES, [found(), SECOND_RECORD], {"count": 2}, [], [f"{THE_FILE}:1", f"{THE_FILE}:2"], ""),
    "until is today": (PLAIN_LINES, [found()], {"until": TODAY}, [], [f"{THE_FILE}:1"], ""),
    "more than count": (PLAIN_LINES, [found(), SECOND_RECORD], {}, [INSECURE_1, INSECURE_2], [], "at most 1"),
    "fewer than count": (
        PLAIN_LINES, [found()], {"count": 3}, [(CONFIG_ROW, FindingEvent.CAN_FALL)], [f"{THE_FILE}:1"], "lower count to 1"
    ),
    "no finding": (
        PLAIN_LINES, [], {}, [(CONFIG_ROW, FindingEvent.UNUSED)], [], "delete its [[marker.allow]] entry from quality/config.toml"
    ),
    "until passed": (PLAIN_LINES, [found()], {"until": YESTERDAY}, [INSECURE_1], [], f"exception ran out on {YESTERDAY} (#768)"),
    "another code in the file": (
        PLAIN_LINES, [found(), record(line=2, noqa_line=2)], {}, [INSECURE_2], [f"{THE_FILE}:1"], ""
    ),
    "another file": (
        PLAIN_LINES, [found(path=ANOTHER_FILE)], {}, [(CONFIG_ROW, FindingEvent.UNUSED), (f"{ANOTHER_FILE}:1", FindingEvent.INSECURE)], [], ""
    ),
    "a noqa-cleared finding is not counted": (NOQA_ON_LINE_ONE, [found(), SECOND_RECORD], {}, [], [f"{THE_FILE}:2"], ""),
    "a sonar entry": (PLAIN_LINES, [found()], {"tool": MarkerTool.SONAR, "rule": "python:S4790"}, [INSECURE_1], [], ""),
}


@pytest.mark.parametrize(("text", "records", "changes", "rows", "allowed", "needle"), CLEARING.values(), ids=CLEARING.keys())
def test_an_allowance_clears_exactly_its_count_of_a_rules_findings_in_its_file_until_its_until(text, records, changes, rows, allowed, needle):
    """MARKERALLOW-7, MARKERALLOW-8, MARKERALLOW-9, MARKERALLOW-10, MARKERALLOW-11, MARKERALLOW-12, MARKERALLOW-13, MARKERALLOW-14: an entry clears the findings of its rule in its file that no exemption or noqa
    clears when their number is its count and today is no later than its until, as allowed notes; any other case stays
    red or is a finding of the entry itself."""
    lint = linted(records, {THE_FILE: text, ANOTHER_FILE: text})
    result = secured(lint, [marker_allowance(**changes)], TODAY)
    assert [(finding.location, finding.event) for finding in result.findings] == rows
    assert [(note.location, note.event) for note in result.notes] == [(location, NoteEvent.ALLOWED) for location in allowed]
    assert needle in " ".join(f"{finding.fact} {finding.fix}" for finding in result.findings)


def test_an_entry_for_a_code_the_test_exemption_clears_is_unused():
    """MARKERALLOW-7, MARKERALLOW-11: a finding the test exemption clears is not counted, so its entry is unused."""
    finding = record(code="S106", path="tests/test_a.py")
    allowance = marker_allowance(path=finding.path, rule=finding.code)
    result = secured(linted([finding], {finding.path: "x\n"}, frozenset({finding.path})), [allowance])
    assert [(row.location, row.event) for row in result.findings] == [(CONFIG_ROW, FindingEvent.UNUSED)]


@pytest.mark.parametrize(
    ("code", "refusing", "judging"),
    [("S603", secured, printing), ("T201", printing, secured)],
    ids=["security finding", "print finding"],
)
def test_a_file_tokenize_cannot_read_refuses_only_the_rule_whose_finding_lies_in_it(code, refusing, judging):
    """SECURITY-26, SECURITY-28: a file ruff parsed but tokenize cannot is `cannot judge`, naming the file, for the rule
    whose finding lies in it; the other rule never reads its comments and still judges."""
    lint = linted([record(code=code)], {"src/p/a.py": "print(argv)\nx = '''open\n"})
    with pytest.raises(LintError, match="src/p/a.py"):
        refusing(lint)
    judging(lint)


@pytest.mark.parametrize(
    ("text", "is_red"),
    [
        (f"{PRINT}\n", True),
        (f"{PRINT}  # noqa: T201 - the door prints here\n", False),
        (f"{OWNER}\n{PRINT}\n", False),
        (f'"""Runs it."""\n\n{PRINT}\n{OWNER}\n', False),
        (f"{PRINT}\n# ruff: noqa: T201, T203 - the command line owns its output\n", False),
        (f"# ruff: noqa\n{PRINT}\n", True),
        (f"# ruff: noqa: T201\n{PRINT}\n", True),
        (f"# ruff: noqa: T201 - the command line, its output\n{PRINT}\n", True),
        (f"# ruff: noqa: S603, T201 - the command line owns its output\n{PRINT}\n", True),
        (f"# ruff: noqa: T203 - the command line owns its output\n{PRINT}\n", True),
        (f"# ruff: noqa: T201 - 42\n{PRINT}\n", True),
        (f"# ruff: noqa: T201: the command line owns its output\n{PRINT}\n", True),
        (f"x = 1  {OWNER}\n{PRINT}\n", True),
        (f"{OWNER}  # noqa: E501\n{PRINT}\n", True),
        (f"# flake8: noqa: T201 - the command line owns its output\n{PRINT}\n", True),
        (f'x = """\n{OWNER}\n"""\n{PRINT}\n', True),
    ],
    ids=["none", "line noqa", "owner on top", "owner below", "owner of both codes", "bare file noqa", "no reason",
         "comma in reason", "security code", "other code", "no letter in reason", "colon form", "after code",
         "second directive", "flake8 form", "inside a string"],
)
def test_only_an_own_line_reasoned_owner_naming_the_code_or_a_reasoned_line_noqa_clears_a_print(text, is_red):
    """PRINT-6, PRINT-7, PRINT-9, PRINT-10, PRINT-11, PRINT-12: a reasoned line noqa, or an owner on a line of its own
    naming the code, clears a print; every other file directive leaves it red."""
    findings, _ = judged_prints(text, [print_record(text)])
    assert any(PRINT_REASON in finding for finding in findings) is is_red, findings


@pytest.mark.parametrize(
    "directive",
    [OWNER, "# ruff: noqa: T201 -  the command line owns its output   "],
    ids=["plain reason", "spaces around the reason"],
)
def test_an_honoured_owner_is_a_note_on_its_line_with_its_reason(directive):
    """PRINT-14: an honoured owner is no finding but an `allowed` note on its own line whose fact ends in its stripped
    reason."""
    text = f"x = 1\n{directive}\n{PRINT}\n"
    findings, (note,) = judged_prints(text, [print_record(text)])
    assert (findings, note.location, note.event) == ([], "src/p/a.py:2", NoteEvent.ALLOWED)
    assert note.fact.endswith(SEPARATOR + "the command line owns its output")


@pytest.mark.parametrize(
    ("text", "records"),
    [(f"x = 1\n{OWNER}\n", []), (f"x = 1\n{OWNER}\npprint(1)\n", [record(code="T203", line=3, noqa_line=3)])],
    ids=["no print", "only another code"],
)
def test_an_owner_that_clears_no_finding_is_a_finding_on_its_line(text, records):
    """PRINT-15, PRINT-16: an owner that names no code found is a finding on its own line, and a file with an owner and
    no print is still read."""
    findings, notes = judged_prints(text, records)
    assert (any(finding.startswith("src/p/a.py:2 ") for finding in findings), notes) == (True, ()), findings


def test_a_fix_names_the_code_found_and_the_line_its_noqa_must_stand_on():
    """SECURITY-9: a fix names the code found and the line its noqa must stand on."""
    flagged_line, noqa_line = 7, 9
    text = "run(argv)\n" * noqa_line
    (flagged,) = secured(linted([record(code="S307", line=flagged_line, noqa_line=noqa_line)], {"src/p/a.py": text})).findings
    (other_flagged,) = secured(linted([record(code="S311")], {"src/p/a.py": text})).findings
    numbers_without_code = re.findall(r"\d+", flagged.fix.replace("S307", ""))
    assert numbers_without_code == [str(noqa_line)]
    assert ("S311" in other_flagged.fix, "S307" in other_flagged.fix) == (True, False)


def test_an_owner_clears_only_its_own_files_prints_and_never_a_security_finding():
    """PRINT-9, PRINT-13: the owner clears the prints of its own file only and never an S finding."""
    owner_text, other_text = f"{OWNER}\n{PRINT}\nrun(argv)\n", f"{PRINT}\n"
    owner_print, other_print = print_record(owner_text, "src/p/door.py"), print_record(other_text, "src/p/other.py")
    lint = linted(
        [owner_print, other_print, record(line=3, noqa_line=3, path="src/p/door.py")],
        {"src/p/door.py": owner_text, "src/p/other.py": other_text},
    )
    printed = [finding.location for finding in printing(lint).findings]
    flagged = [finding.location for finding in secured(lint).findings]
    assert (printed, flagged) == (["src/p/other.py:1"], ["src/p/door.py:3"])


@pytest.mark.parametrize(
    "report",
    ["not json", "{}", "[1]", json.dumps([{**ruff_entry(), "code": 7}]), json.dumps([{**ruff_entry(), "location": {}}]),
     json.dumps([ruff_entry(filename="/elsewhere/a.py")]), json.dumps([ruff_entry(noqa_row=None)]),
     json.dumps([ruff_entry(code="E501")])],
    ids=["not json", "not a list", "no record", "code not text", "no row", "unknown file", "no noqa_row", "code not selected"],
)
def test_a_report_quality_cannot_read_cannot_be_judged(report):
    """SECURITY-24: a report quality cannot read (no JSON, no list, an unusable record) is `cannot judge`."""
    with pytest.raises(LintError):
        python_lint.read_report(report, {"/r/src/a.py": "src/a.py"})


def test_a_syntax_error_is_unparsable_naming_the_file():
    """SECURITY-18, SECURITY-27: `invalid-syntax` names the file; the run is unparsable though another has a finding."""
    report = json.dumps([ruff_entry(), ruff_entry(code="invalid-syntax", filename="/r/src/b.py", noqa_row=None)])
    with pytest.raises(UnparsablePython, match="src/b.py"):
        python_lint.read_report(report, {"/r/src/a.py": "src/a.py", "/r/src/b.py": "src/b.py"})


@pytest.mark.integration
@pytest.mark.parametrize(
    "path",
    [
        "src/p/a.py", "scripts/run_it.py", "inner/tests/test_x.py", "src/p/with space.py", "-leading.py", ".hidden/a.py",
        "src/p/\udcff.py",
    ],
)
def test_every_tracked_regular_python_file_is_judged(build_repo, path):
    """SECURITY-1, SECURITY-11: any directory, a space, a leading `-` or a byte that is not UTF-8 in the name; an eval
    in a test file stays red."""
    files = {"inner/pyproject.toml": "[project]\nname = 'x'\n", path: EVAL}
    assert flagged_paths(build_repo(files)) == [path]


@pytest.mark.integration
def test_two_files_whose_names_ruff_prints_alike_cannot_be_judged(build_repo, capsys):
    """SECURITY-28, SECURITY-30: two names that differ only in bytes that are not UTF-8 make both rules `cannot judge`,
    exit 2, and the other rules are still judged."""
    repo = build_repo({".env": "A=1\n", **{f"src/p/{byte}.py": EVAL for byte in ("\udcff", "\udcfe")}})
    code, output = run(capsys, repo)
    assert (code, list(refusals(repo)), env_row_stands(output)) == (2, [Rule.PYTHON_SECURITY, Rule.PYTHON_PRINT], True)


@pytest.mark.integration
def test_untracked_linked_submodule_notebook_stub_and_suffixless_files_are_not_judged(build_repo):
    """SECURITY-6: none of these is judged, and the rule is clean."""
    repo = build_repo({"a.ipynb": EVAL, "a.pyi": EVAL, "scripts/run_it": EVAL, "real.txt": EVAL})
    (repo / "untracked.py").write_text(EVAL)
    (repo / "linked.py").symlink_to("real.txt")
    in_index(repo, "add", "linked.py")
    in_index(repo, "update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},vendor")
    (repo / "vendor").mkdir()
    (repo / "vendor" / "inside.py").write_text(EVAL)
    assert flagged_paths(repo) == []
    assert [rule_verdict(repo, rule).extent for rule in (Rule.PYTHON_SECURITY, Rule.PYTHON_PRINT)] == [0, 0]


@pytest.mark.integration
def test_a_repository_without_tracked_python_is_clean_even_when_quality_holds_no_ruff_and_an_untracked_file_stays_unjudged(
    build_repo, capsys
):
    """SECURITY-5, SECURITY-6: with no tracked `.py` file nothing is judged and ruff is not asked for, the untracked
    file included."""
    repo = build_repo({"README.md": "x\n"})
    (repo / "untracked.py").write_text(EVAL)
    code, output = run(capsys, repo, nothing_installed)
    assert code == 0, output
    assert is_clean(output), output


@pytest.mark.integration
@pytest.mark.parametrize(
    "leave_out",
    [lambda repo: (repo / "src" / "p" / "a.py").unlink(), lambda repo: in_index(repo, "sparse-checkout", "set", "--no-cone", "/.env")],
    ids=["deleted", "sparse checkout"],
)
def test_a_tracked_python_file_the_checkout_does_not_hold_cannot_be_judged(build_repo, capsys, leave_out):
    """SECURITY-19, CHECK-4: a tracked `.py` file the checkout lacks is `cannot judge`, never certified clean by leaving
    it out; the other rules are still judged."""
    repo = build_repo({".env": "A=1\n", "src/p/a.py": EVAL})
    leave_out(repo)
    code, output = run(capsys, repo)
    assert code == 2, output
    assert f"{refusal_row('code')}cannot read src/p/a.py: the checkout does not hold it" in output
    assert env_row_stands(output)


@pytest.mark.integration
def test_more_files_than_one_run_holds_are_all_judged(build_repo, monkeypatch):
    """SECURITY-3: the file list is batched, and every batch is judged."""
    monkeypatch.setattr(python_lint, "ARGUMENT_BYTES_PER_RUN", 1)
    assert flagged_paths(build_repo({f"src/p/m{index}.py": EVAL for index in range(3)})) == [
        "src/p/m0.py", "src/p/m1.py", "src/p/m2.py",
    ]


@pytest.mark.integration
@pytest.mark.parametrize(
    "config",
    [
        {"pyproject.toml": '[tool.ruff.lint.per-file-ignores]\n"src/**" = ["S", "T201"]\n'},
        {"pyproject.toml": '[tool.ruff]\nexclude = ["src"]\n'},
        {"ruff.toml": 'extend = "missing.toml"\n'},
        {"ruff.toml": "this is no toml [\n"},
        {"ruff.toml": "[lint]\nignore = [\"S307\", \"T201\"]\n"},
    ],
    ids=["per-file-ignores", "exclude", "extend to a missing file", "invalid config", "ignore"],
)
@pytest.mark.parametrize(
    ("rule", "source"), [(Rule.PYTHON_SECURITY, EVAL), (Rule.PYTHON_PRINT, f"{PRINT}\n")], ids=["security", "print"]
)
def test_the_repositorys_own_ruff_settings_have_no_effect(build_repo, config, rule, source):
    """SECURITY-7: the gate runs its own ruff, isolated from every config."""
    assert flagged_paths(build_repo({**config, "src/p/a.py": source}), rule) == ["src/p/a.py"]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("path", "is_red"),
    [("tests/test_a.py", False), ("tests/fixtures/a.py", True), ("src/p/a.py", True)],
    ids=["test file", "fixture", "source"],
)
@pytest.mark.parametrize("source", ["assert True\n", "import random\nrandom.random()\n"], ids=["assert", "random"])
def test_an_exempt_code_is_exempt_only_in_the_test_files_test_import_judges(build_repo, path, is_red, source):
    """SECURITY-10, SECURITY-12, TESTIMPORT-2, TESTIMPORT-4: the boundary is test-import's, so `tests/fixtures/` stays
    red."""
    files = {"pyproject.toml": "[project]\nname = 'x'\n", path: source}
    assert bool(flagged_paths(build_repo(files))) is is_red


@pytest.mark.integration
def test_the_pinned_ruff_itself_honours_every_green_noqa_form_and_not_a_code_in_a_second_directive(tmp_path):
    """SECURITY-16, SECURITY-17: the canonical form is a subset of ruff's own grammar, and ruff reads only a line's
    first directive, so ruff still reports a code named only in the second one."""
    names = []
    for index, line in enumerate([*GREEN_NOQA_LINES, CODE_IN_SECOND_DIRECTIVE]):
        names.append(f"m{index}.py")
        (tmp_path / names[-1]).write_text(f"import subprocess\n{line.replace('run(', 'subprocess.run(')}\n")

    def ruff(*options: str) -> subprocess.CompletedProcess:
        command = [installed_ruff(), "check", "--isolated", "--no-cache", "--select", "S603", *options, "--", *names]
        return subprocess.run(command, cwd=tmp_path, capture_output=True, text=True, check=False)

    assert len(json.loads(ruff("--ignore-noqa", "--output-format", "json").stdout)) == len(names)
    honoured = ruff("--output-format", "json")
    reported = [Path(entry["filename"]).name for entry in json.loads(honoured.stdout)]
    assert (honoured.returncode, reported, honoured.stderr) == (1, [names[-1]], "")


@pytest.mark.integration
def test_the_pinned_ruff_itself_honours_the_owner_form(tmp_path):
    """PRINT-8: ruff reads the owner directive below a docstring as a file-level exemption of the code it names."""
    (tmp_path / "door.py").write_text(f'"""Runs it."""\n\n{OWNER}\n{PRINT}\n')

    def ruff(*options: str) -> subprocess.CompletedProcess:
        command = [installed_ruff(), "check", "--isolated", "--no-cache", "--select", "T20", "--output-format", "json", *options, "--", "door.py"]
        return subprocess.run(command, cwd=tmp_path, capture_output=True, text=True, check=False)

    assert len(json.loads(ruff("--ignore-noqa").stdout)) == 1
    honoured = ruff()
    assert (honoured.returncode, json.loads(honoured.stdout), honoured.stderr) == (0, [], "")


@pytest.mark.integration
def test_a_syntax_error_is_unparsable_and_the_other_rules_are_still_judged(build_repo, capsys):
    """SECURITY-18, SECURITY-28, CHECK-4: a file ruff cannot parse makes both rules unparsable, naming the file,
    exit 2, and the other rules are still judged."""
    repo = build_repo({".env": "A=1\n", "src/p/bad.py": "def broken(:\n"})
    code, output = run(capsys, repo)
    assert code == 2
    assert f"{refusal_row('code')}2 reasons" in output
    assert "✗ ruff cannot parse src/p/bad.py" in output
    assert list(refusals(repo)) == [Rule.PYTHON_SECURITY, Rule.PYTHON_PRINT, Rule.PRIVATE_NAME, Rule.DEAD_CODE]
    assert env_row_stands(output)


@pytest.mark.integration
@pytest.mark.parametrize(
    ("on_check", "says"),
    [
        ("echo boom >&2; exit 2", "ruff exited 2"),
        ("echo 'not json'", "ruff printed a report quality cannot read"),
        ("echo 'warning: Failed to lint src/p/a.py: gone' >&2; echo '[]'", "warning: Failed to lint src/p/a.py"),
        ("printf '\\377'", "printed output that is not UTF-8"),
        ("exec sleep 5", "did not finish within"),
    ],
    ids=["exit 2", "unreadable JSON", "failed to lint", "report that is not UTF-8", "timeout"],
)
def test_a_ruff_run_quality_cannot_trust_cannot_be_judged(build_repo, capsys, monkeypatch, elsewhere, on_check, says):
    """SECURITY-22, SECURITY-23, SECURITY-24, SECURITY-25, SECURITY-28, CHECK-4: a ruff exit other than 0 or 1,
    a `Failed to lint` warning, a report quality cannot read (JSON or text) and a time-out make both rules `cannot judge`, exit 2, and
    the other rules are still judged."""
    repo = build_repo({".env": "A=1\n", "src/p/a.py": "use(1)\n"})
    binary = fake_ruff(elsewhere, on_check)
    monkeypatch.setattr(deadline, "RUN_DEADLINE_SECONDS", 2)
    code, output = run(capsys, repo, lambda: str(binary))
    rules = [Rule.PYTHON_SECURITY, Rule.PYTHON_PRINT]
    assert (code, list(refusals(repo, lambda: str(binary))), says in output) == (2, rules, True), output
    assert env_row_stands(output)


@pytest.mark.integration
@pytest.mark.parametrize("case", ["not installed", "recorded file deleted", "another version", "failing version", "unpinned"])
def test_a_ruff_quality_cannot_find_or_trust_names_the_reinstall_command(build_repo, capsys, monkeypatch, elsewhere, case):
    """SCANNER-16, SCANNER-17, SCANNER-18, SECURITY-28, CHECK-4: a ruff that is missing, at another version or unable
    to report one makes both python rules cannot judge and names the reinstall command; a pin quality's own metadata
    lacks names the defect and no command."""
    repo = build_repo({".env": "A=1\n", "src/p/a.py": "use(1)\n"})
    (elsewhere / "failing").mkdir()
    failing_version = elsewhere / "failing" / "ruff"
    failing_version.write_text("#!/bin/sh\nexit 1\n")
    failing_version.chmod(0o755)
    locate = {
        "not installed": nothing_installed,
        "recorded file deleted": lambda: str(elsewhere / "gone" / "ruff"),
        "another version": lambda: str(fake_ruff(elsewhere, "echo '[]'", "0.0.1")),
        "failing version": lambda: str(failing_version),
        "unpinned": installed_ruff,
    }[case]
    if case == "unpinned":
        loosen_requirement(elsewhere / "metadata", monkeypatch, "ruff")
    code, output = run(capsys, repo, locate)
    assert code == 2, output
    assert list(refusals(repo, locate)) == [Rule.PYTHON_SECURITY, Rule.PYTHON_PRINT]
    assert env_row_stands(output)
    lines = [line.strip() for line in output.splitlines()]
    expected_once = int(case != "unpinned")
    for choice in scanners.REINSTALL.choices:
        assert (lines.count(choice.text), output.count(choice.text)) == (expected_once, expected_once), output
    if case == "unpinned":
        assert str(installation.UnpinnedDependency("ruff")) in output
    if case == "failing version":
        assert " ruff version exited 1" in output
    if case == "another version":
        assert f"ruff 0.0.1 found, the release pins {installation.required_version('ruff')}" in output


@pytest.mark.integration
def test_a_print_in_a_file_tokenize_cannot_read_refuses_only_python_print(build_repo, capsys, elsewhere):
    """PRINT-16, SECURITY-26, SECURITY-28: a print finding in a file whose comments tokenize cannot read makes
    python-print `cannot judge`, naming the file, while python-security is still judged; private-name refuses the file
    for its own reason, since Python cannot parse it either."""
    repo = build_repo({"src/p/a.py": "print(argv)\nx = '''open\n"})
    entry = {**ruff_entry(code="T201", filename=os.path.realpath(repo / "src" / "p" / "a.py")), "message": "`print` found"}
    (elsewhere / "report.json").write_text(json.dumps([entry]))
    binary = fake_ruff(elsewhere, f"cat {elsewhere / 'report.json'}")
    code, output = run(capsys, repo, lambda: str(binary))
    assert (code, f"{refusal_row('code')}2 reasons" in output, "✗ cannot read the comments of src/p/a.py" in output) == (2, True, True), output
    assert list(refusals(repo, lambda: str(binary))) == [Rule.PYTHON_PRINT, Rule.PRIVATE_NAME, Rule.DEAD_CODE], output


@pytest.mark.integration
def test_a_finding_in_a_file_nested_past_the_tokenizers_limit_cannot_be_judged(build_repo):
    """SECURITY-26: ruff reads a file nested deeper than Python's tokenizer allows, so its finding is `cannot judge`."""
    nested = "(" * 250 + "'1'" + ")" * 250
    verdict = rule_verdict(build_repo({"src/p/a.py": f"x = eval({nested})\n"}))
    assert "src/p/a.py" in str(verdict.refusal)


@pytest.mark.integration
def test_a_python_file_that_is_not_utf8_cannot_be_judged(build_repo, capsys):
    """SECURITY-20: a file Python cannot decode is `cannot judge`, naming the file; quality reads it before ruff."""
    repo = build_repo({"src/p/a.py": "use(1)\n"})
    (repo / "src" / "p" / "a.py").write_bytes(b"x = '\xff'\n")
    code, output = run(capsys, repo)
    assert (code, f"{refusal_row('code')}2 reasons" in output, "✗ cannot read src/p/a.py" in output) == (2, True, True), output


@pytest.mark.integration
def test_code_a_cookie_hides_from_ruff_cannot_be_judged(build_repo, capsys):
    """SECURITY-21: Python reads this UTF-8-valid file with its utf-7 cookie as a second line holding an `eval` where
    ruff reads a comment, so it is `cannot judge`; judging it clean would fail open."""
    repo = build_repo({"src/p/a.py": "use(1)\n"})
    (repo / "src" / "p" / "a.py").write_bytes(b'# coding: utf-7\nx = 1 # +AAo-y = eval("1")\n')
    code, output = run(capsys, repo)
    assert (code, f"{refusal_row('code')}cannot read src/p/a.py" in output) == (2, True), output


@pytest.mark.integration
def test_the_run_writes_nothing_and_never_uses_a_ruff_on_path(build_repo, monkeypatch, elsewhere):
    """SECURITY-2, SECURITY-4: no `.ruff_cache` in the checkout, and a ruff on PATH never runs."""
    repo = build_repo({"src/p/a.py": EVAL})
    marker = elsewhere / "ran"
    fake_ruff(elsewhere, f"touch {marker}")
    monkeypatch.setenv("PATH", f"{elsewhere}:{os.environ['PATH']}")
    assert flagged_paths(repo) == ["src/p/a.py"]
    status = subprocess.run(["git", "-C", str(repo), "status", "--porcelain", "--ignored"], capture_output=True, text=True, check=True)
    assert (status.stdout, marker.exists()) == ("", False)


SCRIPT = "scripts/x.py"
OUTPUT_FILE = "src/q/cli.py"
PROCESS_FILE = "src/q/process.py"


def judged_at(
    code: str, path: str, one_file: frozenset[str] = frozenset(), owners: Sequence[ProgramOwner] = ()
) -> RuleResult:
    """The verdict of the rule that judges `code`, on one record of it at `path`."""
    lint = linted([RuffFinding(path, code, "m", 1, 1)], {path: f"{PRINT}\n"}, one_file=one_file)
    return printing(lint, owners) if code.startswith("T20") else secured(lint, owners=owners)


@pytest.mark.parametrize(
    ("code", "cleared"),
    [("T201", True), ("S603", True), ("S606", True), ("S607", False), ("S605", False), ("S602", False)],
    ids=["print", "process start", "process replacement", "partial path", "shell", "shell argument"],
)
def test_a_one_file_program_owns_its_output_and_its_processes_but_no_other_code(code, cleared):
    """OWNER-6, OWNER-10, OWNER-14, SECURITY-32: a one-file program clears T20 and S603 and S606 in its own file, never S607 or a shell."""
    result = judged_at(code, SCRIPT, one_file=frozenset({SCRIPT}))
    assert (not result.findings, [(note.path, note.fact) for note in result.notes]) == (
        cleared, [(SCRIPT, program_owners.ONE_FILE_FACT)] if cleared else []
    )


@pytest.mark.parametrize(
    ("code", "entry", "own_file"),
    [
        ("T201", program_owner(output=OUTPUT_FILE), OUTPUT_FILE),
        ("S603", program_owner(process=PROCESS_FILE), PROCESS_FILE),
        ("S606", program_owner(process=PROCESS_FILE), PROCESS_FILE),
    ],
    ids=["output", "process start", "process replacement"],
)
def test_an_entry_clears_its_own_file_with_one_row_and_no_other_file(code, entry, own_file):
    """OWNER-10, OWNER-11, OWNER-14, OWNER-15: an entry's file clears its code with one `allowed` row naming the program and its reason; the
    same finding in another file stays red."""
    cleared = judged_at(code, own_file, owners=[entry])
    role = "output" if code.startswith("T20") else "process"
    assert (cleared.findings, [note.fact for note in cleared.notes]) == ([], [f"{role} owner of quality{SEPARATOR}{entry.reason}"])
    elsewhere = judged_at(code, "src/q/other.py", owners=[entry])
    assert ([finding.location for finding in elsewhere.findings if finding.path != CONFIG_PATH], elsewhere.notes) == (
        ["src/q/other.py:1"], ()
    )


@pytest.mark.parametrize(
    ("code", "entry"),
    [
        ("S603", program_owner(output=PROCESS_FILE)),
        ("S606", program_owner(output=PROCESS_FILE)),
        ("S607", program_owner(process=PROCESS_FILE)),
        ("T201", program_owner(process=PROCESS_FILE)),
    ],
    ids=["output owner starts no process", "output owner replaces no process", "process owner keeps S607", "process owner prints"],
)
def test_an_entry_clears_only_the_codes_of_its_role(code, entry):
    """OWNER-10, OWNER-14: an output owner clears no S code, a process owner clears neither S607 nor a print."""
    result = judged_at(code, PROCESS_FILE, owners=[entry])
    assert [finding.location for finding in result.findings if finding.path != CONFIG_PATH] == [f"{PROCESS_FILE}:1"]


@pytest.mark.parametrize(
    ("rule", "entry", "one_file", "fact"),
    [
        (Rule.PYTHON_PRINT, program_owner(output=OUTPUT_FILE), frozenset(), f"{OUTPUT_FILE} is the output owner of quality and has no T20 finding"),
        (
            Rule.PYTHON_SECURITY, program_owner(process=PROCESS_FILE), frozenset(),
            f"{PROCESS_FILE} is the process owner of quality and has no S603 or S606 finding",
        ),
        (Rule.PYTHON_PRINT, program_owner(output=SCRIPT), frozenset({SCRIPT}), f"{SCRIPT} is a one-file program and owns its output"),
        (Rule.PYTHON_SECURITY, program_owner(process=SCRIPT), frozenset({SCRIPT}), f"{SCRIPT} is a one-file program and owns its processes"),
    ],
    ids=["output without a print", "process without a start", "output of a one-file program", "process of a one-file program"],
)
def test_an_entry_that_clears_nothing_is_an_unused_finding_at_the_config(rule, entry, one_file, fact):
    """OWNER-17, OWNER-18: an entry whose file has no finding to clear, or whose file owns it by rule, is `unused` at the config, with
    the fix to delete that key of the entry."""
    lint = linted([], {SCRIPT: "x = 1\n"}, one_file=one_file)
    result = printing(lint, [entry]) if rule is Rule.PYTHON_PRINT else secured(lint, owners=[entry])
    (finding,) = result.findings
    key = "output" if rule is Rule.PYTHON_PRINT else "process"
    assert (finding.rule, finding.location, finding.event, finding.fact) == (rule, CONFIG_PATH, FindingEvent.UNUSED, fact)
    assert finding.fix == f"delete {key} from its {PROGRAM_OWNER_HEADING} entry in {CONFIG_PATH}"


def test_a_one_file_program_with_nothing_to_clear_prints_no_row():
    """OWNER-12: a rule owner that clears nothing prints nothing."""
    result = printing(linted([], {SCRIPT: "x = 1\n"}, one_file=frozenset({SCRIPT})))
    assert (result.findings, result.notes) == ([], ())


def test_a_comment_owner_in_a_one_file_program_keeps_its_own_row_and_is_never_unused():
    """OWNER-12, PRINT-14: the comment of a one-file program clears its prints as before, stands as its own row on its
    line, and the file's rule adds none."""
    text = f"{OWNER}\n{PRINT}\n"
    result = printing(linted([print_record(text, SCRIPT)], {SCRIPT: text}, one_file=frozenset({SCRIPT})))
    assert (result.findings, [(note.location, note.fact) for note in result.notes]) == (
        [], [(f"{SCRIPT}:1", f"output owner{SEPARATOR}the command line owns its output")]
    )


def test_a_comment_owner_leaves_what_it_does_not_name_to_the_one_file_program():
    """OWNER-10, OWNER-12: a one-file program's rule clears what the comment's codes leave, beside the comment's own row."""
    text = f"{OWNER}\n{PRINT}\nfrom pprint import pprint\npprint(1)\n"
    pprint_record = RuffFinding(SCRIPT, "T203", "m", 4, 4)
    result = printing(linted([print_record(text, SCRIPT), pprint_record], {SCRIPT: text}, one_file=frozenset({SCRIPT})))
    assert (result.findings, [note.fact for note in result.notes]) == (
        [], [f"output owner{SEPARATOR}the command line owns its output", program_owners.ONE_FILE_FACT]
    )


OUTPUT_OWNER_FIX = f"write through the program's one output owner, named in {PROGRAM_OWNER_HEADING} of {CONFIG_PATH}; a one-file program owns its output"
PROCESS_OWNER_FIX = f"start the process through the program's one process owner, named in {PROGRAM_OWNER_HEADING} of {CONFIG_PATH}"


@pytest.mark.parametrize(
    ("code", "fix"),
    [
        ("T201", OUTPUT_OWNER_FIX),
        ("T203", OUTPUT_OWNER_FIX),
        ("S603", PROCESS_OWNER_FIX),
        ("S606", PROCESS_OWNER_FIX),
        ("S307", "remove the cause, or where it is deliberate end line 1 with `# noqa: S307 - <reason>`, a reason with a letter and no comma"),
    ],
    ids=["print", "pprint", "process start", "process replacement", "another code"],
)
def test_the_fix_of_an_owned_code_names_the_owner_table(code, fix):
    """OWNER-13, OWNER-16, SECURITY-9: the fix of a print, S603 and S606 names `[[program.owner]]`; the fix of every other
    S code names the line its noqa must stand on."""
    (finding,) = judged_at(code, "src/p/a.py").findings
    assert finding.fix == fix
