import ast
import textwrap

import pytest

from quality.python_scopes import bound_names, scope_nodes

LABEL_BOUND_ONCE = 'LABEL = "Save"\n'

SHAPES = [
    pytest.param("", 1, id="no second binding"),
    pytest.param("match x:\n    case LABEL:\n        pass\n", 2, id="match capture"),
    pytest.param("match x:\n    case [*LABEL]:\n        pass\n", 2, id="match star capture"),
    pytest.param("match x:\n    case {**LABEL}:\n        pass\n", 2, id="match mapping rest"),
    pytest.param("match x:\n    case [1, *rest] as LABEL:\n        pass\n", 2, id="match as capture"),
    pytest.param('@decorate(LABEL := "x")\ndef f():\n    pass\n', 2, id="walrus in a decorator"),
    pytest.param('def f(default=(LABEL := "x")):\n    pass\n', 2, id="walrus in a default"),
    pytest.param('@decorate(LABEL := "x")\nclass C:\n    pass\n', 2, id="walrus in a class decorator"),
    pytest.param('class C(base(LABEL := "x")):\n    pass\n', 2, id="walrus in a base"),
    pytest.param('f = lambda default=(LABEL := "x"): None\n', 2, id="walrus in a lambda default"),
    pytest.param('f = lambda: (LABEL := "x")\n', 1, id="walrus in a lambda body"),
    pytest.param('def f():\n    LABEL = "x"\n', 1, id="assignment in a function body"),
    pytest.param('class C:\n    LABEL = "x"\n', 1, id="assignment in a class body"),
    pytest.param('async def f():\n    LABEL = "x"\n', 1, id="assignment in an async function body"),
    pytest.param("async def LABEL():\n    pass\n", 2, id="async function definition"),
    pytest.param("import LABEL.sub\n", 2, id="import of a submodule binds its top package"),
    pytest.param("del LABEL\n", 2, id="deletion"),
    pytest.param("import LABEL\n", 2, id="import"),
    pytest.param("import other.module as LABEL\n", 2, id="aliased import"),
    pytest.param("from other import LABEL\n", 2, id="from import"),
    pytest.param("try:\n    pass\nexcept E as LABEL:\n    pass\n", 2, id="except name"),
    pytest.param("def LABEL():\n    pass\n", 2, id="function definition"),
    pytest.param("class LABEL:\n    pass\n", 2, id="class definition"),
    pytest.param('LABEL = "other"\n', 2, id="second assignment"),
]


@pytest.mark.parametrize(("second", "expected"), SHAPES)
def test_a_name_counts_one_binding_per_form_that_binds_it_in_the_scope_it_is_read_from(second, expected):
    tree = ast.parse(LABEL_BOUND_ONCE + textwrap.dedent(second))
    bindings = [name for node in scope_nodes(tree.body) for name in bound_names(node)]
    assert bindings.count("LABEL") == expected
