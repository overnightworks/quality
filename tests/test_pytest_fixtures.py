"""The fixtures a test module uses, read from syntax and resolved as pytest resolves them for the module's tests."""

import ast
import textwrap

import pytest

from quality.pytest_fixtures import Source, plugin_names, used_fixtures

MODULE = "tests/test_a.py"
CONFTEST = "tests/conftest.py"
PLUGIN = "tests/support/plugin.py"

STORE = """\
import pytest
from shop.adapters import db


@pytest.fixture
def store():
    return db
"""


def source(path: str, text: str) -> Source:
    return Source(path, ast.parse(textwrap.dedent(text)))


def usage(module: str, conftests: dict[str, str] | None = None, plugins: dict[str, str] | None = None) -> list[tuple[int | None, list[str]]]:
    """Each fixture the module uses with the line it is named at, and the fixtures that carry it as `name in path`."""
    found = used_fixtures(
        source(MODULE, module), [source(path, text) for path, text in (conftests or {}).items()],
        [source(path, text) for path, text in (plugins or {}).items()],
    )
    return [(entry.line, [f"{fixture.name} in {fixture.path}" for fixture in entry.fixtures]) for entry in found]


CLASS_OVERRIDE = "import pytest\n\n\nclass TestA:\n    @pytest.fixture\n    def store(self):\n        return None\n\n    def test_a(self, store): ...\n"
CLASS_TEST = CLASS_OVERRIDE.replace("def test_a(self, store)", "def test_a(self)")
MARKED = CLASS_TEST.replace("\n\n\nclass", "\n\npytestmark = pytest.mark.usefixtures('store')\n\n\nclass")


