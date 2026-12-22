import os

import pytest

from quality.baseline_file import BASELINE_PATH
from quality.config_entries import CONFIG_PATH
from quality.report import FindingEvent, NoteEvent
from quality.rules import Rule
from tests.support.baselines import EMPTY_CLONES_TABLE, rendered, spec_table
from tests.support.check import area_fact, check_output, refusals, rule_findings, rule_notes
from tests.support.git_repositories import put
from tests.support.specs import (
    SPEC,
    declaring,
    foreign_entry,
    found,
    implemented_entry,
    ruled,
    spec_with,
    spec_without_authority,
    uncited_ids,
)

UNCITED = ["X-1"]


def cited_by_python(docstring: str, name: str = "test_it") -> dict[str, str]:
    return {"tests/test_a.py": f'def {name}():\n    """{docstring}"""\n'}


def cited_by_script(title: str, call: str = "it", path: str = "web/a.test.ts") -> dict[str, str]:
    return {path: f"{call}({title}, () => {{}});\n"}


def id_table(header: str, second: str = "Text") -> list[str]:
    """A table with the header `header` and `second` that holds one row with an ID and one without."""
    return [f"| {header} | {second} |", "| --- | --- |", "| X-1 | a row |", "| not an id | a row |"]


CEILING = EMPTY_CLONES_TABLE + "\n"
WITHOUT_THE_TABLE = {
    "no ceiling file": {},
    "a ceiling file without the table": {BASELINE_PATH: rendered(EMPTY_CLONES_TABLE)},
}
STALE_TABLES = {
    "an empty table": CEILING + "[spec_citations]\n",
    "a table holding the ID": CEILING + spec_table("X-1"),
    "a table holding another ID": CEILING + spec_table("X-9"),
    "a list that is a string": CEILING + '[spec_citations]\nuncited = "X-1"\n',
    "a table that is none": "spec_citations = 3\n\n" + CEILING,
    "a table with another key": CEILING + "[spec_citations]\nother = []\n",
}
EVERY_BASELINE = {**WITHOUT_THE_TABLE, **{name: {BASELINE_PATH: text} for name, text in STALE_TABLES.items()}}


@pytest.mark.integration
@pytest.mark.parametrize(
    "spec",
    [
        ["- X-1: a rule."],
        ["* X-1: a rule."],
        ["+ X-1: a rule."],
        ["1. X-1: a rule."],
        ["1) X-1: a rule."],
        ["- Parent:", "    - X-1: nested."],
    ],
    ids=["dash", "star", "plus", "number and dot", "number and parenthesis", "nested item"],
)
def test_a_list_item_that_opens_with_an_id_and_a_colon_defines_it(build_repo, spec):
    """CITE-1: every list marker and any indent define."""
    assert uncited_ids(build_repo(spec_with(*spec))) == UNCITED


@pytest.mark.integration
def test_a_byte_order_mark_hides_neither_the_first_line_nor_the_authority_line(build_repo):
    """CITE-1, CITE-40: a file's first line is read without its byte order mark."""
    repo = build_repo({SPEC: "\ufeff" + spec_with("- X-1: a rule.")[SPEC]})
    assert found(repo) == [("uncited", SPEC, 2)]


