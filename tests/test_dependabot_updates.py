"""What `dependabot-updates` decides: a repository that calls quality's gate or install action pinned has a Dependabot `github-actions` entry that updates every day of the week, groups quality's dependencies in one group and keeps them out of any cooldown."""

import re
from pathlib import Path
from textwrap import indent

import pytest

from quality import checkout, dependabot_updates
from quality.report import Example, Finding, FindingEvent
from quality.rules import Rule, Switch
from tests.support.check import (
    assert_finding_vocabulary,
    check_output,
    fix_label_and_lines,
    refusals,
    rows_of,
    rule_findings,
    rule_verdict,
)
from tests.support.git_repositories import make_repo
from tests.support.workflow_calls import COMMIT, EVERY_DAY, EXCLUDING_QUALITY, GROUPED, PINNED_GATE, entry

pytestmark = pytest.mark.integration

RULE = Rule.DEPENDABOT_UPDATES
CALLER = ".github/workflows/ci.yml"
DEPENDABOT = checkout.DEPENDABOT_CONFIG
PINNED_INSTALL = f"{checkout.GATE_REPOSITORY}/.github/actions/install@{COMMIT}"
ENTRY_LINE = 3
DAILY_SCHEDULE = "schedule:\n  interval: daily\n"
UNREADABLE = "updates: [\n"
NO_CALL = "on: push\npermissions: {}\njobs:\n  j:\n    runs-on: ubuntu-latest\n    steps:\n      - run: echo\n"
OTHER_ECOSYSTEM = "version: 2\nupdates:\n  - package-ecosystem: uv\n    directory: /\n"
LATER_GROUP = "  later:\n    update-types: [minor]\n"
CATCH_ALL_GROUP = '  actions:\n    patterns: ["*"]\n'


def calling(uses: str = PINNED_GATE) -> str:
    """A workflow whose one job calls `uses`: a reusable workflow, or an action as a step."""
    job = f"    runs-on: ubuntu-latest\n    steps:\n      - uses: {uses}\n" if "/actions/" in uses else f"    uses: {uses}\n"
    return f"on: pull_request\npermissions: {{}}\nconcurrency:\n  group: g\n  cancel-in-progress: false\njobs:\n  quality:\n{job}"


def calls_with(dependabot: str | None, uses: str = PINNED_GATE) -> dict[str, str]:
    return {CALLER: calling(uses), **({} if dependabot is None else {DEPENDABOT: dependabot})}


def cron(expression: str) -> str:
    return f'schedule:\n  interval: cron\n  cronjob: "{expression}"\n'


def covered(*patterns: str, **keys: str) -> str:
    """A `groups:` block of one group `quality` with the patterns and the further keys, each key's value a scalar or a one-line list."""
    lines = "".join(f"      - {pattern}\n" for pattern in patterns) if patterns else ""
    more = "".join(f"    {key}: {value}\n" for key, value in keys.items())
    return f"groups:\n  quality:\n    patterns:\n{lines}{more}"


def cooldown(*settings: str) -> str:
    return "cooldown:\n" + "".join(f"  {setting}\n" for setting in settings)


def clean_entry(*extra: str) -> str:
    """An every-day, grouped entry; with no `extra` it also carries a cooldown that excludes quality."""
    return entry(EVERY_DAY, GROUPED, *(extra or (EXCLUDING_QUALITY,)))


def rows(repo: Path) -> list[tuple[str, int | None, FindingEvent]]:
    return [(found.path, found.line, found.event) for found in rule_findings(repo, RULE)]


def lines_to_copy(repo: Path) -> str:
    (found,) = rule_findings(repo, RULE)
    assert isinstance(found.fix, Example)
    return "\n".join(found.fix.lines) + "\n"


