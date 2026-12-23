from dataclasses import dataclass

import pytest
from logline import check as logline_check

from quality.report import FindingEvent
from quality.rules import Area, Rule
from tests.support.check import (
    area_fact,
    check_output,
    check_result,
    extent_counts,
    finding_rows,
    installed_ruff,
    printed_finding_rows,
    refusals,
    refused,
    rule_findings,
    rule_verdict,
)
from tests.support.door import CHECK_WORD, door_in
from tests.support.layout import UNCOVERED_CODE_RULE_COUNT
from tests.support.marker_allowances import marker_config

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class BrokenCall:
    """A source file whose third line breaks the event-name rule, and where the rule's finding stands."""

    path: str = "src/app/service.py"
    source: str = 'import structlog\nlog = structlog.get_logger()\nlog.info("loggedIn")\n'
    line: int = 3
    rule: str = logline_check.Rule.EVENT_NAME_SHAPE.value


@pytest.fixture
def broken() -> BrokenCall:
    return BrokenCall()


@pytest.fixture
def covered(broken):
    """The files of a repository that declares logline and holds `broken`, each part replaceable."""

    def build(source: str | None = None, path: str | None = None, declaration: str | None = None) -> dict[str, str]:
        return {
            "pyproject.toml": declaration or '[project]\nname = "app"\ndependencies = ["overnightworks-logline>=1"]\n',
            path or broken.path: broken.source if source is None else source,
        }

    return build


def logging_verdicts(repo):
    return [verdict for verdict in check_result(repo).verdicts if verdict.rule is Rule.LOGGING]


def check_code(repo, capsys) -> tuple[int, str]:
    """The exit code and output of `quality check code` over `repo`."""
    code = door_in(repo, CHECK_WORD, Area.CODE, locate_ruff=installed_ruff)
    return code, capsys.readouterr().out


def project(dependencies: str) -> str:
    return f'[project]\nname = "app"\ndependencies = [{dependencies}]\n'


@pytest.mark.parametrize(
    "declaration",
    [
        pytest.param(project('"overnightworks-logline>=1"'), id="a dependency"),
        pytest.param(project('"overnightworks-logline @ git+https://github.com/overnightworks/logline@0123456"'), id="a git dependency"),
        pytest.param(project('"Overnightworks_Logline"'), id="an uncanonical name"),
        pytest.param('[project]\nname = "app"\n[project.optional-dependencies]\nserve = ["overnightworks-logline"]\n', id="an optional group"),
        pytest.param('[dependency-groups]\ndev = ["overnightworks-logline"]\n', id="a dependency group"),
    ],
)
def test_a_repository_that_declares_logline_gets_one_finding_for_a_broken_call(build_repo, covered, broken, declaration):
    """LOGGING-1, LOGGING-3: a covered repository's finding stands at its place and names the logline rule value."""
    repo = build_repo(covered(declaration=declaration))
    (finding,) = rule_findings(repo, Rule.LOGGING)
    assert (finding.path, finding.line, finding.event, finding.fact) == (broken.path, broken.line, FindingEvent.LOG_RULE, broken.rule)


@pytest.mark.parametrize(
    "declaration",
    [
        pytest.param(project('"structlog"'), id="another package"),
        pytest.param(project('"overnightworks-logline-extra"'), id="a longer name"),
        pytest.param('[dependency-groups]\nlint = ["ruff"]\ndev = [{include-group = "lint"}]\n', id="a group that includes another group"),
        pytest.param('[project]\nname = "app"\n', id="no dependencies"),
    ],
)
def test_a_repository_that_does_not_declare_logline_gets_no_row_and_no_file_is_judged(build_repo, covered, broken, capsys, declaration):
    """LOGGING-1: a repository that does not declare logline sees no row, and no file of it is judged."""
    repo = build_repo(covered(declaration=declaration))
    code, printed = check_code(repo, capsys)
    assert (code, finding_rows(printed, f"{broken.path}:{broken.line}"), extent_counts(area_fact(printed, Area.CODE))[0]) == (
        0, [], UNCOVERED_CODE_RULE_COUNT,
    )
    assert logging_verdicts(repo) == []