@pytest.mark.integration
@pytest.mark.parametrize(
    "spec",
    [
        ["- X-1 (retired)."],
        ["- X-1 is a rule."],
        ["Prose names (X-1) in passing."],
        ["```", "- X-1: an example.", "```"],
        ["~~~", "- X-1: an example.", "~~~"],
        ["```", "~~~", "- X-1: an example.", "```"],
        ["````markdown", "```", "- X-1: an example.", "```", "- X-2: still an example.", "````"],
        ["# Rules", "", "| X-1 | row |"],
        ["- Rules:", "", "# Table", "", "| X-1 | row |"],
        ["- Rules:", "", "Prose.", "", "| X-1 | row |"],
        ["\u0662. X-1: an Arabic-Indic list marker."],
        ["\uff12) X-1: a fullwidth list marker."],
        ["- X-\u0662\u0666: Arabic-Indic digits."],
        ["- X-\uff12\uff16: fullwidth digits."],
        ["# Rules", "", *id_table("Id")],
        ["# Rules", "", *id_table("IDs")],
        ["# Rules", "", *id_table("ID number")],
        ["# Rules", "", *id_table("Name", "ID")],
        ["# Rules", "", *id_table("**ID**")],
        ["```", *id_table("ID"), "```"],
    ],
    ids=["retired", "no colon", "parenthesised prose", "backtick fence", "tilde fence", "tilde line in a backtick fence", "short fence in a longer one", "table without rule", "table after heading", "table after prose", "arabic-indic marker", "fullwidth marker", "arabic-indic digits", "fullwidth digits", "header Id", "header IDs", "header with other text", "ID in the second column", "header ID in emphasis", "ID table in a fence"],
)
def test_nothing_else_defines_an_id(build_repo, spec):
    """CITE-1: retired IDs need no test; a colon-less item, a fence, prose, a table not under a rule whose header's first
    cell is not exactly `ID` and a list marker that is no ASCII digit define nothing."""
    assert found(build_repo(spec_without_authority(*spec))) == []


@pytest.mark.integration
@pytest.mark.parametrize("header", ["ID", "Name", "Id"])
def test_a_table_row_under_a_rule_defines_its_first_cell(build_repo, header):
    """CITE-1: whatever the table's header says."""
    spec = ["- X-1: a rule:", "", f"  | {header} | Text |", "  | --- | --- |", "  | X-2 | a row |", "  | not an id | a row |"]
    assert uncited_ids(build_repo(spec_with(*spec))) == ["X-1", "X-2"]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("spec", "cited"),
    [
        pytest.param(id_table("ID"), {}, id="start of the document"),
        pytest.param(["# Rules", "", *id_table("ID")], {}, id="under a heading"),
        pytest.param(["Prose.", "", *id_table("ID")], {}, id="after prose"),
        pytest.param(["- X-0: a rule.", "", "# Table", "", *id_table("ID")], cited_by_python("X-0: it."), id="after a rule and a heading"),
        pytest.param(["  " + line for line in id_table("ID")], {}, id="indented"),
        pytest.param(
            [*id_table("ID"), "", "| Name | Text |", "| --- | --- |", "| X-2 | a row |"], {}, id="a later table with another header"
        ),
    ],
)
def test_a_table_whose_header_opens_with_id_defines_its_rows_wherever_it_stands(build_repo, spec, cited):
    """CITE-1: a row whose first cell is no ID and a later table with another header define nothing."""
    assert uncited_ids(build_repo({**spec_with(*spec), **cited})) == UNCITED


@pytest.mark.integration
def test_only_tracked_markdown_files_define(build_repo):
    """CITE-1: an untracked `.md` file defines nothing."""
    repo = build_repo(spec_with("- X-1: a rule."))
    (repo / "docs/untracked.md").write_text("- X-3: a rule.\n")
    assert found(repo) == [("uncited", SPEC, 2)]


@pytest.mark.integration
@pytest.mark.parametrize(
    "files",
    [
        {"a.md": ruled("- X-1: a rule.\n"), "b.md": ruled("- X-1: a rule.\n")},
        {"a.md": ruled("- X-1: a rule.\n\n  | X-1 | row |\n")},
        {"a.md": ruled("- X-1: a rule.\n\n# Table\n\n| ID | Text |\n| --- | --- |\n| X-1 | row |\n")},
    ],
    ids=["two files", "an item and a row", "an item and a row of an ID table"],
)
def test_an_id_defined_twice_is_one_uncited_id_and_a_duplicate(build_repo, files):
    """CITE-1, CITE-26: the first definition is the ID, each later one a duplicate."""
    assert [event for event, _, _ in found(build_repo(files))] == ["uncited", "duplicate"]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("docstring", "uncited"),
    [
        ("X-1: it.", ["X-2", "X-3"]),
        ("Spec: X-1: it.", ["X-2", "X-3"]),
        ("X-1, X-2: it.", ["X-3"]),
        ("X-1 and X-2: it.", ["X-3"]),
        ("X-1, and X-2: it.", ["X-3"]),
        ("X-1, X-2 and X-3: it.", []),
        ("Does it. X-1.", ["X-1", "X-2", "X-3"]),
        ("Does it.\n\n    X-1: it.", ["X-1", "X-2", "X-3"]),
    ],
    ids=["head", "Spec label", "comma head", "and head", "comma and head", "mixed head", "later mention", "later line"],
)
def test_a_python_test_docstring_cites_the_ids_at_its_head(build_repo, docstring, uncited):
    """CITE-2, CITE-35: every ID of the head counts, a later mention does not."""
    spec = spec_with("- X-1: a.", "- X-2: b.", "- X-3: c.")
    assert uncited_ids(build_repo({**spec, **cited_by_python(docstring)})) == uncited


