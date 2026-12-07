"""The dead-code rule: a production name that no production line uses, found by vulture's visitor over the trees quality parsed."""

from operator import itemgetter

import pytest
from vulture.core import Item, Vulture

from quality import dead_code
from quality.config_allowances import DeadTable
from quality.report import CannotJudge, FindingEvent, NoteEvent, Unparsable
from quality.rules import Area, Rule, Switch
from tests.support.check import area_fact, area_finding_rows, check_streams, extent_counts, rule_findings, rule_verdict
from tests.support.dead_code import APP, NO_ENTRIES, SHOP, allowance, in_app, judge, library, places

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
    files = {**SHOP, "src/shop/z.py": "def b(): return 1\ndef a(): return 1\n", "src/shop/b.py": "def z(): return 1\n", APP: "import zlib; a = 1\n"}
    assert places(files) == [
        (APP, 1, "variable a"), (APP, 1, "import zlib"), ("src/shop/b.py", 1, "function z"),
        ("src/shop/z.py", 1, "function b"), ("src/shop/z.py", 2, "function a"),
    ]


def test_a_finding_names_its_kind_and_name_and_the_ways_out():
    """DEAD-18: a finding stands as `dead` at its path and line, its fact the kind and the name; its fix is to delete it
    or use it from production code."""
    (finding,) = judge(in_app(INCIDENT)).findings
    assert (finding.rule, finding.event, finding.location, finding.fact) == (Rule.DEAD_CODE, FindingEvent.DEAD, f"{APP}:1", "function call_offer_of")
    assert finding.fix == "delete it or use it from production code, or declare its reach in a [[dead.allow]] entry of quality/config.toml"


def test_the_extent_is_the_number_of_production_files():
    """DEAD-1, DEAD-19: the rule's extent counts the production files it read, tests left out."""
    assert judge({**SHOP, APP: "x = 1\n", "tests/test_a.py": "y = 1\n"}).extent == 2


@pytest.mark.parametrize(
    ("source", "reason"),
    [
        (b"x = '\xe9'\n", "src/shop/app.py is not valid Python"),
        (b"def (:\n", "src/shop/app.py is not valid Python"),
        (b"x = " + b" + ".join([b'"a"'] * 4000) + b"\n", "src/shop/app.py is nested too deeply to read"),
        (b"x = " + b" + ".join([b"1"] * 100000) + b"\n", "src/shop/app.py is nested too deeply to read"),
    ],
    ids=["not UTF-8", "not Python", "nested too deeply to walk", "nested too deeply to parse"],
)
def test_a_production_file_python_cannot_read_leaves_the_rule_unable_to_judge(source, reason):
    """DEAD-20: a file Python cannot decode or parse, or one nested too deeply for the walk, is `unparsable`."""
    with pytest.raises(Unparsable, match=reason):
        dead_code.check_dead_code({APP: "100644"}, {APP: source}, {}, NO_ENTRIES)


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
    assert [finding.fix for finding in rule_findings(repo, Rule.DEAD_CODE)] == [dead_code.ALLOWABLE_FIX]
    clean_code, clean_out, _ = check_streams(capsys, build_repo({**SHOP, APP: INCIDENT + "\n\nuse(call_offer_of)\n"}))
    assert (clean_code, extent_counts(area_fact(clean_out, Area.CODE))[0]) == (0, sum(rule.area is Area.CODE and rule is not Rule.LOGGING for rule in Rule))


CONTRACT = "src/shop/contract.py"
CONTRACT_SOURCE = """import json
import os

__all__ = ["json"]


def only_tests_use():
    return 1


def _private():
    return 1


def takes(unused_parameter):
    unused_local = 1
    return 2


class Port:
    def send(self):
        return 1

    def _hidden(self):
        return 1
"""
OTHER = "src/shop/other.py"


def with_library(source: str = CONTRACT_SOURCE, path: str = CONTRACT, **others: str) -> dict[str, str]:
    return {**SHOP, path: source, **others}


