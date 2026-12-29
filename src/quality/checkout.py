"""The checkout as quality reads it: git's listing of the tracked files and their index modes, what the tree holds of
them, which of them are workflow files, whether the checkout is quality's own, and the
turning of a refused read into `cannot judge`."""

import os
import re
import subprocess
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum, auto
from pathlib import Path, PurePosixPath
from typing import NamedTuple

from quality import DISTRIBUTION, process, repository
from quality.report import CannotJudge, Command, Finding, RuleResult, Step, shell_word

UNSHALLOW_STEP = Command("git fetch --unshallow")
RENAME_LISTING = ("-M50%", "-l1000", "--no-color", "--name-status", "-z")
WORKFLOW_DIRECTORY = PurePosixPath(".github/workflows")
YAML_SUFFIXES = frozenset({".yml", ".yaml"})
ACTION_FILES = frozenset({"action.yml", "action.yaml"})
INDEX_MODE = re.compile(r"[0-7]{6}")
SYMLINK_MODE = "120000"
GITLINK_MODE = "160000"
GIT_FATAL = 128  # git's exit where it gives up on a command, as when a blobless clone cannot fetch a blob
BLOB_ANSWER = re.compile(rb"([0-9a-f]+) blob \d+")  # `cat-file --batch-check` of a name that resolves to a file
LINK_OUT_ANSWER = b"symlink "  # and of one a link leads out of the commit
BRANCH_PREFIX = "refs/heads/"
# git's sentence when the search up from the path finds no repository, read in the C locale; a git that words it
# differently leaves the refusal general, which stays true.
NO_REPOSITORY_SENTENCE = b"fatal: not a git repository (or any"
GITHUB = "https://github.com/"
GATE_REPOSITORY = "overnightworks/quality"
DEPENDABOT_CONFIG = ".github/dependabot.yml"
GATE_URL = f"{GITHUB}{GATE_REPOSITORY}"
WHEEL_SET_REQUIREMENTS = "requirements.txt"
RELEASE_TAGS_SECONDS = 60
# The commit's time of an annotated tag (the `*` fields name the object it points at) or of a lightweight one.
COMMITTED_TIME = "%(if)%(*committerdate:unix)%(then)%(*committerdate:unix)%(else)%(committerdate:unix)%(end)"
DEFAULT_BRANCH = "main"
RELEASE_TAG = re.compile(r"v(\d+)\.(\d+)\.(\d+)")
COMMIT_SHA = re.compile(r"[0-9a-f]{40}")
QUALITY_REMOTE = re.compile(
    r"(?:https://github\.com/|ssh://git@github\.com/|git@github\.com:)"
    r"(?P<name>[^/]+/[^/]+?)(?:\.git)?/?",
    re.IGNORECASE,
)
ORIGIN_REMOTE = "origin"
REMOTE_DEFAULT_BRANCH = f"{ORIGIN_REMOTE}/{DEFAULT_BRANCH}"
DEFAULT_BRANCH_REF = f"refs/remotes/{REMOTE_DEFAULT_BRANCH}"
# the refspec creates the ref in a single-branch clone too, where a bare branch name fetches without one
FETCH_DEFAULT_BRANCH_STEP = Command(f"git fetch {ORIGIN_REMOTE} +{DEFAULT_BRANCH}:{DEFAULT_BRANCH_REF}")


class OutsideWorkTree(CannotJudge):
    """The path lies in no work tree: git says so, or the path is a bare repository or the inside of `.git`."""

    def __init__(self, path: Path, fact: str, next_steps: tuple[Step, ...]) -> None:
        super().__init__(fact, next_steps)
        self.path = path


def _refusal_reason(path: Path, because: str) -> tuple[str, tuple[Step, ...]]:
    return f"{path} is not a readable git repository: {because}", (Command(f"git -C {shell_word(str(path))} status"),)


def _refusal(path: Path, because: str) -> CannotJudge:
    return CannotJudge(*_refusal_reason(path, because))


def _refusal_without_git(path: Path, what: str, reason: object) -> CannotJudge:
    return CannotJudge(f"{path} is not a readable git repository: {what} ({reason})")


