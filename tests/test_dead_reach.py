"""The reaches of the dead-code rule: the names Python's own rules, a framework or a declared entry point reach, so no
production line has to call them."""

import ast
from textwrap import dedent

import pytest

from quality.dead_reach import DeadKind, Reach
from tests.support.dead_code import APP, SHOP, in_app, places

pytestmark = pytest.mark.integration


def reach(spec: str, behaviour: str, text: str, used: tuple[str, ...], expected: list[tuple[int, str]]) -> pytest.ParameterSet:
    """One case of the table: `text` is `src/shop/app.py`, after which one call uses each name of `used`; `expected` is
    what stays red, as `(line, fact)`."""
    return pytest.param(dedent(text).lstrip("\n"), used, [(APP, line, fact) for line, fact in expected], id=f"{spec}: {behaviour}")


@pytest.mark.parametrize(
    ("text", "used", "expected"),
    [
        reach("DEAD-6", "a member parameter is reached and a local of its method is not", """
            from pydantic import BaseModel

            class Item(BaseModel):
                name: str

                def total(self, count):
                    extra = 1
                    return 2
        """, ("Item",), [(7, "variable extra")]),
        reach("DEAD-6", "a comprehension variable in a member body is no member", """
            from pydantic import BaseModel

            class Item(BaseModel):
                sizes = [1 for index in range(3)]
        """, ("Item",), [(4, "variable index")]),
        reach("DEAD-6", "an attribute a method assigns on self is a member", """
            from pydantic import BaseModel

            class Item(BaseModel):
                def prepare(self):
                    self.cache = {}
        """, ("Item",), []),
        reach("DEAD-6", "an attribute assigned on self in a class without an outside base is no reach", """
            class Plain:
                def prepare(self):
                    self.cache = {}
        """, ("Plain",), [(2, "method prepare"), (3, "attribute cache")]),
        reach("DEAD-7", "an enum body member is reached and an enum method is not", """
            from enum import Enum

            class Color(Enum):
                RED = 1

                def shade(self):
                    return 1
        """, ("Color",), [(6, "method shade")]),
        reach("DEAD-8", "a member under a framework base is reached with its method parameters", """
            from pydantic import BaseModel

            class Item(BaseModel):
                name: str

                def render(self, mode):
                    return 1
        """, ("Item",), []),
        reach("DEAD-8", "a member under an ABC base is not", """
            from abc import ABC

            class Base(ABC):
                kind = 1

                def render(self, mode):
                    return 1
        """, ("Base",), [(4, "variable kind"), (6, "variable mode"), (6, "method render")]),
        reach("DEAD-8", "a member under a built-in exception base is not", """
            class Failure(Exception):
                code = 1
        """, ("Failure",), [(2, "variable code")]),
        reach("DEAD-8", "a method of an enum.Enum subclass is not", """
            import enum

            class Mode(enum.Enum):
                def label(self, form):
                    return 1
        """, ("Mode",), [(4, "variable form"), (4, "method label")]),
        reach("DEAD-8", "an outside base is followed through the repository's own classes", """
            from pydantic import BaseModel

            class Base(BaseModel):
                pass

            class Item(Base):
                name: str
        """, ("Item",), []),
        reach("DEAD-8", "a repository base without an outside base clears nothing", """
            class Base:
                pass

            class Item(Base):
                name: str
        """, ("Item",), [(5, "variable name")]),
        reach("DEAD-11", "a TypedDict key is reached", """
            from typing import TypedDict

            class Row(TypedDict):
                name: str
        """, ("Row",), []),
        reach("DEAD-11", "the field of a plain class is not", """
            class Row:
                name: str
        """, ("Row",), [(2, "variable name")]),
        reach("DEAD-12", "a function under a registering attribute decorator is reached", """
            app = build()

            @app.route("/")
            def index():
                return 1
        """, ("app",), []),
        reach("DEAD-12", "a function under a standard library wrapper is not", """
            import contextlib

            @contextlib.contextmanager
            def scope():
                yield
        """, (), [(3, "function scope")]),
        reach("DEAD-12", "a function under a called standard library wrapper is not", """
            import functools

            @functools.lru_cache(maxsize=None)
            def lookup():
                return 1
        """, (), [(3, "function lookup")]),
        reach("DEAD-12", "a function under a plain name decorator is not", """
            @register
            def index():
                return 1
        """, (), [(1, "function index")]),
        reach("DEAD-15", "an attribute assigned on another object is reached, in a tuple target too", """
            def configure(lib, first, second):
                lib.fn.argtypes = [1]
                first.x, second.y = 1, 2
        """, ("configure",), []),
        reach("DEAD-15", "an attribute assigned on a member of self is reached", """
            class Plain:
                def wire(self):
                    self.child.flag = 1
        """, ("Plain.wire",), []),
        reach("DEAD-16", "a dunder method and its parameters are reached", """
            class Gate:
                def __call__(self, request):
                    return 1
        """, ("Gate",), []),
        reach("DEAD-16", "the same method under another name is not", """
            class Gate:
                def call(self, request):
                    return 1
        """, ("Gate",), [(2, "method call"), (2, "variable request")]),
        reach("DEAD-16", "a single or a leading double underscore alone is no dunder", """
            def _helper():
                return 1

            def __mangled():
                return 1
        """, (), [(1, "function _helper"), (4, "function __mangled")]),
        reach("DEAD-16", "a dunder function is reached", """
            def __getattr__(name):
                return name
        """, (), []),
        reach("DEAD-16", "a name of only a double underscore is a dunder, as PRIVATE-2 reads it", """
            def __():
                return 1
        """, (), []),
        reach("DEAD-17", "the parameters of a stub are reached and those of a body are not", """
            def handler(request): ...

            def documented(request):
                \"\"\"Handles it.\"\"\"

            def skipped(request):
                pass

            def real(request):
                return 1
        """, ("handler", "documented", "skipped", "real"), [(9, "variable request")]),
    ],
)
def test_each_reach_clears_its_case_and_leaves_its_counter_case_red(text, used, expected):
    """DEAD-6, DEAD-7, DEAD-8, DEAD-11, DEAD-12, DEAD-15, DEAD-16, DEAD-17: an enum body member, a member under an outside
    base, a TypedDict key, a registering decorator, an attribute assigned on another object, a dunder and the parameters
    of a stub are reached; the counter-case of each stays a finding."""
    assert places(in_app(text, used=used)) == expected


