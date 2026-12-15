"""The fixtures a Python test module uses, read from syntax: which it names, which definition pytest picks for each, and
which import statements of its defining file each definition depends on. No repository code runs and pytest is not
imported, so a fixture only a run adds is not seen."""

import ast
import copy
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
ASKING = frozenset({USEFIXTURES, PARAMETRIZE, GETFIXTUREVALUE})
LEAVES = (ast.Constant, ast.Name, ast.expr_context)
TEST_PREFIX = "test"
TEST_CLASS_PREFIX = "Test"
CONSTRUCTORS = frozenset({"__init__", "__new__"})

type Function = ast.FunctionDef | ast.AsyncFunctionDef


class DependedImport(NamedTuple):
    """An import statement of a fixture's defining file, by its line, with the names it binds that the fixture depends on."""

    line: int
    names: frozenset[str]


@dataclass(frozen=True)
class Fixture:
    """A fixture one file defines: its name, the fixture names its parameters, `usefixtures` and `getfixturevalue` ask for, whether
    it calls `getfixturevalue` with no string constant (`dynamic`), and the import statements of that file it depends on."""

    name: str
    path: str
    autouse: bool
    requests: frozenset[str]
    dynamic: bool
    imports: tuple[DependedImport, ...]


@dataclass(frozen=True, eq=False)
class Source:
    """A parsed Python file and the tracked path it was read from."""

    path: str
    tree: ast.Module

    @cached_property
    def fixtures(self) -> dict[str, Fixture]:
        """The fixtures the module level of the file defines, read once for every test module that sees the file."""
        return _defined(self, self.tree)

    @cached_property
    def bindings(self) -> dict[str, list[ast.stmt]]:
        """Each name the module level of the file binds, with the statements that bind it, read once for the fixtures of the file."""
        return _bindings(self.tree.body)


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
    marks = _module_marks(module.tree)
    found = _found(statement for statement in module.tree.body if not any(statement is mark for mark in marks))
    marking = _found(marks)
    strings = [*found.strings, *marking.strings]
    marked = _requested([call for call, _ in marking.calls], [], strings)
    chosen = frozenset(string.value for string in strings)
    resolutions = _resolutions(found.classes)
    collected = _collected_tests(module.tree, resolutions, marks)
    scopes = _scopes(found, resolutions, collected)
    testing = {scope.classes for scope in scopes if scope.tests} or {()}
    usages: dict[tuple[Fixture, ...], int | None] = {}
    for scope in scopes:
        layers = [*(_inherited(module, resolution) for resolution in scope.classes), own, *outer]
        wide = _module_wide_requests(layers, marked) if scope.classes in testing else {}
        for fixtures, line in _needed_by_group(layers, len(scope.classes) + 1, _local_requests(scope, collected, strings), wide, chosen):
            usages[fixtures] = _earliest(usages.get(fixtures), line)
    return [Usage(line, fixtures) for fixtures, line in usages.items()]


def _needed_by_group(
    layers: Sequence[dict[str, Fixture]], owned: int, requests: Mapping[frozenset[str], Mapping[str, int]], wide: Mapping[str, int | None], chosen: frozenset[str]
) -> Iterator[tuple[tuple[Fixture, ...], int | None]]:
    """The fixtures each group of replaced names of `requests` needs, with the names every test of the scope uses (`wide`) added to each."""
    for replaced, asked in requests.items():
        named: dict[str, int | None] = {**asked}
        for name, line in wide.items():
            named[name] = _earliest(named.get(name), line)
        yield from _needed_by_name(layers, owned, named, replaced, chosen)


def _needed_by_name(
    layers: Sequence[dict[str, Fixture]], owned: int, named: dict[str, int | None], replaced: frozenset[str], chosen: frozenset[str]
) -> Iterator[tuple[tuple[Fixture, ...], int | None]]:
    """The fixtures each name of `named` that resolves from the layers needs, with the line that names it, in name order."""
    for name in sorted(named.keys() - replaced):
        found = _resolve(layers, name, 0)
        if found is not None and (fixtures := _needed(layers, owned, found, replaced, chosen)):
            yield fixtures, named[name]


type Around = tuple[ast.ClassDef | Function, ...]


class _Scope(NamedTuple):
    """The requests that resolve against the same layers: the classes that define fixtures around them, nearest first, each as its
    method resolution order over the classes the module defines, and the calls that ask for fixtures and the collected tests that
    stand in them, each with the classes and functions around it inside the scope, outermost first."""

    classes: tuple[tuple[ast.ClassDef, ...], ...]
    calls: list[tuple[ast.Call, Around]]
    tests: list[tuple[Function, Around]]


class _Found(NamedTuple):
    """What one walk of statements finds: their classes, string constants, calls that ask for fixtures and functions named `test…`,
    the last two with the classes and functions around them, outermost first."""

    classes: list[ast.ClassDef]
    strings: list[ast.Constant]
    calls: list[tuple[ast.Call, Around]]
    tests: list[tuple[Function, Around]]


