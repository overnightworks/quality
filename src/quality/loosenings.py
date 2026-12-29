from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date
from functools import partial
from operator import attrgetter

from quality import architecture
from quality.architecture import PullTree
from quality.baseline_file import BASELINE_PATH, Baseline
from quality.config import (
    AdvisoryAllowance,
    BaseSettings,
    Declaration,
    GateSettings,
    GeneratedFile,
    ImplementedDocument,
    LegacyMode,
)
from quality.config_allowances import (
    CoverageAllowance,
    DeadAllowance,
    DeadLibrary,
    LayoutAllowance,
    MarkerAllowance,
    RootAllowance,
    SonarAllowance,
)
from quality.config_entries import Ruling
from quality.output import SEPARATOR
from quality.ratchet import NO_RENAMES, Renames
from quality.ratchet_follow import (
    added_pairs,
    carried_base,
    moved_path,
    named_paths,
    raised_adapter_counts,
    raised_entries,
    raised_job_limits,
    raised_twin_counts,
)
from quality.sides import BaseSide, Side

SHA_PREFIX_LENGTH = 12
UNRULED_FIX = "write the operator's ruling that lets it in on the entry in quality/config.toml, its item and its date"
LATER_UNTIL = "later until"
LATER_DATE_FIX = (
    "write the operator's ruling for the {change} on the entry in quality/config.toml, its item and a date after {date}"
)


@dataclass(frozen=True)
class Loosening:
    """One way the head loosens the gate against its base; `what` is the raw text, before any escaping, and `fix` what
    an undeclared one needs beyond a `[[gate.loosened]]` entry (empty where that entry is the fix)."""

    what: str
    declaration: Declaration | None
    fix: str = ""


def collect_loosenings(
    head: Side, base: BaseSide, renames: Renames, pull_tree: PullTree | None
) -> tuple[tuple[Loosening, ...], tuple[Declaration, ...]]:
    """Each loosening, bound to the head's new declaration of it; a declaration the base holds already binds nothing.
    An advisory, marker, sonar, dead or coverage allowance, a dead library, a generated file and an implemented document declare their own loosening, so no [[gate.loosened]] entry binds one, except an allowance whose later until, higher count or lower floor carries no later date, which has no declaration and an undeclared fix line; a
    secret allowance, which carries no item or date, is declared by a [[gate.loosened]] entry like a removed job. An added
    root or layout entry declares itself by the ruling written on it and, without one, asks for it."""
    whats = [removal(name) for name in base.settings.mandatory_jobs if name not in head.settings.mandatory_jobs]
    if base.settings.legacy is LegacyMode.FAIL and head.settings.legacy is not LegacyMode.FAIL:
        whats.append(f"legacy {base.settings.legacy.value} → {head.settings.legacy.value}")
    if base.settings.sonar and not head.settings.sonar:
        whats.append("sonar true → false")
    renames = renames if pull_tree is None else pull_tree.renames
    whats += _baseline_loosenings(base.baseline, head.baseline, renames)
    whats += architecture.contract_loosenings(base.contracts, head.contracts, pull_tree)
    whats += _secret_allowance_loosenings(base.settings, head.settings)
    new = {
        declaration.what: declaration
        for declaration in head.settings.loosened
        if declaration not in base.settings.loosened
    }
    loosened = set(whats)
    stale = tuple(declaration for what, declaration in new.items() if what not in loosened)
    own = (Loosening(what, new.get(what)) for what in whats)
    return (*own, *_allowance_loosenings(base.settings, head.settings), *_self_declared_loosenings(base.settings, head.settings, renames)), stale


def _secret_allowance_loosenings(base: BaseSettings, head: GateSettings) -> list[str]:
    """Each head secret allowance whose rule, file and value the base lacks, named by the first 12 hex digits of the hash."""
    inherited = set(base.secret_allowances)
    return [
        f"secret allowance adds {allowance.rule} in {allowance.file}{SEPARATOR}sha256 {allowance.secret_sha256[:SHA_PREFIX_LENGTH]}"
        for allowance in head.secret_allowances
        if allowance not in inherited
    ]


