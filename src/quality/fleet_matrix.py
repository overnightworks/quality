"""The release matrix of `quality report`: the cells that say what each repository's pinned gate does with each rule and
what its own files switch on."""

from dataclasses import dataclass
from enum import Enum

from quality import baseline_file, branch_rules, catalog_rules, checkout, config, config_entries, gate_calls, pin_lag
from quality.rules import Rule, RuleRelease, Switch, SwitchChange

DASH = "—"
SELF = "self"
CALLER_SEPARATOR = " · "
VERDICT_COLUMN = "Verdict"
FIXED_MATRIX_COLUMNS = ("Repo", "Gate", "CodeQL", "Mandatory jobs", "Sonar legacy", VERDICT_COLUMN)

ENFORCED = "enforced"
REPORT_ONLY = "report-only"
NO_CONFIG = "no config"
NO_JUDGED_PROJECT = "no judged project"
NO_ADAPTER_CONTRACT = "no adapter contract"
NO_CATALOGS_DECLARATION = "no catalogs declaration"
NO_LOGLINE_DECLARATION = "no logline declaration"
RELEASE_UNKNOWN = "release unknown"
NOT_RELEASED = "not released"
IMPORT_LINTER_CONFIG = "import-linter config"

RELEASES = tuple(rule.release for rule in Rule)
OLDEST_RELEASE = min((rule.first_release for rule in RELEASES if rule.first_release), key=checkout.release_order)
EVERY_RELEASE_ENFORCES = tuple(
    rule for rule in RELEASES if rule.switch is Switch.ALWAYS and rule.first_release == OLDEST_RELEASE
)
SWITCHED_RULES = tuple(rule for rule in RELEASES if rule not in EVERY_RELEASE_ENFORCES)
MATRIX_COLUMNS = (*FIXED_MATRIX_COLUMNS, *(rule.rule for rule in SWITCHED_RULES))
TABLE_OF_SWITCH = {
    Switch.CLONE_TABLE: baseline_file.CLONES, Switch.LITERAL_TABLE: baseline_file.LITERAL_TEXT,
    Switch.SPEC_TABLE: baseline_file.SPEC_CITATIONS, Switch.TWIN_TABLE: baseline_file.TEST_TWINS,
}


@dataclass(frozen=True)
class Declared:
    """What a clone's own files switch on: the gate settings, a size baseline and the tables it holds, an import-linter
    config and in it the adapter contract, a project whose tests the layout rules judge, a catalogs declaration, a
    logline declaration, and the files among them that could not be read."""

    settings: config.GateSettings | None
    has_baseline: bool
    tables: frozenset[str]
    has_import_config: bool
    has_adapter_contract: bool
    has_judged_project: bool
    declares_catalogs: bool
    declares_logline: bool
    unreadable: frozenset[str]

    @property
    def holds_config(self) -> bool:
        """The clone tracks `quality/config.toml`, whether or not it parses."""
        return self.settings is not None or config_entries.CONFIG_PATH in self.unreadable


@dataclass(frozen=True)
class CannotRead:
    """A matrix cell that depends on files that could not be read; the run cannot judge while one is printed."""

    files: tuple[str, ...]

    def __str__(self) -> str:
        return f"cannot read {', '.join(self.files)}"


Cell = str | CannotRead


class Gate(Enum):
    """The release a row's gate is, when it is not a release tag."""

    NONE = "no gate"
    MAIN = "main"
    UNKNOWN = "unknown"


def settings_cells(declared: Declared, release: Gate | str) -> tuple[Cell, Cell]:
    if release is Gate.NONE:
        return (DASH, DASH)
    if config_entries.CONFIG_PATH in declared.unreadable:
        return (CannotRead((config_entries.CONFIG_PATH,)),) * 2
    if declared.settings is None:
        return (NO_CONFIG, NO_CONFIG)
    return (str(len(declared.settings.mandatory_jobs)), declared.settings.legacy.value)


def verdict_cell(declared: Declared, requirement: branch_rules.Requirement) -> Cell:
    """Whether the default branch requires the verdict: only a repository holding the config needs it to."""
    if not declared.holds_config:
        return NO_CONFIG
    if requirement is branch_rules.Requirement.UNREAD:
        return CannotRead((branch_rules.rules_words(checkout.DEFAULT_BRANCH),))
    return requirement.value


