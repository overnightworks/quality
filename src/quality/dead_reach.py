"""The reaches of the dead-code rule: the names Python, a framework or a declared entry point reads that no production line
calls. One walk of each production tree finds every definition vulture can report; one table of cases says which of them
a reach clears."""

import ast
import builtins
from collections.abc import Callable, Collection, Iterator, Mapping
from dataclasses import dataclass
from enum import Enum, StrEnum, auto
from functools import cached_property

from quality import layout, naming, python_aliases, python_imports, python_scopes

SELF_NAMES = ("self", "cls")
ALL_NAME = "__all__"
TYPING_MODULES = ("typing", "typing_extensions")
# The bases a class may name without a framework reading its members: `object`, the abstract and structural bases and
# the `enum` module's classes (a prefix, below); built-in exceptions are read from `builtins`.
STANDARD_BASES = frozenset({"abc.ABC", *(f"{module}.{name}" for module in TYPING_MODULES for name in ("Protocol", "Generic", "NamedTuple", "TypedDict"))})
ENUM_MODULE = "enum"
TYPED_DICTS = frozenset(f"{module}.TypedDict" for module in TYPING_MODULES)
PROTOCOLS = frozenset(f"{module}.Protocol" for module in TYPING_MODULES)
REFLECTIONS = frozenset(f"dataclasses.{name}" for name in ("fields", "asdict", "astuple"))
ALEMBIC_REVISIONS = frozenset({"revision", "down_revision"})
ALEMBIC_NAMES = ALEMBIC_REVISIONS | {"branch_labels", "depends_on", "upgrade", "downgrade"}
# The standard library decorators that wrap a function and never register it with another party.
WRAPPERS = frozenset({
    "contextlib.contextmanager", "contextlib.asynccontextmanager", "functools.cache", "functools.lru_cache",
    "functools.cached_property", "functools.wraps", "functools.singledispatch", "functools.singledispatchmethod",
    "typing.override",
})
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
CALLABLES = (*FUNCTIONS, ast.Lambda)
COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


class DeadKind(StrEnum):
    """What vulture 2.16 reports a definition as; the value is its `typ`."""

    ATTRIBUTE = "attribute"
    CLASS = "class"
    FUNCTION = "function"
    IMPORT = "import"
    METHOD = "method"
    PROPERTY = "property"
    VARIABLE = "variable"
    UNREACHABLE_CODE = "unreachable_code"

    @property
    def word(self) -> str:
        return self.value.replace("_", " ")


class _Group(Enum):
    """The syntax a definition stands as, which a finding's line and name find again in the tree."""

    CLASS = auto()
    FUNCTION = auto()
    IMPORT = auto()
    VARIABLE = auto()
    ATTRIBUTE = auto()


GROUP_OF_KIND = {
    DeadKind.ATTRIBUTE: _Group.ATTRIBUTE,
    DeadKind.CLASS: _Group.CLASS,
    DeadKind.FUNCTION: _Group.FUNCTION,
    DeadKind.IMPORT: _Group.IMPORT,
    DeadKind.METHOD: _Group.FUNCTION,
    DeadKind.PROPERTY: _Group.FUNCTION,
    DeadKind.VARIABLE: _Group.VARIABLE,
}


class _Level(Enum):
    MODULE = auto()
    CLASS = auto()
    FUNCTION = auto()


@dataclass(frozen=True)
class _Scope:
    """Where a definition stands: the level of the code around it, the class whose body it is (a class level) or whose
    method it is, and the function a parameter belongs to."""

    level: _Level
    body_of: ast.ClassDef | None = None
    method_of: ast.ClassDef | None = None
    function: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda | None = None


MODULE_SCOPE = _Scope(_Level.MODULE)


