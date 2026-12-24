import ast
from pathlib import Path

import pytest

from quality import clones, rules
from quality.baseline_file import ClonePair, Place, read_baseline, twin_totals
from quality.ratchet import Area
from quality.rules import Rule
from tests.support.check import area_fact, extent_counts, refusal_row, rule_verdict
from tests.support.check import check_output as run
from tests.support.clones import function
from tests.support.door import CHECK_WORD, fixed

pytestmark = pytest.mark.integration

QUALITY_ITSELF = Path(__file__).parents[1]


def pairs_by_area(files: dict[str, str]) -> dict[Area, int]:
    """The cross-file pairs among `files`, counted the way the report counts them."""
    return clones.summarise_pairs(clones.find_pairs({path: text.encode() for path, text in files.items()}).pairs)


@pytest.mark.parametrize(
    ("files", "production", "tests"),
    [
        ({"src/a.py": function("first", "a", "b", 10, 0), "src/b.py": function("second", "left", "right", 10, 0)}, 1, 0),
        ({"src/a.py": function("first", "a", "b") + "\n\n" + function("second", "c", "d")}, 0, 0),
        ({"src/a.py": function("first", "a", "b", passes=1), "src/b.py": function("second", "c", "d", passes=1)}, 0, 0),
        ({"src/a.py": function("first", "a", "b"), "src/b.py": function("second", "c", "d")}, 1, 0),
        ({"tests/test_a.py": function("first", "a", "b"), "tests/test_b.py": function("second", "c", "d")}, 0, 1),
        ({"tests/test_a.py": function("first", "a", "b"), "src/b.py": function("second", "c", "d")}, 1, 0),
        ({"src/a.py": function("first", "a", "b"), "src/b.ts": function("second", "c", "d")}, 0, 0),
        ({"src/a.ts": function("first", "a", "b"), "src/b.ts": function("first", "a", "b")}, 0, 0),
    ],
    ids=[
        "CLONE-1 a renamed-locals copy across two files is one pair",
        "CLONE-1 a copy inside one file is no pair",
        "CLONE-1 a 39-token copy is no pair",
        "CLONE-1 a 40-token copy is one pair",
        "CLONE-3 a copy between two tests counts as tests",
        "CLONE-3 a test that copies production counts as production",
        "CLONE-10 a .ts copy of a Python function is no pair",
        "CLONE-10 two identical .ts files are no pair",
    ],
)
def test_pairs_are_counted_by_area(files, production, tests):
    """CLONE-1, CLONE-3, CLONE-4, CLONE-10: pairs are counted by area. The 39-token function is the 40-token one with
    one `pass` less (3 + 35 + 1 = 39)."""
    assert pairs_by_area(files) == {Area.PRODUCTION: production, Area.TESTS: tests}


def test_a_docstring_does_not_count_towards_the_tokens():
    """CLONE-1: the 39-token body plus a docstring is still 39 tokens, so no pair."""
    documented = function("first", "a", "b", passes=1).replace(":\n", ':\n    """Says what it does."""\n', 1)
    files = {"src/a.py": documented, "src/b.py": function("second", "c", "d", passes=1)}
    assert pairs_by_area(files) == {Area.PRODUCTION: 0, Area.TESTS: 0}


@pytest.mark.parametrize(
    ("names_kept", "literals_kept", "stream"),
    [
        (False, False, "arguments arg ID FunctionDef arguments arg ID Return Call Attribute ID Name ID keyword ID Constant N keyword ** Name ID"),
        (False, True, "arguments arg ID FunctionDef arguments arg ID Return Call Attribute ID Name ID keyword ID Constant 2 keyword ** Name ID"),
        (True, False, "arguments arg a FunctionDef inner arguments arg x Return Call Attribute b Name a keyword k Constant N keyword ** Name x"),
        (True, True, "arguments arg a FunctionDef inner arguments arg x Return Call Attribute b Name a keyword k Constant 2 keyword ** Name x"),
    ],
    ids=["names folded, literals folded", "names folded, literals kept", "names kept, literals folded", "names kept, literals kept"],
)
def test_the_token_stream_keeps_names_and_literals_as_asked(names_kept, literals_kept, stream):
    """CLONE-1: the clone rule keeps neither; a nested `def` emits its name only when names are kept, and a `**` spread has none."""
    function = ast.parse("def f(a):\n    def inner(x):\n        return a.b(k=2, **x)\n").body[0]
    assert clones.tokens(function, names_kept, literals_kept) == stream.split()


BINARY_OPERATORS = ["+", "-", "*", "/", "//", "%", "**", "<<", ">>", "|", "^", "&", "@"]


