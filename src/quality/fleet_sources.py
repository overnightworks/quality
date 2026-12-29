"""The `fleet-source` rule: a fleet package a tracked uv.lock or pnpm-lock.yaml holds must come from where the fleet
publishes it, never from an index, where the bare name may belong to a stranger, and by a git tag, so that Dependabot's `uv`
entry can move it, or by a release tarball. All pins of one fleet repository name one release."""

import re
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path, PurePosixPath
from typing import NamedTuple
from urllib.parse import parse_qs, urlsplit

from packaging.utils import canonicalize_name
from yaml.nodes import Node, SequenceNode

from quality import checkout, dependabot_entries, repository, workflow_document
from quality.checkout import DEPENDABOT_CONFIG
from quality.dependabot_entries import INDENT, Gap
from quality.report import CannotJudge, Example, Finding, FindingEvent, RuleResult
from quality.rules import Rule

LOCK_FILE = "uv.lock"
PNPM_LOCK = "pnpm-lock.yaml"
PNPM_VERSION = "9.0"
FLEET_PREFIX = "overnightworks-"
FLEET_PATTERN = f"{FLEET_PREFIX}*"
INDEX_SOURCE = "registry"
GIT_SOURCE = "git"
OWN_SOURCES = frozenset({"editable", "virtual", "directory", "path"})
PINNED_SOURCES = frozenset({GIT_SOURCE, "url", *OWN_SOURCES})
CLIENT_PACKAGES = frozenset({"overnightworks-speech-client", "overnightworks-video-client"})
ECOSYSTEM = "uv"
STANDARD = 'docs/release.md, "Depending on a fleet package"'
REFERENCE = f" ({STANDARD})"
GLOB_UNSUPPORTED = re.compile(r"[?\[\]{}]")
# pnpm writes an entry as `<name>@<address>:` two spaces deep. A `snapshots:` line with a peer suffix in parentheses or ` {}`
# is another line form, and its package stands under `packages:` too.
PNPM_ENTRY = re.compile(rf"^ {{2}}({FLEET_PREFIX}[^@\s]+)@([^\s(]+):\r?$", re.MULTILINE)
PNPM_LOCKFILE_VERSION = re.compile(r"^lockfileVersion: *'?([^'\s]*)", re.MULTILINE)
RELEASE_TARBALL = re.compile(r"https://github\.com/overnightworks/([^/]+)/releases/download/([^/]+)/[^/]+\.tgz")


FLEET_GROUP = dependabot_entries.WantedGroup("fleet", FLEET_PATTERN, "has no group that takes every fleet name of its locks, and only those, for every bump")
LOCKFILE_ONLY = Gap("sets versioning-strategy lockfile-only", "replace its versioning-strategy", ("versioning-strategy: auto",))
NO_PULL_REQUESTS = Gap("sets open-pull-requests-limit 0", "replace its open-pull-requests-limit", ("open-pull-requests-limit: 5",))
ALLOW_LEAVES_OUT = Gap(
    "has an allow list that leaves a fleet name out", "add the fleet to its allow list", ("allow:", f'{INDENT}- dependency-name: "{FLEET_PATTERN}"')
)
ENTRY_GAPS = (dependabot_entries.NOT_EVERY_DAY, FLEET_GROUP.gap, dependabot_entries.cooldown_gap(FLEET_PATTERN, False))


class TagLock(NamedTuple):
    """A lock that holds a fleet package from a git tag: where Dependabot finds it, the fleet packages it takes from git
    and the fleet packages of its own workspace."""

    directory: str
    fleet: tuple[str, ...]
    own: frozenset[str]


class Pin(NamedTuple):
    """A fleet package a lock holds at one release of its repository, and what in its manifest names that release."""

    repository: str
    package: str
    tag: str
    lock: str
    manifest_line: str


class JudgedLock(NamedTuple):
    """One lock judged: the findings of its fleet packages, the releases it pins and, for a uv.lock that takes one from a
    git tag, what Dependabot needs to know of it."""

    findings: list[Finding]
    pins: list[Pin]
    tag_lock: TagLock | None


