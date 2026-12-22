"""Keeps the submodules of an external package that a contract names, which grimp squashes.

grimp reduces an external package to its top-level name, so an import of `agents.calling` and one of `agents.turn`
are the same edge into `agents`. The tracked import statements say which submodule each edge reached; this module
puts the edges back at the longest name the contract names, and at the package for every other import.
"""

from collections.abc import Iterable, Iterator, Mapping, Sequence

import grimp
from importlinter.contracts.forbidden import ForbiddenContract
from importlinter.contracts.protected import ProtectedContract
from importlinter.domain.contract import Contract
from importlinter.domain.imports import Module

from quality.python_imports import Import, Statement


class SubmoduleForbiddenContract(ForbiddenContract):
    """A forbidden contract that may forbid a submodule of an external package: import-linter refuses one, and the
    copy of the graph that `refine` makes holds it as a node."""

    def _validate_external_forbidden_modules(self, external_forbidden_modules: Iterable[Module]) -> None:
        if self._graph_was_built_with_externals():
            external_forbidden_modules = [module for module in external_forbidden_modules if module.root_package_name == module.name]
        super()._validate_external_forbidden_modules(external_forbidden_modules)


def named_submodules(contract: Contract, roots: Iterable[str]) -> dict[str, frozenset[str]]:
    """The plain dotted submodules each external package is named with by a forbidden or protected contract: on the
    imported side of an ignore line, in `forbidden_modules` and in `protected_modules`; a package that is a root
    package, a bare package name and a wildcard name none."""
    internal = frozenset(roots)
    named: dict[str, set[str]] = {}
    for name in _named_expressions(contract):
        package = name.partition(".")[0]
        if "." in name and "*" not in name and package not in internal:
            named.setdefault(package, set()).add(name)
    return {package: frozenset(names) for package, names in named.items()}


def unjudgeable_wildcards(contract: Contract, roots: Iterable[str]) -> list[str]:
    """The dotted wildcards of `forbidden_modules` and `protected_modules` whose first segment is no root package: grimp
    holds an external package as one node, so such a wildcard matches none of its submodules."""
    internal = frozenset(roots)
    return sorted({name for name in _listed_expressions(contract)
                   if "." in name and "*" in name and name.partition(".")[0] not in internal})


def _named_expressions(contract: Contract) -> Iterator[str]:
    if not isinstance(contract, ForbiddenContract | ProtectedContract):
        return
    for ignore in contract.ignore_imports or ():
        yield ignore.imported.expression
    yield from _listed_expressions(contract)


def _listed_expressions(contract: Contract) -> Iterator[str]:
    """The expressions of `forbidden_modules` or `protected_modules`; a contract of another type has neither."""
    if isinstance(contract, ForbiddenContract):
        modules = contract.forbidden_modules
    elif isinstance(contract, ProtectedContract):
        modules = contract.protected_modules
    else:
        return
    for module in modules:
        yield module.expression


def refine(graph: grimp.ImportGraph, package: str, names: frozenset[str], statements: Mapping[str, Sequence[Statement]]) -> None:
    """Replaces the squashed `package` of this graph copy, absent when nothing imports it, by one whose imports are
    held at a name of `names`, or at the package, and which holds every name of `names` as a node; `statements` holds
    the tracked statements of every module that imports the package."""
    reported = {importer: graph.get_import_details(importer=importer, imported=package) for importer in statements}
    if package in graph.modules:
        graph.remove_module(package)
    graph.add_module(package)
    for name in names:
        graph.add_module(name)
    for importer, details in reported.items():
        for detail in details:
            for held in _held_names(statements[importer], detail["line_number"], package, names):
                graph.add_import(importer=importer, imported=held, line_number=detail["line_number"],
                                 line_contents=detail["line_contents"], is_lazy=detail["is_lazy"])


def _held_names(statements: Sequence[Statement], line: int, package: str, names: frozenset[str]) -> list[str]:
    """Where every import of the package at `line` is held; the package itself when no statement there names it."""
    imported = [name for statement in statements if statement.line == line
                for name in _imported_names(statement) if name == package or name.startswith(f"{package}.")]
    return list(dict.fromkeys(_held(name, package, names) for name in imported)) or [package]


def _imported_names(statement: Statement) -> Iterator[str]:
    if isinstance(statement, Import):
        yield from statement.names
    elif statement.level == 0:
        for name in statement.names:
            yield statement.module if name == "*" else f"{statement.module}.{name}"


def _held(name: str, package: str, names: frozenset[str]) -> str:
    prefixes = [candidate for candidate in names if name == candidate or name.startswith(f"{candidate}.")]
    return max(prefixes, key=len, default=package)