NAMED = [
    pytest.param("class TestA:\n    def test_a(self, store): ...\n", [(2, ["store in tests/conftest.py"])], id="a method parameter"),
    pytest.param("def test_a(store): ...\n", [(1, ["store in tests/conftest.py"])], id="a test function parameter"),
    pytest.param("def helper(store): ...\n\n\ndef test_a(): ...\n", [], id="a helper function parameter is no request"),
    pytest.param("class Helper:\n    def build(self, store): ...\n", [], id="a method of a class that is no test class is no request"),
    pytest.param("class Helper:\n    def test_x(self, store): ...\n", [], id="a test method of a class that is no test class is no request"),
    pytest.param("class TestA:\n    def __init__(self): ...\n\n    def test_a(self, store): ...\n", [], id="a test method of a class with a constructor is no request"),
    pytest.param(
        "class Base:\n    def __init__(self): ...\n\n\nclass TestB(Base):\n    def test_a(self, store): ...\n",
        [],
        id="a test method of a class that inherits a constructor from a base class of the module is no request",
    ),
    pytest.param(
        "class Helper:\n    class TestInner:\n        def test_a(self, store): ...\n",
        [],
        id="a test method of a test class nested in a class that is no test class is no request",
    ),
    pytest.param(
        "class TestOuter:\n    class TestInner:\n        def test_a(self, store): ...\n",
        [(3, ["store in tests/conftest.py"])],
        id="a test method of a test class nested in a test class is a request",
    ),
    pytest.param("def helper():\n    def test_inner(store): ...\n", [], id="a test function nested in a function is no request"),
    pytest.param("def test_a():\n    class TestX:\n        def test_b(self, store): ...\n", [], id="a test class nested in a function is no request"),
    pytest.param("if True:\n    def test_a(store): ...\n", [(2, ["store in tests/conftest.py"])], id="a test function under a module-level if is a request"),
    pytest.param("def test_a(store=None): ...\n", [], id="a parameter with a default is no request"),
    pytest.param("def test_a(*, store=None): ...\n", [], id="a keyword-only parameter with a default is no request"),
    pytest.param("def test_a(*, store): ...\n", [(1, ["store in tests/conftest.py"])], id="a keyword-only parameter without a default is a request"),
    pytest.param("def test_a(store, /, other=1): ...\n", [], id="a positional-only parameter is no request"),
    pytest.param("import pytest\n\n\n@pytest.mark.usefixtures('store')\ndef test_a(): ...\n", [(4, ["store in tests/conftest.py"])], id="usefixtures"),
    pytest.param("import pytest\n\npytestmark = pytest.mark.usefixtures('store')\n", [(3, ["store in tests/conftest.py"])], id="usefixtures on the module"),
    pytest.param("import pytest\n\n\n@pytest.mark.parametrize('store', [1])\ndef test_a(store): ...\n", [], id="a direct parametrize argname replaces the fixture and uses none"),
    pytest.param(
        "import pytest\n\n\n@pytest.mark.parametrize('store', [1])\nclass TestA:\n    def test_a(self, store): ...\n", [],
        id="a direct parametrize argname on a class uses none for its tests",
    ),
    pytest.param(
        "import pytest\n\npytestmark = pytest.mark.parametrize('store', [1])\n\n\ndef test_a(store): ...\n", [],
        id="a direct parametrize argname on the module uses none for its tests",
    ),
    pytest.param(
        "import pytest\n\n\n@pytest.mark.parametrize('store', [1])\ndef test_a(store): ...\n\n\ndef test_b(store): ...\n", [(8, ["store in tests/conftest.py"])],
        id="a direct parametrize argname replaces the fixture for its test only",
    ),
    pytest.param(
        "import pytest\n\n\n@pytest.mark.parametrize('store', [1], indirect=True)\ndef test_a(store): ...\n", [(4, ["store in tests/conftest.py"])],
        id="an indirect parametrize argname uses the fixture",
    ),
    pytest.param(
        "import pytest\n\n\n@pytest.mark.parametrize('a, store', [(1, 2)], indirect=['store'])\ndef test_a(a, store): ...\n", [(4, ["store in tests/conftest.py"])],
        id="a parametrize argname in the indirect list uses the fixture of a comma-separated string",
    ),
    pytest.param(
        "import pytest\n\n\n@pytest.mark.parametrize(['a', 'store'], [(1, 2)], indirect=('a',))\ndef test_a(a, store): ...\n", [],
        id="a parametrize argname outside the indirect list is direct",
    ),
    pytest.param(
        "import pytest\n\n\n@pytest.mark.parametrize(['a', 'store'], [(1, 2)], indirect=True)\ndef test_a(a): ...\n", [(4, ["store in tests/conftest.py"])],
        id="indirect parametrize argnames of a list use the fixtures",
    ),
    pytest.param(
        "import pytest\n\n@pytest.fixture\ndef unused(store): ...\n\n\ndef test_a(): ...\n", [],
        id="a fixture of the module that no test uses adds none of its parameters",
    ),
    pytest.param(
        "import pytest\n\n\nclass TestA:\n    @pytest.fixture\n    def unused(self, store): ...\n\n    def test_a(self): ...\n", [],
        id="a fixture of a class that no test uses adds none of its parameters",
    ),
    pytest.param(
        "import pytest\n\n@pytest.fixture\ndef used(store): ...\n\n\ndef test_a(used): ...\n", [(7, ["store in tests/conftest.py"])],
        id="a fixture of the module that a test uses adds its parameters",
    ),
    pytest.param(
        "import pytest\n\n@pytest.fixture\ndef unused(request):\n    request.getfixturevalue('store')\n\n\ndef test_a(): ...\n", [],
        id="a getfixturevalue inside a fixture that no test uses names nothing",
    ),
    pytest.param("import pytest\n\nNAMES = 'store'\n\n\n@pytest.mark.parametrize(NAMES, [1])\ndef test_a(): ...\n", [], id="argnames that are no string constant name nothing"),
    pytest.param("def test_a(request):\n    request.getfixturevalue('store')\n", [(2, ["store in tests/conftest.py"])], id="a getfixturevalue string"),
    pytest.param("def test_a(request, name):\n    request.getfixturevalue(name)\n", [], id="a non-literal getfixturevalue with no string constant names nothing"),
    pytest.param("def test_a():\n    store = 1\n    return store\n", [], id="a local name is no request"),
    pytest.param("def test_a(unknown): ...\n", [], id="a name no fixture defines"),
    pytest.param(
        "import pytest\n\nNAMES = ['store']\n\n\nclass TestA:\n    @pytest.fixture\n    def other(self): ...\n\n    def test_a(self, request, i):\n        request.getfixturevalue(NAMES[i])\n",
        [(3, ["store in tests/conftest.py"])], id="a non-literal getfixturevalue in a fixture-defining class counts the string constants of the module",
    ),
    pytest.param(
        "import pytest\n\n\nclass TestA:\n    NAMES = ['store']\n\n    @pytest.fixture\n    def other(self): ...\n\n\ndef test_a(request, i):\n    request.getfixturevalue(i)\n",
        [(5, ["store in tests/conftest.py"])], id="a non-literal getfixturevalue in the module counts the string constants inside a fixture-defining class",
    ),
    pytest.param(
        "import pytest\n\n\n@pytest.fixture\ndef chooser(request):\n    return request.getfixturevalue(request.param)\n\n\n"
        "@pytest.mark.parametrize('chooser', ['store'], indirect=True)\ndef test_a(chooser): ...\n",
        [(9, ["store in tests/conftest.py"])], id="a non-literal getfixturevalue in a used fixture of the module counts the string constants of the module",
    ),
    pytest.param(
        "import pytest\n\n\n@pytest.fixture\ndef chooser(request, name):\n    return request.getfixturevalue(name)\n\n\n"
        "def test_a(chooser):\n    assert 'store'\n",
        [(9, ["store in tests/conftest.py"])], id="a non-literal getfixturevalue in a used fixture of the module counts a string constant outside any fixture",
    ),
    pytest.param(
        "import pytest\n\n\n@pytest.fixture\ndef chooser(request):\n    return request.getfixturevalue(request.param)\n\n\n"
        "def test_a(): ...\n\n\nNAMES = ['store']\n",
        [], id="a non-literal getfixturevalue in a fixture no test uses counts nothing",
    ),
    pytest.param(MARKED, [], id="a module-level usefixtures resolves for the tests of a class that overrides the fixture"),
    pytest.param(MARKED + "\n\ndef test_c(): ...\n", [(3, ["store in tests/conftest.py"])], id="a module-level usefixtures resolves for a test outside the class"),
    pytest.param(CLASS_OVERRIDE + "\n\nclass TestB:\n    def test_b(self, store): ...\n", [(13, ["store in tests/conftest.py"])], id="the override holds for its class only"),
    pytest.param(CLASS_OVERRIDE + "\n\ndef test_c(store): ...\n", [(12, ["store in tests/conftest.py"])], id="the override holds for no function outside its class"),
    pytest.param(
        "import pytest\n\n\nclass TestA:\n    class TestInner:\n        def test_a(self, store): ...\n\n    @pytest.fixture\n    def store(self): ...\n",
        [], id="the fixture of an enclosing class serves a nested class",
    ),
    pytest.param(
        "import pytest\n\n\nclass Base:\n    @pytest.fixture\n    def other(self): ...\n\n\nclass TestB(Base):\n    def test_b(self, store): ...\n",
        [(10, ["store in tests/conftest.py"])], id="a base class that does not define the fixture hides nothing",
    ),
    pytest.param(
        "import pytest\n\n\nclass Base:\n    @pytest.fixture\n    def store(self): ...\n\n\nclass Middle(Base):\n    pass\n\n\nclass TestB(Middle):\n    def test_b(self, store): ...\n",
        [], id="a class gets the fixtures of a base class through another",
    ),
    pytest.param(
        "import pytest\n\n\nclass Base:\n    @pytest.fixture\n    def store(self): ...\n\n\n"
        "class TestB(Base):\n    @pytest.fixture\n    def store(self, store): ...\n\n    def test_b(self, store): ...\n",
        [(13, ["store in tests/conftest.py"])], id="a class fixture that asks for its own name skips the base class fixture it overrides",
    ),
    pytest.param(
        "import pytest\n\n\nclass TestA:\n    @pytest.fixture\n    def other(self, store): ...\n\n    def test_a(self, other): ...\n",
        [(8, ["store in tests/conftest.py"])], id="a fixture of the class asks for a conftest fixture",
    ),
]


