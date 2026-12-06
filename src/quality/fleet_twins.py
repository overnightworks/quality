"""`quality twins`: sibling discovery, freshness checks, atomic blob-SHA cache and output for `find`, `diff` and `scan`."""

import io
import json
import os
import secrets
import tarfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from quality import (
    checkout,
    config_entries,
    fleet,
    fleet_sources,
    fleet_twins_index,
    gh,
    layout,
    naming,
    output,
    process,
    repository,
)
from quality.fleet_twins_index import (
    CodeUnit,
    ExtractedFile,
    ExtractedFunction,
    LanguageFamily,
    PairHit,
    Scope,
    UnitIdentity,
    WordHit,
)
from quality.output import SEPARATOR, Channels, counted
from quality.report import CannotJudge, Command, Instruction, Step, Unparsable, shell_word

EXIT_OK = 0
EXIT_REFUSED = 2
CACHE_SUBDIR = "twins"
APP_LABEL = "app"
ARCHIVE_CHUNK_SIZE = 500
FIND_COMMAND = "quality twins find"
DIFF_COMMAND = "quality twins diff"
SCAN_COMMAND = "quality twins scan"
CACHE_FINGERPRINT = fleet_twins_index.EXTRACTOR_FINGERPRINT


@dataclass(frozen=True)
class LocalClone:
    name: str
    path: Path
    is_main: bool


@dataclass(frozen=True)
class RemoteRepo:
    name: str
    default_branch: str
    oid: str


@dataclass(frozen=True)
class NotSearched:
    repo: str
    reason: str
    hint: str


@dataclass(frozen=True)
class BehindClone:
    repo: str
    hint: str


@dataclass(frozen=True)
class SearchTarget:
    name: str
    path: Path
    default_branch: str
    commit: str


@dataclass(frozen=True)
class FleetIndex:
    checked: str
    targets: tuple[SearchTarget, ...]
    units: tuple[CodeUnit, ...]
    not_searched: tuple[NotSearched, ...]
    behind: tuple[BehindClone, ...]
    unread_files: int


@dataclass(frozen=True)
class _RepoIndexResult:
    units: tuple[CodeUnit, ...]
    unread_files: int


@dataclass(frozen=True)
class _PackageMaps:
    python: Mapping[str, str]
    frontend: Mapping[str, str]

    def label_for(self, path: str, lang: LanguageFamily) -> str:
        order = (self.python, self.frontend) if lang is LanguageFamily.PYTHON else (self.frontend, self.python)
        for directory in PurePosixPath(path).parents:
            key = str(directory)
            for table in order:
                if key in table:
                    return table[key]
        return APP_LABEL


def _git_env() -> dict[str, str]:
    return {**os.environ, "LC_ALL": "C"}


def common_git_dir(folder: Path) -> Path:
    """Resolve `git rev-parse --git-common-dir` to an absolute path, working in both main checkouts and worktrees."""
    done = process.run(["git", "-C", str(folder.absolute()), "rev-parse", "--path-format=absolute", "--git-common-dir"], env=_git_env())
    if done.returncode != 0:
        raise CannotJudge(f"not inside a git work tree{SEPARATOR}{folder}", (Instruction("run quality twins inside a repository"),))
    return Path(done.stdout.strip())


def sibling_root(folder: Path) -> Path:
    """The directory holding sibling clones: `.parent.parent` of `--git-common-dir`."""
    return common_git_dir(folder).parent.parent


def local_default_branch(clone: Path) -> str:
    """The remote default branch of `clone` from `refs/remotes/origin/HEAD`, falling back to `checkout.DEFAULT_BRANCH`."""
    done = process.run(["git", "-C", str(clone.absolute()), "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD"], env=_git_env())
    prefix = f"{checkout.ORIGIN_REMOTE}/"
    text = done.stdout.strip()
    return text.removeprefix(prefix) if done.returncode == 0 and text.startswith(prefix) else checkout.DEFAULT_BRANCH


def resolve_commit(clone: Path, revision: str) -> str | None:
    """The full commit SHA `revision` points to in `clone`, or `None` when absent."""
    done = process.run(["git", "-C", str(clone.absolute()), "rev-parse", "--verify", "--quiet", f"{revision}^{{commit}}"], env=_git_env())
    return done.stdout.strip() if done.returncode == 0 else None


def ls_tree_blobs(clone: Path, commit: str) -> dict[str, str]:
    """Every regular tracked file's `(path -> blob_sha)` in `clone` at `commit`."""
    done = process.run(["git", "-C", str(clone.absolute()), "ls-tree", "-r", "-z", commit], env=_git_env(), encoding=None)
    if done.returncode != 0:
        raise CannotJudge(f"cannot list tracked files of {clone.name} at {commit[:7]}")
    blobs: dict[str, str] = {}
    for record in done.stdout.split(b"\0"):
        if not record:
            continue
        meta, _, name = os.fsdecode(record).partition("\t")
        parts = meta.split(" ")
        if parts[0] in process.REGULAR_FILE_MODES:
            blobs[name] = parts[2]
    return blobs


