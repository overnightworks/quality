"""`quality report`: every fleet repository's size in one markdown table, and under it the release matrix: the
gate and CodeQL release each repository's workflows call. The door prints the fleet line and a row per repository on
stderr as each is measured, then the tables alone on stdout and in the step summary, then the closing line or the pair.

Lines and the production/test split are the `size` rule's own (`ratchet.summarise`), measured on a shallow clone of
the default branch tip. The fleet is every public, non-archived, non-fork repository GitHub lists for the organizations
`quality/fleet.toml` names, less the single `owner/name`s it excludes, plus the single `owner/name`s it adds. Only `https://github.com/<owner>/<name>` is cloned, and git runs
anonymously: no credential helper, no askpass, no terminal prompt, no system, global or environment config and an
empty HOME, from a temporary directory, so no checkout's own config reaches it either. A repository that is not
anonymously readable is not measured: the table is published in a public run summary.
"""

import json
import re
import subprocess
import urllib.error
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from functools import partial
from pathlib import Path, PurePosixPath

from quality import (
    __version__,
    architecture,
    baseline_file,
    branch_rules,
    catalog_rules,
    checkout,
    clones,
    config,
    config_entries,
    fleet_ci_time,
    fleet_clones,
    fleet_libraries,
    fleet_suites,
    gate_calls,
    layout,
    logging_rule,
    output,
    pin_lag,
    process,
    ratchet,
    report,
    repository,
    suites,
    type_check,
    type_check_table,
    web,
)
from quality.deadline import RunDeadline
from quality.fleet_matrix import (
    DASH,
    EVERY_RELEASE_ENFORCES,
    IMPORT_LINTER_CONFIG,
    MATRIX_COLUMNS,
    SWITCHED_RULES,
    TABLE_OF_SWITCH,
    VERDICT_COLUMN,
    CannotRead,
    Cell,
    Declared,
    gate_release,
    pin_cell,
    rule_cell,
    settings_cells,
    verdict_cell,
)
from quality.report import CannotJudge, Command, Example, Instruction, Step


def repository_url(name: str) -> str:
    return f"{checkout.GITHUB}{name}"


FLEET_PATH = "quality/fleet.toml"
FLEET_EXAMPLE = 'organizations = ["overnightworks"]'
OWNER = "[A-Za-z0-9][A-Za-z0-9-]*"
ENTRY = re.compile(rf"{OWNER}/(?!\.+\Z)[A-Za-z0-9._-]+")
ORGANIZATION = re.compile(OWNER)


@dataclass(frozen=True)
class FleetKey:
    name: str
    valid: re.Pattern[str]
    noun: str


FLEET_KEYS = (
    FleetKey("organizations", ORGANIZATION, "organization name"),
    FleetKey("repositories", ENTRY, "owner/name"),
    FleetKey("exclude", ENTRY, "owner/name"),
)
LISTING_URL = "https://api.github.com/orgs/{organization}/repos?type=public&per_page=100"
NEXT_PAGE = re.compile(r'rel="next"')
NOTHING_MEASURED = "nothing measured"
CLONE_TIMEOUT_SECONDS = 300
REPORT_DEADLINE_SECONDS = 720
COLUMNS = (
    "Repo",
    "Commit",
    "Languages",
    "Lines prod / test",
    "test:prod",
    f"Functions ≥ {ratchet.FUNCTION_LINES_FROM} prod / test",
    f"CCN > {ratchet.CCN_ABOVE} prod / test",
    "Clone pairs prod / test",
    "Strict",
    "Note",
)
DEBT_COLUMNS = (baseline_file.Metric.FUNCTION_LINES, baseline_file.Metric.CCN)

UNGATED_WORDS = f"{checkout.DEFAULT_BRANCH} does not require {gate_calls.VERDICT_CHECK}"
REPORT_COMMAND = "quality report"
FLEET_SUBJECT = "fleet"
RELEASE_TAGS_SUBJECT = "release tags"
# The characters CommonMark and GFM tables read as syntax inside a line: escapes, code, emphasis, strikethrough, links
# and images, HTML and entities, cell borders.
MARKDOWN_SYNTAX = frozenset("\\`*_~[]<>&|")
FIX_THEN_RERUN = Instruction(f"fix what the error names, then run {REPORT_COMMAND} again")
FLEET_SHAPE = Example(f"write it in {FLEET_PATH} like this", (FLEET_EXAMPLE,))


