import re
import subprocess
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import NamedTuple

import pytest

from quality import (
    advisories,
    baseline_file,
    check,
    cli,
    config,
    config_allowances,
    config_entries,
    deadline,
    env_file,
    installation,
    report,
    scanners,
)
from quality.baseline_file import BASELINE_PATH
from quality.compose import is_compose_file
from quality.report import CannotJudge, Command, Example, Finding, FindingEvent, Reason, Unparsable, printable
from quality.rules import Area, Rule
from tests.support.advisories import uv_lock
from tests.support.architecture import KEPT_CONTRACT
from tests.support.check import (
    CLEAN_VERDICT,
    area_finding_rows,
    check_result,
    check_streams,
    clock_past_the_deadline,
    compose,
    copy_block,
    env_row_stands,
    installed_ruff,
    is_clean,
    loosen_requirement,
    note_rows,
    refusal_row,
    refusals,
    refusals_of,
    refused,
    rows_of,
    rule_findings,
    rule_notes,
)
from tests.support.check import check_output as run
from tests.support.config_refusals import (
    DOCUMENT_AREAS,
    ENDS_NEED,
    GATE,
    GATE_ONLY,
    Refusal,
    all_refusals,
    check_refusals,
)
from tests.support.door import check_door
from tests.support.generated_files import generated_config
from tests.support.processes import process_is_gone
from tests.support.python_lint import fake_ruff
from tests.support.scanners import (
    CLEAN_SCANS,
    fake_gitleaks,
    fake_scanner,
    fake_zizmor,
    lacking,
    never_located,
    nothing_installed,
    serving,
)


def deleted_compose_repo(build_repo, tmp_path):
    repo = build_repo(compose('- "8080:80"'))
    (repo / "compose.yaml").unlink()
    return repo


def debt_and_imports_held_repo(build_repo, tmp_path):
    repo = build_repo({**KEPT_CONTRACT, "quality/baseline.toml": "[clones]\n"})
    assert check_result(repo).worst is check.Outcome.CLEAN
    return repo


def truncated_compose_repo(build_repo, tmp_path):
    return build_repo({"compose.yaml": "services: [\n"})


def non_utf8_filename_repo(build_repo, tmp_path):
    return build_repo({"docs/\udcff.txt": "x\n"})


@pytest.mark.integration
@pytest.mark.parametrize(
    ("arrange", "expected_code", "expected_text"),
    [
        (lambda build_repo, tmp_path: build_repo({}), 0, CLEAN_VERDICT),
        (non_utf8_filename_repo, 0, CLEAN_VERDICT),
        (debt_and_imports_held_repo, 0, CLEAN_VERDICT),
        (lambda build_repo, tmp_path: tmp_path, 2, "error: not inside a git work tree"),
        (lambda build_repo, tmp_path: build_repo({".env": "A=1\n"}), 1, "findings in 1 area · "),
        (lambda build_repo, tmp_path: build_repo({"\udcff.env": "A=1\n"}), 1, printable("\udcff.env")),
        (deleted_compose_repo, 0, CLEAN_VERDICT),
        (truncated_compose_repo, 2, "✗ files "),
    ],
    ids=[
        "empty-repository",
        "non-utf8-filename",
        "every-area-clean-with-debt-baseline-and-import-contract",
        "not-a-git-repository",
        "tracked-env-file",
        "non-utf8-env-filename-rendered-safely",
        "compose-deleted-from-disk-is-gone",
        "malformed-compose-yaml",
    ],
)
def test_exit_code_tells_clean_from_cannot_judge(build_repo, tmp_path, capsys, arrange, expected_code, expected_text):
    """COMPOSE-5, CLOSING-27, CLOSING-28, CLOSING-29, CLOSING-30: exit 0 is clean, 1 findings and 2 cannot judge, and a tracked
    compose file missing from disk is skipped."""
    code, output = run(capsys, arrange(build_repo, tmp_path))
    assert code == expected_code
    assert expected_text in output


@pytest.mark.integration
def test_quality_tracks_no_env_or_compose_file():
    """The quality repository tracks no env or compose file; the gate job runs its own check over the checkout."""
    root = Path(__file__).resolve().parents[1]
    tracked = subprocess.run(["git", "-C", str(root), "ls-files"], capture_output=True, text=True, check=True).stdout
    assert not [name for name in tracked.splitlines() if is_compose_file(name)]
    assert ".env" not in tracked


@pytest.mark.integration
def test_a_tracked_workflow_missing_from_disk_is_never_handed_to_a_scanner(build_repo, use_mise, served_scanners, capsys):
    """SCANNER-13: a tracked workflow the checkout does not hold is no workflow, so no actionlint is needed."""
    use_mise(lacking(served_scanners, scanners.ACTIONLINT))
    repo = build_repo({".github/workflows/w.yml": "on: push\n"})
    (repo / ".github/workflows/w.yml").unlink()
    code = check_door(repo)
    captured = capsys.readouterr()
    assert (code, is_clean(captured.out)) == (0, True), captured.err


BASELINE = {"quality/baseline.toml": ""}
NEW_DEBT = "def long_one():\n" + "    use(1)\n" * 60 + "    long_one\n"


