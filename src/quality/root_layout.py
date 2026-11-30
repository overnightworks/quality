"""The `root-layout` rule: every tracked root entry is on quality's base list, accepted by its case or declared with
`[[root.allow]]`. A case is a directory that a tracked name shows the shape of; the rule reads names, never content."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from quality.config_allowances import DECLARATION_NEEDS, ROOT_ALLOWANCE_HEADING, RootEntry
from quality.config_entries import CONFIG_PATH, delete_entry_fix
from quality.layout import PACKAGE_FILE, PROJECT_FILES
from quality.report import Finding, FindingEvent
from quality.rules import Rule

# A directory is written with its trailing slash, as `[[root.allow]]` writes it.
ROOT_BASE_FILES = frozenset({
    "README.md", "AGENTS.md", "CLAUDE.md", "HEART.md", "LICENSE",
    ".gitignore", ".gitattributes", ".gitmodules",
    "pyproject.toml", "uv.lock", ".python-version",
    "package.json", "pnpm-lock.yaml", "package-lock.json",
    "Cargo.toml", "Cargo.lock", "rust-toolchain.toml",
    "Dockerfile", ".dockerignore", "compose.yaml", "compose.yml", "docker-compose.yaml", "docker-compose.yml",
    "sonar-project.properties", ".importlinter", ".pre-commit-config.yaml",
    "tsconfig.json", "vitest.config.ts", "Makefile", "mise.toml", "mise.lock", "pnpm-workspace.yaml", "alembic.ini", ".sops.yaml",
})
ROOT_BASE_DIRECTORIES = frozenset({
    ".github/", ".aco/", "quality/", "src/", "tests/", "docs/", "scripts/",
    ".claude/", ".claude-plugin/", ".codex/", ".agents/",
})
ROOT_BASE_ENTRIES = ROOT_BASE_FILES | ROOT_BASE_DIRECTORIES

PLUGIN_MANIFESTS = frozenset({".claude-plugin/plugin.json", ".codex-plugin/plugin.json"})

FLUX_CLUSTERS = "clusters"
FLUX_DIRECTORY = "flux-system"

DOCKERFILE_SUFFIX = ".Dockerfile"


@dataclass(frozen=True)
class CaseCondition:
    """What a case needs of the tracked paths: `sentence` finishes "accepted where", and `met` is the check of that sentence."""

    sentence: str
    met: Callable[[frozenset[str]], bool]


@dataclass(frozen=True)
class RootCase:
    """A root directory accepted where its condition holds over the tracked paths."""

    entry: str
    condition: CaseCondition


def _tracks(path: str) -> CaseCondition:
    return CaseCondition(f"{path} is tracked", lambda tracked: path in tracked)


def _directory_of_manifested_folders(directory: str, manifests: frozenset[str]) -> CaseCondition:
    """Each child folder of `directory` that holds a tracked file holds one of `manifests` at that path directly under it,
    and at least one does."""

    def met(tracked: frozenset[str]) -> bool:
        children = {parts[1] for parts in (path.split("/") for path in tracked) if len(parts) > 2 and parts[0] + "/" == directory}
        return bool(children) and all(any(f"{directory}{child}/{name}" in tracked for name in manifests) for child in children)

    return CaseCondition(f"it holds folders and each holds a {' or '.join(sorted(manifests))}", met)


def _named_dockerfile_directly_in(directory: str) -> CaseCondition:
    def met(tracked: frozenset[str]) -> bool:
        names = (path.removeprefix(directory) for path in tracked if path.startswith(directory))
        return any("/" not in name and name.endswith(DOCKERFILE_SUFFIX) and name != DOCKERFILE_SUFFIX for name in names)

    return CaseCondition(f"a <name>{DOCKERFILE_SUFFIX} directly in {directory} is tracked", met)


def _flux_bootstrap() -> CaseCondition:
    def met(tracked: frozenset[str]) -> bool:
        return any(len(parts) > 3 and parts[0] == FLUX_CLUSTERS and parts[2] == FLUX_DIRECTORY for parts in (path.split("/") for path in tracked))

    return CaseCondition(f"a file under {FLUX_CLUSTERS}/<name>/{FLUX_DIRECTORY}/ is tracked", met)


ROOT_CASES = (
    RootCase("frontend/", _tracks(f"frontend/{PACKAGE_FILE}")),
    RootCase("legal/", _tracks("legal/datenschutz.html")),
    RootCase("packages/", _directory_of_manifested_folders("packages/", PROJECT_FILES)),
    RootCase("providers/", _directory_of_manifested_folders("providers/", PROJECT_FILES)),
    RootCase("plugins/", _directory_of_manifested_folders("plugins/", PLUGIN_MANIFESTS)),
    RootCase("docker/", _named_dockerfile_directly_in("docker/")),
    *(RootCase(entry, _flux_bootstrap()) for entry in (f"{FLUX_CLUSTERS}/", "infrastructure/", "apps/")),
)

_BASE_SPELLINGS = {entry.casefold(): entry for entry in ROOT_BASE_ENTRIES}
_CASES_BY_ENTRY = {case.entry: case for case in ROOT_CASES}
_CASES_BY_SPELLING = {case.entry.casefold(): case for case in ROOT_CASES}


def check_root_layout(tracked: list[str], allowances: Sequence[RootEntry]) -> list[Finding]:
    """Every tracked root entry, a directory with its trailing `/`, is on the base list, accepted by its case or declared;
    a declaration that matches no tracked root entry, or of an entry the base list or its case already accepts, is a finding
    too. Findings are sorted by entry."""
    entries = {name.partition("/")[0] + "/" if "/" in name else name for name in tracked}
    declared = {allowance.entry for allowance in allowances}
    tracked_paths = frozenset(tracked)
    findings = [
        _unlisted_root_entry(entry)
        for entry in entries - ROOT_BASE_ENTRIES - declared
        if not _accepted_by_case(entry, tracked_paths)
    ]
    findings += [_stale_root_declaration(entry, entries) for entry in declared - entries]
    findings += [_needless_root_declaration(entry) for entry in declared & entries if _needs_no_declaration(entry, tracked_paths)]
    return sorted(findings, key=lambda finding: finding.path)


def _needs_no_declaration(entry: str, tracked: frozenset[str]) -> bool:
    return entry in ROOT_BASE_ENTRIES or _accepted_by_case(entry, tracked)


def _accepted_by_case(entry: str, tracked: frozenset[str]) -> bool:
    case = _CASES_BY_ENTRY.get(entry)
    return case is not None and case.condition.met(tracked)


def _unlisted_fact(entry: str) -> str:
    facts = ["not on quality's base list"]
    if base_spelling := _BASE_SPELLINGS.get(entry.casefold()):
        facts.append(f"the list spells it {base_spelling}")
    if case := _CASES_BY_SPELLING.get(entry.casefold()):
        if entry != case.entry:
            facts.append(f"its case spells it {case.entry}")
        facts.append(f"accepted where {case.condition.sentence}")
    return " · ".join(facts)


def _unlisted_root_entry(entry: str) -> Finding:
    return Finding(
        Rule.ROOT_LAYOUT, entry, None,
        _unlisted_fact(entry),
        f"move it to its owner's directory, or declare it in {CONFIG_PATH} with {ROOT_ALLOWANCE_HEADING}: the entry, {DECLARATION_NEEDS}",
        event=FindingEvent.UNLISTED,
    )


def _needless_root_declaration(entry: str) -> Finding:
    fact = "on quality's base list" if entry in ROOT_BASE_ENTRIES else f"accepted where {_CASES_BY_ENTRY[entry].condition.sentence}"
    return Finding(Rule.ROOT_LAYOUT, entry, None, fact, delete_entry_fix(ROOT_ALLOWANCE_HEADING), event=FindingEvent.UNUSED)


def _stale_root_declaration(entry: str, tracked_entries: set[str]) -> Finding:
    hint = f" · the repository tracks {entry}/" if f"{entry}/" in tracked_entries else ""
    return Finding(
        Rule.ROOT_LAYOUT, entry, None,
        f"{ROOT_ALLOWANCE_HEADING} matches no tracked root entry{hint}",
        delete_entry_fix(ROOT_ALLOWANCE_HEADING),
        event=FindingEvent.UNUSED,
    )
