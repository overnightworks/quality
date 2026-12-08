import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum, auto
from functools import cached_property, partial
from pathlib import Path, PurePosixPath

from quality import (
    adapter_imports,
    advisories,
    agent_guidance,
    architecture,
    baseline_file,
    baseline_fix,
    catalog_rules,
    checkout,
    clones,
    comment_citations,
    compose,
    coverage_floor,
    coverage_join,
    dead_code,
    dependabot_updates,
    env_file,
    fleet_sources,
    job_timeout,
    layout,
    literal_text,
    live_layer,
    locator_text,
    logging_rule,
    naming,
    node_test_random,
    pin_lag,
    pr_concurrency,
    pr_workflows,
    private_names,
    process,
    program_owners,
    pytest_durations,
    pytest_random,
    pytest_workers,
    python_floor,
    python_lint,
    ratchet,
    render_pass,
    repository,
    root_layout,
    runtime_install,
    scanners,
    spec_citations,
    spec_definitions,
    spec_length,
    twins,
    vitest_random,
)
from quality.config import ConfigDocument, read_document
from quality.config_allowances import LayoutAllowance, ProgramOwner
from quality.config_entries import ConfigError
from quality.deadline import RunDeadline
from quality.report import (
    CannotJudge,
    Extent,
    Finding,
    Note,
    Reason,
    RuleResult,
    ScannerRun,
    Unparsable,
    config_refusal,
)
from quality.rules import Area, Rule


def _python_floor_result(root: Path, modes: dict[str, str] | CannotJudge, document: ConfigDocument | CannotJudge) -> python_floor.FloorResult:
    return python_floor.check_python_floor(_pyproject_contents(root, _required(modes)), _from_config(document, ConfigDocument.python))


def _pyproject_contents(root: Path, modes: dict[str, str], wanted: Callable[[str], bool] = lambda _: True) -> dict[str, bytes]:
    """The content of the `pyproject.toml` of each project that the tree holds and `wanted` accepts; a gitlink is never entered."""
    names = [_in(project.directory, layout.PROJECT_FILE) for project in layout.python_projects(modes)]
    return _tracked_contents(root, modes, [name for name in names if wanted(name)])


def _package_json_contents(root: Path, modes: dict[str, str], wanted: Callable[[str], bool] = lambda _: True) -> dict[str, bytes]:
    """The content of each project's `package.json` that the tree holds and `wanted` accepts; a gitlink is never entered."""
    names = [_in(directory, layout.PACKAGE_FILE) for directory in layout.frontend_projects(modes)]
    return _tracked_contents(root, modes, [name for name in names if wanted(name)])


def _in(directory: str, name: str) -> str:
    return str(PurePosixPath(directory) / name)


def _naming_findings(root: Path, modes: dict[str, str] | CannotJudge) -> list[Finding]:
    modes = _required(modes)
    return naming.check_naming(
        modes,
        _pyproject_contents(root, modes, naming.is_judged),
        _package_json_contents(root, modes, naming.is_judged),
        checkout.origin_repository(root),
        naming.packaged_deviations(),
    )


def _tracked_contents(root: Path, modes: dict[str, str], names: list[str]) -> dict[str, bytes]:
    return checkout.read_bytes_on_disk(root, [name for name in names if modes[name] != layout.GITLINK_MODE])


def _read_document(root: Path) -> ConfigDocument:
    """The repository's config, parsed; a config that cannot be read cannot be judged by any rule that reads it."""
    try:
        return read_document(root)
    except ConfigError as error:
        raise config_refusal(error) from error


def _from_config[T](document: ConfigDocument | CannotJudge, read_table: Callable[[ConfigDocument], T]) -> T:
    """One table of the config, read inside the attempt of the rule that needs it: that rule is refused for its table's
    error, and no other rule is."""
    try:
        return read_table(_required(document))
    except ConfigError as error:
        raise config_refusal(error) from error


def _required[T](read: T | CannotJudge) -> T:
    """An input read once for the run; one that could not be read refuses each rule that needs it, and no other."""
    if isinstance(read, CannotJudge):
        raise read
    return read


def judged_baseline(root: Path) -> baseline_file.Baseline | None:
    """The baseline both baseline rules judge by, read once; a file that cannot be read cannot be judged."""
    try:
        return baseline_file.read_baseline(root)
    except baseline_file.SizeError as error:
        raise CannotJudge(str(error), (ratchet.head_step(error),)) from error


@contextmanager
def _refusing_contract_errors() -> Iterator[None]:
    """What the imports area reads and judges raises its refusals as import-linter and grimp name them."""
    try:
        yield
    except architecture.UnparsableModule as error:
        raise Unparsable(str(error)) from error
    except architecture.ContractError as error:
        raise CannotJudge(str(error)) from error