def config_linked_out_of_the_repository(build_repo, elsewhere):
    repo = build_repo({".env": "A=1\n"})
    (elsewhere / "config.toml").write_text('[gate]\nmandatory_jobs = ["checks"]\n')
    (repo / "quality").mkdir()
    (repo / "quality/config.toml").symlink_to(elsewhere / "config.toml")
    subprocess.run(["git", "-C", str(repo), "add", "quality/config.toml"], check=True)
    return repo


def files(tracked: dict[str, str]):
    return lambda build_repo, elsewhere: build_repo(tracked)


@pytest.mark.integration
@pytest.mark.parametrize(
    ("arrange", "expected_code", "expected_lines", "rows"),
    [
        (files({**BASELINE, ".env": "A=1\n", "src/bad.py": "def broken(:\n"}), 2,
         [f"{refusal_row('debt')}src/bad.py is not valid Python",
          f"{refusal_row('code')}2 reasons",
          "✗ ruff cannot parse src/bad.py",
          "✗ src/bad.py is not valid Python",
          "error: 2 of 7 areas could not check · 2 findings in the others"], [".env"]),
        (config_linked_out_of_the_repository, 2,
         [f"{refusal_row('files')}quality/config.toml resolves outside the repository",
          f"{refusal_row('debt')}quality/config.toml resolves outside the repository",
          f"{refusal_row('secrets')}quality/config.toml resolves outside the repository",
          f"{refusal_row('workflows')}quality/config.toml resolves outside the repository",
          f"{refusal_row('dependencies')}quality/config.toml resolves outside the repository",
          f"{refusal_row('code')}quality/config.toml resolves outside the repository",
          "error: 6 of 7 areas could not check · 1 finding, 1 of them in those areas"], [".env"]),
        (files({**BASELINE, "compose.yaml": "services: [\n", "src/a.py": NEW_DEBT}), 2,
         [f"{refusal_row('files')}cannot read compose.yaml"], ["src/a.py:1"]),
        (files({".env": "A=1\n", **KEPT_CONTRACT, **compose('- "8080:80"')}), 1,
         ["! 3 findings in 1 area · 5 areas clean · debt ceiling measured, not enforced · <1s"], [".env", "compose.yaml"]),
        (files({"compose-\udcff.yaml": compose('- "8080:80"')["compose.yaml"]}), 1, [], [printable("compose-\udcff.yaml")]),
        (files({**BASELINE, "src/\udcff.py": NEW_DEBT}), 1, [], ["src/\\udcff.py:1"]),
        (files({"src/\udcff.py": "def broken(:\n"}), 2,
         [f"{refusal_row('code')}2 reasons",
          "✗ ruff cannot parse src/\\udcff.py",
          "✗ src/\\udcff.py is not valid Python"], []),
    ],
    ids=[
        "an unparsable size rule hides no env-file finding",
        "a secret rule that cannot judge hides no env-file finding",
        "an unreadable compose file hides no size finding",
        "findings in two rules",
        "a non-utf8 compose name",
        "a non-utf8 python name",
        "a non-utf8 python name in the size report",
    ],
)
def test_every_rule_is_judged_and_the_exit_is_the_worst(
    build_repo, elsewhere, capsys, arrange, expected_code, expected_lines, rows
):
    """CHECK-4, CLOSING-12, CLOSING-13, CLOSING-14, CLOSING-27, CLOSING-28: each rule prints its own verdict, one rule's
    refusal hides no other rule's, the exit is the worst verdict's, the error line counts the refused areas and the
    findings, and every path prints backslash-escaped."""
    repo = arrange(build_repo, elsewhere)
    code = check_door(repo, clock=lambda: 0.0)
    captured = capsys.readouterr()
    output = captured.out + captured.err
    assert code == expected_code, output
    assert [line for line in expected_lines if line not in output] == [], output
    repo_findings = [found for rule in (Rule.ENV_FILE, Rule.COMPOSE_PORT, Rule.SIZE) for found in rule_findings(repo, rule)]
    assert [found.location for found in repo_findings] == rows
    assert [len(rows_of(output, found)) for found in repo_findings] == [1] * len(rows), output


@pytest.mark.integration
def test_a_python_file_with_a_non_utf8_name_the_size_rule_cannot_parse_is_one_escaped_note(build_repo, capsys):
    """ROW-41, ROW-43, ROW-16, MASK-4: a Python file the size rule cannot parse is one note row at its escaped path, with the
    note's own event and fact."""
    repo = build_repo({"src/\udcff.py": "def broken(:\n"})
    _, output = run(capsys, repo)
    (note,) = rule_notes(repo, Rule.SIZE)
    assert [(row.event, row.fact) for row in note_rows(output, note.location)] == [(note.event, note.fact)], output


def uncovered_rules() -> list[Rule]:
    """The rules a run judges in a repository that is not covered, in run order: all but the rules a catalogs declaration
    switches on in the `files` area and the logging rule, which a logline declaration switches on."""
    return [
        rule
        for rule in sorted(Rule, key=lambda rule: list(Area).index(rule.area))
        if rule not in {Rule.LITERAL_TEXT, Rule.LOCATOR_TEXT, Rule.LOGGING}
    ]