def read_archive_blobs(clone: Path, commit: str, paths: Sequence[str]) -> dict[str, bytes]:
    """Read raw bytes of `paths` from `clone` at `commit` via attribute-free `git archive --format=tar`."""
    result: dict[str, bytes] = {}
    for start in range(0, len(paths), ARCHIVE_CHUNK_SIZE):
        chunk = paths[start : start + ARCHIVE_CHUNK_SIZE]
        done = process.run(
            ["git", "-C", str(clone.absolute()), "-c", f"core.attributesFile={os.devnull}", "archive", "--format=tar", commit, "--", *chunk],
            env={**_git_env(), "GIT_ATTR_SOURCE": process.EMPTY_TREE, "GIT_ATTR_NOSYSTEM": "1"},
            encoding=None,
        )
        if done.returncode != 0:
            raise CannotJudge(f"cannot read files of {clone.name} at {commit[:7]}")
        with tarfile.open(fileobj=io.BytesIO(done.stdout), mode="r:") as archive:
            for member in archive:
                if (extracted := archive.extractfile(member)) is not None:
                    result[member.name] = extracted.read()
        for path in chunk:
            if path not in result:
                result[path] = checkout.blob(clone, f"{commit}:{path}")
    return result


def _safe_origin(clone: Path) -> str | None:
    try:
        return checkout.origin_repository(clone)
    except CannotJudge:
        return None


def discover_local_clones(root: Path, *, origin_of: Callable[[Path], str | None] = _safe_origin) -> dict[str, LocalClone]:
    """Scan direct children of `root` for git checkouts, deduplicated by `owner/repo` (preferring main checkouts)."""
    clones: dict[str, LocalClone] = {}
    for entry in sorted(root.iterdir(), key=lambda path: path.name):
        marker = entry / ".git"
        if not entry.is_dir() or not marker.exists():
            continue
        if (origin := origin_of(entry)) is None:
            continue
        key, is_main = origin.lower(), marker.is_dir()
        if key not in clones or (is_main and not clones[key].is_main):
            clones[key] = LocalClone(origin, entry, is_main)
    return clones


def resolve_fleet(work_root: Path) -> fleet.Fleet:
    """Read `quality/fleet.toml` when present, else infer a single-organization fleet from `origin`."""
    try:
        text = repository.read_text(work_root, fleet.FLEET_PATH)
    except repository.RepositoryFileError as error:
        raise CannotJudge(str(error)) from error
    if text is not None:
        return fleet.parse_fleet(text)
    origin = checkout.origin_repository(work_root)
    if origin is None:
        raise CannotJudge(
            f"no {fleet.FLEET_PATH} and no GitHub remote called origin",
            (Instruction("run quality twins inside a repository with a GitHub origin remote"),),
        )
    return fleet.Fleet((origin.partition("/")[0],), (), ())


def _build_graphql_query(fleet_spec: fleet.Fleet) -> tuple[str, list[str]]:
    fields = "nameWithOwner isArchived isFork isPrivate defaultBranchRef { name target { oid } }"
    declarations: list[str] = []
    selections: list[str] = []
    variables: list[str] = []
    for index, org in enumerate(fleet_spec.organizations):
        declarations.append(f"$org{index}: String!")
        selections.append(f"org{index}: organization(login: $org{index}) {{ repositories(first: 100, privacy: PUBLIC, isFork: false) {{ nodes {{ {fields} }} }} }}")
        variables.extend(["-f", f"org{index}={org}"])
    for index, repo in enumerate(fleet_spec.repositories):
        owner, _, name = repo.partition("/")
        declarations.extend([f"$ro{index}: String!", f"$rn{index}: String!"])
        selections.append(f"repo{index}: repository(owner: $ro{index}, name: $rn{index}) {{ {fields} }}")
        variables.extend(["-f", f"ro{index}={owner}", "-f", f"rn{index}={name}"])
    return f"query({', '.join(declarations)}) {{ {' '.join(selections)} }}", variables


def _parse_remote_node(node: object, *, allow_fork: bool) -> RemoteRepo | None:
    if not isinstance(node, dict):
        return None
    name = node.get("nameWithOwner")
    if not isinstance(name, str) or node.get("isPrivate") or node.get("isArchived") or (not allow_fork and node.get("isFork")):
        return None
    ref = node.get("defaultBranchRef")
    if not isinstance(ref, dict):
        return None
    branch, target = ref.get("name"), ref.get("target")
    oid = target.get("oid") if isinstance(target, dict) else None
    return RemoteRepo(name, branch, oid) if isinstance(branch, str) and isinstance(oid, str) else None


