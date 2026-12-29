"""The type-check rule: the form of each `[tool.pyright]` table, the files it covers and the lock that pins pyright. It
never runs pyright."""

import re
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from quality import checkout, fleet_sources, layout, pytest_options, repository, type_check_table
from quality.report import Finding, FindingEvent, RuleResult
from quality.rules import Rule

TOOL = ("tool", "pyright")
TABLE_NAME = TOOL[-1]
ENVIRONMENTS_KEY = "executionEnvironments"
PATH_LIST_KEYS = frozenset({"include", "exclude", type_check_table.STRICT})
LISTED_KEYS = PATH_LIST_KEYS | {
    type_check_table.MODE_KEY, ENVIRONMENTS_KEY, "extraPaths", "stubPath", "venvPath", "venv", "pythonVersion", "pythonPlatform"
}
ENVIRONMENT_KEYS = frozenset({"root", "extraPaths"})
MODES = (type_check_table.STRICT, "standard", "basic")
REPORT_PREFIX = "report"
REPORT_LEVEL = "error"
OTHER_CONFIG = "pyrightconfig.json"
PNPM_LOCK = "pnpm-lock.yaml"
PINNED_PACKAGE = "pyright"
# pnpm names a package it locks on a line of its own, two spaces deep.
PNPM_PINNED = re.compile(rb"^ {2}pyright@[^\s:]+:\r?$", re.MULTILINE)
# The strings of TOML and its comment, each string of three quotes before the one of a single such quote.
TOML_STRINGS_AND_COMMENT = (
    re.compile(r'''"""(?:\\[\s\S]|[^\\])*?"""'''),
    re.compile(r"'{3}[\s\S]*?'{3}"),
    re.compile(r'"(?:\\.|[^"\\\n])*"'),
    re.compile(r"'[^'\n]*'"),
    re.compile(r"#.*"),
)
# What makes the string before it a key.
TOML_KEY_MARK = re.compile(r"[ \t]*[.=]")
HEADING = re.compile(r"\s*\[\[?\s*tool\s*\.\s*pyright\s*(?:\.\s*([\w.-]+)\s*)?\]")
FIX = "follow Type checking in overnightworks/quality docs/proof.md"


@dataclass(frozen=True)
class Table:
    """The `[tool.pyright]` table of the project whose `pyproject.toml` is `path`."""

    path: str
    settings: Mapping[str, object]
    text: str

    @property
    def folder(self) -> str:
        return str(PurePosixPath(self.path).parent)

    def finding(
        self, fact: str, key: str | None = None, section: str = TABLE_NAME, event: FindingEvent = FindingEvent.INVALID
    ) -> Finding:
        return Finding(Rule.TYPE_CHECK, self.path, _line(self.text, key, section), fact, FIX, event=event)


def check_type_check(root: Path, modes: Mapping[str, str]) -> RuleResult:
    """The findings on the pyright tables of the projects `modes` (the index) places and on the files pyright reads instead
    of them; the extent counts the files the tables check."""
    tracked, submodules = tree_paths(root, modes)
    found = list(tables(root, modes))
    findings = [
        Finding(Rule.TYPE_CHECK, path, None, f"pyright reads it instead of [{'.'.join(TOOL)}]", FIX, event=FindingEvent.INVALID)
        for path in tracked
        if PurePosixPath(path).name == OTHER_CONFIG
    ]
    checked = 0
    if found:
        coverage, checked = _coverage_findings(PurePosixPath(root.resolve()), found, tracked, submodules)
        findings += [finding for table in found for finding in _key_findings(table)] + coverage
        if not _holds_pinned_package(root, tracked):
            findings.append(found[0].finding("no lock holds pyright", event=FindingEvent.UNPINNED))
    return RuleResult(sorted(findings, key=lambda found: (found.path, found.line or 0, found.fact)), checked, False)


def tree_paths(root: Path, modes: Mapping[str, str]) -> tuple[list[str], list[str]]:
    """The tracked files the tree holds, and the submodules, whose content is unlisted."""
    present = checkout.on_disk(root, list(modes))
    files = [path for path in present if modes[path] != layout.GITLINK_MODE]
    return files, [path for path in present if modes[path] == layout.GITLINK_MODE]


def tables(root: Path, modes: Mapping[str, str], wanted: Callable[[str], bool] = lambda _: True) -> Iterator[Table]:
    """The pyright table of each project's `pyproject.toml` that `wanted` accepts and that holds one."""
    for name, content in layout.pyproject_contents(root, modes, wanted).items():
        settings = pytest_options.table_at(pytest_options.toml_document(name, content), TOOL)
        if settings is not None:
            yield Table(name, settings, content.decode("utf-8"))


def _coverage_findings(
    root: PurePosixPath, found: Sequence[Table], tracked: Collection[str], submodules: Collection[str]
) -> tuple[list[Finding], int]:
    """The files pyright leaves unchecked and the tables that check none, and how many files the tables check together."""
    readings = [
        (table, type_check_table.read_table(root, table.folder, table.settings, tracked, submodules)) for table in found
    ]
    checked = frozenset().union(*(reading.checked for _, reading in readings))
    skipped = {where for _, reading in readings for path, where in reading.skipped.items() if path not in checked}
    findings = [
        Finding(Rule.TYPE_CHECK, where, None, "pyright skips it although [tool.pyright] covers it", FIX, event=FindingEvent.INVALID)
        for where in skipped
    ]
    for table, reading in readings:
        for entry, paths in reading.excluded.items():
            left = [path for path in paths if path not in checked]
            if left:
                findings.append(table.finding(f'exclude "{entry}" leaves {len(left)} Python files unchecked', "exclude"))
        if not reading.checked:
            findings.append(table.finding("[tool.pyright] checks no tracked file"))
    return findings, len(checked)


