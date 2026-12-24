"""The fleet report's table of the library names no other repository's production uses, over repositories given as text."""

from pathlib import Path

import pytest

from quality import fleet_libraries
from tests.support.dead_code import REGULAR_FILE

pytestmark = pytest.mark.integration

API = "src/lib/api.py"
USED = "def used():\n    return 1\n"


def declaring(module: str = "lib") -> str:
    return f'[[dead.library]]\nmodule = "{module}"\nreason = "others import it"\nitem = "overnightworks/shop#42"\ndate = 2026-12-07\n'


def library(api: str = USED, **more: str) -> dict[str, str]:
    """A repository that declares `lib` and holds `api` in `src/lib/api.py`, and the files of `more`."""
    return {"quality/config.toml": declaring(), "pyproject.toml": "", "src/lib/__init__.py": "", API: api, **more}


def library_rows(tmp_path: Path, repositories: dict[str, dict[str, str]]) -> list[fleet_libraries.LibraryRow]:
    """The rows over `repositories`, each written as a clone and read the way the report reads one."""
    readings = {}
    for name, files in repositories.items():
        clone = tmp_path / name
        for path, text in files.items():
            (clone / path).parent.mkdir(parents=True, exist_ok=True)
            (clone / path).write_text(text)
        clone.mkdir(parents=True, exist_ok=True)
        sources = {path: text.encode() for path, text in files.items() if path.endswith(".py")}
        readings[name] = fleet_libraries.read_repository(clone, dict.fromkeys(files, REGULAR_FILE), sources)
    return fleet_libraries.rows(readings)


def table(tmp_path: Path, repositories: dict[str, dict[str, str]]) -> list[tuple[str, ...]]:
    return [row.cells for row in library_rows(tmp_path, repositories)]


def names(rows: list[tuple[str, ...]]) -> list[str]:
    return [row[3] for row in rows]


def used_row(tests: str, importers: str) -> tuple[str, ...]:
    return ("o/lib", "lib", importers, "used", f"{API}:1", tests)


def empty_row(importers: str) -> tuple[str, ...]:
    return ("o/lib", "lib", importers, "none", "—", "—")


CALL = "from lib.api import used\n\nused()\n"


@pytest.mark.parametrize(
    ("others", "expected"),
    [
        ({}, [used_row("none", "0")]),
        ({"o/app": {"src/app.py": CALL}}, [empty_row("1")]),
        ({"o/app": {"src/app.py": "import lib\n"}, "o/web": {"tests/test_web.py": CALL}}, [used_row("web", "2")]),
        ({"o/app": {"src/app.py": "def run(thing):\n    return thing.used\n"}}, [used_row("none", "0")]),
        ({"o/app": {"src/app.py": 'import lib\n\n# used\nWORD = "used"\n'}}, [used_row("none", "1")]),
        (
            {"o/app": {"src/app.py": "import lib\n", "src/other.py": "def run(thing):\n    return thing.used\n"}},
            [used_row("none", "1")],
        ),
        ({"o/app": {"tests/test_app.py": CALL}, "o/web": {"tests/test_web.py": CALL}}, [used_row("app, web", "2")]),
        ({"o/web": {"tests/test_a.py": CALL, "tests/test_b.py": CALL}}, [used_row("web", "1")]),
    ],
    ids=[
        "only its own repository's tests use it",
        "another repository's production uses it",
        "only another repository's tests use it",
        "a file that holds the name and does not import the library",
        "an importing file that holds the name only in a comment and a string",
        "the name and the import in two files of one repository",
        "the tests of two other repositories use it",
        "one repository with two using files is listed and counted once",
    ],
)
def test_the_row_of_a_name_follows_who_uses_it(tmp_path, others, expected):
    """FLEET-167, FLEET-168, FLEET-169: production use of another repository drops the row, test use names it, no use without
    an import counts, and a repository stands once however many of its files use the name."""
    assert table(tmp_path, {"o/lib": library(**{"tests/test_api.py": CALL}), **others}) == expected


@pytest.mark.parametrize(
    ("module", "statement", "importers"),
    [
        ("lib", "import lib.sub", "1"),
        ("lib", "from lib import sub", "1"),
        ("lib", "from lib.sub import x", "1"),
        ("lib.sub", "from lib import sub", "1"),
        ("lib", "import lib_extra", "0"),
        ("lib", "from lib_extra import sub", "0"),
    ],
)
def test_importing_the_module_or_a_submodule_imports_the_library(tmp_path, module, statement, importers):
    """FLEET-167, FLEET-169: the module or a submodule, never a name that only begins with it."""
    declared = {"quality/config.toml": declaring(module), "src/lib/sub.py": ""}
    rows = table(tmp_path, {"o/lib": library("", **declared), "o/app": {"src/app.py": f"{statement}\n"}})
    assert [row[2] for row in rows] == [importers]


PORT = "from typing import Protocol\n\n\nclass Port(Protocol):\n    def send(self) -> None: ...\n\n\nclass Options:\n    retries: int = 0\n"
ADAPTER = "from lib.api import Options, Port\n\n\nclass Wire(Port):\n    def send(self) -> None:\n        Options(retries=3)\n"


