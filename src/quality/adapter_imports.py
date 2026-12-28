"""The adapter-import and integration-marker rules over the repository's `core-imports-no-adapter` contract.

The contract's `source_modules` are the core and its `forbidden_modules` the adapters. A test is a core test by the module
its name mirrors, never by what it imports; its own import statements and those of the support modules it imports are
judged against the one import graph the imports area builds. A core test imports no adapter, and a module marked
`imports_adapter` is the one exception, which the baseline's `[adapter_imports]` table holds per test directory. Any other
test module that reaches an adapter carries the registered `integration` mark in its module `pytestmark`. One pass reads both.
An edge the contract's `ignored_imports` matches carries no reach, and a core test imports what a line admits to its subject."""

from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import NamedTuple

import grimp
from importlinter.domain.contract import Contract
from importlinter.domain.helpers import pop_imports, resolve_import_expressions
from importlinter.domain.imports import ImportExpression

from quality import architecture, external_imports, layout, pytest_fixtures, pytest_marks, python_imports
from quality.baseline_file import BASELINE_PATH, FIX_COMMAND, adapter_directory
from quality.config_allowances import LayoutAllowance
from quality.output import SEPARATOR, counted
from quality.ratchet import Renames
from quality.report import Finding, FindingEvent, RuleResult, Unparsable
from quality.rules import Rule

FIX = "name the test after an adapter or composition module, or import no adapter in it"
REGISTRATION_FIX = f"register {pytest_marks.IMPORTS_ADAPTER} in [tool.pytest.ini_options] markers"
INTEGRATION_REGISTRATION_FIX = f"register {pytest_marks.INTEGRATION} in [tool.pytest.ini_options] markers"
INTEGRATION_FIX = f"put pytest.mark.{pytest_marks.INTEGRATION} in the module's one direct pytestmark binding"
UNMARKED_FACT = f"module not marked {pytest_marks.INTEGRATION}"
UNREGISTERED_FACT = f"{pytest_marks.INTEGRATION} is not registered"
UNUSED_FACT = f"the {pytest_marks.IMPORTS_ADAPTER} mark exempts no adapter import"
UNUSED_FIX = f"remove the {pytest_marks.IMPORTS_ADAPTER} mark"
FIXTURE_CARRIER = "fixture"
UNLISTED_FACT = "{module} reaches no adapter and is neither core nor an adapter"
UNLISTED_FIX = 'list {module} in source_modules of "{contract}" in {config}, or in forbidden_modules where the core must not import it'
OVERLAP_FACT = "{adapter} overlaps the core module {core}"
OVERLAP_FIX = "remove {adapter} from forbidden_modules, since a module leaves the core only through source_modules"
NO_TABLE_FIX = f"{FIX_COMMAND}, or restore {BASELINE_PATH} from git where git holds the table"
COUNT_FIX = ("import no adapter in one of them, or move it into the integration suite, "
             f"or run {FIX_COMMAND} where a staged move carried the count")
NO_CONTRACT_FACT = f"no forbidden contract has the id {architecture.ADAPTER_CONTRACT_ID}{SEPARATOR}R11"
NO_CONTRACT_FIX = (
    f"declare one forbidden contract with a name and the id {architecture.ADAPTER_CONTRACT_ID} in {{config}}: source_modules the core, "
    "forbidden_modules the adapters, or the external packages that do IO where there are none, as R11 in quality's docs/proof.md describes"
)


