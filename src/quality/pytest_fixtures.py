"""The fixtures a Python test module uses, read from syntax: which it names, which definition pytest picks for each, and
which import statements of its defining file each definition depends on. No repository code runs and pytest is not
imported, so a fixture only a run adds is not seen."""

import ast
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from functools import cached_property
from typing import NamedTuple

from quality.python_scopes import assignments, bound_names, dotted_name, free_names, scope_nodes

PLUGINS = "pytest_plugins"
FIXTURE = "fixture"
USEFIXTURES = "usefixtures"
PARAMETRIZE = "parametrize"
GETFIXTUREVALUE = "getfixturevalue"
PYTESTMARK = "pytestmark"
TEST_PREFIX = "test"
TEST_CLASS_PREFIX = "Test"
CONSTRUCTORS = frozenset({"__init__", "__new__"})

type Function = ast.FunctionDef | ast.AsyncFunctionDef


@dataclass(frozen=True)
class Fixture:
    """A fixture one file defines: its name, the fixture names its parameters, `usefixtures` and `getfixturevalue` ask for, whether
    it calls `getfixturevalue` with no string constant (`dynamic`), and the lines of the import statements of that file it depends on."""

    name: str
    path: str
    autouse: bool
    requests: frozenset[str]
    dynamic: bool
    imports: tuple[int, ...]


@dataclass(frozen=True, eq=False)
class Source:
    """A parsed Python file and the tracked path it was read from."""

    path: str
    tree: ast.Module

    @cached_property
    def fixtures(self) -> dict[str, Fixture]:
        """The fixtures the module level of the file defines, read once for every test module that sees the file."""
        return _defined(self, self.tree)


@dataclass(frozen=True)
class Usage:
    """A fixture a module uses, at the line where the module names it, None for an autouse fixture the module does not name,
    with the fixtures other files define that it needs, itself first and then each it asks for, transitively."""

    line: int | None
    fixtures: tuple[Fixture, ...]


def plugin_names(tree: ast.Module) -> list[str]:
    """The module names a module-level `pytest_plugins` of string constants lists."""
    names: list[str] = []
    for name, value, _ in assignments(tree.body):
        if name == PLUGINS:
            elements = value.elts if isinstance(value, ast.List | ast.Tuple) else [value]
            names.extend(element.value for element in elements if isinstance(element, ast.Constant) and isinstance(element.value, str))
    return names


def used_fixtures(module: Source, outward: Sequence[Source], plugins: Sequence[Source]) -> list[Usage]:
    """The fixtures `module` uses that another file defines, as pytest resolves each name for the module's tests: the
    fixtures of the test's class, which holds those of the base classes the module defines in method resolution order,
    first, then those of its enclosing classes, then the module's own, then each of `outward` (the conftests, nearest
    first), then `plugins`. A fixture that asks for its own name gets the next definition outward. A test uses the
    fixtures it names, every autouse fixture in scope, the fixtures its module's `pytestmark` names, and each fixture
    those ask for. Autouse fixtures and `pytestmark` apply to the scopes that hold a test, the module's own where none
    does, each resolved against its own layers. A direct `parametrize` argname replaces the fixture of that name in the whole
    closure of the test it marks. A used fixture that calls `getfixturevalue` with no string constant uses every string constant
    of the module that names a fixture."""
    own = module.fixtures
    outer = [source.fixtures for source in (*outward, *plugins)]
    everywhere = list(ast.walk(module.tree))
    marks = _module_marks(module.tree)
    marked = _requested(_walked(marks), [], everywhere)
    chosen = frozenset(constant[0] for constant in map(_constant, everywhere) if constant is not None)
    resolutions = _resolutions(module.tree)
    collected = _collected_tests(module.tree, resolutions, marks)
    scopes = _scopes(module.tree, resolutions, marks)
    testing = _testing_scopes(scopes, collected)
    usages: dict[tuple[Fixture, ...], int | None] = {}
    for scope in scopes:
        layers = [*(_inherited(module, resolution) for resolution in scope.classes), own, *outer]
        for replaced, named in _local_requests(scope, collected, everywhere).items():
            if id(scope) in testing:
                for name, line in _module_wide_requests(layers, marked).items():
                    named[name] = _earliest(named.get(name), line)
            for fixtures, line in _needed_by_name(layers, len(scope.classes) + 1, named, replaced, chosen):
                usages[fixtures] = _earliest(usages.get(fixtures), line)
    return [Usage(line, fixtures) for fixtures, line in usages.items()]