def test_implementing_a_protocol_member_or_passing_a_keyword_uses_the_name(tmp_path):
    """FLEET-167: any name token is a use, a `def` and a keyword argument included."""
    assert table(tmp_path, {"o/lib": library(PORT), "o/app": {"src/app.py": ADAPTER}}) == [empty_row("1")]


CLEARED_OTHERWISE = (
    "import enum\n\n\nclass Colour(enum.Enum):\n    RED = 1\n\n\n"
    "def helper():\n    return 1\n\n\ndef entry():\n    return helper()\n"
)


def test_only_names_that_the_declaration_alone_clears_are_listed(tmp_path):
    """FLEET-165: an enum member and a name the library's production uses have no row."""
    assert names(table(tmp_path, {"o/lib": library(CLEARED_OTHERWISE)})) == ["Colour", "entry"]


OVERLOADS = (
    "from typing import overload\n\n\n@overload\ndef parse(value: int) -> int: ...\n\n\n"
    "@overload\ndef parse(value: str) -> str: ...\n\n\ndef parse(value):\n    return value\n"
)
FACADE = 'from lib.api import parse\n\n__all__ = ["parse"]\n'
FALLBACK = 'try:\n    from fast import parse\nexcept ImportError:\n    def parse(value):\n        return value\n\n__all__ = ["parse"]\n'


@pytest.mark.parametrize(
    ("files", "places"),
    [
        (library(OVERLOADS, **{"src/lib/facade.py": FACADE}), [f"{API}:4", "src/lib/facade.py:1"]),
        (library(FALLBACK), [f"{API}:2", f"{API}:4"]),
    ],
    ids=["an import in another file", "an import beside the definition"],
)
def test_definitions_of_one_name_in_a_file_are_one_row_and_a_listed_import_its_own(tmp_path, files, places):
    """FLEET-166: overloads are one row at the first line, and a listed import is its own row, in the same file too."""
    rows = table(tmp_path, {"o/lib": files})
    assert [row[3:5] for row in rows] == [("parse", place) for place in places]


def test_a_class_member_is_named_with_its_class(tmp_path):
    """FLEET-166: the name of a member is `Class.member`."""
    assert names(table(tmp_path, {"o/lib": library("class Box:\n    def open(self):\n        return 1\n")})) == [
        "Box",
        "Box.open",
    ]


def test_a_class_member_is_used_by_its_last_part_alone(tmp_path):
    """FLEET-167: naming the class does not use its member."""
    library_files = library("class Box:\n    def open(self):\n        return 1\n")
    rows = table(tmp_path, {"o/lib": library_files, "o/app": {"src/app.py": "from lib import Box\n\nBox()\n"}})
    assert [(row[3], row[5]) for row in rows] == [("Box.open", "none")]


@pytest.mark.parametrize(
    ("others", "importers", "needing"),
    [({}, "0", "1 row needs action"), ({"o/app": {"src/app.py": "import lib\n"}}, "1", "0 rows need action")],
    ids=["nobody imports it", "one repository imports it"],
)
def test_a_library_without_a_name_to_list_has_one_row_with_its_importers(tmp_path, others, importers, needing):
    """FLEET-169: such a library still has its row, with its importers. FLEET-164: the heading counts it as no name.
    FLEET-177: the row needs action only when nothing imports the library."""
    found = library_rows(tmp_path, {"o/lib": library(""), **others})
    assert [row.cells for row in found] == [empty_row(importers)]
    assert f" · 0 names · {needing} · " in fleet_libraries.heading(found, 1, 1)


def test_rows_that_cannot_be_judged_stand_first_then_the_unused_then_the_rest(tmp_path):
    """FLEET-170: cannot judge, then `none` and the libraries no repository imports, then the rest; in a group the repository
    orders before the library."""
    repositories = {
        "o/a": library(),
        "o/b": {"quality/config.toml": declaring("aaa"), "pyproject.toml": "", "src/aaa/__init__.py": ""},
        "o/c": library("def lonely():\n    return 1\n"),
        "o/d": {"quality/config.toml": declaring("gone")},
        "o/web": {"tests/test_web.py": "from lib.api import used\n\nused()\n"},
    }
    rows = table(tmp_path, repositories)
    assert [(row[0], row[3].split(":")[0], row[5]) for row in rows] == [
        ("o/d", "cannot judge", "—"),
        ("o/b", "none", "—"),
        ("o/c", "lonely", "none"),
        ("o/a", "used", "web"),
    ]


def test_rows_of_one_group_stand_by_path_and_line_not_by_name(tmp_path):
    """FLEET-170: within a group the path and the line order the rows."""
    api = "def zeta():\n    return 1\n\n\ndef alpha():\n    return 2\n"
    other = {"src/lib/other.py": "def omega():\n    return 3\n"}
    assert names(table(tmp_path, {"o/lib": library(api, **other)})) == ["zeta", "alpha", "omega"]