def sources_form(package_name: str) -> Example:
    """The declaration of a fleet package: the dependency by name, or by git address without a ref for a tool installed
    without its lock, and its source by git tag in `[tool.uv.sources]`."""
    return Example(
        f"declare {package_name} by name in the host's pyproject.toml, or for a tool installed without its lock as "
        f"{package_name} @ git+https://github.com/overnightworks/<repository> with no ref, and pin it by git tag as {STANDARD} says, "
        "then run uv lock",
        ("[tool.uv.sources]", f'{package_name} = {{ git = "https://github.com/overnightworks/<repository>", tag = "vX.Y.Z" }}'),
    )


def tarball_form(package_name: str) -> Example:
    """The declaration of a fleet npm package: its `package.json` line with the release tarball."""
    return Example(
        f"pin {package_name} in its package.json by its release tarball as {STANDARD} says, then run pnpm install",
        (f'"{package_name}": "https://github.com/overnightworks/<repository>/releases/download/vX.Y.Z/{package_name}-X.Y.Z.tgz"',),
    )


def check_fleet_sources(root: Path, tracked: Sequence[str]) -> RuleResult:
    """The fleet packages each tracked uv.lock resolves from an index or from no tag, those each tracked pnpm-lock.yaml
    holds by no release tarball, the fleet repositories the locks pin at several releases, and the `uv` entries of
    `.github/dependabot.yml` that let a tag move; the extent is the locks read. A lock tracked under several names is
    judged once, under the first."""
    judged = [_judged_lock(name, read_lock(root, name)) for name in locks_by_file(root, tracked).values()]
    judged += [_judged_pnpm_lock(name, content) for name, content in read_pnpm_locks(root, tracked).items()]
    findings = [finding for lock in judged for finding in lock.findings]
    findings += _release_findings(pin for lock in judged for pin in lock.pins)
    tag_locks = [lock.tag_lock for lock in judged if lock.tag_lock is not None]
    if tag_locks:
        findings += _entry_findings(root, tracked, tag_locks)
    return RuleResult(findings, len(judged), False)


def locks_by_file(root: Path, tracked: Sequence[str], lock_file: str = LOCK_FILE) -> dict[Path, str]:
    """Each tracked `lock_file` the tree still holds, by the file it resolves to, under the first name that leads to it."""
    names = checkout.on_disk(root, [name for name in tracked if PurePosixPath(name).name == lock_file])
    locks: dict[Path, str] = {}
    for name in names:
        locks.setdefault(checkout.judged(repository.resolve_file, root, name), name)
    return locks


def read_locks(root: Path, tracked: Sequence[str]) -> list[dict]:
    """The tables of each tracked `uv.lock`, a lock tracked under several names once."""
    return [read_lock(root, name) for name in locks_by_file(root, tracked).values()]


def read_pnpm_locks(root: Path, tracked: Sequence[str]) -> dict[str, bytes]:
    """The bytes of each tracked `pnpm-lock.yaml`, a lock tracked under several names once."""
    names = list(locks_by_file(root, tracked, PNPM_LOCK).values())
    return checkout.read_existing(repository.read_bytes, root, names)


def read_lock(root: Path, name: str) -> dict:
    """The tables of the lock `name`; one that is no TOML or whose packages are no list of tables cannot be judged."""
    content = checkout.judged(repository.read_bytes, root, name)
    try:
        lock = repository.parse_toml_file(name, content or b"")
    except repository.TomlError as error:
        raise CannotJudge(str(error)) from error
    packages = lock.get("package", [])
    if not isinstance(packages, list) or not all(isinstance(package, dict) for package in packages):
        raise CannotJudge(f"{name} is not a uv lock: its packages are not a list of tables")
    return lock


def locked_versions(lock: dict) -> dict[str, str]:
    """The version of each package the lock holds, by canonical name."""
    return {canonicalize_name(str(package.get("name", ""))): str(package.get("version", "")) for package in lock.get("package", [])}


