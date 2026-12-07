"""The fixtures a Python test module uses, read from syntax: which it names, which definition pytest picks for each, and
which import statements of its defining file each definition depends on. No repository code runs and pytest is not
imported, so a fixture only a run adds is not seen."""

import ast
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from typing import NamedTuple

from quality.python_scopes import assignments, bound_names, dotted_name, scope_nodes

PLUGINS = "pytest_plugins"
FIXTURE = "fixture"
USEFIXTURES = "usefixtures"
PARAMETRIZE = "parametrize"
GETFIXTUREVALUE = "getfixturevalue"

type Function = ast.FunctionDef | ast.AsyncFunctionDef


class Source(NamedTuple):
    """A parsed Python file and the tracked path it was read from."""

    path: str
    tree: ast.Module


@dataclass(frozen=True)
class Fixture:
    """A fixture one file defines: its name, the fixture names its parameters, `usefixtures` and `getfixturevalue` ask for,
    and the lines of the import statements of that file the fixture depends on."""

    name: str
    path: str
    autouse: bool
    requests: frozenset[str]
    imports: tuple[int, ...]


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
    fixtures of the test's class first, then the module's own, then each of `outward` (the conftests, nearest first), then
    `plugins`. A fixture that asks for its own name gets the next definition outward. A test uses the fixtures it names,
    every autouse fixture in scope, and each fixture those ask for."""
    own = _defined(module, module.tree)
    outer = [_defined(source, source.tree) for source in (*outward, *plugins)]
    usages: dict[tuple[Fixture, ...], int | None] = {}
    for scope in _scopes(module.tree):
        layers = [*(_defined(module, owner) for owner in scope.classes), own, *outer]
        named = _requested(scope.nodes, [node for node in scope.nodes if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)])
        autouse = {name for layer in layers for name, fixture in layer.items() if fixture.autouse}
        for name in sorted(named.keys() | autouse):
            found = _resolve(layers, name, 0)
            if found is not None and (fixtures := _needed(layers, len(scope.classes) + 1, found)):
                usages[fixtures] = min((line for line in (usages.get(fixtures), named.get(name)) if line is not None), default=None)
    return [Usage(line, fixtures) for fixtures, line in usages.items()]


class _Scope(NamedTuple):
    """The nodes whose fixture requests resolve against the same layers, and the classes that define fixtures around them,
    nearest first."""

    classes: tuple[ast.ClassDef, ...]
    nodes: list[ast.AST]


def _scopes(tree: ast.Module) -> list[_Scope]:
    """The module's own nodes and, for each class that defines a fixture, the nodes inside it."""
    scopes = [_Scope((), [])]
    pending: list[tuple[ast.AST, _Scope]] = [(tree, scopes[0])]
    while pending:
        node, scope = pending.pop()
        if isinstance(node, ast.ClassDef) and any(_is_fixture(member) for member in node.body):
            scope = _Scope((node, *scope.classes), [])
            scopes.append(scope)
        scope.nodes.append(node)
        pending.extend((child, scope) for child in ast.iter_child_nodes(node))
    return scopes


def _resolve(layers: Sequence[dict[str, Fixture]], name: str, start: int) -> tuple[int, Fixture] | None:
    """The nearest definition of `name` from layer `start` outward."""
    return next(((index, layer[name]) for index, layer in enumerate(layers) if index >= start and name in layer), None)


def _needed(layers: Sequence[dict[str, Fixture]], owned: int, first: tuple[int, Fixture]) -> tuple[Fixture, ...]:
    """The fixtures other files define among `first` and what it asks for, transitively, each once; the first `owned` layers
    are the module's own, whose definitions are walked and left out, since the module's own imports are judged anyway."""
    seen: dict[tuple[int, str], Fixture] = {}
    pending = [first]
    while pending:
        index, fixture = pending.pop()
        if (index, fixture.name) in seen:
            continue
        seen[(index, fixture.name)] = fixture
        for name in sorted(fixture.requests):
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
            requests = _requested(_walked(closure), [statement])
            fixtures[name] = Fixture(name, source.path, autouse, frozenset(requests), _import_lines(closure))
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
        for name in _free_names(pending.pop()):
            for statement in bindings.get(name, ()):
                if id(statement) not in closure:
                    closure[id(statement)] = statement
                    pending.append(statement)
    return list(closure.values())


type _Frame = ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda | ast.ClassDef | ast.ListComp | ast.SetComp | ast.GeneratorExp | ast.DictComp

_FRAMES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef, ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)


