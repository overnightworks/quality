import os
import re
import shlex
import subprocess
import sys
import unicodedata
from pathlib import Path

import pytest

from quality import architecture, baseline_file, check, cli, config_allowances, pin, scanners
from quality.baseline_file import BASELINE_PATH
from quality.output import SEPARATOR, Glyph
from quality.report import FindingEvent, NoteEvent, printable
from quality.rules import Area, Rule
from tests.support.architecture import FORBIDDEN, KEPT_CONTRACT, SHOP_DB_IMPORTS_WEB, toml
from tests.support.check import (
    CASE_TWO,
    CLEAN_VERDICT,
    ROOT_ALLOWS_ENV,
    NoteLine,
    area_block,
    area_fact,
    area_finding_rows,
    area_row,
    assert_every_line_starts_with_the_door,
    assert_row_prints_finding,
    check_result,
    compose_services,
    env_row_stands,
    extent_counts,
    finding_rows,
    frame_run,
    leading_count,
    recorded_entries,
    rows_of,
    rule_findings,
    stop_token,
)
from tests.support.clones import function
from tests.support.door import CHECK_WORD, FIX_WORDS, MODULE_DOOR, check_door, door_in
from tests.support.layout import UNCOVERED_CODE_RULE_COUNT, UNCOVERED_FILES_RULE_COUNT
from tests.support.merge import ONE_JOB
from tests.support.scanners import fake_scanner, lacking
from tests.support.secrets import FAKE_KEY, allow_config
from tests.support.source_code import long_function
from tests.support.terminal import Terminal, without_sgr

pytestmark = pytest.mark.integration

CLOSED_STDOUT = 'exec "$@" >&-'
CLOSED_STDERR = 'exec "$@" 2>&-'


def run_door(*arguments: str, cwd: Path, actions: str | None = "true", shell: str | None = None):
    environment = {key: value for key, value in os.environ.items() if key != "GITHUB_ACTIONS"}
    if actions is not None:
        environment["GITHUB_ACTIONS"] = actions
    command = [*MODULE_DOOR, *arguments] if shell is None else ["sh", "-c", shell, "sh", *MODULE_DOOR, *arguments]
    return subprocess.run(command, cwd=cwd, env=environment, capture_output=True, text=True, check=False)




@pytest.fixture
def broken_compose_repo(build_repo) -> Path:
    return build_repo({"compose.yaml": "services: [\n"})




def test_both_streams_start_with_the_same_stop_and_nothing_resumes_it(clean_repo):
    """MASK-14, MASK-16: both streams start with the same stop, the rest equals a run outside Actions, and no line lifts it."""
    local = run_door(CHECK_WORD, cwd=clean_repo, actions=None)
    actions = run_door(CHECK_WORD, cwd=clean_repo)
    token = stop_token(actions.stdout)
    assert stop_token(actions.stderr) == token
    *actions_lines, actions_verdict = actions.stdout.split("\n", 1)[1].splitlines()
    *local_lines, local_verdict = local.stdout.splitlines()
    assert actions_lines == local_lines
    assert actions_verdict.rpartition(SEPARATOR)[0] == local_verdict.rpartition(SEPARATOR)[0]  # the verdict line ends in each run's own duration
    assert actions_verdict.startswith(CLEAN_VERDICT)
    assert actions.stderr.split("\n", 1)[1] == local.stderr
    assert f"::{token}::" not in actions.stdout + actions.stderr
    assert actions.returncode == local.returncode


def test_every_run_draws_a_new_token(clean_repo):
    """MASK-15: every run draws a new token."""
    tokens = {stop_token(run_door(CHECK_WORD, cwd=clean_repo).stdout) for _ in range(2)}
    assert len(tokens) == 2


@pytest.mark.parametrize("actions", [None, "false", "TRUE", ""], ids=["unset", "false", "upper case", "empty"])
def test_outside_actions_the_door_prints_no_stop(clean_repo, actions):
    """MASK-14: unless GITHUB_ACTIONS is exactly true (unset, false, upper case, empty) the door prints no stop."""
    done = run_door(CHECK_WORD, cwd=clean_repo, actions=actions)
    assert "stop-commands" not in done.stdout + done.stderr


