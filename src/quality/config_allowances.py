import datetime
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import Enum, StrEnum
from pathlib import PurePosixPath
from typing import NamedTuple
from urllib.parse import urlsplit

from quality import config_entries
from quality.config_entries import ONE_LINE_REASON, RULING_KEYS, Ruling, is_exact_file_path
from quality.rules import Rule

ROOT_ALLOWANCE_KEYS = {"entry", "reason"}
NOT_ROOT_ENTRY_NAMES = {".", "..", ".git"}
LAYOUT_ALLOWANCE_KEYS = {"path", "rule", "reason"}
HEAD_ENTRY_EXTRA_KEYS = {"ends"} | RULING_KEYS
ENDS_EXPECTED = "ends as the open item whose landing removes it: #<number> or <owner>/<repo>#<number>"
RULING_TOGETHER = "an item and a date together or not at all"
# What a person writes for an entry of the root, layout or coverage table, as a fix asking for one names it.
DECLARATION_NEEDS = "a reason, the item that ends it, and the item and date of the operator's ruling that lets it in"
PYTHON_ALLOWANCE_KEYS = {"path", "reason"}
COMPOSE_ALLOWANCE_KEYS = {"file", "service", "reason"}
WORKFLOW_ALLOWANCE_KEYS = {"file", "reason"}
ROOT_ALLOWANCE_HEADING = "[[root.allow]]"
LAYOUT_ALLOWANCE_HEADING = "[[layout.allow]]"
PYTHON_ALLOWANCE_HEADING = "[[python.allow]]"
COMPOSE_ALLOWANCE_HEADING = "[[compose.allow]]"
WORKFLOW_ALLOWANCE_HEADING = "[[workflow.allow]]"
MARKER_ALLOWANCE_HEADING = "[[marker.allow]]"
SONAR_ALLOWANCE_HEADING = "[[sonar.allow]]"
COVERAGE_ALLOWANCE_HEADING = "[[coverage.allow]]"
DEAD_ALLOWANCE_HEADING = "[[dead.allow]]"
DEAD_LIBRARY_HEADING = "[[dead.library]]"
DEAD_ALLOWANCE_KEYS = {"path", "name", "count", "reached_by", "item", "date"}
DEAD_LIBRARY_KEYS = {"module", "reason", "item", "date"}
DOTTED_NAME = re.compile(r"[^\W\d]\w*(?:\.[^\W\d]\w*)*")
PROGRAM_OWNER_HEADING = "[[program.owner]]"
PROGRAM_OWNER_KEYS = {"program", "reason"}
PROGRAM_OWNER_PATH_KEYS = ("output", "process")
PROGRAM_NAME = re.compile(r"[A-Za-z0-9._-]+")
MARKER_ALLOWANCE_KEYS = {"path", "tool", "rule", "count", "upstream", "until", "item", "date", "reason"}
SONAR_ALLOWANCE_KEYS = {"path", "rule", "until", "item", "date", "reason"}
# The floor every coverage configuration holds unless a ruled entry lets a lower one in.
COVERAGE_TARGET = 100
COVERAGE_ALLOWANCE_KEYS = {"path", "floor", "ends", "item", "date", "reason"}
# A [[program.owner]] process owner decides these codes, so no exception ends one.
PROCESS_OWNER_CODES = frozenset({"S603", "S606"})
PYTHON_SECURITY_CODE = re.compile(r"S\d+")
SONAR_RULE_KEY = re.compile(r"[A-Za-z][A-Za-z0-9_-]*:S\d+", re.ASCII)
EXAMPLE_DATE_LINE = "date = 2026-12-07"
SONAR_RULE_EXPECTED = "rule as a Sonar rule key, <repository>:S<digits>, like python:S4790"
# The path reaches the scan's argument line and the step output, so no space, `=` or line break may stand in it.
SONAR_PATH_CHARACTERS = re.compile(r"[A-Za-z0-9._/@+-]+")
ROOT_ALLOWANCE_EXAMPLE: config_entries.ExampleLines = (
    ROOT_ALLOWANCE_HEADING,
    'entry = "specs/"',
    'reason = "the written requirements, kept apart from the code"',
    'ends = "#123"',
)
LAYOUT_ALLOWANCE_EXAMPLE: config_entries.ExampleLines = (
    LAYOUT_ALLOWANCE_HEADING,
    'path = "deploy/EDGE_SHA"',
    'rule = "file-suffix"',
    'reason = "the deploy script reads it by this name"',
    'ends = "#123"',
)
# What the base is read for, so the only entry a refusal on the base can ask for.
ROOT_ENTRY_EXAMPLE: config_entries.ExampleLines = (ROOT_ALLOWANCE_HEADING, ROOT_ALLOWANCE_EXAMPLE[1])
LAYOUT_ENTRY_EXAMPLE: config_entries.ExampleLines = (LAYOUT_ALLOWANCE_HEADING, LAYOUT_ALLOWANCE_EXAMPLE[1], LAYOUT_ALLOWANCE_EXAMPLE[2])
PYTHON_ALLOWANCE_EXAMPLE: config_entries.ExampleLines = (
    PYTHON_ALLOWANCE_HEADING,
    'path = "speech/providers/qwen/pyproject.toml"',
    'reason = "qwen-tts has no cp314 wheel"',
)
COMPOSE_ALLOWANCE_EXAMPLE: config_entries.ExampleLines = (
    COMPOSE_ALLOWANCE_HEADING,
    'file = "compose.yaml"',
    'service = "traefik"',
    'reason = "it terminates TLS on the host\'s own interfaces"',
)
WORKFLOW_ALLOWANCE_EXAMPLE: config_entries.ExampleLines = (
    WORKFLOW_ALLOWANCE_HEADING,
    'file = ".github/workflows/preview.yml"',
    'reason = "it deploys the pull request preview and no check belongs to it"',
)
MARKER_ALLOWANCE_EXAMPLE: config_entries.ExampleLines = (
    MARKER_ALLOWANCE_HEADING,
    'path = "src/quality/advisories.py"',
    'tool = "python-security"',
    'rule = "S324"',
    "count = 1",
    'upstream = "https://github.com/overnightworks/quality/issues/768"',
    "until = 2027-06-30",
    'item = "overnightworks/quality#768"',
    "date = 2026-11-11",
    'reason = "the advisory server states only md5"',
)
SONAR_ALLOWANCE_EXAMPLE: config_entries.ExampleLines = (
    SONAR_ALLOWANCE_HEADING,
    'path = "src/songmaker_acestep_engine/http_transport.py"',
    'rule = "python:S5332"',
    "until = 2027-06-30",
    'item = "overnightworks/songmaker#3740"',
    EXAMPLE_DATE_LINE,
    'reason = "every in-pod base URL is built here, and the pod network carries plain http"',
)
COVERAGE_ALLOWANCE_EXAMPLE: config_entries.ExampleLines = (
    COVERAGE_ALLOWANCE_HEADING,
    'path = "pyproject.toml"',
    "floor = 98.7",
    'ends = "#123"',
    'item = "overnightworks/shop#44"',
    EXAMPLE_DATE_LINE,
    'reason = "the browser layer is not in the joined total yet"',
)
DEAD_ALLOWANCE_EXAMPLE: config_entries.ExampleLines = (
    DEAD_ALLOWANCE_HEADING,
    'path = "src/shop/orders.py"',
    'name = "Order"',
    "count = 3",
    'reached_by = "asdict(order) in the export job"',
    'item = "overnightworks/shop#42"',
    EXAMPLE_DATE_LINE,
)
DEAD_LIBRARY_EXAMPLE: config_entries.ExampleLines = (
    DEAD_LIBRARY_HEADING,
    'module = "shop.contract"',
    'reason = "the storefront imports its public names"',
    'item = "overnightworks/shop#43"',
    EXAMPLE_DATE_LINE,
)
PROGRAM_OWNER_EXAMPLE: config_entries.ExampleLines = (
    PROGRAM_OWNER_HEADING,
    'program = "quality"',
    'process = "src/quality/process.py"',
    'reason = "every process of the quality command starts here"',
)