def _collect_remote_repos(data: Mapping[str, object], fleet_spec: fleet.Fleet) -> list[RemoteRepo]:
    excluded = {entry.lower() for entry in fleet_spec.exclude}
    found: dict[str, RemoteRepo] = {}
    for index in range(len(fleet_spec.organizations)):
        org_data = data.get(f"org{index}")
        nodes = org_data.get("repositories", {}).get("nodes", []) if isinstance(org_data, dict) else []
        for node in nodes:
            if (parsed := _parse_remote_node(node, allow_fork=False)) is not None and parsed.name.lower() not in excluded:
                found[parsed.name.lower()] = parsed
    for index in range(len(fleet_spec.repositories)):
        if (parsed := _parse_remote_node(data.get(f"repo{index}"), allow_fork=True)) is not None and parsed.name.lower() not in excluded:
            found[parsed.name.lower()] = parsed
    return [found[key] for key in sorted(found)]


def fetch_remote_fleet(fleet_spec: fleet.Fleet, gh_runner: gh.GhRunner, offline_step: Step) -> list[RemoteRepo]:
    """Fetch public, non-archived, non-fork fleet repositories and their default-branch tips in one GraphQL call."""
    query, variables = _build_graphql_query(fleet_spec)
    try:
        raw = gh_runner(["api", "graphql", "-f", f"query={query}", *variables], None)
    except gh.GhFailed as error:
        raise CannotJudge(f"GitHub query failed{SEPARATOR}{error}", (offline_step,)) from error
    try:
        payload = json.loads(raw)
    except ValueError as error:
        raise CannotJudge("GitHub GraphQL returned invalid JSON", (offline_step,)) from error
    if not isinstance(payload, dict) or payload.get("errors") or not isinstance(data := payload.get("data"), dict):
        raise CannotJudge("GitHub GraphQL query returned an error", (offline_step,))
    return _collect_remote_repos(data, fleet_spec)


def parse_generated_paths(content: bytes | None) -> tuple[frozenset[str], bool]:
    if content is None:
        return frozenset(), False
    try:
        document = repository.parse_toml(content.decode("utf-8"))
    except (UnicodeDecodeError, repository.TomlError):
        return frozenset(), True
    size = document.get("size")
    if not isinstance(size, dict):
        return frozenset(), size is not None
    entries = size.get("generated")
    if not isinstance(entries, list):
        return frozenset(), entries is not None
    paths = {path for entry in entries if isinstance(entry, dict) and isinstance(path := entry.get("path"), str)}
    unread = any(not isinstance(entry, dict) or not isinstance(entry.get("path"), str) for entry in entries)
    return frozenset(paths), unread


def _package_label_from_name(name: object) -> str:
    return name if isinstance(name, str) and name.startswith(fleet_sources.FLEET_PREFIX) else APP_LABEL


def _read_manifest_labels(
    directories: Sequence[str], filename: str, contents: Mapping[str, bytes], read_name: Callable[[str, bytes], object]
) -> tuple[dict[str, str], int]:
    labels: dict[str, str] = {}
    unread = 0
    for directory in directories:
        manifest = str(PurePosixPath(directory) / filename)
        if manifest not in contents:
            continue
        try:
            labels[directory] = _package_label_from_name(read_name(manifest, contents[manifest]))
        except Unparsable:
            unread += 1
    return labels, unread


def _python_project_name(manifest: str, raw: bytes) -> object:
    return proj.get("name") if isinstance(proj := naming.parsed_pyproject(manifest, raw).get("project"), dict) else None


def _build_package_maps(tracked: Sequence[str], contents: Mapping[str, bytes]) -> tuple[_PackageMaps, int]:
    py_labels, py_unread = _read_manifest_labels([p.directory for p in layout.python_projects(tracked)], layout.PROJECT_FILE, contents, _python_project_name)
    fe_labels, fe_unread = _read_manifest_labels(layout.frontend_projects(tracked), layout.PACKAGE_FILE, contents, lambda p, b: layout.package_document(p, b).get("name"))
    return _PackageMaps(py_labels, fe_labels), py_unread + fe_unread


def _cache_file_for(cache_dir: Path | None, repo_name: str) -> Path | None:
    if cache_dir is None:
        return None
    owner, _, name = repo_name.lower().partition("/")
    return cache_dir / CACHE_SUBDIR / f"{owner}__{name}.json"