ALEMBIC = dedent("""
    revision = "0001"
    down_revision = None
    branch_labels = None
    depends_on = None


    def upgrade():
        return 1


    def downgrade():
        return 2
""").lstrip("\n")
MIGRATION = "migrations/versions/0001_init.py"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (ALEMBIC, []),
        (
            ALEMBIC.replace('revision = "0001"\ndown_revision = None\n', ""),
            [(1, "variable branch_labels"), (2, "variable depends_on"), (5, "function upgrade"), (9, "function downgrade")],
        ),
        (
            ALEMBIC.replace("down_revision = None\n", ""),
            [(1, "variable revision"), (2, "variable branch_labels"), (3, "variable depends_on"), (6, "function upgrade"), (10, "function downgrade")],
        ),
    ],
    ids=["a module with both revisions", "the same names without them", "a module with only a revision"],
)
def test_alembic_reads_six_names_of_a_module_that_assigns_both_revisions(text, expected):
    """DEAD-13: in a module that assigns `revision` and `down_revision` at its top level, the six names alembic reads are
    reached."""
    assert places({**SHOP, MIGRATION: text}) == [(MIGRATION, line, fact) for line, fact in expected]


SCRIPTS = '[project.scripts]\nshop = "shop.cli:main"\n'
CLI = "def main():\n    return 1\n"


@pytest.mark.parametrize(
    ("extra", "expected"),
    [
        ({"src/shop/cli.py": CLI}, []),
        ({"src/shop/cli.py": CLI, "src/other/__init__.py": "", "src/other/cli.py": CLI}, [("src/other/cli.py", 1, "function main")]),
        ({"src/shop/cli.py": "def main(): return 1\n\n\ndef other():\n    return 1\n"}, [("src/shop/cli.py", 4, "function other")]),
    ],
    ids=["the target's function", "a same-stem function of another module", "another function of the target's module"],
)
def test_a_function_a_project_script_names_by_module_and_attribute_is_reached(extra, expected):
    """DEAD-14: a top-level function that a `[project.scripts]` target names by module and attribute is reached."""
    assert places({**SHOP, "pyproject.toml": SCRIPTS, **extra}) == expected


CLASSES = {
    "src/shop/server.py": "class Server:\n    pass\n",
    "src/shop/base.py": "class Base:\n    pass\n",
}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("from enum import Enum as E\n\n\nclass Color(E):\n    RED = 1\n\n    def shade(self):\n        return 1\n", [(7, "method shade")]),
        ("from uvicorn import Server\n\n\nclass Custom(Server):\n    flag = 1\n", []),
        ("from shop.base import Base\n\n\nclass Item(Base):\n    name: str\n", [(5, "variable name")]),
        ("from .base import Base\n\n\nclass Item(Base):\n    name: str\n", [(5, "variable name")]),
        ("import shop.server\n\n\nclass Item(shop.server.Server):\n    name: str\n", [(5, "variable name")]),
        ("from shop.base import Base\n\n\nclass Item(Base[int]):\n    name: str\n", [(5, "variable name")]),
        ("from shop.base import Base\n\n\nclass Item(Base(1)):\n    name: str\n", [(5, "variable name")]),
        ("from uvicorn import Server\n\n\nclass Custom(Server.make().Base):\n    flag = 1\n", []),
        ("class Custom(Item):\n    flag = 1\n\n\nclass Item(Custom):\n    name: str\n", [(2, "variable flag"), (6, "variable name")]),
    ],
    ids=[
        "an alias of an enum class is read as the enum class", "a base imported from outside is outside beside a repository class of its name",
        "a base only the repository defines clears nothing", "a relative import is the repository's own", "a dotted base is read through its import",
        "a subscripted base is read as its name", "a called base is read as its name", "a base that is no chain of names is outside",
        "classes that name each other as bases are each read once",
    ],
)
def test_a_base_is_read_through_its_modules_imports(text, expected):
    """DEAD-9: a name imported from outside the repository is outside, even if the repository defines that name; an alias
    reads as its imported name, a local name as the repository's own."""
    files = {**SHOP, **CLASSES, APP: text + "\n\nuse(Color, Custom, Item)\n"}
    assert [(line, fact) for path, line, fact in places(files) if path == APP] == expected


