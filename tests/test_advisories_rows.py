import copy
import datetime
import json
import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import pytest

from quality import advisories, check, cli, scanners
from quality.config import ADVISORY_ALLOWANCE_HEADING
from quality.config_entries import CONFIG_PATH
from quality.output import SEPARATOR, Glyph
from quality.report import FindingEvent, NoteEvent, printable
from quality.rules import Area, Rule
from tests.support.advisories import (
    ADVISORY_ID,
    ADVISORY_LINK,
    OSV,
    PACKAGE_NAME,
    UV_LOCK_ALLOWANCE,
    allowance_config,
    drop_fixed_versions,
    linked_lock_repo,
    npm_report,
    package_of,
    reporting,
    upgrade_fix,
    uv_lock,
)
from tests.support.check import (
    BlockLine,
    FindingLine,
    FixLine,
    NoteLine,
    area_block,
    area_fact,
    area_row,
    assert_block_prints,
    assert_every_line_starts_with_the_door,
    assert_finding_vocabulary,
    check_result,
    extent_counts,
)
from tests.support.door import PinnedJudging, check_door
from tests.support.scanners import OUTPUTS, fake_scanner, lacking

pytestmark = [pytest.mark.integration, pytest.mark.on_default_branch]

FINDING_REPORT = OUTPUTS / "osv-scanner-finding.json"
RECORDED = package_of(json.loads(FINDING_REPORT.read_text(encoding="utf-8")))
VERSION = RECORDED["package"]["version"]
FIRST_ID = RECORDED["groups"][0]["ids"][0]
ALIAS = RECORDED["groups"][0]["aliases"][0]
FIXED_VERSION = "5.4"
PNPM_LOCK = "lockfileVersion: '9.0'\n"
OTHER_PACKAGE = "other-package"


@dataclass(frozen=True)
class AdvisoryRun:
    repo: Path
    code: int
    out: str
    err: str

    @property
    def areas(self) -> tuple[check.AreaVerdict, ...]:
        return check_result(self.repo).areas

    @property
    def area(self) -> check.AreaVerdict:
        return next(verdict for verdict in self.areas if verdict.area is Area.DEPENDENCIES)


@pytest.fixture
def drive_advisories(build_repo, served_scanners, capsys):
    """`drive(files, report, code=1, stderr="")` runs the check over a repository tracking `files` (or over the repository
    given), with a fake osv-scanner printing `report` and exiting `code`."""

    def drive(files: dict[str, str] | Path, report: Path = FINDING_REPORT, code: int = 1, stderr: str = "") -> AdvisoryRun:
        repo = files if isinstance(files, Path) else build_repo(files)
        fake_scanner(served_scanners, OSV, reporting(report, code, stderr))
        judging = PinnedJudging()
        exit_code = check_door(repo, clock=lambda: 0.0, judging=judging)
        captured = capsys.readouterr()
        return AdvisoryRun(repo, exit_code, judging.frame(captured.out), captured.err)

    return drive


def rename_package(name: str):
    def edit(report: dict) -> None:
        found = package_of(report)
        found["package"]["name"] = name
        for vulnerability in found["vulnerabilities"]:
            vulnerability["affected"][0]["package"]["name"] = name
    return edit


def rename_affected_entry(name: str):
    def edit(report: dict) -> None:
        for vulnerability in package_of(report)["vulnerabilities"]:
            vulnerability["affected"][0]["package"]["name"] = name
    return edit


def add_fixed_version(version: str):
    def edit(report: dict) -> None:
        for vulnerability in package_of(report)["vulnerabilities"]:
            vulnerability["affected"][0]["ranges"][0]["events"].append({"fixed": version})
    return edit


def add_second_group(report: dict) -> None:
    found = package_of(report)
    second = "GHSA-dddd-eeee-ffff"
    found["groups"].append({**found["groups"][0], "ids": [second], "aliases": []})
    found["vulnerabilities"].append({**copy.deepcopy(found["vulnerabilities"][0]), "id": second, "aliases": []})


def add_second_package(report: dict) -> None:
    """A copy of the report's package under another name, as listed and as osv's record names it."""
    original = package_of(report)
    second = copy.deepcopy(original)
    second["package"]["name"] = OTHER_PACKAGE
    for vulnerability in second["vulnerabilities"]:
        vulnerability["affected"][0]["package"]["name"] = OTHER_PACKAGE
    report["results"][0]["packages"].append(second)


def then(*edits):
    def edit(report: dict) -> None:
        for step in edits:
            step(report)
    return edit


def distant() -> datetime.date:
    return datetime.date(2999, 12, 31)


def entry(
    identifier: str = ADVISORY_ID, lock: str = "uv.lock", until: datetime.date | None = None,
    reason: str = UV_LOCK_ALLOWANCE["reason"],
) -> str:
    return allowance_config(**UV_LOCK_ALLOWANCE | {"identifier": identifier, "lock": lock, "reason": reason}, until=until or distant())


def no_advisories(report: dict) -> None:
    """Every listed package of every result without a group or a vulnerability record."""
    for result in report["results"]:
        for found in result["packages"]:
            found.pop("groups")
            found.pop("vulnerabilities")