def _needed_by_name(
    layers: Sequence[dict[str, Fixture]], owned: int, named: dict[str, int | None], replaced: frozenset[str], chosen: frozenset[str]
) -> Iterator[tuple[tuple[Fixture, ...], int | None]]:
    """The fixtures each name of `named` that resolves from the layers needs, with the line that names it, in name order."""
    for name in sorted(named.keys() - replaced):
        found = _resolve(layers, name, 0)
        if found is not None and (fixtures := _needed(layers, owned, found, replaced, chosen)):
            yield fixtures, named[name]


class _Scope(NamedTuple):
    """The nodes whose fixture requests resolve against the same layers, and the classes that define fixtures around them,
    nearest first, each as its method resolution order over the classes the module defines."""

    classes: tuple[tuple[ast.ClassDef, ...], ...]
    nodes: list[ast.AST]


def _earliest(first: int | None, second: int | None) -> int | None:
    """The smaller of two lines, a missing line (`None`) never winning over a known one."""
    return min(filter(None, (first, second)), default=None)


def _testing_scopes(scopes: Sequence[_Scope], collected: Mapping[int, frozenset[str]]) -> set[int]:
    """The ids of the scopes that hold a collected test, the module's own scope where none does."""
    holding = {id(scope) for scope in scopes if any(id(node) in collected for node in scope.nodes)}
    return holding or {id(scopes[0])}


def _scopes(tree: ast.Module, resolutions: dict[ast.ClassDef, tuple[ast.ClassDef, ...]], skipped: Sequence[ast.stmt]) -> list[_Scope]:
    """The module's own nodes and, for each class that defines or inherits a fixture, the nodes inside it; `skipped`
    statements belong to none."""
    scopes = [_Scope((), [])]
    pending: list[tuple[ast.AST, _Scope]] = [(tree, scopes[0])]
    while pending:
        node, scope = pending.pop()
        if isinstance(node, ast.ClassDef) and any(_is_fixture(member) for owner in resolutions[node] for member in owner.body):
            scope = _Scope((resolutions[node], *scope.classes), [])
            scopes.append(scope)
        scope.nodes.append(node)
        pending.extend((child, scope) for child in ast.iter_child_nodes(node) if not any(child is statement for statement in skipped))
    return scopes


def _resolutions(tree: ast.Module) -> dict[ast.ClassDef, tuple[ast.ClassDef, ...]]:
    """Each class of the module with the classes it inherits from that the module defines, in method resolution order
    (C3 linearisation); a base the module does not define ends the walk."""
    named: dict[str, tuple[ast.ClassDef, ...]] = {}
    resolutions = {}
    for node in sorted((node for node in ast.walk(tree) if isinstance(node, ast.ClassDef)), key=lambda node: node.lineno):
        bases = [named[base.id] for base in node.bases if isinstance(base, ast.Name) and base.id in named]
        resolutions[node] = named[node.name] = (node, *_merged([*bases, tuple(resolution[0] for resolution in bases)]))
    return resolutions


def _merged(sequences: Sequence[tuple[ast.ClassDef, ...]]) -> list[ast.ClassDef]:
    """The C3 merge of `sequences`: repeatedly the first class that is in no sequence's tail. A hierarchy Python rejects as
    inconsistent takes the first class of the first sequence at a dead end."""
    pending = [list(sequence) for sequence in sequences if sequence]
    merged: list[ast.ClassDef] = []
    while pending:
        head = next((sequence[0] for sequence in pending if not any(sequence[0] in other[1:] for other in pending)), pending[0][0])
        merged.append(head)
        pending = [remaining for sequence in pending if (remaining := [owner for owner in sequence if owner is not head])]
    return merged