class FleetEvent(StrEnum):
    """What a row of the report says."""

    FOUND = "found"
    MEASURED = "measured"
    PARTLY_READ = "partly read"
    NOT_MEASURED = "not measured"
    NOT_READ = "not read"
    UNGATED = "ungated"


ListingFetch = fleet_ci_time.RunsFetch


def fleet_refusal(fact: str, *, shape: bool = True, rerun: bool = False) -> CannotJudge:
    """A fleet that cannot be used: the fact, and under `next:` the file's shape to copy when the file or an entry is
    at fault, then the rerun when GitHub failed."""
    steps: tuple[Step, ...] = ((FLEET_SHAPE,) if shape else ()) + ((FIX_THEN_RERUN,) if rerun else ())
    return CannotJudge(fact, steps)


class ListingFault(CannotJudge):
    """GitHub's listing of an organization cannot be used; `in_file` when the fault is the file's entry, not GitHub's."""

    def __init__(self, fact: str, in_file: bool = False) -> None:
        super().__init__(fact)
        self.in_file = in_file


TagReader = Callable[[], checkout.DatedReleases]


class ReleaseTagsError(Exception):
    """The gate repository's release tags cannot be read."""


@dataclass(frozen=True)
class Measured:
    name: str
    commit: str
    languages: dict[ratchet.Language, int]
    areas: dict[ratchet.Area, ratchet.AreaSummary]
    unparsable: dict[ratchet.FunctionSource, int]
    pairs: dict[ratchet.Area, int]
    units: list[clones.Unit]
    suites: suites.Suites
    workflows: gate_calls.Workflows
    declared: Declared
    verdict: branch_rules.Requirement
    libraries: fleet_libraries.Reading
    strict: Cell


@dataclass(frozen=True)
class Unjudged:
    name: str
    reason: str


Row = Measured | Unjudged


@dataclass(frozen=True)
class Fleet:
    """What `quality/fleet.toml` selects: organizations, single `owner/name`s added and single `owner/name`s left out of
    what the organizations list, each in file order."""

    organizations: tuple[str, ...]
    repositories: tuple[str, ...]
    exclude: tuple[str, ...]


def read_fleet(root: Path) -> Fleet:
    try:
        text = repository.read_text(root, FLEET_PATH)
    except repository.RepositoryFileError as error:
        raise fleet_refusal(str(error)) from error
    if text is None:
        raise fleet_refusal(f"{FLEET_PATH} is missing")
    return parse_fleet(text)


def parse_fleet(text: str) -> Fleet:
    try:
        document = repository.parse_toml(text)
    except repository.TomlError as error:
        raise fleet_refusal(f"{FLEET_PATH} is not valid TOML ({error})") from error
    unknown = sorted(set(document) - {key.name for key in FLEET_KEYS})
    if unknown:
        keys = words_joined([key.name for key in FLEET_KEYS])
        raise fleet_refusal(f"{FLEET_PATH} has a key other than {keys}: {', '.join(unknown)}")
    lists = {key.name: document.get(key.name, []) for key in FLEET_KEYS}
    for key, entries in lists.items():
        if not isinstance(entries, list) or not all(isinstance(entry, str) for entry in entries):
            raise fleet_refusal(f"{FLEET_PATH} needs {key} as a list of strings")
    if not lists["organizations"] and not lists["repositories"]:
        raise fleet_refusal(f"{FLEET_PATH} selects no repository")
    problems = _entry_problems(lists)
    if problems:
        raise fleet_refusal(f"{FLEET_PATH} {output.SEPARATOR.join(problems)}")
    return Fleet(*(tuple(lists[key.name]) for key in FLEET_KEYS))


def _entry_problems(lists: Mapping[str, list[str]]) -> list[str]:
    """Each problem named by its place, never its text: an entry may be a pasted URL with a password."""
    first_place: dict[str, str] = {}
    problems = []
    for key in FLEET_KEYS:
        for index, entry in enumerate(lists[key.name]):
            place = f"{key.name}[{index}]"
            if not key.valid.fullmatch(entry):
                problems.append(f"{place} is no {key.noun}")
            elif entry.lower() in first_place:
                problems.append(f"{place} repeats {first_place[entry.lower()]}")
            else:
                first_place[entry.lower()] = place
    return problems