def test_main_alone_prints_no_stop(clean_repo, monkeypatch, capsys):
    """The stop belongs to the process entry: main alone prints none."""
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    check_door(clean_repo)
    captured = capsys.readouterr()
    assert "stop-commands" not in captured.out + captured.err


def test_a_closed_stdout_leaves_the_stop_and_the_verdict_on_stderr(broken_compose_repo):
    """MASK-14: with stdout closed the stop and the pair stand on stderr."""
    done = run_door(CHECK_WORD, cwd=broken_compose_repo, shell=CLOSED_STDOUT)
    stop_token(done.stderr)
    assert (done.returncode, "error: 1 of 7 areas could not check" in done.stderr) == (2, True)


def test_a_closed_stderr_keeps_the_stop_on_stdout_and_the_exit(broken_compose_repo):
    """MASK-14: with stderr closed the stop stays on stdout and the exit is the run's own."""
    local = run_door(CHECK_WORD, cwd=broken_compose_repo, actions=None, shell=CLOSED_STDERR)
    done = run_door(CHECK_WORD, cwd=broken_compose_repo, shell=CLOSED_STDERR)
    stop_token(done.stdout)
    assert done.stdout.split("\n", 1)[1] == local.stdout
    assert done.returncode == local.returncode == 2


@pytest.mark.parametrize(
    ("arguments", "own_refusal"),
    [(("sonar", "properties"), "SONAR_TOKEN"), (("sonar", "scanner"), "SCANNER_VERSION is not set")],
    ids=["sonar properties", "sonar scanner"],
)
def test_other_doors_start_with_the_stop_too(clean_repo, arguments, own_refusal):
    """MASK-14: the other doors start with the stop too, and each runs its own door."""
    done = run_door(*arguments, cwd=clean_repo)
    assert stop_token(done.stdout) == stop_token(done.stderr)
    assert own_refusal in done.stderr














def door_lines(capsys, *arguments: str, cwd: Path = Path(".")) -> tuple[int, list[str]]:
    """The exit code and every line the door printed to either stream, split on the line feed only."""
    code = door_in(cwd, *arguments)
    captured = capsys.readouterr()
    return code, (captured.out + captured.err).split("\n")




ENV_NAME_CASES = [
    ("x\n::warning::injected.env", "x\\x0a::warning::injected.env"),
    ("cr\rfake.env", "cr\\x0dfake.env"),
    ("esc\x1b[31mred.env", "esc\\x1b[31mred.env"),
    ("tab\tx.env", "tab\\x09x.env"),
    ("del\x7fx.env", "del\\x7fx.env"),
    ("nel\x85x.env", "nel\\x85x.env"),
    (".env.\u202eelpmaxe\u202c", ".env.\\u202eelpmaxe\\u202c"),
    ("ls\u2028x.env", "ls\\u2028x.env"),
]


@pytest.mark.parametrize(("name", "escaped"), ENV_NAME_CASES, ids=[escaped for _, escaped in ENV_NAME_CASES])
def test_an_env_name_with_a_control_format_or_separator_character_prints_as_one_escaped_line(build_repo, capsys, name, escaped):
    """MASK-2, MASK-6, MASK-7: one row with the name escaped, equal to the rule runner's finding."""
    repo = build_repo({name: "A=1\n"})
    code, lines = door_lines(capsys, CHECK_WORD, cwd=repo)
    (finding,) = rule_findings(repo, Rule.ENV_FILE)
    assert (code, finding.location) == (1, escaped)
    assert_row_prints_finding(*rows_of("\n".join(lines), finding), finding)
    assert_every_line_starts_with_the_door(lines)


FILE_AND_RAISE = "web\n  File \"a.py\", line 1, in b\n  raise E('forged')\nx"