def _allowance_loosenings(base: BaseSettings, head: GateSettings) -> list[Loosening]:
    """Each head allowance the base lacks, declared by its own item and date; one whose `until`, marker or dead allowance's
    `count` or coverage allowance's `floor` the head moves looser is declared only by a `date` later than the base entry's."""
    return [
        *_advisory_loosenings(base, head),
        *_marker_loosenings(base, head),
        *_sonar_loosenings(base, head),
        *_coverage_loosenings(base, head),
        *_dead_loosenings(base, head),
    ]


def _compared_loosenings[Allowance: AdvisoryAllowance | SonarAllowance | CoverageAllowance | DeadAllowance](
    held: Iterable[Allowance],
    head: Iterable[Allowance],
    added: Callable[[Allowance], str],
    looser: Callable[[Allowance, Allowance], bool],
    moved: Callable[[Allowance], str],
    change: str,
) -> list[Loosening]:
    """Each head allowance of one kind whose `key` the base lacks, and each that is `looser` than the base's entry of that key."""
    held_by_key = {allowance.key: allowance for allowance in held}
    loosenings = []
    for allowance in head:
        base_entry = held_by_key.get(allowance.key)
        if base_entry is None:
            loosenings.append(_declared(added(allowance), allowance))
        elif looser(allowance, base_entry):
            loosenings.append(_later_dated(moved(allowance), allowance, base_entry.date, change))
    return loosenings


def _later_until(allowance: AdvisoryAllowance | SonarAllowance, base_entry: AdvisoryAllowance | SonarAllowance) -> bool:
    return allowance.until > base_entry.until


def _advisory_loosenings(base: BaseSettings, head: GateSettings) -> list[Loosening]:
    return _compared_loosenings(
        base.advisory_allowances,
        head.advisory_allowances,
        lambda allowance: f"advisory allowance adds {allowance.id} in {allowance.lock} until {allowance.until.isoformat()}",
        _later_until,
        lambda allowance: f"advisory allowance extends {allowance.id} in {allowance.lock} to {allowance.until.isoformat()}",
        LATER_UNTIL,
    )


def _sonar_loosenings(base: BaseSettings, head: GateSettings) -> list[Loosening]:
    """A changed path or rule, or a renamed file, is a new entry."""
    return _compared_loosenings(
        base.sonar_allowances,
        head.sonar_allowances,
        lambda allowance: f"sonar allowance adds {allowance.rule} in {allowance.path} until {allowance.until.isoformat()}",
        _later_until,
        lambda allowance: f"sonar allowance extends {allowance.rule} in {allowance.path} to {allowance.until.isoformat()}",
        LATER_UNTIL,
    )


def _coverage_loosenings(base: BaseSettings, head: GateSettings) -> list[Loosening]:
    """Each head `[[coverage.allow]]` entry the base lacks, and each whose floor the head lowers. A changed path or a renamed
    file is a new entry."""
    return _compared_loosenings(
        base.coverage_allowances,
        head.coverage_allowances,
        lambda allowance: f"coverage allowance adds {allowance.path} at {allowance.floor} until {allowance.ends}",
        lambda allowance, base_entry: allowance.floor < base_entry.floor,
        lambda allowance: f"coverage allowance lowers {allowance.path} to {allowance.floor}",
        "lower floor",
    )


def _marker_loosenings(base: BaseSettings, head: GateSettings) -> list[Loosening]:
    held_by_key = {allowance.key: allowance for allowance in base.marker_allowances}
    loosenings = []
    for allowance in head.marker_allowances:
        held = held_by_key.get(allowance.key)
        named = f"{allowance.tool} {allowance.rule} in {allowance.path}"
        if held is None:
            added = SEPARATOR.join((f"marker allowance adds {named}", f"{allowance.count} until {allowance.until.isoformat()}"))
            loosenings.append(_declared(added, allowance))
            continue
        if allowance.count > held.count:
            loosenings.append(_later_dated(f"marker allowance raises {named} to {allowance.count}", allowance, held.date, "higher count"))
        if allowance.until > held.until:
            loosenings.append(_later_dated(f"marker allowance extends {named} to {allowance.until.isoformat()}", allowance, held.date, LATER_UNTIL))
    return loosenings


