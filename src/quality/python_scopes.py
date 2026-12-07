"""Python scopes read from syntax: the names a node binds and the nodes that belong to one scope."""

import ast
from collections.abc import Iterator


def bound_names(node: ast.AST) -> Iterator[str]:
    """The names a node binds, in any form: a target, walrus, `del`, import alias, `except` name, definition or match capture."""
    if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
        yield node.id
    elif isinstance(node, ast.alias):
        yield (node.asname or node.name).partition(".")[0]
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


def _inner_scope_children(node: ast.AST) -> list[ast.AST]:
    """The children of `node` that belong to a scope of its own: the body of a definition or a lambda."""
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
        return list(node.body)
    if isinstance(node, ast.Lambda):
        return [node.body]
    return []


def scope_nodes(body: list[ast.stmt]) -> Iterator[ast.AST]:
    """Every node of a body's own scope: not the body of a function, class or lambda it defines, but its decorators, defaults
    and bases; walks without recursion."""
    pending: list[ast.AST] = list(body)
    while pending:
        node = pending.pop()
        yield node
        inner = _inner_scope_children(node)
        held = {id(child) for child in inner}
        pending.extend(child for child in ast.iter_child_nodes(node) if id(child) not in held)