@pytest.mark.parametrize(
    ("services", "escaped_text"),
    [
        ([("web\n::error::svc", "8080:80")], ["web\\x0a::error::svc", "8080:80"]),
        ([("svc", "5432:5432\n::error::port")], ["svc", "5432:5432\\x0a::error::port"]),
        ([(FILE_AND_RAISE, "0.0.0.0:80:80")], ["web\\x0a  File \"a.py\", line 1, in b\\x0a  raise E('forged')\\x0ax"]),
    ],
    ids=["service name", "port text", "File and raise lines"],
)
def test_a_compose_finding_with_a_control_character_is_one_escaped_row(build_repo, capsys, services, escaped_text):
    """MASK-2, MASK-6: the service and the port text print escaped in the finding's own row."""
    repo = build_repo(compose_services(*services))
    code, lines = door_lines(capsys, CHECK_WORD, cwd=repo)
    (finding,) = rule_findings(repo, Rule.COMPOSE_PORT)
    (row,) = finding_rows("\n".join(lines), finding.location)
    assert code == 1
    assert_row_prints_finding(row, finding)
    assert all(text in row.fact for text in escaped_text)
    assert_every_line_starts_with_the_door(lines)


@pytest.mark.parametrize(
    ("files", "refusal_start"),
    [
        ({"a\n::error::x.compose.yaml": "services: [\n"}, "  ✗ files         not checked    cannot read a\\x0a::error::x.compose.yaml: line 2, "),
        (
            {**SHOP_DB_IMPORTS_WEB, ".importlinter": "[importlinter]\nroot_packages =\n    shop\n\n[importlinter:contract:a\n::error::c]\nname = x\n"},
            "  ✗ imports       not checked    ",
        ),
    ],
    ids=["compose file name", "importlinter section header that echoes"],
)
def test_a_refusal_is_one_escaped_line(build_repo, capsys, files, refusal_start):
    """MASK-3, MASK-6, MASK-10: a refusal naming repository text is one line and exit 2."""
    code, lines = door_lines(capsys, CHECK_WORD, cwd=build_repo(files))
    refusals = [line for line in lines if line.startswith(refusal_start)]
    assert (code, len(refusals)) == (2, 1), lines
    assert_every_line_starts_with_the_door(lines)
    if ".importlinter" in files:
        assert "\\x0a\\x09[line " in refusals[0]
        assert "'::error::c]" in refusals[0]


def test_a_source_name_that_is_not_utf8_is_still_refused_as_one_line(build_repo, capsys):
    """MASK-3, MASK-10: invalid UTF-8 in a tracked source name is refused before import-linter renders it."""
    files = {**SHOP_DB_IMPORTS_WEB, "src/shop/lat\udce9.py": "import shop.web\n", "pyproject.toml": toml(FORBIDDEN)}
    code, lines = door_lines(capsys, CHECK_WORD, cwd=build_repo(files))
    refusals = [line for line in lines if line.startswith("  ✗ imports       not checked    ")]
    assert (code, len(refusals)) == (2, 1), lines
    assert_every_line_starts_with_the_door(lines)


def test_a_scanner_stderr_with_several_lines_prints_as_one_escaped_line(build_repo, served_scanners, capsys):
    """MASK-3, MASK-6, MASK-10: the stderr tail of a failing scanner joins on `\\x0a`, never a line of its own."""
    fake_scanner(served_scanners, "actionlint", on_scan="echo first >&2; echo '::error::second' >&2; exit 2")
    repo = build_repo({"README.md": "x\n", ".github/workflows/w.yml": "on: push\n"})
    code, lines = door_lines(capsys, CHECK_WORD, cwd=repo)
    workflows = area_row("\n".join(lines), Area.WORKFLOWS)
    assert (code, workflows.glyph, workflows.event) == (2, Glyph.COULD_NOT_CHECK, cli.AreaEvent.NOT_CHECKED), lines
    assert [line for line in lines if "first\\x0a::error::second" in line] != []
    assert_every_line_starts_with_the_door(lines)