def operator_chain(name: str, operators: int) -> str:
    """A function that is one `x = a OP 1` statement per operator, each operator different.

    The parameter is `arguments`, `arg`, `ID` (3 tokens) and a statement is `Assign`, `Name`, `ID`, `BinOp`, `Name`,
    `ID`, the operator, `Constant`, `N` (9 tokens). A 5-token window holds at most one operator, so the windows
    holding one are all different, and the 4 windows between two operators are the same 4 windows everywhere.
    """
    body = "".join(f"    x = a {BINARY_OPERATORS[index]} 1\n" for index in range(operators))
    return f"def {name}(a):\n{body}"


@pytest.mark.parametrize(
    ("longer", "shorter", "pairs"),
    [(9, 8, 1), (8, 7, 0)],
    ids=[
        "CLONE-1 a copy missing 1 of 9 statements is at the threshold and one pair",
        "CLONE-1 a copy missing 1 of 8 statements is below the threshold and no pair",
    ],
)
def test_the_similarity_threshold_is_ninety_percent(longer, shorter, pairs):
    """CLONE-1, counted by hand for n statements (3 + 9n tokens, so 9n - 1 windows).

    The windows holding operator i are 5, or 3 for the last operator, which the end of the function cuts short.
    The windows holding none are 3 at the start plus the 4 between two operators, 2 of them the same, so 7. That
    leaves 5(n - 1) + 3 + 7 = 5n + 5 different windows: 50 for 9 statements, 45 for 8, 40 for 7. The shorter
    function has no window the longer one lacks, so the intersection is the shorter's windows and the union the
    longer's: 45 of 50 = 0.9 for 9 and 8 statements, 40 of 45 = 0.889 for 8 and 7.
    """
    files = {"src/a.py": operator_chain("longer", longer), "src/b.py": operator_chain("shorter", shorter)}
    assert pairs_by_area(files) == {Area.PRODUCTION: pairs, Area.TESTS: 0}


def test_a_pair_is_named_by_path_and_qualified_symbol_whatever_the_line():
    """CLONE-2: lines inserted above the copy and an edited neighbour leave the pair's name unchanged."""
    first, second = function("first", "a", "b"), function("second", "c", "d")
    neighbour = "def neighbour(a):\n    return a\n"
    edited_neighbour = "def neighbour(a, b):\n    c = a\n    return b\n"
    before = clones.find_pairs({"src/a.py": first.encode(), "src/b.py": f"{neighbour}\n\n{second}".encode()}).pairs
    after = clones.find_pairs({"src/a.py": first.encode(), "src/b.py": f"import os\n\n\n{edited_neighbour}\n\n{second}\nx = 1\n".encode()}).pairs
    assert before == after == {ClonePair(Place("src/a.py", "first"), Place("src/b.py", "second"))}


def test_methods_and_repeated_names_get_the_size_rules_symbols():
    """CLONE-2, SIZE-5: a method is `Class.method` and a second function of a name defined twice is numbered, as the
    size rule names them."""
    first = "class Holder:\n" + "".join(f"    {line}\n" for line in function("method", "self", "b").splitlines())
    second = function("method", "a", "b") + function("method", "c", "d")
    pairs = clones.find_pairs({"src/a.py": first.encode(), "src/b.py": second.encode()}).pairs
    assert {pair.first.symbol for pair in pairs} | {pair.second.symbol for pair in pairs} == {"Holder.method", "method", "method#2"}


def test_a_file_python_cannot_parse_has_no_pair_and_leaves_the_clone_rule_clean_while_the_python_rules_exit_2(build_repo, capsys):
    """CLONE-5, SECURITY-18, PRIVATE-15: with no baseline the clone rule skips a file Python cannot parse and is not refused, while
    the `code` row refuses with `ruff cannot parse` and the private-name rule's parse reason and the run exits 2."""
    files = {"src/a.py": function("first", "a", "b"), "src/broken.py": "def broken(:\n"}
    repo = build_repo(files)
    code, output = run(capsys, repo)
    clone = rule_verdict(repo, Rule.CLONE)
    assert (code, clone.refusal, clone.extent) == (2, None, 0), output
    reasons = [f"{refusal_row('code')}2 reasons", "✗ ruff cannot parse src/broken.py", "✗ src/broken.py is not valid Python"]
    assert [reason for reason in reasons if reason in output] == reasons, output


def test_quality_holds_its_own_clone_table_and_its_clean_debt_row_counts_the_ceiling_file(capsys):
    """ROW-18 and TWIN-16: quality's own `[clones]` table is enforced, so its clean `debt` row counts the entries, pairs, test twins and copied test helpers its ceiling file holds."""
    code, out, err = fixed(capsys, QUALITY_ITSELF, CHECK_WORD, rules.Area.DEBT)
    output = out + err
    held = read_baseline(QUALITY_ITSELF)
    expected = [len(held.size), len(held.clones), *twin_totals(held.test_twins).values()]
    assert (code, extent_counts(area_fact(output, "debt"))) == (0, expected), output