@dataclass(frozen=True)
class Site:
    """A definition of a production tree: its name, line and syntax; `owner` is the class it is a member of, or whose
    method it is a parameter of, and `function` the function it is a parameter of."""

    group: _Group
    name: str
    line: int
    node: ast.AST
    scope: _Scope
    module: _Module
    owner: ast.ClassDef | None = None
    function: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda | None = None

    @property
    def owned_name(self) -> str:
        """`Class.member` for a member of `owner`, else `name`."""
        return self.name if self.owner is None else f"{self.owner.name}.{self.name}"


@dataclass(frozen=True)
class _Module:
    """One production file: its tree, its dotted name where it lies in a package, the dotted name each import binds
    and its top-level classes."""

    path: str
    name: str | None
    tree: ast.Module
    bindings: Mapping[str, str]
    classes: Mapping[str, ast.ClassDef]
    top_level_names: frozenset[str]
    exports: frozenset[str]

    def qualified(self, dotted: str) -> str:
        """`dotted` with its first component replaced by what an import binds it to."""
        head, _, rest = dotted.partition(".")
        bound = self.bindings.get(head)
        return dotted if bound is None else ".".join(filter(None, [bound, rest]))


@dataclass(frozen=True)
class _Base:
    """One base of a class: the dotted name it stands for, the repository's class it names, and whether it is defined outside
    the repository and is not one of the standard bases."""

    qualified: str
    own: ast.ClassDef | None
    outside: bool


def within(dotted: str, module: str) -> bool:
    """Whether the dotted name is `module` or lies inside it."""
    return dotted == module or dotted.startswith(f"{module}.")


def first_line(node: ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    """The line vulture reports a definition at: its first decorator, else its keyword."""
    return node.decorator_list[0].lineno if node.decorator_list else node.lineno


def _module_of(path: str, name: str | None, tree: ast.Module) -> _Module:
    bindings = python_imports.bindings(python_imports.tree_statements(tree), layout.package_of(path, name))
    classes = {node.name: node for node in python_scopes.scope_nodes(tree.body) if isinstance(node, ast.ClassDef)}
    assigned = {target.id for node in tree.body for target in _targets(node)}
    return _Module(path, name, tree, bindings, classes, frozenset(assigned), frozenset(_exports(tree)))


def _exports(tree: ast.Module) -> Iterator[str]:
    """The names the module lists in `__all__`, whether it assigns, annotates or extends the list."""
    for statement in tree.body:
        listed = _listed_in_all(statement)
        if isinstance(listed, ast.List | ast.Tuple):
            yield from (element.value for element in listed.elts if isinstance(element, ast.Constant) and isinstance(element.value, str))


def _listed_in_all(statement: ast.stmt) -> ast.expr | None:
    """The value a top-level statement gives `__all__`, None for any other statement."""
    if isinstance(statement, ast.Assign) and any(isinstance(target, ast.Name) and target.id == ALL_NAME for target in statement.targets):
        return statement.value
    if isinstance(statement, ast.AnnAssign | ast.AugAssign) and isinstance(statement.target, ast.Name) and statement.target.id == ALL_NAME:
        return statement.value
    return None


def _targets(statement: ast.stmt) -> Iterator[ast.Name]:
    """The names a module-level assignment binds."""
    if isinstance(statement, ast.Assign):
        yield from (target for target in statement.targets if isinstance(target, ast.Name))
    elif isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name):
        yield statement.target


def _scopes_of_children(node: ast.AST, scope: _Scope) -> Iterator[tuple[ast.AST, _Scope]]:
    """Each child of `node` with the scope its definitions stand in."""
    if isinstance(node, ast.ClassDef):
        body = {id(statement) for statement in node.body}
        inside = _Scope(_Level.CLASS, body_of=node)
        yield from ((child, inside if id(child) in body else scope) for child in ast.iter_child_nodes(node))
    elif isinstance(node, CALLABLES):
        yield from _scopes_of_callable_children(node, scope)
    elif isinstance(node, COMPREHENSIONS):
        inside = _Scope(_Level.FUNCTION, method_of=scope.method_of, function=scope.function)
        yield from ((child, inside) for child in ast.iter_child_nodes(node))
    else:
        yield from ((child, scope) for child in ast.iter_child_nodes(node))