def without_vulnerability_records(report: dict) -> None:
    for result in report["results"]:
        for found in result["packages"]:
            found["vulnerabilities"] = []


def copy_listed_as(name: str | None = None, ecosystem: str | None = None, version: str | None = None):
    """Lists a copy of the first package again, under another name, in another ecosystem or at another version."""
    def edit(report: dict) -> None:
        copied = copy.deepcopy(package_of(report))
        copied["package"].update({key: value for key, value in (("name", name), ("ecosystem", ecosystem), ("version", version)) if value})
        report["results"][0]["packages"].append(copied)
    return edit


def listed_in_results(*picks: tuple[int, ...]):
    """Rebuilds the results as one copy of the first result per pick, each holding the packages at the picked indexes."""
    def edit(report: dict) -> None:
        first = report["results"][0]
        report["results"] = [
            {**copy.deepcopy(first), "packages": [copy.deepcopy(first["packages"][index]) for index in pick]} for pick in picks
        ]
    return edit


def assert_in_order(text: str, *parts: str) -> None:
    position = 0
    for part in parts:
        position = text.index(part, position) + len(part)


def report_naming(repo: Path, name: str, edit) -> Path:
    """A report file whose first result names the resolved path of `name` in `repo`, after `edit`."""
    report = json.loads(FINDING_REPORT.read_text(encoding="utf-8"))
    report["results"][0]["source"]["path"] = str((repo / name).resolve())
    edit(report)
    report_file = repo / "report.json"
    report_file.write_text(json.dumps(report), encoding="utf-8")
    return report_file


def points_only_to_the_advisory(name: str):
    return lambda fix: fix.endswith(ADVISORY_LINK) and name not in fix and printable(name) not in fix


def rows_and_fixes_of(block: list[BlockLine]) -> tuple[int, int]:
    return sum(isinstance(line, FindingLine) for line in block), sum(isinstance(line, FixLine) for line in block)


@pytest.mark.parametrize(
    ("edit", "name", "fixed", "fix_is"),
    [
        (lambda report: None, "pyyaml", (FIXED_VERSION,), lambda fix: fix == "uv lock --upgrade-package 'pyyaml>=5.4'"),
        (
            then(add_fixed_version("10.0"), add_fixed_version("5.0"), add_fixed_version("5.3.10")),
            "pyyaml", (FIXED_VERSION, "10.0", "5.0", "5.3.10"), lambda fix: fix == "uv lock --upgrade-package 'pyyaml>=5.3.10'",
        ),
        (
            then(drop_fixed_versions, add_fixed_version("5.0")), "pyyaml", ("5.0",),
            lambda fix: fix == "uv lock --upgrade-package pyyaml",
        ),
        (
            add_fixed_version("not-a-version"), "pyyaml", (FIXED_VERSION, "not-a-version"),
            lambda fix: fix == "uv lock --upgrade-package pyyaml",
        ),
        (drop_fixed_versions, "pyyaml", (), lambda fix: "pyyaml" in fix and fix.endswith(ADVISORY_LINK)),
        (rename_affected_entry("something-else"), "pyyaml", None, points_only_to_the_advisory("pyyaml")),
        (
            then(rename_package("py;yaml"), add_fixed_version("6.0")), "py;yaml", (FIXED_VERSION, "6.0"),
            lambda fix: fix == "uv lock --upgrade-package 'py;yaml>=5.4'",
        ),
        (
            then(rename_package("py\x1byaml"), add_fixed_version("6.0")), "py\x1byaml", (FIXED_VERSION, "6.0"),
            points_only_to_the_advisory("py\x1byaml"),
        ),
    ],
    ids=[
        "one fixed version", "several, one older than the locked one", "none newer", "one that is no version", "none listed", "no affected entry for the package",
        "a shell metacharacter", "an escape character",
    ],
)
def test_each_kind_of_advisory_finding_carries_its_event_fact_and_fix(drive_advisories, edited_report, edit, name, fixed, fix_is):
    """ADVISORY-25, ADVISORY-26, ADVISORY-27, ADVISORY-28, ADVISORY-29, ROW-7, ROW-14, ROW-30: the event, the fact
    from the report's own values and the fix per kind, and no fact or fix names a rule id or ends in a full stop."""
    run = drive_advisories({"uv.lock": uv_lock()}, edited_report("osv-scanner-finding.json", edit))
    (finding,) = run.area.findings
    package, identifier, *state = finding.fact.split(SEPARATOR)
    assert (finding.location, finding.event, package, identifier) == ("uv.lock", FindingEvent.AFFECTED, f"{name} {VERSION}", FIRST_ID)
    if fixed is None:
        assert state == []
    elif fixed:
        assert_in_order(state[0], *fixed)
    else:
        assert state == [advisories.NO_FIXED_VERSION]
    assert fix_is(finding.fix)
    assert_finding_vocabulary(finding)
    assert_block_prints(area_block(run.out, Area.DEPENDENCIES), run.area.findings, ())
    assert (run.code, run.err) == (1, "")


def test_the_row_names_one_id_of_a_group_with_aliases(drive_advisories):
    """ROW-31: the row holds the group's first id and no alias."""
    run = drive_advisories({"uv.lock": uv_lock()})
    assert (FIRST_ID in run.out, ALIAS in run.out + run.err, run.err) == (True, False, "")