@pytest.mark.integration
def test_a_run_without_flags_judges_every_rule(build_repo, capsys):
    """CHECK-3, LITERAL-15: no scan is ever skipped, so a plain run judges every rule in run order, the literal-text rule,
    the locator-text rule and the logging rule of a repository that is not covered excepted."""
    verdicts = check_result(build_repo({}), installed_ruff, never_located).verdicts
    assert ([verdict.rule for verdict in verdicts], [verdict.refusal for verdict in verdicts]) == (
        uncovered_rules(),
        [None] * len(uncovered_rules()),
    )


@pytest.mark.integration
def test_a_finding_under_a_rule_its_check_does_not_judge_fails_loud(build_repo, monkeypatch):
    """A finding under a rule the check was not given is never dropped into a clean exit."""
    foreign = Finding("workflow-other", ".env", None, "an unlisted rule", "none", event=FindingEvent.TRACKED)
    monkeypatch.setattr(env_file, "check_env_files", lambda tracked: [foreign])
    repo = build_repo({})
    with pytest.raises(ValueError, match="workflow-other"):
        check_door(repo)


@pytest.mark.integration
def test_a_refusing_workflow_scanner_stops_no_other_workflow_rule(build_repo, served_scanners, elsewhere, capsys):
    """CLOSING-12, CLOSING-14: when actionlint cannot judge, zizmor still runs and its finding prints under its own
    rule; stderr holds the refusal pair alone, its counts the scenario's one refused area and one finding in it."""
    zizmor_report = Path(__file__).parent / "fixtures" / "scanner-outputs" / "zizmor-finding.json"
    fake_scanner(served_scanners, scanners.ACTIONLINT, "echo boom >&2; exit 3")
    locate_zizmor = fake_zizmor(elsewhere, on_scan=f"cat '{zizmor_report}'; exit 12")
    repo = build_repo({".github/workflows/w.yml": "on: push\n"})
    code = check_door(repo, locate_zizmor=locate_zizmor)
    captured = capsys.readouterr()
    assert code == 2
    assert f"{refusal_row('workflows')}actionlint exited 3" in captured.out
    assert [(location, row.event) for location, row in area_finding_rows(captured.out, Area.WORKFLOWS)] == [
        (".github/workflows/w.yml:7", FindingEvent.INSECURE)
    ]
    areas = check_result(repo, locate_zizmor=locate_zizmor).areas
    error, next_line = captured.err.splitlines()
    assert (error, next_line) == (f"error: {cli.refusal_error(areas)}", "next: fix what the ✗ rows name, then run quality check again")
    assert [int(number) for number in re.findall(r"\d+", error)] == [1, len(Area), 1, 1]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("case", "reinstall_shown", "fragment"),
    [
        ("not installed", True, None),
        ("recorded file deleted", True, None),
        ("another version", True, f"zizmor 0.0.1 found, the release pins {installation.required_version('zizmor')}"),
        ("failing version", True, " zizmor version exited 1"),
        ("unpinned", False, str(installation.UnpinnedDependency("zizmor"))),
    ],
)
def test_a_zizmor_quality_cannot_find_or_trust_refuses_only_workflow_security(
    build_repo, served_scanners, elsewhere, monkeypatch, capsys, case, reinstall_shown, fragment
):
    """SCANNER-16, SCANNER-17, SCANNER-18, CHECK-4: a zizmor that is missing, at another version or unable to report
    one cannot judge and names the reinstall command; a pin quality's own metadata lacks names the defect and no
    command; no other rule refuses."""
    repo = build_repo({".env": "A=1\n", ".github/workflows/w.yml": "on: push\n"})
    for name in ("another", "failing", "pinned"):
        (elsewhere / name).mkdir()
    failing = elsewhere / "failing" / "zizmor"
    failing.write_text("#!/bin/sh\nexit 1\n")
    failing.chmod(0o755)
    locators = {
        "not installed": nothing_installed,
        "recorded file deleted": lambda: str(elsewhere / "gone" / "zizmor"),
        "another version": fake_zizmor(elsewhere / "another", "echo '[]'", version="0.0.1"),
        "failing version": lambda: str(failing),
        "unpinned": fake_zizmor(elsewhere / "pinned", "echo '[]'"),
    }
    if case == "unpinned":
        loosen_requirement(elsewhere / "metadata", monkeypatch, "zizmor")
    refusing = [verdict.rule for verdict in check_result(repo, installed_ruff, locators[case]).verdicts if verdict.refusal]
    assert refusing == [Rule.WORKFLOW_SECURITY]
    code = check_door(repo, locate_zizmor=locators[case])
    captured = capsys.readouterr()
    output = captured.out + captured.err
    assert code == 2, output
    assert refused(output, "workflows"), output
    assert env_row_stands(output)
    lines = [line.strip() for line in output.splitlines()]
    expected_once = int(reinstall_shown)
    for choice in scanners.REINSTALL.choices:
        assert (lines.count(choice.text), output.count(choice.text)) == (expected_once, expected_once), output
    assert fragment is None or fragment in output