def read_import_contracts(root: Path, tracked: list[str]) -> architecture.ContractsRead | None:
    """The import-linter contracts and the one import graph of the repository, None without a config at the top.

    A config counts when its name exists, so a tracked one deleted from the tree is none and a link to nowhere cannot be read.
    """
    configs = checkout.read_existing(repository.read_text, root, [name for name in tracked if name in architecture.CONFIG_FILES])
    with _refusing_contract_errors():
        return architecture.read_contracts(root, tracked, configs)


def check_import_contract(read: architecture.ContractsRead | None) -> RuleResult:
    """Measured only without an import-linter config at the top; with one, its contracts must be kept."""
    if read is None:
        return RuleResult([], 0, True)
    with _refusing_contract_errors():
        return architecture.check_contracts(read)


def _measure_adapter_imports(inputs: RunInputs) -> adapter_imports.Measure | None:
    """The adapter-import rule's reading of the tree, None where no contract carries the id (a config reads no file)."""
    read = _required(inputs.import_contracts)
    with _refusing_contract_errors():
        split = adapter_imports.split_of(read)
    if read is None or split is None:
        return None

    def check(modes: Mapping[str, str], contents: Mapping[str, bytes], allowances: Sequence[LayoutAllowance]) -> adapter_imports.Measure:
        with _refusing_contract_errors():
            return adapter_imports.measure_adapter_imports(split, read, modes, contents, allowances)

    return _required(_content_findings(inputs.root, inputs.modes, inputs.document, adapter_imports.candidates, check))


def _measured_rule(inputs: RunInputs, read: architecture.ContractsRead | None, rule: Rule) -> adapter_imports.Measure | Judged:
    """The imports area's one measure, or the verdict that stands in its place: nothing without the contract that carries
    the adapter id, and then no file is read (measured only without a config), or the refusal of `rule` that the measure
    or its read holds."""
    measure = inputs.adapter_measure
    if measure is None:
        return RuleResult([], 0, read is None)
    return measure if isinstance(measure, CannotJudge) else measure.of(rule)


def check_adapter_imports(inputs: RunInputs, read: architecture.ContractsRead | None) -> Judged:
    """The held counts are the baseline's, or the table `--fix` plans where it runs."""
    measure = _measured_rule(inputs, read, Rule.ADAPTER_IMPORT)
    if not isinstance(measure, adapter_imports.Measure):
        return measure
    plan = inputs.planned_ceiling
    baseline = plan.ceiling if isinstance(plan, ratchet.CeilingFix) else _required(inputs.baseline)
    return adapter_imports.judge_counts(measure, None if baseline is None else baseline.adapter_imports)


def check_integration_marker(inputs: RunInputs, read: architecture.ContractsRead | None) -> Judged:
    """The test modules outside the core that reach an adapter and lack the `integration` mark; no baseline holds them."""
    measure = _measured_rule(inputs, read, Rule.INTEGRATION_MARKER)
    return measure.integration if isinstance(measure, adapter_imports.Measure) else measure


def lint_python(
    root: Path, modes: dict[str, str] | CannotJudge, locate_ruff: Callable[[], str], deadline: RunDeadline,
    log: scanners.ScannerLog,
) -> python_lint.Lint:
    """ruff's one run over every tracked regular `.py` file, which python-security and python-print both judge."""
    try:
        return python_lint.lint(root, _required(modes), python_floor.PYTHON_TARGET, locate_ruff, deadline, log)
    except python_lint.UnparsablePython as error:
        raise Unparsable(str(error)) from error
    except python_lint.LintError as error:
        raise CannotJudge(str(error)) from error


def _judge_read[T](read: T | CannotJudge, judge: Callable[[T], Judged]) -> Judged:
    """One rule's verdict on a read shared by the rules of an area; a read that cannot judge refuses every rule, a judge's own refusal only its rule."""
    return read if isinstance(read, CannotJudge) else _attempt(lambda: judge(read))


def check_advisories(
    root: Path, tracked: list[str], document: ConfigDocument | CannotJudge, deadline: RunDeadline,
    log: scanners.ScannerLog, cache: Path | None,
) -> RuleResult:
    """The allowances' `until` is judged against today's date in UTC, read here, once."""
    allowances = _from_config(document, ConfigDocument.advisories)
    locks = {name: checkout.judged(repository.resolve_file, root, name) for name in checkout.on_disk(root, [n for n in tracked if advisories.is_lock(n)])}
    try:
        return advisories.scan(locks, root, allowances, datetime.now(UTC).date(), deadline, log, cache=cache)
    except process.ProcessError as error:
        raise CannotJudge(str(error)) from error