HIERARCHIES = [
    pytest.param(
        "import pytest\n\n\nclass Base:\n    @pytest.fixture\n    def thing(self, store): ...\n\n\nclass A(Base):\n    pass\n\n\n"
        "class B(Base):\n    @pytest.fixture\n    def thing(self, store, cache): ...\n\n\nclass TestC(A, B):\n    def test_c(self, thing): ...\n",
        [(19, ["store in tests/conftest.py", "cache in tests/conftest.py"])],
        id="a class resolves a diamond of base classes in method resolution order",
    ),
    pytest.param(
        "import pytest\n\n\nclass O: ...\n\n\nclass A(O):\n    @pytest.fixture\n    def thing(self, store, cache): ...\n\n\nclass B(O): ...\n\n\n"
        "class C(O):\n    @pytest.fixture\n    def thing(self, store): ...\n\n\nclass D(O): ...\n\n\nclass E(O): ...\n\n\n"
        "class K1(A, B, C): ...\n\n\nclass K2(D, B, E): ...\n\n\nclass K3(D, A): ...\n\n\n"
        "class TestZ(K1, K2, K3):\n    def test_z(self, thing): ...\n",
        [(36, ["store in tests/conftest.py", "cache in tests/conftest.py"])],
        id="a class resolves its base classes by C3 linearisation, not by the last place of each",
    ),
    pytest.param(
        "import pytest\n\n\nclass C0:\n    @pytest.fixture\n    def thing(self, store): ...\n\n\nclass C1(C0): ...\n\n\n"
        "class C2:\n    @pytest.fixture\n    def thing(self, store, cache): ...\n\n\nclass TestC(C1, C2, C0):\n    def test_c(self, thing): ...\n",
        [(18, ["store in tests/conftest.py", "cache in tests/conftest.py"])],
        id="a base class listed again after a class that inherits it keeps its place in the order of its own listing",
    ),
]


