"""The one reader of the import statements of a Python module, as Python's own parser reads them."""

import ast
from dataclasses import dataclass

from quality import ratchet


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


def import_statements(path: str, content: bytes) -> list[Statement]:
    """Every `import` and `from ... import` statement of the module, in a function or under `if TYPE_CHECKING:` too.

    A module Python cannot parse raises one of `ratchet.PARSE_ERRORS` as it came, for the caller to word."""
    return tree_statements(parsed(path, content))


def parsed(path: str, content: bytes) -> ast.Module:
    """The module as Python's parser reads it, for a caller that reads more than the imports of one tree."""
    return ast.parse(ratchet.python_text(content), filename=path)


def tree_statements(tree: ast.Module) -> list[Statement]:
    """The statements `import_statements` gives, of a tree `parsed` made."""
    return [_statement(node) for node in ast.walk(tree) if isinstance(node, ast.Import | ast.ImportFrom)]


def _statement(node: ast.Import | ast.ImportFrom) -> Statement:
    names = tuple(alias.name for alias in node.names)
    aliases = tuple(alias.asname for alias in node.names)
    if isinstance(node, ast.Import):
        return Import(node.lineno, names, aliases)
    return FromImport(node.lineno, node.level, node.module or "", names, aliases, tuple(alias.lineno for alias in node.names))
