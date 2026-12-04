import pytest

from quality.rules import Rule
from tests.support.check import check_output, rule_findings
from tests.support.specs import (
    AUTHORITY_LINE,
    HEAD_AUTHORITY_LINE,
    SPEC,
    declaring,
    found,
    implemented_entry,
    spec_with,
    spec_without_authority,
)

AUTHORITY_LINES = [
    AUTHORITY_LINE,
    "Ruled by the operator: the reader line follows.",
    HEAD_AUTHORITY_LINE,
    "Decided by the head: the reader line follows.",
]


def citing(*identifiers: str) -> dict[str, str]:
    """A test file whose tests cite each of `identifiers`."""
    return {"tests/test_a.py": "".join(f'def test_{number}():\n    """{identifier}: it."""\n\n\n' for number, identifier in enumerate(identifiers))}


@pytest.mark.integration
def test_a_live_id_under_no_authority_line_is_missing_at_its_section_and_the_run_is_red(build_repo, capsys):
    """CITE-41, CITE-40: the fact names the count and the first ID, the fix the line."""
    repo = build_repo({**spec_without_authority("# T", "- X-1: a rule."), **citing("X-1")})
    (finding,) = rule_findings(repo, Rule.SPEC_CITATION)
    assert (finding.event.value, finding.path, finding.line, "1 spec ID" in finding.fact, "X-1" in finding.fact, AUTHORITY_LINE in finding.fix, HEAD_AUTHORITY_LINE in finding.fix, "subsections" in finding.fix) == (
        "missing", SPEC, 1, True, True, True, True, True
    )
    assert check_output(capsys, repo)[0] == 1


@pytest.mark.integration
@pytest.mark.parametrize(
    "line", AUTHORITY_LINES, ids=["the operator's, a full stop", "the operator's, a colon", "the head's, a full stop", "the head's, a colon"]
)
def test_an_authority_line_of_the_operator_or_the_head_ends_in_a_full_stop_or_a_colon(build_repo, line):
    """CITE-40."""
    assert found(build_repo({**spec_without_authority("# T", line, "- X-1: a rule."), **citing("X-1")})) == []


@pytest.mark.integration
def test_a_subsection_stands_under_the_authority_line_of_a_section_that_holds_it(build_repo):
    """CITE-39, CITE-40."""
    lines = ["# T", AUTHORITY_LINE, "## A", "- X-1: a.", "### B", "- X-2: b."]
    assert found(build_repo({**spec_without_authority(*lines), **citing("X-1", "X-2")})) == []


@pytest.mark.integration
def test_the_authority_of_a_section_ends_at_the_next_heading_of_its_level(build_repo):
    """CITE-39, CITE-41: the later section and its subsection are each judged alone."""
    lines = ["## A", AUTHORITY_LINE, "- X-1: a.", "## B", "- X-2: b.", "### C", "- X-3: c."]
    repo = build_repo({**spec_without_authority(*lines), **citing("X-1", "X-2", "X-3")})
    assert found(repo) == [("missing", SPEC, 4), ("missing", SPEC, 6)]
    assert ["X-2" in finding.fact for finding in rule_findings(repo, Rule.SPEC_CITATION)] == [True, False]


@pytest.mark.integration
@pytest.mark.parametrize(
    "lines",
    [
        ["A reader line.", AUTHORITY_LINE],
        ["Decided by the operator."],
        ["ruled by the operator."],
        ["Ruled by the operator"],
        ["Ruled by the operators."],
        ["Decided by the head"],
        ["Decided by the heads."],
        ["Ruled by the head."],
        ["decided by the head."],
        ["Decided by the operator and the head."],
        ["A reader line.", HEAD_AUTHORITY_LINE],
        ["```", AUTHORITY_LINE, "```"],
        ["```", "text", "```", AUTHORITY_LINE],
    ],
    ids=[
        "after a reader line", "another verb", "another case", "no punctuation", "another word", "the head's without punctuation",
        "the head's another word", "the head's another verb", "the head's another case", "both authorities in one line",
        "the head's after a reader line", "inside a fence", "after a fence",
    ],
)
def test_only_the_first_line_of_a_section_names_its_authority_and_exactly(build_repo, lines):
    """CITE-40: the line elsewhere, in another case or without its punctuation names none, and a fence's line is code."""
    repo = build_repo({**spec_without_authority("# T", "", *lines, "", "- X-1: a rule."), **citing("X-1")})
    assert found(repo) == [("missing", SPEC, 1)]