def _unpinned(query: dict[str, list[str]]) -> str | None:
    """How a git source's query is locked when at no tag, in words: by a revision, at a branch or at no ref."""
    if "tag" in query:
        return None
    if "rev" in query:
        return f"by rev {query['rev'][0]}, which uv keeps as a revision; the sources table's tag key pins a tag"
    ref = f"branch {query['branch'][0]}" if "branch" in query else "no ref"
    return f"at {ref}, not at a tag"


def _source(name: str, package_name: str, package: dict) -> dict:
    """The source a lock's package comes from, keyed by its kinds."""
    source = package.get("source")
    if not isinstance(source, dict) or not source:
        raise CannotJudge(f"{name}: {package_name} has no source")
    if INDEX_SOURCE not in source and not source.keys() <= PINNED_SOURCES:
        raise CannotJudge(f"{name}: {package_name} has a source of a kind quality does not know")
    return source


def _unpinned_finding(name: str, package_name: str, version: str, query: dict[str, list[str]]) -> Finding | None:
    """The finding for a git package locked at no tag, none for one at a tag."""
    locked = _unpinned(query)
    if locked is None:
        return None
    fact = f"{package_name} {version} is locked {locked}"
    return Finding(Rule.FLEET_SOURCE, name, None, fact, sources_form(package_name), event=FindingEvent.UNPINNED)


def _repository_key(name: str) -> str:
    """A fleet repository's name as its pins are compared: without a trailing `.git` and without regard to case."""
    return name.lower().removesuffix(".git")


def _judged_lock(name: str, lock: dict) -> JudgedLock:
    """A uv.lock judged by the source of each of its fleet packages."""
    findings: list[Finding] = []
    pins: list[Pin] = []
    git_names: list[str] = []
    own: set[str] = set()
    for package in lock.get("package", []):
        package_name = str(package.get("name", ""))
        canonical = canonicalize_name(package_name)
        if not canonical.startswith(FLEET_PREFIX):
            continue
        source = _source(name, package_name, package)
        version = package.get("version", "")
        if INDEX_SOURCE in source:
            fact = f"{package_name} {version} resolves from {source[INDEX_SOURCE]}"
            findings.append(Finding(Rule.FLEET_SOURCE, name, None, fact, sources_form(package_name), event=FindingEvent.FROM_INDEX))
        elif GIT_SOURCE in source:
            git_names.append(canonical)
            url = urlsplit(str(source[GIT_SOURCE]))
            query = parse_qs(url.query)
            if unpinned := _unpinned_finding(name, package_name, version, query):
                findings.append(unpinned)
            else:
                repository_name = _repository_key(PurePosixPath(url.path).name)
                pins.append(Pin(repository_name, package_name, query["tag"][0], name, "[tool.uv.sources] tag"))
        elif source.keys() & OWN_SOURCES:
            own.add(canonical)
    directory = str(PurePosixPath("/", PurePosixPath(name).parent))
    return JudgedLock(findings, pins, TagLock(directory, tuple(git_names), frozenset(own)) if pins else None)


def _judged_pnpm_lock(name: str, content: bytes) -> JudgedLock:
    """A pnpm-lock.yaml judged by the address of each of its fleet entries; one that names a fleet package in a form of
    another `lockfileVersion` cannot be judged."""
    text = content.decode("utf-8", "backslashreplace")
    if FLEET_PREFIX not in text:
        return JudgedLock([], [], None)
    if set(PNPM_LOCKFILE_VERSION.findall(text)) != {PNPM_VERSION}:
        raise CannotJudge(f"{name} names a fleet package under a lockfileVersion other than {PNPM_VERSION}, or under none")
    pins: list[Pin] = []
    unpinned: dict[str, list[str]] = {}
    for package_name, address in dict.fromkeys(PNPM_ENTRY.findall(text)):
        if tarball := RELEASE_TARBALL.fullmatch(address):
            pins.append(Pin(_repository_key(tarball[1]), package_name, tarball[2], name, "package.json tarball address"))
        else:
            unpinned.setdefault(package_name, []).append(address)
    findings = []
    for package_name, addresses in unpinned.items():
        fact = f"{package_name} is locked at {', '.join(addresses)}, not at a release tarball"
        findings.append(Finding(Rule.FLEET_SOURCE, name, None, fact, tarball_form(package_name), event=FindingEvent.UNPINNED))
    return JudgedLock(findings, pins, None)