def listing_failure(index: int, organization: str, error: Exception) -> ListingFault:
    """What went wrong reaching GitHub's listing, in words that carry no text of the exception."""
    if isinstance(error, urllib.error.HTTPError):
        if error.code == 404:
            return ListingFault(f"{FLEET_PATH} organizations[{index}] is no GitHub organization", in_file=True)
        return ListingFault(f"GitHub did not list {organization}{output.SEPARATOR}HTTP {error.code}")
    if isinstance(error, OSError) and web.timed_out(error):
        return ListingFault(f"GitHub did not answer the listing of {organization} within {web.REQUEST_TIMEOUT_SECONDS}s")
    return ListingFault(f"GitHub could not be reached for the listing of {organization}")


def list_organization(index: int, organization: str, token: str, fetch_listing: ListingFetch) -> tuple[str, ...]:
    """The public, non-archived, non-fork repositories GitHub lists for the organization, as `owner/name`, from one
    page. The token goes to GitHub's API only, never to git; a local run lists anonymously."""
    body, answer = fetch_listing(LISTING_URL.format(organization=organization), fleet_ci_time.api_headers(token), partial(listing_failure, index, organization))
    if NEXT_PAGE.search(answer.get("Link", "")):
        raise ListingFault(f"{organization} has more than 100 public repositories{output.SEPARATOR}quality reads one page")
    malformed = ListingFault(f"GitHub's listing of {organization} is not a list of repositories")
    try:
        listed = json.loads(body)
    except (ValueError, RecursionError) as error:
        raise malformed from error
    if not isinstance(listed, list) or not all(_is_listed_repository(entry) for entry in listed):
        raise malformed
    return tuple(entry["full_name"] for entry in listed if not (entry["private"] or entry["archived"] or entry["fork"]))


def _is_listed_repository(entry: object) -> bool:
    return (
        isinstance(entry, dict)
        and isinstance(entry.get("full_name"), str)
        and ENTRY.fullmatch(entry["full_name"]) is not None
        and all(isinstance(entry.get(flag), bool) for flag in ("private", "archived", "fork"))
    )


def exclude_found(found: Mapping[str, str], exclude: tuple[str, ...], unlisted: set[str]) -> tuple[dict[str, str], list[str]]:
    """The found names (by lower-cased name) less the excluded ones, and a fact per `exclude` entry that matches none of
    them, named by its place. `found` holds only what `list_organization` kept, so an entry naming a private repository
    reads exactly as a name GitHub does not list, and no fact repeats an entry. An entry whose organization's listing
    failed waits for the rerun."""
    facts = [
        f"{FLEET_PATH} exclude[{index}] matches no repository found"
        for index, entry in enumerate(exclude)
        if entry.lower() not in found and entry.partition("/")[0].lower() not in unlisted
    ]
    excluded = {entry.lower() for entry in exclude}
    return {key: name for key, name in found.items() if key not in excluded}, facts


def select_repositories(fleet: Fleet, token: str, fetch_listing: ListingFetch) -> tuple[str, ...]:
    """The found repositories of every organization less the excluded ones, plus the named ones, sorted by lower-cased
    name; every problem of every organization stands in one refusal before any clone."""
    found: dict[str, tuple[str, str]] = {}
    unlisted: set[str] = set()
    facts: list[str] = []
    shape_wrong = github_failed = False
    for index, organization in enumerate(fleet.organizations):
        try:
            names = list_organization(index, organization, token, fetch_listing)
        except ListingFault as fault:
            unlisted.add(organization.lower())
            github_failed |= not fault.in_file
            shape_wrong |= fault.in_file
            facts.append(str(fault))
        else:
            found.update({name.lower(): (organization, name) for name in names})
    for index, entry in enumerate(fleet.repositories):
        if entry.lower() in found:
            facts.append(f"{FLEET_PATH} repositories[{index}] is already in {found[entry.lower()][0]}")
            shape_wrong = True
    kept, exclude_facts = exclude_found({key: name for key, (_, name) in found.items()}, fleet.exclude, unlisted)
    shape_wrong |= bool(exclude_facts)
    facts.extend(exclude_facts)
    selected = {**kept, **{entry.lower(): entry for entry in fleet.repositories}}
    if not facts and not selected:
        facts.append(f"{FLEET_PATH} selects no repository")
        shape_wrong = True
    if facts:
        raise fleet_refusal(output.SEPARATOR.join((*facts, NOTHING_MEASURED)), shape=shape_wrong, rerun=github_failed)
    return tuple(selected[key] for key in sorted(selected))