@pytest.mark.parametrize(
    ("files", "extent"),
    [
        pytest.param(calls_with(clean_entry()), 1, id="an every-day, grouped entry whose cooldown excludes quality"),
        pytest.param(calls_with(clean_entry(), PINNED_INSTALL), 1, id="the install action as the only call"),
        pytest.param(calls_with(entry(EVERY_DAY, covered('"*"'), EXCLUDING_QUALITY)), 1, id="a group of every action"),
        pytest.param(calls_with(entry(EVERY_DAY, GROUPED + LATER_GROUP.replace("minor]\n", 'minor]\n    exclude-patterns: ["overnightworks/quality*"]\n'), EXCLUDING_QUALITY)), 1, id="a later group of every action that excludes quality's names"),
        pytest.param(calls_with(entry(EVERY_DAY, covered('"overnightworks/*"'), EXCLUDING_QUALITY)), 1, id="a group of the whole organisation"),
        pytest.param(calls_with(clean_entry(cooldown("default-days: 7", "include:", "  - requests"))), 1, id="a cooldown that includes other dependencies only"),
        pytest.param(calls_with(entry(EVERY_DAY, covered('"overnightworks/quality/*"'), EXCLUDING_QUALITY)), 1, id="a group of every path of quality's pins"),
        pytest.param(calls_with(entry(EVERY_DAY, covered('"*"', **{"exclude-patterns": '["overnightworks/quality"]'}), EXCLUDING_QUALITY)), 1, id="a group that excludes the bare repository name, which no pin carries"),
        pytest.param(calls_with(clean_entry(cooldown("default-days: 7", "include:", '  - "overnightworks/other/*"'))), 1, id="a cooldown that includes another repository's paths only"),
        pytest.param(calls_with(clean_entry(cooldown("default-days: 7", "exclude:", '  - "overnightworks/quality/*"'))), 1, id="a cooldown that excludes the paths of both pins"),
        pytest.param(
            calls_with(clean_entry(cooldown("default-days: 7", "include:", '  - "overnightworks/quality/.github/workflows/*"', "exclude:", '  - "overnightworks/quality/.github/workflows/*"'))),
            1,
            id="a cooldown that includes the gate's path and excludes it again",
        ),
        pytest.param(
            calls_with(entry("schedule:\n  interval: |\n    cron\n  cronjob: \"0 5 * * *\"\n", GROUPED, EXCLUDING_QUALITY)), 1, id="a cron interval written as a block scalar"
        ),
        pytest.param(calls_with(clean_entry() + "  - package-ecosystem: uv\n    directory: /\n"), 1, id="another ecosystem beside it"),
        pytest.param(calls_with(None, "./.github/workflows/gate.yml"), 0, id="a call of the repository's own gate, with no file at all"),
        pytest.param({CALLER: NO_CALL}, 0, id="no call of quality, with no file at all"),
        pytest.param({CALLER: calling("overnightworks/quality/.github/workflows/codeql.yml@" + COMMIT)}, 0, id="a call of CodeQL alone, with no file at all"),
        pytest.param(calls_with(UNREADABLE, "./.github/workflows/gate.yml"), 0, id="a local call, with a dependabot.yml that is no YAML"),
        pytest.param({CALLER: NO_CALL, DEPENDABOT: UNREADABLE}, 0, id="no call of quality, with a dependabot.yml that is no YAML"),
    ],
)
def test_a_right_entry_is_clean_and_a_repository_that_pins_no_gate_or_install_action_is_not_judged(build_repo, files, extent):
    """DEPENDABOT-1, DEPENDABOT-3, DEPENDABOT-4, DEPENDABOT-5, DEPENDABOT-9, DEPENDABOT-10, DEPENDABOT-11: a right entry is no finding at extent 1; a local call, CodeQL's file alone or no call at all is no caller, so no file is no finding at extent 0, and a file there is not read."""
    repo = build_repo(files)
    assert (rows(repo), rule_verdict(repo, RULE).extent) == ([], extent)


ANCHOR = "x-patterns: &patterns [overnightworks/quality*]\n"
MERGED_GROUP = 'groups:\n  quality:\n    <<: {exclude-patterns: ["overnightworks/quality"]}\n    patterns:\n      - "overnightworks/quality*"\n'
HIDDEN_FIRST = (
    'groups:\n  taking:\n    patterns:\n      - "overnightworks/*"\n    update-types: [minor]\n'
    '  quality:\n    patterns:\n      - "overnightworks/quality*"\n'
)
HIDDEN_INSTALL_FIRST = (
    'groups:\n  taking:\n    patterns:\n      - "overnightworks/quality/.github/actions/*"\n    update-types: [major]\n'
    '  quality:\n    patterns:\n      - "overnightworks/quality*"\n'
)