@dataclass(frozen=True)
class Split:
    """The core and the adapters of a repository, as modules of its contract: names, never wildcards."""

    core: tuple[str, ...]
    adapters: tuple[str, ...]
    as_packages: bool
    contract: str
    config: str
    carrier: Contract

    @property
    def ignores(self) -> Collection[ImportExpression]:
        return external_imports.ignored_imports(self.carrier)

    def admits(self, importer: str, imported: str) -> bool:
        """Whether an ignore line matches this import, which grimp decides in a graph that holds it alone."""
        edge = grimp.ImportGraph()
        edge.add_import(importer=importer, imported=imported)
        return any(edge.find_matching_direct_imports(import_expression=str(line)) for line in self.ignores)

    def adapter_of(self, name: str) -> str | None:
        """The adapter `name` is or lies inside."""
        return next((adapter for adapter in self.adapters if name == adapter or name.startswith(f"{adapter}.")), None)

    def in_core(self, subject: str) -> bool:
        """Whether `subject` is a source module, or lies inside one when the contract treats its modules as packages."""
        return any(subject == module or (self.as_packages and subject.startswith(f"{module}.")) for module in self.core)

    def overlaps(self) -> list[tuple[str, str]]:
        """Each forbidden module with the core module it is, or with `as_packages` contains or lies inside:
        import-linter's forbidden contract skips a pair of one module and allows the imports within another's overlap."""
        return [
            (adapter, core) for adapter in self.adapters for core in self.core
            if adapter == core or (self.as_packages and (adapter.startswith(f"{core}.") or core.startswith(f"{adapter}.")))
        ]

    def is_core_test(self, subject: str | None) -> bool:
        """A test with no subject is a core test, so no declaration becomes a path allowlist."""
        return subject is None or (self.adapter_of(subject) is None and self.in_core(subject))


def split_of(read: architecture.ContractsRead | None) -> Split | None:
    """The split the config declares, None without a config or without a contract that carries the id."""
    if read is None:
        return None
    carrier = architecture.adapter_carrier_index(read.config)
    if carrier is None:
        return None
    contract = read.contracts[carrier]
    lists = (contract.source_modules, contract.forbidden_modules)
    if any(expression.has_wildcard_expression() for expressions in lists for expression in expressions):
        raise architecture.ContractError(
            f"contract {contract.name} in {read.config.name} has a wildcard in source_modules or forbidden_modules;"
            " the adapter-import rule judges plain module names only"
        )
    core, adapters = (tuple(sorted(expression.expression for expression in expressions)) for expressions in lists)
    return Split(core, adapters, bool(contract.as_packages), contract.name, read.config.name, contract)


def missing_contract(config: str) -> RuleResult:
    """The one finding of a repository whose config declares no contract that carries the id."""
    finding = Finding(Rule.ADAPTER_IMPORT, config, None, NO_CONTRACT_FACT, NO_CONTRACT_FIX.format(config=config), event=FindingEvent.MISSING)
    return RuleResult([finding], 0, False)


class _Red(NamedTuple):
    """The forbidden module an imported name is or reaches, and what it came through: the module a name reaches it by and
    the support module that carried the import; empty where the statement is the module itself."""

    adapter: str
    through: tuple[str, ...]


type _RedAt = tuple[int | None, set[_Red]]


def _reach(split: Split, graph: grimp.ImportGraph) -> dict[str, str]:
    """Each module that imports an adapter the graph holds, directly or not, with the first adapter it reaches; an
    adapter nothing imports is no module of the graph and reaches nothing. The edges the contract ignores are removed
    from `graph` first; a line that matches none is `import-contract`'s finding."""
    pop_imports(graph, resolve_import_expressions(graph, split.ignores)[0])
    reach: dict[str, str] = {}
    for adapter in split.adapters:
        if adapter in graph.modules:
            for module in graph.find_downstream_modules(adapter, as_package=True):
                reach.setdefault(module, adapter)
    return reach


def _repository_findings(split: Split, read: architecture.ContractsRead, reach: Mapping[str, str]) -> list[Finding]:
    """The adapters that overlap the core, at the config, and the modules of the repository that are listed nowhere, at
    their files."""
    overlaps = [
        Finding(Rule.ADAPTER_IMPORT, split.config, None, OVERLAP_FACT.format(adapter=adapter, core=core),
                OVERLAP_FIX.format(adapter=adapter), event=FindingEvent.CONFLICT)
        for adapter, core in split.overlaps()
    ]
    unlisted = [
        Finding(Rule.ADAPTER_IMPORT, path, None, UNLISTED_FACT.format(module=module),
                UNLISTED_FIX.format(module=module, contract=split.contract, config=split.config), event=FindingEvent.UNLISTED)
        for module, path in _unlisted_modules(split, read, reach).items()
    ]
    return [*overlaps, *unlisted]