def read_repo_cache(path: Path | None) -> dict[str, ExtractedFile]:
    """Read a per-repo blob-SHA cache; missing, stale-fingerprint or corrupt files return `{}`."""
    if path is None or not path.is_file():
        return {}
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(document, dict) or document.get("fingerprint") != CACHE_FINGERPRINT or not isinstance(blobs := document.get("blobs"), dict):
        return {}
    return {key: entry for key, raw in blobs.items() if isinstance(key, str) and (entry := fleet_twins_index.decode_extracted(raw)) is not None}


def write_repo_cache(path: Path | None, entries: Mapping[str, ExtractedFile]) -> None:
    """Atomically write a per-repo blob-SHA JSON cache via temp file + `os.replace`; no-op when `path` is `None`."""
    if path is None:
        return
    serialized = {"fingerprint": CACHE_FINGERPRINT, "blobs": {key: fleet_twins_index.encode_extracted(entry) for key, entry in sorted(entries.items())}}
    path.parent.mkdir(parents=True, exist_ok=True)
    scratch = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
    try:
        scratch.write_text(json.dumps(serialized, ensure_ascii=True), encoding="utf-8")
        os.replace(scratch, path)
    except BaseException:
        scratch.unlink(missing_ok=True)
        raise


def _manifest_paths(tracked: Sequence[str]) -> list[str]:
    paths = [config_entries.CONFIG_PATH] if config_entries.CONFIG_PATH in tracked else []
    paths.extend(str(PurePosixPath(p.directory) / layout.PROJECT_FILE) for p in layout.python_projects(tracked))
    paths.extend(str(PurePosixPath(d) / layout.PACKAGE_FILE) for d in layout.frontend_projects(tracked))
    return sorted(set(paths))


def _extract_candidates(
    target_name: str, candidates: Sequence[tuple[str, Scope, str]], cached: Mapping[str, ExtractedFile], fetched: Mapping[str, bytes], package_maps: _PackageMaps
) -> tuple[list[CodeUnit], dict[str, ExtractedFile], int]:
    active_cache: dict[str, ExtractedFile] = {}
    units: list[CodeUnit] = []
    unread = 0
    for path, scope, cache_key in candidates:
        if cache_key not in active_cache:
            active_cache[cache_key] = cached[cache_key] if cache_key in cached else fleet_twins_index.extract_file(path, fetched[path])
        extracted = active_cache[cache_key]
        if extracted.unread:
            unread += 1
        else:
            units.extend(fleet_twins_index.materialize(f, target_name, package_maps.label_for(path, f.lang), path, scope) for f in extracted.functions)
    return units, active_cache, unread


def index_repository(
    target: SearchTarget,
    cache_dir: Path | None,
    *,
    list_blobs: Callable[[Path, str], dict[str, str]] = ls_tree_blobs,
    read_blobs: Callable[[Path, str, Sequence[str]], dict[str, bytes]] = read_archive_blobs,
) -> _RepoIndexResult:
    """Index one repository at `target.commit`, reusing cached per-blob extractions and skipping generated files."""
    blobs = list_blobs(target.path, target.commit)
    tracked = sorted(blobs)
    manifests = _manifest_paths(tracked)
    manifest_bytes = read_blobs(target.path, target.commit, manifests) if manifests else {}
    generated, config_unread = parse_generated_paths(manifest_bytes.get(config_entries.CONFIG_PATH))
    package_maps, manifest_unread = _build_package_maps(tracked, manifest_bytes)
    cache_path = _cache_file_for(cache_dir, target.name)
    cached = read_repo_cache(cache_path)
    candidates = [
        (path, scope, f"{PurePosixPath(path).suffix}:{blobs[path]}")
        for path in tracked
        if path not in generated and (scope := fleet_twins_index.scope_of(path)) is not None
    ]
    misses = [path for path, _, key in candidates if key not in cached]
    fetched = read_blobs(target.path, target.commit, misses) if misses else {}
    units, active_cache, extracted_unread = _extract_candidates(target.name, candidates, cached, fetched, package_maps)
    if misses or set(active_cache) != set(cached):
        write_repo_cache(cache_path, active_cache)
    return _RepoIndexResult(tuple(units), int(config_unread) + manifest_unread + extracted_unread)


@dataclass(frozen=True)
class TwinsPorts:
    """Injectable boundaries for `quality twins`; defaults perform real git operations."""

    sibling_root: Callable[[Path], Path] = sibling_root
    discover_clones: Callable[[Path], dict[str, LocalClone]] = discover_local_clones
    resolve_fleet: Callable[[Path], fleet.Fleet] = resolve_fleet
    local_default_branch: Callable[[Path], str] = local_default_branch
    resolve_commit: Callable[[Path, str], str | None] = resolve_commit
    list_blobs: Callable[[Path, str], dict[str, str]] = ls_tree_blobs
    read_blobs: Callable[[Path, str, Sequence[str]], dict[str, bytes]] = read_archive_blobs
    differences_from: Callable[[Path, str], list[checkout.Difference]] = checkout.differences_from
    read_base_blob: Callable[[Path, str], bytes] = checkout.blob
    tracked_files: Callable[[Path], list[str]] = checkout.tracked_files
    origin_repository: Callable[[Path], str | None] = checkout.origin_repository
    work_tree_top: Callable[[Path], Path] = checkout.work_tree_top