@pytest.mark.parametrize("nested", [False, True], ids=["no pyproject", "a nested pyproject"])
def test_a_repository_without_a_root_declaration_gets_no_row(build_repo, covered, broken, nested):
    files = {f"app/{name}": text for name, text in covered().items()} if nested else {}
    assert logging_verdicts(build_repo({**files, broken.path: broken.source})) == []


@pytest.mark.parametrize(
    ("path", "judged"),
    [
        ("src/app/service.py", True),
        ("scripts/run_it.py", True),
        ("tests/test_service.py", False),
        ("tests/helpers.py", False),
        ("src/app/conftest.py", False),
        ("src/app/service_test.py", False),
        ("src/app/service.txt", False),
    ],
)
def test_every_python_file_that_is_no_test_file_is_judged(build_repo, covered, path, judged):
    """LOGGING-2: every tracked regular `.py` file that is no test file is judged."""
    findings = rule_findings(build_repo(covered(path=path)), Rule.LOGGING)
    assert [finding.path for finding in findings] == ([path] if judged else [])


def test_the_findings_stand_in_path_and_line_order_with_their_fix_once_after_the_last(build_repo, covered, broken, capsys):
    """LOGGING-3: the findings stand in path and source order."""
    twice = broken.source + 'log.info("loggedOut")\n'
    repo = build_repo({**covered(twice, "src/b.py"), "src/a.py": broken.source})
    code, printed = check_code(repo, capsys)
    rows = printed_finding_rows(printed, ["src/a.py:3", "src/b.py:3", "src/b.py:4"])
    assert code == 1
    assert [(location, row.fix_follows) for location, row in rows] == [("src/a.py:3", False), ("src/b.py:3", False), ("src/b.py:4", True)]


@pytest.mark.parametrize(
    ("prefix", "line_end"),
    [("", ""), ("\ufeff", ""), ("", "  # noqa")],
    ids=["plain", "behind a byte order mark", "with a noqa on its line"],
)
def test_a_broken_call_is_a_log_rule_row_with_its_fix_and_the_run_is_red(build_repo, covered, broken, capsys, prefix, line_end):
    """LOGGING-3, LOGGING-7: no comment clears the finding, and a leading byte order mark changes nothing."""
    repo = build_repo(covered(prefix + broken.source.rstrip("\n") + line_end + "\n"))
    code, printed = check_code(repo, capsys)
    (row,) = finding_rows(printed, f"{broken.path}:{broken.line}")
    assert (code, row.event, row.fact, row.fix_follows) == (1, FindingEvent.LOG_RULE, broken.rule, True)
    assert "docs/logging-standard.md" in row.fix


@pytest.mark.parametrize("rule", [logline_check.Rule.EVENT_NAME_SHAPE.value, "S307"], ids=["naming the logline rule", "naming a ruff code"])
def test_a_marker_allowance_aimed_at_the_finding_never_clears_it(build_repo, covered, broken, rule):
    """LOGGING-7: nothing in a repository clears a finding."""
    repo = build_repo({**covered(), "quality/config.toml": marker_config(path=broken.path, rule=rule)})
    assert [(finding.path, finding.line) for finding in rule_findings(repo, Rule.LOGGING)] == [(broken.path, broken.line)]


def test_a_logging_finding_and_a_print_call_stand_side_by_side_each_with_its_fix(build_repo, covered, broken, capsys):
    """LOGGING-3: the finding stands beside the code area's other findings."""
    repo = build_repo(covered(broken.source + 'print("x")\n'))
    code, printed = check_code(repo, capsys)
    (logged,) = finding_rows(printed, f"{broken.path}:{broken.line}")
    (printing,) = finding_rows(printed, f"{broken.path}:{broken.line + 1}")
    assert (code, logged.event, printing.event, logged.fix_follows, printing.fix_follows) == (
        1, FindingEvent.LOG_RULE, FindingEvent.PRINT_CALL, True, True,
    )
    assert logged.fix != printing.fix


def test_a_covered_repository_without_a_broken_call_is_clean_and_counts_the_logging_rule(build_repo, covered, broken, capsys):
    """LOGGING-3: a covered repository without a finding is green, and the rule counts among the code area's rules."""
    repo = build_repo(covered(broken.source.replace("loggedIn", "session.started")))
    code, printed = check_code(repo, capsys)
    assert (code, extent_counts(area_fact(printed, Area.CODE))[0]) == (0, UNCOVERED_CODE_RULE_COUNT + 1)
    verdict = rule_verdict(repo, Rule.LOGGING)
    assert (verdict.notes, verdict.findings, verdict.refusal, verdict.measured_only) == ((), (), None, False)