def _inherited(source: Source, resolution: Sequence[ast.ClassDef]) -> dict[str, Fixture]:
    """The fixtures a class gets: those of its bases in reverse resolution order, each overridden by the nearer, its own last."""
    return {name: fixture for owner in reversed(resolution) for name, fixture in _defined(source, owner).items()}


def _module_marks(tree: ast.Module) -> list[ast.stmt]:
    """The module-level statements that assign `pytestmark`, which marks every test of the module."""
    return [statement for statement in tree.body if any(name == PYTESTMARK for name, _, _ in assignments([statement]))]


def _collected_tests(tree: ast.Module, resolutions: dict[ast.ClassDef, tuple[ast.ClassDef, ...]], marks: Sequence[ast.stmt]) -> dict[int, frozenset[str]]:
    """The functions named `test…` that pytest collects, by id: those at the top level of the module and of a class named `Test…` that has
    no constructor, its own or one a base class the module defines has, and that no class pytest skips encloses. Each carries the
    fixture names a direct `parametrize` on it, on a class around it or in the module's `pytestmark` replaces."""
    collected: dict[int, frozenset[str]] = {}
    pending: list[tuple[ast.AST, frozenset[str]]] = [(tree, _replaced(marks))]
    while pending:
        node, replaced = pending.pop()
        if isinstance(node, ast.ClassDef):
            if not (node.name.startswith(TEST_CLASS_PREFIX) and not _constructors(resolutions[node])):
                continue
            replaced |= _replaced(node.decorator_list)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            if node.name.startswith(TEST_PREFIX):
                collected[id(node)] = replaced | _replaced(node.decorator_list)
            continue
        pending.extend((child, replaced) for child in ast.iter_child_nodes(node))
    return collected


def _replaced(nodes: Iterable[ast.AST]) -> frozenset[str]:
    """The argnames of the direct `parametrize` calls among `nodes`, which replace the fixtures of those names."""
    calls = (node for root in nodes for node in ast.walk(root) if isinstance(node, ast.Call) and _callee(node) == PARAMETRIZE and node.args)
    return frozenset(name for call in calls for name, _ in _argnames(call.args[0]) if not _is_indirect(call, name))


def _is_indirect(call: ast.Call, name: str) -> bool:
    """Whether `call`, a `parametrize`, takes the argname `name` from a fixture: `indirect=True`, or the name in its `indirect` list."""
    indirect = next((keyword.value for keyword in call.keywords if keyword.arg == "indirect"), None)
    if isinstance(indirect, ast.List | ast.Tuple):
        return any(constant is not None and constant[0] == name for constant in map(_constant, indirect.elts))
    return isinstance(indirect, ast.Constant) and indirect.value is True


def _constructors(resolution: Sequence[ast.ClassDef]) -> list[ast.stmt]:
    return [member for owner in resolution for member in owner.body if isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef) and member.name in CONSTRUCTORS]


def _local_requests(scope: _Scope, collected: Mapping[int, frozenset[str]], everywhere: Sequence[ast.AST]) -> dict[frozenset[str], dict[str, int | None]]:
    """The fixture names the parameters of a scope's collected test functions and the calls of its nodes outside its fixtures ask for,
    each with its first line, by the fixture names the tests replace: a test's own nodes belong to the group of its replaced names,
    the nodes of a test class outside its tests to the groups of the tests the class holds, the other nodes to every group; a
    fixture asks only when a used fixture reaches it."""
    tests = {node: collected[id(node)] for node in sorted((node for node in scope.nodes if id(node) in collected), key=lambda node: node.lineno)}
    owners = _owners(scope, tests)
    return {
        replaced: dict(_requested(
            [node for node in scope.nodes if replaced in owners.get(id(node), {replaced})],
            [test for test, owned in tests.items() if owned == replaced], everywhere,
        ))
        for replaced in dict.fromkeys(tests.values() or [frozenset()])
    }