class Outcome(Enum):
    """A rule's or a dry run's verdict, mildest first: the worst verdict of a run decides its exit."""

    CLEAN = "clean"
    MEASURED_ONLY = "measured only"
    WOULD_CHANGE = "would change"
    FINDINGS = "findings"
    UNPARSABLE = Unparsable.label
    CANNOT_JUDGE = CannotJudge.label


class Fix(Enum):
    """What `--fix` does with the ceiling it makes: writes it, or under `--dry-run` only shows it."""

    WRITE = auto()
    DRY_RUN = auto()


DRY_RUN_WORD = "--dry-run"
DRY_RUN_COMMAND = f"{baseline_file.FIX_COMMAND} {DRY_RUN_WORD}"
FIX_RUN_COMMAND = {Fix.WRITE: baseline_file.FIX_COMMAND, Fix.DRY_RUN: DRY_RUN_COMMAND}


@dataclass(frozen=True)
class DryRun:
    """What `--fix` would make of the ceiling, not written."""

    fix: ratchet.CeilingFix

    @property
    def would_change(self) -> bool:
        return self.fix.changed


@dataclass(frozen=True)
class RuleVerdict:
    rule: Rule
    findings: tuple[Finding, ...] = ()
    refusal: CannotJudge | None = None
    measured_only: bool = False
    notes: tuple[Note, ...] = ()
    extent: Extent | None = None

    @property
    def outcome(self) -> Outcome:
        if self.refusal is not None:
            return Outcome(self.refusal.label)
        if self.findings:
            return Outcome.FINDINGS
        return Outcome.MEASURED_ONLY if self.measured_only else Outcome.CLEAN


class Measurement(Enum):
    """How much of an area's judging was only measured: none of it, some of its rules, or all of the rules that judged."""

    ENFORCED = auto()
    PARTLY_MEASURED_ONLY = auto()
    MEASURED_ONLY = auto()


@dataclass(frozen=True)
class AreaVerdict:
    """What the rules of one area said, in run order."""

    area: Area
    verdicts: tuple[RuleVerdict, ...]
    scanner_runs: tuple[ScannerRun, ...] = ()
    ceiling: ratchet.CeilingFix | DryRun | CannotJudge | None = None

    @property
    def outcome(self) -> Outcome:
        severity = list(Outcome)
        outcomes = [verdict.outcome for verdict in self.verdicts]
        if isinstance(self.ceiling, CannotJudge):
            outcomes.append(Outcome(self.ceiling.label))
        if isinstance(self.ceiling, DryRun) and self.ceiling.would_change:
            outcomes.append(Outcome.WOULD_CHANGE)
        return max(outcomes, key=severity.index, default=Outcome.CLEAN)

    @property
    def only_the_fix_refused(self) -> bool:
        """The fix refused and no rule refused but one the fix reads through, with the fix's own reason: the fix reads the tree
        as that rule does, so the one unreadable file stops the fix and not only the check."""
        return isinstance(self.ceiling, CannotJudge) and all(
            verdict.refusal is None or (verdict.rule in baseline_fix.RULES_READ_THROUGH and verdict.refusal.reason == self.ceiling.reason)
            for verdict in self.verdicts
        )

    @property
    def findings(self) -> tuple[Finding, ...]:
        return tuple(finding for verdict in self.verdicts for finding in verdict.findings)

    @property
    def notes(self) -> tuple[Note, ...]:
        return tuple(note for verdict in self.verdicts for note in verdict.notes)

    @property
    def reasons(self) -> tuple[Reason, ...]:
        """The distinct reasons its rules could not judge, equal reasons once, in run order."""
        reasons = [verdict.refusal.reason for verdict in self.verdicts if verdict.refusal is not None]
        if isinstance(self.ceiling, CannotJudge):
            reasons.append(self.ceiling.reason)
        return tuple(dict.fromkeys(reasons))

    @property
    def measurement(self) -> Measurement:
        switched = [verdict for verdict in self.verdicts if verdict.rule.release.decides_measurement]
        judging = [verdict.measured_only for verdict in switched if verdict.refusal is None]
        if judging and all(judging):
            return Measurement.MEASURED_ONLY
        return Measurement.PARTLY_MEASURED_ONLY if any(judging) else Measurement.ENFORCED


@dataclass(frozen=True)
class CheckResult:
    areas: tuple[AreaVerdict, ...]
    tracked_paths: int

    @property
    def verdicts(self) -> tuple[RuleVerdict, ...]:
        return tuple(verdict for area in self.areas for verdict in area.verdicts)

    @property
    def findings(self) -> list[Finding]:
        return [finding for verdict in self.verdicts for finding in verdict.findings]

    @property
    def ceiling(self) -> ratchet.CeilingFix | DryRun | None:
        return next((area.ceiling for area in self.areas if isinstance(area.ceiling, ratchet.CeilingFix | DryRun)), None)

    @property
    def worst(self) -> Outcome:
        severity = list(Outcome)
        return max((area.outcome for area in self.areas), key=severity.index, default=Outcome.CLEAN)