def test_the_dependencies_block_prints_what_the_rule_returned(drive_advisories):
    """ROW-2: the rows and the fix equal the rule's findings."""
    run = drive_advisories({"uv.lock": uv_lock()})
    assert_block_prints(area_block(run.out, Area.DEPENDENCIES), run.area.findings, ())
    assert (run.out.splitlines()[0].split()[1], run.code, run.err) == (next(iter(Area)), 1, "")


@pytest.mark.parametrize(("config", "code"), [(None, 1), (entry(), 0)], ids=["no allowance", "an allowance"])
def test_no_printed_line_starts_with_the_rule_id(drive_advisories, config, code):
    """ROW-7: no printed line starts with the rule id, whether a finding or a note stands."""
    run = drive_advisories({"uv.lock": uv_lock(), **({"quality/config.toml": config} if config else {})})
    assert not any(line.lstrip().startswith(Rule.ADVISORY) for line in (run.out + run.err).splitlines())
    assert (run.code, run.err) == (code, "")


PNPM_PACKAGE = npm_report("lodash", "lodash")


@pytest.mark.parametrize(
    ("files", "edit", "rows_and_fixes"),
    [
        ({"uv.lock": uv_lock()}, add_second_group, (2, 1)),
        ({"uv.lock": uv_lock()}, add_second_package, (2, 2)),
        ({"src/frontend/pnpm-lock.yaml": PNPM_LOCK}, then(PNPM_PACKAGE, add_second_package), (2, 1)),
        ({"docs/requirements.txt": f"pyyaml=={VERSION}\n{OTHER_PACKAGE}=={VERSION}\n"}, add_second_package, (2, 1)),
    ],
    ids=["two groups of one uv package", "two uv packages", "two pnpm packages", "two requirements pins"],
)
def test_equal_fixes_share_one_fix_line_and_different_ones_do_not(drive_advisories, edited_report, files, edit, rows_and_fixes):
    """ADVISORY-23, ROW-33: one `fix:` per run of equal fixes, and a uv fix names its package."""
    run = drive_advisories(files, edited_report("osv-scanner-finding.json", edit))
    block = area_block(run.out, Area.DEPENDENCIES)
    assert_block_prints(block, run.area.findings, ())
    assert (rows_and_fixes_of(block), run.code, run.err) == (rows_and_fixes, 1, "")


@pytest.mark.parametrize(
    ("lock", "files", "edit", "package"),
    [
        ("uv.lock", {"uv.lock": uv_lock()}, lambda report: None, "'pyyaml>=5.4'"),
        ("src/speech/uv.lock", {"src/speech/uv.lock": uv_lock()}, lambda report: None, "'pyyaml>=5.4'"),
        ("src/frontend/pnpm-lock.yaml", {"src/frontend/pnpm-lock.yaml": PNPM_LOCK}, PNPM_PACKAGE, "lodash"),
        ("src/frontend/pnpm-lock.yaml", {"src/frontend/pnpm-lock.yaml": PNPM_LOCK}, npm_report("lodash", "lodash", locked="15.0.0-canary.1"), "lodash"),
        ("docs/requirements.txt", {"docs/requirements.txt": f"pyyaml=={VERSION}\n"}, lambda report: None, "pyyaml"),
    ],
    ids=["uv.lock", "a nested uv.lock", "a nested pnpm lock", "a pnpm lock at a canary version", "a requirements file"],
)
def test_the_fix_of_each_lock_kind_holds_its_hint_and_its_folder(drive_advisories, edited_report, lock, files, edit, package):
    """ADVISORY-24, ROW-32, ROW-33: the root lock's fix is the hint, a nested lock's ends with it and names its directory."""
    run = drive_advisories(files, edited_report("osv-scanner-finding.json", edit))
    (finding,) = run.area.findings
    directory = str(PurePosixPath(lock).parent)
    hint = upgrade_fix(lock, package)
    assert (finding.location, finding.fix == hint if directory == "." else (finding.fix.endswith(hint) and directory in finding.fix)) == (lock, True)
    assert_block_prints(area_block(run.out, Area.DEPENDENCIES), run.area.findings, ())
    assert (run.code, run.err) == (1, "")


def test_a_nested_lock_keeps_its_folder_when_the_package_has_no_shell_word(drive_advisories, edited_report):
    """ADVISORY-29, ROW-30, ROW-32: the link replaces the command, and the folder stays."""
    name, lock = "py\x1byaml", "src/speech/uv.lock"
    run = drive_advisories({lock: uv_lock()}, edited_report("osv-scanner-finding.json", then(rename_package(name), add_fixed_version("6.0"))))
    (finding,) = run.area.findings
    assert (points_only_to_the_advisory(name)(finding.fix), str(PurePosixPath(lock).parent) in finding.fix) == (True, True)
    assert_block_prints(area_block(run.out, Area.DEPENDENCIES), run.area.findings, ())
    assert (run.code, run.err) == (1, "")