@dataclass(frozen=True)
class _RunContext:
    work_root: Path
    as_json: bool
    offline: bool
    gh_runner: gh.GhRunner
    cache_dir: Path | None
    channels: Channels
    ports: TwinsPorts


def _fetch_hint(clone: Path, branch: str) -> str:
    return f"git -C {shell_word(str(clone))} fetch {checkout.ORIGIN_REMOTE} {branch}"


def _select_online_targets(
    remotes: Sequence[RemoteRepo], clones: Mapping[str, LocalClone], ports: TwinsPorts
) -> tuple[list[SearchTarget], list[NotSearched], list[BehindClone]]:
    targets: list[SearchTarget] = []
    not_searched: list[NotSearched] = []
    behind: list[BehindClone] = []
    for remote in remotes:
        clone = clones.get(remote.name.lower())
        if clone is None:
            not_searched.append(NotSearched(remote.name, "missing local clone", f"gh repo clone {remote.name}"))
            continue
        hint = _fetch_hint(clone.path, remote.default_branch)
        local_oid = ports.resolve_commit(clone.path, f"refs/remotes/{checkout.ORIGIN_REMOTE}/{remote.default_branch}")
        if local_oid is None:
            not_searched.append(NotSearched(remote.name, f"missing origin/{remote.default_branch}", hint))
            continue
        if local_oid != remote.oid:
            behind.append(BehindClone(remote.name, hint))
        targets.append(SearchTarget(remote.name, clone.path, remote.default_branch, local_oid))
    return targets, not_searched, behind


def _select_offline_targets(
    fleet_spec: fleet.Fleet, clones: Mapping[str, LocalClone], ports: TwinsPorts
) -> tuple[list[SearchTarget], list[NotSearched]]:
    orgs = {org.lower() for org in fleet_spec.organizations}
    explicit = {repo.lower() for repo in fleet_spec.repositories}
    excluded = {repo.lower() for repo in fleet_spec.exclude}
    targets: list[SearchTarget] = []
    not_searched: list[NotSearched] = []
    for key in sorted(clones):
        clone = clones[key]
        if key in excluded or (clone.name.partition("/")[0].lower() not in orgs and key not in explicit):
            continue
        branch = ports.local_default_branch(clone.path)
        local_oid = ports.resolve_commit(clone.path, f"refs/remotes/{checkout.ORIGIN_REMOTE}/{branch}")
        if local_oid is None:
            not_searched.append(NotSearched(clone.name, f"missing origin/{branch}", _fetch_hint(clone.path, branch)))
        else:
            targets.append(SearchTarget(clone.name, clone.path, branch, local_oid))
    return targets, not_searched


def build_fleet_index(ctx: _RunContext, *, strict_freshness: bool, offline_step: Step) -> FleetIndex:
    """Discover sibling clones, check freshness, and index all eligible repositories."""
    clones = ctx.ports.discover_clones(ctx.ports.sibling_root(ctx.work_root))
    fleet_spec = ctx.ports.resolve_fleet(ctx.work_root)
    if ctx.offline:
        targets, not_searched = _select_offline_targets(fleet_spec, clones, ctx.ports)
        behind: list[BehindClone] = []
        checked = "offline"
    else:
        remotes = fetch_remote_fleet(fleet_spec, ctx.gh_runner, offline_step)
        targets, not_searched, behind = _select_online_targets(remotes, clones, ctx.ports)
        checked = "online"
        if strict_freshness and (not_searched or behind):
            _refuse_stale_scan(not_searched, behind)
    units: list[CodeUnit] = []
    unread_files = 0
    for target in targets:
        indexed = index_repository(target, ctx.cache_dir, list_blobs=ctx.ports.list_blobs, read_blobs=ctx.ports.read_blobs)
        units.extend(indexed.units)
        unread_files += indexed.unread_files
    return FleetIndex(checked, tuple(targets), tuple(units), tuple(not_searched), tuple(behind), unread_files)


def _refuse_stale_scan(not_searched: Sequence[NotSearched], behind: Sequence[BehindClone]) -> None:
    parts = [
        *([] if not not_searched else [f"{counted(len(not_searched), 'repository', 'repositories')} missing"]),
        *([] if not behind else [f"{counted(len(behind), 'repository', 'repositories')} behind"]),
    ]
    steps = tuple(Command(item.hint) for item in (*not_searched, *behind))
    raise CannotJudge(f"local clones are not up to date for scan{SEPARATOR}{', '.join(parts)}", steps)