def _key_findings(table: Table) -> Iterator[Finding]:
    for key, value in table.settings.items():
        if key.startswith(REPORT_PREFIX):
            if value != REPORT_LEVEL:
                yield table.finding(f'[tool.pyright] {key} is not "{REPORT_LEVEL}"', key)
        elif key not in LISTED_KEYS:
            yield table.finding(_unlisted(key), key)
        elif key in PATH_LIST_KEYS and type_check_table.path_list(value) is None:
            yield table.finding(f"[tool.pyright] {key} is not a list of relative paths without a pattern", key)
        elif key == type_check_table.MODE_KEY and value not in MODES:
            yield table.finding(f"[tool.pyright] {key} is not {', '.join(MODES[:-1])} or {MODES[-1]}", key)
        elif key == ENVIRONMENTS_KEY:
            yield from _environment_findings(table, value)


def _environment_findings(table: Table, value: object) -> Iterator[Finding]:
    if not isinstance(value, list) or not all(isinstance(entry, dict) for entry in value):
        yield table.finding(f"[tool.pyright] {ENVIRONMENTS_KEY} is not a list of entries", ENVIRONMENTS_KEY)
        return
    for key in dict.fromkeys(key for entry in value for key in entry if key not in ENVIRONMENT_KEYS):
        yield table.finding(_unlisted(f"{ENVIRONMENTS_KEY}.{key}"), key, ENVIRONMENTS_KEY)


def _unlisted(key: str) -> str:
    return f"[tool.pyright] {key} is not one the standard lists"


def _line(text: str, key: str | None, section: str) -> int | None:
    """The line that shows `key` of `section`, else the table's heading, else the first heading of pyright's tables; None
    where the text shows none."""
    shown = None if key is None else _key_line(text, key, section)
    if shown is not None:
        return shown
    table = pytest_options.table_lines(text, _heading_name, TABLE_NAME)
    return table.table or table.first


def _key_line(text: str, key: str, section: str) -> int | None:
    """The line of `key` under a heading of `section`; for an environment's key in an inline value, its line there; else the
    heading of the subtable it is."""
    assigned = _assignment_line(text, key, section)
    if assigned is not None:
        return assigned
    if section == TABLE_NAME:
        return _heading_line(text, key)
    value = _assignment_line(text, section, TABLE_NAME)
    return _heading_line(text, f"{section}.{key}") if value is None else _inline_line(text, key, value)


def _assignment_line(text: str, key: str, section: str) -> int | None:
    assignment = re.compile(rf"""\s*(["']?){re.escape(key)}\1\s*[.=]""")
    return pytest_options.table_lines(text, _heading_name, section, assignment).key


def _heading_line(text: str, section: str) -> int | None:
    return pytest_options.table_lines(text, _heading_name, section).table


def _inline_line(text: str, key: str, start: int) -> int:
    """The line that assigns `key` in the inline value assigned at line `start`, else that line."""
    assignment = re.compile(rf"""(?<![\w.-])["']?{re.escape(key)}["']?(?:\s*\.\s*(?:"[^"]*"|'[^']*'|[\w-]+))*\s*=""")
    lines = pytest_options.config_lines(text)[start - 1 :]
    end = next((count for count in range(1, len(lines) + 1) if _is_toml(lines[:count])), len(lines))
    value = "\n".join(lines[:end])
    code = _without_values_and_comments(value).split("\n")
    return next((number for number, line in enumerate(code, start) if assignment.search(line)), start)


def _without_values_and_comments(value: str) -> str:
    """`value` where a comment and a string that is no key leave only their line breaks."""
    kept: list[str] = []
    end = 0
    while found := _next_string_or_comment(value, end):
        is_key = TOML_KEY_MARK.match(value, found.end())  # never after a comment, which runs to the end of its line
        kept += [value[end : found.start()], found[0] if is_key else "\n" * found[0].count("\n")]
        end = found.end()
    return "".join(kept) + value[end:]


def _next_string_or_comment(value: str, start: int) -> re.Match[str] | None:
    """The first string or comment of `value` from `start` on; where two begin at one place, the form listed first."""
    found = (form.search(value, start) for form in TOML_STRINGS_AND_COMMENT)
    return min(filter(None, found), key=lambda match: match.start(), default=None)


def _is_toml(lines: Sequence[str]) -> bool:
    """Whether the lines from an assignment on are TOML, which they first are where its value ends."""
    try:
        repository.parse_toml("\n".join(lines))
    except repository.TomlError:
        return False
    return True


def _heading_name(line: str) -> str | None:
    heading = HEADING.match(line)
    return None if heading is None else heading.group(1) or TABLE_NAME


def _holds_pinned_package(root: Path, tracked: Sequence[str]) -> bool:
    """Whether a tracked uv.lock or pnpm-lock.yaml holds pyright; every lock is read, so an unreadable one never passes unseen."""
    uv = fleet_sources.read_locks(root, tracked)
    pnpm = checkout.read_existing(repository.read_bytes, root, [name for name in tracked if PurePosixPath(name).name == PNPM_LOCK])
    in_uv = any(PINNED_PACKAGE in fleet_sources.locked_versions(lock) for lock in uv)
    return in_uv or any(PNPM_PINNED.search(content) for content in pnpm.values())