@pytest.mark.integration
def test_a_zizmor_planted_in_the_scanner_directory_is_never_run(build_repo, served_scanners, elsewhere, capsys):
    """SCANNER-15: the verdict comes from quality's installation, not from the directory mise serves."""
    marker = elsewhere / "ran"
    planted = served_scanners / "zizmor"
    planted.write_text(f"#!/bin/sh\ntouch {marker}\n")
    planted.chmod(0o755)
    (elsewhere / "installed").mkdir()
    repo = build_repo({".github/workflows/w.yml": "on: push\n"})
    code = check_door(repo, locate_zizmor=fake_zizmor(elsewhere / "installed", "echo '[]'"))
    assert (code, marker.exists()) == (0, False), capsys.readouterr()


@pytest.mark.integration
def test_an_index_record_quality_cannot_read_refuses_exactly_the_rules_that_read_index_modes(build_repo, fake_git):
    repo = build_repo({})
    fake_git(r"""case " $* " in *" -s "*) printf '100644 no-tab\0'; exit 0;; esac""")
    verdicts = check_result(repo, installed_ruff, never_located).verdicts
    refused = [(verdict.rule, str(verdict.refusal)) for verdict in verdicts if verdict.refusal is not None]
    assert [rule for rule, _ in refused] == [
        "file-suffix", "script-name", "script-header", "test-layout", "test-import", "python-floor", "naming", "pytest-random", "vitest-random", "pytest-durations", "coverage-floor", "python-security", "python-print", "private-name", "dead-code",
    ]
    assert all("git ls-files -s printed an index record quality cannot read" in reason for _, reason in refused)


def finding_of(rule: Rule) -> Finding:
    return Finding(rule, "a", None, "reason", "fix", event=FindingEvent.TRACKED)


def area_of(*verdicts: check.RuleVerdict) -> check.AreaVerdict:
    return check.AreaVerdict(Area.FILES, verdicts)


@pytest.mark.parametrize(
    ("verdicts", "expected"),
    [
        ([check.RuleVerdict(Rule.ENV_FILE), check.RuleVerdict(Rule.COMPOSE_PORT)], check.Outcome.CLEAN),
        ([check.RuleVerdict(Rule.SIZE, measured_only=True), check.RuleVerdict(Rule.CLONE)], check.Outcome.MEASURED_ONLY),
        ([check.RuleVerdict(Rule.SIZE, measured_only=True), check.RuleVerdict(Rule.CLONE, (finding_of(Rule.CLONE),))], check.Outcome.FINDINGS),
        ([check.RuleVerdict(Rule.ENV_FILE, (finding_of(Rule.ENV_FILE),)), check.RuleVerdict(Rule.COMPOSE_PORT, refusal=Unparsable("x"))], check.Outcome.UNPARSABLE),
        ([check.RuleVerdict(Rule.ENV_FILE, refusal=Unparsable("x")), check.RuleVerdict(Rule.COMPOSE_PORT, refusal=CannotJudge("y"))], check.Outcome.CANNOT_JUDGE),
    ],
    ids=["clean", "measured only", "a finding beats measured only", "a refusal beats a finding", "the worst refusal"],
)
def test_an_area_is_as_bad_as_its_worst_rule(verdicts, expected):
    """CHECK-5."""
    assert area_of(*verdicts).outcome is expected


def test_a_measured_only_rule_with_a_finding_is_a_finding():
    assert check.RuleVerdict(Rule.CLONE, (finding_of(Rule.CLONE),), measured_only=True).outcome is check.Outcome.FINDINGS


def test_an_area_keeps_the_findings_of_its_rules_also_when_one_of_them_refused():
    kept = finding_of(Rule.ENV_FILE)
    area = area_of(check.RuleVerdict(Rule.ENV_FILE, (kept,)), check.RuleVerdict(Rule.COMPOSE_PORT, refusal=CannotJudge("y")))
    assert area.findings == (kept,)


def test_an_area_names_each_distinct_reason_once_in_run_order():
    area = area_of(
        check.RuleVerdict(Rule.ENV_FILE, refusal=CannotJudge("second")),
        check.RuleVerdict(Rule.COMPOSE_PORT, refusal=CannotJudge("first")),
        check.RuleVerdict(Rule.CLAUDE_MD, refusal=Unparsable("second")),
    )
    assert area.reasons == (Reason("second"), Reason("first"))


def test_an_area_keeps_two_reasons_with_one_fact_apart_when_their_steps_differ():
    area = area_of(
        check.RuleVerdict(Rule.ENV_FILE, refusal=CannotJudge("same", (Command("one"),))),
        check.RuleVerdict(Rule.COMPOSE_PORT, refusal=CannotJudge("same", (Command("two"),))),
        check.RuleVerdict(Rule.CLAUDE_MD, refusal=CannotJudge("same", (Command("one"),))),
    )
    assert area.reasons == (Reason("same", (Command("one"),)), Reason("same", (Command("two"),)))