def _read_working_bytes(work_root: Path, relative: str) -> tuple[bytes | None, bool]:
    try:
        return repository.read_bytes(work_root, relative), False
    except repository.RepositoryFileError:
        return None, True


def _match_target(targets: Sequence[SearchTarget], repo_name: str) -> SearchTarget | None:
    return next((target for target in targets if target.name.lower() == repo_name.lower()), None)


def _current_package_maps(work_root: Path, ports: TwinsPorts) -> tuple[_PackageMaps, frozenset[str], int]:
    tracked = ports.tracked_files(work_root)
    manifest_bytes: dict[str, bytes] = {}
    unread = 0
    for manifest in _manifest_paths(tracked):
        content, failed = _read_working_bytes(work_root, manifest)
        if failed:
            unread += 1
        elif content is not None:
            manifest_bytes[manifest] = content
    generated, config_unread = parse_generated_paths(manifest_bytes.get(config_entries.CONFIG_PATH))
    package_maps, manifest_unread = _build_package_maps(tracked, manifest_bytes)
    return package_maps, generated, unread + int(config_unread) + manifest_unread


def _load_like_targets(spec: str, work_root: Path, targets: Sequence[SearchTarget], ports: TwinsPorts) -> list[CodeUnit]:
    file_part, has_symbol, symbol_part = spec.partition(":")
    target_path = Path(file_part)
    try:
        content = target_path.read_bytes()
    except OSError as error:
        raise CannotJudge(f"cannot read {file_part}{SEPARATOR}{repository.os_error_reason(error)}", (Command(f"{FIND_COMMAND} --help"),)) from error
    resolved, root_resolved = target_path.resolve(), work_root.resolve()
    if resolved.is_relative_to(root_resolved):
        rel_path = resolved.relative_to(root_resolved).as_posix()
        current_repo = ports.origin_repository(work_root) or ""
        matched = _match_target(targets, current_repo)
        repo_name = matched.name if matched is not None else current_repo
        package_maps, _, _ = _current_package_maps(work_root, ports)
    else:
        rel_path, repo_name, package_maps = target_path.name, "", _PackageMaps({}, {})
    extracted = fleet_twins_index.extract_file(rel_path, content)
    if extracted.unread or not extracted.functions:
        raise CannotJudge(f"no qualifying functions in {file_part}", (Command(f"{FIND_COMMAND} --help"),))
    selected = (
        [f for f in extracted.functions if f.symbol == symbol_part or f.symbol.split(".")[-1] == symbol_part]
        if has_symbol
        else list(extracted.functions)
    )
    if not selected:
        raise CannotJudge(f"no qualifying function {symbol_part} in {file_part}", (Command(f"{FIND_COMMAND} --help"),))
    scope = fleet_twins_index.scope_of(rel_path) or Scope.PROD
    return [fleet_twins_index.materialize(func, repo_name, package_maps.label_for(rel_path, func.lang), rel_path, scope) for func in selected]


def _diff_file_units(
    extracted: ExtractedFile, prior_by_symbol: Mapping[str, ExtractedFunction], repo_name: str, package_maps: _PackageMaps, path: str, scope: Scope
) -> tuple[list[CodeUnit], set[UnitIdentity]]:
    changed: list[CodeUnit] = []
    edited_ids: set[UnitIdentity] = set()
    for func in extracted.functions:
        prior = prior_by_symbol.get(func.symbol)
        if prior is not None and (prior.body_hash, prior.lex, prior.struct) == (func.body_hash, func.lex, func.struct):
            continue
        unit = fleet_twins_index.materialize(func, repo_name, package_maps.label_for(path, func.lang), path, scope)
        changed.append(unit)
        if prior is not None:
            edited_ids.add(unit.identity)
    return changed, edited_ids


def _changed_units(work_root: Path, base_commit: str, repo_name: str, ports: TwinsPorts) -> tuple[list[CodeUnit], set[UnitIdentity], int]:
    package_maps, generated, unread = _current_package_maps(work_root, ports)
    changed: list[CodeUnit] = []
    edited_ids: set[UnitIdentity] = set()
    for difference in ports.differences_from(work_root, base_commit):
        if difference.path in generated or (scope := fleet_twins_index.scope_of(difference.path)) is None:
            continue
        content, failed = _read_working_bytes(work_root, difference.path)
        if failed or content is None:
            unread += int(failed)
            continue
        extracted = fleet_twins_index.extract_file(difference.path, content)
        if extracted.unread:
            unread += 1
            continue
        base_fns = fleet_twins_index.extract_file(difference.path, ports.read_base_blob(work_root, f"{base_commit}:{difference.path}")).functions if difference.in_commit else ()
        file_changed, file_edited = _diff_file_units(extracted, {f.symbol: f for f in base_fns}, repo_name, package_maps, difference.path, scope)
        changed.extend(file_changed)
        edited_ids.update(file_edited)
    return changed, edited_ids, unread