def gate_release(calls: tuple[gate_calls.Call, ...], is_gate_repository: bool, tags: checkout.ReleaseTags | None) -> Gate | str:
    """The oldest release the gate calls are: a tag, main for the gate's own file, else why there is none."""
    pins = [
        pin_release(call.ref, tags) if call.ref is not None else Gate.MAIN
        for call in calls
        if call.ref is not None or is_gate_repository
    ]
    tagged = [pin for pin in pins if isinstance(pin, str)]
    if not pins:
        return Gate.NONE
    if Gate.UNKNOWN in pins:
        return Gate.UNKNOWN
    return min(tagged, key=checkout.release_order) if tagged else Gate.MAIN


def pin_release(ref: str, tags: checkout.ReleaseTags | None) -> Gate | str:
    commit = checkout.commit_of(ref)
    if tags is None or commit is None:
        return Gate.UNKNOWN
    return released_tag(commit, tags) or Gate.UNKNOWN


def rule_cell(rule: RuleRelease, release: Gate | str, declared: Declared) -> Cell:
    """What the pinned gate does with the rule: never more than the oldest release the repository calls."""
    if release is Gate.NONE:
        return DASH
    if release is Gate.UNKNOWN:
        return RELEASE_UNKNOWN
    if isinstance(release, str):
        if rule.first_release is None:
            return NOT_RELEASED
        if checkout.release_order(release) < checkout.release_order(rule.first_release):
            return f"not in {release}"
    return switch_words(switch_at(rule, release), declared)


def switch_at(rule: RuleRelease, release: Gate | str) -> Switch:
    """The switch on main, or under a tag the latest change at or below its release, else the first."""
    if not isinstance(release, str):
        return rule.switch_on_main
    reached = [change for change in rule.switched if _reaches(change, release)]
    return reached[-1].switch if reached else rule.switch


def _reaches(change: SwitchChange, release: str) -> bool:
    return change.release is not None and checkout.release_order(release) >= checkout.release_order(change.release)


def switch_words(switch: Switch, declared: Declared) -> Cell:
    if switch is Switch.ALWAYS:
        return ENFORCED
    if switch is Switch.REPORT_ONLY:
        return REPORT_ONLY
    if switch is Switch.JUDGED_PROJECT:
        return ENFORCED if declared.has_judged_project else NO_JUDGED_PROJECT
    file, present, absent = {
        Switch.CATALOG_DECLARATION: (catalog_rules.PYPROJECT, declared.declares_catalogs, NO_CATALOGS_DECLARATION),
        Switch.LOGLINE_DECLARATION: (catalog_rules.PYPROJECT, declared.declares_logline, NO_LOGLINE_DECLARATION),
        Switch.SIZE_BASELINE: (baseline_file.BASELINE_PATH, declared.has_baseline, REPORT_ONLY),
        **{switch: (baseline_file.BASELINE_PATH, table in declared.tables, REPORT_ONLY) for switch, table in TABLE_OF_SWITCH.items()},
        Switch.IMPORT_LINTER_CONFIG: (IMPORT_LINTER_CONFIG, declared.has_import_config, REPORT_ONLY),
        Switch.ADAPTER_CONTRACT: (IMPORT_LINTER_CONFIG, declared.has_adapter_contract, NO_ADAPTER_CONTRACT),
    }[switch]
    if file in declared.unreadable:
        return CannotRead((file,))
    return ENFORCED if present else absent


def pin_cell(
    calls: tuple[gate_calls.Call, ...], absent: str, is_gate_repository: bool, tags: checkout.ReleaseTags | None, lags: pin_lag.Lags
) -> str:
    """The repository's own file counts only in the gate's repository; a remote ref is named by its release tag."""
    own = [SELF for call in calls if call.ref is None and is_gate_repository]
    pins = [pin_words(call.ref, tags, lags) for call in calls if call.ref is not None]
    return CALLER_SEPARATOR.join(sorted({*own, *pins})) or absent


def pin_words(ref: str, tags: checkout.ReleaseTags | None, lags: pin_lag.Lags) -> str:
    commit = checkout.commit_of(ref)
    if commit is None:
        return f"{ref} (not a commit)"
    short = commit[:gate_calls.SHORT_COMMIT]
    if tags is None:
        return short
    tag = released_tag(commit, tags)
    if tag is None:
        return f"{short} (no release)"
    lag = lags[tag]
    return tag if lag is None else f"{tag} (behind {lag.days} days)"


def released_tag(commit: str, tags: checkout.ReleaseTags) -> str | None:
    """The newest release tag that points at the commit."""
    return max((tag for tag, tagged in tags.items() if tagged == commit), key=checkout.release_order, default=None)