def release_tags_or_none(tags: checkout.DatedReleases | ReleaseTagsError) -> checkout.ReleaseTags | None:
    return None if isinstance(tags, ReleaseTagsError) else tags.commits


def read_release_tags() -> checkout.DatedReleases:
    """Release tag -> commit and commit time of the gate repository, the annotated ones peeled, read anonymously; no tag is
    unreadable."""
    try:
        tags = checkout.read_dated_release_tags(process.Anonymous())
    except process.ProcessError as error:
        raise ReleaseTagsError(str(error)) from error
    if not tags.commits:
        raise ReleaseTagsError("no release tag")
    return tags


def measure_repository(name: str, time_left: float, verdict: branch_rules.Requirement) -> Row:
    """The repository's row; its clone ends within `time_left` seconds, and none starts without any."""
    if time_left <= 0:
        return Unjudged(name, f"the report's {REPORT_DEADLINE_SECONDS} seconds are spent")
    with process.scratch_directory() as scratch:
        network = process.network_git(process.Anonymous(), scratch)
        clone = scratch / "clone"
        try:
            cloned = git(["clone", "--depth", "1", "--no-tags", "--quiet", "--", repository_url(name), str(clone)], scratch, network,
                         min(CLONE_TIMEOUT_SECONDS, time_left))
            # git's own words name the local clone directory, so only its exit code is reported.
            if cloned.returncode != 0:
                return Unjudged(name, f"cannot clone (git exited {cloned.returncode})")
        except process.ProcessError as error:
            return Unjudged(name, f"cannot clone ({error})")
        try:
            head = process.unborn_aware_head_commit(clone, network.environment)
        except process.ProcessError:
            # The error names the local clone directory, which a published reason never carries.
            return Unjudged(name, "cannot read the cloned commit")
        if head is None:
            return Unjudged(name, "holds no commit")
        try:
            tracked = checkout.tracked_files(clone)
            modes = checkout.index_modes(clone)
            sources = ratchet.read_sources(clone, tracked)
            files, submodules = type_check.tree_paths(clone, modes)
        except report.CannotJudge as error:
            return Unjudged(name, f"cannot measure ({str(error).replace(str(clone), name)})")
        workflows = gate_calls.read_workflows(clone, tracked)
        declared = read_declared(clone, tracked)
        libraries = fleet_libraries.read_repository(clone, modes, sources)
        strict = read_strict_share(clone, modes, files, submodules)
    tree = ratchet.measure(sources)
    units = clones.units_of(sources, name)
    pairs = clones.summarise_pairs(clones.file_pairs(units).pairs)
    counted = suites.count_suites(tracked, sources)
    commit = head[:gate_calls.SHORT_COMMIT]
    languages, areas = ratchet.language_lines(tree), ratchet.summarise(tree)
    return Measured(name, commit, languages, areas, {source: tree.unparsable_count(source) for source in ratchet.FunctionSource}, pairs, units, counted, workflows, declared, verdict, libraries, strict)


def read_strict_share(clone: Path, modes: Mapping[str, str], files: list[str], submodules: list[str]) -> Cell:
    """The share of the Python files among `files` that a pyright table checks strictly, a whole percentage rounded down;
    a dash without a Python file, and the `pyproject.toml` files that cannot be read are named."""
    python = [path for path in files if path.endswith(type_check_table.PYTHON_SUFFIXES)]
    if not python:
        return DASH
    tables: list[type_check.Table] = []
    unreadable: list[str] = []
    for name in (path for path in modes if PurePosixPath(path).name == layout.PROJECT_FILE):
        try:
            tables.extend(type_check.tables(clone, modes, name.__eq__))
        except report.CannotJudge:
            unreadable.append(name)
    if unreadable:
        return CannotRead(tuple(unreadable))
    root = PurePosixPath(clone.resolve())
    strict: frozenset[str] = frozenset().union(
        *(type_check_table.strictly_checked(root, table.folder, table.settings, files, submodules) for table in tables)
    )
    return f"{len(strict) * 100 // len(python)} %"


