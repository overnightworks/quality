"""The `fleet-source` rule: a fleet package a tracked uv.lock resolves must come from where the fleet publishes it,
never from an index, where the bare name may belong to a stranger."""

from collections.abc import Sequence
from pathlib import Path, PurePosixPath

from packaging.utils import canonicalize_name

from quality import checkout, repository
from quality.report import CannotJudge, Finding, FindingEvent, RuleResult
from quality.rules import Rule

LOCK_FILE = "uv.lock"
FLEET_PREFIX = "overnightworks-"
INDEX_SOURCE = "registry"
PINNED_SOURCES = frozenset({"git", "url", "editable", "virtual", "directory", "path"})
PIN_FIX = (
    "pin it by git tag (name @ git+https://github.com/overnightworks/<repository>@vX.Y.Z), then uv lock"
)


def check_fleet_sources(root: Path, tracked: Sequence[str]) -> RuleResult:
    """The fleet packages each tracked uv.lock resolves from an index; the extent is the locks read. A lock tracked under
    several names is judged once, under the first."""
    locks = locks_by_file(root, tracked)
    findings = [finding for name in locks.values() for finding in _lock_findings(name, read_lock(root, name))]
    return RuleResult(findings, len(locks), False)


def locks_by_file(root: Path, tracked: Sequence[str]) -> dict[Path, str]:
    """Each tracked `uv.lock` the tree still holds, by the file it resolves to, under the first name that leads to it."""
    names = checkout.on_disk(root, [name for name in tracked if PurePosixPath(name).name == LOCK_FILE])
    locks: dict[Path, str] = {}
    for name in names:
        locks.setdefault(checkout.judged(repository.resolve_file, root, name), name)
    return locks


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


def _lock_findings(name: str, lock: dict) -> list[Finding]:
    findings = []
    for package in lock.get("package", []):
        package_name = str(package.get("name", ""))
        if not canonicalize_name(package_name).startswith(FLEET_PREFIX):
            continue
        source = package.get("source")
        kinds = set(source) if isinstance(source, dict) else set()
        if not kinds:
            raise CannotJudge(f"{name}: {package_name} has no source")
        if INDEX_SOURCE in kinds:
            fact = f"{package_name} {package.get('version', '')} resolves from {source[INDEX_SOURCE]}"
            findings.append(Finding(Rule.FLEET_SOURCE, name, None, fact, PIN_FIX, event=FindingEvent.FROM_INDEX))
        elif not kinds <= PINNED_SOURCES:
            raise CannotJudge(f"{name}: {package_name} has a source of a kind quality does not know")
    return findings