def test_in_a_declared_library_only_its_public_names_and_listed_imports_are_reached():
    """DEAD-22, DEAD-23: a public function, class and method that only tests use and an import `__all__` lists are clean; an
    unlisted import, a private name, a parameter and a local stay red, and so does an undeclared sibling module."""
    files = with_library(**{OTHER: "def only_tests_use():\n    return 1\n", "tests/test_contract.py": "from shop.contract import takes, Port\n"})
    table = DeadTable((), (library("shop.contract"),))
    assert places(files, table) == [
        (CONTRACT, 2, "import os"), (CONTRACT, 11, "function _private"), (CONTRACT, 15, "variable unused_parameter"),
        (CONTRACT, 16, "variable unused_local"), (CONTRACT, 24, "method _hidden"), (OTHER, 1, "function only_tests_use"),
    ]


def test_a_declared_library_covers_its_submodules():
    """DEAD-22: `module` covers the submodules of the module it names."""
    files = {**SHOP, "src/shop/contract/__init__.py": "", "src/shop/contract/orders.py": "def build():\n    return 1\n"}
    assert places(files, NO_ENTRIES) == [("src/shop/contract/orders.py", 1, "function build")]
    assert places(files, DeadTable((), (library("shop.contract"),))) == []


def test_in_a_declared_library_a_name_of_one_underscore_is_public():
    """DEAD-23: a name is public unless PRIVATE-2 calls it private, and `_` alone is no private name."""
    files = with_library("def _():\n    return 1\n\n\nclass Port:\n    def _(self):\n        return 1\n\n\nuse(Port)\n")
    assert places(files, DeadTable((), (library("shop.contract"),))) == []


@pytest.mark.parametrize("declared", [True, False], ids=["a library that clears names", "a library that clears nothing"])
def test_a_declared_library_stands_as_one_allowed_note_at_its_module_whether_or_not_it_clears_a_finding(declared):
    """DEAD-29: the note reads `library · <reason>` at the module's path."""
    files = with_library("def build():\n    return 1\n" if declared else "VALUE = 1\n\n\nuse(VALUE)\n")
    result = judge(files, DeadTable((), (library("shop.contract"),)))
    assert [(note.location, note.event, note.fact) for note in result.notes] == [(CONTRACT, NoteEvent.ALLOWED, "library · the storefront imports it")]
    assert result.findings == []


ORDERS = "src/shop/orders.py"
ORDERS_SOURCE = """class Order:
    size = 1
    label = 2

    def __init__(self):
        self.sku = 3

    def render(self):
        return 1


class Special(Order):
    extra = 4


use(Order, Special)
"""
FIELDS = [(ORDERS, 2, "variable size"), (ORDERS, 3, "variable label"), (ORDERS, 6, "attribute sku"), (ORDERS, 13, "variable extra")]
RENDER = (ORDERS, 8, "method render")
EVERY_FINDING = sorted([*FIELDS, RENDER], key=itemgetter(1))


def with_orders(**changes: str) -> dict[str, str]:
    return {**SHOP, ORDERS: ORDERS_SOURCE, **changes}


def test_an_allowance_naming_a_class_covers_its_fields_and_its_subclass_fields_and_no_method():
    """DEAD-25: `Order` covers the variables and attributes of `Order` and of `Special`, never `render`."""
    assert places(with_orders(), DeadTable((allowance(ORDERS, "Order", count=4),), ())) == [RENDER]


def test_an_allowance_naming_a_class_covers_a_subclass_in_another_file():
    """DEAD-25: a subclass in another file of the repository is covered by the entry of its base."""
    files = with_orders(**{OTHER: "from shop.orders import Order\n\n\nclass Gift(Order):\n    wrap = 5\n\n\nuse(Gift)\n"})
    assert places(files, DeadTable((allowance(ORDERS, "Order", count=5),), ())) == [RENDER]