def test_two_tracked_names_of_one_lock_print_one_row_each_and_align(drive_advisories, build_repo):
    """ADVISORY-23, ADVISORY-24: one row per tracked name, the events at one column."""
    run = drive_advisories(linked_lock_repo(build_repo))
    rows = [line for line in area_block(run.out, Area.DEPENDENCIES) if isinstance(line, FindingLine)]
    columns = {line.text.index(line.row.event.value, line.text.index(line.location) + len(line.location)) for line in rows}
    assert (sorted(line.location for line in rows), len(columns), run.err) == (["speech/uv.lock", "uv.lock"], 1, "")


@pytest.mark.parametrize(
    ("with_lock", "config", "expected", "words"),
    [
        (True, entry(until=datetime.date(2000, 1, 1)), [("uv.lock", FindingEvent.AFFECTED)], ["2000-01-01", UV_LOCK_ALLOWANCE["item"], FIXED_VERSION]),
        (
            True, entry() + entry(ALIAS),
            [("uv.lock", FindingEvent.AFFECTED), (CONFIG_PATH, FindingEvent.CONFLICT)], [ADVISORY_ID, ALIAS, "uv.lock"],
        ),
        (
            True, entry("GHSA-dddd-eeee-ffff"),
            [("uv.lock", FindingEvent.AFFECTED), (CONFIG_PATH, FindingEvent.UNUSED)], ["GHSA-dddd-eeee-ffff", "uv.lock"],
        ),
        (False, entry(), [(CONFIG_PATH, FindingEvent.UNUSED)], [ADVISORY_ID, "uv.lock"]),
    ],
    ids=["an allowance that ran out", "two allowances on one group", "an allowance no advisory matches", "an allowance with no lock"],
)
def test_each_allowance_finding_stands_as_a_row(drive_advisories, with_lock, config, expected, words):
    """ALLOW-4, ALLOW-5, ALLOW-9, ALLOW-11, ROW-34, ROW-35, ROW-7, ROW-14: a ran-out allowance stays an affected row,
    a conflict and an unused entry stand at the config, and no fact or fix names a rule id or ends in a full stop."""
    files = {"quality/config.toml": config, **({"uv.lock": uv_lock()} if with_lock else {})}
    run = drive_advisories(files)
    findings = run.area.findings
    assert [(finding.location, finding.event) for finding in findings] == expected
    assert all(word in findings[-1].fact for word in words)
    assert ADVISORY_ALLOWANCE_HEADING in findings[-1].fix or findings[-1].event is FindingEvent.AFFECTED
    for finding in findings:
        assert_finding_vocabulary(finding)
    assert_block_prints(area_block(run.out, Area.DEPENDENCIES), findings, ())
    assert (run.code, run.err) == (1, "")


def test_a_lock_path_and_an_allowance_with_control_characters_print_escaped_and_forge_no_line(drive_advisories, build_repo, tmp_path):
    """MASK-2, MASK-6, MASK-7: the location, the fix's folder and an allowance's fact print escaped and forge no
    line."""
    name = "src/a\x1b\u202eb/uv.lock"
    repo = build_repo({name: uv_lock(), "quality/config.toml": entry("GHSA-\x1b[8m", "a\u202eb/uv.lock")})
    report = json.loads(FINDING_REPORT.read_text(encoding="utf-8"))
    report["results"][0]["source"]["path"] = str((repo / name).resolve())
    report_file = tmp_path / "escaped-report.json"
    report_file.write_text(json.dumps(report), encoding="utf-8")
    run = drive_advisories(repo, report_file)
    block = area_block(run.out, Area.DEPENDENCIES)
    assert_block_prints(block, run.area.findings, ())
    assert printable(str(PurePosixPath(name).parent)) in next(line.text for line in block if isinstance(line, FixLine))
    assert_every_line_starts_with_the_door((run.out + run.err).splitlines())
    assert (run.code, run.err) == (1, "")


def test_a_refused_area_leaves_the_dependencies_rows_and_the_pair_names_them_in_the_others(drive_advisories, use_mise, served_scanners):
    """REFUSAL-3, REFUSAL-10: another area's refusal leaves the dependencies rows standing and names its one step."""
    use_mise(lacking(served_scanners, scanners.GITLEAKS))
    run = drive_advisories({"quality/config.toml": entry()})
    assert_block_prints(area_block(run.out, Area.DEPENDENCIES), run.area.findings, ())
    assert (run.code, run.err) == (2, f"error: {cli.refusal_error(run.areas)}\nnext: {scanners.install_command()}\n")


def test_a_refusing_osv_scanner_prints_no_note_and_no_extent_and_the_exact_pair(drive_advisories):
    """ADVISORY-13, REFUSAL-1, REFUSAL-2, REFUSAL-13: an osv-scanner that cannot judge refuses only itself: its row
    names the reason with no extent, and neither a note nor a line of its own stands for it."""
    run = drive_advisories({"uv.lock": uv_lock(), "quality/config.toml": entry()}, code=3, stderr="boom")
    row = area_row(run.out, Area.DEPENDENCIES)
    assert (row.event, row.fact.endswith("boom"), extent_counts(row.fact), area_block(run.out, Area.DEPENDENCIES)) == (cli.AreaEvent.NOT_CHECKED, True, [3], [])
    assert not any(line.lstrip().startswith(Rule.ADVISORY) for line in run.out.splitlines())
    assert (run.code, run.err) == (2, f"error: {cli.refusal_error(run.areas)}\nnext: {cli.REFUSED_AREAS_NEXT.text}\n")