class ConfigSide(Enum):
    """Which side of a pull request a config is read as: the head must carry every key, the base is read by identity only."""

    HEAD = "head"
    BASE = "base"


@dataclass(frozen=True)
class RootEntry:
    """A root entry as the base reads it: its name, such as the directory `specs/`, and nothing else."""

    entry: str

    @property
    def identity(self) -> tuple[str, str]:
        """The path and the qualifier that tell the entry from every other."""
        return self.entry, ""


@dataclass(frozen=True)
class RootAllowance(RootEntry):
    """A root entry the head declares beyond quality's base list and its cases: why, the open item whose landing removes
    it and, once an added entry is ruled in, the operator's ruling."""

    reason: str
    ends: str
    ruling: Ruling | None = None


@dataclass(frozen=True)
class PythonAllowance:
    """A `pyproject.toml` the repository allows below the Python floor: its exact tracked path and why."""

    path: str
    reason: str


LAYOUT_RULES = (
    Rule.AGENTS_MD, Rule.FILE_SUFFIX, Rule.SCRIPT_NAME, Rule.SCRIPT_HEADER, Rule.TEST_LAYOUT, Rule.TEST_IMPORT
)


@dataclass(frozen=True)
class LayoutEntry:
    """A layout entry as the base reads it: the exact path of a tracked file and the rule it is declared against."""

    path: str
    rule: str

    @property
    def identity(self) -> tuple[str, str]:
        """The path and the qualifier that tell the entry from every other."""
        return self.path, self.rule