@pytest.mark.parametrize(
    ("name", "covered"),
    [("Order.render", [RENDER]), ("Order.size", [FIELDS[0]]), ("Special.extra", [FIELDS[3]])],
    ids=["a method", "a class variable", "a subclass variable"],
)
def test_an_allowance_naming_another_definition_covers_exactly_that_definition(name, covered):
    """DEAD-25: `Class.member` clears that member alone."""
    remaining = [place for place in EVERY_FINDING if place not in covered]
    assert places(with_orders(), DeadTable((allowance(ORDERS, name),), ())) == remaining


def test_an_allowance_naming_a_class_does_not_clear_the_class_itself_when_it_is_unused():
    """DEAD-25: `Order` covers the variables and attributes of the class, so the unused class stays a finding."""
    files = {**SHOP, ORDERS: "class Order:\n    size = 1\n    label = 2\n"}
    assert places(files, DeadTable((allowance(ORDERS, "Order", count=2),), ())) == [(ORDERS, 1, "class Order")]


def test_an_allowance_naming_a_member_of_a_nested_class_covers_nothing():
    """DEAD-24, DEAD-28: only a top-level class and its members are named, so an entry for a nested class's member matches no finding."""
    files = {**SHOP, ORDERS: "class Order:\n    class Meta:\n        ordering = 1\n\n\nuse(Order)\n"}
    assert places(files, DeadTable((allowance(ORDERS, "Meta.ordering"),), ())) == [
        ("quality/config.toml", None, f"Meta.ordering in {ORDERS} matches no finding"), (ORDERS, 2, "class Meta"), (ORDERS, 3, "variable ordering"),
    ]


def test_an_allowance_naming_a_top_level_function_covers_exactly_it():
    """DEAD-25: a top-level name is cleared alone."""
    files = with_orders(**{ORDERS: ORDERS_SOURCE + "\n\ndef orphan():\n    return 1\n"})
    assert places(files, DeadTable((allowance(ORDERS, "orphan"),), ())) == EVERY_FINDING


def test_findings_an_allowance_covers_number_its_count_are_cleared_and_stand_as_allowed_notes():
    """DEAD-26: each cleared finding is an `allowed` note `<name> · <reached_by>` on its line."""
    result = judge(with_orders(), DeadTable((allowance(ORDERS, "Order", count=4),), ()))
    assert [(note.location, note.event, note.fact) for note in result.notes] == [
        (f"{ORDERS}:{line}", NoteEvent.ALLOWED, "Order · the export job") for _, line, _ in FIELDS
    ]


def test_more_findings_than_the_count_clear_none_and_each_fix_names_the_count():
    """DEAD-26: with three allowed and four found, all four stay red, each fix naming `count`."""
    result = judge(with_orders(), DeadTable((allowance(ORDERS, "Order", count=3),), ()))
    assert [(finding.path, finding.line, finding.fact) for finding in result.findings] == EVERY_FINDING
    fixes = {finding.fix for finding in result.findings if finding.fact != RENDER[2]}
    assert fixes == {"remove the cause so that at most 3 remain, the count of its [[dead.allow]] entry in quality/config.toml"}
    assert result.notes == ()


def test_fewer_findings_than_the_count_are_cleared_and_the_entry_can_fall():
    """DEAD-27: the entry is a `can fall` finding at quality/config.toml whose fix lowers `count` to the number found."""
    result = judge(with_orders(), DeadTable((allowance(ORDERS, "Order", count=6),), ()))
    assert [(finding.path, finding.line, finding.event, finding.fact, finding.fix) for finding in result.findings] == [
        ("quality/config.toml", None, FindingEvent.CAN_FALL, "Order in src/shop/orders.py allows 6 and has 4",
         "lower count to 4 on its [[dead.allow]] entry in quality/config.toml"),
        (ORDERS, 8, FindingEvent.DEAD, "method render", dead_code.ALLOWABLE_FIX),
    ]
    assert len(result.notes) == 4


