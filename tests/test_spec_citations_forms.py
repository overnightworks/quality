import pytest

from quality.rules import Rule
from tests.support.check import check_output, rule_findings
from tests.support.specs import SPEC, found, spec_with

DEFINING = ["- X-1: a rule.", "- X-3: another rule."]
CITING = {"tests/test_a.py": 'def test_it():\n    """X-1, X-3: it."""\n'}
FIRST_LINE = 4


def judged(build_repo, *lines: str):
    """The repository whose cited rules are followed by `lines`, which start at line `FIRST_LINE`."""
    return build_repo({**spec_with(*DEFINING, *lines), **CITING})


@pytest.mark.integration
@pytest.mark.parametrize(
    ("line", "token"),
    [
        ("- **LB1** text", "LB1"),
        ("- **CF2.** text", "CF2"),
        ("1. **LB-1** text", "LB-1"),
        ("### REQ-CATALOG-01: text", "REQ-CATALOG-01"),
        ("#### X-9: text", "X-9"),
        ("Rules are refused. (GH-1)", "GH-1"),
        ("- Rules are refused. (GH-1)  ", "GH-1"),
        ("| a row | refused (GH-1)", "GH-1"),
        ("- **LB1** text (GH-1)", "LB1"),
        ("- **X-3** text (GH-1)", "GH-1"),
        ("### X-1: edge (GH-1)", "GH-1"),
    ],
    ids=[
        "bold", "bold with a full stop", "bold in a numbered item", "heading", "deeper heading", "trailing",
        "trailing in an item with spaces after", "trailing in a table row", "two forms in a line",
        "an undefined trailing token after a defined bold", "an undefined trailing token after a defined heading",
    ],
)
def test_an_id_in_a_form_no_rule_reads_is_an_unread_form_at_its_line_and_the_run_is_red(build_repo, capsys, line, token):
    """CITE-37, CITE-38: one finding per line, whose fact names the token and whose fix asks for the rule form."""
    repo = judged(build_repo, line)
    (finding,) = rule_findings(repo, Rule.SPEC_CITATION)
    assert (finding.event.value, finding.path, finding.line, token in finding.fact, "ID:" in finding.fix) == ("unread form", SPEC, FIRST_LINE, True, True)
    assert check_output(capsys, repo)[0] == 1


@pytest.mark.integration
def test_each_line_with_a_form_is_its_own_finding(build_repo):
    """CITE-37."""
    assert found(judged(build_repo, "- **LB1** a", "", "### REQ-A-01: b", "c. (GH-1)")) == [
        ("unread form", SPEC, 4), ("unread form", SPEC, 6), ("unread form", SPEC, 7)
    ]


@pytest.mark.integration
@pytest.mark.parametrize(
    "lines",
    [
        ["Hard-wrapped text that ends in a rule (X-1)"],
        ["## X-2: its edge", "- X-2 (retired)."],
        ["- **X-3**: text"],
        ["- **X-3.** text"],
        ["### X-1: the heading of a rule defined above"],
    ],
    ids=["trailing", "heading of a retired rule", "bold", "bold with a full stop", "heading of a live rule"],
)
def test_a_token_a_rule_of_the_tree_defines_is_a_mention_and_no_finding(build_repo, lines):
    """CITE-38: live or retired."""
    assert found(judged(build_repo, *lines)) == []


@pytest.mark.integration
@pytest.mark.parametrize(
    "lines",
    [
        ["Hard-wrapped text that ends in a mention (Y-1)."],
        ["A mention (GH-1) in the middle of a line."],
        ["**LB1** opens a paragraph."],
        ["## P2: a step"],
        ["### E-ADOPT-05 -- text"],
        ["### E-ADOPT-05 text"],
        ["- **Label** text"],
        ["Prose with a step - **LB1** in the middle"],
        ["| a | - **AB2** |"],
        ["See C# X-9: a note"],
        ["    ## Z-9: indented code"],
        ["```", "- **LB1** text", "### REQ-A-01: b", "c. (GH-1)", "```"],
        ["~~~markdown", "- **LB1** text", "~~~"],
    ],
    ids=[
        "a full stop after the parentheses", "parentheses in the middle", "bold opening a paragraph", "a step label in a heading",
        "an ID without a colon in a heading", "an ID and a word in a heading", "a bold word", "a bold token in the middle of a line",
        "a bold token in a table cell", "a hash in the middle of a line", "an indented heading", "fenced forms", "tilde fenced forms",
    ],
)
def test_a_near_miss_and_fenced_code_hold_no_unread_form(build_repo, lines):
    """CITE-37, CITE-38: the token wider than an ID is read in a list item only, and a form needs its place and its colon."""
    assert found(judged(build_repo, *lines)) == []