def test_an_unused_allowance_with_a_control_character_prints_escaped(build_repo, capsys):
    """MASK-4: the unused allowance line names its file escaped."""
    config = allow_config(("aws-access-token", "no\\u001bthere.txt", FAKE_KEY, "stale entry"))
    repo = build_repo({"quality/config.toml": config})
    code, lines = door_lines(capsys, CHECK_WORD, cwd=repo)
    assert code == 0
    (note,) = (line.row for line in area_block("\n".join(lines), "secrets") if isinstance(line, NoteLine))
    assert (note.event, printable("no\x1bthere.txt") in note.fact) == (NoteEvent.UNUSED, True)
    assert_every_line_starts_with_the_door(lines)


def test_a_lowered_entry_for_a_file_with_a_control_character_prints_escaped(build_repo, capsys):
    """MASK-4, MASK-6: the lowered row names the file escaped."""
    held = '[function_lines."src/esc\\u001bape.py"]\nlong_one = 90\n\n[clones]\n'
    repo = build_repo({"src/esc\x1bape.py": long_function(70), BASELINE_PATH: held})
    code, lines = door_lines(capsys, *FIX_WORDS, cwd=repo)
    assert code == 0
    assert "    ✓ src/esc\\x1bape.py:1  lowered  function long_one 90 → 70 lines" in lines
    assert_every_line_starts_with_the_door(lines)


def test_a_fix_refusal_for_a_file_that_is_not_utf8_prints_its_surrogate_escaped(build_repo, capsys):
    """MASK-3, MASK-5, MASK-10: the invalid-UTF-8 branch is one escaped refusal row, exit 2."""
    repo = build_repo({"src/lat\udce9.py": long_function(70)})
    code, lines = door_lines(capsys, *FIX_WORDS, cwd=repo)
    assert code == 2
    assert "  ✗ debt          not fixed      src/lat\\udce9.py is not valid UTF-8, so quality/baseline.toml cannot hold it" in lines
    assert not (repo / BASELINE_PATH).exists()






# The frame: one header row per area, the findings under it, the verdict line or the error and next pair.

CLEAN_FILES = {"README.md": "x\n"}
CLONES_BASELINE = {BASELINE_PATH: "[clones]\n"}
PRINTING = {"src/a.py": 'print("x")\n'}
ZERO_SECONDS = "<1s"




def header(area: Area, glyph: str, event: str, fact: str = "") -> str:
    return f"  {glyph} {area.value:<12}  {event:<14} {fact}".rstrip()


def headers(lines: list[str]) -> list[str]:
    return [line for line in lines if re.match(rf"  [✓!✗·] ({'|'.join(Area)}) ", line)]


def test_a_clean_run_has_seven_clean_rows_in_area_order_and_the_verdict(build_repo, capsys):
    """ROW-8, ROW-9, ROW-11, ROW-12, CLOSING-4, CLOSING-5, ROW-36, ROW-18, ROW-37, ROW-38, ROW-39: a clean run has one clean row per
    area in area order, each with its extent: the files row its rules and distinct tracked paths, the debt row the
    entries and pairs of the ceiling file, the imports row its contracts, the secrets row its commits, the workflows
    row its workflow files and the offline audits, the dependencies row its lockfiles and packages, the code row its
    rules and Python files; the run ends in one verdict line on stdout."""
    tracked = {**CLEAN_FILES, **KEPT_CONTRACT, "src/big.py": long_function(70), BASELINE_PATH: '[function_lines."src/big.py"]\nlong_one = 70\n\n[clones]\n'}
    repo = build_repo(tracked)
    code, out, err = frame_run(capsys, repo)
    files_row = headers(out)[0]
    extent = [int(part.split()[0]) for part in files_row.partition(cli.AreaEvent.CLEAN)[2].split(SEPARATOR)]
    held = baseline_file.read_baseline(repo)
    contracts = architecture.contracts_of({".importlinter": tracked[".importlinter"]}).contracts
    assert [line.split()[1] for line in headers(out)] == list(Area)
    assert (code, out[0], out[-1], err) == (0, headers(out)[0], f"✓ clean · 7 areas · {ZERO_SECONDS}", [])
    assert area_row("\n".join(out), Area.CODE).glyph == Glyph.CLEAN
    assert extent_counts(area_fact("\n".join(out), Area.CODE)) == [UNCOVERED_CODE_RULE_COUNT, sum(name.endswith(".py") for name in tracked)]
    assert extent_counts(area_fact("\n".join(out), Area.DEPENDENCIES)) == [0, 0]
    workflows = area_fact("\n".join(out), Area.WORKFLOWS)
    assert (leading_count(workflows), workflows.endswith(cli.OFFLINE_AUDITS)) == (0, True)
    assert extent == [UNCOVERED_FILES_RULE_COUNT, len(tracked)]
    assert extent_counts(area_fact("\n".join(out), Area.DEBT)) == [len(held.size), len(held.clones)] == [1, 0]
    assert leading_count(area_fact("\n".join(out), Area.IMPORTS)) == len(contracts)
    assert (area_row("\n".join(out), Area.SECRETS).glyph, leading_count(area_fact("\n".join(out), Area.SECRETS))) == (Glyph.CLEAN, 1)


