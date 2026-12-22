import pytest

from quality import python_imports
from quality.python_imports import FromImport, Import

pytestmark = pytest.mark.integration


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("import a.b as m, c", Import(1, ("a.b", "c"), ("m", None))),
        ("from .. import x as y, z", FromImport(1, 2, "", ("x", "z"), ("y", None), (1, 1))),
        ("from p.q import *", FromImport(1, 0, "p.q", ("*",), (None,), (1,))),
    ],
    ids=["import with an alias", "relative from-import with an alias", "star import"],
)
def test_a_statement_records_the_alias_each_name_binds(source, expected):
    assert python_imports.import_statements("m.py", source.encode()) == [expected]


def test_a_parenthesised_from_import_records_the_line_of_each_name():
    source = b"from p import (\n    a,\n    b as c,\n)\n"
    [statement] = python_imports.import_statements("m.py", source)
    assert (statement.line, statement.name_lines) == (1, (2, 3))


def test_the_statements_of_a_parsed_tree_include_those_inside_a_function():
    tree = python_imports.readable("m.py", b"import a\n\ndef f():\n    from b import c\n")
    assert python_imports.tree_statements(tree) == [Import(1, ("a",), (None,)), FromImport(4, 0, "b", ("c",), (None,), (4,))]


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("import a.b as m, c.d", [("m", "a.b"), ("c", "c.d")]),
        ("from p import x as y, z", [("y", "p.x"), ("z", "p.z")]),
        ("from .p import x", [("x", ".p.x")]),
        ("from .. import x as y", [("y", "..x")]),
        ("from p import *", []),
    ],
    ids=["import binds its alias or top package", "from-import binds its alias or name", "relative from-import keeps its dots", "relative from-import without a module", "star import binds nothing"],
)
def test_a_statement_binds_each_local_name_to_the_name_it_imports_as_written(source, expected):
    [statement] = python_imports.import_statements("m.py", source.encode())
    assert python_imports.bound_names(statement) == expected