def _header_lines(index: FleetIndex, unread_files: int) -> list[str]:
    not_searched = ", ".join(f"{item.repo} ({item.reason})" for item in index.not_searched) or "none"
    lines = [
        f"checked: {index.checked} ({counted(len(index.targets), 'repo')}, {counted(len(index.units), 'function')})",
        f"not searched: {not_searched}",
        f"unread: {unread_files}",
    ]
    if index.behind:
        lines.append(f"behind: {', '.join(f'{item.repo} ({item.hint})' for item in index.behind)}")
    return lines


def _format_hit(score: float, unit: CodeUnit, shared: Sequence[str], *, prefix: str = "") -> list[str]:
    return [
        f"{prefix}{score:.3f}  {unit.repo}  [{unit.package}]  {unit.path}:{unit.start_line}  {unit.symbol}  ({unit.scope})",
        f"{prefix}       shared: {', '.join(shared)}",
    ]


def _format_find_text(index: FleetIndex, hits: Sequence[tuple[str | None, WordHit | PairHit]]) -> list[str]:
    lines = _header_lines(index, index.unread_files)
    if not hits:
        return [*lines, "no matches"]
    for for_symbol, hit in hits:
        lines.extend(_format_hit(hit.score, hit.unit, hit.shared, prefix=f"[{for_symbol}] " if for_symbol is not None else ""))
    return lines


def _format_diff_text(index: FleetIndex, base: str, result: fleet_twins_index.DiffResult, unread_files: int) -> list[str]:
    lines = [*_header_lines(index, unread_files), f"base: {base}"]
    if not result.matches:
        return [*lines, "no matches"]
    lines.append("matches:")
    for match in result.matches:
        lines.append(f"  {match.changed.path}:{match.changed.start_line}  {match.changed.symbol}")
        for hit in match.hits:
            lines.extend(_format_hit(hit.score, hit.unit, hit.shared, prefix="    "))
    if result.edited_twins:
        lines.append("edited twins:")
        for notice in result.edited_twins:
            lines.append(f"  {notice.changed.path}:{notice.changed.start_line}  {notice.changed.symbol} has sibling twins in:")
            for sibling in notice.siblings:
                lines.extend(_format_hit(sibling.score, sibling.unit, sibling.shared, prefix="    "))
    return lines


def _format_scan_text(index: FleetIndex, clusters: Sequence[fleet_twins_index.TwinCluster]) -> list[str]:
    lines = _header_lines(index, index.unread_files)
    if not clusters:
        return [*lines, "no clusters"]
    for cluster in clusters:
        summary = SEPARATOR.join((counted(len(cluster.repos), "repo"), counted(len(cluster.files), "file"), counted(len(cluster.units), "function"), f"{cluster.loosest:.3f}..{cluster.closest:.3f}"))
        lines.extend((f"[{cluster.id}]  {cluster.scope}  {summary}", f"  shared: {', '.join(cluster.shared)}", "  files:"))
        lines.extend(f"    {f.repo}  [{f.package}]  {f.path}  ({counted(f.functions, 'function')})" for f in cluster.files)
        lines.append("  functions:")
        lines.extend(f"    {u.repo}  [{u.package}]  {u.path}:{u.start_line}  {u.symbol}" for u in cluster.units)
    return lines


def _json_envelope(command: str, index: FleetIndex, unread_files: int) -> dict[str, object]:
    return {
        "ok": True, "command": command, "checked": index.checked, "repos_searched": len(index.targets),
        "functions_indexed": len(index.units), "unread_files": unread_files,
        "not_searched": [{"repo": i.repo, "reason": i.reason, "hint": i.hint} for i in index.not_searched],
        "behind": [{"repo": i.repo, "hint": i.hint} for i in index.behind],
    }


def _write_json(payload: dict[str, object], channels: Channels) -> None:
    output.write_lines((json.dumps(payload, ensure_ascii=True),), channels.out)


def _write_refusal(error: CannotJudge, command: str, as_json: bool, channels: Channels) -> int:
    steps = error.reason.next_steps or (Instruction(f"fix what the error names, then run {command} again"),)
    if as_json:
        _write_json({"ok": False, "reason": error.reason.fact, "next": [text for step in steps for _, text in step.step_lines()]}, channels)
    else:
        output.write_pair(error.reason.fact, steps, channels.err)
    return EXIT_REFUSED