def _attempt[T](check: Callable[[], T]) -> T | CannotJudge:
    """The check's result, or the reason it cannot judge, so one rule's refusal never stops the others."""
    try:
        return check()
    except CannotJudge as refusal:
        return refusal


type Running = Callable[[Area, str], AbstractContextManager[object]]


def _scanned[T](running: Running, area: Area, scanner: str, check: Callable[[], T]) -> T | CannotJudge:
    """The check's `_attempt` under the live line of `scanner`, which is down again before the area's row can print."""
    with running(area, scanner):
        return _attempt(check)


type Judged = RuleResult | python_floor.FloorResult | list[Finding] | CannotJudge
type AreaReport = Callable[[AreaVerdict, int], None]


def _rule_verdict(rule: Rule, judged: Judged) -> RuleVerdict:
    """The verdict of the rule a check judges; a check that cannot judge leaves its rule unjudged."""
    if isinstance(judged, CannotJudge):
        return RuleVerdict(rule, refusal=judged)
    findings = judged if isinstance(judged, list) else judged.findings
    foreign = sorted({finding.rule for finding in findings} - {rule})
    if foreign:
        raise ValueError(f"a check judging {rule} returned findings under {', '.join(foreign)}")
    if isinstance(judged, RuleResult):
        return RuleVerdict(rule, tuple(findings), measured_only=judged.measured_only, notes=judged.notes, extent=judged.extent)
    return RuleVerdict(rule, tuple(findings), notes=() if isinstance(judged, list) else judged.notes)


def _area_verdict(
    area: Area, judged: Mapping[Rule, Judged], runs: Sequence[ScannerRun] = (), ceiling: ratchet.CeilingFix | DryRun | CannotJudge | None = None
) -> AreaVerdict:
    return AreaVerdict(area, tuple(_rule_verdict(rule, judged[rule]) for rule in Rule if rule.area is area and rule in judged), tuple(runs), ceiling)


def _judge_baseline_rules(
    sources: dict[str, bytes] | CannotJudge,
    baseline: baseline_file.Baseline | None | CannotJudge,
    document: ConfigDocument | CannotJudge,
    tracked: frozenset[str],
) -> tuple[RuleResult | CannotJudge, RuleResult | CannotJudge]:
    """The size and clone verdicts, both from one measurement of the tree and one read of the baseline."""
    if isinstance(sources, CannotJudge):
        return sources, sources
    if isinstance(baseline, CannotJudge):
        return baseline, baseline
    tree = ratchet.measure(sources)
    size = _attempt(lambda: ratchet.check_size(tree, baseline, _from_config(document, ConfigDocument.generated), tracked))
    return size, _attempt(lambda: clones.check_clones(tree, sources, baseline))


def _content_findings[T: list[Finding] | RuleResult | adapter_imports.Measure](
    root: Path,
    modes: dict[str, str] | CannotJudge,
    document: ConfigDocument | CannotJudge,
    candidates: Callable[[dict[str, str]], list[str]],
    check: Callable[..., T],
) -> T | CannotJudge:
    """The verdict of a rule over the index modes and the contents of the files `candidates` names."""

    def judge() -> T:
        indexed = _required(modes)
        contents = checkout.read_bytes_on_disk(root, candidates(indexed))
        try:
            return check(indexed, contents, _from_config(document, ConfigDocument.layout))
        except layout.UnparsableTestModule as error:
            raise Unparsable(str(error)) from error

    return _attempt(judge)