def read_declared(clone: Path, tracked: list[str]) -> Declared:
    """The clone's gate settings, size baseline and the tables it holds, and import-linter config; a file that cannot be read is named."""
    unreadable: set[str] = set()
    settings, has_baseline, tables, has_import_config, has_adapter_contract = None, False, frozenset[str](), False, False
    try:
        settings = config.read_gate_table(clone) if config_entries.CONFIG_PATH in tracked else None
    except config_entries.ConfigError:
        unreadable.add(config_entries.CONFIG_PATH)
    try:
        baseline = baseline_file.read_baseline(clone)
        has_baseline = baseline is not None
        held = checkout.judged(repository.read_bytes, clone, baseline_file.BASELINE_PATH)
        tables = frozenset(name for name in TABLE_OF_SWITCH.values() if held is not None and baseline_file.holds_table(held, name))
    except (report.CannotJudge, baseline_file.SizeError):
        unreadable.add(baseline_file.BASELINE_PATH)
    try:
        has_import_config, has_adapter_contract = find_import_config(clone, tracked)
    except (repository.RepositoryFileError, architecture.ContractError):
        unreadable.add(IMPORT_LINTER_CONFIG)
    declares_catalogs, declares_logline = False, False
    try:
        declares_catalogs = catalog_rules.declares_catalogs(clone, tracked)
        declares_logline = logging_rule.declares_logline(clone, tracked)
    except report.CannotJudge:
        unreadable.add(catalog_rules.PYPROJECT)
    has_judged_project = any(project.packages for project in layout.python_projects(tracked)) or bool(
        layout.frontend_projects(tracked)
    )
    return Declared(
        settings, has_baseline, tables, has_import_config, has_adapter_contract,
        has_judged_project, declares_catalogs, declares_logline, frozenset(unreadable),
    )


def find_import_config(clone: Path, tracked: list[str]) -> tuple[bool, bool]:
    """Whether the clone holds an import-linter config, and in it a contract that carries the adapter id."""
    texts = {name: repository.read_text(clone, name) for name in tracked if name in architecture.CONFIG_FILES}
    config = architecture.find_config({name: text for name, text in texts.items() if text is not None})
    return config is not None, config is not None and architecture.adapter_carrier_index(config) is not None


def git(
    arguments: list[str], scratch: Path, network: process.NetworkGit, timeout: float
) -> subprocess.CompletedProcess[str]:
    return process.run(network.command(*arguments), cwd=scratch, env=network.environment, timeout=timeout)


def render(
    rows: list[Row], today: date, tags: checkout.DatedReleases | ReleaseTagsError, lags: pin_lag.Lags, ci_time: fleet_ci_time.FleetCiTime,
    between: list[fleet_clones.RepositoryPair],
) -> tuple[str, ...]:
    heading = f"**Fleet report, {today.isoformat()}, quality {__version__}**"
    table = table_lines(COLUMNS, (cells(row) for row in rows))
    pins = release_tags_or_none(tags)
    matrix_heading = f"**Repo × rule, {newest_release_words(tags)}**"
    every_release = f"Every gate release enforces {words_joined([rule.rule for rule in EVERY_RELEASE_ENFORCES])}."
    matrix = table_lines(MATRIX_COLUMNS, (matrix_cells(row, pins, lags) for row in rows))
    ci_heading = f"**CI time, last {fleet_ci_time.WINDOW_DAYS} days{output.SEPARATOR}{output.counted(ci_time.calls, 'API call')}**"
    ci_table = table_lines(fleet_ci_time.COLUMNS, (fleet_ci_time.table_cells(name, ci_time) for name in ci_time.rows))
    between_table = table_lines(fleet_clones.COLUMNS, (pair.cells for pair in between))
    suites_table = table_lines(fleet_suites.COLUMNS, (suites_cells(row) for row in rows))
    readings = {row.name: row.libraries for row in rows if isinstance(row, Measured)}
    library_rows = fleet_libraries.rows(readings)
    library_heading = fleet_libraries.heading(library_rows, len(readings), len(rows))
    library_table = table_lines(fleet_libraries.COLUMNS, (row.cells for row in library_rows))
    return (
        heading, "", *table, "", matrix_heading, "", every_release, "", *matrix, "", ci_heading, "", *ci_table, "",
        fleet_clones.heading(between), "", *between_table, "", library_heading, "", fleet_libraries.GUIDE, "", *library_table, "", fleet_suites.HEADING, "", *suites_table,
    )