def test_a_run_without_a_baseline_notes_the_debt_as_not_recorded_and_says_it_is_not_enforced(build_repo, capsys):
    """ROW-40, CLOSING-8, CLOSING-30: with no ceiling file the debt row counts the entries over the thresholds and ends in
    the mode measured only, the verdict says `debt ceiling measured, not enforced` and the exit is 0."""
    repo = build_repo({**CLEAN_FILES, **KEPT_CONTRACT, "src/big.py": long_function(70)})
    code, out, err = frame_run(capsys, repo)
    fact = area_fact("\n".join(out), Area.DEBT)
    assert (code, err) == (0, [])
    assert (leading_count(fact), fact.split(SEPARATOR)[-1]) == (recorded_entries(repo), check.Outcome.MEASURED_ONLY.value)
    assert out[-1] == f"✓ clean · 7 areas · debt ceiling measured, not enforced · {ZERO_SECONDS}"


def test_a_baseline_without_clones_is_partly_measured_only(build_repo, capsys):
    """CLOSING-9, ROW-40: a ceiling file with no clones table makes the debt row count the clone pairs and end in the
    partly mode, and the verdict says `debt ceiling partly measured, not enforced`."""
    repo = build_repo({**CLEAN_FILES, **KEPT_CONTRACT, BASELINE_PATH: "", "src/a.py": function("first", "a", "b"), "src/b.py": function("second", "c", "d"), "src/use.py": "use(first, second, b, d)\n"})
    code, out, err = frame_run(capsys, repo)
    fact = area_fact("\n".join(out), Area.DEBT)
    assert (code, err) == (0, [])
    mode = fact.split(SEPARATOR)[-1]
    assert mode.endswith(check.Outcome.MEASURED_ONLY.value)
    assert mode != check.Outcome.MEASURED_ONLY.value
    assert door_in(repo, *FIX_WORDS) == 0
    assert leading_count(fact) == len(baseline_file.read_baseline(repo).clones) == 1
    assert out[-1] == f"✓ clean · 7 areas · debt ceiling partly measured, not enforced · {ZERO_SECONDS}"


def test_findings_in_two_areas_follow_their_rows_and_end_in_the_counted_verdict(build_repo, capsys):
    """ROW-2, ROW-10, CLOSING-6, CLOSING-11: each area's findings stand under its row, which counts them, the subject
    `path:line` right after the glyph, and the findings verdict is followed by no `next:`."""
    code, out, err = frame_run(capsys, build_repo({**CLONES_BASELINE, **KEPT_CONTRACT, **PRINTING, ".env": "A=1\n"}))
    files_row, code_row = out.index(header(Area.FILES, "!", "2 findings")), out.index(header(Area.CODE, "!", "1 finding"))
    assert (code, err) == (1, [])
    assert out[files_row + 1].split()[:2] == [Glyph.NEEDS_YOU, ".env"]
    assert env_row_stands("\n".join(out))
    assert out[code_row + 1].split()[:2] == [Glyph.NEEDS_YOU, "src/a.py:1"]
    assert out[-1] == f"! 3 findings in 2 areas · 5 areas clean · {ZERO_SECONDS}"