@dataclass(frozen=True)
class RunInputs:
    """What every area of one run reads: the repository and what the door injected. Each shared read happens once,
    when the first area that needs it asks, so a run of other areas never starts it."""

    root: Path
    tracked: list[str]
    locate_ruff: Callable[[], str]
    locate_zizmor: Callable[[], str]
    running: Running
    verbose: bool
    fix: Fix | None
    deadline: RunDeadline
    cache: Path | None  # quality's user cache directory, where the advisory databases are kept

    @cached_property
    def document(self) -> ConfigDocument | CannotJudge:
        """The config, parsed once; each rule reads its own table of it."""
        return _attempt(lambda: _read_document(self.root))

    @cached_property
    def modes(self) -> dict[str, str] | CannotJudge:
        return _attempt(lambda: checkout.index_modes(self.root))

    @cached_property
    def python_sources(self) -> dict[str, bytes] | CannotJudge:
        """The tracked regular Python files, read once for the rules of the code area that parse their texts."""
        return _attempt(lambda: checkout.read_bytes_on_disk(self.root, python_lint.candidates(_required(self.modes))))

    @cached_property
    def import_contracts(self) -> architecture.ContractsRead | None | CannotJudge:
        """The import contracts and the one import graph that every rule of the imports area judges."""
        return _attempt(lambda: read_import_contracts(self.root, self.tracked))

    @cached_property
    def sources(self) -> dict[str, bytes] | CannotJudge:
        """The tracked files the debt rules measure, read once."""
        return _attempt(lambda: ratchet.read_sources(self.root, self.tracked))

    @cached_property
    def markdown(self) -> spec_definitions.Markdown:
        """The spec rules the tracked Markdown files define, which `spec-citation` and `spec-length` both judge, read once."""
        return spec_definitions.read_markdown(self.root, self.tracked)

    @cached_property
    def baseline(self) -> baseline_file.Baseline | None | CannotJudge:
        """The baseline on disk, which the debt rules and the adapter-import rule hold the tree to."""
        return _attempt(lambda: judged_baseline(self.root))

    @cached_property
    def adapter_measure(self) -> adapter_imports.Measure | None | CannotJudge:
        """The marked modules and findings of the adapter-import rule, which the imports area judges against the held
        counts and `--fix` records."""
        return _attempt(lambda: _measure_adapter_imports(self))

    @cached_property
    def planned_ceiling(self) -> ratchet.CeilingFix | CannotJudge | None:
        """The ceiling `--fix` plans, None without it: the debt area writes it, the imports area judges against it."""
        sources, baseline = self.sources, self.baseline
        if self.fix is None or isinstance(sources, CannotJudge) or isinstance(baseline, CannotJudge):
            return None
        return _attempt(lambda: baseline_fix.fix_ceiling(
            self.root, self.tracked, sources, baseline,
            lambda: _from_config(self.document, ConfigDocument.generated),
            _adapter_counts(self),
            dry_run=self.fix is Fix.DRY_RUN, rerun_command=FIX_RUN_COMMAND[self.fix],
        ))

    @cached_property
    def logline_declared(self) -> bool | CannotJudge:
        """Whether the root `pyproject.toml` declares logline."""
        return _attempt(lambda: logging_rule.declares_logline(self.root, self.tracked))

    @cached_property
    def program_owners(self) -> tuple[ProgramOwner, ...]:
        """The `[[program.owner]]` entries, each naming tracked files and a command of a tracked pyproject, once."""
        entries = _from_config(self.document, ConfigDocument.program)
        return program_owners.require_resolvable(entries, self.modes, partial(_pyproject_contents, self.root))

    @cached_property
    def catalogs(self) -> catalog_rules.Catalogs | None | CannotJudge:
        """The catalogs declaration of the root `pyproject.toml`, None where it declares none."""
        return _attempt(lambda: catalog_rules.read_catalogs(self.root, self.tracked))


def _covered_result(inputs: RunInputs, check: Callable[[catalog_rules.Catalogs], RuleResult]) -> Judged | None:
    """The verdict of a rule that only a covered repository gets, None for one that is not covered."""
    catalogs = inputs.catalogs
    if catalogs is None or isinstance(catalogs, CannotJudge):
        return catalogs
    return _attempt(lambda: check(catalogs))


def _check_logging(linted: python_lint.Lint) -> RuleResult:
    """The logging rule over the texts as Python reads them, which carry no byte order mark ruff's text keeps."""
    return logging_rule.check_logging(
        {name: text.removeprefix(python_lint.BYTE_ORDER_MARK) for name, text in linted.texts.items()}
    )


def _judge_logging(inputs: RunInputs, lint: python_lint.Lint | CannotJudge) -> Judged | None:
    """The logging rule's verdict, None for a repository that does not declare logline; the declaration is read before any file."""
    declared = inputs.logline_declared
    if declared is False:
        return None
    if isinstance(declared, CannotJudge):
        return declared
    return _attempt(lambda: python_lint.judged(lint, _check_logging))


