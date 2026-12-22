"""Python scopes read from syntax: the names a node binds, the nodes that belong to one scope and the names a statement loads
from outside every scope around the load."""

import ast
from collections.abc import Iterable, Iterator, Sequence

from quality import python_aliases

type Frame = ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda | ast.ClassDef | ast.ListComp | ast.SetComp | ast.GeneratorExp | ast.DictComp

_DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
_FRAMES = (*_DEFINITIONS, ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)

DUNDER_EDGE = "__"
PRIVATE_EDGE = "_"


def is_dunder(name: str) -> bool:
    """A name that begins and ends with two underscores."""
    return name.startswith(DUNDER_EDGE) and name.endswith(DUNDER_EDGE)


def is_private(name: str) -> bool:
    """A name that begins with an underscore, is longer than one character and is no dunder; every other name is public."""
    return name.startswith(PRIVATE_EDGE) and len(name) > len(PRIVATE_EDGE) and not is_dunder(name)


def bound_names(node: ast.AST) -> Iterator[str]:
    """The names a node binds, in any form: a target, walrus, `del`, import alias, `except` name, definition or match capture."""
    if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
        yield node.id
    elif isinstance(node, ast.alias):
        yield python_aliases.local_name(node.name, node.asname)
    elif isinstance(node, ast.MatchMapping) and node.rest is not None:
        yield node.rest
    elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.ExceptHandler | ast.MatchAs | ast.MatchStar) and node.name is not None:
        yield node.name


def assignments(body: list[ast.stmt]) -> Iterator[tuple[str, ast.expr, int]]:
    """The name, value and line of each plain or annotated assignment standing directly in a body, one per name target."""
    for statement in body:
        if isinstance(statement, ast.Assign):
            targets = statement.targets
        elif isinstance(statement, ast.AnnAssign) and statement.value is not None:
            targets = [statement.target]
        else:
            continue
        for target in targets:
            if isinstance(target, ast.Name):
                yield target.id, statement.value, statement.lineno


def dotted_name(node: ast.expr) -> str:
    """`a.b.c` for a chain of attributes on a name, else an empty string; walks the chain, so its depth costs no recursion."""
    names: list[str] = []
    while isinstance(node, ast.Attribute):
        names.append(node.attr)
        node = node.value
    return ".".join([node.id, *reversed(names)]) if isinstance(node, ast.Name) else ""


def scope_nodes(body: list[ast.stmt]) -> Iterator[ast.AST]:
    """Every node of a body's own scope: not the body of a function, class or lambda it defines, but its decorators, defaults
    and bases. A comprehension is no scope here, so that a walrus inside it binds in the body's scope as Python binds it."""
    yield from _split(body, _DEFINITIONS)[0]


def free_names(statement: ast.stmt) -> set[str]:
    """The names the statement loads that no function, lambda, class or comprehension around the load binds; what a nested
    scope binds hides only the loads inside it."""
    own, frames = _split([statement], _FRAMES)
    free = _loads(own)
    pending = [(frame, frozenset[str]()) for frame in frames]
    while pending:
        frame, shadowed = pending.pop()
        own, frames = _split(_inner(frame), _FRAMES)
        bound = {name for node in own for name in bound_names(node)} | _parameters(frame)
        free |= _loads(own) - shadowed - bound
        pending.extend((nested, shadowed if isinstance(frame, ast.ClassDef) else shadowed | bound) for nested in frames)
    return free


def _split(parts: Sequence[ast.AST], kinds: tuple[type[ast.AST], ...]) -> tuple[list[ast.AST], list[Frame]]:
    """The nodes of the parts that belong to their own scope, the nested scopes' nodes that the enclosing scope evaluates
    (decorators, defaults, annotations, bases, the first iterable) included, and the nested scopes of the given kinds; walks
    without recursion."""
    nodes: list[ast.AST] = []
    frames: list[Frame] = []
    pending: list[ast.AST] = list(parts)
    while pending:
        node = pending.pop()
        nodes.append(node)
        if isinstance(node, kinds):
            frames.append(node)
            pending.extend(_outer(node))
        else:
            pending.extend(ast.iter_child_nodes(node))
    return nodes, frames


def _outer(frame: Frame) -> list[ast.AST]:
    """The parts of a scope that the enclosing scope evaluates."""
    if isinstance(frame, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
        arguments = frame.args
        annotated = [] if isinstance(frame, ast.Lambda) else [frame.returns, *(argument.annotation for argument in _arguments(arguments))]
        decorators = [] if isinstance(frame, ast.Lambda) else frame.decorator_list
        return [part for part in (*decorators, *arguments.defaults, *arguments.kw_defaults, *annotated) if part is not None]
    if isinstance(frame, ast.ClassDef):
        return [*frame.decorator_list, *frame.bases, *frame.keywords]
    return [frame.generators[0].iter]


def _inner(frame: Frame) -> list[ast.AST]:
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


def _parameters(frame: Frame) -> set[str]:
    return {argument.arg for argument in _arguments(frame.args)} if isinstance(frame, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda) else set()


def _loads(nodes: Iterable[ast.AST]) -> set[str]:
    return {node.id for node in nodes if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)}