def _free_names(statement: ast.stmt) -> set[str]:
    """The names the statement loads that no function, lambda, class or comprehension around the load binds; what a nested
    scope binds hides only the loads inside it."""
    own, frames = _own_nodes([statement])
    free = _loads(own)
    pending = [(frame, frozenset[str]()) for frame in frames]
    while pending:
        frame, shadowed = pending.pop()
        own, frames = _own_nodes(_inner(frame))
        bound = {name for node in own for name in bound_names(node)} | _parameters(frame)
        free |= _loads(own) - shadowed - bound
        pending.extend((nested, shadowed if isinstance(frame, ast.ClassDef) else shadowed | bound) for nested in frames)
    return free


def _own_nodes(parts: list[ast.AST]) -> tuple[list[ast.AST], list[_Frame]]:
    """The nodes of the parts that belong to their own scope, the nested scopes' nodes that the enclosing scope evaluates
    (decorators, defaults, annotations, bases, the first iterable) included, and the nested scopes."""
    nodes: list[ast.AST] = []
    frames: list[_Frame] = []
    pending = list(parts)
    while pending:
        node = pending.pop()
        nodes.append(node)
        if isinstance(node, _FRAMES):
            frames.append(node)
            pending.extend(_outer(node))
        else:
            pending.extend(ast.iter_child_nodes(node))
    return nodes, frames


def _outer(frame: _Frame) -> list[ast.AST]:
    """The parts of a scope that the enclosing scope evaluates."""
    if isinstance(frame, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
        arguments = frame.args
        annotated = [] if isinstance(frame, ast.Lambda) else [frame.returns, *(argument.annotation for argument in _arguments(arguments))]
        decorators = [] if isinstance(frame, ast.Lambda) else frame.decorator_list
        return [part for part in (*decorators, *arguments.defaults, *arguments.kw_defaults, *annotated) if part is not None]
    if isinstance(frame, ast.ClassDef):
        return [*frame.decorator_list, *frame.bases, *frame.keywords]
    return [frame.generators[0].iter]


def _inner(frame: _Frame) -> list[ast.AST]:
    """The parts of a scope that it evaluates itself."""
    if isinstance(frame, ast.Lambda):
        return [frame.body]
    if isinstance(frame, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
        return list(frame.body)
    first, *rest = frame.generators
    elements = [frame.key, frame.value] if isinstance(frame, ast.DictComp) else [frame.elt]
    return [*elements, first.target, *first.ifs, *rest]


def _arguments(arguments: ast.arguments) -> list[ast.arg]:
    return [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs, *filter(None, (arguments.vararg, arguments.kwarg))]


def _parameters(frame: _Frame) -> set[str]:
    return {argument.arg for argument in _arguments(frame.args)} if isinstance(frame, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda) else set()


def _loads(nodes: Iterable[ast.AST]) -> set[str]:
    return {node.id for node in nodes if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)}


def _import_lines(statements: Iterable[ast.stmt]) -> tuple[int, ...]:
    return tuple(sorted({node.lineno for statement in statements for node in ast.walk(statement) if isinstance(node, ast.Import | ast.ImportFrom)}))


def _walked(statements: Iterable[ast.AST]) -> list[ast.AST]:
    return [node for statement in statements for node in ast.walk(statement)]


def _requested(nodes: Sequence[ast.AST], functions: Iterable[Function]) -> dict[str, int]:
    """The fixture names `_asks` finds, each with its first line."""
    names: dict[str, int] = {}
    for name, line in _asks(nodes, functions):
        names[name] = min(line, names.get(name, line))
    return names


def _asks(nodes: Sequence[ast.AST], functions: Iterable[Function]) -> Iterator[tuple[str, int]]:
    """The fixture names the parameters of `functions` and the calls among `nodes` ask for; where a `getfixturevalue`
    gets no string constant, every string constant of the nodes."""
    for function in functions:
        arguments = function.args
        for argument in (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs):
            yield argument.arg, argument.lineno
    calls = [node for node in nodes if isinstance(node, ast.Call)]
    for call in calls:
        yield from _call_asks(call)
    if any(_callee(call) == GETFIXTUREVALUE and not (call.args and _constant(call.args[0])) for call in calls):
        yield from filter(None, map(_constant, nodes))


def _callee(call: ast.Call) -> str:
    return call.func.attr if isinstance(call.func, ast.Attribute) else call.func.id if isinstance(call.func, ast.Name) else ""


def _call_asks(call: ast.Call) -> Iterator[tuple[str, int]]:
    """The fixture names a `usefixtures`, `parametrize` or `getfixturevalue` call names by a string constant."""
    callee = _callee(call)
    if callee == USEFIXTURES:
        yield from filter(None, map(_constant, call.args))
    elif callee == PARAMETRIZE and call.args:
        yield from _argnames(call.args[0])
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