def _judge_files(inputs: RunInputs) -> AreaVerdict:
    root, tracked, document, modes = inputs.root, inputs.tracked, inputs.document, inputs.modes
    literal = _covered_result(inputs, lambda _: literal_text.check_literal_text(root, tracked))
    locator = _covered_result(inputs, lambda catalogs: locator_text.check_locator_text(root, tracked, catalogs))
    return _area_verdict(
        Area.FILES,
        {
            **({} if literal is None else {Rule.LITERAL_TEXT: literal}),
            **({} if locator is None else {Rule.LOCATOR_TEXT: locator}),
            Rule.ENV_FILE: env_file.check_env_files(tracked),
            Rule.COMPOSE_PORT: _attempt(lambda: compose.check_compose_ports(root, tracked, _from_config(document, ConfigDocument.compose))),
            Rule.CLAUDE_MD: _attempt(lambda: agent_guidance.check_claude_md(root, tracked)),
            Rule.AGENTS_MD: _attempt(
                lambda: agent_guidance.check_agents_md(
                    root, tracked, checkout.github_repositories(root), _from_config(document, ConfigDocument.layout)
                )
            ),
            Rule.ROOT_LAYOUT: _attempt(lambda: root_layout.check_root_layout(tracked, _from_config(document, ConfigDocument.root))),
            Rule.FILE_SUFFIX: _attempt(lambda: layout.check_file_suffix(_required(modes), _from_config(document, ConfigDocument.layout))),
            Rule.SCRIPT_NAME: _content_findings(root, modes, document, layout.script_candidates, layout.check_script_name),
            Rule.SCRIPT_HEADER: _content_findings(root, modes, document, layout.script_candidates, layout.check_script_header),
            Rule.TEST_LAYOUT: _attempt(lambda: layout.check_test_layout(_required(modes), _from_config(document, ConfigDocument.layout))),
            Rule.TEST_IMPORT: _content_findings(root, modes, document, layout.test_import_candidates, layout.check_test_import),
            Rule.PYTHON_FLOOR: _attempt(lambda: _python_floor_result(root, modes, document)),
            Rule.NAMING: _attempt(lambda: _naming_findings(root, modes)),
        },
    )


def _adapter_counts(inputs: RunInputs) -> Callable[[], Mapping[str, int] | None]:
    """The measured counts of marked modules per directory, None without the contract; a read that cannot judge raises."""

    def counts() -> Mapping[str, int] | None:
        measure = _required(inputs.adapter_measure)
        return None if measure is None else _required(measure.of(Rule.ADAPTER_IMPORT)).counts

    return counts


def _written(inputs: RunInputs, made: ratchet.CeilingFix) -> ratchet.CeilingFix | DryRun:
    """The ceiling `--fix` made, written under a write fix, wrapped as a dry run under `--dry-run`."""
    fix = baseline_fix.written(inputs.root, made, write=inputs.fix is Fix.WRITE)
    return DryRun(fix) if inputs.fix is Fix.DRY_RUN else fix


def _judge_debt(inputs: RunInputs) -> AreaVerdict:
    sources = inputs.sources
    baseline = sources if isinstance(sources, CannotJudge) else inputs.baseline
    ceiling = None
    if inputs.fix is not None and not isinstance(baseline, CannotJudge):
        planned = inputs.planned_ceiling
        ceiling = _attempt(lambda: _written(inputs, planned)) if isinstance(planned, ratchet.CeilingFix) else planned
    made = ceiling.fix if isinstance(ceiling, DryRun) else ceiling
    fixed = isinstance(made, ratchet.CeilingFix)
    size, clone = _judge_baseline_rules(
        sources, made.ceiling if fixed else baseline, inputs.document, frozenset(inputs.tracked)
    )
    if fixed:
        size = ratchet.after_fix(_required(size), baseline_fix.reported(made, planned=isinstance(ceiling, DryRun)))  # the config was read and the tree is complete
    timeouts = _attempt(
        lambda: job_timeout.check_job_timeouts(inputs.root, inputs.tracked, made.ceiling if fixed else _required(inputs.baseline))
    )
    held = None if isinstance(baseline, CannotJudge) else baseline  # a baseline that cannot be read refuses size and clone, so the area is refused and `test-twin` only reports
    if fixed:
        held = made.ceiling
    twin = sources if isinstance(sources, CannotJudge) else _attempt(lambda: twins.check_test_twins(sources, inputs.tracked, held))
    citations = sources if isinstance(sources, CannotJudge) else _attempt(
        lambda: spec_citations.check_spec_citations(
            inputs.markdown, inputs.tracked, sources, comment_citations.read_comment_heads(inputs.root, inputs.tracked),
            _from_config(inputs.document, ConfigDocument.spec_citations),
        )
    )
    judged: dict[Rule, Judged] = {
        Rule.SIZE: size, Rule.CLONE: clone, Rule.JOB_TIMEOUT: timeouts, Rule.TEST_TWIN: twin, Rule.SPEC_CITATION: citations,
        Rule.SPEC_LENGTH: _attempt(lambda: spec_length.check_spec_length(inputs.root, inputs.markdown)),
    }
    return _area_verdict(Area.DEBT, judged, ceiling=ceiling)


def _judge_imports(inputs: RunInputs) -> AreaVerdict:
    read = inputs.import_contracts
    return _area_verdict(Area.IMPORTS, {
        Rule.IMPORT_CONTRACT: _judge_read(read, check_import_contract),
        Rule.ADAPTER_IMPORT: _judge_read(read, partial(check_adapter_imports, inputs)),
        Rule.INTEGRATION_MARKER: _judge_read(read, partial(check_integration_marker, inputs)),
    })