@pytest.mark.integration
def test_a_method_of_a_class_cites(build_repo):
    """CITE-2."""
    files = {"tests/test_a.py": 'class TestA:\n    def test_it(self):\n        """X-1: it."""\n'}
    assert found(build_repo({**spec_with("- X-1: a."), **files})) == []


def cited_at(path: str, docstring: str = "X-1: it.") -> dict[str, str]:
    return {path: f'def test_x():\n    """{docstring}"""\n'}


@pytest.mark.integration
@pytest.mark.parametrize(
    "path", ["tests/e2e/prove.py", "tests/conftest.py", "tests/e2e/conftest.py", "scripts/prove.py"],
    ids=["another name in a test folder", "conftest", "a nested conftest", "outside a test folder"],
)
def test_a_python_file_pytest_does_not_collect_by_its_name_cites_nothing(build_repo, capsys, path):
    """CITE-36, CITE-2: the ID only it cites is `uncited`, and the run is red."""
    repo = build_repo({**spec_with("- X-1: a."), **cited_at(path)})
    assert (found(repo), check_output(capsys, repo)[0]) == ([("uncited", SPEC, 2)], 1)


@pytest.mark.integration
@pytest.mark.parametrize("path", ["tests/test_a.py", "tests/a_test.py", "scripts/test_b.py", "a_test.py", "tests/e2e/oidc/test_bearer.py"])
def test_a_python_file_pytest_collects_by_its_name_cites_in_any_folder(build_repo, path):
    """CITE-36: `test_*.py` and `*_test.py`, in a test folder or outside one."""
    assert found(build_repo({**spec_with("- X-1: a."), **cited_at(path)})) == []


@pytest.mark.integration
def test_a_python_file_pytest_does_not_collect_cites_no_undefined_id(build_repo):
    """CITE-36: the citation of an ID defined nowhere is no finding where the file is never run."""
    files = {**spec_with("- X-1: a."), **cited_by_python("X-1: it."), **cited_at("tests/e2e/prove.py", "X-9: it.")}
    assert found(build_repo(files)) == []


@pytest.mark.integration
def test_a_script_test_keeps_the_directory_rule_pytests_names_do_not_apply_to(build_repo):
    """CITE-3."""
    assert found(build_repo({**spec_with("- X-1: a."), **cited_by_script("'X-1: it'", path="tests/helpers.ts")})) == []


@pytest.mark.integration
@pytest.mark.parametrize(
    "files",
    [
        {"tests/test_a.py": '"""X-1: the module."""\n'},
        {"tests/test_a.py": 'class TestA:\n    """X-1: the class."""\n'},
        {"tests/test_a.py": 'def helper():\n    """X-1: a helper."""\n'},
        {"tests/test_a.py": "def test_it():\n    # X-1: a comment\n    pass\n"},
        {"src/a.py": 'def test_it():\n    """X-1: not a test file."""\n'},
    ],
    ids=["module", "class", "helper", "comment", "non-test file"],
)
def test_nothing_else_cites_in_python(build_repo, files):
    """CITE-2, CITE-35: only the head of a test function's docstring cites."""
    assert uncited_ids(build_repo({**spec_with("- X-1: a."), **files})) == UNCITED