def _run_find(ctx: _RunContext, words: Sequence[str], like: str | None) -> int:
    index = build_fleet_index(ctx, strict_freshness=False, offline_step=Command(f"{FIND_COMMAND} --offline"))
    hits: list[tuple[str | None, WordHit | PairHit]] = []
    if like is not None:
        targets = _load_like_targets(like, ctx.work_root, index.targets, ctx.ports)
        multi = len(targets) > 1
        for target in targets:
            hits.extend((target.symbol if multi else None, h) for h in fleet_twins_index.find_like(index.units, target))
        hits.sort(key=lambda item: (-item[1].score, item[1].unit.repo, item[1].unit.path, item[1].unit.start_line))
        query_json: dict[str, object] = {"like": like}
    else:
        hits = [(None, h) for h in fleet_twins_index.find_words(index.units, words)]
        query_json = {"words": list(words)}
    if ctx.as_json:
        _write_json({**_json_envelope("find", index, index.unread_files), "query": query_json, "hits": [fleet_twins_index.hit_to_json(h, s) for s, h in hits]}, ctx.channels)
    else:
        output.write_lines(_format_find_text(index, hits), ctx.channels.out)
    return EXIT_OK


def _run_diff(ctx: _RunContext, base: str | None) -> int:
    index = build_fleet_index(ctx, strict_freshness=False, offline_step=Command(f"{DIFF_COMMAND} --offline"))
    current_repo = ctx.ports.origin_repository(ctx.work_root) or ""
    matched = _match_target(index.targets, current_repo)
    canonical_repo = matched.name if matched is not None else current_repo
    default_branch = matched.default_branch if matched is not None else ctx.ports.local_default_branch(ctx.work_root)
    base_ref = base or f"{checkout.ORIGIN_REMOTE}/{default_branch}"
    if (base_commit := ctx.ports.resolve_commit(ctx.work_root, base_ref)) is None:
        raise CannotJudge(f"unknown base revision{SEPARATOR}{base_ref}", (Command(f"git fetch {checkout.ORIGIN_REMOTE} {default_branch}"),))
    changed, edited_ids, diff_unread = _changed_units(ctx.work_root, base_commit, canonical_repo, ctx.ports)
    result = fleet_twins_index.diff_units(index.units, changed, edited_identities=edited_ids)
    total_unread = index.unread_files + diff_unread
    if ctx.as_json:
        _write_json(
            {
                **_json_envelope("diff", index, total_unread), "base": base_ref, "changed_functions": len(changed),
                "matches": [{"changed": fleet_twins_index.unit_ref_json(m.changed), "hits": [fleet_twins_index.hit_to_json(h) for h in m.hits]} for m in result.matches],
                "edited_twins": [{"changed": fleet_twins_index.unit_ref_json(n.changed), "siblings": [fleet_twins_index.hit_to_json(s) for s in n.siblings]} for n in result.edited_twins],
            },
            ctx.channels,
        )
    else:
        output.write_lines(_format_diff_text(index, base_ref, result, total_unread), ctx.channels.out)
    return EXIT_OK


def _run_scan(ctx: _RunContext) -> int:
    index = build_fleet_index(ctx, strict_freshness=True, offline_step=Command(f"{SCAN_COMMAND} --offline"))
    clusters = fleet_twins_index.scan_clusters(index.units)
    if ctx.as_json:
        _write_json({**_json_envelope("scan", index, index.unread_files), "clusters": [fleet_twins_index.cluster_to_json(c) for c in clusters]}, ctx.channels)
    else:
        output.write_lines(_format_scan_text(index, clusters), ctx.channels.out)
    return EXIT_OK


def run_twins(
    subcommand: str,
    *,
    words: Sequence[str] = (),
    like: str | None = None,
    base: str | None = None,
    as_json: bool = False,
    offline: bool = False,
    folder: Path = Path("."),
    gh_runner: gh.GhRunner = gh.run_gh,
    environment: Mapping[str, str] = os.environ,
    channels: Channels,
    ports: TwinsPorts | None = None,
) -> int:
    """Dispatch `quality twins find|diff|scan` with uniform text and `--json` operational refusals."""
    used_ports = ports or TwinsPorts()
    command = f"quality twins {subcommand}"
    try:
        if subcommand == "find" and bool(words) == (like is not None):
            fact = "use either WORDS or --like, not both" if words else f"no query{SEPARATOR}pass WORDS or --like FILE[:NAME]"
            raise CannotJudge(fact, (Command(f"{FIND_COMMAND} --help"),))
        ctx = _RunContext(used_ports.work_tree_top(folder), as_json, offline, gh_runner, process.user_cache_directory(environment), channels, used_ports)
        if subcommand == "find":
            return _run_find(ctx, words, like)
        if subcommand == "diff":
            return _run_diff(ctx, base)
        return _run_scan(ctx)
    except CannotJudge as error:
        return _write_refusal(error, command, as_json, channels)