def test_a_refused_area_leaves_the_note_row_and_the_exact_pair(drive_advisories, use_mise, served_scanners):
    """REFUSAL-3, REFUSAL-10: another area's refusal leaves the dependencies note standing and names its one step."""
    use_mise(lacking(served_scanners, scanners.GITLEAKS))
    run = drive_advisories({"uv.lock": uv_lock(), "quality/config.toml": entry()})
    assert_block_prints(area_block(run.out, Area.DEPENDENCIES), (), run.area.notes)
    assert (len(run.area.notes), run.code, run.err) == (1, 2, f"error: {cli.refusal_error(run.areas)}\nnext: {scanners.install_command()}\n")


@pytest.mark.parametrize(
    ("files", "edit", "counts"),
    [
        ({"uv.lock": uv_lock()}, then(no_advisories), [1, 1]),
        ({"uv.lock": uv_lock()}, then(add_second_package, no_advisories), [1, 2]),
        ({"uv.lock": uv_lock()}, then(copy_listed_as(), no_advisories), [1, 1]),
        ({"uv.lock": uv_lock()}, lambda report: report.update(results=[]), [1, 0]),
        (
            {"src/frontend/pnpm-lock.yaml": PNPM_LOCK},
            then(npm_report("lodash.merge", "lodash.merge"), copy_listed_as("lodash-merge"), no_advisories), [1, 2],
        ),
        ({"uv.lock": uv_lock()}, then(copy_listed_as(ecosystem="npm"), no_advisories), [1, 2]),
        ({"uv.lock": uv_lock()}, then(copy_listed_as(PACKAGE_NAME.upper()), no_advisories), [1, 1]),
        ({"uv.lock": uv_lock()}, then(add_second_package, listed_in_results((0,), (1,)), no_advisories), [1, 2]),
        ({"uv.lock": uv_lock()}, then(listed_in_results((0,), (0,)), no_advisories), [1, 1]),
        ({"uv.lock": uv_lock()}, then(copy_listed_as(version=f"{VERSION}.1"), no_advisories), [1, 2]),
    ],
    ids=[
        "one package", "two packages", "one package listed twice", "a report listing nothing", "two npm spellings",
        "one name in two ecosystems", "two PyPI spellings", "two results listing different packages", "two results listing the same package",
        "one package at two versions",
    ],
)
def test_a_clean_row_counts_the_lockfiles_and_the_packages_the_report_lists(drive_advisories, build_repo, files, edit, counts):
    """ADVISORY-20, ROW-39: a package counts once per tracked file, by ecosystem, name as the ecosystem compares it and
    version."""
    repo = build_repo(files)
    run = drive_advisories(repo, report_naming(repo, next(iter(files)), edit), code=0)
    assert (area_row(run.out, Area.DEPENDENCIES).glyph, extent_counts(area_fact(run.out, Area.DEPENDENCIES))) == (Glyph.CLEAN, counts)
    assert (run.code, run.err) == (0, "")


def test_a_report_with_two_malformed_packages_refuses_with_the_fact_of_the_first(drive_advisories, build_repo):
    """ADVISORY-15: the packages are read in order: the first malformed one names the refusal, whatever a later one
    lacks."""
    repo = build_repo({"uv.lock": uv_lock()})

    def lists_vulnerabilities_without_groups(report: dict) -> None:
        add_second_package(report)
        first = report["results"][0]["packages"][0]
        first["vulnerabilities"] = []
        first.pop("groups")

    def without_ecosystem(report: dict) -> None:
        del report["results"][0]["packages"][1]["package"]["ecosystem"]

    facts = []
    for edit in (lists_vulnerabilities_without_groups, then(lists_vulnerabilities_without_groups, without_ecosystem)):
        run = drive_advisories(repo, report_naming(repo, "uv.lock", edit), code=0)
        facts.append(area_fact(run.out, Area.DEPENDENCIES))
        assert run.code == 2
    assert facts[0] == facts[1]


def test_the_packages_of_two_lock_files_add_up(drive_advisories, build_repo):
    """ADVISORY-20, ROW-39: each tracked lock counts the packages the report lists for it."""
    other = "src/speech/uv.lock"
    repo = build_repo({"uv.lock": uv_lock(), other: uv_lock()})

    def second_lock(report: dict) -> None:
        add_second_package(report)
        report["results"].append(
            {"source": {"path": str((repo / other).resolve()), "type": "lockfile"}, "packages": [copy.deepcopy(package_of(report))]}
        )

    run = drive_advisories(repo, report_naming(repo, "uv.lock", then(second_lock, no_advisories)), code=0)
    assert extent_counts(area_fact(run.out, Area.DEPENDENCIES)) == [2, 3]
    assert (run.code, run.err) == (0, "")