def _scopes_of_callable_children(node: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda, scope: _Scope) -> Iterator[tuple[ast.AST, _Scope]]:
    """Each child of a function or lambda: its parameters, its body and what stays outside (decorators, annotations)."""
    method_of = scope.body_of if scope.level is _Level.CLASS else scope.method_of
    parameters = _Scope(_Level.FUNCTION, body_of=scope.body_of, method_of=method_of, function=node)
    inside = _Scope(_Level.FUNCTION, method_of=method_of, function=node)
    body = {id(statement) for statement in node.body} if isinstance(node, FUNCTIONS) else {id(node.body)}
    for child in ast.iter_child_nodes(node):
        if child is node.args:
            yield child, parameters
        elif id(child) in body:
            yield child, inside
        else:
            yield child, scope


def _definitions(node: ast.AST, scope: _Scope, module: _Module) -> Iterator[Site]:
    """The definitions `node` itself makes, as vulture reports them."""
    member = scope.body_of if scope.level is _Level.CLASS else None
    if isinstance(node, ast.ClassDef):
        yield Site(_Group.CLASS, node.name, first_line(node), node, scope, module, member)
    elif isinstance(node, FUNCTIONS):
        yield Site(_Group.FUNCTION, node.name, first_line(node), node, scope, module, member)
    elif isinstance(node, ast.Import | ast.ImportFrom):
        for alias in node.names:
            yield Site(_Group.IMPORT, python_aliases.local_name(alias.name, alias.asname), node.lineno, node, scope, module, member)
    elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
        yield Site(_Group.VARIABLE, node.id, node.lineno, node, scope, module, member)
    elif isinstance(node, ast.arg):
        yield Site(_Group.VARIABLE, node.arg, node.lineno, node, scope, module, scope.body_of, scope.function)
    elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store):
        owner = scope.method_of if _on_self(node) else None
        yield Site(_Group.ATTRIBUTE, node.attr, node.lineno, node, scope, module, owner)


def _sites(module: _Module) -> Iterator[Site]:
    pending: list[tuple[ast.AST, _Scope]] = [(module.tree, MODULE_SCOPE)]
    while pending:
        node, scope = pending.pop()
        yield from _definitions(node, scope, module)
        pending.extend(_scopes_of_children(node, scope))


def _on_self(node: ast.Attribute) -> bool:
    return isinstance(node.value, ast.Name) and node.value.id in SELF_NAMES


def _is_stub(function: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda | None) -> bool:
    """A function whose body holds only a docstring, `...` or `pass`."""
    return isinstance(function, FUNCTIONS) and all(
        isinstance(statement, ast.Pass)
        or (isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant) and (statement.value.value is Ellipsis or isinstance(statement.value.value, str)))
        for statement in function.body
    )


@dataclass(frozen=True)
class Allowable:
    """What an allowance can name a definition by: `name`, its top-level name or `Class.member`, and `classes`, the
    `(path, name)` of each top-level class an entry may name to cover it as a variable or attribute of that class or of a
    base the repository defines."""

    name: str
    classes: frozenset[tuple[str, str]]