def _earliest(first: int | None, second: int | None) -> int | None:
    """The smaller of two lines, a missing line (`None`) never winning over a known one."""
    return min(filter(None, (first, second)), default=None)


def _found(statements: Iterable[ast.stmt]) -> _Found:
    """The classes, string constants, calls that ask for fixtures and functions named `test…` the statements hold, at any depth. The
    nodes inside one class or function are walked together, so that only a class or function carries what is around it."""
    found = _Found([], [], [], [])
    holders: list[tuple[list[ast.AST], Around]] = [(list(statements), ())]
    while holders:
        pending, around = holders.pop()
        while pending:
            node = pending.pop()
            if isinstance(node, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
                _record_definition(found, node, around)
                holders.append((list(ast.iter_child_nodes(node)), (*around, node)))
            else:
                pending.extend(_record_other(found, node, around))
    return found


def _record_definition(found: _Found, node: ast.ClassDef | Function, around: Around) -> None:
    """Adds a class, or a function named `test…`, to what `found` holds."""
    if isinstance(node, ast.ClassDef):
        found.classes.append(node)
    elif node.name.startswith(TEST_PREFIX):
        found.tests.append((node, around))


def _record_other(found: _Found, node: ast.AST, around: Around) -> list[ast.AST]:
    """Adds a string constant or a call that asks for a fixture to what `found` holds, and returns the nodes inside `node` still to walk."""
    if isinstance(node, LEAVES):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            found.strings.append(node)
        return []
    if isinstance(node, ast.Call) and _callee(node) in ASKING:
        found.calls.append((node, around))
    return list(ast.iter_child_nodes(node))


def _scopes(found: _Found, resolutions: dict[ast.ClassDef, tuple[ast.ClassDef, ...]], collected: Mapping[int, frozenset[str]]) -> list[_Scope]:
    """The module's own scope, first, and each scope of a class that defines or inherits a fixture, that holds a call that asks for a
    fixture or a collected test."""
    holding = {node: resolution for node, resolution in resolutions.items() if any(_is_fixture(member) for owner in resolution for member in owner.body)}
    scopes = {(): _Scope((), [], [])}
    for call, around in found.calls:
        classes, within = _placed(around, holding)
        scopes.setdefault(classes, _Scope(classes, [], [])).calls.append((call, within))
    for test, around in found.tests:
        if id(test) in collected:
            classes, within = _placed(around, holding)
            scopes.setdefault(classes, _Scope(classes, [], [])).tests.append((test, within))
    return list(scopes.values())


def _placed(around: Around, holding: Mapping[ast.ClassDef, tuple[ast.ClassDef, ...]]) -> tuple[tuple[tuple[ast.ClassDef, ...], ...], Around]:
    """The classes that define fixtures around a node, nearest first, as `_Scope` holds them, and the part of `around` inside the nearest."""
    roots = [index for index, enclosing in enumerate(around) if enclosing in holding]
    return tuple(holding[around[index]] for index in reversed(roots)), around[roots[-1] if roots else 0 :]


def _resolutions(classes: Iterable[ast.ClassDef]) -> dict[ast.ClassDef, tuple[ast.ClassDef, ...]]:
    """Each of the classes of a module with the classes it inherits from that the module defines, in method resolution order
    (C3 linearisation); a base the module does not define ends the walk."""
    named: dict[str, tuple[ast.ClassDef, ...]] = {}
    resolutions = {}
    for node in sorted(classes, key=lambda node: node.lineno):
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
    holders = [([tree], _replaced(marks))]
    while holders:
        pending, replaced = holders.pop()
        while pending:
            node = pending.pop()
            if isinstance(node, ast.ClassDef):
                if node.name.startswith(TEST_CLASS_PREFIX) and not _constructors(resolutions[node]):
                    holders.append((list(ast.iter_child_nodes(node)), replaced | _replaced(node.decorator_list)))
            else:
                pending.extend(_collect_test(collected, node, replaced))
    return collected


def _collect_test(collected: dict[int, frozenset[str]], node: ast.AST, replaced: frozenset[str]) -> list[ast.AST]:
    """Adds a function named `test…` to `collected` with the fixture names it replaces, and returns the nodes inside `node` still to walk."""
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
        if node.name.startswith(TEST_PREFIX):
            collected[id(node)] = replaced | _replaced(node.decorator_list)
        return []
    return [] if isinstance(node, LEAVES) else list(ast.iter_child_nodes(node))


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


def _local_requests(scope: _Scope, collected: Mapping[int, frozenset[str]], strings: Sequence[ast.Constant]) -> dict[frozenset[str], dict[str, int]]:
    """The fixture names the parameters of a scope's collected test functions and its calls ask for, each with its first line, by the
    fixture names the tests replace: a call inside a test belongs to the group of its replaced names, one inside a class outside its
    tests to the groups of the tests the class holds, any other to every group; a call inside a fixture asks only when a used fixture
    reaches it."""
    tests = sorted(scope.tests, key=lambda located: located[0].lineno)
    held = _held(tests, collected)
    groups = dict.fromkeys(collected[id(test)] for test, _ in tests) or {frozenset(): None}
    calls: dict[frozenset[str], list[ast.Call]] = {replaced: [] for replaced in groups}
    for call, within in scope.calls:
        for replaced in groups if (owners := _owners(within, collected, held)) is None else owners:
            calls[replaced].append(call)
    return {replaced: _requested(calls[replaced], [test for test, _ in tests if collected[id(test)] == replaced], strings) for replaced in groups}


def _held(tests: Sequence[tuple[Function, Around]], collected: Mapping[int, frozenset[str]]) -> dict[ast.AST, set[frozenset[str]]]:
    """The groups of replaced names of the tests inside each class around them; a collected test has only classes around it."""
    held: dict[ast.AST, set[frozenset[str]]] = {}
    for test, within in tests:
        for holder in within:
            held.setdefault(holder, set()).add(collected[id(test)])
    return held


def _owners(within: Around, collected: Mapping[int, frozenset[str]], held: Mapping[ast.AST, set[frozenset[str]]]) -> set[frozenset[str]] | None:
    """The groups of replaced names a call inside `within` belongs to: none inside a fixture, that of its test inside a collected test,
    those of the tests a class holds inside the nearest class that holds some, and None, every group, elsewhere."""
    functions = [enclosing for enclosing in within if isinstance(enclosing, ast.FunctionDef | ast.AsyncFunctionDef)]
    if any(_is_fixture(function) for function in functions):
        return set()
    test = next((function for function in functions if id(function) in collected), None)
    if test is not None:
        return {collected[id(test)]}
    return next((held[holder] for holder in reversed(within) if holder in held), None)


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
    for statement in owner.body:
        options = _fixture_options(statement) if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef) else None
        if options is not None:
            name, autouse = options
            closure = _closure(source.bindings, statement)
            walked = _walked(closure)
            requests = _requested(walked, [statement], walked)
            fixtures[name] = Fixture(name, source.path, autouse, frozenset(requests), _is_dynamic(walked), _depended_imports(closure))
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
    """Each name the module scope binds, with the statements that bind it: one under a block is its own statement, so that a
    fixture naming one import of a `TYPE_CHECKING` block depends on that import and on no other of the block."""
    bindings: dict[str, list[ast.stmt]] = {}
    for statement in _plain_statements(body):
        for name in {name for node in scope_nodes([statement]) for name in bound_names(node)}:
            bindings.setdefault(name, []).append(statement)
    return bindings


