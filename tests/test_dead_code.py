"""The dead-code rule: a production name that no production line uses, found by vulture's visitor over the trees quality parsed."""

import pytest
from vulture.core import Item, Vulture

from quality import dead_code
from quality.report import FindingEvent, Unparsable
from quality.rules import Area, Rule, Switch
from tests.support.check import area_fact, area_finding_rows, check_streams, extent_counts, rule_findings
from tests.support.dead_code import APP, SHOP, in_app, judge, places

INCIDENT = "def call_offer_of():\n    return 1\n"
CALLED_BY_TESTS = "from shop.app import call_offer_of\n\n\ndef test_it():\n    assert call_offer_of()\n"


def listed(statement: str) -> dict[str, str]:
    """The incident's shape: the function is listed by `statement` and called only from a test."""
    return {**SHOP, APP: f"{statement}\n\n\n{INCIDENT}", "tests/test_app.py": CALLED_BY_TESTS}


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ({**SHOP, APP: INCIDENT, "tests/test_app.py": CALLED_BY_TESTS}, [(APP, 1, "function call_offer_of")]),
        ({**SHOP, APP: INCIDENT + "\n\nuse(call_offer_of)\n", "tests/test_app.py": CALLED_BY_TESTS}, []),
        ({**SHOP, APP: INCIDENT, "src/shop/other.py": "from shop.app import call_offer_of\n\n\ndef run():\n    return call_offer_of()\n"}, [("src/shop/other.py", 4, "function run")]),
    ],
    ids=["a function only tests call", "a function a production file calls", "a function another production file imports and calls"],
)
def test_only_a_use_in_a_production_file_counts(files, expected):
    """DEAD-1: the rule reads the production half, so a name only tests use is dead."""
    assert places(files) == expected


def test_the_vulture_settings_and_whitelists_of_the_repository_take_no_part():
    """DEAD-2: a `[tool.vulture]` table and a whitelist module under `tests/support` leave the finding, and a name
    vulture's packaged whitelists list stays dead."""
    files = {
        "pyproject.toml": '[tool.vulture]\nignore_names = ["call_offer_of", "argtypes"]\nmin_confidence = 100\n',
        "src/shop/__init__.py": "",
        APP: f"import ctypes\n\nuse(ctypes)\n\n\n{INCIDENT}\n\ndef argtypes():\n    return 1\n",
        "tests/support/whitelist.py": "call_offer_of\nargtypes\n",
    }
    assert places(files) == [(APP, 6, "function call_offer_of"), (APP, 10, "function argtypes")]


def test_an_attribute_assigned_on_another_object_is_reached_by_its_own_reach_and_no_whitelist():
    """DEAD-2, DEAD-15: `lib.fn.argtypes = ...` is no finding, though no production line reads `argtypes`."""
    assert places(in_app("import ctypes\n\nlib = ctypes.CDLL(None)\nlib.fn.argtypes = [1]\n", used=("lib",))) == []


@pytest.mark.parametrize(
    "statement",
    ['__all__ = ["call_offer_of"]', '__all__ = ("call_offer_of",)', '__all__: list[str] = ["call_offer_of"]', '__all__ = []\n__all__ += ["call_offer_of"]'],
    ids=["a list", "a tuple", "an annotated assignment", "an augmented assignment"],
)
def test_a_name_listed_in_all_is_not_used_by_the_listing(statement):
    """DEAD-3: a name a module lists in `__all__` stays dead, whatever form the assignment takes."""
    assert [(path, fact) for path, _, fact in places(listed(statement))] == [(APP, "function call_offer_of")]


@pytest.mark.parametrize(
    "comment",
    ["# noqa", "# noqa: V103", "# noqa: F401", "# NOQA: V103,F401"],
    ids=["a bare noqa", "vulture's code", "ruff's code", "both codes in capitals"],
)
def test_a_noqa_comment_changes_nothing(comment):
    """DEAD-4: a `# noqa` comment, bare or with a code, leaves the finding."""
    text = f"import json  {comment}\n\n\ndef orphan():  {comment}\n    return 1\n"
    assert places(in_app(text)) == [(APP, 1, "import json"), (APP, 4, "function orphan")]


KINDS = [
    ("class Orphan:\n    pass\n", (), [(1, "class Orphan")]),
    ("def orphan():\n    return 1\n", (), [(1, "function orphan")]),
    ("class Holder:\n    def orphan(self):\n        return 1\n", ("Holder",), [(2, "method orphan")]),
    ("class Holder:\n    @property\n    def orphan(self):\n        return 1\n", ("Holder",), [(2, "property orphan")]),
    ("import json\n", (), [(1, "import json")]),
    ("orphan = 1\n", (), [(1, "variable orphan")]),
    ("class Holder:\n    def __init__(self):\n        self.orphan = 1\n", ("Holder",), [(3, "attribute orphan")]),
    ("def run():\n    return 1\n    print(2)\n", ("run",), [(3, "unreachable code return")]),
]


@pytest.mark.parametrize(
    ("text", "used", "expected"),
    KINDS,
    ids=["a class", "a function", "a method", "a property", "an import", "a variable", "an attribute", "an unreachable line"],
)
def test_every_kind_vulture_reports_is_a_finding(text, used, expected):
    """DEAD-5: an unused import, variable, attribute, function, method, property and class and an unreachable line each
    stand as a finding."""
    assert places(in_app(text, used=used)) == [(APP, line, fact) for line, fact in expected]