def _dead_loosenings(base: BaseSettings, head: GateSettings) -> list[Loosening]:
    """Each head `[[dead.allow]]` entry the base lacks, and each whose count the head raises; each head `[[dead.library]]`
    the base lacks. A renamed file or a changed name is a new entry."""
    loosenings = _compared_loosenings(
        base.dead_allowances,
        head.dead_allowances,
        lambda allowance: SEPARATOR.join((f"dead allowance adds {allowance.name} in {allowance.path}", str(allowance.count))),
        lambda allowance, base_entry: allowance.count > base_entry.count,
        lambda allowance: f"dead allowance raises {allowance.name} in {allowance.path} to {allowance.count}",
        "higher count",
    )
    held_modules = {library.module for library in base.dead_libraries}
    loosenings += [
        _declared(f"dead library adds {library.module}", library)
        for library in head.dead_libraries
        if library.module not in held_modules
    ]
    return loosenings


def _declared(
    what: str, allowance: AdvisoryAllowance | MarkerAllowance | SonarAllowance | CoverageAllowance | DeadAllowance | DeadLibrary
) -> Loosening:
    return Loosening(what, Declaration(what, allowance.item, allowance.date, allowance.reason))


def _later_dated(
    what: str, allowance: AdvisoryAllowance | MarkerAllowance | SonarAllowance | CoverageAllowance | DeadAllowance, held_date: date, change: str
) -> Loosening:
    """The one rule that lets an allowance loosen what the base holds: its own ruling declares the change only on a date
    later than the base entry's, else the line is undeclared and asks for that ruling."""
    if allowance.date <= held_date:
        return Loosening(what, None, LATER_DATE_FIX.format(change=change, date=held_date.isoformat()))
    return _declared(what, allowance)


type DeclaringEntry = GeneratedFile | ImplementedDocument | RootAllowance | LayoutAllowance


@dataclass(frozen=True)
class _SelfDeclaring:
    """One kind of entry that is a loosening by itself: the line the verdict prints for an added one, filled from the
    entry's fields; where the settings hold the head's entries and which identities the base holds; the path and qualifier that tell an entry from another; the
    ruling that lets it in (None where a person has not written it); and whether git's renames move its path."""

    line: str
    entries: Callable[[GateSettings], Iterable[DeclaringEntry]]
    held: Callable[[BaseSettings], Iterable[tuple[str, str]]]
    identity: Callable[[DeclaringEntry], tuple[str, str]]
    ruling: Callable[[DeclaringEntry], Ruling | None]
    carries_renames: bool = False


def _path_alone(entry: GeneratedFile | ImplementedDocument) -> tuple[str, str]:
    return entry.path, ""


def _own_ruling(entry: GeneratedFile | ImplementedDocument) -> Ruling:
    return Ruling(entry.item, entry.date)


_SELF_DECLARING = (
    _SelfDeclaring(
        "size leaves out generated file {path}", lambda settings: settings.generated_files,
        lambda settings: map(_path_alone, settings.generated_files), _path_alone, _own_ruling,
    ),
    _SelfDeclaring(
        "spec citation leaves {path} to its implementers", lambda settings: settings.implemented_documents,
        lambda settings: map(_path_alone, settings.implemented_documents), _path_alone, _own_ruling,
    ),
    _SelfDeclaring(
        "root allowance adds {entry} until {ends}", lambda settings: settings.root_allowances,
        lambda settings: map(attrgetter("identity"), settings.root_allowances), attrgetter("identity"), attrgetter("ruling"),
        carries_renames=True,
    ),
    _SelfDeclaring(
        "layout allowance adds {path} for {rule} until {ends}", lambda settings: settings.layout_allowances,
        lambda settings: map(attrgetter("identity"), settings.layout_allowances), attrgetter("identity"), attrgetter("ruling"),
        carries_renames=True,
    ),
)