def test_a_lock_reached_by_two_tracked_names_counts_for_each(drive_advisories, build_repo, edited_report):
    """ADVISORY-22, ROW-39: one resolved file under two tracked names is two lock files with a package each."""
    repo = build_repo({"uv.lock": uv_lock()})
    (repo / "src/speech").mkdir(parents=True)
    (repo / "src/speech/uv.lock").symlink_to("../../uv.lock")
    subprocess.run(["git", "-C", str(repo), "add", "src/speech/uv.lock"], check=True)
    run = drive_advisories(repo, edited_report("osv-scanner-finding.json", no_advisories), code=0)
    assert extent_counts(area_fact(run.out, Area.DEPENDENCIES)) == [2, 2]
    assert (run.code, run.err) == (0, "")


def test_a_package_a_requirements_file_lists_as_a_pin_and_as_a_wheel_counts_once(drive_advisories, build_repo):
    """ADVISORY-21, ROW-39: the pin and the wheel line of one package are read from two files under one tracked name."""
    wheel = f"{PACKAGE_NAME} @ https://example.invalid/{PACKAGE_NAME}-6.0.2-py3-none-any.whl --hash=sha256:{'ab' * 32}"
    name = "docs/requirements.txt"
    repo = build_repo({name: f"{PACKAGE_NAME}==6.0.2\n{wheel}\n"})

    def pin_and_wheel(report: dict) -> None:
        package_of(report)["package"]["version"] = "6.0.2"
        report["results"].append({**copy.deepcopy(report["results"][0]), "source": {"path": "@LOCK@", "type": "lockfile"}})

    run = drive_advisories(repo, report_naming(repo, name, then(pin_and_wheel, no_advisories)), code=0)
    assert extent_counts(area_fact(run.out, Area.DEPENDENCIES)) == [1, 1]
    assert (run.code, run.err) == (0, "")


def test_two_packages_that_differ_only_in_their_ecosystem_stay_two_findings(drive_advisories, edited_report):
    """ADVISORY-23: the finding's identity is its lock, ecosystem, ids, fact and fix: equal facts in two ecosystems are
    two findings."""
    edit = then(copy_listed_as(ecosystem="npm"), without_vulnerability_records)
    run = drive_advisories({"uv.lock": uv_lock()}, edited_report("osv-scanner-finding.json", edit))
    rows = [line for line in area_block(run.out, Area.DEPENDENCIES) if isinstance(line, FindingLine)]
    assert (len(run.area.findings), len(rows), run.code, run.err) == (2, 2, 1, "")


def second_group_id(report_file: Path) -> str:
    return package_of(json.loads(report_file.read_text(encoding="utf-8")))["groups"][1]["ids"][0]


@pytest.mark.parametrize(
    ("lock", "files", "edit", "package", "version"),
    [
        ("uv.lock", {"uv.lock": uv_lock()}, lambda report: None, PACKAGE_NAME, VERSION),
        ("uv.lock", {"uv.lock": uv_lock()}, drop_fixed_versions, PACKAGE_NAME, VERSION),
        ("uv.lock", {"uv.lock": uv_lock()}, rename_affected_entry("something-else"), PACKAGE_NAME, VERSION),
        ("src/speech/uv.lock", {"src/speech/uv.lock": uv_lock()}, lambda report: None, PACKAGE_NAME, VERSION),
        ("src/frontend/pnpm-lock.yaml", {"src/frontend/pnpm-lock.yaml": PNPM_LOCK}, PNPM_PACKAGE, "lodash", "4.6.0"),
        ("docs/requirements.txt", {"docs/requirements.txt": f"{PACKAGE_NAME}=={VERSION}\n"}, lambda report: None, PACKAGE_NAME, VERSION),
    ],
    ids=["a recorded fix", "no fixed version", "no affected entry for the package", "a nested uv.lock", "a pnpm lock", "a requirements file"],
)
@pytest.mark.parametrize("named", [FIRST_ID, ALIAS], ids=["the group's first id", "an alias"])
def test_an_allowed_advisory_stands_as_a_note_row_under_the_clean_row(drive_advisories, edited_report, lock, files, edit, package, version, named):
    """ALLOW-2, ALLOW-6, ALLOW-19, ALLOW-20, ROW-42: an allowance matched by any id of the group, with or without
    a fixed version, stands as a note under the clean row holding the package, the group's first id, the date, the
    item and the reason, and its fact starts with the affected row's."""
    run = drive_advisories({"quality/config.toml": entry(named, lock), **files}, edited_report("osv-scanner-finding.json", edit))
    (note,) = run.area.notes
    assert (note.location, note.event) == (lock, NoteEvent.ALLOWED)
    assert_in_order(note.fact, package, version, FIRST_ID, distant().isoformat(), UV_LOCK_ALLOWANCE["item"], UV_LOCK_ALLOWANCE["reason"])
    assert extent_counts(area_fact(run.out, Area.DEPENDENCIES)) == [1, 1, 1]
    assert ALIAS not in run.out
    assert_block_prints(area_block(run.out, Area.DEPENDENCIES), (), run.area.notes)
    assert (run.code, run.err) == (0, "")
    (run.repo / CONFIG_PATH).unlink()
    (finding,) = run.area.findings
    assert note.fact.startswith(f"{finding.fact}{SEPARATOR}")