@dataclass(frozen=True)
class LayoutAllowance(LayoutEntry):
    """A tracked file, by its exact path, the head declares against one layout rule: why, the open item whose landing
    removes it and, once an added entry is ruled in, the operator's ruling."""

    reason: str
    ends: str
    ruling: Ruling | None = None


def declared_paths(allowances: Sequence[LayoutEntry], rule: Rule) -> set[str]:
    return {allowance.path for allowance in allowances if allowance.rule is rule}


class MarkerTool(StrEnum):
    """The tool whose finding a marker allowance counts."""

    PYTHON_SECURITY = "python-security"
    SONAR = "sonar"


@dataclass(frozen=True)
class MarkerAllowance:
    """`count` findings of one tool's `rule` in the file `path`, allowed through `until` (inclusive, in UTC) by the
    ruling of `item` on `date`, while the upstream fact at `upstream` keeps the gap open."""

    path: str
    tool: MarkerTool
    rule: str
    count: int
    upstream: str
    until: datetime.date
    item: str
    date: datetime.date
    reason: str

    @property
    def key(self) -> tuple[str, MarkerTool, str]:
        """One allowance per file, tool and rule."""
        return self.path, self.tool, self.rule

    def ran_out(self, today: datetime.date) -> bool:
        return config_entries.ran_out(self.until, today)


@dataclass(frozen=True)
class SonarAllowance:
    """The scan's exclusion of Sonar's `rule` in the file `path`, allowed through `until` (inclusive, in UTC) by the ruling
    of `item` on `date`; `position` is its place in the table."""

    position: int
    path: str
    rule: str
    until: datetime.date
    item: str
    date: datetime.date
    reason: str

    @property
    def key(self) -> tuple[str, str]:
        """One allowance per file and rule."""
        return self.path, self.rule

    def ran_out(self, today: datetime.date) -> bool:
        return config_entries.ran_out(self.until, today)


@dataclass(frozen=True)
class CoverageAllowance:
    """The floor below 100 that the coverage configuration `path` holds, let in by the ruling of `item` on `date` until the
    open item `ends`, which owns the way to 100, lands."""

    path: str
    floor: float
    ends: str
    item: str
    date: datetime.date
    reason: str

    @property
    def key(self) -> str:
        """One allowance per configuration."""
        return self.path


@dataclass(frozen=True)
class DeadAllowance:
    """`count` findings of the dead-code rule that the definition `name` of the file `path` covers, cleared by the ruling of
    `item` on `date` because `reached_by` reads them; `position` is the entry's place in the config.

    `name` is a top-level name of the file or `Class.member`; a top-level class covers the variables and attributes of that
    class and of its subclasses in the repository."""

    position: int
    path: str
    name: str
    count: int
    reached_by: str
    item: str
    date: datetime.date

    @property
    def key(self) -> tuple[str, str]:
        """One allowance per file and name."""
        return self.path, self.name

    @property
    def reason(self) -> str:
        """Why the entry is let in: what reads the names."""
        return self.reached_by