def _git_listing(
    path: Path, command: list[str], answers: frozenset[int] = frozenset({0}), *, input_bytes: bytes | None = None
) -> subprocess.CompletedProcess:
    """git's answer for the repository at `path`, asked in the C locale so its words read the same everywhere, with
    `input_bytes` on its stdin; one that refuses with an exit outside `answers`, or does not run, is a repository git
    cannot read."""
    try:
        done = process.run(
            ["git", "-C", str(path.absolute()), *command], env={**os.environ, "LC_ALL": "C"}, encoding=None,
            input_text=input_bytes,
        )
    except OSError as error:
        raise _refusal_without_git(path, "the working directory cannot be read", repository.os_error_reason(error)) from error
    except process.ProcessError as error:
        reason = repository.os_error_reason(error.__cause__) if isinstance(error.__cause__, OSError) else error
        raise _refusal_without_git(path, "git did not run", reason) from error
    if done.returncode not in answers:
        # git's own words name the checkout it resolved, so only the exit code is printed and git is asked again.
        because = f"git {command[0]} exited {done.returncode}"
        if done.stderr.startswith(NO_REPOSITORY_SENTENCE):
            raise OutsideWorkTree(path, *_refusal_reason(path, because))
        raise _refusal(path, because)
    return done


def work_tree_top(path: Path) -> Path:
    """The top of the work tree `path` lies in, as `path` reaches it; `--show-cdup` never prints where the checkout lies."""
    answer = _git_listing(path, ["rev-parse", "--is-inside-work-tree", "--show-cdup"]).stdout
    inside, _, cdup = os.fsdecode(answer).strip().partition("\n")
    if inside != "true":
        raise OutsideWorkTree(path, *_refusal_reason(path, "it lies outside any work tree"))
    return path / cdup


def tracked_files(root: Path) -> list[str]:
    listing = _git_listing(root, ["ls-files", "-z", "--"])
    return [os.fsdecode(name) for name in listing.stdout.split(b"\0") if name]


def require_unchanged_tracked_files(root: Path, step: Step) -> None:
    """Refuses a work tree whose tracked files differ from `HEAD` in content or mode, deletions included; untracked and
    ignored files are not asked, and a file rewritten with its own bytes is unchanged."""
    changed = [difference.path for difference in differences_from(root, "HEAD")]
    if changed:
        more = f" and {len(changed) - 1} more differ" if len(changed) > 1 else " differs"
        raise CannotJudge(f"{changed[0]}{more} from the checked-out commit", (step,))


def index_modes(root: Path) -> dict[str, str]:
    """Each tracked path's index mode; the index is the only source of a mode, and a link is never followed."""
    listing = _git_listing(root, ["ls-files", "-z", "-s", "--"])
    try:
        return modes_of_listing(listing.stdout)
    except ValueError:
        raise CannotJudge(f"git ls-files -s printed an index record quality cannot read in {root}") from None


class ListingRecord(NamedTuple):
    mode: str
    third: str
    path: str


def listing_records(listing: bytes) -> list[ListingRecord]:
    """The records of a NUL-separated `ls-files -s` or `ls-tree` listing: the mode, the third field (the object id in
    `ls-tree`, the stage in `ls-files -s`) and the path; raises ValueError for a record that is no such line."""
    records: list[ListingRecord] = []
    for record in listing.split(b"\0"):
        if not record:
            continue
        fields, tab, name = os.fsdecode(record).partition("\t")
        parts = fields.split(" ")
        if not tab or len(parts) != 3 or not INDEX_MODE.fullmatch(parts[0]):
            raise ValueError("a listing record is not <mode> <field> <field> <tab> <path>")
        records.append(ListingRecord(parts[0], parts[2], name))
    return records


def modes_of_listing(listing: bytes) -> dict[str, str]:
    """Each path of such a listing with its mode."""
    return {record.path: record.mode for record in listing_records(listing)}


def blobs_of(root: Path, name: str) -> tuple[str, ...]:
    """Each version of `name` any commit HEAD reaches recorded, as blob ids; empty where none did or no commit exists."""
    command = ["log", "--format=", "--raw", "--root", "--no-abbrev", "--full-history", "--diff-merges=separate", "--ignore-missing", "HEAD", "--", name]
    lines = _git_listing(root, command).stdout.splitlines()
    blobs = dict.fromkeys(line.split(b" ")[3].decode() for line in lines if line.startswith(b":"))
    return tuple(blob for blob in blobs if blob.strip("0"))


def blob(root: Path, revision: str) -> bytes:
    return _git_listing(root, ["cat-file", "blob", revision]).stdout


def _content_answer(root: Path, command: list[str], unfetched: CannotJudge, input_bytes: bytes | None = None) -> bytes:
    """git's output for a question that reads the objects behind a file of a commit. git giving up on it raises
    `unfetched`; any other failure keeps its own reason."""
    done = _git_listing(root, command, frozenset({0, GIT_FATAL}), input_bytes=input_bytes)
    if done.returncode == GIT_FATAL:
        raise unfetched
    return done.stdout