@pytest.mark.integration
def test_a_heading_inside_fenced_code_opens_no_section(build_repo):
    """CITE-39: outside fenced code."""
    lines = ["## A", AUTHORITY_LINE, "```sh", "# comment", "```", "- X-1: a."]
    assert found(build_repo({**spec_without_authority(*lines), **citing("X-1")})) == []


@pytest.mark.integration
def test_a_blank_line_between_the_heading_and_the_authority_line_is_no_gap(build_repo):
    """CITE-40: the first non-blank line."""
    assert found(build_repo({**spec_without_authority("# T", "", AUTHORITY_LINE, "- X-1: a."), **citing("X-1")})) == []


@pytest.mark.integration
def test_one_finding_per_innermost_section_whose_fix_says_an_enclosing_line_covers_subsections(build_repo):
    """CITE-41, CITE-40: the file's own section is judged apart from its headings."""
    repo = build_repo({**spec_without_authority("# T", "- X-1: a.", "## A", "- X-2: b.", "- X-3: c."), **citing("X-1", "X-2", "X-3")})
    findings = rule_findings(repo, Rule.SPEC_CITATION)
    assert [(finding.line, "1 spec ID" in finding.fact, "X-1" in finding.fact) for finding in findings] == [(1, True, True), (3, False, False)]
    assert ["2 spec IDs" in findings[1].fact, "X-2" in findings[1].fact] == [True, True]
    assert all("subsections" in finding.fix for finding in findings)


@pytest.mark.integration
@pytest.mark.parametrize(
    ("lines", "cited", "expected"),
    [
        (["- X-1: a."], ["X-1"], [("missing", SPEC, 1)]),
        ([AUTHORITY_LINE, "- X-1: a."], ["X-1"], []),
        (["- X-1: a.", "# T", "- X-2: b."], ["X-1", "X-2"], [("missing", SPEC, 1), ("missing", SPEC, 2)]),
        ([AUTHORITY_LINE, "# T", "- X-1: a.", "# U", "- X-2: b."], ["X-1", "X-2"], []),
    ],
    ids=["no heading", "no heading and the line", "before a heading and under it", "the line at the first line covers every heading"],
)
def test_a_whole_file_is_a_section_that_opens_at_its_first_line(build_repo, lines, cited, expected):
    """CITE-39, CITE-41."""
    assert found(build_repo({**spec_without_authority(*lines), **citing(*cited)})) == expected


@pytest.mark.integration
def test_an_authority_line_covers_its_own_file_only(build_repo):
    """CITE-39, CITE-41."""
    files = {**spec_with("- X-1: a."), "docs/other.md": "- X-2: b.\n", **citing("X-1", "X-2")}
    assert found(build_repo(files)) == [("missing", "docs/other.md", 1)]


@pytest.mark.integration
def test_a_retired_id_needs_no_authority_line(build_repo):
    """CITE-41."""
    assert found(build_repo(spec_without_authority("# T", "- X-1 (retired)."))) == []


@pytest.mark.integration
def test_a_row_of_an_id_table_needs_an_authority_line(build_repo):
    """CITE-41."""
    repo = build_repo({**spec_without_authority("| ID | Text |", "| --- | --- |", "| X-1 | a row |"), **citing("X-1")})
    assert found(repo) == [("missing", SPEC, 1)]


@pytest.mark.integration
def test_an_implemented_document_needs_an_authority_line_as_any_other(build_repo):
    """CITE-41: the document's IDs need no citation here, and its sections still name their authority."""
    document = "docs/contract.md"
    assert found(build_repo({document: "- C-1: a.\n", **declaring(implemented_entry(document))})) == [("missing", document, 1)]


@pytest.mark.integration
@pytest.mark.parametrize("line", [AUTHORITY_LINE, HEAD_AUTHORITY_LINE], ids=["the operator's", "the head's"])
def test_an_authority_line_over_no_live_rule_is_unused_at_its_own_line(build_repo, line):
    """CITE-42: the fix asks for IDs for the section's rules or their move out."""
    repo = build_repo(spec_without_authority("## A", line, "Prose."))
    (finding,) = rule_findings(repo, Rule.SPEC_CITATION)
    assert (finding.event.value, finding.path, finding.line, "IDs" in finding.fix) == ("unused", SPEC, 2, True)


@pytest.mark.integration
def test_a_rule_of_a_subsection_counts_for_its_section_and_a_retired_one_does_not(build_repo):
    """CITE-42: a section holds the live rules of its subsections."""
    lines = ["## A", AUTHORITY_LINE, "### B", "- X-1: a.", "## C", AUTHORITY_LINE, "- X-2 (retired)."]
    assert found(build_repo({**spec_without_authority(*lines), **citing("X-1")})) == [("unused", SPEC, 6)]