@dataclass(frozen=True)
class DeadLibrary:
    """A module of the repository, with its submodules, that other repositories import: its public names stand reached, by
    the ruling of `item` on `date`; `position` is the entry's place in the config."""

    position: int
    module: str
    reason: str
    item: str
    date: datetime.date


class DeadTable(NamedTuple):
    """What `[dead]` declares: the allowances and the libraries."""

    allowances: tuple[DeadAllowance, ...]
    libraries: tuple[DeadLibrary, ...]


@dataclass(frozen=True)
class ComposeAllowance:
    """A compose service, by its exact tracked file and name, the repository declares host-networked."""

    file: str
    service: str
    reason: str


@dataclass(frozen=True)
class WorkflowAllowance:
    """A workflow a pull request triggers that is neither the gate's caller nor CodeQL's, declared by its exact tracked
    path with the reason it stands outside them."""

    file: str
    reason: str


@dataclass(frozen=True)
class ProgramOwner:
    """The one output owner and the one process owner of a program, a command of a `[project.scripts]`, as the exact tracked
    paths of their files, at least one of the two, and why; `position` is the entry's place in the config."""

    position: int
    program: str
    output: str | None
    process: str | None
    reason: str


def workflow_allowance_entry(file: str) -> config_entries.ExampleLines:
    """The entry that declares the workflow `file`, as the block the reader takes; the reason is the person's to write."""
    return (WORKFLOW_ALLOWANCE_HEADING, f"file = {config_entries.toml_string(file)}")


def _is_root_entry(entry: object) -> bool:
    """One name directly in the root, a directory with its trailing `/`; no path, no `.`, `..` or `.git`."""
    if not isinstance(entry, str):
        return False
    name = entry.removesuffix("/")
    return bool(name.strip()) and "/" not in name and name not in NOT_ROOT_ENTRY_NAMES


def _head_entry(refuse: Callable[[str], config_entries.ConfigError], entry: object, keys: set[str], need: str) -> dict:
    """`entry` as a table of `keys`, beside which it may hold only `ends` and a ruling's `item` and `date`."""
    if not isinstance(entry, dict) or not keys <= set(entry) <= keys | HEAD_ENTRY_EXTRA_KEYS:
        raise refuse(need)
    return entry


def _read_ends(refuse: Callable[[str], config_entries.ConfigError], entry: dict) -> str:
    ends = entry.get("ends")
    if not (isinstance(ends, str) and config_entries.ITEM_REFERENCE.fullmatch(ends)):
        raise refuse(ENDS_EXPECTED)
    return ends


def _read_root_allowance(entry: object, position: int) -> RootAllowance:
    refuse = config_entries.entry_refusal(ROOT_ALLOWANCE_HEADING, position, ROOT_ALLOWANCE_EXAMPLE)
    table = _head_entry(refuse, entry, ROOT_ALLOWANCE_KEYS, f"exactly an entry, a reason and an ends, and {RULING_TOGETHER}")
    name, reason = table["entry"], table["reason"]
    if not _is_root_entry(name):
        raise refuse("entry as one name directly in the root, a directory with a trailing /, not a path")
    if not config_entries.is_one_line_text(reason):
        raise refuse(ONE_LINE_REASON)
    return RootAllowance(name, reason, _read_ends(refuse, table), config_entries.optional_ruling(refuse, table))


def _read_root_entry(entry: object, position: int) -> RootEntry:
    """The identity of a root entry, which is all a base is read for."""
    if not isinstance(entry, dict) or not isinstance(entry.get("entry"), str):
        raise config_entries.entry_refusal(ROOT_ALLOWANCE_HEADING, position, ROOT_ENTRY_EXAMPLE)("an entry as text")
    return RootEntry(entry["entry"])


def layout_allowances(layout: dict) -> tuple[LayoutAllowance, ...]:
    return config_entries.unique_entries(
        layout, "allow", LAYOUT_ALLOWANCE_HEADING, LAYOUT_ALLOWANCE_EXAMPLE, _read_layout_allowance,
        lambda allowance: allowance.identity,
        lambda allowance: f"declares path = {config_entries.toml_string(allowance.path)} for rule = "
        f"{config_entries.toml_string(str(allowance.rule))} twice; one declaration per rule and path",
    )