class Reach:
    """The reaches over the production trees of one repository: `trees` by path, `names` the dotted module of each tracked
    file, `scripts` the targets of its `[project.scripts]`, `libraries` the dotted modules declared as libraries and
    `unused_classes` the `(path, line)` of each class vulture reports."""

    def __init__(
        self,
        trees: Mapping[str, ast.Module],
        names: Mapping[str, str],
        scripts: Collection[naming.Target],
        libraries: Collection[str],
        unused_classes: Collection[tuple[str, int]],
    ) -> None:
        self._modules = {path: _module_of(path, names.get(path), tree) for path, tree in trees.items()}
        self._named = {module.name: module for module in self._modules.values() if module.name is not None}
        self._roots = frozenset(name.partition(".")[0] for name in names.values())
        self._scripts = frozenset(scripts)
        self._libraries = frozenset(libraries)
        self._unused_classes = frozenset(unused_classes)
        self._sites = {(site.module.path, site.group, site.name, site.line): site for module in self._modules.values() for site in _sites(module)}

    def reached(self, path: str, kind: DeadKind, name: str, line: int) -> bool:
        """Whether a reach clears the definition vulture reports; one the table cannot find is not."""
        site = self._site(path, kind, name, line)
        return site is not None and any(reaches(site, self) for reaches in CASES.values())

    def only_library(self, path: str, kind: DeadKind, name: str, line: int) -> str | None:
        """The name, `Class.member` for a member, of the definition vulture reports when the library reach (DEAD-23) is
        the one case of `CASES` that clears it; else None."""
        site = self._site(path, kind, name, line)
        if site is None or [reaches for reaches in CASES.values() if reaches(site, self)] != [_library_name]:
            return None
        return site.owned_name

    def allowable(self, path: str, kind: DeadKind, name: str, line: int) -> Allowable | None:
        """How an allowance names the definition vulture reports, None for a parameter, a local, a top-level class (an entry
        naming it covers its fields, not the class) and a line the table cannot find."""
        site = self._site(path, kind, name, line)
        if site is None or site.function is not None:
            return None
        if site.owner is None:
            return Allowable(site.owned_name, frozenset()) if site.scope.level is _Level.MODULE and site.group is not _Group.CLASS else None
        if not self._is_top_level(site.owner):
            return None
        fields = site.group in (_Group.VARIABLE, _Group.ATTRIBUTE)
        classes = frozenset((self._holders[member].path, member.name) for member in self._lineage(site.owner) if self._is_top_level(member))
        return Allowable(site.owned_name, classes if fields else frozenset())

    def in_library(self, module: _Module) -> bool:
        return module.name is not None and any(within(module.name, library) for library in self._libraries)

    def _site(self, path: str, kind: DeadKind, name: str, line: int) -> Site | None:
        return self._sites.get((path, GROUP_OF_KIND.get(kind), name, line))

    def _is_top_level(self, owner: ast.ClassDef) -> bool:
        return self._holders[owner].classes.get(owner.name) is owner

    def names_protocol(self, owner: ast.ClassDef) -> bool:
        return any(base.qualified in PROTOCOLS for base in self._direct_bases(owner))

    def reported(self, owner: ast.ClassDef) -> bool:
        """Whether vulture reports the class, so no definition names it."""
        return (self._holders[owner].path, first_line(owner)) in self._unused_classes

    def script_target(self, module: _Module, name: str) -> bool:
        return module.name is not None and naming.Target(module.name, name) in self._scripts

    def outside_base(self, owner: ast.ClassDef) -> bool:
        return any(base.outside for base in self._all_bases(owner))

    def inherits(self, owner: ast.ClassDef, qualified: Callable[[str], bool]) -> bool:
        return any(qualified(base.qualified) for base in self._all_bases(owner))

    def serialised(self, owner: ast.ClassDef) -> bool:
        return owner in self._reflected

    def _direct_bases(self, owner: ast.ClassDef) -> list[_Base]:
        module = self._holders[owner]
        return [self._base(module, expression) for expression in owner.bases]

    def _all_bases(self, owner: ast.ClassDef) -> list[_Base]:
        """The bases of the class and, through the repository's own classes, of each of its bases."""
        found: list[_Base] = []
        seen: set[ast.ClassDef] = set()
        pending = [owner]
        while pending:
            current = pending.pop()
            if current not in seen:
                seen.add(current)
                found += self._direct_bases(current)
                pending += [base.own for base in self._direct_bases(current) if base.own is not None]
        return found

    @cached_property
    def _holders(self) -> dict[ast.ClassDef, _Module]:
        return {node: module for module in self._modules.values() for node in ast.walk(module.tree) if isinstance(node, ast.ClassDef)}

    def _base(self, module: _Module, expression: ast.expr) -> _Base:
        while isinstance(expression, ast.Subscript | ast.Call):
            expression = expression.value if isinstance(expression, ast.Subscript) else expression.func
        dotted = python_scopes.dotted_name(expression)
        qualified = module.qualified(dotted)
        own = self._class_named(module, dotted) if dotted else None
        return _Base(qualified, own, own is None and self._is_outside(module, dotted, qualified))

    def _class_named(self, module: _Module, dotted: str, followed: frozenset[tuple[str, str]] = frozenset()) -> ast.ClassDef | None:
        """The repository's class a name of `module` stands for, through its imports and the re-exports of the modules they name."""
        if dotted.partition(".")[0] not in module.bindings:
            return module.classes.get(dotted)
        holder_name, _, attribute = module.qualified(dotted).rpartition(".")
        holder = self._named.get(holder_name)
        if holder is None:
            return None
        if attribute in holder.classes:
            return holder.classes[attribute]
        step = (holder.path, attribute)
        return self._class_named(holder, attribute, followed | {step}) if step not in followed and attribute in holder.bindings else None

    def _is_outside(self, module: _Module, dotted: str, qualified: str) -> bool:
        """Whether a base the repository does not define is defined outside it and no standard base."""
        if not dotted:
            return True
        if dotted.partition(".")[0] in module.bindings:
            return qualified.partition(".")[0] not in self._roots and not _is_standard(qualified)
        builtin = getattr(builtins, dotted, None)
        return isinstance(builtin, type) and dotted != "object" and not issubclass(builtin, BaseException)

    @cached_property
    def _reflected(self) -> frozenset[ast.ClassDef]:
        """The classes whose fields a serialiser reads: those that reflect on themselves and, transitively, the repository's
        classes their field annotations name."""
        pending = [owner for owner in self._holders if self._reflects(owner)]
        reached: set[ast.ClassDef] = set()
        while pending:
            current = pending.pop()
            if current not in reached:
                reached.add(current)
                pending.extend(self._annotated(current))
        return frozenset(reached)

    def _lineage(self, owner: ast.ClassDef) -> list[ast.ClassDef]:
        """The class and the repository's classes it inherits from."""
        return [owner, *(base.own for base in self._all_bases(owner) if base.own is not None)]

    def _reflects(self, owner: ast.ClassDef) -> bool:
        """Whether the class or a repository base has a method that passes `self` to `dataclasses.fields`, `asdict` or `astuple`."""
        return any(
            _reflects_on_self(method, self._holders[member])
            for member in self._lineage(owner)
            for method in member.body
            if isinstance(method, FUNCTIONS)
        )

    def _annotated(self, owner: ast.ClassDef) -> Iterator[ast.ClassDef]:
        """The repository's classes named by the field annotations of the class and of its repository bases."""
        for member in self._lineage(owner):
            module = self._holders[member]
            for statement in member.body:
                if isinstance(statement, ast.AnnAssign):
                    named = (python_scopes.dotted_name(node) for node in ast.walk(statement.annotation) if isinstance(node, ast.Name | ast.Attribute))
                    yield from (found for dotted in named if dotted and (found := self._class_named(module, dotted)) is not None)