def run_report(
    release_tags: TagReader, fetch_listing: ListingFetch, clock: Callable[[], float], now: datetime, channels: output.Channels,
    environment: Mapping[str, str], write_ci_time: bool = False,
) -> int:
    """Measures the fleet `quality/fleet.toml` selects where the door runs: the fleet line and a row on stderr as each
    repository is measured, then the tables on stdout and in the step summary, then the weekly CI time as JSON at
    `fleet_ci_time.DOCUMENT_PATH` when asked, then the closing line or the pair."""
    started = clock()
    today = now.date()
    token = environment.get(process.JOB_TOKEN_VARIABLE, "")
    try:
        fleet = read_fleet(Path("."))
        names = select_repositories(fleet, token, fetch_listing)
    except CannotJudge as refusal:
        output.write_pair(refusal.reason.fact, refusal.reason.next_steps, channels.err)
        return output.ExitCode.COULD_NOT_ANSWER
    width = max(output.SUBJECT_WIDTH, *map(len, names))
    show = partial(output.write_rows, channel=channels.err, subject_width=width)
    sources = output.SEPARATOR.join((*fleet.organizations, FLEET_PATH))
    show((output.Row(output.Glyph.NOTE, FLEET_SUBJECT, FleetEvent.FOUND, sources, count=len(names), counts_plural=False),))
    tags = _read_tags(release_tags, show)
    pins = release_tags_or_none(tags)
    lags = {} if isinstance(tags, ReleaseTagsError) else pin_lag.lags_of(tags.committed, now)
    run_deadline = RunDeadline(started + REPORT_DEADLINE_SECONDS, clock)
    # One report-level worker keeps the rules read and the CI-time read serial with each other, while the landing reads
    # overlap inside the latter; the rules come before the first clone so each glyph is final, the CI time beside the clones.
    with ThreadPoolExecutor(max_workers=1) as worker:
        requirements = worker.submit(branch_rules.read_requirements, names, token, fetch_listing, checkout.DEFAULT_BRANCH, run_deadline)
        reading = worker.submit(
            fleet_ci_time.read_fleet_ci_time, names, today, token, fetch_listing, checkout.DEFAULT_BRANCH, run_deadline,
        )
        rows = _measure_rows(names, requirements.result(), pins, lags, show, run_deadline)
        between = fleet_clones.pairs_between([unit for row in rows if isinstance(row, Measured) for unit in row.units])
        ci_time = reading.result()
    show(tuple(_unread_ci_time_row(name, row) for name, row in ci_time.rows.items() if row == fleet_ci_time.PartlyRead(fleet_ci_time.UNREADABLE)))
    tables = render(rows, today, tags, lags, ci_time, between)
    output.write_lines(tables, channels.out)
    try:
        output.append_step_summary(tables, environment)
    except OSError as error:
        output.write_pair(f"{output.STEP_SUMMARY_VARIABLE} is not writable{output.SEPARATOR}{error}", (FIX_THEN_RERUN,), channels.err)
        return output.ExitCode.COULD_NOT_ANSWER
    if write_ci_time:
        try:
            fleet_ci_time.write_document(ci_time, now)
        except OSError as error:
            output.write_pair(f"{fleet_ci_time.DOCUMENT_PATH} is not writable{output.SEPARATOR}{error}", (FIX_THEN_RERUN,), channels.err)
            return output.ExitCode.COULD_NOT_ANSWER
    problems = report_problems(rows, pins, lags, tags)
    if problems:
        output.write_pair(output.SEPARATOR.join((*problems, "the tables say so")), (Command(REPORT_COMMAND),), channels.err)
        return output.ExitCode.COULD_NOT_ANSWER
    counted = output.counted(len(rows), "repository", "repositories")
    ungated = sum(is_ungated(row) for row in rows)
    if ungated:
        output.write_closing_line(output.Glyph.NEEDS_YOU, (f"{ungated} of {counted} ungated", output.format_duration(clock() - started)), channels.err)
        return output.ExitCode.NO
    output.write_closing_line(output.Glyph.CLEAN, (f"{len(rows)} of {counted} measured", output.format_duration(clock() - started)), channels.err)
    return output.ExitCode.YES