def base_layout_entries(layout: dict) -> tuple[LayoutEntry, ...]:
    return config_entries.declared_entries(layout, "allow", LAYOUT_ALLOWANCE_HEADING, LAYOUT_ENTRY_EXAMPLE, _read_layout_entry)


def _read_python_allowance(entry: object, position: int) -> PythonAllowance:
    refuse = config_entries.entry_refusal(PYTHON_ALLOWANCE_HEADING, position, PYTHON_ALLOWANCE_EXAMPLE)
    if not isinstance(entry, dict) or set(entry) != PYTHON_ALLOWANCE_KEYS:
        raise refuse("exactly a path and a reason")
    path, reason = entry["path"], entry["reason"]
    if not is_exact_file_path(path) or PurePosixPath(path).name != "pyproject.toml":
        raise refuse("path as the exact tracked path of one pyproject.toml, no folder, pattern or ..")
    if not config_entries.is_one_line_text(reason):
        raise refuse(ONE_LINE_REASON)
    return PythonAllowance(path, reason)


def _read_layout_allowance(entry: object, position: int) -> LayoutAllowance:
    refuse = config_entries.entry_refusal(LAYOUT_ALLOWANCE_HEADING, position, LAYOUT_ALLOWANCE_EXAMPLE)
    table = _head_entry(refuse, entry, LAYOUT_ALLOWANCE_KEYS, f"exactly a path, a rule, a reason and an ends, and {RULING_TOGETHER}")
    path, rule, reason = table["path"], table["rule"], table["reason"]
    if not is_exact_file_path(path):
        raise refuse("path as the exact tracked path of one file: no folder, pattern, .. or absolute path")
    if rule not in LAYOUT_RULES:
        raise refuse(f"rule as one of {', '.join(sorted(str(known) for known in LAYOUT_RULES))}")
    if not config_entries.is_one_line_text(reason):
        raise refuse(ONE_LINE_REASON)
    return LayoutAllowance(path, Rule(rule), reason, _read_ends(refuse, table), config_entries.optional_ruling(refuse, table))


def _read_layout_entry(entry: object, position: int) -> LayoutEntry:
    """The identity of a layout entry, which is all a base is read for."""
    if not isinstance(entry, dict) or not all(isinstance(entry.get(key), str) for key in ("path", "rule")):
        raise config_entries.entry_refusal(LAYOUT_ALLOWANCE_HEADING, position, LAYOUT_ENTRY_EXAMPLE)("a path and a rule as text")
    return LayoutEntry(entry["path"], entry["rule"])


def compose_allowances(compose: dict) -> tuple[ComposeAllowance, ...]:
    return config_entries.unique_entries(
        compose, "allow", COMPOSE_ALLOWANCE_HEADING, COMPOSE_ALLOWANCE_EXAMPLE, _read_compose_allowance,
        lambda allowance: (allowance.file, allowance.service),
        lambda allowance: f"declares service = {config_entries.toml_string(allowance.service)} of file = "
        f"{config_entries.toml_string(allowance.file)} twice; one declaration per file and service",
    )


def _read_compose_allowance(entry: object, position: int) -> ComposeAllowance:
    refuse = config_entries.entry_refusal(COMPOSE_ALLOWANCE_HEADING, position, COMPOSE_ALLOWANCE_EXAMPLE)
    if not isinstance(entry, dict) or set(entry) != COMPOSE_ALLOWANCE_KEYS:
        raise refuse("exactly a file, a service and a reason")
    file, service, reason = entry["file"], entry["service"], entry["reason"]
    if not is_exact_file_path(file):
        raise refuse("file as the exact tracked path of one compose file: no folder, pattern, .. or absolute path")
    if not config_entries.is_one_line_text(service):
        raise refuse("service as the one-line name of a service in that file")
    if not config_entries.is_one_line_text(reason):
        raise refuse(ONE_LINE_REASON)
    return ComposeAllowance(file, service, reason)