def _plain_statements(body: list[ast.stmt]) -> Iterator[ast.stmt]:
    """The statements of a body, those a block holds in place of the block, which every block but a `try` keeps as its header
    that binds its targets, captures and walrus names; walks without recursion."""
    pending = list(reversed(body))
    while pending:
        statement = pending.pop()
        blocks = _blocks(statement)
        if blocks is None:
            yield statement
            continue
        if not isinstance(statement, ast.Try | ast.TryStar):
            yield _header(statement)
        pending.extend(reversed([inner for block in blocks for inner in block]))


def _blocks(statement: ast.stmt) -> list[list[ast.stmt]] | None:
    """The statement lists a block statement holds; None for a statement that is no block."""
    if isinstance(statement, ast.If | ast.For | ast.AsyncFor | ast.While):
        return [statement.body, statement.orelse]
    if isinstance(statement, ast.With | ast.AsyncWith):
        return [statement.body]
    if isinstance(statement, ast.Try | ast.TryStar):
        return [statement.body, *(handler.body for handler in statement.handlers), statement.orelse, statement.finalbody]
    if isinstance(statement, ast.Match):
        return [case.body for case in statement.cases]
    return None


def _header(statement: ast.If | ast.While | ast.With | ast.AsyncWith | ast.For | ast.AsyncFor | ast.Match) -> ast.stmt:
    """A copy of the block without the statements it holds: what it evaluates and the names it binds itself."""
    header = copy.copy(statement)
    if isinstance(header, ast.Match):
        header.cases = [ast.match_case(pattern=case.pattern, guard=case.guard, body=[]) for case in header.cases]
    else:
        header.body = []
        if not isinstance(header, ast.With | ast.AsyncWith):
            header.orelse = []
    return header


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


def _depended_imports(closure: Sequence[ast.stmt]) -> tuple[DependedImport, ...]:
    """The import statements the closure holds, each with the names it binds that the closure loads; an import inside a function or
    class of the closure is the fixture's own code and counts with every name it binds."""
    loaded = set().union(*(free_names(statement) for statement in closure))
    depended: dict[int, set[str]] = {}
    for statement in closure:
        for node in ast.walk(statement):
            if isinstance(node, ast.Import | ast.ImportFrom):
                bound = {name for alias in node.names for name in bound_names(alias)}
                depended.setdefault(node.lineno, set()).update(bound & loaded if node is statement else bound)
    return tuple(DependedImport(line, frozenset(names)) for line, names in sorted(depended.items()))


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