def _is_standard(qualified: str) -> bool:
    return qualified in STANDARD_BASES or qualified.partition(".")[0] == ENUM_MODULE


def _reflects_on_self(method: ast.FunctionDef | ast.AsyncFunctionDef, module: _Module) -> bool:
    """Whether the method passes its own first parameter to `dataclasses.fields`, `asdict` or `astuple`."""
    parameters = method.args.posonlyargs + method.args.args
    if not parameters:
        return False
    first = parameters[0].arg
    return any(
        isinstance(node, ast.Call)
        and node.args
        and isinstance(node.args[0], ast.Name)
        and node.args[0].id == first
        and module.qualified(python_scopes.dotted_name(node.func)) in REFLECTIONS
        for node in ast.walk(method)
    )


def _enum_member(site: Site, reach: Reach) -> bool:
    return (
        site.owner is not None
        and site.group is _Group.VARIABLE
        and site.function is None
        and reach.inherits(site.owner, lambda qualified: qualified.partition(".")[0] == ENUM_MODULE)
    )


def _typed_dict_key(site: Site, reach: Reach) -> bool:
    return (
        site.owner is not None
        and site.group is _Group.VARIABLE
        and site.function is None
        and reach.inherits(site.owner, TYPED_DICTS.__contains__)
    )