def _release_findings(pins: Iterable[Pin]) -> list[Finding]:
    """One finding per fleet repository whose pins name several releases, at the first of their locks by path."""
    held: dict[str, list[Pin]] = {}
    for pin in sorted(set(pins), key=lambda pin: (pin.repository, pin.lock, pin.package, pin.tag)):
        held.setdefault(pin.repository, []).append(pin)
    return [_release_finding(of_one) for of_one in held.values() if len({pin.tag for pin in of_one}) > 1]


def _release_finding(pins: list[Pin]) -> Finding:
    """The finding for the pins of one repository at several releases, ordered by lock."""
    named = " · ".join(f"{pin.package} {pin.tag} in {pin.lock}" for pin in pins)
    fact = f"the pins of {pins[0].repository} name several releases: {named}"
    manifest_lines = ", ".join(f"the {pin.manifest_line} of {pin.package} for {pin.lock}" for pin in pins)
    fix = f"give all of them one tag in one pull request, as {STANDARD} says: {manifest_lines}"
    return Finding(Rule.FLEET_SOURCE, pins[0].lock, None, fact, fix, event=FindingEvent.DIVERGES)


def _entry_findings(root: Path, tracked: Sequence[str], tag_locks: list[TagLock]) -> list[Finding]:
    """What the `uv` entries of `.github/dependabot.yml` lack for the locks that hold a fleet package from a git tag."""
    text = dependabot_entries.tracked_text(root, tracked)
    if text is None:
        return [dependabot_entries.missing_file(Rule.FLEET_SOURCE, _entry_for(tag_locks), REFERENCE)]
    document = workflow_document.composed(DEPENDABOT_CONFIG, text)
    findings = []
    covered_directories: set[str] = set()
    for line, entry in dependabot_entries.entries(document, DEPENDABOT_CONFIG, ECOSYSTEM):
        covered = [lock for lock in tag_locks if _covers(document, entry, lock.directory)]
        covered_directories.update(lock.directory for lock in covered)
        gaps = _gaps(document, entry, covered) if covered else []
        if gaps:
            findings.append(dependabot_entries.gaps_finding(Rule.FLEET_SOURCE, ECOSYSTEM, line, gaps, REFERENCE))
    uncovered = [lock for lock in tag_locks if lock.directory not in covered_directories]
    if uncovered:
        directories = ", ".join(lock.directory for lock in uncovered)
        fact = f"no {ECOSYSTEM} entry covers the {LOCK_FILE} of {directories}"
        findings.append(dependabot_entries.missing_entry(Rule.FLEET_SOURCE, fact, _entry_for(uncovered), REFERENCE))
    return findings


def _entry_for(locks: list[TagLock]) -> tuple[str, ...]:
    """The entry that covers the directories of the locks and holds what the standard asks."""
    directories = [lock.directory for lock in locks]
    where = (f"directory: {directories[0]}",) if len(directories) == 1 else ("directories:", *(f'{INDENT}- "{path}"' for path in directories))
    return dependabot_entries.entry_lines(ECOSYSTEM, where, ENTRY_GAPS)


def _covers(document: workflow_document.Document, entry: dict[str, Node], directory: str) -> bool:
    """Whether the entry's `directory` or `directories` name the directory, `*` for one folder name and `**` for any."""
    single = workflow_document.scalar_or_none(entry.get("directory"))
    patterns = (*dependabot_entries.texts(document, DEPENDABOT_CONFIG, entry.get("directories")), *(() if single is None else (single,)))
    return any(_directory_pattern(pattern).fullmatch(directory) for pattern in patterns)


def _directory_pattern(pattern: str) -> re.Pattern[str]:
    if not pattern.startswith("/") or GLOB_UNSUPPORTED.search(pattern):
        raise CannotJudge(f"{DEPENDABOT_CONFIG}: the directory {pattern} is a form quality cannot read")
    parts = re.split(r"(\*\*|\*)", pattern.rstrip("/") or "/")
    return re.compile("".join({"**": ".*", "*": "[^/]*"}.get(part) or re.escape(part) for part in parts))