@pytest.mark.integration
@pytest.mark.parametrize(
    ("files", "uncited"),
    [
        (cited_by_script('"X-1: it"'), ["X-2"]),
        (cited_by_script('"X-1: it"', call="test"), ["X-2"]),
        (cited_by_script("`X-1: it`"), ["X-2"]),
        (cited_by_script("'X-1: it'", path="web/a.spec.js"), ["X-2"]),
        (cited_by_script('"X-1: it"', path="web/__tests__/a.ts"), ["X-2"]),
        (cited_by_script('"X-1 and X-2: it"'), []),
        (cited_by_script("'X-1: adds %s to %i'", call="it.each([[1, 2]])"), ["X-2"]),
        (cited_by_script("`X-1: $name`", call="test.each(cases)"), ["X-2"]),
        (cited_by_script('"X-1: it"', call="test.each([\n  // a ) comment [\n  { name: 'a)', of: [`b(${c}`, /* ( */ (1)] },\n])"), ["X-2"]),
        (cited_by_script('"X-1: it"', call="it.each<[number]>([[1]])"), ["X-2"]),
        (cited_by_script('"X-1: it"', call="test.each<{\n  name: string;\n  of: Array<Set<string>>;\n}>(cases)"), ["X-2"]),
        (cited_by_script('"X-1: it"', call="it.each<[() => void, (a: A) => B<C>]>(cases)"), ["X-2"]),
    ],
    ids=[
        "it", "test", "template without a hole", "spec file", "tests directory", "and head", "it.each", "test.each",
        "each over a nested table on several lines", "each with a type argument", "each with a type argument on several lines",
        "each with a function type in its type argument",
    ],
)
def test_a_script_test_cites_by_the_head_of_its_name(build_repo, files, uncited):
    """CITE-3, CITE-50."""
    assert uncited_ids(build_repo({**spec_with("- X-1: a.", "- X-2: b."), **files})) == uncited


@pytest.mark.integration
@pytest.mark.parametrize(
    "files",
    [
        cited_by_script('"X-1: it"', call="describe"),
        cited_by_script("`X-1: ${name}`"),
        cited_by_script('"X-1: it"', call="it.skip"),
        cited_by_script('"X-1: it"', path="web/a.ts"),
        {"web/a.test.ts": "// X-1: a comment\nit('does it', () => {});\n"},
        {"web/a.test.ts": "it('does it, X-1', () => {});\n"},
        {"web/a.test.ts": "expect(/x/.test('X-1: it')).toBe(true);\n"},
        {"web/a.test.ts": "suite.it('X-1: it', () => {});\n"},
        cited_by_script('"X-1: it"', call="describe.each([1])"),
        cited_by_script('"X-1: it"', call="it.skip.each([1])"),
        cited_by_script('"X-1: it"', call="test.only.each([1])"),
        cited_by_script('"X-1: it"', call="suite.it.each([1])"),
        cited_by_script("`X-1: ${name}`", call="it.each([1])"),
        cited_by_script('"does %s"', call="it.each(['X-1: a row'])"),
        cited_by_script('"X-1: it"', call="it.each([1])", path="web/a.ts"),
        cited_by_script('"X-1: it"', call="it.each`\n  a\n  ${1}\n`"),
    ],
    ids=[
        "describe", "template with a hole", "a modifier", "non-test file", "comment", "later mention", "method test", "method it",
        "describe.each", "a skipped each", "an only each", "method it.each", "each with a hole in its title", "a title inside the table",
        "each in a non-test file", "a tagged template table",
    ],
)
def test_nothing_else_cites_in_a_script(build_repo, files):
    """CITE-3, CITE-50: `describe`, a template with a hole, a modifier, a table, a comment and a non-test file do not cite."""
    assert uncited_ids(build_repo({**spec_with("- X-1: a."), **files})) == UNCITED


@pytest.mark.integration
@pytest.mark.parametrize("baseline", EVERY_BASELINE.values(), ids=EVERY_BASELINE.keys())
def test_a_live_id_no_test_cites_is_uncited_at_its_definition_whatever_the_baseline_holds(build_repo, capsys, baseline):
    """CITE-8, CITE-28, ROW-41: no table is needed and none excuses the ID: it is `uncited` at its path and line, the run
    is red, no note stands and the debt row counts no spec ID."""
    repo = build_repo({**spec_with("- X-1: a."), **baseline})
    (finding,) = rule_findings(repo, Rule.SPEC_CITATION)
    code, output = check_output(capsys, repo)
    assert (finding.event, finding.path, finding.line, finding.fact, finding.fix) == (
        FindingEvent.UNCITED, SPEC, 2, "spec ID X-1 is cited by no test", "cite it at the head of a test, or in a script as a comment on its first line after an optional #! line"
    )
    assert (code, rule_notes(repo, Rule.SPEC_CITATION), "uncited spec ID" in output) == (1, [], False)