@pytest.mark.parametrize(("module", "expected"), HIERARCHIES)
def test_a_class_gets_the_fixture_its_method_resolution_order_picks_among_its_bases(module, expected):
    """ADAPTERIMPORT-42: of the base classes that define a fixture, the first in the test class's method resolution order
    serves it; the fixtures it asks for together, listed as one entry, show which one it was."""
    conftest = STORE + "\n\n@pytest.fixture\ndef cache(): ...\n"
    assert usage(module, {CONFTEST: conftest}) == expected


@pytest.mark.parametrize(("module", "expected"), NAMED)
def test_a_module_uses_the_fixtures_it_names_the_ways_pytest_reads(module, expected):
    """ADAPTERIMPORT-42, ADAPTERIMPORT-44, ADAPTERIMPORT-45, ADAPTERIMPORT-54, ADAPTERIMPORT-55, ADAPTERIMPORT-56, ADAPTERIMPORT-57: the fixtures a module names the ways pytest reads, and the class definitions that win for their own tests."""
    assert usage(module, {CONFTEST: STORE}) == expected


def test_a_module_uses_each_fixture_once_at_its_first_line():
    assert usage("def test_a(store): ...\n\n\ndef test_b(store): ...\n", {CONFTEST: STORE}) == [(1, ["store in tests/conftest.py"])]


@pytest.mark.parametrize(
    ("decorator", "module", "expected"),
    [
        pytest.param("@pytest.fixture(autouse=True)", "def test_a(store): ...\n", [(1, ["store in tests/conftest.py"])], id="an autouse fixture the module names is used at that line"),
        pytest.param("@pytest.fixture(autouse=True)", CLASS_TEST + "\n\ndef test_c(): ...\n", [(None, ["store in tests/conftest.py"])], id="an autouse fixture is used by a test outside the class that overrides it"),
        pytest.param("@pytest.fixture(autouse=True)", "import pytest\n\n\nclass Helper:\n    @pytest.fixture\n    def store(self): ...\n\n    def test_x(self): ...\n", [(None, ["store in tests/conftest.py"])], id="a test method of a class pytest skips does not make the class a scope for autouse fixtures"),
        pytest.param("@pytest.fixture(autouse=True)", "import pytest\n\n\nclass Helper:\n    @pytest.fixture\n    def store(self): ...\n\n    def build(self): ...\n", [(None, ["store in tests/conftest.py"])], id="a method of a class pytest skips named like no test does not either"),
        pytest.param("@pytest.fixture(name='shop_store')", "def test_a(shop_store): ...\n", [(1, ["shop_store in tests/conftest.py"])], id="a fixture is requested by its name option"),
        pytest.param("@pytest.fixture(name='shop_store')", "def test_a(store): ...\n", [], id="a fixture is not requested by the name of its function when it has a name option"),
    ],
)
def test_a_fixture_declares_its_name_and_autouse_in_its_decorator(decorator, module, expected):
    """ADAPTERIMPORT-45: an autouse fixture in scope is used; a fixture is requested by the name its decorator gives."""
    assert usage(module, {CONFTEST: STORE.replace("@pytest.fixture", decorator)}) == expected