@pytest.mark.parametrize(
    ("verdicts", "expected"),
    [
        ([check.RuleVerdict(Rule.SIZE, measured_only=True), check.RuleVerdict(Rule.CLONE, measured_only=True)], check.Measurement.MEASURED_ONLY),
        ([check.RuleVerdict(Rule.SIZE), check.RuleVerdict(Rule.CLONE, measured_only=True)], check.Measurement.PARTLY_MEASURED_ONLY),
        ([check.RuleVerdict(Rule.SIZE, refusal=CannotJudge("x")), check.RuleVerdict(Rule.CLONE, measured_only=True)], check.Measurement.MEASURED_ONLY),
        ([check.RuleVerdict(Rule.SIZE), check.RuleVerdict(Rule.CLONE)], check.Measurement.ENFORCED),
    ],
    ids=["all", "some", "the rules that judged", "none"],
)
def test_an_area_tells_whether_all_or_some_of_its_judging_rules_only_measured(verdicts, expected):
    assert area_of(*verdicts).measurement is expected


@pytest.mark.parametrize(
    ("rule", "named_not_fixed"),
    [(Rule.JOB_TIMEOUT, True), (Rule.SPEC_CITATION, False)],
    ids=["a job-timeout refusal the fix shares", "a spec-citation refusal the fix shares"],
)
def test_only_a_rule_the_fix_reads_through_shares_the_fixs_refusal_as_not_fixed(rule, named_not_fixed):
    area = check.AreaVerdict(Area.DEBT, (check.RuleVerdict(rule, refusal=CannotJudge("same")),), ceiling=CannotJudge("same"))
    assert area.only_the_fix_refused is named_not_fixed


@pytest.mark.integration
def test_a_run_reads_the_baseline_once(build_repo, monkeypatch):
    reads = []
    read = baseline_file.read_baseline
    monkeypatch.setattr(baseline_file, "read_baseline", lambda root: reads.append(root) or read(root))
    check_result(build_repo({BASELINE_PATH: "[clones]\n"}), installed_ruff, never_located)
    assert len(reads) == 1


@pytest.mark.integration
def test_a_run_holds_one_area_verdict_per_area_in_area_order(build_repo):
    """ROW-8: a run holds one area verdict per area, in the order the rows stand."""
    result = check_result(build_repo({}), installed_ruff, never_located)
    assert [verdict.area for verdict in result.areas] == list(Area)
    assert [rule for area in result.areas for rule in (v.rule for v in area.verdicts)] == uncovered_rules()


@pytest.mark.integration
def test_the_run_hands_each_area_to_its_reporter_once_in_row_order(build_repo):
    """ROW-8: a run hands each area to its reporter once, in the order the rows stand."""
    reported = []
    result = check.judge_repository(build_repo({}), installed_ruff, never_located, lambda verdict, tracked_paths: reported.append((verdict, tracked_paths)), lambda _area, _scanner: nullcontext())
    assert [verdict.area for verdict, _ in reported] == list(Area)
    assert reported == [(area, result.tracked_paths) for area in result.areas]


def events_of_run(build_repo, tmp_path, **keywords) -> list[tuple]:
    """Every live line raised and lowered and every row reported by one run over a repository holding all five scanned kinds."""
    repo = build_repo({".github/workflows/w.yml": "on: push\n", "uv.lock": uv_lock(), "src/a.py": "use(1)\n"})
    locate_zizmor = fake_zizmor(tmp_path / "zizmor", "echo '[]'")
    events = []

    @contextmanager
    def running(area, scanner):
        events.append(("up", area, scanner))
        yield
        events.append(("down", area, scanner))

    check.judge_repository(repo, installed_ruff, locate_zizmor, lambda verdict, _tracked_paths: events.append(("row", verdict.area)), running, **keywords)
    return events


@pytest.mark.integration
def test_the_run_takes_each_scanner_s_line_down_before_it_reports_its_area(build_repo, tmp_path):
    workflow_scanners = [scanner.name for scanner in scanners.WORKFLOW_SCANNERS.values()]
    scanned = [
        (Area.SECRETS, [scanners.GITLEAKS]),
        (Area.WORKFLOWS, workflow_scanners),
        (Area.DEPENDENCIES, [scanners.OSV_SCANNER]),
        (Area.CODE, [scanners.RUFF]),
    ]
    expected = [("row", Area.FILES), ("row", Area.DEBT), ("row", Area.IMPORTS)]
    for area, names in scanned:
        expected += [event for name in names for event in (("up", area, name), ("down", area, name))]
        expected.append(("row", area))
    assert events_of_run(build_repo, tmp_path) == expected


@pytest.mark.integration
def test_the_run_holds_the_line_up_only_around_a_named_areas_scanners(build_repo, tmp_path):
    expected = [
        ("up", Area.SECRETS, scanners.GITLEAKS),
        ("down", Area.SECRETS, scanners.GITLEAKS),
        ("row", Area.SECRETS),
        ("up", Area.CODE, scanners.RUFF),
        ("down", Area.CODE, scanners.RUFF),
        ("row", Area.CODE),
    ]
    assert events_of_run(build_repo, tmp_path, named=(Area.CODE, Area.SECRETS)) == expected