def _added(kind: _SelfDeclaring, base: BaseSettings, head: GateSettings, renames: Renames) -> list[DeclaringEntry]:
    """The head's entries of one kind whose identity the base lacks; where the kind carries renames, a base entry whose
    path git renamed also holds the new path unless the head still declares the old one."""
    entries = list(kind.entries(head))
    held = set(kind.held(base))
    if kind.carries_renames:
        kept = {kind.identity(entry)[0] for entry in entries}
        held |= {(moved, qualifier) for path, qualifier in held if (moved := moved_path(path, renames, kept)) is not None}
    return [entry for entry in entries if kind.identity(entry) not in held]


def renames_can_change(base: BaseSide | None, head: Side) -> bool:
    """Whether the head holds an entry of a rename-carrying table whose identity the base lacks, the one case where the
    renames can change the judgement of those tables: a rename only moves a base entry, so an entry the base holds
    stays held."""
    return base is not None and any(
        _added(kind, base.settings, head.settings, NO_RENAMES) for kind in _SELF_DECLARING if kind.carries_renames
    )


def _self_declared_loosenings(base: BaseSettings, head: GateSettings, renames: Renames) -> list[Loosening]:
    """Each head entry the base does not hold, of each self-declaring kind: declared by the ruling it carries, else
    undeclared with the fix that asks for one."""
    loosenings = []
    for kind in _SELF_DECLARING:
        for entry in _added(kind, base, head, renames):
            what = kind.line.format_map(vars(entry))
            ruling = kind.ruling(entry)
            loosenings.append(
                Loosening(what, None, UNRULED_FIX) if ruling is None else Loosening(what, Declaration(what, ruling.item, ruling.date, entry.reason))
            )
    return loosenings


def removal(name: str) -> str:
    return f'mandatory job "{name}" removed'


def _baseline_loosenings(base: Baseline | None, head: Baseline | None, renames: Renames) -> list[str]:
    """Without a base baseline any head one is adoption; with one, the head may only lower or drop entries, pairs and job
    limits.

    A head entry in a file git renamed is held against the base entry under the old path; it is still named, and
    declared, under its head path.

    A base `[clones]`, `[job_minutes]` or `[test_twins]` table is held the same way: the head keeps it, and a base
    without one lets the head introduce it. A base `[adapter_imports]` table the head drops holds 0 there, which is a
    fall. The tables are judged apart, so a base without one never skips another. A renamed test module that carries
    the registered mark at the head moves one adapter import count with it.
    """
    if base is None:
        return []
    if head is None:
        return [f"{BASELINE_PATH} removed"]
    base = carried_base(base, renames, named_paths(head))
    lines = [f"size baseline {entry.describe()}" for entry in raised_entries(base.size, head.size)]
    return [*lines, *(line for held in _HELD_TABLES for line in held(base, head))]


def _table_loosenings[Table](
    noun: str,
    table: Callable[[Baseline], Table | None],
    loosened: Callable[[Table, Table], list[str]],
    base: Baseline,
    head: Baseline,
    *,
    when_missing: Table | None = None,
) -> list[str]:
    """One held table: nothing where the base has none, the removal where the head drops it, else what the head loosens.

    A table that holds `when_missing` where it is absent has no removal: the head without it is judged as holding that.
    """
    base_table, head_table = table(base), table(head)
    if base_table is None:
        return []
    if head_table is None:
        if when_missing is None:
            return [f"{noun} removed"]
        head_table = when_missing
    return [f"{noun} {change}" for change in loosened(base_table, head_table)]


_HELD_TABLES: tuple[Callable[[Baseline, Baseline], list[str]], ...] = (
    partial(
        _table_loosenings,
        "clone baseline",
        lambda baseline: baseline.clones,
        lambda base, head: [f"adds {pair.label}" for pair in added_pairs(base, head)],
    ),
    partial(
        _table_loosenings,
        "job limit baseline",
        lambda baseline: baseline.job_minutes,
        lambda base, head: [entry.describe() for entry in raised_job_limits(base, head)],
    ),
    partial(
        _table_loosenings,
        "adapter import baseline",
        lambda baseline: baseline.adapter_imports,
        lambda base, head: [entry.describe() for entry in raised_adapter_counts(base, head)],
        when_missing={},
    ),
    partial(
        _table_loosenings,
        "test twin baseline",
        lambda baseline: baseline.test_twins,
        lambda base, head: [entry.describe() for entry in raised_twin_counts(base, head)],
    ),
)