def test_an_allowance_that_covers_no_finding_is_unused_so_it_ends_when_its_names_are_used():
    """DEAD-28: the entry is an `unused` finding at quality/config.toml with the fix to delete it."""
    files = {**SHOP, ORDERS: "class Order:\n    size = 1\n\n\nuse(Order, Order.size)\n"}
    (finding,) = judge(files, DeadTable((allowance(ORDERS, "Order"),), ())).findings
    assert (finding.path, finding.line, finding.event, finding.fact, finding.fix) == (
        "quality/config.toml", None, FindingEvent.UNUSED, "Order in src/shop/orders.py matches no finding",
        "delete its [[dead.allow]] entry from quality/config.toml",
    )


def test_a_library_clears_before_an_allowance_so_the_entry_of_the_cleared_names_is_unused():
    """DEAD-28: an allowance whose names a library clears covers nothing."""
    files = {**SHOP, "src/shop/orders.py": ORDERS_SOURCE}
    table = DeadTable((allowance(ORDERS, "Order", count=4),), (library("shop.orders"),))
    assert [(f.event, f.fact) for f in judge(files, table).findings] == [(FindingEvent.UNUSED, "Order in src/shop/orders.py matches no finding")]


@pytest.mark.parametrize(
    ("table", "reason"),
    [
        (DeadTable((), (library("shop.missing", position=2),)), r"\[\[dead.library\]\] entry 2 names module = \"shop.missing\""),
        (DeadTable((allowance("tests/test_app.py", "x", position=3),), ()), r"\[\[dead.allow\]\] entry 3 names path = \"tests/test_app.py\""),
        (DeadTable((allowance("src/shop/gone.py", "x"),), ()), r"\[\[dead.allow\]\] entry 1 names path = \"src/shop/gone.py\""),
    ],
    ids=["a module the repository lacks", "a test file", "a file the repository lacks"],
)
def test_an_entry_naming_what_the_repository_lacks_cannot_be_judged_and_names_its_position(table, reason):
    """DEAD-30: a module or a production file the repository lacks is refused, naming the entry by position."""
    with pytest.raises(CannotJudge, match=reason):
        judge({**SHOP, APP: "x = 1\n", "tests/test_app.py": "y = 1\n"}, table)


@pytest.mark.integration
def test_a_refused_dead_table_refuses_only_dead_code(build_repo):
    """DEAD-31: `quality check` reads `[dead]` as its own table, so a malformed entry refuses dead-code while python-security,
    which reads the config's marker table, and private-name still judge."""
    repo = build_repo({**SHOP, APP: INCIDENT, "quality/config.toml": "[[dead.allow]]\npath = 'x'\n"})
    assert rule_verdict(repo, Rule.DEAD_CODE).refusal is not None
    assert [rule_verdict(repo, rule).refusal for rule in (Rule.PYTHON_SECURITY, Rule.PRIVATE_NAME)] == [None, None]


TABLE_CONFIG = """[gate]
mandatory_jobs = ["checks"]

[[dead.library]]
module = "shop.contract"
reason = "the storefront imports it"
item = "#1"
date = 2026-12-07

[[dead.allow]]
path = "src/shop/orders.py"
name = "Order"
count = 4
reached_by = "the export job"
item = "#1"
date = 2026-12-07
"""


@pytest.mark.integration
def test_the_door_prints_what_the_dead_table_clears_as_allowed_rows_and_exits_zero(build_repo, capsys):
    """DEAD-26, DEAD-29: through `quality check`, a declared library and an allowance with as many findings as its count clear
    the run and stand as `allowed` rows."""
    files = {**SHOP, CONTRACT: "def build():\n    return 1\n", ORDERS: ORDERS_SOURCE.replace("    def render(self):\n        return 1\n", ""), "quality/config.toml": TABLE_CONFIG}
    code, out, err = check_streams(capsys, build_repo(files))
    assert [(location, row.event, row.fact) for location, row in area_finding_rows(out, Area.CODE)] == []
    assert (code, err) == (0, "")
    assert area_fact(out, Area.CODE).endswith("5 allowed")