def _unlisted_modules(split: Split, read: architecture.ContractsRead, reach: Mapping[str, str]) -> dict[str, str]:
    """Each tracked module of a root package that reaches no adapter and is listed nowhere, with its file, as listing would
    name it: never a namespace above a listed module, with `as_packages` never a package that holds a module that is or
    reaches an adapter, and then only the outermost of a pure package's modules."""
    listed = [*split.core, *split.adapters]

    def is_or_reaches_adapter(module: str) -> bool:
        return module in reach or split.adapter_of(module) is not None

    def named(module: str) -> bool:
        return (
            not split.in_core(module) and not is_or_reaches_adapter(module)
            and not any(name.startswith(f"{module}.") for name in listed)
            and not (split.as_packages and any(is_or_reaches_adapter(inner) for inner in read.graph.find_descendants(module)))
        )

    files = {module: path for module in read.graph.modules if module.partition(".")[0] in read.roots
             and (path := architecture.tracked_file(read, module)) is not None}
    named_modules = {module: path for module, path in sorted(files.items()) if named(module)}
    if not split.as_packages:
        return named_modules
    return {module: path for module, path in named_modules.items() if not any(ancestor in named_modules for ancestor in _ancestors(module))}


def _ancestors(module: str) -> list[str]:
    parts = module.split(".")
    return [".".join(parts[:count]) for count in range(1, len(parts))]


@dataclass(frozen=True)
class _Judgement:
    split: Split
    reach: Mapping[str, str]
    modules: Collection[str]
    fixture_statements: dict[tuple[str, int, frozenset[str]], set[_Red]] = field(default_factory=dict, init=False, repr=False, compare=False)

    def red(self, name: str, through: str | None) -> _Red | None:
        carried = () if through is None else (through,)
        adapter = self.split.adapter_of(name)
        if adapter is not None:
            return _Red(adapter, carried)
        reached = self.reach.get(name)
        return None if reached is None else _Red(reached, (name, *carried))

    def _admitted(self, statement: layout.ModuleImport, subject: str) -> set[str]:
        """The names of a statement that import a module an ignore line admits to `subject`. A name stands for the
        longest module of the graph it names, as the contract's check holds it, and the module of a from-import is
        admitted too where every name imported from it is and it reaches no adapter of its own."""
        admitted = {name for name in statement.names if self._admits_module_of(name, subject)}
        imported = [name for name in statement.names if name != statement.module]
        if imported and admitted.issuperset(imported) and statement.module not in self.reach:
            admitted.add(statement.module)
        return admitted

    def _admits_module_of(self, name: str, subject: str) -> bool:
        module = next((prefix for prefix in (name, *reversed(_ancestors(name))) if prefix in self.modules), None)
        return module is not None and self.split.admits(subject, module)

    def reds(
        self, statement: layout.ModuleImport, imports_of: Callable[[str], list[layout.ModuleImport]], subject: str | None = None,
    ) -> set[_Red]:
        """What a statement imports that is red, and what the support modules it imports do; `subject`, a core test's
        own, is given for the test module's own statements, whose admitted names are not red."""
        admitted = set() if subject is None else self._admitted(statement, subject)
        reds = {red for name in statement.names if name not in admitted and (red := self.red(name, None))}
        for module in _support_modules(statement.modules, imports_of):
            reds |= {red for inner in imports_of(module) for name in inner.names if (red := self.red(name, module))}
        return reds

    def fixture_reds(self, usage: pytest_fixtures.Usage, imports_of: Callable[[str], list[layout.ModuleImport]]) -> set[_Red]:
        """What the import statements each fixture of a usage depends on reach, carried by that fixture."""
        reds: set[_Red] = set()
        for fixture in usage.fixtures:
            carrier = f"{FIXTURE_CARRIER} {fixture.name} in {fixture.path}"
            by_line = {depended.line: depended.names for depended in fixture.imports}
            for position, statement in enumerate(imports_of(fixture.path)):
                if statement.line in by_line:
                    reds |= {_Red(red.adapter, (*red.through, carrier)) for red in self._statement_reds(fixture.path, position, statement, by_line[statement.line], imports_of)}
        return reds

    def _statement_reds(
        self, path: str, position: int, statement: layout.ModuleImport, names: frozenset[str], imports_of: Callable[[str], list[layout.ModuleImport]],
    ) -> set[_Red]:
        """`reds` of the import statement at `position` among those of a file that defines fixtures, as it imports only the local `names`
        a fixture depends on, kept: every test module that uses a fixture of the file asks again."""
        key = (path, position, names)
        if key not in self.fixture_statements:
            self.fixture_statements[key] = self.reds(statement.narrowed(names), imports_of)
        return self.fixture_statements[key]