def _read_workflow_allowance(entry: object, position: int) -> WorkflowAllowance:
    refuse = config_entries.entry_refusal(WORKFLOW_ALLOWANCE_HEADING, position, WORKFLOW_ALLOWANCE_EXAMPLE)
    if not isinstance(entry, dict) or set(entry) != WORKFLOW_ALLOWANCE_KEYS:
        raise refuse("exactly a file and a reason")
    file, reason = entry["file"], entry["reason"]
    if not is_exact_file_path(file):
        raise refuse("file as the exact tracked path of one workflow: no folder, pattern, .. or absolute path")
    if not config_entries.is_one_line_text(reason):
        raise refuse(ONE_LINE_REASON)
    return WorkflowAllowance(file, reason)


def _one_per_field[Allowance](
    heading: str, example: config_entries.ExampleLines, read: Callable[[object, int], Allowance], field: str, subject: str
) -> Callable[[dict], tuple[Allowance, ...]]:
    """The reader of one `allow` list whose entries are told apart by `field`, one entry per `subject`."""
    return lambda table: config_entries.unique_entries(
        table, "allow", heading, example, read, lambda allowance: getattr(allowance, field),
        lambda allowance: f"declares {field} = {config_entries.toml_string(getattr(allowance, field))} twice; one entry per {subject}",
    )


def root_allowances(root: dict) -> tuple[RootAllowance, ...]:
    return _one_per_field(ROOT_ALLOWANCE_HEADING, ROOT_ALLOWANCE_EXAMPLE, _read_root_allowance, "entry", "root entry")(root)


def base_root_entries(root: dict) -> tuple[RootEntry, ...]:
    return config_entries.declared_entries(root, "allow", ROOT_ALLOWANCE_HEADING, ROOT_ENTRY_EXAMPLE, _read_root_entry)


python_allowances = _one_per_field(PYTHON_ALLOWANCE_HEADING, PYTHON_ALLOWANCE_EXAMPLE, _read_python_allowance, "path", "path")
workflow_allowances = _one_per_field(WORKFLOW_ALLOWANCE_HEADING, WORKFLOW_ALLOWANCE_EXAMPLE, _read_workflow_allowance, "file", "workflow")


def _is_https_url(value: object) -> bool:
    if not isinstance(value, str) or not config_entries.is_one_line_text(value) or any(character.isspace() for character in value):
        return False
    parts = urlsplit(value)
    return parts.scheme == "https" and bool(parts.netloc)


def _read_marker_tool(refuse: Callable[[str], config_entries.ConfigError], tool: object, rule: object) -> MarkerTool:
    """The tool and the rule it counts: an `S` code for python-security but never one of S3's process owner, a
    `<repository>:S<digits>` key for sonar."""
    if tool not in tuple(MarkerTool):
        raise refuse(f"tool as {' or '.join(MarkerTool)}")
    known = MarkerTool(tool)
    if known is MarkerTool.SONAR:
        if not (isinstance(rule, str) and SONAR_RULE_KEY.fullmatch(rule)):
            raise refuse(SONAR_RULE_EXPECTED)
    elif not (isinstance(rule, str) and PYTHON_SECURITY_CODE.fullmatch(rule)) or rule in PROCESS_OWNER_CODES:
        raise refuse(f"rule as an S code, like S324, other than {' and '.join(sorted(PROCESS_OWNER_CODES))}")
    return known


def _read_marker_allowance(entry: object, position: int) -> MarkerAllowance:
    refuse = config_entries.entry_refusal(MARKER_ALLOWANCE_HEADING, position, MARKER_ALLOWANCE_EXAMPLE)
    if not isinstance(entry, dict) or set(entry) != MARKER_ALLOWANCE_KEYS:
        raise refuse("exactly a path, a tool, a rule, a count, an upstream, an until, an item, a date and a reason")
    path, count, upstream, until = entry["path"], entry["count"], entry["upstream"], entry["until"]
    if not is_exact_file_path(path):
        raise refuse("path as the exact tracked path of one file: no folder, pattern, .. or absolute path")
    tool = _read_marker_tool(refuse, entry["tool"], entry["rule"])
    if not (isinstance(count, int) and not isinstance(count, bool) and count >= 1):
        raise refuse("count as a whole number of at least 1")
    if not _is_https_url(upstream):
        raise refuse("upstream as an https URL")
    if not config_entries.is_date_without_time(until):
        raise refuse("until as a TOML date without a time")
    config_entries.refuse_unless_ruled(refuse, entry["item"], entry["date"], entry["reason"])
    return MarkerAllowance(path, tool, entry["rule"], count, upstream, until, entry["item"], entry["date"], entry["reason"])