def test_two_allowed_advisories_stand_as_two_note_rows_and_the_row_counts_them(drive_advisories, edited_report):
    """ALLOW-6, ROW-42: one note per allowed group, in the order of the groups, and the row counts them."""
    report = edited_report("osv-scanner-finding.json", add_second_group)
    second = second_group_id(report)
    run = drive_advisories({"uv.lock": uv_lock(), "quality/config.toml": entry() + entry(second)}, report)
    first_note, second_note = run.area.notes
    assert (FIRST_ID in first_note.fact, second in second_note.fact) == (True, True)
    assert extent_counts(area_fact(run.out, Area.DEPENDENCIES)) == [1, 1, 2]
    assert_block_prints(area_block(run.out, Area.DEPENDENCIES), (), run.area.notes)
    assert (run.code, run.err) == (0, "")


def test_an_allowed_advisory_stands_after_the_findings_and_their_fix(drive_advisories, edited_report):
    """ALLOW-6, ROW-42, ROW-10: the note follows the last `fix:`, and an area with a finding keeps its row without an
    extent."""
    run = drive_advisories({"uv.lock": uv_lock(), "quality/config.toml": entry()}, edited_report("osv-scanner-finding.json", add_second_group))
    row_line = next(line for line in run.out.splitlines() if line.split()[1:2] == [Area.DEPENDENCIES])
    assert_block_prints(area_block(run.out, Area.DEPENDENCIES), run.area.findings, run.area.notes)
    assert (row_line.split()[0], extent_counts(row_line.split(Area.DEPENDENCIES, 1)[1]), NoteEvent.ALLOWED in row_line) == (Glyph.NEEDS_YOU, [1], False)
    assert (len(run.area.findings), len(run.area.notes), run.code, run.err) == (1, 1, 1, "")


def test_an_allowance_that_ran_out_leaves_no_note(drive_advisories):
    """ALLOW-4, ROW-34: an allowance past its date is an affected row, and no note stands for it."""
    run = drive_advisories({"uv.lock": uv_lock(), "quality/config.toml": entry(until=datetime.date(2000, 1, 1))})
    rows = [line for line in area_block(run.out, Area.DEPENDENCIES) if isinstance(line, FindingLine)]
    assert (run.area.notes, [row.row.event for row in rows], run.err) == ((), [FindingEvent.AFFECTED], "")


def test_an_allowed_advisory_leaves_no_line_before_the_area_rows(drive_advisories):
    """After the release row, the first line of the output is the first area's row."""
    run = drive_advisories({"uv.lock": uv_lock(), "quality/config.toml": entry()})
    assert (run.out.splitlines()[0].split()[1], run.err) == (next(iter(Area)), "")


def test_an_owner_and_an_allowed_advisory_stand_under_their_own_rows(drive_advisories):
    """ROW-42: the output owner stands under the code row and the allowed advisory under its own."""
    owner = "# ruff: noqa: T201 - the command line owns its output\nprint(1)\n"
    run = drive_advisories({"src/door.py": owner, "uv.lock": uv_lock(), "quality/config.toml": entry()})
    (code_notes,) = [verdict.notes for verdict in run.areas if verdict.area is Area.CODE]
    assert (len(code_notes), len(run.area.notes), run.out.splitlines()[0].split()[1], run.err) == (1, 1, next(iter(Area)), "")
    assert_block_prints(area_block(run.out, Area.CODE), (), code_notes)
    assert_block_prints(area_block(run.out, Area.DEPENDENCIES), (), run.area.notes)


@pytest.mark.parametrize(
    ("name", "identifier", "reason"),
    [
        ("src/a\x1b\u202eb/uv.lock", ADVISORY_ID, UV_LOCK_ALLOWANCE["reason"]),
        ("uv.lock", "GHSA-\x1b[8m", UV_LOCK_ALLOWANCE["reason"]),
        ("uv.lock", ADVISORY_ID, "ok\x1b[8m versteckt\u202e"),
    ],
    ids=["a lock path", "an id", "a reason"],
)
def test_an_allowed_advisory_with_control_characters_prints_escaped_and_forges_no_line(drive_advisories, build_repo, name, identifier, reason):
    """MASK-4, MASK-6, MASK-7: the location and the fact of a note print escaped and forge no line."""
    repo = build_repo({name: uv_lock(), "quality/config.toml": entry(identifier, name, reason=reason)})

    def rename_group(report: dict) -> None:
        package_of(report)["groups"][0].update(ids=[identifier], aliases=[])

    run = drive_advisories(repo, report_naming(repo, name, rename_group))
    assert_block_prints(area_block(run.out, Area.DEPENDENCIES), (), run.area.notes)
    (printed,) = (line for line in area_block(run.out, Area.DEPENDENCIES) if isinstance(line, NoteLine))
    assert printed.location == printable(name)
    assert (printable(identifier) in printed.row.fact, printable(reason) in printed.row.fact) == (True, True)
    assert_every_line_starts_with_the_door((run.out + run.err).splitlines())
    assert (len(run.area.notes), run.code, run.err) == (1, 0, "")


HIGH_WORD = "'pyyaml>=6.0.10'"  # above `6.0.9` by version order and below it by text
LOW_WORD = "'pyyaml>=6.0.9'"
RAN_OUT = datetime.date(2000, 1, 1)


def advisory_id(index: int) -> str:
    return f"GHSA-0000-0000-000{index}"