@dataclass(frozen=True)
class Measure:
    """What the rules read in the tree: for `adapter-import` the red imports and the unused marks as findings, before
    the held counts judge them, the marked modules that import an adapter per test directory and the core tests judged;
    for `integration-marker` its verdict, whose extent is the non-core test modules judged; and each rule's refusal, a
    module that does not parse refusing the rules that judge it or the support module it is carried by."""

    findings: list[Finding]
    counts: Mapping[str, int]
    extent: int
    integration: RuleResult
    refusals: Mapping[Rule, Unparsable]

    def of(self, rule: Rule) -> Measure | Unparsable:
        """What stands in the place of this measure for `rule`: its refusal, else the measure."""
        return self.refusals.get(rule, self)


def candidates(modes: Mapping[str, str]) -> list[str]:
    """The files the rule reads: the imports of each test, the pytest config files above it and the `conftest.py` files above
    it that git tracks, wherever they lie."""
    tests = layout.test_import_candidates(modes)
    configs = {config for test in tests for config in pytest_marks.config_files(test) if config in modes}
    conftests = {conftest for test in tests for conftest in _conftests_above(test) if conftest in modes and modes[conftest] not in layout.LINK_MODES}
    return [*tests, *sorted(configs | (conftests - set(tests)))]


def _conftests_above(test: str) -> list[str]:
    """The paths of the `conftest.py` files that apply to a test module, nearest first."""
    return [str(directory / layout.CONFTEST_FILE) for directory in PurePosixPath(test).parents]


def with_marks(renames: Renames, read: Callable[[str], str | None], modules: Collection[str]) -> Renames:
    """The renames with `marked`: the targets that moved to another directory and carry the registered mark. `read` gives
    the text of a path at the side the marks are read from, None where it holds nothing; `modules`, the head's
    `layout.judged_test_modules`, are the test modules judged."""
    marked = set()
    for old, new in renames.moves.items():
        if new not in modules or adapter_directory(old) == adapter_directory(new):
            continue
        module = read(new)
        if (
            module is not None
            and pytest_marks.imports_adapter_line(module) is not None
            and pytest_marks.registers(new, pytest_marks.IMPORTS_ADAPTER, read)
        ):
            marked.add(new)
    return Renames(renames.moves, renames.targets, frozenset(marked))


def _module_findings(path: str, mark_line: int | None, reds: list[_RedAt]) -> list[Finding]:
    """The findings of one module that no registered mark exempts: each red statement or fixture, or the unused mark where none is red."""
    if not reds:
        unused = Finding(Rule.ADAPTER_IMPORT, path, mark_line, UNUSED_FACT, UNUSED_FIX, event=FindingEvent.UNUSED)
        return [] if mark_line is None else [unused]
    fix = FIX if mark_line is None else REGISTRATION_FIX
    return [
        Finding(Rule.ADAPTER_IMPORT, path, line, f"imports {_words(found)}", fix, event=FindingEvent.ADAPTER_IMPORT)
        for line, found in reds
    ]


def _words(reds: set[_Red]) -> str:
    """Each forbidden module once, with the modules it was reached through and the support modules that carried it, all sorted by name; it says
    `directly` where the statement is the module and something else carried it too."""
    carriers: dict[str, list[tuple[str, ...]]] = {}
    for red in reds:
        carriers.setdefault(red.adapter, []).append(red.through)
    return ", ".join(_carried(adapter, through) for adapter, through in sorted(carriers.items()))


def _carried(adapter: str, through: list[tuple[str, ...]]) -> str:
    carriers = sorted({carrier for way in through for carrier in way})
    if not carriers:
        return adapter
    ways = (["directly"] if () in through else []) + [f"through {', '.join(carriers)}"]
    return f"{adapter} ({', '.join(ways)})"