@pytest.mark.integration
@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        pytest.param(["- X-1: a.", "- X-2: b.", "- X-3: c."], [("uncited", SPEC, 2), ("uncited", SPEC, 3), ("uncited", SPEC, 4)], id="list items"),
        pytest.param(["# Rules", "", *id_table("ID")[:3], "| X-2 | a row |"], [("uncited", SPEC, 6), ("uncited", SPEC, 7)], id="rows of an ID table"),
    ],
)
def test_every_uncited_id_is_a_finding_at_its_own_definition(build_repo, spec, expected):
    """CITE-1, CITE-8."""
    assert found(build_repo(spec_with(*spec))) == expected


@pytest.mark.integration
def test_a_table_an_earlier_release_wrote_holds_no_id_and_a_cited_one_is_no_can_fall(build_repo):
    """CITE-8, CITE-28: the listed ID stays `uncited` though the table holds it, and the one a test cites yields no
    `can fall`."""
    baseline = {BASELINE_PATH: CEILING + spec_table("X-1", "X-2")}
    repo = build_repo({**spec_with("- X-1: a.", "- X-2: b."), **cited_by_python("X-2: it."), **baseline})
    assert found(repo) == [("uncited", SPEC, 2)]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("spec", "event"),
    [(spec_with("- X-2: b."), "undefined"), (spec_without_authority("- X-1 (retired)."), "retired")],
    ids=["defined nowhere", "retired"],
)
@pytest.mark.parametrize(
    ("citing", "path", "line"),
    [
        ({"tests/test_a.py": 'def test_one():\n    pass\n\n\ndef test_two():\n    """X-1: it."""\n'}, "tests/test_a.py", 5),
        ({"web/a.test.ts": "// a comment\nit('X-1: it', () => {});\n"}, "web/a.test.ts", 2),
    ],
    ids=["a Python test", "a script test"],
)
def test_a_citation_of_an_undefined_or_retired_id_is_a_finding_at_the_citing_test(build_repo, spec, event, citing, path, line):
    """CITE-25: `undefined` for an ID defined nowhere and `retired` for a retired one, at the test that cites it, without a table."""
    repo = build_repo({**spec, **citing})
    assert [row for row in found(repo) if row[0] != "uncited"] == [(event, path, line)]


@pytest.mark.integration
def test_every_test_that_cites_an_undefined_id_is_a_finding(build_repo):
    """CITE-25."""
    tests = {"tests/test_a.py": 'def test_one():\n    """Z-1: it."""\n\n\ndef test_two():\n    """Z-1: it."""\n'}
    assert found(build_repo({**spec_without_authority("- X-1 (retired)."), **tests})) == [
        ("undefined", "tests/test_a.py", 1),
        ("undefined", "tests/test_a.py", 5),
    ]


@pytest.mark.integration
def test_an_id_that_differs_by_a_token_is_another_id(build_repo):
    """CITE-1, CITE-25: `CSRF-01` is not `CSRF-1`."""
    files = {**spec_with("- CSRF-1: a."), **cited_by_python("CSRF-01: it.")}
    assert found(build_repo(files)) == [("uncited", SPEC, 2), ("undefined", "tests/test_a.py", 1)]


@pytest.mark.integration
def test_every_definition_after_the_first_is_a_duplicate_naming_the_first(build_repo):
    """CITE-26: an ID defined in two files and as a table row is `duplicate` at each later definition."""
    files = {"docs/a.md": "- X-1: a.\n", "docs/b.md": "\n- X-1: b.\n\n  | X-1 | row |\n"}
    repo = build_repo(files)
    duplicates = [finding for finding in rule_findings(repo, Rule.SPEC_CITATION) if finding.event is FindingEvent.DUPLICATE]
    assert [(finding.path, finding.line, finding.fact) for finding in duplicates] == [
        ("docs/b.md", 2, "spec ID X-1 is defined again, first at docs/a.md:1"),
        ("docs/b.md", 4, "spec ID X-1 is defined again, first at docs/a.md:1"),
    ]


