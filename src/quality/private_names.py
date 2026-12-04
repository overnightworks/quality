"""The private-name rule: the private names of a repository's modules that another module reaches.

A reach is a dotted name whose longest prefix naming a module of the repository is followed by a private component.
The rule reads it in a from-import, in an attribute of an imported module, in a string that is a dotted name and in a
call that names an imported module and a private name beside it.
"""

import ast
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath

from quality import layout, python_imports, python_scopes, ratchet
from quality.report import Finding, FindingEvent, RuleResult, Unparsable
from quality.rules import Rule

# The halves the rule judges, read when it runs.
JUDGED_HALVES = frozenset({ratchet.Area.PRODUCTION})
FIX = "make it public at its owner, move the code that needs it into its owner, or test through the owner's public names"
DUNDER_EDGE = "__"
PRIVATE_EDGE = "_"
STAR = "*"


@dataclass(frozen=True, order=True)
class _Reach:
    line: int
    name: str
    module: str


def check_private_names(modes: Mapping[str, str], contents: Mapping[str, bytes]) -> RuleResult:
    """The reaches of every file of `contents` that lies in a judged half, which `modes` (the index) places among the
    modules of its repository. A file Python cannot parse is `Unparsable`. Findings are sorted by path and line; the
    extent counts the judged files."""
    names = layout.module_names(modes)
    modules = frozenset(prefix for name in names.values() for prefix in _prefixes(name))
    judged = sorted(path for path in contents if ratchet.area_of(path) in JUDGED_HALVES)
    findings = [
        _finding(path, reach)
        for path in judged
        for reach in _file_reaches(path, contents[path], modules, names.get(path))
    ]
    return RuleResult(findings, len(judged), False)


def _prefixes(dotted: str) -> list[str]:
    parts = dotted.split(".")
    return [".".join(parts[:end]) for end in range(1, len(parts) + 1)]


def _finding(path: str, reach: _Reach) -> Finding:
    return Finding(Rule.PRIVATE_NAME, path, reach.line, f"{reach.name} from {reach.module}", FIX, event=FindingEvent.PRIVATE_NAME)


def _is_private(name: str) -> bool:
    """A name that begins with an underscore, is longer than one character and is no dunder."""
    dunder = name.startswith(DUNDER_EDGE) and name.endswith(DUNDER_EDGE)
    return name.startswith(PRIVATE_EDGE) and len(name) > len(PRIVATE_EDGE) and not dunder


def _reach_of(modules: frozenset[str], dotted: str) -> tuple[str, str] | None:
    """The module and the private name of a dotted name: the component after its longest prefix that is a module of the
    repository, when that component is private."""
    parts = dotted.split(".")
    for end in range(len(parts) - 1, 0, -1):
        module = ".".join(parts[:end])
        if module in modules:
            return (module, parts[end]) if _is_private(parts[end]) and f"{module}.{parts[end]}" not in modules else None
    return None


def _file_reaches(path: str, content: bytes, modules: frozenset[str], own: str | None) -> list[_Reach]:
    try:
        tree = python_imports.parsed(path, content)
    except ratchet.PARSE_ERRORS as error:
        raise Unparsable(f"{path} is not valid Python ({error})") from error
    statements = python_imports.tree_statements(tree)
    package = _package(path, own)
    bindings = _bindings(statements, package)
    reaches = {*_import_reaches(statements, package, modules), *_node_reaches(tree, modules, bindings)}
    first: dict[tuple[int, str], _Reach] = {}
    for reach in sorted(reach for reach in reaches if reach.module != own):
        first.setdefault((reach.line, reach.name), reach)
    return list(first.values())


def _package(path: str, own: str | None) -> list[str] | None:
    """The package the relative imports of a file resolve against, None for a file outside every package."""
    if own is None:
        return None
    parts = own.split(".")
    return parts if PurePosixPath(path).name == layout.INIT_FILE else parts[:-1]