def _owners(scope: _Scope, tests: Mapping[ast.AST, frozenset[str]]) -> dict[int, frozenset[frozenset[str]]]:
    """The groups of replaced names, by node id, that a node of a scope belongs to: those of the tests a test class holds for its
    nodes outside its tests, the group of its test for a test's own nodes, none for a fixture's; a node of no entry belongs to every group."""
    owners: dict[int, frozenset[frozenset[str]]] = {}
    for holder in (node for node in scope.nodes if isinstance(node, ast.ClassDef)):
        held = frozenset(tests[inner] for inner in ast.walk(holder) if inner in tests)
        owners.update((id(inner), held) for inner in ast.walk(holder) if held)
    owners.update((id(inner), frozenset({replaced})) for test, replaced in tests.items() for inner in ast.walk(test))
    owners.update((id(inner), frozenset()) for node in scope.nodes if _is_fixture(node) for inner in ast.walk(node))
    return owners


def _module_wide_requests(layers: Sequence[dict[str, Fixture]], marked: dict[str, int]) -> dict[str, int | None]:
    """The names every test of a scope uses: the autouse fixtures of its layers, with no line, and those the module's `pytestmark` names."""
    return {**{name: None for layer in layers for name, fixture in layer.items() if fixture.autouse}, **marked}


def _resolve(layers: Sequence[dict[str, Fixture]], name: str, start: int) -> tuple[int, Fixture] | None:
    """The nearest definition of `name` from layer `start` outward."""
    return next(((index, layer[name]) for index, layer in enumerate(layers) if index >= start and name in layer), None)


def _needed(layers: Sequence[dict[str, Fixture]], owned: int, first: tuple[int, Fixture], replaced: frozenset[str], chosen: frozenset[str]) -> tuple[Fixture, ...]:
    """The fixtures other files define among `first` and what it asks for, transitively, each once, with a name in `replaced`
    resolving to nothing and a dynamic fixture also asking for each name in `chosen`; the first `owned` layers are the module's
    own, whose definitions are walked and left out, since the module's own imports are judged anyway."""
    seen: dict[tuple[int, str], Fixture] = {}
    pending = [first]
    while pending:
        index, fixture = pending.pop()
        if (index, fixture.name) in seen:
            continue
        seen[(index, fixture.name)] = fixture
        for name in sorted((fixture.requests | chosen if fixture.dynamic else fixture.requests) - replaced):
            found = _resolve(layers, name, index + 1 if name == fixture.name else 0)
            if found is not None:
                pending.append(found)
    return tuple(fixture for (index, _), fixture in seen.items() if index >= owned)


def _defined(source: Source, owner: ast.Module | ast.ClassDef) -> dict[str, Fixture]:
    """The fixtures the body of `owner`, a module or a class of the file, defines by name, the last definition standing."""
    fixtures = {}
    bindings = _bindings(source.tree.body)
    for statement in owner.body:
        options = _fixture_options(statement) if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef) else None
        if options is not None:
            name, autouse = options
            closure = _closure(bindings, statement)
            walked = _walked(closure)
            requests = _requested(walked, [statement], walked)
            fixtures[name] = Fixture(name, source.path, autouse, frozenset(requests), _is_dynamic(walked), _import_lines(closure))
    return fixtures


def _is_fixture(node: ast.AST) -> bool:
    return isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and _fixture_options(node) is not None


def _fixture_options(function: Function) -> tuple[str, bool] | None:
    """The name a fixture function is requested by and whether it is autouse; None where it is no fixture."""
    for decorator in function.decorator_list:
        call = decorator if isinstance(decorator, ast.Call) else None
        if dotted_name(call.func if call else decorator).rpartition(".")[2] == FIXTURE:
            options = {keyword.arg: keyword.value for keyword in call.keywords} if call else {}
            renamed, autouse = options.get("name"), options.get("autouse")
            name = renamed.value if isinstance(renamed, ast.Constant) and isinstance(renamed.value, str) else function.name
            return name, isinstance(autouse, ast.Constant) and autouse.value is True
    return None