@pytest.mark.parametrize(
    ("files", "line"),
    [
        pytest.param(calls_with(None), None, id="no file"),
        pytest.param(calls_with(OTHER_ECOSYSTEM), None, id="no github-actions entry"),
        pytest.param(calls_with(""), None, id="an empty file"),
        pytest.param(calls_with(entry(GROUPED)), ENTRY_LINE, id="no schedule"),
        pytest.param(calls_with(entry(DAILY_SCHEDULE, GROUPED)), ENTRY_LINE, id="a daily schedule, which skips the weekend"),
        pytest.param(calls_with(entry(EVERY_DAY.replace("interval: cron", "interval: weekly"), GROUPED)), ENTRY_LINE, id="a weekly schedule"),
        pytest.param(calls_with(entry(cron("0 5 * * 1-5"), GROUPED)), ENTRY_LINE, id="a cron that skips the weekend"),
        pytest.param(calls_with(entry(cron("0 5 1 * *"), GROUPED)), ENTRY_LINE, id="a cron of one day of the month"),
        pytest.param(calls_with(entry(cron("5 * *"), GROUPED)), ENTRY_LINE, id="a cron of three fields"),
        pytest.param(calls_with(entry("schedule:\n  interval: cron\n", GROUPED)), ENTRY_LINE, id="a cron with no cronjob"),
        pytest.param(calls_with(entry(EVERY_DAY)), ENTRY_LINE, id="no group"),
        pytest.param(calls_with(entry(EVERY_DAY, covered("requests"))), ENTRY_LINE, id="a group of other dependencies"),
        pytest.param(calls_with(entry(EVERY_DAY, covered('"overnightworks/quality"'))), ENTRY_LINE, id="a group of the one name, not of every name that starts with it"),
        pytest.param(calls_with(entry(EVERY_DAY, covered('"*"', **{"exclude-patterns": '["overnightworks/quality/.github/actions/*"]'}))), ENTRY_LINE, id="a group that excludes the install action"),
        pytest.param(calls_with(entry(EVERY_DAY, covered('"*"', **{"update-types": "[minor, patch]"}))), ENTRY_LINE, id="a group that takes some bumps only"),
        pytest.param(calls_with(entry(EVERY_DAY, covered('"*"', **{"applies-to": "security-updates"}))), ENTRY_LINE, id="a group of security updates only"),
        pytest.param(calls_with(entry(EVERY_DAY, GROUPED + LATER_GROUP, EXCLUDING_QUALITY)), ENTRY_LINE, id="a later group with no patterns, which contains every name"),
        pytest.param(calls_with(entry(EVERY_DAY, "groups:\n" + LATER_GROUP, EXCLUDING_QUALITY)), ENTRY_LINE, id="a patternless group with no group of quality"),
        pytest.param(calls_with(entry(EVERY_DAY, HIDDEN_FIRST)), ENTRY_LINE, id="an earlier group that takes quality's bumps in part"),
        pytest.param(calls_with(entry(EVERY_DAY, HIDDEN_INSTALL_FIRST)), ENTRY_LINE, id="an earlier group that takes the install action with some bumps only"),
        pytest.param(calls_with(entry(EVERY_DAY, covered('"overnightworks/quality/.github/workflows/*"'))), ENTRY_LINE, id="a group of the gate's path alone"),
        pytest.param(
            calls_with(entry(EVERY_DAY, covered('"overnightworks/quality/.github/workflows/gate.yml"', '"overnightworks/quality/.github/actions/install"'))),
            ENTRY_LINE,
            id="a group of the gate and the install action that leaves the CodeQL name out, though the caller pins no CodeQL call",
        ),
        pytest.param(calls_with(clean_entry(cooldown("default-days: 7", "include:", '  - "overnightworks/quality/.github/workflows/codeql.yml"'))), ENTRY_LINE, id="a cooldown that includes the CodeQL call only"),
        pytest.param(calls_with(entry(EVERY_DAY, GROUPED)), ENTRY_LINE, id="no cooldown, which Dependabot gives a default that holds every name"),
        pytest.param(calls_with(clean_entry(cooldown("default-days: 7"))), ENTRY_LINE, id="a cooldown for every dependency"),
        pytest.param(calls_with(clean_entry(cooldown("default-days: 7", "exclude:", "  - requests"))), ENTRY_LINE, id="a cooldown that excludes other dependencies only"),
        pytest.param(calls_with(clean_entry(cooldown("default-days: 7", "include:", '  - "overnightworks/*"'))), ENTRY_LINE, id="a cooldown that includes quality"),
        pytest.param(calls_with(clean_entry(cooldown("default-days: 7", "include:", '  - "overnightworks/quality/.github/workflows/*"'))), ENTRY_LINE, id="a cooldown that includes the gate's path"),
        pytest.param(calls_with(clean_entry(cooldown("default-days: 7", "exclude:", '  - "overnightworks/quality/.github/workflows/*"'))), ENTRY_LINE, id="a cooldown that excludes the gate's path only"),
        pytest.param(calls_with(clean_entry() + "  - package-ecosystem: github-actions\n    directory: /other\n"), 16, id="a second github-actions entry that falls short"),
    ],
)
def test_an_entry_that_does_not_move_quality_s_pins_every_day_in_one_group_is_one_missing_finding(build_repo, files, line):
    """DEPENDABOT-1, DEPENDABOT-2, DEPENDABOT-3, DEPENDABOT-4, DEPENDABOT-5, DEPENDABOT-9, DEPENDABOT-10, DEPENDABOT-11: each way the file or an entry falls short is one `missing` finding, at the entry's line where there is one."""
    assert rows(build_repo(files)) == [(DEPENDABOT, line, FindingEvent.MISSING)]