def _measure_rows(
    names: tuple[str, ...], requirements: dict[str, branch_rules.Requirement], pins: checkout.ReleaseTags | None, lags: pin_lag.Lags,
    show: Callable[[tuple[output.Row, ...]], None], run_deadline: RunDeadline,
) -> list[Row]:
    rows: list[Row] = []
    for name in names:
        time_left = run_deadline.left()
        measured = measure_repository(name, time_left, requirements[name])
        show((report_row(measured, pins, lags, time_left - run_deadline.left()),))
        rows.append(measured)
    return rows


def _unread_ci_time_row(name: str, reading: fleet_ci_time.PartlyRead) -> output.Row:
    return output.Row(output.Glyph.COULD_NOT_CHECK, name, FleetEvent.PARTLY_READ, reading.reason, descriptive=True)


def _read_tags(release_tags: TagReader, show: Callable[[tuple[output.Row, ...]], None]) -> checkout.DatedReleases | ReleaseTagsError:
    """The gate's release tags, read before any clone so each row's glyph is final when it prints; a failed read is its row."""
    try:
        return release_tags()
    except ReleaseTagsError as error:
        show((output.Row(output.Glyph.COULD_NOT_CHECK, RELEASE_TAGS_SUBJECT, FleetEvent.NOT_READ, str(error), descriptive=True),))
        return error


def unread_files(row: Measured, pins: checkout.ReleaseTags | None, lags: pin_lag.Lags) -> tuple[str, ...]:
    """The files the row's size and matrix cells could not read, each once, in cell order."""
    cells = (row.strict, *matrix_cells(row, pins, lags))
    return tuple(dict.fromkeys(file for cell in cells if isinstance(cell, CannotRead) for file in cell.files))


def report_row(row: Row, pins: checkout.ReleaseTags | None, lags: pin_lag.Lags, seconds: float) -> output.Row:
    if isinstance(row, Unjudged):
        return output.Row(output.Glyph.COULD_NOT_CHECK, row.name, FleetEvent.NOT_MEASURED, row.reason, descriptive=True)
    unread = unread_files(row, pins, lags)
    if unread:
        return output.Row(output.Glyph.COULD_NOT_CHECK, row.name, FleetEvent.PARTLY_READ, str(CannotRead(unread)), descriptive=True)
    if is_ungated(row):
        return output.Row(output.Glyph.NEEDS_YOU, row.name, FleetEvent.UNGATED, UNGATED_WORDS, descriptive=True)
    return output.Row(output.Glyph.CLEAN, row.name, FleetEvent.MEASURED, f"{row.commit}{output.SEPARATOR}{output.format_duration(seconds)}")


def is_ungated(row: Row) -> bool:
    """A repository that holds the config whose default branch does not require the verdict."""
    return isinstance(row, Measured) and verdict_cell(row.declared, row.verdict) == branch_rules.Requirement.NOT_REQUIRED.value


def report_problems(rows: list[Row], pins: checkout.ReleaseTags | None, lags: pin_lag.Lags, tags: checkout.DatedReleases | ReleaseTagsError) -> list[str]:
    """What keeps the report from being whole, in the pair's order; empty when every repository was measured."""
    not_measured = sum(isinstance(row, Unjudged) for row in rows)
    partly_read = sum(isinstance(row, Measured) and bool(unread_files(row, pins, lags)) for row in rows)
    ungated = sum(is_ungated(row) for row in rows)
    tags_unread = isinstance(tags, ReleaseTagsError)
    problems = []
    if not_measured:
        problems.append(f"{not_measured} of {output.counted(len(rows), 'repository', 'repositories')} not measured")
    if partly_read:
        problems.append(f"{partly_read} partly read")
    if ungated and (not_measured or partly_read or tags_unread):
        problems.append(f"{ungated} ungated")
    if tags_unread:
        problems.append("the release tags not read")
    return problems