@pytest.mark.integration
def test_every_rule_a_malformed_config_refuses_carries_its_fact_and_its_example_as_fields(build_repo):
    """REFUSAL-24, REFUSAL-20: the adapter turns a ConfigError into a refusal whose reason holds the error's fact and an
    Example step; the refusals of one run are all the same reason."""
    repo = build_repo({"quality/config.toml": GATE + generated_config(job="other")})
    reasons = {verdict.refusal.reason for area in check_result(repo, installed_ruff, never_located).areas for verdict in area.verdicts if verdict.refusal}
    fact = f"{config_entries.CONFIG_PATH} [[size.generated]] entry 1 needs job as one of [gate] mandatory_jobs, the job whose generator check proves the file"
    assert reasons == {Reason(fact, (Example(report.CONFIG_EXAMPLE_LABEL, config.GENERATED_FILE_EXAMPLE),))}


@pytest.mark.integration
def test_a_config_refusal_without_an_example_carries_no_step(build_repo):
    """REFUSAL-19: an error without an example becomes a refusal without a step."""
    repo = build_repo({"quality/config.toml": "[secrets]\nignore = []\n"})
    reasons = {verdict.refusal.reason for area in check_result(repo, installed_ruff, never_located).areas for verdict in area.verdicts if verdict.refusal}
    assert reasons == {Reason(f"{config_entries.CONFIG_PATH} has unknown key ignore in [secrets] - only allow exists")}


def check_over(build_repo, capsys, refusal: Refusal) -> tuple[int, list[str], list[str]]:
    repo = build_repo({".env": "A=1\n", **({} if refusal.directory else {"quality/config.toml": refusal.text})})
    if refusal.directory:
        (repo / "quality" / "config.toml").mkdir(parents=True)
    code = check_door(repo, clock=lambda: 0.0)
    captured = capsys.readouterr()
    return code, captured.out.splitlines(), captured.err.splitlines()


@pytest.mark.integration
@pytest.mark.parametrize("refusal", check_refusals(), ids=lambda refusal: refusal.id)
def test_check_names_a_config_refusal_on_its_rows_and_shows_the_example_once_under_next(build_repo, capsys, refusal):
    """REFUSAL-24, REFUSAL-8, REFUSAL-15, REFUSAL-16, REFUSAL-17, REFUSAL-19, REFUSAL-20, CHECK-9: each area that reads the
    refused table ends its row in the fact and no other area is refused; the example's label and lines stand once on
    stderr, four spaces deep, each line whole; a refusal without one gets the general instruction and no label."""
    code, out, err = check_over(build_repo, capsys, refusal)
    assert code == 2
    assert {area: f"{refusal_row(area)}{refusal.fact}" in out for area in DOCUMENT_AREAS} == {area: area in refusal.areas for area in DOCUMENT_AREAS}, out
    assert env_row_stands("\n".join(out))
    label = f"next: {report.CONFIG_EXAMPLE_LABEL}:"
    if refusal.example is None:
        assert f"next: {cli.REFUSED_AREAS_NEXT.text}" in err
        assert label not in err
        return
    indented = [f"    {line}" for line in refusal.example]
    assert err.count(label) == 1
    start = err.index(label) + 1
    assert err[start:start + len(indented)] == indented
    assert not set(indented) & set(out)
    assert Counter(line for line in err if line in indented) == Counter(indented)


@pytest.mark.integration
def test_a_root_entry_without_ends_refuses_the_files_row_alone(build_repo, capsys):
    """CHECK-9, ROOT-15, REFUSAL-24: a `[[root.allow]]` entry without `ends` refuses the `files` row with its fact and
    shows the example once; the other areas run, and the env-file rule still judges."""
    entry = '[[root.allow]]\nentry = "specs/"\nreason = "r"\n'
    code, out, err = check_streams(capsys, build_repo({".env": "A=1\n", "quality/config.toml": GATE + entry}))
    fact = f"{config_entries.CONFIG_PATH} [[root.allow]] entry 1 needs {ENDS_NEED}"
    refused = [area for area in DOCUMENT_AREAS if f"{refusal_row(area)}" in out]
    shown = err.count(f"next: {report.CONFIG_EXAMPLE_LABEL}:")
    assert (code, refused, f"{refusal_row('files')}{fact}" in out, env_row_stands(out), shown) == (2, ["files"], True, True, 1)
    assert err.count(copy_block(config_allowances.ROOT_ALLOWANCE_EXAMPLE)) == 1


GATE_REFUSALS = [
    pytest.param(refusal.text, id=refusal.id)
    for refusal in all_refusals()
    if refusal.loaders == GATE_ONLY and refusal.text is not None and refusal.text.startswith(("[gate", "gate"))
]


@pytest.mark.integration
@pytest.mark.parametrize("gate", GATE_REFUSALS)
def test_check_refuses_no_row_for_a_gate_error_and_reads_mandatory_jobs_leniently(build_repo, capsys, gate):
    """CHECK-10: a [gate] error neither refuses a row nor stops the run; the check reads only mandatory_jobs, leniently."""
    code, out, err = check_streams(capsys, build_repo({config_entries.CONFIG_PATH: gate}))
    assert code == 0
    assert CLEAN_VERDICT in out
    assert "✗" not in out + err