def test_the_files_block_lists_the_event_rows_in_run_order_with_one_fix_per_run(build_repo, capsys):
    """ROW-19, ROW-2, ROW-3: three rows stand under the files row in run order, the compose pair sharing the fix that
    follows its last row."""
    repo = build_repo({**CASE_TWO, **ROOT_ALLOWS_ENV})
    code, out, err = frame_run(capsys, repo)
    env_finding, *compose_findings = rule_findings(repo, Rule.ENV_FILE) + rule_findings(repo, Rule.COMPOSE_PORT)
    (env_row,) = finding_rows("\n".join(out), ".env")
    first, second = finding_rows("\n".join(out), "compose.yaml")
    files_row = out.index(header(Area.FILES, "!", "3 findings"))
    assert (code, err, compose_findings[0].fix) == (1, [], compose_findings[1].fix)
    assert [row.fix_follows for row in (env_row, first, second)] == [True, False, True]
    assert env_row.indent == first.indent == second.indent > len(out[files_row]) - len(out[files_row].lstrip())
    assert out[files_row + 1].split()[1] == ".env"
    assert out[files_row + 3].split()[1] == out[files_row + 4].split()[1] == compose_findings[0].location
    for row, finding in zip((env_row, first, second), [env_finding, *compose_findings], strict=True):
        assert_row_prints_finding(row, finding)


def test_the_files_block_lists_every_finding_in_run_order_python_floor_last_then_the_notes(build_repo, capsys):
    """ROW-19, ROW-42, ROW-10: the files rows stand in the rule runner's order, the notes after the last finding, and the area
    row counts the findings."""
    floor = '[project]\nrequires-python = ">=3.12"\n'
    allowance = f'{config_allowances.PYTHON_ALLOWANCE_HEADING}\npath = "src/s/pyproject.toml"\nreason = "r"\n'
    tracked = {".env": "A=1\n", "CLAUDE.md": "own\n", "notes.txt": "x\n", "docs/NOTES": "x\n", "pyproject.toml": floor,
               "src/s/pyproject.toml": floor, "quality/config.toml": ONE_JOB + allowance}
    repo = build_repo(tracked)
    code, out, _ = frame_run(capsys, repo)
    files = next(verdict for verdict in check_result(repo, cli.INSTALLED_RUFF, cli.INSTALLED_ZIZMOR).areas if verdict.area is Area.FILES)
    printed = "\n".join(out)
    start = next(number for number, line in enumerate(out) if line.startswith("  ! files  "))
    end = next(number for number, line in enumerate(out) if number > start and line in headers(out))
    block = [line for line in out[start + 1 : end] if line.lstrip().startswith((Glyph.NEEDS_YOU, Glyph.NOTE, "fix:"))]
    shown = [line.split()[1] for line in block if not line.lstrip().startswith("fix:")]
    assert (code, out[start].endswith(f"{len(files.findings)} findings"), files.findings[-1].rule) == (1, True, Rule.PYTHON_FLOOR)
    assert shown == [candidate.location for candidate in (*files.findings, *files.notes)]
    assert block[-1].split()[0] == Glyph.NOTE
    for finding in files.findings:
        assert_row_prints_finding(*rows_of(printed, finding), finding)


def test_an_area_that_cannot_check_ends_the_run_with_the_pair_and_no_verdict(build_repo, use_mise, served_scanners, capsys):
    """REFUSAL-1, REFUSAL-3, REFUSAL-10, CLOSING-15: a missing scanner is the `✗` row with its reason and a one-step
    `next:`, the other areas' rows stand, and no verdict line follows."""
    use_mise(lacking(served_scanners, scanners.GITLEAKS))
    repo = build_repo({**CLONES_BASELINE, **PRINTING})
    code, out, err = frame_run(capsys, repo)
    unchecked = [line for line in out if line.startswith("  ✗ secrets  ")]
    verdicts = [line for line in out if line.startswith((Glyph.CLEAN, Glyph.NEEDS_YOU))]
    assert (code, len(unchecked), verdicts) == (2, 1, [])
    assert unchecked[0].endswith(f"not checked    mise could not locate {scanners.GITLEAKS} {scanners.pinned_tool(scanners.GITLEAKS).version}")
    assert header(Area.CODE, "!", "1 finding") in out
    assert [location for location, _ in area_finding_rows("\n".join(out), Area.CODE)] == ["src/a.py:1"]
    assert err == [f"error: {cli.refusal_error(check_result(repo).areas)}", f"next: {scanners.install_command()}"]
    assert scanners.install_command() not in "\n".join(out)