@pytest.mark.integration
def test_a_repository_whose_ids_are_all_cited_is_clean_and_its_debt_row_counts_no_spec_part(build_repo, capsys):
    """CITE-8, ROW-18, ROW-41: a retired ID needs no test, no note stands and the row ends with its clone pairs."""
    spec = spec_with("- X-1: a.", "- X-2 (retired).")
    repo = build_repo({**spec, **cited_by_python("X-1: it."), BASELINE_PATH: rendered(EMPTY_CLONES_TABLE)})
    code, output = check_output(capsys, repo)
    assert (code, rule_notes(repo, Rule.SPEC_CITATION)) == (0, [])
    assert area_fact(output, "debt").endswith("0 clone pairs")


UNREAD = {
    "a Markdown file that is not UTF-8": ("docs/x.md", b"\xff"),
    "a script test the lexer refuses": ("web/a.test.ts", b"const a = `\n"),
    "a script test that is not UTF-8": ("web/c.test.ts", b"\xff"),
    "a Markdown file the tree lacks": ("docs/x.md", None),
    "a script test the tree lacks": ("web/a.test.ts", None),
}


FIRST_UNREAD = next(iter(UNREAD))
UNREAD_UNDER_A_BASELINE = [
    *((kind, "no ceiling file") for kind in UNREAD),
    *((FIRST_UNREAD, baseline) for baseline in EVERY_BASELINE if baseline != "no ceiling file"),
]


@pytest.mark.integration
@pytest.mark.parametrize(("unread", "baseline"), UNREAD_UNDER_A_BASELINE, ids=[f"{unread} under {baseline}" for unread, baseline in UNREAD_UNDER_A_BASELINE])
def test_a_tracked_file_the_rule_cannot_read_makes_it_cannot_judge_whatever_the_baseline_holds(build_repo, capsys, unread, baseline):
    """CITE-9, CITE-28: an unread file can hide a definition or a citation, so the rule names it and the run exits 2."""
    name, content = UNREAD[unread]
    repo = build_repo({**spec_with("- X-1: a."), name: "", **EVERY_BASELINE[baseline]})
    put(repo / name, content)
    assert refusals(repo)[Rule.SPEC_CITATION] == f"spec IDs cannot be judged, 1 file not read: {name}"
    assert check_output(capsys, repo)[0] == 2


@pytest.mark.integration
def test_every_unread_file_is_named_in_order(build_repo):
    """CITE-9."""
    files = {**spec_with("- X-1: a."), "web/b.test.ts": "const a = `\n", "web/a.test.ts": "it('does it, () => {});\n"}
    assert refusals(build_repo(files))[Rule.SPEC_CITATION].endswith("2 files not read: web/a.test.ts, web/b.test.ts")


@pytest.mark.integration
@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every file")
def test_a_markdown_file_the_filesystem_refuses_makes_the_rule_cannot_judge(build_repo):
    """CITE-9."""
    repo = build_repo({**spec_with("- X-1: a."), "docs/x.md": "- X-2: a.\n"})
    (repo / "docs/x.md").chmod(0)
    assert "docs/x.md" in refusals(repo)[Rule.SPEC_CITATION]


@pytest.mark.integration
@pytest.mark.parametrize("baseline", [WITHOUT_THE_TABLE["no ceiling file"], {BASELINE_PATH: rendered(EMPTY_CLONES_TABLE)}], ids=["no ceiling file", "a ceiling file"])
def test_a_python_test_file_that_does_not_parse_cites_nothing_and_does_not_refuse_the_rule(build_repo, baseline):
    """CITE-24, ROW-43: the rule judges what it can read; with a ceiling file `size` refuses the area, without one it
    names the file in a `not measured` note."""
    repo = build_repo({**spec_with("- X-1: a."), "tests/test_a.py": "def test_it(:\n", **baseline})
    assert (Rule.SPEC_CITATION in refusals(repo), found(repo)) == (False, [("uncited", SPEC, 2)])
    if baseline:
        assert Rule.SIZE in refusals(repo)
    else:
        assert [(note.path, note.event) for note in rule_notes(repo, Rule.SIZE)] == [("tests/test_a.py", NoteEvent.NOT_MEASURED)]