def _bindings(body: list[ast.stmt]) -> dict[str, list[ast.stmt]]:
    """Each name the module scope binds, with the statements of the body that bind it."""
    bindings: dict[str, list[ast.stmt]] = {}
    for statement in body:
        for name in {name for node in scope_nodes([statement]) for name in bound_names(node)}:
            bindings.setdefault(name, []).append(statement)
    return bindings


def _closure(bindings: dict[str, list[ast.stmt]], start: ast.stmt) -> list[ast.stmt]:
    """The statement and, at any depth, the module-level statements that bind a name it loads."""
    closure = {id(start): start}
    pending = [start]
    while pending:
        for name in free_names(pending.pop()):
            for statement in bindings.get(name, ()):
                if id(statement) not in closure:
                    closure[id(statement)] = statement
                    pending.append(statement)
    return list(closure.values())


def _import_lines(statements: Iterable[ast.stmt]) -> tuple[int, ...]:
    return tuple(sorted({node.lineno for statement in statements for node in ast.walk(statement) if isinstance(node, ast.Import | ast.ImportFrom)}))


def _walked(statements: Iterable[ast.AST]) -> list[ast.AST]:
    return [node for statement in statements for node in ast.walk(statement)]


def _requested(nodes: Sequence[ast.AST], functions: Sequence[Function], searched: Sequence[ast.AST]) -> dict[str, int]:
    """The fixture names `_asks` finds, each with its first line."""
    names: dict[str, int] = {}
    for name, line in _asks(nodes, functions, searched):
        names[name] = min(line, names.get(name, line))
    return names


def _asks(nodes: Sequence[ast.AST], functions: Sequence[Function], searched: Sequence[ast.AST]) -> Iterator[tuple[str, int]]:
    """The fixture names the parameters of `functions` that are not positional-only and have no default, and the calls among `nodes`
    ask for; where a `getfixturevalue` among `nodes` gets no string constant, every string constant among `searched`."""
    for function in functions:
        arguments = function.args
        positional = [*arguments.posonlyargs, *arguments.args]
        required = [argument for argument in positional[: len(positional) - len(arguments.defaults)] if argument not in arguments.posonlyargs]
        keyword_only = [argument for argument, default in zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True) if default is None]
        yield from ((argument.arg, argument.lineno) for argument in (*required, *keyword_only))
    for call in (node for node in nodes if isinstance(node, ast.Call)):
        yield from _call_asks(call)
    if _is_dynamic(nodes):
        yield from filter(None, map(_constant, searched))


def _is_dynamic(nodes: Sequence[ast.AST]) -> bool:
    """Whether a `getfixturevalue` among `nodes` gets no string constant."""
    return any(isinstance(node, ast.Call) and _callee(node) == GETFIXTUREVALUE and not (node.args and _constant(node.args[0])) for node in nodes)


def _callee(call: ast.Call) -> str:
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return call.func.id if isinstance(call.func, ast.Name) else ""


def _call_asks(call: ast.Call) -> Iterator[tuple[str, int]]:
    """The fixture names a `usefixtures`, indirect `parametrize` or `getfixturevalue` call names by a string constant."""
    callee = _callee(call)
    if callee == USEFIXTURES:
        yield from filter(None, map(_constant, call.args))
    elif callee == PARAMETRIZE and call.args:
        yield from (argname for argname in _argnames(call.args[0]) if _is_indirect(call, argname[0]))
    elif callee == GETFIXTUREVALUE and call.args:
        yield from filter(None, [_constant(call.args[0])])


def _argnames(node: ast.expr) -> Iterator[tuple[str, int]]:
    """The names a `parametrize` call's first argument lists: a comma-separated string, or a list or tuple of them."""
    for element in node.elts if isinstance(node, ast.List | ast.Tuple) else [node]:
        if (constant := _constant(element)) is not None:
            yield from ((name.strip(), constant[1]) for name in constant[0].split(","))


def _constant(node: ast.AST) -> tuple[str, int] | None:
    """The value and line of a string constant."""
    return (node.value, node.lineno) if isinstance(node, ast.Constant) and isinstance(node.value, str) else None
