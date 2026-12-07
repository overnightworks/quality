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


NAMED = [
    pytest.param("def test_a(store): ...\n", [(1, ["store in tests/conftest.py"])], id="a test parameter"),
    pytest.param("class TestA:\n    def test_a(self, store): ...\n", [(2, ["store in tests/conftest.py"])], id="a method parameter"),
    pytest.param("def helper(store): ...\n", [(1, ["store in tests/conftest.py"])], id="the parameter of any function"),
    pytest.param("import pytest\n\n\n@pytest.mark.usefixtures('store')\ndef test_a(): ...\n", [(4, ["store in tests/conftest.py"])], id="usefixtures"),
    pytest.param("import pytest\n\npytestmark = pytest.mark.usefixtures('store')\n", [(3, ["store in tests/conftest.py"])], id="usefixtures on the module"),
    pytest.param("import pytest\n\n\n@pytest.mark.parametrize('store', [1])\ndef test_a(store): ...\n", [(4, ["store in tests/conftest.py"])], id="the argnames of parametrize"),
    pytest.param("import pytest\n\n\n@pytest.mark.parametrize('a, store', [(1, 2)])\ndef test_a(a, store): ...\n", [(4, ["store in tests/conftest.py"])], id="a comma-separated argnames string"),
    pytest.param("import pytest\n\n\n@pytest.mark.parametrize(['a', 'store'], [(1, 2)])\ndef test_a(a): ...\n", [(4, ["store in tests/conftest.py"])], id="a list of argnames"),
    pytest.param("def test_a(request):\n    request.getfixturevalue('store')\n", [(2, ["store in tests/conftest.py"])], id="a getfixturevalue string"),
    pytest.param("def test_a(request, flag):\n    request.getfixturevalue('store' if flag else 'plain')\n", [(2, ["store in tests/conftest.py"])], id="a non-literal getfixturevalue counts each string constant naming a fixture"),
    pytest.param("def test_a(request, name):\n    request.getfixturevalue(name)\n", [], id="a non-literal getfixturevalue with no string constant names nothing"),
    pytest.param("def test_a():\n    store = 1\n    return store\n", [], id="a local name is no request"),
    pytest.param("def test_a(unknown): ...\n", [], id="a name no fixture defines"),
]


@pytest.mark.parametrize(("module", "expected"), NAMED)
def test_a_module_uses_the_fixtures_it_names_the_ways_pytest_reads(module, expected):
    assert usage(module, {CONFTEST: STORE}) == expected


def test_a_module_uses_each_fixture_once_at_its_first_line():
    assert usage("def test_a(store): ...\n\n\ndef test_b(store): ...\n", {CONFTEST: STORE}) == [(1, ["store in tests/conftest.py"])]


def test_an_autouse_fixture_is_used_without_a_line():
    conftest = STORE.replace("@pytest.fixture", "@pytest.fixture(autouse=True)")
    assert usage("def test_a(): ...\n", {CONFTEST: conftest}) == [(None, ["store in tests/conftest.py"])]


def test_an_autouse_fixture_the_module_names_is_used_at_that_line():
    conftest = STORE.replace("@pytest.fixture", "@pytest.fixture(autouse=True)")
    assert usage("def test_a(store): ...\n", {CONFTEST: conftest}) == [(1, ["store in tests/conftest.py"])]


def test_a_fixture_is_requested_by_its_name_option():
    conftest = STORE.replace("@pytest.fixture", "@pytest.fixture(name='shop_store')")
    assert usage("def test_a(shop_store): ...\n", {CONFTEST: conftest}) == [(1, ["shop_store in tests/conftest.py"])]


def test_a_fixture_asked_for_by_a_fixture_is_used_transitively():
    conftest = STORE + "\n\n@pytest.fixture\ndef app(store):\n    return store\n"
    assert usage("def test_a(app): ...\n", {CONFTEST: conftest}) == [(1, ["app in tests/conftest.py", "store in tests/conftest.py"])]