def _member_of_outside_base(site: Site, reach: Reach) -> bool:
    return site.owner is not None and reach.outside_base(site.owner)


def _serialised_field(site: Site, reach: Reach) -> bool:
    return (
        site.owner is not None
        and site.group in (_Group.VARIABLE, _Group.ATTRIBUTE)
        and site.function is None
        and reach.serialised(site.owner)
    )


def _protocol_member(site: Site, reach: Reach) -> bool:
    return site.owner is not None and reach.names_protocol(site.owner) and not reach.reported(site.owner)


def _library_name(site: Site, reach: Reach) -> bool:
    """A public module-level name or class member of a declared library, and an import its module lists in `__all__`."""
    if not reach.in_library(site.module) or python_scopes.is_private(site.name):
        return False
    if site.group is _Group.IMPORT:
        return site.scope.level is _Level.MODULE and site.name in site.module.exports
    return site.function is None and (site.scope.level is _Level.MODULE or site.owner is not None)


def _registering_decorator(site: Site, _reach: Reach) -> bool:
    node = site.node
    if site.group is not _Group.FUNCTION or not isinstance(node, FUNCTIONS):
        return False
    return any(
        isinstance(decorator, ast.Call | ast.Attribute)
        and site.module.qualified(python_scopes.dotted_name(decorator.func if isinstance(decorator, ast.Call) else decorator)) not in WRAPPERS
        for decorator in node.decorator_list
    )


def _alembic_name(site: Site, _reach: Reach) -> bool:
    return site.scope.level is _Level.MODULE and site.name in ALEMBIC_NAMES and ALEMBIC_REVISIONS <= site.module.top_level_names


def _script_target(site: Site, reach: Reach) -> bool:
    return site.scope.level is _Level.MODULE and site.group is _Group.FUNCTION and reach.script_target(site.module, site.name)


def _other_object_attribute(site: Site, _reach: Reach) -> bool:
    return site.group is _Group.ATTRIBUTE and isinstance(site.node, ast.Attribute) and not _on_self(site.node)


def _dunder(site: Site, _reach: Reach) -> bool:
    return python_scopes.is_dunder(site.name) or (isinstance(site.function, FUNCTIONS) and python_scopes.is_dunder(site.function.name))


def _stub_parameter(site: Site, _reach: Reach) -> bool:
    return _is_stub(site.function)


# The one table of reaches, by the spec line each states.
CASES: Mapping[str, Callable[[Site, Reach], bool]] = {
    "DEAD-7": _enum_member,
    "DEAD-8": _member_of_outside_base,
    "DEAD-10": _serialised_field,
    "DEAD-11": _typed_dict_key,
    "DEAD-12": _registering_decorator,
    "DEAD-13": _alembic_name,
    "DEAD-14": _script_target,
    "DEAD-15": _other_object_attribute,
    "DEAD-16": _dunder,
    "DEAD-17": _stub_parameter,
    "DEAD-23": _library_name,
    "DEAD-32": _protocol_member,
}