def _judge_secrets(inputs: RunInputs) -> AreaVerdict:
    runs, log = scanners.run_log(inputs.verbose)
    leak = _scanned(
        inputs.running, Area.SECRETS, scanners.GITLEAKS,
        lambda: scanners.check_secrets(inputs.root, _from_config(inputs.document, ConfigDocument.secrets), layout.test_import_candidates, inputs.deadline, log),
    )
    return _area_verdict(Area.SECRETS, {Rule.LEAK: leak}, runs)


def _judge_workflows(inputs: RunInputs) -> AreaVerdict:
    runs, log = scanners.run_log(inputs.verbose)
    judged = {
        rule: _scanned(
            inputs.running,
            Area.WORKFLOWS,
            scanner.name,
            partial(scanners.check_workflows, inputs.root, rule, inputs.tracked, inputs.locate_zizmor, inputs.deadline, log),
        )
        for rule, scanner in scanners.WORKFLOW_SCANNERS.items()
    }
    judged[Rule.PR_CONCURRENCY] = _attempt(lambda: pr_concurrency.check_pr_concurrency(inputs.root, inputs.tracked))
    judged[Rule.PR_WORKFLOWS] = _attempt(lambda: pr_workflows.check_pr_workflows(inputs.root, inputs.tracked, _from_config(inputs.document, ConfigDocument.workflow)))
    judged[Rule.PYTEST_WORKERS] = _attempt(lambda: pytest_workers.check_pytest_workers(inputs.root, inputs.tracked))
    judged[Rule.LIVE_LAYER] = _attempt(lambda: live_layer.check_live_layer(inputs.root, inputs.tracked))
    judged[Rule.RUNTIME_INSTALL] = _attempt(lambda: runtime_install.check_runtime_install(inputs.root, inputs.tracked))
    judged[Rule.PIN_LAG] = _attempt(lambda: pin_lag.check_pin_lag(inputs.root, inputs.deadline, datetime.now(UTC)))
    judged[Rule.CATALOG_CHECK] = _attempt(lambda: catalog_rules.check_catalog_call(inputs.root, inputs.tracked))
    judged[Rule.RENDER_PASS] = _attempt(lambda: render_pass.check_render_pass(
        inputs.root, inputs.tracked, lambda: _from_config(inputs.document, ConfigDocument.render_pass_job), lambda: _from_config(inputs.document, ConfigDocument.mandatory_jobs),
    ))
    judged[Rule.COVERAGE_JOIN] = _attempt(lambda: coverage_join.check_coverage_join(inputs.root, inputs.tracked, lambda: _from_config(inputs.document, ConfigDocument.mandatory_jobs)))
    judged[Rule.DEPENDABOT_UPDATES] = _attempt(lambda: dependabot_updates.check_dependabot_updates(inputs.root, inputs.tracked))
    return _area_verdict(Area.WORKFLOWS, judged, runs)


def _judge_pytest_configurations(inputs: RunInputs) -> dict[Rule, RuleResult | CannotJudge]:
    """The rules over the pyprojects' pytest tables, which are read once; each refuses with the reason they cannot be read."""
    pyprojects = _attempt(lambda: _pyproject_contents(inputs.root, _required(inputs.modes)))
    checks = {
        Rule.PYTEST_RANDOM: pytest_random.check_pytest_random,
        Rule.PYTEST_DURATIONS: pytest_durations.check_pytest_durations,
        Rule.COVERAGE_FLOOR: coverage_floor.check_coverage_floor,
    }
    return {
        rule: pyprojects if isinstance(pyprojects, CannotJudge) else _attempt(partial(check, inputs.root, inputs.tracked, pyprojects))
        for rule, check in checks.items()
    }


def _judge_dependencies(inputs: RunInputs) -> AreaVerdict:
    runs, log = scanners.run_log(inputs.verbose)
    advisory = _scanned(
        inputs.running, Area.DEPENDENCIES, scanners.OSV_SCANNER,
        partial(check_advisories, inputs.root, inputs.tracked, inputs.document, inputs.deadline, log, inputs.cache),
    )
    fleet_source = _attempt(lambda: fleet_sources.check_fleet_sources(inputs.root, inputs.tracked))
    vitest_random_result = _attempt(
        lambda: vitest_random.check_vitest_random(inputs.root, inputs.tracked, _package_json_contents(inputs.root, _required(inputs.modes)))
    )
    node_test_random_result = _attempt(lambda: node_test_random.check_node_test_random(inputs.root, inputs.tracked))
    rules = {
        Rule.ADVISORY: advisory, Rule.FLEET_SOURCE: fleet_source, **_judge_pytest_configurations(inputs),
        Rule.VITEST_RANDOM: vitest_random_result, Rule.NODE_TEST_RANDOM: node_test_random_result,
    }
    return _area_verdict(Area.DEPENDENCIES, rules, runs)