def test_a_chain_is_followed_through_usefixtures_and_getfixturevalue_of_a_fixture():
    conftest = STORE + (
        "\n\n@pytest.fixture\n@pytest.mark.usefixtures('store')\ndef app(): ...\n"
        "\n\n@pytest.fixture\ndef page(request):\n    return request.getfixturevalue('app')\n"
    )
    assert usage("def test_a(page): ...\n", {CONFTEST: conftest}) == [
        (1, ["page in tests/conftest.py", "app in tests/conftest.py", "store in tests/conftest.py"]),
    ]


def test_the_nearest_definition_wins_the_module_first_then_the_nearest_conftest_then_plugins():
    pure = "import pytest\n\n\n@pytest.fixture\ndef store(): ...\n"
    outer, inner = "tests/conftest.py", "tests/api/conftest.py"
    assert usage("def test_a(store): ...\n", {inner: pure, outer: STORE}, {PLUGIN: STORE}) == [(1, ["store in tests/api/conftest.py"])]
    assert usage("def test_a(store): ...\n", {outer: pure}, {PLUGIN: STORE}) == [(1, ["store in tests/conftest.py"])]
    assert usage("def test_a(store): ...\n", {outer: STORE}, {PLUGIN: pure}) == [(1, ["store in tests/conftest.py"])]
    assert usage("def test_a(store): ...\n", {}, {PLUGIN: STORE}) == [(1, ["store in tests/support/plugin.py"])]


def test_a_module_that_defines_the_fixture_itself_uses_nothing_beyond_its_own_imports():
    assert usage(STORE + "\n\ndef test_a(store): ...\n", {CONFTEST: STORE}) == []


def test_a_fixture_asked_for_from_a_conftest_resolves_from_the_module_not_from_the_conftest():
    conftest = STORE + "\n\n@pytest.fixture\ndef app(store):\n    return store\n"
    override = "import pytest\n\n\n@pytest.fixture\ndef store(): ...\n\n\ndef test_a(app): ...\n"
    assert usage(override, {CONFTEST: conftest}) == [(8, ["app in tests/conftest.py"])]


def test_a_fixture_that_asks_for_its_own_name_gets_the_next_definition_outward():
    inner = "import pytest\n\n\n@pytest.fixture\ndef store(store):\n    return store\n"
    assert usage("def test_a(store): ...\n", {"tests/api/conftest.py": inner, CONFTEST: STORE}) == [
        (1, ["store in tests/api/conftest.py", "store in tests/conftest.py"]),
    ]


def test_a_fixture_that_asks_for_its_own_name_with_no_definition_outward_asks_for_nothing():
    inner = "import pytest\n\n\n@pytest.fixture\ndef store(store): ...\n"
    assert usage("def test_a(store): ...\n", {CONFTEST: inner}) == [(1, ["store in tests/conftest.py"])]


def test_a_cycle_of_fixtures_ends():
    conftest = "import pytest\n\n\n@pytest.fixture\ndef a(b): ...\n\n\n@pytest.fixture\ndef b(a): ...\n"
    assert usage("def test_a(a): ...\n", {CONFTEST: conftest}) == [(1, ["a in tests/conftest.py", "b in tests/conftest.py"])]


def test_the_last_definition_of_a_name_in_a_file_stands():
    conftest = STORE + "\n\n@pytest.fixture\ndef store(): ...\n"
    (entry,) = used_fixtures(source(MODULE, "def test_a(store): ...\n"), [source(CONFTEST, conftest)], [])
    assert [fixture.imports for fixture in entry.fixtures] == [(1,)]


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
        "import pytest\nimport shop.adapters.db\n\n\ndef unrelated():\n    return shop.adapters.db\n\n\n@pytest.fixture\ndef store(): ...\n",
        (1,), id="an import only an unrelated function names",
    ),
]


@pytest.mark.parametrize(("conftest", "expected"), IMPORT_LINES)
def test_a_fixture_depends_on_the_import_statements_its_body_and_what_it_names_reach(conftest, expected):
    (entry,) = used_fixtures(source(MODULE, "def test_a(store): ...\n"), [source(CONFTEST, conftest)], [])
    assert [fixture.imports for fixture in entry.fixtures] == [expected]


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
    assert plugin_names(ast.parse(text)) == expected