def test_a_chain_is_followed_through_usefixtures_and_getfixturevalue_of_a_fixture():
    """ADAPTERIMPORT-46: a fixture asks for fixtures the ways a module does."""
    conftest = STORE + (
        "\n\n@pytest.fixture\n@pytest.mark.usefixtures('store')\ndef app(): ...\n"
        "\n\n@pytest.fixture\ndef page(request):\n    return request.getfixturevalue('app')\n"
    )
    assert usage("def test_a(page): ...\n", {CONFTEST: conftest}) == [
        (1, ["page in tests/conftest.py", "app in tests/conftest.py", "store in tests/conftest.py"]),
    ]


DIRECT = "import pytest\n\n\n@pytest.mark.parametrize('store', [1])\n"
ASKING = STORE + "\n\n@pytest.fixture\ndef client(store): ...\n"
ASKING_AUTOUSE = ASKING + "\n\n@pytest.fixture(autouse=True)\ndef auto(store): ...\n"
CONSULTING = STORE + "\n\n@pytest.fixture\ndef chosen(request):\n    return request.getfixturevalue(request.param)\n"


@pytest.mark.parametrize(
    ("module", "conftest", "expected"),
    [
        pytest.param(DIRECT + "def test_a(client): ...\n", ASKING, [(5, ["client in tests/conftest.py"])], id="a fixture of a conftest asks for the replaced name"),
        pytest.param(
            DIRECT + "def test_a(client, store): ...\n", ASKING, [(5, ["client in tests/conftest.py"])],
            id="a fixture of a conftest asks for the replaced name that the test names too",
        ),
        pytest.param(
            "import pytest\n\n\n@pytest.fixture\ndef other(store): ...\n\n\n@pytest.mark.parametrize('store', [1])\ndef test_a(other): ...\n", STORE,
            [], id="a fixture of the module asks for the replaced name",
        ),
        pytest.param(DIRECT + "def test_a(): ...\n", ASKING_AUTOUSE, [(None, ["auto in tests/conftest.py"])], id="an autouse fixture asks for the replaced name"),
        pytest.param(DIRECT + "@pytest.mark.usefixtures('store')\ndef test_a(): ...\n", STORE, [], id="a usefixtures names the replaced name"),
        pytest.param(
            "import pytest\n\npytestmark = pytest.mark.usefixtures('store')\n\n\n" + DIRECT.split("\n\n\n", 1)[1] + "def test_a(): ...\n", STORE,
            [], id="a module-level usefixtures names the replaced name",
        ),
        pytest.param(
            DIRECT + "def test_a(client): ...\n\n\ndef test_b(client): ...\n", ASKING,
            [(5, ["client in tests/conftest.py"]), (8, ["client in tests/conftest.py", "store in tests/conftest.py"])],
            id="a test that does not replace the name uses the fixture beside one that does",
        ),
        pytest.param(
            "import pytest\n\n\n@pytest.mark.usefixtures('client')\n@pytest.mark.parametrize('store', [1])\nclass TestA:\n    def test_a(self): ...\n\n\ndef test_b(): ...\n",
            ASKING, [(4, ["client in tests/conftest.py"])], id="a class usefixtures asks for the name its own class replaces beside a test outside the class",
        ),
    ],
)
def test_a_direct_parametrize_argname_replaces_the_fixture_for_the_whole_closure_of_the_test(module, conftest, expected):
    """ADAPTERIMPORT-57: a fixture the test uses that asks for the replaced name gets the argument, not the fixture."""
    assert usage(module, {CONFTEST: conftest}) == expected


@pytest.mark.parametrize(
    ("module", "expected"),
    [
        pytest.param(
            "import pytest\n\n\n@pytest.mark.parametrize('chosen', ['store'], indirect=True)\ndef test_a(chosen): ...\n",
            [(4, ["chosen in tests/conftest.py", "store in tests/conftest.py"])], id="a string constant of the module the indirect parametrize lists",
        ),
        pytest.param("def test_a(chosen):\n    return 'store'\n", [(1, ["chosen in tests/conftest.py", "store in tests/conftest.py"])], id="a string constant of the module in a test body"),
        pytest.param("def test_a(chosen): ...\n\n\nNAMES = ['unknown']\n", [(1, ["chosen in tests/conftest.py"])], id="a string constant that names no fixture"),
    ],
)
def test_a_non_literal_getfixturevalue_of_a_conftest_fixture_uses_the_string_constants_of_the_module(module, expected):
    """ADAPTERIMPORT-45, ADAPTERIMPORT-46: the constants of the test module, resolved for the item, as for a fixture of the module."""
    assert usage(module, {CONFTEST: CONSULTING}) == expected