def file_at(root: Path, commit: str, name: str, link_leaves: str, unfetched: str) -> bytes | None:
    """The bytes of the file `commit` tracks at `name`, a link there followed inside that commit; None where it tracks
    none, a submodule or a name it reaches only through a directory link included, or the link leads to nothing. A link
    that leads out of the commit cannot be judged: `CannotJudge` with `link_leaves`; nor can a file git does not hand
    over, as in a partial clone whose remote is gone: with `unfetched`."""
    asked = f"{commit}:{name}"
    git_here = f"git -C {shell_word(str(root))}"
    refusal = CannotJudge(unfetched, (Command(f"{git_here} cat-file blob {shell_word(asked)}"),))
    # `ls-tree` follows no link, unlike `cat-file`; `./` keeps a leading `:` from being read as pathspec magic
    listing = _content_answer(root, ["ls-tree", "--full-tree", "-z", commit, "--", f"./{name}"], refusal)
    tracked = listing_records(listing)
    if not tracked or tracked[0].mode == GITLINK_MODE:
        return None
    command = ["cat-file", "--batch-check", "--follow-symlinks"]
    # `cat-file blob` of a link prints its text and succeeds, so a link's step asks git what quality asked
    if tracked[0].mode == SYMLINK_MODE:
        shows_why = f"printf '%s\\n' {shell_word(asked)} | {git_here} {' '.join(command)}"
        refusal = CannotJudge(unfetched, (Command(shows_why),))
    answer = _content_answer(root, [*command, "-z"], refusal, os.fsencode(asked) + b"\0")
    # git holds no object for a tracked file and did not try to fetch one
    if answer == os.fsencode(asked) + b" missing\n":
        raise refusal
    header = answer.partition(b"\n")[0]
    if header.startswith(LINK_OUT_ANSWER):
        raise CannotJudge(link_leaves)
    resolved = BLOB_ANSWER.fullmatch(header)
    if not resolved:
        return None
    blob_id = resolved[1].decode()
    blob_refusal = CannotJudge(unfetched, (Command(f"{git_here} cat-file blob {blob_id}"),))
    return _content_answer(root, ["cat-file", "blob", blob_id], blob_refusal)


def checked_out_branch(root: Path) -> str | None:
    """The branch HEAD names, None where HEAD is detached."""
    # git's quiet answer for a detached HEAD is exit 1
    done = _git_listing(root, ["symbolic-ref", "--quiet", "HEAD"], frozenset({0, 1}))
    return os.fsdecode(done.stdout).strip().removeprefix(BRANCH_PREFIX) if done.returncode == 0 else None


@dataclass(frozen=True)
class Change:
    """A commit that changed a file; a root commit and the edge of a shallow clone have no parent git holds."""

    commit: str
    has_parent: bool


def last_change(root: Path, name: str) -> Change | None:
    """The newest commit HEAD reaches that changed `name`, None where none did or no commit exists; `rev-list` reads no
    `log.*` setting."""
    command = ["rev-list", "-1", "--no-commit-header", "--format=%H %P", "--ignore-missing", "HEAD", "--", name]
    fields = _git_listing(root, command).stdout.split()
    return Change(fields[0].decode(), len(fields) > 1) if fields else None


def commit_parents(root: Path, revision: str = "HEAD") -> tuple[str, ...]:
    """The parents of a commit in git's order: none for a root commit, two or more for a merge."""
    listing = _git_listing(root, ["rev-list", "--parents", "-n", "1", revision, "--"]).stdout.split()
    return tuple(field.decode() for field in listing[1:])


def renamed_since(root: Path, commit: str) -> bytes:
    """git's renames from `commit` to the index, what the next commit records."""
    return _git_listing(root, ["diff", "--cached", *RENAME_LISTING, commit, "--"]).stdout


def is_shallow(root: Path) -> bool:
    return _git_listing(root, ["rev-parse", "--is-shallow-repository"]).stdout.strip() == b"true"


def merge_base_with_default_branch(root: Path, refusal: str) -> str:
    """The newest commit `HEAD` and `origin/main` share. A clone that holds none, because it lacks the ref or its shallow
    history does not reach one, cannot judge: `CannotJudge` with `refusal` and the step that fetches it."""
    ref_here = _git_listing(root, ["rev-parse", "--verify", "--quiet", f"{DEFAULT_BRANCH_REF}^{{commit}}"], frozenset({0, 1})).returncode == 0
    base = _git_listing(root, ["merge-base", "HEAD", DEFAULT_BRANCH_REF], frozenset({0, 1})).stdout.strip() if ref_here else b""
    if not base:
        raise CannotJudge(refusal, (UNSHALLOW_STEP if ref_here and is_shallow(root) else FETCH_DEFAULT_BRANCH_STEP,))
    return os.fsdecode(base)