@pytest.fixture
def findings_again(tmp_path):
    """Judges `files` in a repository of its own beside the one the test built, so a fix can be tried on a copy, and returns the findings."""

    def judge(files: dict[str, str]) -> list[Finding]:
        directory = tmp_path / "again"
        directory.mkdir()
        return rule_findings(make_repo(directory, files), RULE)

    return judge


@pytest.fixture
def judged_again(findings_again):
    """The path, line and event of each finding `findings_again` returns."""

    def judge(files: dict[str, str]) -> list[tuple[str, int | None, FindingEvent]]:
        return [(found.path, found.line, found.event) for found in findings_again(files)]

    return judge


@pytest.mark.parametrize(
    ("original", "filled"),
    [
        pytest.param(None, "{lines}", id="no file"),
        pytest.param(OTHER_ECOSYSTEM, OTHER_ECOSYSTEM + "{indented}", id="no github-actions entry"),
    ],
)
def test_the_lines_the_finding_prints_for_a_missing_file_or_entry_make_it_right_as_they_stand(build_repo, judged_again, original, filled):
    """DEPENDABOT-2: the example for a missing file is the file, and for a missing entry the entry, and each clears the rule."""
    lines = lines_to_copy(build_repo(calls_with(original)))
    assert re.search(r"cooldown:\n\s+default-days: 3\n\s+exclude:\n", lines)
    assert judged_again(calls_with(filled.format(lines=lines, indented=indent(lines, "  ")))) == []


OTHER_GROUP = '  other:\n    patterns:\n      - "pytest*"\n    update-types: [minor]\n'
DEFAULT_DAYS = "  default-days: 7\n"
SHORT_GROUP = covered('"overnightworks/quality*"', **{"update-types": "[minor]"})