def test_findings_in_the_area_that_cannot_check_stay_under_its_row_and_are_counted(build_repo, capsys):
    """REFUSAL-7: a finding in an area that cannot check stays under its `✗` row, and the error line counts the
    findings that stand in such areas."""
    code, out, err = frame_run(capsys, repo := build_repo({".env": "A=1\n", "compose.yaml": "services: [\n"}))
    row = next(number for number, line in enumerate(out) if line.startswith("  ✗ files  "))
    assert code == 2
    assert [line for line in headers(out) if "files" in line and "!" in line] == []
    (env_row,) = rows_of("\n".join(out[row + 1 :]), *rule_findings(repo, Rule.ENV_FILE))
    assert (env_row.event, env_row.fix_follows) == (FindingEvent.TRACKED, True)
    assert re.fullmatch(r"error: 1 of 7 areas could not check · \d+ findings?, \d+ of them in those areas", err[0]), err


def test_two_distinct_reasons_in_one_area_stand_as_sub_lines_in_run_order(build_repo, capsys):
    """REFUSAL-5, REFUSAL-6: distinct reasons in one area make the row say `2 reasons` and stand as `✗` lines below it,
    in run order."""
    code, out, _ = frame_run(capsys, build_repo({"compose.yaml": "services: [\n", "pyproject.toml": '[project]\nrequires-python = "banana"\n'}))
    row = next(number for number, line in enumerate(out) if line.startswith("  ✗ files  "))
    assert code == 2
    assert out[row].endswith("not checked    2 reasons")
    assert [bool(re.match(r"    ✗ \S", line)) for line in out[row + 1 : row + 3]] == [True, True]
    assert "cannot read compose.yaml" in out[row + 1]
    assert "pyproject.toml" in out[row + 2]


def test_one_reason_refusing_rules_in_several_areas_stands_once_in_each(build_repo, capsys):
    """REFUSAL-1, REFUSAL-4, CLOSING-16: a reason that refuses several rules of an area stands once, in each area it
    refuses, and the error line has no finding count where none stands."""
    unknown_table = {"quality/config.toml": "[bogus]\nx = 1\n"}
    code, out, err = frame_run(capsys, build_repo({**CLEAN_FILES, **unknown_table}))
    unchecked = [line for line in out if re.match(r"  ✗ ", line)]
    assert code == 2
    assert len(unchecked) >= 2
    assert err[0] == f"error: {len(unchecked)} of 7 areas could not check"
    assert all("not checked" in line and "bogus" in line for line in unchecked)










def test_a_bare_repository_and_the_inside_of_git_are_outside_a_work_tree(tmp_path, build_repo, capsys, own_home):
    """CLOSING-21: a bare repository and the inside of `.git` are outside a work tree."""
    bare = tmp_path / "bare.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    inside = build_repo(CLEAN_FILES) / ".git"
    for path in (bare, inside):
        code, out, err = frame_run(capsys, path, judging=pin.judge_here)
        assert (code, out, err) == (2, [], [f"error: not inside a git work tree · {path}", "next: run quality check inside a repository"])




def test_a_repository_git_refuses_gets_the_git_step(build_repo, monkeypatch, capsys):
    """CLOSING-17, CLOSING-22, CLOSING-23: a repository git refuses is the pair of its own, not the work-tree pair, with
    a `git -C .` step on `next:`."""
    repo = build_repo(CLEAN_FILES)
    monkeypatch.setenv("GIT_TEST_ASSUME_DIFFERENT_OWNER", "1")
    code, out, err = frame_run(capsys, repo, judging=pin.judge_here)
    assert (code, out) == (2, [])
    assert err[0].startswith("error: ")
    assert "not inside a git work tree" not in err[0]
    assert shlex.split(err[1].removeprefix("next: "))[:3] == ["git", "-C", "."]