def marker_allowances(marker: dict) -> tuple[MarkerAllowance, ...]:
    return config_entries.unique_entries(
        marker, "allow", MARKER_ALLOWANCE_HEADING, MARKER_ALLOWANCE_EXAMPLE, _read_marker_allowance,
        lambda allowance: allowance.key,
        lambda allowance: f"allows {allowance.tool} {allowance.rule} in path = {config_entries.toml_string(allowance.path)} twice; "
        "one entry per file, tool and rule",
    )


def _read_sonar_allowance(entry: object, position: int) -> SonarAllowance:
    refuse = config_entries.entry_refusal(SONAR_ALLOWANCE_HEADING, position, SONAR_ALLOWANCE_EXAMPLE)
    if not isinstance(entry, dict) or set(entry) != SONAR_ALLOWANCE_KEYS:
        raise refuse("exactly a path, a rule, an until, an item, a date and a reason")
    path, rule, until = entry["path"], entry["rule"], entry["until"]
    if not (is_exact_file_path(path) and SONAR_PATH_CHARACTERS.fullmatch(path)):
        raise refuse("path as the exact tracked path of one file of the characters A-Za-z0-9._/@+- only: no folder, pattern, .. or absolute path")
    if not (isinstance(rule, str) and SONAR_RULE_KEY.fullmatch(rule)):
        raise refuse(SONAR_RULE_EXPECTED)
    if not config_entries.is_date_without_time(until):
        raise refuse("until as a TOML date without a time")
    config_entries.refuse_unless_ruled(refuse, entry["item"], entry["date"], entry["reason"])
    return SonarAllowance(position, path, rule, until, entry["item"], entry["date"], entry["reason"])


def sonar_allowances(sonar: dict) -> tuple[SonarAllowance, ...]:
    return config_entries.unique_entries(
        sonar, "allow", SONAR_ALLOWANCE_HEADING, SONAR_ALLOWANCE_EXAMPLE, _read_sonar_allowance, lambda allowance: allowance.key,
        lambda allowance: f"allows {allowance.rule} in path = {config_entries.toml_string(allowance.path)} twice; one entry per file and rule",
    )


def _read_coverage_allowance(entry: object, position: int) -> CoverageAllowance:
    refuse = config_entries.entry_refusal(COVERAGE_ALLOWANCE_HEADING, position, COVERAGE_ALLOWANCE_EXAMPLE)
    if not isinstance(entry, dict) or set(entry) != COVERAGE_ALLOWANCE_KEYS:
        raise refuse("exactly a path, a floor, an ends, an item, a date and a reason")
    path, floor = entry["path"], entry["floor"]
    if not is_exact_file_path(path):
        raise refuse("path as the exact tracked path of one file: no folder, pattern, .. or absolute path")
    if not (isinstance(floor, int | float) and not isinstance(floor, bool) and 0 < floor < COVERAGE_TARGET):
        raise refuse(f"floor as a number above 0 and below {COVERAGE_TARGET}")
    config_entries.refuse_unless_ruled(refuse, entry["item"], entry["date"], entry["reason"])
    return CoverageAllowance(path, floor, _read_ends(refuse, entry), entry["item"], entry["date"], entry["reason"])


coverage_allowances = _one_per_field(
    COVERAGE_ALLOWANCE_HEADING, COVERAGE_ALLOWANCE_EXAMPLE, _read_coverage_allowance, "path", "configuration"
)


def _read_dead_allowance(entry: object, position: int) -> DeadAllowance:
    refuse = config_entries.entry_refusal(DEAD_ALLOWANCE_HEADING, position, DEAD_ALLOWANCE_EXAMPLE)
    if not isinstance(entry, dict) or set(entry) != DEAD_ALLOWANCE_KEYS:
        raise refuse("exactly a path, a name, a count, a reached_by, an item and a date")
    path, name, count = entry["path"], entry["name"], entry["count"]
    if not (is_exact_file_path(path) and path.endswith(".py")):
        raise refuse("path as the exact tracked path of one .py file: no folder, pattern, .. or absolute path")
    if not (isinstance(name, str) and DOTTED_NAME.fullmatch(name) and name.count(".") <= 1):
        raise refuse("name as a top-level name of that file or Class.member")
    if not (isinstance(count, int) and not isinstance(count, bool) and count >= 1):
        raise refuse("count as a whole number of at least 1")
    if not config_entries.is_one_line_text(entry["reached_by"]):
        raise refuse("reached_by as a non-empty one-line text naming what reads the names")
    config_entries.refuse_unless_ruling(refuse, entry["item"], entry["date"])
    return DeadAllowance(position, path, name, count, entry["reached_by"], entry["item"], entry["date"])