@pytest.mark.parametrize(
    ("sections", "fixed", "says", "does_not_say"),
    [
        pytest.param((GROUPED, EXCLUDING_QUALITY), lambda lines: (lines, GROUPED, EXCLUDING_QUALITY), ("replace its schedule",), ("groups", "cooldown"), id="the schedule, replaced"),
        pytest.param((EVERY_DAY, "groups:\n" + OTHER_GROUP, EXCLUDING_QUALITY), lambda lines: (EVERY_DAY, lines + OTHER_GROUP, EXCLUDING_QUALITY), ("under its groups, in place",), ("schedule", "cooldown", "first"), id="the group, added among the groups the entry keeps"),
        pytest.param(
            (EVERY_DAY, GROUPED + LATER_GROUP, EXCLUDING_QUALITY),
            lambda lines: (EVERY_DAY, GROUPED + lines.removeprefix("groups:\n") + "    update-types: [minor]\n", EXCLUDING_QUALITY),
            ("exclude-patterns of those groups",),
            ("schedule", "cooldown", "first"),
            id="the exclude-patterns of a later group that contains the quality names, added",
        ),
        pytest.param((EVERY_DAY, SHORT_GROUP, EXCLUDING_QUALITY), lambda lines: (EVERY_DAY, lines, EXCLUDING_QUALITY), ("in place of any group of that name",), ("schedule", "cooldown"), id="the group, in place of the quality group that falls short"),
        pytest.param((EVERY_DAY, EXCLUDING_QUALITY), lambda lines: (EVERY_DAY, lines, EXCLUDING_QUALITY), ("or add groups where it has none",), ("schedule", "cooldown"), id="the group, added where the entry has none"),
        pytest.param((), lambda lines: (lines,), ("replace its schedule", "under its groups", "add a cooldown"), (), id="the schedule, the group and the cooldown, which Dependabot defaults where it is absent"),
        pytest.param((EVERY_DAY, GROUPED), lambda lines: (EVERY_DAY, GROUPED, lines), ("add a cooldown with default-days and the exclude",), ("replace", "schedule", "groups"), id="the cooldown, added with its days where the entry has none"),
        pytest.param(
            (EVERY_DAY, GROUPED, cooldown("default-days: 7")),
            lambda lines: (EVERY_DAY, GROUPED, lines + DEFAULT_DAYS),
            ("to the exclude list of its cooldown", "or add the exclude list where it has none"),
            ("replace", "schedule", "groups"),
            id="the cooldown, which keeps its days",
        ),
    ],
)
def test_the_finding_prints_for_an_entry_the_lines_and_the_place_that_make_it_right(build_repo, judged_again, sections, fixed, says, does_not_say):
    """DEPENDABOT-6, DEPENDABOT-12, DEPENDABOT-13: the finding prints the lines for exactly what the entry lacks and says where they go: the schedule is replaced, the group goes in place of one of its name, another group that contains a quality name gets the exclude and the cooldown's exclude is added to, so the entry's other keys, a cooldown's days included, stay."""
    repo = build_repo(calls_with(entry(*sections)))
    (found,) = rule_findings(repo, RULE)
    assert isinstance(found.fix, Example)
    lines = lines_to_copy(repo)
    assert ("default-days: 3" in lines) == ("add a cooldown" in found.fix.label)
    assert (judged_again(calls_with(entry(*fixed(lines)))), [phrase in found.fix.label for phrase in says], [phrase in found.fix.label for phrase in does_not_say]) == ([], [True] * len(says), [False] * len(does_not_say))


def test_a_patternless_group_beside_no_group_of_quality_is_reported_again_for_its_exclude_patterns_once_the_group_is_added(build_repo, findings_again):
    """DEPENDABOT-4, DEPENDABOT-6, DEPENDABOT-9, DEPENDABOT-12: the finding for an entry with no group of quality prints the group only; with that group added, the patternless group that remains is reported in a second run, whose fix names it."""
    original = calls_with(entry(EVERY_DAY, "groups:\n" + LATER_GROUP, EXCLUDING_QUALITY))
    first = lines_to_copy(build_repo(original))
    assert "later" not in first
    (found,) = findings_again(calls_with(entry(EVERY_DAY, first + LATER_GROUP, EXCLUDING_QUALITY)))
    assert (found.event, "exclude-patterns of those groups" in found.fix.label, any("later:" in line for line in found.fix.lines)) == (FindingEvent.MISSING, True, True)


def test_each_other_group_that_contains_a_quality_name_is_named_and_given_the_exclude(build_repo):
    """DEPENDABOT-9, DEPENDABOT-12: with a containing group before and one after the quality group, the fact and the lines name both."""
    (found,) = rule_findings(build_repo(calls_with(entry(EVERY_DAY, HIDDEN_FIRST + LATER_GROUP, EXCLUDING_QUALITY))), RULE)
    assert isinstance(found.fix, Example)
    assert "groups other than quality that contain names of overnightworks/quality* (taking, later)" in found.fact
    assert found.fix.lines == (
        "groups:",
        "  taking:",
        "    exclude-patterns:",
        '      - "overnightworks/quality*"',
        "  later:",
        "    exclude-patterns:",
        '      - "overnightworks/quality*"',
    )


@pytest.mark.parametrize(
    "groups",
    [
        pytest.param("groups:\n" + CATCH_ALL_GROUP + GROUPED.removeprefix("groups:\n"), id="the catch-all first"),
        pytest.param(GROUPED + CATCH_ALL_GROUP, id="the catch-all last"),
    ],
)
def test_the_group_of_quality_names_is_the_named_one_beside_a_group_of_every_name_in_either_order(build_repo, groups):
    """DEPENDABOT-11, DEPENDABOT-12: the group whose patterns are quality's is the one that keeps the names, so the catch-all gets the exclude in either order."""
    (found,) = rule_findings(build_repo(calls_with(entry(EVERY_DAY, groups, EXCLUDING_QUALITY))), RULE)
    assert isinstance(found.fix, Example)
    assert "groups other than quality that contain names of overnightworks/quality* (actions)" in found.fact
    assert found.fix.lines == ("groups:", "  actions:", "    exclude-patterns:", '      - "overnightworks/quality*"')