def words_joined(words: list[str]) -> str:
    return f"{', '.join(words[:-1])} and {words[-1]}" if len(words) > 1 else "".join(words)


def newest_release_words(tags: checkout.DatedReleases | ReleaseTagsError) -> str:
    if isinstance(tags, ReleaseTagsError):
        return f"newest release unreadable ({tags}), pins shown as commits"
    return f"newest release {checkout.newest_release(tags.commits)}"


def matrix_cells(row: Row, tags: checkout.ReleaseTags | None, lags: pin_lag.Lags) -> tuple[Cell, ...]:
    if not isinstance(row, Measured):
        return (row.name, status_label(row), *("",) * (len(MATRIX_COLUMNS) - 2))
    verdict = verdict_cell(row.declared, row.verdict)
    if row.workflows.unreadable:
        unread = CannotRead(row.workflows.unreadable)
        return (row.name, *(verdict if column == VERDICT_COLUMN else unread for column in MATRIX_COLUMNS[1:]))
    is_gate = row.name == checkout.GATE_REPOSITORY
    release = gate_release(row.workflows.gate, is_gate, tags)
    return (
        row.name,
        pin_cell(row.workflows.gate, "no gate", is_gate, tags, lags),
        pin_cell(row.workflows.codeql, "none", is_gate, tags, lags),
        *settings_cells(row.declared, release),
        verdict,
        *(rule_cell(rule, release, row.declared) for rule in SWITCHED_RULES),
    )


def table_lines(columns: tuple[str, ...], rows: Iterable[tuple[Cell, ...]]) -> list[str]:
    return [table_line(columns), "|---" * len(columns) + "|", *map(table_line, rows)]


def table_line(values: tuple[Cell, ...]) -> str:
    return "| " + " | ".join(markdown_text(str(value)) for value in values) + " |"


def markdown_text(text: str) -> str:
    """Text a cell shows as written: a backslash before each character markdown reads as syntax, so repository text
    opens no HTML comment, link, emphasis or new cell in the published summary."""
    return "".join(f"\\{character}" if character in MARKDOWN_SYNTAX else character for character in text)


def cells(row: Row) -> tuple[Cell, ...]:
    if isinstance(row, Measured):
        return measured_cells(row)
    return (row.name, DASH, status_label(row), *("",) * (len(COLUMNS) - 3))


def suites_cells(row: Row) -> tuple[str, ...]:
    if isinstance(row, Measured):
        return fleet_suites.cells(row.name, row.suites)
    return fleet_suites.unjudged_cells(row.name, status_label(row))


def status_label(row: Unjudged) -> str:
    return f"cannot judge: {row.reason}"


def measured_cells(row: Measured) -> tuple[Cell, ...]:
    production, tests = row.areas[ratchet.Area.PRODUCTION], row.areas[ratchet.Area.TESTS]
    ratio = f"{tests.lines / production.lines:.2f}" if production.lines else DASH
    debts = (f"{production.debt[metric]} / {tests.debt[metric]}" for metric in DEBT_COLUMNS)
    lines = f"{production.lines:,} / {tests.lines:,}"
    return (row.name, row.commit, languages_cell(row), lines, ratio, *debts, clone_pairs_cell(row), row.strict, unparsable_note(row))


def languages_cell(row: Measured) -> str:
    return " · ".join(f"{language.value} {lines:,}" for language, lines in row.languages.items()) or DASH


def clone_pairs_cell(row: Measured) -> str:
    return f"{row.pairs[ratchet.Area.PRODUCTION]} / {row.pairs[ratchet.Area.TESTS]}"


def unparsable_note(row: Measured) -> str:
    return ", ".join(
        f"{output.counted(count, 'file')} {source.value}" for source, count in row.unparsable.items() if count
    )