def _from_module(statement: python_imports.FromImport, package: list[str] | None) -> str | None:
    """The dotted module a from-import names, None for a relative one that leaves its package or lies outside one."""
    if not statement.level:
        return statement.module
    if package is None or statement.level - 1 > len(package):
        return None
    kept = package[: len(package) - (statement.level - 1)]
    return ".".join([*kept, *([statement.module] if statement.module else [])])


def _from_targets(statement: python_imports.FromImport, package: list[str] | None) -> Iterable[tuple[str, str | None, str, int]]:
    """Each imported name of a from-import with its alias, the dotted name it stands for and its line."""
    module = _from_module(statement, package)
    if module is None:
        return
    for name, alias, line in zip(statement.names, statement.aliases, statement.name_lines, strict=True):
        if name != STAR:
            yield name, alias, f"{module}.{name}" if module else name, line


def _bindings(statements: Sequence[python_imports.Statement], package: list[str] | None) -> dict[str, str]:
    """The dotted name each local name an import binds stands for; one table for the whole file."""
    bound = {}
    for statement in statements:
        if isinstance(statement, python_imports.Import):
            for name, alias in zip(statement.names, statement.aliases, strict=True):
                top = name.partition(".")[0]
                bound[alias or top] = name if alias else top
        else:
            bound.update({alias or name: target for name, alias, target, _ in _from_targets(statement, package)})
    return bound


def _import_reaches(
    statements: Sequence[python_imports.Statement], package: list[str] | None, modules: frozenset[str]
) -> Iterable[_Reach]:
    for statement in statements:
        if isinstance(statement, python_imports.FromImport):
            for _, _, target, line in _from_targets(statement, package):
                if reach := _reach_of(modules, target):
                    yield _Reach(line, reach[1], reach[0])


def _resolved(node: ast.expr, modules: frozenset[str], bindings: Mapping[str, str]) -> str | None:
    """The dotted name an expression stands for when it is a chain from a name that an import binds to a module."""
    head, _, attributes = python_scopes.dotted_name(node).partition(".")
    if bindings.get(head) not in modules:
        return None
    return ".".join(filter(None, [bindings[head], attributes]))


def _is_dotted_name(text: str) -> bool:
    return "." in text and all(part.isidentifier() for part in text.split("."))


def _ends_at_reach(modules: frozenset[str], dotted: str) -> bool:
    """Whether the private component of a dotted name's reach is its last, so the attribute that spells it stands on the
    line of the name."""
    reach = _reach_of(modules, dotted)
    return reach is not None and dotted == f"{reach[0]}.{reach[1]}"


def _node_reaches(tree: ast.Module, modules: frozenset[str], bindings: Mapping[str, str]) -> Iterable[_Reach]:
    """The reaches an attribute chain, a dotted string or a call beside a module holds."""
    for node in ast.walk(tree):
        named = _named_by(node, modules, bindings)
        if named is not None and (reach := _reach_of(modules, named[1])):
            yield _Reach(named[0], reach[1], reach[0])


def _named_by(node: ast.AST, modules: frozenset[str], bindings: Mapping[str, str]) -> tuple[int, str] | None:
    """The line and dotted name `node` reaches for: the attribute that is the private component of a chain, a string
    that is a dotted name or the pair a call names, its module with the string beside it."""
    if isinstance(node, ast.Attribute):
        dotted = _resolved(node, modules, bindings)
        return (node.end_lineno or node.lineno, dotted) if dotted is not None and _ends_at_reach(modules, dotted) else None
    if isinstance(node, ast.Constant) and isinstance(node.value, str) and _is_dotted_name(node.value):
        return node.lineno, node.value
    if isinstance(node, ast.Call) and len(node.args) >= 2:
        module, name = _resolved(node.args[0], modules, bindings), node.args[1]
        if module in modules and isinstance(name, ast.Constant) and isinstance(name.value, str) and name.value.isidentifier():
            return name.lineno, f"{module}.{name.value}"
    return None