def test_the_rows_of_one_repository_stand_by_library_before_path(tmp_path):
    """FLEET-170: a repository's libraries order its rows, whatever their paths."""
    two_libraries = {
        "quality/config.toml": declaring("aaa") + declaring("bbb"),
        "pyproject.toml": "",
        "src/aaa/__init__.py": USED,
        "src/bbb/__init__.py": "",
    }
    web = {"tests/test_web.py": "import bbb\nfrom aaa import used\n\nused()\n"}
    assert [row[1] for row in table(tmp_path, {"o/lib": two_libraries, "o/web": web})] == ["aaa", "bbb"]


SCENARIOS = (
    "class Scenarios:\n    def test_sends(self):\n        return 1\n\n"
    "    def testReceives(self):\n        return 2\n\n    def helper(self):\n        return 3\n"
)
INHERITING = "from lib.api import Scenarios\n\n\nclass TestWire(Scenarios):\n    pass\n"


@pytest.mark.parametrize(
    ("others", "expected"),
    [
        ({"o/web": {"tests/test_web.py": INHERITING}}, [("Scenarios.helper", "none"), ("Scenarios", "web")]),
        ({}, [("Scenarios", "none"), ("Scenarios.helper", "none")]),
    ],
    ids=["another repository's tests inherit the class", "nobody uses the class"],
)
def test_a_test_method_has_no_row_and_stands_with_its_class(tmp_path, others, expected):
    """FLEET-176: a consumer runs it by inheriting the class and never names it; a method not named `test…` keeps its row."""
    rows = table(tmp_path, {"o/lib": library(SCENARIOS), **others})
    assert [(row[3], row[5]) for row in rows] == expected


def test_a_top_level_function_named_like_a_test_keeps_its_row(tmp_path):
    """FLEET-176: nothing inherits a function."""
    assert names(table(tmp_path, {"o/lib": library("def test_connection():\n    return 1\n")})) == ["test_connection"]


@pytest.mark.parametrize(
    ("member", "name"),
    [
        ("    testing: bool = False\n", "testing"),
        ("    @property\n    def testing_socket(self):\n        return 1\n", "testing_socket"),
    ],
    ids=["a field", "a property"],
)
def test_a_class_member_named_like_a_test_that_is_no_method_keeps_its_row(tmp_path, member, name):
    """FLEET-176: pytest runs methods, not the fields or properties of a class."""
    found = names(table(tmp_path, {"o/lib": library(f"class Box:\n{member}")}))
    assert found == ["Box", f"Box.{name}"]


def test_a_library_whose_only_names_to_list_are_test_methods_has_the_one_row_without_a_name(tmp_path):
    """FLEET-169, FLEET-176: the class has a use of its own, so only its test methods are left to list."""
    api = "class Scenarios:\n    def test_sends(self):\n        return 1\n\n\nScenarios()\n"
    assert table(tmp_path, {"o/lib": library(api)}) == [empty_row("0")]


BROKEN = "from lib.api import used\n\ndef (:\n"


def test_an_unparsable_consumer_file_adds_no_use(tmp_path):
    """FLEET-173: a file Python cannot parse adds no use and raises nothing."""
    assert table(tmp_path, {"o/lib": library(), "o/app": {"src/app.py": BROKEN}}) == [used_row("none", "0")]


@pytest.mark.parametrize(
    ("files", "reason"),
    [
        (library(**{"src/lib/broken.py": "def (:\n"}), "src/lib/broken.py is not valid Python"),
        ({"quality/config.toml": declaring("gone")}, 'names module = "gone", which is not a module of the repository'),
        ({"quality/config.toml": "[[dead.library]]\nmodule = 1\n"}, "[[dead.library]]"),
    ],
    ids=["a production file Python cannot parse", "a declared module it lacks", "a malformed entry"],
)
def test_a_repository_that_cannot_be_judged_has_one_row_saying_why(tmp_path, files, reason):
    """FLEET-171: the one row says why."""
    [row] = table(tmp_path, {"o/lib": files})
    assert row[:3] == ("o/lib", "—", "—")
    assert row[3].startswith("cannot judge: ")
    assert reason in row[3]


@pytest.mark.parametrize(
    "config",
    [declaring("gone"), "[[dead.library]]\nmodule = 1\n"],
    ids=["a declared module it lacks", "a malformed entry"],
)
def test_a_repository_that_cannot_be_judged_still_counts_as_a_consumer(tmp_path, config):
    """FLEET-167, FLEET-168, FLEET-169: its production use drops the row and it counts as an importer."""
    refused = {"quality/config.toml": config, "src/app.py": CALL}
    rows = table(tmp_path, {"o/lib": library(), "o/app": refused})
    assert [row for row in rows if row[0] == "o/lib"] == [empty_row("1")]


@pytest.mark.parametrize(
    "files",
    [{"src/app.py": USED}, {"quality/config.toml": "[gate]\n", "src/broken.py": "def (:\n"}],
    ids=["no config", "no library declared"],
)
def test_a_repository_that_declares_no_library_has_no_row(tmp_path, files):
    """FLEET-172: no config and no entry give no row."""
    assert table(tmp_path, {"o/app": files}) == []
