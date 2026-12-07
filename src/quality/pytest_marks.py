"""The pytest marks a Python test module names, read from its syntax, and the marks a project registers. No repository code
runs, so a mark that only a run applies is not seen."""

import ast
import configparser
from collections import Counter
from collections.abc import Callable, Iterator
from pathlib import PurePosixPath

from quality import clones, repository
from quality.python_scopes import bound_names, dotted_name, scope_nodes

IMPORTS_ADAPTER = "imports_adapter"
INTEGRATION = "integration"
MARK_PREFIX = "pytest.mark."
MODULE_MARKS = "pytestmark"
NO_MARKS: frozenset[str] = frozenset()


def _marks_named(node: ast.expr, aliases: dict[str, frozenset[str]]) -> frozenset[str]:
    """The marks an expression names: a pytest mark bare or called, a module name bound to one, or a list or tuple of them."""
    while isinstance(node, ast.Call):
        node = node.func
    if isinstance(node, ast.List | ast.Tuple):
        return NO_MARKS.union(*(_marks_named(element, aliases) for element in node.elts))
    if isinstance(node, ast.Name):
        return aliases.get(node.id, NO_MARKS)
    written = dotted_name(node)
    return frozenset({written.removeprefix(MARK_PREFIX)}) if written.startswith(MARK_PREFIX) else NO_MARKS


def _single_assignments(body: list[ast.stmt]) -> dict[str, tuple[ast.expr, int]]:
    """Each name the body binds exactly once, in a plain or annotated assignment standing directly in it: its value and line."""
    bound = Counter(name for node in scope_nodes(body) for name in bound_names(node))
    assigned: dict[str, tuple[ast.expr, int]] = {}
    for statement in body:
        if isinstance(statement, ast.Assign):
            targets = statement.targets
        elif isinstance(statement, ast.AnnAssign) and statement.value is not None:
            targets = [statement.target]
        else:
            continue
        for target in targets:
            if isinstance(target, ast.Name) and bound[target.id] == 1:
                assigned[target.id] = (statement.value, statement.lineno)
    return assigned


def _aliases(tree: ast.Module) -> dict[str, frozenset[str]]:
    held = {name: _marks_named(value, {}) for name, (value, _) in _single_assignments(tree.body).items() if name != MODULE_MARKS}
    return {name: marks for name, marks in held.items() if marks}


def _own_marks(body: list[ast.stmt], aliases: dict[str, frozenset[str]]) -> dict[str, int]:
    """Each mark the body's one direct `pytestmark` binding names, with its line; any other shape names none."""
    value, line = _single_assignments(body).get(MODULE_MARKS, (None, 0))
    return {} if value is None else dict.fromkeys(sorted(_marks_named(value, aliases)), line)


def module_marks(tree: ast.Module) -> dict[str, int]:
    """Each mark the module's own `pytestmark` names, with the line of the binding."""
    return _own_marks(tree.body, _aliases(tree))


def marks_by_test(tree: ast.Module) -> Iterator[frozenset[str]]:
    """The marks that reach each test function: its own, its enclosing classes' and the module's `pytestmark`.
    A name a class body binds is no module alias inside that class."""
    aliases = _aliases(tree)
    pending: list[tuple[ast.AST, frozenset[str], dict[str, frozenset[str]]]] = [(tree, frozenset(_own_marks(tree.body, aliases)), aliases)]
    while pending:
        node, inherited, visible = pending.pop()
        for child in ast.iter_child_nodes(node):
            marks, child_visible = inherited, visible
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                marks = inherited.union(*(_marks_named(decorator, visible) for decorator in child.decorator_list))
            if isinstance(child, ast.ClassDef):
                rebound = {name for scoped in scope_nodes(child.body) for name in bound_names(scoped)}
                child_visible = {name: held for name, held in visible.items() if name not in rebound}
                marks = marks.union(_own_marks(child.body, child_visible))
            if clones.is_test_function(child):
                yield marks
            pending.append((child, marks, child_visible))


def _document_markers(text: str) -> list[object] | None:
    """The `markers` of the `[tool.pytest.ini_options]` table; None where the document holds no such table."""
    try:
        document = repository.parse_toml(text)
    except repository.TomlError:
        return None
    table: object = document
    for key in ("tool", "pytest", "ini_options"):
        table = table.get(key) if isinstance(table, dict) else None
    if not isinstance(table, dict):
        return None
    markers = table.get("markers")
    return markers if isinstance(markers, list) else []


def _ini_markers(section: str) -> Callable[[str], list[object] | None]:
    """The reader of an ini-style file: its `markers` value, one marker per line; None where the file has no `section`."""

    def read(text: str) -> list[object] | None:
        parser = configparser.RawConfigParser(strict=False)
        try:
            parser.read_string(text)
        except configparser.Error:
            return None
        return list(parser.get(section, "markers", fallback="").splitlines()) if parser.has_section(section) else None

    return read


def _pytest_ini_markers(text: str) -> list[object] | None:
    """pytest takes a `pytest.ini` as its config whatever it holds, so it always has a table."""
    return _ini_markers("pytest")(text) or []


CONFIGS: dict[str, Callable[[str], list[object] | None]] = {
    "pytest.ini": _pytest_ini_markers,
    "pyproject.toml": _document_markers,
    "tox.ini": _ini_markers("pytest"),
    "setup.cfg": _ini_markers("tool:pytest"),
}


def config_files(test: str) -> Iterator[str]:
    """Each path a pytest config of the test module could be at, nearest directory first, in pytest's precedence."""
    for directory in PurePosixPath(test).parents:
        for name in CONFIGS:
            yield str(directory / name)


def registers(test: str, mark: str, read: Callable[[str], str | None]) -> bool:
    """Whether the pytest config of the test module registers `mark`, alone or before a `:` and its text. That config is
    the first of `config_files` that holds its pytest table (pytest's own `locate_config`); `read` gives a file's text,
    None where it holds nothing. A registration only a conftest hook or pytest's native table makes is not read."""
    for path in config_files(test):
        text = read(path)
        markers = None if text is None else CONFIGS[PurePosixPath(path).name](text)
        if markers is not None:
            return any(isinstance(entry, str) and entry.partition(":")[0].strip() == mark for entry in markers)
    return False


def imports_adapter_line(source: str | bytes) -> int | None:
    """The line of the module's `pytestmark` that names the `imports_adapter` mark; a module that does not parse has none."""
    if (IMPORTS_ADAPTER if isinstance(source, str) else IMPORTS_ADAPTER.encode()) not in source:
        return None
    try:
        return module_marks(ast.parse(source)).get(IMPORTS_ADAPTER)
    except (SyntaxError, ValueError):
        return None