def test_a_text_the_check_cannot_parse_refuses_the_rule_naming_the_file(build_repo, covered, broken, capsys):
    """LOGGING-4: ruff reads a text that nests 250 parentheses; Python's parser refuses it."""
    nested = f"x = {'(' * 250}1{')' * 250}\n"
    repo = build_repo(covered(nested))
    assert broken.path in refusals(repo)[Rule.LOGGING]
    code, printed = check_output(capsys, repo)
    assert (code, refused(printed, Area.CODE)) == (2, True)


def test_a_root_pyproject_that_cannot_be_read_refuses_the_rule_naming_the_file(build_repo, broken, capsys):
    """LOGGING-1: the declaration is checked before logline judges any file, in every repository, so a broken root `pyproject.toml` refuses the code area."""
    repo = build_repo({"pyproject.toml": "[project\n", broken.path: broken.source})
    named = {rule for rule, reason in refusals(repo).items() if "pyproject.toml" in reason}
    assert {Rule.LITERAL_TEXT, Rule.LOCATOR_TEXT, Rule.CATALOG_CHECK, Rule.RENDER_PASS, Rule.LOGGING} <= named
    assert check_output(capsys, repo)[0] == 2


def test_a_catalogs_table_that_design_refuses_leaves_the_logging_finding_standing(build_repo, covered, broken, capsys):
    """LOGGING-1: the logline declaration is read on its own, whatever the catalogs table beside it holds."""
    declaration = (
        project('"overnightworks-logline>=1", "overnightworks-design[catalogs]>=1"')
        + '[tool.design-catalogs]\ncatalogs = "/abs"\n'
    )
    repo = build_repo(covered(declaration=declaration))
    assert Rule.LOCATOR_TEXT in refusals(repo)
    assert [(finding.path, finding.line) for finding in rule_findings(repo, Rule.LOGGING)] == [(broken.path, broken.line)]
    assert check_output(capsys, repo)[0] == 2


def test_a_text_that_exhausts_the_check_refuses_the_rule_naming_the_file(build_repo, covered, broken, monkeypatch):
    """LOGGING-4: a text the check exhausts the interpreter on refuses the rule, named with the file."""
    def exhausted(source, path):
        raise RecursionError

    monkeypatch.setattr(logline_check, "check", exhausted)
    assert broken.path in refusals(build_repo(covered()))[Rule.LOGGING]


def test_any_other_exception_of_the_check_is_not_caught(build_repo, covered, monkeypatch):
    """LOGGING-4: any other exception of the check is not caught."""
    def broken_check(source, path):
        raise ArithmeticError

    repo = build_repo(covered())
    monkeypatch.setattr(logline_check, "check", broken_check)
    with pytest.raises(ArithmeticError):
        check_result(repo)


def test_a_file_that_assigns_sys_unraisablehook_gets_a_finding_for_its_own_setup(build_repo, covered):
    """The host's own `sys.unraisablehook` is one of the setup assignments logline's check reports."""
    path = "src/app/setup.py"
    repo = build_repo(covered("import sys\n\nsys.unraisablehook = print\n", path))
    findings = [finding for finding in rule_findings(repo, Rule.LOGGING) if finding.path == path]
    assert [(finding.line, finding.fact) for finding in findings] == [(3, logline_check.Rule.OWN_SETUP.value)]


def test_an_event_held_in_a_same_module_final_string_constant_gets_no_event_not_literal_finding(build_repo, covered):
    path = "src/app/service.py"
    source = 'from typing import Final\n\nimport structlog\n\nlog = structlog.get_logger()\nLOGGED_IN: Final = "logged_in"\nlog.info(LOGGED_IN)\n'
    repo = build_repo(covered(source, path))
    facts = [finding.fact for finding in rule_findings(repo, Rule.LOGGING) if finding.path == path]
    assert logline_check.Rule.EVENT_NOT_LITERAL.value not in facts
