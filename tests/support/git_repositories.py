import os
import subprocess
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from quality.baseline_file import BASELINE_PATH
from quality.checkout import DEFAULT_BRANCH, DEFAULT_BRANCH_REF

GIT_IDENTITY = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]

RepoBuilder = Callable[[dict[str, str]], Path]


def make_repo(directory: Path, files: dict[str, str]) -> Path:
    """A git repository at `directory` whose one commit tracks exactly `files`, ignored names included."""
    git = ["git", "-C", str(directory), *GIT_IDENTITY]
    subprocess.run([*git, "init", "-q"], check=True)
    for name, content in files.items():
        target = directory / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
    subprocess.run([*git, "add", "-A", "-f"], check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "fixture"], check=True)
    return directory


def build_repo_with_source(build_repo: RepoBuilder, files: dict[str, str], name: str, source: bytes) -> Path:
    """A repository tracking `name` with exactly these bytes, which a text fixture cannot carry."""
    repo = build_repo({**files, name: ""})
    (repo / name).write_bytes(source)
    return repo


def git(repo: Path, *arguments: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(repo), *GIT_IDENTITY, *arguments], check=check, capture_output=True, text=True, timeout=60)


def as_default_branch(repo: Path) -> Path:
    """Makes the commit HEAD names the default branch's tip: HEAD on `main`, `origin/main` at it."""
    git(repo, "branch", "-M", DEFAULT_BRANCH)
    git(repo, "update-ref", DEFAULT_BRANCH_REF, "HEAD")
    return repo


def commit(repo: Path, files: dict[str, str | bytes | None], message: str = "change") -> None:
    """Writes `files` into `repo` (None deletes one) and commits the whole tree."""
    for name, content in files.items():
        put(repo / name, content)
    git(repo, "add", "-A", "-f")
    git(repo, "commit", "-q", "--allow-empty", "-m", message)


def shallow_clone_short_of_merge_base(
    origin: Path, elsewhere: Path, on_feature: Callable[[Path], None], on_main: Callable[[Path], None]
) -> Path:
    """A depth-1 clone of a branch of `origin` with `origin/main` fetched at depth 1 too, both moved on from their
    common commit, so the clone holds no merge base."""
    git(origin, "branch", "-M", DEFAULT_BRANCH)
    git(origin, "checkout", "-q", "-b", "feature")
    on_feature(origin)
    git(origin, "checkout", "-q", DEFAULT_BRANCH)
    on_main(origin)
    git(origin, "checkout", "-q", "feature")
    clone = shallow_clone(origin, elsewhere)
    git(clone, "fetch", "-q", "--depth", "1", "origin", f"{DEFAULT_BRANCH}:{DEFAULT_BRANCH_REF}")
    return clone


def stage(repo: Path, files: dict[str, str]) -> None:
    """Writes `files` into the work tree of `repo` and stages them, ignored names included."""
    for name, content in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(content)
    git(repo, "add", "-f", *files)


def tag_release(repo: Path, tag: str, committed: datetime, annotated: bool = False) -> str:
    """Tags a new empty commit of `repo` that is committed at `committed`, annotated or not; returns the commit."""
    stamp = {"GIT_AUTHOR_DATE": committed.isoformat(), "GIT_COMMITTER_DATE": committed.isoformat()}
    subprocess.run(
        ["git", "-C", str(repo), *GIT_IDENTITY, "commit", "-q", "--allow-empty", "-m", tag],
        check=True, env={**os.environ, **stamp},
    )
    git(repo, "tag", *(["-a", tag, "-m", tag] if annotated else [tag]))
    return head_commit(repo)


def head_commit(repo: Path) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()


def merge_onto(repo: Path, base: str) -> str:
    """Makes HEAD the merge GitHub builds of the pull request's head, the commit HEAD names, onto `base`: parents
    `[base, head]`, never a fast-forward even where the head holds the base, the index and work tree as they were.
    A head that is the base itself gets an empty commit of its own, since a commit is no parent of itself. Returns
    the head's sha."""
    head = head_commit(repo)
    if head == base:
        head = git(repo, "commit-tree", f"{base}^{{tree}}", "-p", base, "-m", "head").stdout.strip()
    tree = git(repo, "merge-tree", "--write-tree", base, head).stdout.splitlines()[0]
    merge = git(repo, "commit-tree", tree, "-p", base, "-p", head, "-m", "merge").stdout.strip()
    git(repo, "reset", "-q", "--soft", merge)
    return head


def put(path: Path, content: str | bytes | None) -> None:
    """Writes `content` to `path`, or removes the file when `content` is None."""
    if content is None:
        path.unlink(missing_ok=True)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode())


def git_pull(directory, base_baseline, merge_baseline, moves=(), *, base_files=None, merge_files=None):
    """A bare repository holding a base commit and a merge commit that moves each (old, new) file and holds the
    given baselines; `base_files` and `merge_files` add (or, for None, delete) files in either commit, the merge
    commit's after the moves; returns its path and the two shas."""
    work = directory / "work"
    git = ["git", "-C", str(work), *GIT_IDENTITY]
    subprocess.run(["git", "init", "-q", str(work)], check=True)
    for old, _ in moves:
        name = old.encode("ascii", "backslashreplace").decode()
        put(work / old, "".join(f"{name} row {number} that no other file shares\n" for number in range(30)))
    for name, content in (base_files or {}).items():
        put(work / name, content)
    put(work / BASELINE_PATH, base_baseline)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "base"], check=True)
    base_sha = subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    for old, new in moves:
        (work / new).parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([*git, "mv", old, new], check=True)
    for name, content in (merge_files or {}).items():
        put(work / name, content)
    put(work / BASELINE_PATH, merge_baseline)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "merge"], check=True)
    merge_sha = subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    remote = directory / "remote.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(work), str(remote)], check=True)
    return str(remote), base_sha, merge_sha


def shallow_clone(origin: Path, elsewhere: Path, depth: int = 1) -> Path:
    clone = elsewhere / "shallow"
    subprocess.run(["git", "clone", "-q", "--depth", str(depth), f"file://{origin}", str(clone)], check=True, capture_output=True, timeout=60)
    return clone