@dataclass
class _Imports:
    """The import statements of the test, support and conftest modules, each parsed once."""

    support: layout.ImportTargets
    contents: Mapping[str, bytes]
    parsed: dict[str, list[layout.ModuleImport]] = field(default_factory=dict)
    trees: dict[str, pytest_fixtures.Source] = field(default_factory=dict)

    def of(self, path: str) -> list[layout.ModuleImport]:
        if path not in self.parsed:
            self.parsed[path] = layout.module_imports(path, self.contents[path], self.support) if path in self.contents else []
        return self.parsed[path]

    def source(self, path: str) -> pytest_fixtures.Source:
        """The syntax tree of a file the rule holds, kept for the files many test modules share."""
        if path not in self.trees:
            self.trees[path] = self._read(path)
        return self.trees[path]

    def _read(self, path: str) -> pytest_fixtures.Source:
        return pytest_fixtures.Source(path, python_imports.readable(path, self.contents[path]))

    def fixtures(self, path: str) -> list[pytest_fixtures.Usage]:
        """The fixtures a test module uses that its conftests and plugins define; the module's own tree is not kept."""
        module = self._read(path)
        conftests = [self.source(conftest) for conftest in _conftests_above(path) if conftest in self.contents]
        names = dict.fromkeys(name for source in (module, *conftests) for name in pytest_fixtures.plugin_names(source.tree))
        plugins = [self.source(plugin) for name in names for plugin in sorted(self.support.absolute(name)) if plugin in self.contents]
        return pytest_fixtures.used_fixtures(module, conftests, plugins)


def _registers(contents: Mapping[str, bytes], path: str, mark: str) -> bool:
    return pytest_marks.registers(path, mark, lambda name: contents[name].decode("utf-8", "replace") if name in contents else None)


def _unmarked_findings(path: str, content: bytes, reds: list[_RedAt], registered: bool) -> list[Finding]:
    """The finding of an adapter-bound test module whose one direct module-level `pytestmark` binding does not carry the
    registered `integration` mark, at its first red statement or used fixture, with no line where only autouse fixtures are
    red. A module with none is not adapter-bound."""
    if not reds or (registered and pytest_marks.INTEGRATION in pytest_marks.module_marks(python_imports.readable(path, content))):
        return []
    tail, fix = (UNMARKED_FACT, INTEGRATION_FIX) if registered else (UNREGISTERED_FACT, INTEGRATION_REGISTRATION_FIX)
    fact = SEPARATOR.join((f"imports {_words(set().union(*(found for _, found in reds)))}", tail))
    line = min((line for line, _ in reds if line is not None), default=None)
    return [Finding(Rule.INTEGRATION_MARKER, path, line, fact, fix, event=FindingEvent.UNMARKED)]


def measure_adapter_imports(
    split: Split, read: architecture.ContractsRead, modes: Mapping[str, str], contents: Mapping[str, bytes],
    allowances: Sequence[LayoutAllowance],
) -> Measure:
    """One finding per import statement of a core test that is red, itself or through a support module it imports, and per
    line at which it names fixtures whose reach is red, and one without a line for its red autouse fixtures,
    unless the module's `pytestmark` holds the `imports_adapter` mark its project registers; that exempts the module, which
    counts toward its directory. A mark on a module the rule would not report is an `unused` finding at its `pytestmark`
    line. One finding per other test module that reaches an adapter without the registered `integration` mark in its
    `pytestmark`, script and workflow tests among them, which `adapter-import` judges none of. Findings are sorted by path
    and line, the extents are the core tests and the other test modules judged. `contents` holds the bytes of
    `candidates`. The repository's own findings, its unlisted modules and overlapping adapters, stand beside them."""
    graph = architecture.refined_graph(split.carrier, read)
    judgement = _Judgement(split, _reach(split, graph), graph.modules)
    imports = _Imports(layout.ImportTargets.support(modes), contents)
    subjects = layout.test_subjects(modes, allowances)
    present = {path: subject for path, subject in subjects.items() if path in contents}
    core = {path for path, subject in present.items() if split.is_core_test(subject)}
    outside_source = layout.outside_source_tests(modes) & contents.keys()
    findings = [*_repository_findings(split, read, judgement.reach), *_unused_mark_findings(sorted(present.keys() - core), contents)]
    unmarked: list[Finding] = []
    counts: Counter[str] = Counter()
    refusals: dict[Rule, Unparsable] = {}
    for path in sorted(present.keys() | outside_source):
        rule = Rule.ADAPTER_IMPORT if path in core else Rule.INTEGRATION_MARKER
        line = pytest_marks.imports_adapter_line(contents[path])
        try:
            reds = _reds_of(path, imports, judgement, present[path] if path in core else None)
        except Unparsable as error:
            refusals.setdefault(rule, error)
            continue
        if path not in core:
            unmarked.extend(_unmarked_findings(path, contents[path], reds, _registers(contents, path, pytest_marks.INTEGRATION)))
        elif reds and line is not None and _registers(contents, path, pytest_marks.IMPORTS_ADAPTER):
            counts[adapter_directory(path)] += 1
        else:
            findings.extend(_module_findings(path, line, reds))
    integration = RuleResult(_sorted(unmarked), len(present) - len(core) + len(outside_source), False)
    return Measure(_sorted(findings), counts, len(core), integration, refusals)