CALLING = "docs/calling.md"
OWNED = {CALLING: ruled("- CALLING-1: a rule.\n- CALLING-2: another.\n")}


@pytest.mark.integration
def test_a_citation_of_an_id_defined_nowhere_is_not_judged_where_its_prefix_is_declared_foreign(build_repo):
    """CITE-14: no `undefined` finding, and the declared prefix is no unused declaration."""
    files = {**spec_with("- X-1: a."), **cited_by_python("X-1 and LANG-7: it."), **declaring(foreign_entry("LANG"))}
    assert found(build_repo(files)) == []


@pytest.mark.integration
@pytest.mark.parametrize(
    ("entries", "expected"),
    [
        ((), [("undefined", "tests/test_a.py", 1)]),
        ((foreign_entry("REQ"),), [("undefined", "tests/test_a.py", 1)]),
        ((foreign_entry("REQ-AUTH"),), []),
    ],
    ids=["no declaration", "a shorter prefix", "the whole prefix"],
)
def test_a_prefix_is_compared_exactly_to_the_part_before_the_last_number(build_repo, entries, expected):
    """CITE-30: `REQ` does not cover `REQ-AUTH-3`."""
    repo = build_repo({**cited_by_python("REQ-AUTH-3: it."), **spec_with("- X-1 (retired)."), **declaring(*entries)})
    assert [row for row in found(repo) if row[0] != "unused"] == expected


CONFLICTS = {
    "a live ID of the prefix defined here": (spec_with("- LANG-7: a."), "", [("uncited", SPEC, 2), ("conflict", CONFIG_PATH, None)]),
    "a retired ID of the prefix defined here and cited": (
        spec_without_authority("- LANG-7 (retired)."), "LANG-7: it.", [("conflict", CONFIG_PATH, None), ("retired", "tests/test_a.py", 1)]
    ),
}


@pytest.mark.integration
@pytest.mark.parametrize(("spec", "docstring", "expected"), CONFLICTS.values(), ids=CONFLICTS.keys())
def test_a_declared_prefix_the_tree_defines_is_a_conflict_and_its_ids_are_judged_as_any_other(build_repo, spec, docstring, expected):
    """CITE-19, CITE-30: the declaration is `conflict` at the config, and the local ID is judged locally."""
    files = {**spec, **(cited_by_python(docstring) if docstring else {}), **declaring(foreign_entry("LANG"))}
    assert found(build_repo(files)) == expected


@pytest.mark.integration
def test_a_declared_prefix_the_tree_defines_exempts_no_citation_of_a_deleted_id(build_repo):
    """CITE-19: a repository cannot silence the undefined citations of its own prefix."""
    files = {**spec_with("- ST-1: a."), **cited_by_python("ST-1 and ST-9: it."), **declaring(foreign_entry("ST"))}
    assert found(build_repo(files)) == [("conflict", CONFIG_PATH, None), ("undefined", "tests/test_a.py", 1)]


@pytest.mark.integration
def test_a_conflict_names_the_first_definition_of_the_prefix_and_the_way_out(build_repo):
    """CITE-19."""
    files = {**spec_with("- ST-3: a.", "- ST-1: b."), **cited_by_python("ST-1 and ST-3: it."), **declaring(foreign_entry("ST"))}
    (finding,) = rule_findings(build_repo(files), Rule.SPEC_CITATION)
    assert (finding.fact, finding.fix) == (
        f"[[spec_citations.foreign]] prefix ST is defined here, first at {SPEC}:2",
        "delete its [[spec_citations.foreign]] entry from quality/config.toml, or give the local IDs a prefix of their own",
    )


@pytest.mark.integration
def test_a_declared_prefix_no_foreign_citation_matches_is_unused(build_repo):
    """CITE-17: `unused` at the config, fixed by deleting the entry, without a table."""
    files = {**spec_with("- X-1: a."), **cited_by_python("X-1: it."), **declaring(foreign_entry("LANG"))}
    (finding,) = rule_findings(build_repo(files), Rule.SPEC_CITATION)
    assert (finding.event, finding.path, finding.fact, finding.fix) == (
        FindingEvent.UNUSED, CONFIG_PATH, "[[spec_citations.foreign]] prefix LANG matches no citation",
        "delete its [[spec_citations.foreign]] entry from quality/config.toml",
    )