PURE = "import pytest\n\n\n@pytest.fixture\ndef store(): ...\n"
OUTER, INNER = "tests/conftest.py", "tests/api/conftest.py"


@pytest.mark.parametrize(
    ("conftests", "plugins", "expected"),
    [
        pytest.param({INNER: PURE, OUTER: STORE}, {PLUGIN: STORE}, [(1, ["store in tests/api/conftest.py"])], id="the nearest conftest beats an outer conftest and a plugin"),
        pytest.param({OUTER: PURE}, {PLUGIN: STORE}, [(1, ["store in tests/conftest.py"])], id="a conftest beats a plugin"),
        pytest.param({OUTER: STORE}, {PLUGIN: PURE}, [(1, ["store in tests/conftest.py"])], id="a conftest beats a plugin that defines the name too"),
    ],
)
def test_the_nearest_definition_wins_the_nearest_conftest_first_then_plugins(conftests, plugins, expected):
    """ADAPTERIMPORT-42."""
    assert usage("def test_a(store): ...\n", conftests, plugins) == expected


def test_a_module_that_defines_the_fixture_itself_uses_nothing_beyond_its_own_imports():
    """ADAPTERIMPORT-42, ADAPTERIMPORT-48."""
    assert usage(STORE + "\n\ndef test_a(store): ...\n", {CONFTEST: STORE}) == []


@pytest.mark.parametrize(
    ("conftests", "expected"),
    [
        pytest.param(
            {"tests/api/conftest.py": "import pytest\n\n\n@pytest.fixture\ndef store(store):\n    return store\n", CONFTEST: STORE},
            [(1, ["store in tests/api/conftest.py", "store in tests/conftest.py"])], id="the next definition outward",
        ),
        pytest.param(
            {CONFTEST: "import pytest\n\n\n@pytest.fixture\ndef store(store): ...\n"},
            [(1, ["store in tests/conftest.py"])], id="nothing when no definition lies outward",
        ),
    ],
)
def test_a_fixture_that_asks_for_its_own_name_gets_the_next_definition_outward(conftests, expected):
    """ADAPTERIMPORT-43."""
    assert usage("def test_a(store): ...\n", conftests) == expected


def test_a_cycle_of_fixtures_ends():
    conftest = "import pytest\n\n\n@pytest.fixture\ndef a(b): ...\n\n\n@pytest.fixture\ndef b(a): ...\n"
    assert usage("def test_a(a): ...\n", {CONFTEST: conftest}) == [(1, ["a in tests/conftest.py", "b in tests/conftest.py"])]


def test_the_last_definition_of_a_name_in_a_file_stands():
    conftest = STORE + "\n\n@pytest.fixture\ndef store(): ...\n"
    (entry,) = used_fixtures(source(MODULE, "def test_a(store): ...\n"), [source(CONFTEST, conftest)], [])
    assert [tuple(statement.line for statement in fixture.imports) for fixture in entry.fixtures] == [(1,)]