def test_a_kind_vulture_may_report_that_the_rule_does_not_name_is_refused(monkeypatch):
    """DEAD-5: an unknown `typ` raises, so a vulture release that reports a ninth kind is no silent gap."""
    monkeypatch.setattr(Vulture, "get_unused_code", lambda self: [Item("orphan", "interface", self.filename, 1, 1)])
    with pytest.raises(ValueError, match="interface"):
        judge(in_app("orphan = 1\n"))


@pytest.mark.parametrize(
    ("path", "text", "fact"),
    [
        ("src/shop/testing.py", "def test_ready():\n    return 1\n", "function test_ready"),
        ("src/shop/testing.py", "class TestKit:\n    pass\n", "class TestKit"),
        ("src/shop/testdata/loader.py", "def test_ready():\n    return 1\n", "function test_ready"),
    ],
    ids=["a test function in a testing module", "a test class in a testing module", "a test function in a testdata folder"],
)
def test_a_production_name_vulture_would_take_for_a_test_is_a_finding(path, text, fact):
    """DEAD-5: a `test_` function or a `Test` class of a production file is a finding, whatever its file or folder is
    called: vulture's own test-file convention is never in play."""
    assert [found for _, _, found in places({**SHOP, path: text})] == [fact]


def test_a_prose_type_comment_neither_hides_nor_breaks_the_file():
    """DEAD-5: a comment `# type: some prose` is no type comment, so the unused function below it is a finding and one
    used only below it is clean."""
    text = "x = f()  # type: some prose\n\n\ndef orphan():\n    return 1\n"
    assert places(in_app(text, used=("x",))) == [(APP, 4, "function orphan")]
    assert places(in_app(text, used=("x", "orphan"))) == []


def test_findings_print_sorted_by_path_line_and_name():
    """DEAD-19: findings come sorted by path, line and name, whatever order the files were read in."""
    files = {**SHOP, "src/shop/z.py": "def b(): return 1\ndef a(): return 1\n", "src/shop/b.py": "def z(): return 1\n", APP: "x = 1; y = 2\n"}
    assert places(files) == [
        (APP, 1, "variable x"), (APP, 1, "variable y"), ("src/shop/b.py", 1, "function z"),
        ("src/shop/z.py", 1, "function b"), ("src/shop/z.py", 2, "function a"),
    ]


def test_a_finding_names_its_kind_and_name_and_the_ways_out():
    """DEAD-18: a finding stands as `dead` at its path and line, its fact the kind and the name; its fix is to delete it
    or use it from production code."""
    (finding,) = judge(in_app(INCIDENT)).findings
    assert (finding.rule, finding.event, finding.location, finding.fact) == (Rule.DEAD_CODE, FindingEvent.DEAD, f"{APP}:1", "function call_offer_of")
    assert finding.fix == "delete it or use it from production code"


def test_the_extent_is_the_number_of_production_files():
    """DEAD-1, DEAD-19: the rule's extent counts the production files it read, tests left out."""
    assert judge({**SHOP, APP: "x = 1\n", "tests/test_a.py": "y = 1\n"}).extent == 2


@pytest.mark.parametrize(
    ("source", "reason"),
    [
        (b"x = '\xe9'\n", "src/shop/app.py is not valid Python"),
        (b"def (:\n", "src/shop/app.py is not valid Python"),
        (b"x = " + b" + ".join([b'"a"'] * 4000) + b"\n", "src/shop/app.py is nested too deeply to read"),
    ],
    ids=["not UTF-8", "not Python", "nested too deeply"],
)
def test_a_production_file_python_cannot_read_leaves_the_rule_unable_to_judge(source, reason):
    """DEAD-20: a file Python cannot decode or parse, or one nested too deeply for the walk, is `unparsable`."""
    with pytest.raises(Unparsable, match=reason):
        dead_code.check_dead_code({APP: "100644"}, {APP: source}, {})


def test_the_rule_has_no_switch():
    """DEAD-21: nothing of the repository turns the rule off."""
    assert Rule.DEAD_CODE.release.switch is Switch.ALWAYS


@pytest.mark.integration
def test_the_code_row_stands_with_a_dead_row_and_exits_one_and_a_clean_row_counts_the_rule(build_repo, capsys):
    """DEAD-18, DEAD-19: a finding stands as a `dead` row at its line under the `code` row, and a clean `code` row counts the
    rule among its rules, in a repository checked out under a path pytest names `test_...`."""
    repo = build_repo({**SHOP, APP: INCIDENT})
    code, out, err = check_streams(capsys, repo)
    assert [(location, row.event, row.fact) for location, row in area_finding_rows(out, Area.CODE)] == [(f"{APP}:1", FindingEvent.DEAD, "function call_offer_of")]
    assert (code, err) == (1, "")
    assert [finding.fix for finding in rule_findings(repo, Rule.DEAD_CODE)] == ["delete it or use it from production code"]
    clean_code, clean_out, _ = check_streams(capsys, build_repo({**SHOP, APP: INCIDENT + "\n\nuse(call_offer_of)\n"}))
    assert (clean_code, extent_counts(area_fact(clean_out, Area.CODE))[0]) == (0, sum(rule.area is Area.CODE and rule is not Rule.LOGGING for rule in Rule))