@pytest.mark.integration
def test_a_path_in_conflict_counts_once_among_the_tracked_paths(build_repo):
    """ROW-36: git lists an unmerged path once per stage; the extent counts distinct paths."""
    repo = build_repo({"README.md": "x\n", "a.txt": "x\n"})
    blob = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD:a.txt"], capture_output=True, text=True, check=True).stdout.strip()
    stages = "".join(f"100644 {blob} {stage}\ta.txt\n" for stage in (1, 2, 3))
    subprocess.run(["git", "-C", str(repo), "update-index", "--index-info"], input=f"0 {'0' * 40}\ta.txt\n{stages}", text=True, check=True)
    assert check_result(repo, installed_ruff, cli.INSTALLED_ZIZMOR).tracked_paths == 2


SCANNER_OF_RULE = {
    Rule.LEAK: scanners.GITLEAKS,
    Rule.WORKFLOW_LINT: scanners.ACTIONLINT,
    Rule.WORKFLOW_SECURITY: scanners.ZIZMOR,
    Rule.ADVISORY: scanners.OSV_SCANNER,
    Rule.PYTHON_SECURITY: scanners.RUFF,
    Rule.PYTHON_PRINT: scanners.RUFF,
}
SCANNER_NAMES = tuple(dict.fromkeys(SCANNER_OF_RULE.values()))
DEADLINE_RULES = tuple(SCANNER_OF_RULE)
DEADLINE_FILES = {".github/workflows/w.yml": "on: push\n", "uv.lock": uv_lock(), "src/p/a.py": "use(1)\n"}


class Locators(NamedTuple):
    zizmor: Callable[[], str]
    ruff: Callable[[], str]


def stub_scanners(
    served_scanners, directory, on_scan: dict[str, str], on_version: dict[str, str] | None = None
) -> Locators:
    """Replaces every scanner of a run by a stub that runs its `on_scan` (shell) for a scan and its `on_version` (shell,
    nothing by default) after it printed its version, and returns the zizmor and ruff locators."""
    after_version = {name: "exit 0" for name in SCANNER_NAMES} | (on_version or {})
    fake_gitleaks(served_scanners, on_scan=on_scan[scanners.GITLEAKS], on_version=after_version[scanners.GITLEAKS])
    for name in (scanners.ACTIONLINT, scanners.OSV_SCANNER):
        fake_scanner(served_scanners, name, on_scan[name], on_version=after_version[name])
    directory.mkdir()
    ruff = str(fake_ruff(directory, on_scan[scanners.RUFF], on_version=after_version[scanners.RUFF]))
    zizmor = fake_zizmor(directory / "zizmor", on_scan[scanners.ZIZMOR], on_version=after_version[scanners.ZIZMOR])
    return Locators(zizmor, lambda: ruff)


@pytest.fixture
def database_requests(monkeypatch) -> Iterator[list[str]]:
    """The paths a local advisory database server was asked for; the gate's database root points at it."""
    paths: list[str] = []

    class Recording(BaseHTTPRequestHandler):
        def do_GET(self):
            paths.append(self.path)
            self.send_error(404)

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Recording)
    serving = threading.Thread(target=server.serve_forever)
    serving.start()
    monkeypatch.setattr(advisories, "DATABASE_ROOT", f"http://127.0.0.1:{server.server_address[1]}")
    yield paths
    server.shutdown()
    serving.join()
    server.server_close()


@pytest.mark.integration
def test_a_rule_with_no_time_left_starts_no_scan_and_cannot_judge(
    build_repo, served_scanners, use_mise, tmp_path, fake_git, database_requests
):
    """SCANNER-20, REFUSAL-22, REFUSAL-12, REFUSAL-4: with the run's time spent mise, gitleaks, actionlint, zizmor,
    osv-scanner and ruff start nothing (no locate call, no version call, no scan), no mirror is cloned, no database is
    requested, and each rule cannot judge in the spent wording with no step of its own; python-security and
    python-print share one fact."""
    started = tmp_path / "started"
    fake_git(f'case "$*" in *clone*) echo clone >> {started};; esac')
    stubs = dict.fromkeys(SCANNER_NAMES, f"echo scan >> {started}")
    versions = dict.fromkeys(SCANNER_NAMES, f"echo version >> {started}")
    locators = stub_scanners(served_scanners, tmp_path / "stubs", stubs, versions)
    use_mise(f"echo which >> {started}\n{serving(served_scanners)}")
    repo = build_repo(DEADLINE_FILES)
    refused_rules = refusals(repo, locators.ruff, locators.zizmor, clock_past_the_deadline())
    assert refused_rules == dict.fromkeys(
        DEADLINE_RULES, f"the run's {deadline.RUN_DEADLINE_SECONDS} seconds are spent"
    )
    assert not started.exists()
    assert database_requests == []


