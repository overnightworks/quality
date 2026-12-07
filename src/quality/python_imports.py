"""The one reader of the import statements of a Python module, as Python's own parser reads them."""

import ast
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from quality import ratchet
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


def from_module(statement: FromImport, package: list[str] | None) -> str | None:
    """The dotted module a from-import names, None for a relative one that leaves its package or lies outside one."""
    if not statement.level:
        return statement.module
    if package is None or statement.level - 1 > len(package):
        return None
    kept = package[: len(package) - (statement.level - 1)]
    return ".".join([*kept, *([statement.module] if statement.module else [])])


def from_targets(statement: FromImport, package: list[str] | None) -> Iterable[tuple[str, str | None, str, int]]:
    """Each imported name of a from-import with its alias, the dotted name it stands for and its line."""
    module = from_module(statement, package)
    if module is None:
        return
    for name, alias, line in zip(statement.names, statement.aliases, statement.name_lines, strict=True):
        if name != STAR:
            yield name, alias, f"{module}.{name}" if module else name, line


def bindings(statements: Sequence[Statement], package: list[str] | None) -> dict[str, str]:
    """The dotted name each local name an import binds stands for; one table for the whole file."""
    bound = {}
    for statement in statements:
        if isinstance(statement, Import):
            for name, alias in zip(statement.names, statement.aliases, strict=True):
                top = name.partition(".")[0]
                bound[alias or top] = name if alias else top
        else:
            bound.update({alias or name: target for name, alias, target, _ in from_targets(statement, package)})
    return bound