def _judge_code(inputs: RunInputs) -> AreaVerdict:
    runs, log = scanners.run_log(inputs.verbose)
    lint = _scanned(
        inputs.running, Area.CODE, scanners.RUFF,
        lambda: lint_python(inputs.root, inputs.modes, inputs.locate_ruff, inputs.deadline, log),
    )
    logging_verdict = _judge_logging(inputs, lint)
    judged = {
        Rule.PYTHON_SECURITY: _attempt(lambda: python_lint.judged(lint, lambda linted: python_lint.judge_security(
            linted, _from_config(inputs.document, ConfigDocument.marker), inputs.program_owners, datetime.now(UTC).date()))),
        Rule.PYTHON_PRINT: _attempt(lambda: python_lint.judged(
            lint, lambda linted: python_lint.judge_print(linted, inputs.program_owners))),
        **({} if logging_verdict is None else {Rule.LOGGING: logging_verdict}),
        Rule.PRIVATE_NAME: _attempt(
            lambda: private_names.check_private_names(_required(inputs.modes), _required(inputs.python_sources))
        ),
        Rule.DEAD_CODE: _attempt(
            lambda: dead_code.check_dead_code(
                _required(inputs.modes), _required(inputs.python_sources), _pyproject_contents(inputs.root, _required(inputs.modes)),
                _from_config(inputs.document, ConfigDocument.dead),
            )
        ),
    }
    return _area_verdict(Area.CODE, judged, runs)


AREA_JUDGES: Mapping[Area, Callable[[RunInputs], AreaVerdict]] = {
    Area.FILES: _judge_files,
    Area.DEBT: _judge_debt,
    Area.IMPORTS: _judge_imports,
    Area.SECRETS: _judge_secrets,
    Area.WORKFLOWS: _judge_workflows,
    Area.DEPENDENCIES: _judge_dependencies,
    Area.CODE: _judge_code,
}


def _judged_areas(inputs: RunInputs, selected: frozenset[Area]) -> Iterator[AreaVerdict]:
    """Each selected area as its last rule ends, in the order the rows stand."""
    return (AREA_JUDGES[area](inputs) for area in Area if area in selected)


def judge_repository(
    root: Path, locate_ruff: Callable[[], str], locate_zizmor: Callable[[], str], report_area: AreaReport, running: Running,
    verbose: bool = False,
    named: Iterable[Area] = (),
    fix: Fix | None = None,
    monotonic: Callable[[], float] = time.monotonic,
    cache: Path | None = None,
) -> CheckResult:
    """Judges every active rule of the areas `named`, of all of them where none is, over the repository `root` lies
    in, area by area in row order, and hands each finished area and the count of tracked paths to `report_area`;
    `running` holds the live line up around each scanner, and `verbose` keeps what each scanner said; `cache` is where
    the advisory databases are kept, None keeping none. Only one git cannot list stops the run."""
    root = checkout.work_tree_top(root)
    tracked = checkout.tracked_files(root)
    tracked_paths = len(set(tracked))
    inputs = RunInputs(
        root, tracked, locate_ruff, locate_zizmor, running, verbose, fix, RunDeadline.starting(monotonic), cache
    )
    areas: list[AreaVerdict] = []
    for area in _judged_areas(inputs, frozenset(named) or frozenset(Area)):
        report_area(area, tracked_paths)
        areas.append(area)
    return CheckResult(tuple(areas), tracked_paths)


type StagedScan = Callable[[Path, RunDeadline, scanners.ScannerLog], RuleResult]


def _check_staged_change(scan: StagedScan, root: Path, deadline: RunDeadline, log: scanners.ScannerLog) -> RuleResult:
    try:
        return scan(root, deadline, log)
    except process.ProcessError as error:
        raise CannotJudge(str(error)) from error


def judge_staged_change(
    root: Path, scan: StagedScan, report_area: AreaReport, running: Running, verbose: bool = False,
    monotonic: Callable[[], float] = time.monotonic,
) -> CheckResult:
    """Judges the secrets of what the next commit records and nothing else: `scan` comes from the door, because `staged`
    lies beside this module. Its one area counts no tracked path, which only `files` prints."""
    checkout.work_tree_top(root)  # the start check alone: a relative GIT_DIR names itself from the folder the hook stands in, so `scan` gets that folder
    runs, log = scanners.run_log(verbose)
    deadline = RunDeadline.starting(monotonic)
    leak = _scanned(running, Area.SECRETS, scanners.GITLEAKS, lambda: _check_staged_change(scan, root, deadline, log))
    area = _area_verdict(Area.SECRETS, {Rule.LEAK: leak}, runs)
    report_area(area, 0)
    return CheckResult((area,), 0)