def test_a_base_a_module_re_exports_is_read_to_the_class_it_comes_from():
    """DEAD-9: a base imported from a module that imports it from another is the repository's class there, so its
    reflecting method reaches the fields of the subclass."""
    files = {
        **SHOP, "src/shop/rows.py": "from dataclasses import asdict\n\n\nclass Row:\n    def as_record(self):\n        return asdict(self)\n",
        "src/shop/relay.py": "from shop.rows import Row\n",
        APP: "from shop.relay import Row\n\n\nclass Child(Row):\n    extra: int\n\n\nuse(Row.as_record, Child)\n",
    }
    assert places(files) == []


ROW = dedent("""
    from dataclasses import asdict, dataclass

    @dataclass
    class Row:
        name: str
        size: int

        def as_record(self):
            return asdict(self)
""").lstrip("\n")
ITEM = "@dataclass\nclass Item:\n    sku: str\n"
USED = ("Row.as_record", "Item")


@pytest.mark.parametrize(
    ("text", "used", "expected"),
    [
        (ROW, ("Row.as_record",), []),
        (ROW + "\n\nclass Child(Row):\n    extra: int\n", ("Row.as_record", "Child"), []),
        (ROW.replace("size: int", "items: list[Item]") + "\n\n" + ITEM, USED, []),
        (ROW.replace("size: int", "item: Item | None") + "\n\n" + ITEM, USED, []),
        (
            ROW.replace("size: int", "item: Item") + "\n\n" + ITEM.replace("sku: str", "inner: Inner") + "\n\n" + ITEM.replace("Item", "Inner"),
            (*USED, "Inner"), [],
        ),
        (ROW.replace("size: int", "item: Item") + "\n\n" + ITEM.replace("sku: str", "back: Row"), USED, []),
        (ROW.replace("    def as_record", "    def build():\n        return 1\n\n    def as_record"), ("Row.as_record", "Row.build"), []),
        (ROW.replace("asdict(self)", "asdict(other)").replace("as_record(self)", "as_record(self, other)"), ("Row.as_record",), [(5, "variable name"), (6, "variable size")]),
        (ROW.replace("asdict, ", "").replace("return asdict(self)", "return 1"), ("Row.as_record",), [(5, "variable name"), (6, "variable size")]),
    ],
    ids=[
        "a dataclass whose own method passes self to asdict", "its subclass through the inherited method",
        "a class a field annotation names inside a list", "a class a field annotation names in a union",
        "a class nested one level further",
        "classes whose annotations name each other", "a method with no parameter beside the reflecting one", "a method that passes another object stays red", "a class with no such method stays red",
    ],
)
def test_the_fields_of_a_class_that_reflects_itself_are_reached(text, used, expected):
    """DEAD-10: a variable or attribute of a class is reached when the class or a repository base has a method passing
    `self` to `dataclasses.fields`, `asdict` or `astuple`; so are those of each repository class its field annotations
    name, transitively."""
    assert places(in_app(text, used=used)) == [(APP, line, fact) for line, fact in expected]


PROTOCOL = """
    from typing import Protocol

    class Port(Protocol):
        name: str

        def send(self, payload):
            return None
"""


@pytest.mark.parametrize(
    ("used", "expected"),
    [
        (("Port",), []),
        ((), [(3, "class Port"), (4, "variable name"), (6, "variable payload"), (6, "method send")]),
    ],
    ids=["a protocol another definition names", "a protocol nothing names"],
)
def test_a_member_of_a_protocol_is_reached_when_its_class_is(used, expected):
    """DEAD-32: a member of a class that names `Protocol` among its bases, and every parameter of its methods, is reached
    when that class is reached."""
    assert places(in_app(dedent(PROTOCOL).lstrip("\n"), used=used)) == [(APP, line, fact) for line, fact in expected]


def test_an_item_whose_definition_the_table_cannot_find_is_not_reached():
    """DEAD-5: an item vulture reports at a line no definition of its name stands on stays a finding."""
    tree = ast.parse("def orphan():\n    return 1\n")
    table = Reach({APP: tree}, {APP: "shop.app"}, (), (), frozenset())
    assert (table.reached(APP, DeadKind.FUNCTION, "orphan", 1), table.reached(APP, DeadKind.FUNCTION, "orphan", 9)) == (False, False)
