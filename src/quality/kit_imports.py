"""The kit-import rule: the shipped modules that import a fleet package's test kit, its `<import name>.testing`."""

from collections.abc import Iterable, Iterator, Mapping, Sequence

from quality import fleet_sources, layout, python_imports, ratchet
from quality.report import Finding, FindingEvent, RuleResult
from quality.rules import Rule

KIT_MODULE = "testing"
FIX = "use the package's production API, or move the code that needs the kit under tests/"


def check_kit_imports(modes: Mapping[str, str], contents: Mapping[str, bytes], locks: Sequence[dict]) -> RuleResult:
    """The imports of a kit of the fleet packages `locks` (parsed uv.lock files) resolve, in every file of `contents` that
    ships: a module of a package, which `modes` (the index) places, that is no test file and no kit. A file Python cannot
    parse is `Unparsable`. Findings are sorted by path and line; the extent counts the judged files."""
    names = layout.module_names(modes)
    kits = _kits(locks)
    judged = sorted(path for path in contents if _ships(path, names.get(path)))
    findings = [
        Finding(Rule.KIT_IMPORT, path, line, f"{name} of {distribution}", FIX, event=FindingEvent.TEST_KIT)
        for path in judged
        for line, name, distribution in _kit_reaches(path, contents[path], names[path], kits)
    ]
    return RuleResult(findings, len(judged), False)


def _kits(locks: Sequence[dict]) -> dict[str, str]:
    """The distribution of each kit, by the kit's module."""
    return {
        f"{distribution.removeprefix(fleet_sources.FLEET_PREFIX).replace('-', '_')}.{KIT_MODULE}": distribution
        for lock in locks
        for distribution in fleet_sources.locked_versions(lock)
        if distribution.startswith(fleet_sources.FLEET_PREFIX)
    }


def _ships(path: str, module: str | None) -> bool:
    return module is not None and ratchet.area_of(path) is ratchet.Area.PRODUCTION and module.split(".")[1:2] != [KIT_MODULE]


def _kit_reaches(path: str, content: bytes, module: str, kits: Mapping[str, str]) -> list[tuple[int, str, str]]:
    """The line, imported name and distribution of each name in a kit that the file imports, once per name and line."""
    package = layout.package_of(path, module)
    return sorted(
        {
            (line, name, distribution)
            for statement in python_imports.import_statements(path, content)
            for name, line in _imported(statement, package)
            for kit, distribution in kits.items()
            if python_imports.within(name, kit)
        }
    )


def _imported(statement: python_imports.Statement, package: list[str] | None) -> Iterable[tuple[str, int]]:
    """Each dotted name a statement imports, with its line; a star import names its module."""
    if isinstance(statement, python_imports.Import):
        return ((name, statement.line) for name in statement.names)
    return _from_imported(statement, package)


def _from_imported(statement: python_imports.FromImport, package: list[str] | None) -> Iterator[tuple[str, int]]:
    for _, target, line in python_imports.from_targets(statement, package):
        yield target, line
    module = python_imports.from_module(statement, package)
    if python_imports.STAR in statement.names and module is not None:
        yield module, statement.name_lines[statement.names.index(python_imports.STAR)]