def test_every_gap_of_one_entry_is_named_in_the_one_finding(build_repo):
    """DEPENDABOT-6: an entry that fails all three requirements is one finding naming each of them, in one fact."""
    (found,) = rule_findings(build_repo(calls_with(entry(cooldown("default-days: 7")))), RULE)
    assert (found.fact.count("the github-actions entry"), "every day of the week" in found.fact, "overnightworks/quality*" in found.fact, "cooldown" in found.fact) == (3, True, True, True)


def test_the_door_prints_the_finding_with_its_fix_and_exits_one(build_repo, capsys):
    """DEPENDABOT-2, DEPENDABOT-6: the red row at the file carries the fact and the lines to copy, and the run is exit 1."""
    repo = build_repo(calls_with(None))
    code, output = check_output(capsys, repo)
    (found,) = rule_findings(repo, RULE)
    (row,) = rows_of(output, found)
    label, copied = fix_label_and_lines(found)
    assert (row.event, row.fact, row.fix, row.copy) == (found.event, found.fact, label, tuple(line.strip() for line in copied))
    assert_finding_vocabulary(found)
    assert code == 1


@pytest.mark.parametrize(
    "files",
    [
        pytest.param({**calls_with(None), DEPENDABOT: UNREADABLE}, id="a file that is no YAML"),
        pytest.param(calls_with("x: &a [1]\nupdates: *a\n"), id="an alias that could hide an entry"),
        pytest.param(calls_with(clean_entry("<<: {interval: weekly}\n")), id="a merge key that could hide a key"),
        pytest.param(calls_with(entry(EVERY_DAY, MERGED_GROUP)), id="a merge key in a group that could hide its keys"),
        pytest.param(calls_with(ANCHOR + entry(EVERY_DAY, "groups:\n  quality:\n    patterns: *patterns\n")), id="an alias that could hide a group's patterns"),
        pytest.param(calls_with(ANCHOR + clean_entry(cooldown("default-days: 7", "exclude: *patterns"))), id="an alias that could hide a cooldown's exclude"),
    ],
)
def test_a_dependabot_file_quality_cannot_read_refuses_the_rule_naming_the_file(build_repo, capsys, files):
    """DEPENDABOT-7: a file that is no YAML, or whose alias or merge key could hide what the rule reads, refuses the rule naming the file, and the run is exit 2."""
    repo = build_repo(files)
    assert DEPENDABOT in refusals(repo)[RULE]
    assert check_output(capsys, repo)[0] == 2


def test_a_workflow_that_cannot_be_read_refuses_the_rule_naming_the_file(build_repo, capsys):
    """DEPENDABOT-7: a workflow that is no YAML leaves the calls unknown and refuses the rule naming it, and the run is exit 2."""
    repo = build_repo({CALLER: "on: pull_request\njobs: [\n"})
    assert CALLER in refusals(repo)[RULE]
    assert check_output(capsys, repo)[0] == 2


def test_a_workflow_tracked_but_missing_on_disk_is_no_call_and_leaves_the_rule_judging_nothing(build_repo, capsys):
    """DEPENDABOT-1: a tracked workflow that is gone from the disk calls nothing, so the repository is not judged and the run is clean."""
    repo = build_repo(calls_with(None))
    (repo / CALLER).unlink()
    assert (rule_findings(repo, RULE), RULE in refusals(repo)) == ([], False)
    assert check_output(capsys, repo)[0] == 0


def test_the_checkout_of_quality_holds_no_finding_of_the_rule_and_no_switch_turns_it_off():
    """DEPENDABOT-8: quality's own workflows call its gate by their own file, so the rule judges nothing of them, and the rule is judged in every run."""
    root = Path(__file__).parents[1]
    result = dependabot_updates.check_dependabot_updates(root, checkout.tracked_files(root))
    assert (result.findings, result.extent, RULE.release.switch) == ([], 0, Switch.ALWAYS)
