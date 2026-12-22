"""The one reader of the import statements of a Python module, as Python's own parser reads them."""

import ast
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass

from quality import python_aliases, ratchet
from quality.report import Unparsable


@dataclass(frozen=True)
class Import:
    """`import a.b as m, c`: the dotted names it imports and, for each, the alias it binds, None without one."""

    line: int
    names: tuple[str, ...]
    aliases: tuple[str | None, ...]


@dataclass(frozen=True)
class FromImport:
    """`from ..m import x as y, *`: the number of leading dots, the module (empty for `from . import x`), the imported
    names, `*` included, for each the alias it binds, None without one, and the line it stands on."""

    line: int
    level: int
    module: str
    names: tuple[str, ...]
    aliases: tuple[str | None, ...]
    name_lines: tuple[int, ...]


Statement = Import | FromImport
STAR = "*"


def import_statements(path: str, content: bytes) -> list[Statement]:
    """Every `import` and `from ... import` statement of the module, in a function or under `if TYPE_CHECKING:` too.

    A module Python cannot parse raises one of `ratchet.PARSE_ERRORS` as it came, for the caller to word."""
    return tree_statements(parsed(path, content))


def parsed(path: str, content: bytes) -> ast.Module:
    """The module as Python's parser reads it, for a caller that reads more than the imports of one tree."""
    return ast.parse(ratchet.python_text(content), filename=path)


def readable(path: str, content: bytes) -> ast.Module:
    """The module `parsed` makes; one Python cannot decode or parse, or one nested too deeply for the parser, is `Unparsable`."""
    try:
        return parsed(path, content)
    except RecursionError as error:
        raise too_deep(path) from error
    except ratchet.PARSE_ERRORS as error:
        raise Unparsable(f"{path} is {ratchet.FunctionSource.PYTHON.value} ({error})") from error


def too_deep(path: str) -> Unparsable:
    return Unparsable(f"{path} is {ratchet.FunctionSource.SCRIPT_TOO_DEEP.value}")


def tree_statements(tree: ast.Module) -> list[Statement]:
    """The statements `import_statements` gives, of a tree `parsed` made."""
    return [_statement(node) for node in ast.walk(tree) if isinstance(node, ast.Import | ast.ImportFrom)]


def _statement(node: ast.Import | ast.ImportFrom) -> Statement:
    names = tuple(alias.name for alias in node.names)
    aliases = tuple(alias.asname for alias in node.names)
    if isinstance(node, ast.Import):
        return Import(node.lineno, names, aliases)
    return FromImport(node.lineno, node.level, node.module or "", names, aliases, tuple(alias.lineno for alias in node.names))


def within(dotted: str, module: str) -> bool:
    """Whether the dotted name is `module` or lies inside it."""
    return dotted == module or dotted.startswith(f"{module}.")


def imported_names(statement: Statement) -> Iterator[str]:
    """The dotted names a statement imports: each name of an import and, of an absolute from-import, `module.name`, the
    module itself for `*`; a relative from-import gives none."""
    if isinstance(statement, Import):
        yield from statement.names
    elif statement.level == 0:
        for name in statement.names:
            yield statement.module if name == STAR else f"{statement.module}.{name}"


def from_module(statement: FromImport, package: list[str] | None) -> str | None:
    """The dotted module a from-import names, None for a relative one that leaves its package or lies outside one."""
    if not statement.level:
        return statement.module
    if package is None or statement.level - 1 > len(package):
        return None
    kept = package[: len(package) - (statement.level - 1)]
    return ".".join([*kept, *([statement.module] if statement.module else [])])


def from_targets(statement: FromImport, package: list[str] | None) -> Iterable[tuple[str, str, int]]:
    """Each imported name of a from-import: the local name it binds, the dotted name it stands for and its line."""
    module = from_module(statement, package)
    if module is not None:
        yield from _from_bound(statement, module)


def bound_names(statement: Statement) -> list[tuple[str, str]]:
    """Each local name a statement binds with the name it imports as written, the dots of a relative from-import kept."""
    if isinstance(statement, Import):
        return [(local, name) for local, name, _ in _import_bound(statement)]
    dots = "." * statement.level
    return [(local, dots + name) for local, name, _ in _from_bound(statement, statement.module)]


def bindings(statements: Sequence[Statement], package: list[str] | None) -> dict[str, str]:
    """The dotted name each local name an import binds stands for; one table for the whole file."""
    bound = {}
    for statement in statements:
        if isinstance(statement, Import):
            bound.update({local: target for local, _, target in _import_bound(statement)})
        else:
            bound.update({local: target for local, target, _ in from_targets(statement, package)})
    return bound


def _import_bound(statement: Import) -> Iterator[tuple[str, str, str]]:
    """Each name of an import with the local name it binds and what that stands for: the name when aliased, else its top package."""
    for name, alias in zip(statement.names, statement.aliases, strict=True):
        local = python_aliases.local_name(name, alias)
        yield local, name, name if alias else local


def _from_bound(statement: FromImport, module: str) -> Iterator[tuple[str, str, int]]:
    for name, alias, line in zip(statement.names, statement.aliases, statement.name_lines, strict=True):
        if name != STAR:
            yield python_aliases.local_name(name, alias), f"{module}.{name}" if module else name, line