def _mappings(document: workflow_document.Document, node: Node | None) -> list[dict[str, Node]]:
    """The mappings of a sequence; any other node has none."""
    items = workflow_document.guarded(DEPENDABOT_CONFIG, document, node)
    nodes = items.value if isinstance(items, SequenceNode) else ()
    return [workflow_document.mapping_values(workflow_document.guarded(DEPENDABOT_CONFIG, document, item)) for item in nodes]


def _dependency_names(document: workflow_document.Document, node: Node | None) -> list[str]:
    names = (workflow_document.scalar_or_none(item.get("dependency-name")) for item in _mappings(document, node))
    return [name for name in names if name is not None]


def _is_fleet_group(names: tuple[str, ...]) -> Callable[[dependabot_entries.Group], bool]:
    """Whether a group holds every fleet name and no other, whatever bump."""

    def holds_the_fleet(group: dependabot_entries.Group) -> bool:
        return (
            FLEET_PATTERN in group.patterns
            and dependabot_entries.patterns_within(group, FLEET_PATTERN)
            and all(dependabot_entries.contains(group, name) for name in names)
            and not group.limits_bumps
            and not group.limits_dependencies
        )

    return holds_the_fleet


def _allow_leaves_out(document: workflow_document.Document, entry: dict[str, Node], names: tuple[str, ...]) -> bool:
    """Whether the entry has an `allow` list and a fleet name matches none of its dependency names."""
    allowed = _dependency_names(document, entry.get("allow"))
    return "allow" in entry and any(not any(dependabot_entries.matches(pattern, name) for pattern in allowed) for name in names)


def _gaps(document: workflow_document.Document, entry: dict[str, Node], covered: list[TagLock]) -> list[Gap]:
    names = tuple(dict.fromkeys(name for lock in covered for name in lock.fleet))
    own = frozenset().union(*(lock.own for lock in covered))
    ignored = _dependency_names(document, entry.get("ignore"))
    by_pattern = [name for name in ignored if "*" in name and any(dependabot_entries.matches(name, probe) for probe in (*names, FLEET_PATTERN))]
    by_name = [name for name in ignored if _is_foreign_fleet_name(name, own)]
    cooldown = dependabot_entries.cooldown_finding(document, DEPENDABOT_CONFIG, entry, names, FLEET_PATTERN)
    grouping = dependabot_entries.group_finding(dependabot_entries.groups(document, DEPENDABOT_CONFIG, entry), names, FLEET_GROUP, _is_fleet_group(names))
    return [
        gap
        for gap, lacking in (
            (dependabot_entries.NOT_EVERY_DAY, not dependabot_entries.runs_every_day(document, DEPENDABOT_CONFIG, entry)),
            (grouping, grouping is not None),
            (cooldown, cooldown is not None),
            (LOCKFILE_ONLY, workflow_document.scalar_or_none(entry.get("versioning-strategy")) == "lockfile-only"),
            (NO_PULL_REQUESTS, workflow_document.scalar_or_none(entry.get("open-pull-requests-limit")) == "0"),
            (ALLOW_LEAVES_OUT, _allow_leaves_out(document, entry, names)),
            (_ignores("by a pattern", by_pattern), bool(by_pattern)),
            (_ignores("by name, though it is neither a package of its own workspace nor a client package", by_name), bool(by_name)),
        )
        if lacking
    ]


def _is_foreign_fleet_name(name: str, own: frozenset[str]) -> bool:
    """Whether a dependency name that is no pattern is a fleet package of neither the workspace nor the two clients."""
    fleet = canonicalize_name(name)
    return "*" not in name and fleet.startswith(FLEET_PREFIX) and fleet not in own | CLIENT_PACKAGES


def _ignores(how: str, names: list[str]) -> Gap:
    return Gap(f"ignores fleet names {how} ({', '.join(names)})", f"delete those ignores: only a package of its own workspace or {', '.join(sorted(CLIENT_PACKAGES))} is ignored, by name", ())