def _reds_of(path: str, imports: _Imports, judgement: _Judgement, subject: str | None) -> list[_RedAt]:
    """The red import statements of a test module and the red fixtures it uses, each at the line where the module has it; the fixtures
    named at one line, or with none, are one entry whatever the chains that reach them."""
    reds: list[_RedAt] = [(statement.line, found) for statement in imports.of(path) if (found := judgement.reds(statement, imports.of, subject))]
    named: dict[int | None, set[_Red]] = {}
    for usage in imports.fixtures(path):
        named.setdefault(usage.line, set()).update(judgement.fixture_reds(usage, imports.of))
    return reds + [(line, found) for line, found in named.items() if found]


def _unused_mark_findings(paths: Iterable[str], contents: Mapping[str, bytes]) -> list[Finding]:
    return [
        finding for path in paths for finding in _module_findings(path, pytest_marks.imports_adapter_line(contents[path]), [])
    ]


def _sorted(findings: list[Finding]) -> list[Finding]:
    return sorted(findings, key=lambda finding: (finding.path, finding.line or 0))


def _count_fact(count: int) -> str:
    return f"{counted(count, 'marked module')} {'imports' if count == 1 else 'import'} an adapter"


def judge_counts(measure: Measure, held: Mapping[str, int] | None) -> RuleResult:
    """The measure against the held counts, None where the baseline holds no table, which holds 0 for every directory: a
    directory above its count is `grew`, one with no entry `new debt`, and an entry above its count `can fall`."""
    findings = list(measure.findings)
    entries = held or {}
    for directory in sorted(measure.counts):
        count, ceiling = measure.counts[directory], entries.get(directory, 0)
        if count > ceiling:
            event = FindingEvent.GREW if directory in entries else FindingEvent.NEW_DEBT
            fix = NO_TABLE_FIX if held is None else COUNT_FIX
            findings.append(Finding(Rule.ADAPTER_IMPORT, directory, None, SEPARATOR.join((_count_fact(count), f"ceiling {ceiling}")), fix, event=event))
    for directory in sorted(entries):
        count = measure.counts.get(directory, 0)
        if count < entries[directory]:
            fact = SEPARATOR.join((directory, _count_fact(count), f"ceiling {entries[directory]}"))
            findings.append(Finding(Rule.ADAPTER_IMPORT, BASELINE_PATH, None, fact, FIX_COMMAND, event=FindingEvent.CAN_FALL))
    return RuleResult(findings, measure.extent, False)


def _support_modules(start: Iterable[str], imports_of: Callable[[str], list[layout.ModuleImport]]) -> list[str]:
    """The support modules reached from `start` through further support modules, each once."""
    reached: dict[str, None] = {}
    pending = sorted(start)
    while pending:
        module = pending.pop()
        if module not in reached:
            reached[module] = None
            pending += sorted(target for statement in imports_of(module) for target in statement.modules)
    return list(reached)