IMPORT_LINES = [
    pytest.param("import pytest\nimport shop.adapters.db\n\n\n@pytest.fixture\ndef store(): ...\n", (1,), id="a module-level import the fixture does not name"),
    pytest.param("import pytest\nimport shop.adapters.db\n\n\n@pytest.fixture\ndef store():\n    return shop.adapters.db\n", (1, 2), id="a module-level import the body names"),
    pytest.param("import pytest\n\n\n@pytest.fixture\ndef store():\n    import shop.adapters.db\n", (1, 6), id="an import in the body"),
    pytest.param("import pytest\nimport shop.adapters.db as db\n\n\n@pytest.fixture\ndef store(x: db.Connection): ...\n", (1, 2), id="an import a parameter annotation names"),
    pytest.param("import pytest\nfrom shop.adapters import db\n\n\n@pytest.fixture(scope=db.SCOPE)\ndef store(): ...\n", (1, 2), id="an import a decorator names"),
    pytest.param(
        "import pytest\nimport shop.adapters.db\n\n\ndef connect():\n    return shop.adapters.db\n\n\n@pytest.fixture\ndef store():\n    return connect()\n",
        (1, 2), id="an import a module-level function the body names depends on",
    ),
    pytest.param(
        "import pytest\nimport shop.adapters.db\n\n\nclass Client:\n    engine = shop.adapters.db\n\n\nCLIENT = Client\n\n\n@pytest.fixture\ndef store():\n    return CLIENT\n",
        (1, 2), id="an import reached through an assignment and a class at any depth",
    ),
    pytest.param("import pytest\n\n\ndef helper():\n    import shop.adapters.db\n\n\n@pytest.fixture\ndef store(helper):\n    return helper\n", (1,), id="a parameter that shares the name of a module-level function"),
    pytest.param(
        "import pytest\nimport shop.adapters.db as db\n\n\n@pytest.fixture\ndef store():\n    def close(db):\n        db.close()\n\n    return db.connect()\n",
        (1, 2), id="an import a nested function's parameter of the same name does not hide from the body",
    ),
    pytest.param(
        "import pytest\nimport shop.adapters.db as db\n\n\n@pytest.fixture\ndef store():\n    names = [db for db in range(3)]\n    return db.connect(names)\n",
        (1, 2), id="an import a comprehension variable of the same name does not hide from the body",
    ),
    pytest.param(
        "import pytest\nimport shop.adapters.db as db\n\n\n@pytest.fixture\ndef store():\n    def close(db):\n        db.close()\n\n    return close\n",
        (1,), id="an import only a nested function's own parameter names",
    ),
    pytest.param(
        "import pytest\nimport shop.adapters.db\n\n\ndef helper():\n    return helper() or shop.adapters.db\n\n\n@pytest.fixture\ndef store():\n    return helper()\n",
        (1, 2), id="an import a recursive module-level function the body names depends on",
    ),
    pytest.param(
        "import pytest\nimport shop.adapters.db\n\n\n@pytest.fixture\ndef store():\n    return lambda: shop.adapters.db\n",
        (1, 2), id="an import a lambda in the body names",
    ),
    pytest.param(
        "from typing import TYPE_CHECKING\n\nimport pytest\n\nif TYPE_CHECKING:\n    from shop import config\n    import shop.adapters.db as db\n\n\n@pytest.fixture\ndef store() -> config: ...\n",
        (3, 6), id="only the import of a TYPE_CHECKING block that the annotation names",
    ),
    pytest.param(
        "import pytest\nimport shop.core\n\nif True:\n    import shop.adapters.db as db\n    Core = shop.core\n\n\n@pytest.fixture\ndef store() -> Core: ...\n",
        (1, 2), id="only the imports an assignment under an if names, not its sibling import",
    ),
    pytest.param(
        "import pytest\n\ntry:\n    import shop.adapters.db as db\nexcept ImportError:\n    import shop.core as db\n\n\n@pytest.fixture\ndef store():\n    return db\n",
        (1, 4, 6), id="each import a name is bound by under a try and its handler",
    ),
    pytest.param(
        "import pytest\n\ntry:\n    import shop.core as core\n    import shop.adapters.db as db\nexcept ImportError:\n    pass\n\n\n@pytest.fixture\ndef store():\n    return core\n",
        (1, 4), id="only the import under a try that the body names, not its sibling import",
    ),
    pytest.param(
        "import pytest\n\nwith suppress(ImportError):\n    from shop import config\n    import shop.adapters.db as db\n\n\n@pytest.fixture\ndef store() -> config: ...\n",
        (1, 4), id="only the import of a with block that the annotation names",
    ),
    pytest.param(
        "import pytest\nimport shop.adapters.db as adapters\n\nwith adapters.connect() as db:\n    import shop.core\n\n\n@pytest.fixture\ndef store():\n    return db\n",
        (1, 2), id="the header of a with block that binds a name the body names, not the imports it holds",
    ),
    pytest.param(
        "import pytest\n\nfor item in range(3):\n    import shop.core as core\n    import shop.adapters.db as db\n\n\n@pytest.fixture\ndef store():\n    return core\n",
        (1, 4), id="only the import of a for block that the body names, not its sibling import",
    ),
    pytest.param(
        "import pytest\nimport shop.adapters.db as adapters\n\nfor db in adapters.rows():\n    import shop.core\n\n\n@pytest.fixture\ndef store():\n    return db\n",
        (1, 2), id="the header of a for block that binds a name the body names, not the imports it holds",
    ),
    pytest.param(
        "import pytest\n\nwhile True:\n    import shop.core as core\n    import shop.adapters.db as db\n    break\n\n\n@pytest.fixture\ndef store():\n    return core\n",
        (1, 4), id="only the import of a while block that the body names, not its sibling import",
    ),
    pytest.param(
        "import pytest\nimport shop.adapters.db as adapters\n\nwhile (db := adapters.connect()) is None:\n    import shop.core\n\n\n@pytest.fixture\ndef store():\n    return db\n",
        (1, 2), id="the test of a while block that binds a name by walrus, not the imports it holds",
    ),
    pytest.param(
        "import pytest\nimport shop.adapters.db as adapters\n\nif (db := adapters.connect()) is None:\n    import shop.core\n\n\n@pytest.fixture\ndef store():\n    return db\n",
        (1, 2), id="the test of an if block that binds a name by walrus, not the imports it holds",
    ),
    pytest.param(
        "import pytest\nimport shop.adapters.db as adapters\n\nmatch adapters.rows():\n    case [db]:\n        import shop.core\n\n\n@pytest.fixture\ndef store():\n    return db\n",
        (1, 2), id="the header of a match block that binds a name the body names, not the imports it holds",
    ),
    pytest.param(
        "import pytest\n\nmatch 1:\n    case 1:\n        import shop.core as core\n    case _:\n        import shop.adapters.db as db\n\n\n@pytest.fixture\ndef store():\n    return core\n",
        (1, 5), id="only the import of a match case that the body names, not the import of another case",
    ),
    pytest.param(
        "import pytest\nimport shop.adapters.db\n\n\ndef unrelated():\n    return shop.adapters.db\n\n\n@pytest.fixture\ndef store(): ...\n",
        (1,), id="an import only an unrelated function names",
    ),
]