def fixed_in(found: dict, *fixed: str) -> None:
    """The package's advisories replaced by one per entry of `fixed`, in that order, each fixed in that version."""
    group, record = found["groups"][0], found["vulnerabilities"][0]
    found["groups"] = [{**group, "ids": [advisory_id(index)], "aliases": []} for index in range(len(fixed))]
    found["vulnerabilities"] = [{**copy.deepcopy(record), "id": advisory_id(index), "aliases": []} for index in range(len(fixed))]
    for vulnerability, version in zip(found["vulnerabilities"], fixed, strict=True):
        vulnerability["affected"][0]["ranges"][0]["events"][-1] = {"fixed": version}


def ids_and_fixes(run: AdvisoryRun) -> list[tuple[str, str]]:
    return [(finding.fact.split(SEPARATOR)[1], finding.fix) for finding in run.area.findings]


@pytest.mark.parametrize(
    ("fixed", "config", "rows"),
    [
        (("5.4", "6.0.10", "6.0.9"), "", [(0, HIGH_WORD), (1, HIGH_WORD), (2, HIGH_WORD)]),
        (("5.4", "6.0.10", "6.0.9"), entry(advisory_id(1)), [(0, LOW_WORD), (2, LOW_WORD)]),
        (("5.4", "6.0.10", "6.0.9"), entry(advisory_id(1), until=RAN_OUT), [(0, HIGH_WORD), (1, HIGH_WORD), (2, HIGH_WORD)]),
        (("5.4", "not-a-version", "6.0.9"), "", [(0, LOW_WORD), (2, LOW_WORD), (1, PACKAGE_NAME)]),
    ],
    ids=["the highest floor by version order", "the highest one allowed", "its allowance run out", "one without a comparable version"],
)
def test_the_findings_of_one_package_share_the_command_of_their_highest_floor(drive_advisories, edited_report, fixed, config, rows):
    """ADVISORY-48: one command per package and lock, whose floor is the highest the printed findings need; each row
    keeps its own facts."""
    edit = lambda report: fixed_in(package_of(report), *fixed)
    run = drive_advisories({"uv.lock": uv_lock(), "quality/config.toml": config}, edited_report("osv-scanner-finding.json", edit))
    assert ids_and_fixes(run) == [(advisory_id(index), upgrade_fix(package=word)) for index, word in rows]
    for finding, (index, _) in zip(run.area.findings, rows, strict=True):
        assert_in_order(finding.fact, advisory_id(index), fixed[index])
    block = area_block(run.out, Area.DEPENDENCIES)
    assert_block_prints(block, run.area.findings, run.area.notes)
    assert rows_and_fixes_of(block) == (len(rows), len({word for _, word in rows}))
    assert (run.code, run.err) == (1, "")


def test_each_lock_has_its_own_floor_and_names_its_own_directory(drive_advisories, build_repo):
    """ADVISORY-48: the same package in two locks is two commands."""
    other = "speech/uv.lock"
    repo = build_repo({"uv.lock": uv_lock(), other: uv_lock()})

    def two_locks(report: dict) -> None:
        second = copy.deepcopy(package_of(report))
        fixed_in(package_of(report), "6.0.9", "6.0.10")
        fixed_in(second, "5.4", "6.0.9")
        report["results"].append({"source": {"path": str((repo / other).resolve()), "type": "lockfile"}, "packages": [second]})

    run = drive_advisories(repo, report_naming(repo, "uv.lock", two_locks))
    fixes = [(finding.location, finding.fix) for finding in run.area.findings]
    assert fixes[:2] == [("uv.lock", upgrade_fix(package=HIGH_WORD))] * 2
    assert [(location, fix.endswith(upgrade_fix(other, LOW_WORD)), "speech/" in fix) for location, fix in fixes[2:]] == [(other, True, True)] * 2
    assert (rows_and_fixes_of(area_block(run.out, Area.DEPENDENCIES)), run.code, run.err) == ((4, 2), 1, "")


def two_versions(report: dict) -> None:
    copy_listed_as(version="5.3")(report)
    first, second = report["results"][0]["packages"]
    fixed_in(second, "5.4", "6.0.10")
    fixed_in(first, "6.0.9", "5.4")


def two_packages(report: dict) -> None:
    add_second_package(report)
    first, second = report["results"][0]["packages"]
    fixed_in(first, "5.4", "6.0.10")
    fixed_in(second, "6.0.9", "5.4")


@pytest.mark.parametrize(
    ("edit", "words"),
    [(two_versions, [HIGH_WORD] * 4), (two_packages, [HIGH_WORD] * 2 + [f"'{OTHER_PACKAGE}>=6.0.9'"] * 2)],
    ids=["one package at two versions", "two packages"],
)
def test_a_command_covers_one_package_of_a_lock_at_every_version(drive_advisories, edited_report, edit, words):
    """ADVISORY-48: the floor applies to each version of a package, and another package has its own."""
    run = drive_advisories({"uv.lock": uv_lock()}, edited_report("osv-scanner-finding.json", edit))
    assert [finding.fix for finding in run.area.findings] == [upgrade_fix(package=word) for word in words]
    assert (rows_and_fixes_of(area_block(run.out, Area.DEPENDENCIES)), run.code, run.err) == ((4, len(set(words))), 1, "")