class Difference(NamedTuple):
    """A tracked path whose content or mode differs from a commit's, and whether the commit holds it."""

    path: str
    in_commit: bool


def differences_from(root: Path, commit: str) -> list[Difference]:
    """The tracked paths the work tree changes against `commit`, uncommitted edits and deletions included, a rename as the
    deletion of its old path and the addition of its new one."""
    fields = _git_listing(root, ["diff", "--name-status", "--no-renames", "-z", commit, "--"]).stdout.split(b"\0")[:-1]
    return [Difference(os.fsdecode(name), status != b"A") for status, name in zip(fields[0::2], fields[1::2], strict=True)]


def judged[T](ask: Callable[[Path, str], T], root: Path, name: str) -> T:
    """Asks the repository reader; a file it cannot use cannot be judged."""
    try:
        return ask(root, name)
    except repository.RepositoryFileError as error:
        raise CannotJudge(str(error)) from error


def on_disk(root: Path, names: Sequence[str]) -> list[str]:
    """The tracked names the tree holds: a file deleted, sparse or linked to nowhere is gone, one the filesystem refuses is not."""
    return [name for name in names if judged(repository.is_on_disk, root, name)]


def read_existing[T](read: Callable[[Path, str], T | None], root: Path, names: Sequence[str]) -> dict[str, T]:
    """The content of each name the tree holds; a name that vanished since it was listed is gone."""
    return {name: content for name in names if (content := judged(read, root, name)) is not None}


def read_bytes_on_disk(root: Path, names: Sequence[str]) -> dict[str, bytes]:
    """The bytes of each tracked name the tree holds."""
    return read_existing(repository.read_bytes, root, on_disk(root, names))


def judge_tracked[T](
    read: Callable[[Path, str], T | None],
    root: Path,
    tracked: Sequence[str],
    wanted: Callable[[str], bool],
    findings_of: Callable[[str, T], list[Finding]],
) -> RuleResult:
    """The findings of each tracked name `wanted` accepts that the tree holds, in tracked order; the extent is the names read."""
    contents = read_existing(read, root, on_disk(root, [name for name in tracked if wanted(name)]))
    return RuleResult([finding for name, content in contents.items() for finding in findings_of(name, content)], len(contents), False)


def is_workflow(path: PurePosixPath) -> bool:
    return path.parent == WORKFLOW_DIRECTORY and path.suffix in YAML_SUFFIXES


def is_action(path: PurePosixPath) -> bool:
    return path.name in ACTION_FILES


ReleaseTags = dict[str, str]


def release_tags_listed(listing: str) -> ReleaseTags:
    """A peeled line (`refs/tags/v1.0.0^{}`) names the commit and wins over the tag object's own line."""
    tags: ReleaseTags = {}
    peeled: ReleaseTags = {}
    for line in listing.splitlines():
        commit, _, reference = line.partition("\t")
        tag = reference.removeprefix("refs/tags/")
        target = peeled if tag.endswith("^{}") else tags
        target[tag.removesuffix("^{}")] = commit
    return {tag: commit for tag, commit in {**tags, **peeled}.items() if RELEASE_TAG.fullmatch(tag)}


def read_release_tags(access: process.GitAccess, every_second: Callable[[int], None] | None = None) -> ReleaseTags:
    """The release tags of the gate repository's remote, read by `git ls-remote` in `access`. A git that does not run, does
    not finish within `RELEASE_TAGS_SECONDS` or prints no text is a `ProcessError` in process's words, a git that
    exits non-zero one of `git exited N`; a remote without a release tag is `{}`."""
    with process.scratch_directory() as scratch:
        network = process.network_git(access, scratch)
        listed = process.run_bounded_in_own_group(
            network.command("ls-remote", "--tags", "--", GATE_URL), RELEASE_TAGS_SECONDS, network.environment, cwd=scratch,
            every_second=every_second,
        )
    if listed.returncode != 0:
        raise process.ProcessError(f"git exited {listed.returncode}")
    return release_tags_listed(listed.stdout)