def _read_dead_library(entry: object, position: int) -> DeadLibrary:
    refuse = config_entries.entry_refusal(DEAD_LIBRARY_HEADING, position, DEAD_LIBRARY_EXAMPLE)
    if not isinstance(entry, dict) or set(entry) != DEAD_LIBRARY_KEYS:
        raise refuse("exactly a module, a reason, an item and a date")
    if not (isinstance(entry["module"], str) and DOTTED_NAME.fullmatch(entry["module"])):
        raise refuse("module as the dotted name of a module of the repository")
    config_entries.refuse_unless_ruled(refuse, entry["item"], entry["date"], entry["reason"])
    return DeadLibrary(position, entry["module"], entry["reason"], entry["item"], entry["date"])


def dead_table(dead: dict) -> DeadTable:
    allowances = config_entries.unique_entries(
        dead, "allow", DEAD_ALLOWANCE_HEADING, DEAD_ALLOWANCE_EXAMPLE, _read_dead_allowance, lambda allowance: allowance.key,
        lambda allowance: f"entry {allowance.position} declares name = {config_entries.toml_string(allowance.name)} of "
        f"path = {config_entries.toml_string(allowance.path)} twice; one entry per path and name",
    )
    libraries = config_entries.unique_entries(
        dead, "library", DEAD_LIBRARY_HEADING, DEAD_LIBRARY_EXAMPLE, _read_dead_library, lambda library: library.module,
        lambda library: f"entry {library.position} declares module = {config_entries.toml_string(library.module)} twice; one entry per module",
    )
    return DeadTable(allowances, libraries)


def _read_program_owner(entry: object, position: int) -> ProgramOwner:
    refuse = config_entries.entry_refusal(PROGRAM_OWNER_HEADING, position, PROGRAM_OWNER_EXAMPLE)
    paths = set(PROGRAM_OWNER_PATH_KEYS)
    if not isinstance(entry, dict) or not PROGRAM_OWNER_KEYS <= set(entry) <= PROGRAM_OWNER_KEYS | paths or paths.isdisjoint(entry):
        raise refuse("exactly a program, a reason and an output or a process, or both")
    if not (isinstance(entry["program"], str) and PROGRAM_NAME.fullmatch(entry["program"])):
        raise refuse("program as a command of a [project.scripts], like quality")
    for key in PROGRAM_OWNER_PATH_KEYS:
        if key in entry and not is_exact_file_path(entry[key]):
            raise refuse(f"{key} as the exact tracked path of one file: no folder, pattern, .. or absolute path")
    if not config_entries.is_one_line_text(entry["reason"]):
        raise refuse(ONE_LINE_REASON)
    return ProgramOwner(position, entry["program"], entry.get("output"), entry.get("process"), entry["reason"])


def program_owners(program: dict) -> tuple[ProgramOwner, ...]:
    """The `[[program.owner]]` entries, one per program: a second entry for one program is refused naming both."""
    owners: dict[str, ProgramOwner] = {}
    for position, entry in config_entries.numbered_entries(program, "owner", PROGRAM_OWNER_HEADING, PROGRAM_OWNER_EXAMPLE):
        owner = _read_program_owner(entry, position)
        if (first := owners.get(owner.program)) is not None:
            raise config_entries.ConfigError(
                f"{config_entries.CONFIG_PATH} {PROGRAM_OWNER_HEADING} entries {first.position} and {position} both name "
                f"program = {config_entries.toml_string(owner.program)}; one entry per program",
                PROGRAM_OWNER_EXAMPLE,
            )
        owners[owner.program] = owner
    return tuple(owners.values())