def exits_and_rows(build_repo, capsys, use_mise, served_scanners, case: str):
    arranged = {
        "clean": ({**CLEAN_FILES, **CLONES_BASELINE}, False),
        "measured only": (CLEAN_FILES, False),
        "findings": ({**CLONES_BASELINE, **PRINTING}, False),
        "refusal": ({**CLONES_BASELINE}, True),
        "refusal with findings": ({**CLONES_BASELINE, **PRINTING}, True),
    }
    files, refuses = arranged[case]
    if refuses:
        use_mise(lacking(served_scanners, scanners.GITLEAKS))
    return frame_run(capsys, build_repo(files))


@pytest.mark.parametrize("case", ["clean", "measured only", "findings", "refusal", "refusal with findings"])
def test_a_refusal_row_appears_exactly_when_the_exit_is_two_and_a_findings_row_when_an_area_has_findings(
    case, build_repo, capsys, use_mise, served_scanners
):
    """CLOSING-1, ROW-10: a `✗` row stands exactly when the exit is 2, and a `!` row when an area has findings."""
    code, out, _ = exits_and_rows(build_repo, capsys, use_mise, served_scanners, case)
    rows = headers(out)
    assert any(row.startswith("  ✗") for row in rows) is (code == 2)
    assert any(row.startswith("  !") for row in rows) is (case in ("findings", "refusal with findings"))
    assert len(rows) == len(Area)


def terminal_streams(monkeypatch) -> tuple[Terminal, Terminal]:
    """Both streams terminals; set inside the test, because pytest's capture puts its own back when the test starts."""
    stdout, stderr = Terminal(), Terminal()
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)
    return stdout, stderr


def test_at_a_terminal_a_refusal_from_repository_text_prints_as_escaped_text_between_quality_sgr_only(build_repo, monkeypatch):
    """COLOUR-1, MASK-3, MASK-6, MASK-7: at a terminal a refusal from repository text prints escaped, between quality's
    own SGR only."""
    repo = build_repo({"a\x1b[35m\n\u202e.compose.yaml": "services: [\n"})
    stdout, stderr = terminal_streams(monkeypatch)
    code = check_door(repo, clock=lambda: 0.0, environment={"TERM": "xterm"})
    stripped = without_sgr(stdout.getvalue() + stderr.getvalue())
    assert code == 2
    assert "\x1b[" in stdout.getvalue(), stderr.getvalue()
    assert "a\\x1b[35m\\x0a\\u202e.compose.yaml" in stripped
    assert [c for c in stripped if unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") and c != "\n"] == []






def test_a_refusal_git_did_not_run_for_gets_the_general_instruction(build_repo, tmp_path, monkeypatch, capsys):
    """CLOSING-17, CLOSING-24: where git did not run the pair ends in the general instruction."""
    repo = build_repo(CLEAN_FILES)
    nowhere = tmp_path / "empty-bin"
    nowhere.mkdir()
    monkeypatch.setenv("PATH", str(nowhere))
    code, out, err = frame_run(capsys, repo, judging=pin.judge_here)
    assert (code, out, err[1:]) == (2, [], ["next: fix what the error names, then run quality check again"])


def test_a_malformed_baseline_beside_a_missing_scanner_names_the_baseline_step_then_the_install_command(
    build_repo, use_mise, served_scanners, capsys
):
    """REFUSAL-9, REFUSAL-11: the steps of two refusals stand below a bare `next:` in row order, each step alone on its
    line."""
    use_mise(lacking(served_scanners, scanners.GITLEAKS))
    code, out, err = frame_run(capsys, build_repo({BASELINE_PATH: "x = [\n"}))
    assert code == 2
    assert err[1:] == ["next:", "    restore quality/baseline.toml from git, or repair it by hand", f"    {scanners.install_command()}"]
    assert "restore quality/baseline.toml" not in "\n".join(out)