@pytest.mark.parametrize(("conftest", "expected"), IMPORT_LINES)
def test_a_fixture_depends_on_the_import_statements_its_body_and_what_it_names_reach(conftest, expected):
    """ADAPTERIMPORT-47: the import statements of the defining file that a fixture depends on, at any depth."""
    (entry,) = used_fixtures(source(MODULE, "def test_a(store): ...\n"), [source(CONFTEST, conftest)], [])
    assert [tuple(statement.line for statement in fixture.imports) for fixture in entry.fixtures] == [expected]


@pytest.mark.parametrize(
    ("conftest", "expected"),
    [
        pytest.param(
            "import pytest\nfrom shop import adapters, core as main, util\n\n\n@pytest.fixture\ndef store():\n    return main\n",
            {1: {"pytest"}, 2: {"main"}}, id="the names of a from-import the body names, as bound",
        ),
        pytest.param(
            "import pytest\nimport shop.core, shop.adapters.db as db\n\n\n@pytest.fixture\ndef store():\n    return shop.core\n",
            {1: {"pytest"}, 2: {"shop"}}, id="the name an import without an alias binds, its top package",
        ),
        pytest.param(
            "import pytest\n\n\n@pytest.fixture\ndef store():\n    from shop import adapters, core\n    return core\n",
            {1: {"pytest"}, 6: {"adapters", "core"}}, id="every name of an import inside the fixture itself",
        ),
    ],
)
def test_a_fixture_depends_on_the_names_of_an_import_statement_that_its_body_and_what_it_names_load(conftest, expected):
    """ADAPTERIMPORT-58, ADAPTERIMPORT-59."""
    (entry,) = used_fixtures(source(MODULE, "def test_a(store): ...\n"), [source(CONFTEST, conftest)], [])
    assert [{statement.line: set(statement.names) for statement in fixture.imports} for fixture in entry.fixtures] == [expected]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param("pytest_plugins = 'tests.support.plugin'\n", ["tests.support.plugin"], id="one name"),
        pytest.param("pytest_plugins = ['a.b', 'c']\n", ["a.b", "c"], id="a list"),
        pytest.param("pytest_plugins = ('a.b',)\n", ["a.b"], id="a tuple"),
        pytest.param("pytest_plugins: list[str] = ['a']\n", ["a"], id="an annotated list"),
        pytest.param("pytest_plugins = [name]\n", [], id="a name that is no string constant"),
        pytest.param("plugins = ['a']\n", [], id="another variable"),
    ],
)
def test_the_plugins_a_module_names_are_the_string_constants_of_its_module_level_pytest_plugins(text, expected):
    """ADAPTERIMPORT-41."""
    assert plugin_names(ast.parse(text)) == expected