def read_release_dates(access: process.GitAccess, tags: Iterable[str]) -> dict[str, datetime]:
    """The committer time of the commit each of `tags` points at, read by one depth-1, tree-less fetch of the tags from the
    gate repository's remote into a scratch repository, in `access`. A git that fails is a `ProcessError`, as in
    `read_release_tags`; no tag is none."""
    refs = [f"refs/tags/{tag}:refs/tags/{tag}" for tag in tags]
    if not refs:
        return {}
    with process.scratch_directory() as scratch:
        network = process.network_git(access, scratch)

        def git_in_scratch(*arguments: str) -> str:
            ran = process.run_bounded_in_own_group(
                network.command(*arguments), RELEASE_TAGS_SECONDS, network.environment, cwd=scratch
            )
            if ran.returncode != 0:
                raise process.ProcessError(f"git exited {ran.returncode}")
            return ran.stdout

        git_in_scratch("init", "--quiet")
        git_in_scratch("fetch", "--quiet", "--depth=1", "--filter=tree:0", "--no-tags", "--", GATE_URL, *refs)
        listed = git_in_scratch("for-each-ref", f"--format=%(refname:strip=2) {COMMITTED_TIME}", "refs/tags")
    times = (line.split(" ") for line in listed.splitlines())
    return {tag: datetime.fromtimestamp(int(seconds), UTC) for tag, seconds in times}


class DatedReleases(NamedTuple):
    """The release tags of the gate repository: the commit each points at and the time that commit was committed."""

    commits: ReleaseTags
    committed: dict[str, datetime]


def read_dated_release_tags(access: process.GitAccess) -> DatedReleases:
    """`read_release_tags` and `read_release_dates` of every release tag it lists, which fail as they do."""
    tags = read_release_tags(access)
    return DatedReleases(tags, read_release_dates(access, tags))


def release_download_address(tag: str, file_name: str) -> str:
    """Where GitHub serves `file_name` of the gate repository's release `tag`."""
    return f"{GATE_URL}/releases/download/{tag}/{file_name}"


def quality_wheel_name(version: str) -> str:
    """The file name of quality's wheel of `version`, which is pure Python for every platform."""
    return f"{DISTRIBUTION.replace('-', '_')}-{version}-py3-none-any.whl"


def release_order(tag: str) -> tuple[int, ...]:
    match = RELEASE_TAG.fullmatch(tag)
    return tuple(int(number) for number in match.groups()) if match else ()


def newest_release(tags: Iterable[str]) -> str:
    return max(tags, key=release_order)


def commit_of(ref: str) -> str | None:
    """The ref lowercased when it has the shape of a full commit, else None."""
    commit = ref.lower()
    return commit if COMMIT_SHA.fullmatch(commit) else None


class Unread(Enum):
    """Why a listed workflow has no text: gone from the tree since it was listed, or refused by the reader."""

    ABSENT = auto()
    REFUSED = auto()


def workflow_texts(clone: Path, tracked: list[str]) -> dict[str, str | Unread]:
    """Each tracked workflow file's text, in the listing's order."""
    texts: dict[str, str | Unread] = {}
    for name in tracked:
        if not is_workflow(PurePosixPath(name)):
            continue
        try:
            text = repository.read_text(clone, name)
        except repository.RepositoryFileError:
            texts[name] = Unread.REFUSED
            continue
        texts[name] = Unread.ABSENT if text is None else text
    return texts


def _github_repository(url: str) -> str | None:
    """The `owner/name` a remote URL, as configured, names on GitHub in one of git's three forms."""
    named = QUALITY_REMOTE.fullmatch(url)
    return named["name"] if named else None


def _github_remotes(root: Path) -> list[tuple[str, str]]:
    """The name and the `owner/name` of each configured remote that names a GitHub repository; the URLs read as
    configured, before any `insteadOf`."""
    # exit 1 is git's answer for no matching key: no remote is configured
    listing = _git_listing(root, ["config", "-z", "--get-regexp", r"^remote\..*\.url$"], frozenset({0, 1})).stdout
    remotes = []
    for record in listing.split(b"\0"):
        key, _, url = os.fsdecode(record).partition("\n")
        if record and (repository := _github_repository(url)):
            remotes.append((key.removeprefix("remote.").removesuffix(".url"), repository))
    return remotes


def github_repositories(root: Path) -> list[str]:
    """The `owner/name` of each configured remote that names a GitHub repository."""
    return [repository for _, repository in _github_remotes(root)]


def origin_repository(root: Path) -> str | None:
    """The `owner/name` the remote called `origin` names on GitHub, as configured; None where `origin` names none."""
    return next((repository for remote, repository in _github_remotes(root) if remote == ORIGIN_REMOTE), None)


def is_quality_checkout(root: Path) -> bool:
    """Whether a configured remote names quality's repository."""
    return any(repository.lower() == GATE_REPOSITORY for repository in github_repositories(root))