@pytest.mark.integration
@pytest.mark.parametrize("rule", DEADLINE_RULES, ids=lambda rule: rule.value)
def test_a_scanner_still_running_when_the_time_ends_is_stopped_and_its_rule_cannot_judge(
    build_repo, served_scanners, tmp_path, monkeypatch, rule
):
    """SCANNER-19, SCANNER-20, REFUSAL-22, ADVISORY-14: a scanner that outlives the run's deadline is stopped, with its
    child, and its rule cannot judge in the cut wording."""
    child = tmp_path / "child"
    scanner = SCANNER_OF_RULE[rule]
    clean = CLEAN_SCANS | {scanners.ZIZMOR: "echo '[]'", scanners.RUFF: "echo '[]'"}
    locators = stub_scanners(
        served_scanners, tmp_path / "stubs", clean | {scanner: f"sleep 30 & echo $! > {child}; wait"}
    )
    monkeypatch.setattr(deadline, "RUN_DEADLINE_SECONDS", 2)
    repo = build_repo(DEADLINE_FILES)
    started = time.monotonic()
    result = check.judge_repository(
        repo,
        locators.ruff,
        locators.zizmor,
        lambda _verdict, _tracked_paths: None,
        lambda _area, _scanner: nullcontext(),
        named=[rule.area],
    )
    assert time.monotonic() - started < 10
    assert refusals_of(result)[rule] == f"{scanner} did not finish within the run's 2 seconds"
    if rule is Rule.LEAK:
        assert process_is_gone(int(child.read_text()))


LOCATED_BY_MISE = (scanners.GITLEAKS, scanners.ACTIONLINT, scanners.OSV_SCANNER)


@pytest.mark.integration
@pytest.mark.parametrize("rule", DEADLINE_RULES, ids=lambda rule: rule.value)
def test_a_locate_or_version_call_still_running_when_the_time_ends_is_stopped_and_brings_no_step(
    build_repo, served_scanners, use_mise, tmp_path, monkeypatch, rule
):
    """SCANNER-19, SCANNER-20, REFUSAL-22: a `mise which` (for gitleaks, actionlint, osv-scanner) or a `--version` call
    (for zizmor and ruff) that outlives the run's deadline is stopped, and its rule cannot judge in the cut wording
    with mise or the scanner as subject and no install or reinstall step."""
    scanner = SCANNER_OF_RULE[rule]
    hanging = "exec sleep 30"
    clean = CLEAN_SCANS | {scanners.ZIZMOR: "echo '[]'", scanners.RUFF: "echo '[]'"}
    locators = stub_scanners(served_scanners, tmp_path / "stubs", clean, {scanner: hanging})
    located_by_mise = scanner in LOCATED_BY_MISE
    if located_by_mise:
        use_mise(f'case "$4" in {scanner}) {hanging};; esac\n{serving(served_scanners)}')
    monkeypatch.setattr(deadline, "RUN_DEADLINE_SECONDS", 2)
    repo = build_repo(DEADLINE_FILES)
    started = time.monotonic()
    result = check.judge_repository(
        repo, locators.ruff, locators.zizmor, lambda _verdict, _tracked_paths: None,
        lambda _area, _scanner: nullcontext(), named=[rule.area, Area.FILES],
    )
    assert time.monotonic() - started < 10
    files_row = next(area for area in result.areas if area.area is Area.FILES)
    assert files_row.verdicts
    assert all(verdict.refusal is None for verdict in files_row.verdicts)
    subject = "mise" if located_by_mise else scanner
    assert refusals_of(result)[rule] == f"{subject} did not finish within the run's 2 seconds"


@pytest.mark.parametrize(
    ("verdicts", "expected"),
    [
        ((check.RuleVerdict(Rule.SIZE, measured_only=True), check.RuleVerdict(Rule.TEST_TWIN)), check.Measurement.MEASURED_ONLY),
        ((check.RuleVerdict(Rule.SIZE), check.RuleVerdict(Rule.TEST_TWIN)), check.Measurement.ENFORCED),
        ((check.RuleVerdict(Rule.SIZE, measured_only=True), check.RuleVerdict(Rule.LOGGING)), check.Measurement.MEASURED_ONLY),
        ((check.RuleVerdict(Rule.SIZE), check.RuleVerdict(Rule.LOGGING, measured_only=True)), check.Measurement.ENFORCED),
        ((check.RuleVerdict(Rule.SIZE, measured_only=True), check.RuleVerdict(Rule.CLONE)), check.Measurement.PARTLY_MEASURED_ONLY),
        ((check.RuleVerdict(Rule.SIZE, measured_only=True), check.RuleVerdict(Rule.SPEC_CITATION)), check.Measurement.MEASURED_ONLY),
        ((check.RuleVerdict(Rule.SIZE), check.RuleVerdict(Rule.TEST_TWIN, measured_only=True)), check.Measurement.ENFORCED),
    ],
    ids=[
        "a report-only rule beside a measured one",
        "a report-only rule beside an enforced one",
        "another report-only rule beside a measured one",
        "another measured report-only rule beside an enforced one",
        "a rule with a switch change counts",
        "an always-on rule beside a measured one",
        "a measured rule that stands as a note without its table beside an enforced one",
    ],
)
def test_a_rule_that_only_reports_stands_as_a_note_or_is_always_on_leaves_the_area_measurement_alone(verdicts, expected):
    """TWIN-24, CITE-27."""
    assert check.AreaVerdict(Area.DEBT, verdicts).measurement is expected