@pytest.mark.integration
@pytest.mark.parametrize(
    ("declared", "findings"),
    [(True, []), (False, [("uncited", CALLING, 2), ("uncited", CALLING, 3)])],
    ids=["declared", "undeclared"],
)
def test_an_id_of_a_declared_document_is_not_uncited(build_repo, declared, findings):
    """CITE-15: the declared document's ID is no `uncited` finding, without a table."""
    repo = build_repo({**OWNED, **(declaring(implemented_entry(CALLING)) if declared else {})})
    assert found(repo) == findings


@pytest.mark.integration
def test_an_id_of_a_declared_document_that_the_repositorys_own_test_cites_counts_as_cited(build_repo):
    """CITE-31: the citation is no `undefined` one and the document stays in use."""
    files = {**OWNED, **cited_by_python("CALLING-1: it."), **declaring(implemented_entry(CALLING))}
    assert found(build_repo(files)) == []


JUDGED_IN_A_DECLARED_DOCUMENT = {
    "a second definition": ({"docs/a.md": ruled("- CALLING-1: first.\n"), CALLING: ruled("- CALLING-1: again.\n- CALLING-2: b.\n")}, {}, [("uncited", "docs/a.md", 2), ("duplicate", CALLING, 2)]),
    "a duplicate inside it": ({CALLING: ruled("- CALLING-1: a.\n- CALLING-1: b.\n")}, {}, [("duplicate", CALLING, 3)]),
    "a retired citation": ({CALLING: ruled("- CALLING-1 (retired).\n- CALLING-2: b.\n")}, cited_by_python("CALLING-1: it."), [("retired", "tests/test_a.py", 1)]),
    "an undefined citation": ({CALLING: ruled("- CALLING-1: a.\n")}, cited_by_python("CALLING-9: it."), [("undefined", "tests/test_a.py", 1)]),
}


@pytest.mark.integration
@pytest.mark.parametrize(("files", "tests", "expected"), JUDGED_IN_A_DECLARED_DOCUMENT.values(), ids=JUDGED_IN_A_DECLARED_DOCUMENT.keys())
def test_a_declared_document_silences_neither_a_duplicate_nor_a_retired_or_undefined_citation(build_repo, files, tests, expected):
    """CITE-15, CITE-31: only the uncited ID is left to the implementers."""
    repo = build_repo({**files, **tests, **declaring(implemented_entry(CALLING))})
    assert found(repo) == expected


UNUSED_DOCUMENTS = {
    "a path no file holds": {SPEC: "- X-1: a.\n"},
    "a file with a retired ID only": {CALLING: "- CALLING-1 (retired).\n"},
    "a file with no ID": {CALLING: "Prose.\n"},
}


@pytest.mark.integration
@pytest.mark.parametrize("files", UNUSED_DOCUMENTS.values(), ids=UNUSED_DOCUMENTS.keys())
def test_a_declared_document_that_defines_no_live_id_is_unused(build_repo, files):
    """CITE-32: `unused` at the path, fixed by deleting the entry."""
    repo = build_repo({**files, **declaring(implemented_entry(CALLING))})
    unused = [finding for finding in rule_findings(repo, Rule.SPEC_CITATION) if finding.event is FindingEvent.UNUSED]
    assert [(finding.path, finding.fact, finding.fix) for finding in unused] == [
        (
            CALLING, "[[spec_citations.implemented]] matches no tracked file that defines a live spec ID",
            "delete its [[spec_citations.implemented]] entry from quality/config.toml",
        )
    ]


@pytest.mark.integration
def test_a_malformed_declaration_refuses_the_rule(build_repo):
    """CITE-16, CITE-33, CITE-34: the rule reads the declarations, so a config it cannot read leaves it unjudged, as every rule that reads the config."""
    repo = build_repo({**spec_with("- X-1: a."), **declaring(implemented_entry("docs/"))})
    assert Rule.SPEC_CITATION in refusals(repo)
