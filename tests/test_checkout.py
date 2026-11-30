import os
import shutil
import subprocess
from pathlib import Path

import pytest

from quality import checkout, cli, process
from tests.support.door import CHECK_WORD, FIX_WORDS, check_door, door_in
from tests.support.git_repositories import git, head_commit, make_repo
from tests.support.github_remote import with_github_remote


def bare_repository(build_repo, tmp_path):
    subprocess.run(["git", "init", "-q", "--bare", str(tmp_path / "bare.git")], check=True)
    return tmp_path / "bare.git"


def git_directory(build_repo, tmp_path):
    return build_repo({}) / ".git"


@pytest.mark.integration
@pytest.mark.parametrize(
    "arrange",
    [
        bare_repository,
        git_directory,
    ],
    ids=["bare repository", "inside .git"],
)
def test_a_folder_git_cannot_read_names_the_folder_and_never_a_traceback(build_repo, tmp_path, capsys, arrange):
    """CLOSING-26: a bare repository and the inside of `.git` end in exit 2 that names the folder, never a traceback."""
    path = arrange(build_repo, tmp_path)
    code = door_in(path, CHECK_WORD)
    err = capsys.readouterr().err
    assert (code, str(path) in err, "Traceback" in err) == (2, True, False), err


def test_a_working_directory_that_was_removed_is_cannot_judge_not_a_traceback(tmp_path, monkeypatch, capsys):
    """CLOSING-22, CLOSING-26: a working directory that was removed ends `check` and `check --fix` in exit 2 with the
    error, never a traceback."""
    gone = tmp_path / "gone"
    gone.mkdir()
    monkeypatch.chdir(gone)
    gone.rmdir()
    results = [(command, cli.main(command), capsys.readouterr().err) for command in ([CHECK_WORD], [CHECK_WORD, "debt", "--fix"])]
    assert [(code, ". is not a readable git repository: the working directory cannot be read ([Errno 2]" in err, "Traceback" in err) for _, code, err in results] == [(2, True, False)] * 2, results


@pytest.mark.integration
def test_a_machine_without_git_is_cannot_judge_not_a_traceback(tmp_path, monkeypatch, capsys):
    """CLOSING-22, CLOSING-26: git missing from the PATH ends in exit 2 that names that git did not run, never a
    traceback."""
    repo = make_repo(tmp_path, {"src/a.py": "x = 1\n"})
    nowhere = tmp_path / "empty-bin"
    nowhere.mkdir()
    monkeypatch.setenv("PATH", str(nowhere))
    code = check_door(repo)
    err = capsys.readouterr().err
    assert (code, ". is not a readable git repository: git did not run ([Errno 2]" in err, "Traceback" in err) == (2, True, False), err


@pytest.mark.integration
def test_a_git_that_refuses_the_index_listing_after_the_run_started_names_one_step_on_next(build_repo, tmp_path, monkeypatch, capsys):
    """The files and code rows carry the fact; the `git -C` command stands once, on `next:`."""
    repo = build_repo({"src/a.py": "x = 1\n"})
    real_git = shutil.which("git")
    wrapper = tmp_path / "bin" / "git"
    wrapper.parent.mkdir()
    wrapper.write_text(f'#!/bin/sh\ncase "$*" in *"ls-files -z -s"*) exit 3;; esac\nexec {real_git} "$@"\n')
    wrapper.chmod(0o755)
    monkeypatch.setenv("PATH", f"{wrapper.parent}{os.pathsep}{os.environ['PATH']}")
    code = check_door(repo)
    captured = capsys.readouterr()
    command = "git -C . status"
    rows = [line for line in captured.out.splitlines() if line.startswith("  ✗")]
    assert (code, len(rows) >= 2, captured.err.count(command), captured.out.count(command)) == (2, True, 1, 0), captured
    assert all("git ls-files exited 3" in row or "reasons" in row for row in rows), rows


def make_submodule_path(tmp_path: Path) -> tuple[Path, Path]:
    (tmp_path / "inner").mkdir()
    (tmp_path / "outer").mkdir()
    inner = make_repo(tmp_path / "inner", {"src/a.py": "x = 1\n"})
    outer = make_repo(tmp_path / "outer", {})
    subprocess.run(["git", "-C", str(outer), "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(inner), "sub"], check=True)
    return outer, outer / "sub"


def make_linked_worktree_path(tmp_path: Path) -> tuple[Path, Path]:
    (tmp_path / "main").mkdir()
    main = make_repo(tmp_path / "main", {"src/a.py": "x = 1\n"})
    linked = tmp_path / "linked"
    subprocess.run(["git", "-C", str(main), "worktree", "add", "-q", str(linked)], check=True)
    return main, linked


@pytest.mark.integration
@pytest.mark.parametrize("make", [make_submodule_path, make_linked_worktree_path], ids=["submodule", "linked worktree"])
def test_a_path_in_a_submodule_or_linked_worktree_means_its_own_top(tmp_path, capsys, make):
    """CHECK-1, CHECK-2: the write lands in the work tree the PATH lies in, not in the superproject or main checkout."""
    superproject, own_top = make(tmp_path)
    assert door_in(own_top / "src", *FIX_WORDS) == 0
    capsys.readouterr()
    assert ((own_top / "quality/baseline.toml").is_file(), (superproject / "quality").exists()) == (True, False)


def hash_of(repo: Path, content: str) -> str:
    done = subprocess.run(["git", "-C", str(repo), "hash-object", "--stdin"], input=content, capture_output=True, text=True, check=True, timeout=60)
    return done.stdout.strip()


def committed(repo: Path, name: str, content: str | None) -> None:
    """One commit that writes `content` to `name`, or removes the file where it is None."""
    if content is None:
        git(repo, "rm", "-q", name)
    else:
        (repo / name).write_text(content)
        git(repo, "add", name)
    git(repo, "commit", "-q", "--allow-empty", "-m", "step")


def started(repo: Path) -> Path:
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "log.showRoot", "false")
    return repo


def added_then_removed(repo: Path) -> None:
    committed(repo, "f.toml", "one\n")
    committed(repo, "f.toml", None)


def a_merge_alone_introduced_it(repo: Path) -> None:
    committed(repo, "other", "base\n")
    git(repo, "checkout", "-q", "-b", "side")
    committed(repo, "side", "side\n")
    git(repo, "checkout", "-q", "main")
    committed(repo, "main", "main\n")
    git(repo, "merge", "-q", "--no-commit", "--no-ff", "side")
    (repo / "f.toml").write_text("one\n")
    git(repo, "add", "f.toml")
    git(repo, "commit", "-q", "-m", "merge")


def a_side_branch_added_and_removed(repo: Path) -> None:
    committed(repo, "other", "base\n")
    git(repo, "checkout", "-q", "-b", "side")
    committed(repo, "f.toml", "one\n")
    committed(repo, "f.toml", None)
    git(repo, "checkout", "-q", "main")
    committed(repo, "main", "main\n")
    git(repo, "merge", "-q", "--no-ff", "-m", "merge", "side")


def a_branch_a_merge_dropped(repo: Path) -> None:
    committed(repo, "other", "base\n")
    git(repo, "checkout", "-q", "-b", "side")
    committed(repo, "f.toml", "one\n")
    git(repo, "checkout", "-q", "main")
    committed(repo, "main", "main\n")
    git(repo, "merge", "-q", "-s", "ours", "-m", "merge", "side")


def the_root_commit_then_removed(repo: Path) -> None:
    committed(repo, "f.toml", "one\n")
    committed(repo, "other", "base\n")
    committed(repo, "f.toml", None)


@pytest.mark.integration
@pytest.mark.parametrize(
    ("arrange", "held"),
    [
        (added_then_removed, True),
        (a_merge_alone_introduced_it, True),
        (a_side_branch_added_and_removed, True),
        (a_branch_a_merge_dropped, True),
        (the_root_commit_then_removed, True),
        (lambda repo: None, False),
    ],
    ids=["added then removed", "a merge alone introduced it", "a side branch added and removed", "a branch a merge dropped",
         "the root commit under log.showRoot=false", "no commit"],
)
def test_the_blobs_of_a_name_are_each_version_any_commit_head_reaches_recorded(tmp_path, arrange, held):
    repo = started(tmp_path)
    arrange(repo)
    expected = (hash_of(repo, "one\n"),) if held else ()
    assert checkout.blobs_of(repo, "f.toml") == expected


@pytest.mark.integration
def test_a_blob_is_the_bytes_of_a_revision(build_repo):
    repo = build_repo({"f.toml": "one\n"})
    assert checkout.blob(repo, ":f.toml") == b"one\n"


@pytest.mark.integration
def test_a_shallow_clone_is_shallow_and_a_whole_one_is_not(build_repo, tmp_path):
    repo = build_repo({"f.toml": "one\n"})
    committed(repo, "f.toml", "two\n")
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", "--depth", "1", f"file://{repo}", str(clone)], check=True, capture_output=True, timeout=60)
    assert (checkout.is_shallow(clone), checkout.is_shallow(repo)) == (True, False)


def a_root_commit(repo: Path) -> checkout.Change:
    committed(repo, "f.toml", "one\n")
    return checkout.Change(head_commit(repo), has_parent=False)


def a_later_commit(repo: Path) -> checkout.Change:
    committed(repo, "f.toml", "one\n")
    committed(repo, "f.toml", "two\n")
    change = checkout.Change(head_commit(repo), has_parent=True)
    committed(repo, "other", "base\n")
    return change


def a_merged_side_branch(repo: Path) -> checkout.Change:
    committed(repo, "other", "base\n")
    git(repo, "checkout", "-q", "-b", "side")
    committed(repo, "f.toml", "one\n")
    change = checkout.Change(head_commit(repo), has_parent=True)
    git(repo, "checkout", "-q", "main")
    committed(repo, "main", "main\n")
    git(repo, "merge", "-q", "--no-ff", "-m", "merge", "side")
    return change


def no_commit(repo: Path) -> None:
    return None


def never_changed(repo: Path) -> None:
    committed(repo, "other", "base\n")


def under_log_follow(repo: Path) -> checkout.Change:
    git(repo, "config", "log.follow", "true")
    return a_root_commit(repo)


@pytest.mark.integration
@pytest.mark.parametrize(
    "arrange",
    [a_root_commit, a_later_commit, a_merged_side_branch, no_commit, never_changed, under_log_follow],
    ids=["root commit", "a later commit", "a merged side branch", "no commit", "never changed", "under log.follow"],
)
def test_the_last_change_of_a_name_is_the_newest_commit_head_reaches_that_changed_it(tmp_path, arrange):
    repo = started(tmp_path)
    expected = arrange(repo)
    assert checkout.last_change(repo, "f.toml") == expected


@pytest.mark.integration
@pytest.mark.parametrize(
    ("move", "listed"),
    [
        (lambda repo: git(repo, "mv", "old.txt", "new.txt"), b"R100\0old.txt\0new.txt\0"),
        (lambda repo: (repo / "old.txt").rename(repo / "new.txt"), b""),
    ],
    ids=["git mv", "plain mv"],
)
def test_the_renames_since_a_commit_are_what_the_index_would_record(build_repo, move, listed):
    repo = build_repo({"old.txt": "".join(f"row {number} of a file git can match to its move\n" for number in range(30))})
    move(repo)
    assert checkout.renamed_since(repo, head_commit(repo)) == listed



@pytest.mark.integration
@pytest.mark.parametrize(
    ("url", "repositories"),
    [
        pytest.param("https://github.com/acme/tool", ["acme/tool"], id="https"),
        pytest.param("https://github.com/acme/tool.git", ["acme/tool"], id="https with .git"),
        pytest.param("https://github.com/acme/tool/", ["acme/tool"], id="https with a trailing slash"),
        pytest.param("ssh://git@github.com/acme/tool.git", ["acme/tool"], id="ssh"),
        pytest.param("git@github.com:acme/tool.git", ["acme/tool"], id="scp"),
        pytest.param("git@github.com:acme/tool", ["acme/tool"], id="scp without .git"),
        pytest.param("https://GitHub.com/ACME/Tool", ["ACME/Tool"], id="any case, kept as configured"),
        pytest.param("https://gitlab.com/acme/tool", [], id="another host"),
        pytest.param("https://github.com/acme/tool/tree/main", [], id="a path below the repository"),
        pytest.param("/srv/git/acme/tool.git", [], id="a local path"),
        pytest.param("https://user:dummy-token@github.com/acme/tool", [], id="a URL with credentials"),
    ],
)
def test_a_remote_names_a_github_repository_in_git_s_three_url_forms(tmp_path, url, repositories):
    """HELP-7, AGENTS-13: the three forms in any case, and no other host, path or URL with credentials."""
    repo = make_repo(tmp_path, {})
    git(repo, "remote", "add", "origin", url)
    assert checkout.github_repositories(repo) == repositories


@pytest.mark.integration
def test_every_configured_remote_names_its_repository_and_none_names_a_repository_without_remotes(tmp_path):
    """AGENTS-13: a fork beside its upstream, and a repository with no remote."""
    repo = make_repo(tmp_path, {})
    assert checkout.github_repositories(repo) == []
    with_github_remote(repo, "me/tool", remote="fork")
    with_github_remote(repo, "acme/tool", remote="upstream")
    assert sorted(checkout.github_repositories(repo)) == ["acme/tool", "me/tool"]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("remotes", "origin"),
    [
        pytest.param({"origin": "acme/tool"}, "acme/tool", id="origin alone"),
        pytest.param({"upstream": "acme/tool", "origin": "me/tool"}, "me/tool", id="origin beside an upstream"),
        pytest.param({"upstream": "acme/tool"}, None, id="no remote called origin"),
        pytest.param({}, None, id="no remote"),
    ],
)
def test_origin_repository_is_the_github_repository_of_the_remote_called_origin_and_no_other(tmp_path, remotes, origin):
    """The stem's owner keeps the remote's name that `github_repositories` drops."""
    repo = make_repo(tmp_path, {})
    for remote, repository in remotes.items():
        with_github_remote(repo, repository, remote=remote)
    assert checkout.origin_repository(repo) == origin


@pytest.mark.integration
def test_origin_repository_is_none_for_an_origin_that_is_no_github_url(tmp_path):
    repo = make_repo(tmp_path, {})
    git(repo, "remote", "add", "origin", "/srv/git/acme/tool.git")
    assert checkout.origin_repository(repo) is None



PULL_REQUEST, TARGET, REVIEW = checkout.PullRequestEvent


def pull_request_events(text: str) -> frozenset[checkout.PullRequestEvent]:
    return checkout.pull_request_events(checkout.composed_document(text))



@pytest.mark.parametrize(
    ("on", "events"),
    [
        ("on: pull_request\n", {PULL_REQUEST}),
        ("on: pull_request_target\n", {TARGET}),
        ("on: pull_request_review\n", {REVIEW}),
        ("on: [push, pull_request]\n", {PULL_REQUEST}),
        ("on:\n  - push\n  - pull_request_review\n", {REVIEW}),
        ("on:\n  pull_request:\n    branches: ['releases/**', '!old']\n", {PULL_REQUEST}),
        ("on:\n  pull_request_target:\n    types: [opened]\n", {TARGET}),
        ("on:\n  push:\n  pull_request:\n  pull_request_review:\n", {PULL_REQUEST, REVIEW}),
        ("on:\n  pull_request:\n  pull_request_target:\n  pull_request_review:\n", {PULL_REQUEST, TARGET, REVIEW}),
    ],
    ids=[
        "string", "string target", "string review", "list", "list review", "mapping with branch globs",
        "mapping with types", "mapping of two", "mapping of three",
    ],
)
def test_a_workflow_is_a_pull_request_root_for_each_of_the_three_events_in_any_shape_of_on(on, events):
    """CONCURRENCY-1: the event as the string, in a list or as a key of the mapping; the mapping's values are not read."""
    assert pull_request_events(f"name: w\n{on}jobs: {{}}\n") == events


@pytest.mark.parametrize(
    "on",
    [
        "",
        "on: push\n",
        "on:\n  push:\n    branches: [main]\n",
        "on:\n  push:\n    branches-ignore: [main]\n",
        "on:\n  push:\n    tags: ['v*']\n",
        "on:\n  schedule:\n    - cron: '1 1 * * *'\n",
        "on: workflow_dispatch\n",
        "on: merge_group\n",
        "on: workflow_call\n",
        "on:\n  workflow_call:\n    inputs: {}\n",
        "on:\n  push:\n    branches: [pull_request]\n",
        "on: pull_requests\n",
    ],
    ids=[
        "no on", "push", "push to main", "push ignoring main", "tags only", "schedule", "dispatch", "merge group",
        "call", "call with inputs", "event name only as a value", "another word",
    ],
)
def test_a_workflow_without_one_of_the_three_events_is_no_pull_request_root(on):
    """CONCURRENCY-1."""
    assert pull_request_events(f"name: w\n{on}jobs: {{}}\n") == frozenset()


def pushes_to_main(on: str) -> bool:
    return checkout.pushes_to_main(checkout.composed_document(f"name: w\n{on}jobs: {{}}\n"))


@pytest.mark.parametrize(
    "on",
    [
        "on: push\n",
        "on: [workflow_dispatch, push]\n",
        "on:\n  - push\n",
        "on:\n  push:\n",
        "on:\n  push: ~\n",
        "on:\n  push: null\n",
        "on:\n  push: Null\n",
        "on:\n  push: NULL\n",
        "on:\n  push: {}\n",
        "on:\n  push:\n    paths: ['src/**']\n",
        "on:\n  push:\n    branches: [main]\n",
        "on:\n  push:\n    branches: main\n",
        "on:\n  push:\n    branches: ['**']\n",
        "on:\n  push:\n    branches: ['ma*']\n",
        "on:\n  push:\n    branches: ['**', '!main']\n",
        "on:\n  push:\n    branches: [develop, main]\n",
        "on:\n  push:\n    branches-ignore: [develop]\n",
        "on:\n  push:\n    tags-ignore: ['v*']\n",
    ],
    ids=[
        "string", "list", "list item", "empty", "tilde", "null", "capital null", "upper null", "empty mapping", "paths only",
        "branch main", "branch string", "branch globstar", "branch glob", "negation is not read", "branch among others",
        "ignoring another branch", "tags ignored",
    ],
)
def test_a_workflow_that_runs_on_a_push_to_main_is_a_root(on):
    """TIMEOUT-2."""
    assert pushes_to_main(on) is True


@pytest.mark.parametrize(
    "on",
    [
        "",
        "on: pull_request\n",
        "on: [schedule, workflow_dispatch]\n",
        "on:\n  workflow_call:\n  merge_group:\n  workflow_run:\n    workflows: [a]\n",
        "on:\n  push:\n    branches: [develop]\n",
        "on:\n  push:\n    branches: ['release/**']\n",
        "on:\n  push:\n    branches-ignore: [main]\n",
        "on:\n  push:\n    branches-ignore: ['ma*']\n",
        "on:\n  push:\n    tags: ['v*']\n",
        "on:\n  push:\n    tags: ['v*']\n    paths: ['src/**']\n",
    ],
    ids=[
        "no on", "pull request only", "other events", "three more events", "another branch", "a branch glob that misses main",
        "ignoring main", "ignoring main by glob", "tags only", "tags with paths",
    ],
)
def test_a_workflow_that_does_not_run_on_a_push_to_main_is_no_push_root(on):
    """TIMEOUT-2."""
    assert pushes_to_main(on) is False


@pytest.mark.parametrize(
    "on",
    [
        "on:\n  push: main\n",
        "on:\n  push: 5\n",
        "on:\n  push: [main]\n",
        "on:\n  push:\n    branches: {a: b}\n",
        "on:\n  push:\n    branches: [[a]]\n",
        "on:\n  push:\n    branches-ignore: [{a: b}]\n",
        "on:\n  push:\n    tags: {a: b}\n",
        "on:\n  push:\n    tags: [[v1]]\n",
    ],
    ids=[
        "a word", "a number", "a sequence", "branches as mapping", "branches with a sequence item",
        "ignored branches with a mapping item", "tags as mapping", "tags with a sequence item",
    ],
)
def test_a_push_the_reader_cannot_take_to_its_end_is_refused(on):
    """TIMEOUT-2, TIMEOUT-7."""
    with pytest.raises(checkout.UnreadableTrigger):
        pushes_to_main(on)


def reached(files: dict[str, str | None], roots: list[str]) -> list[str]:
    """The workflows the roots reach, `files` mapping each tracked workflow to its text or None for one gone from the tree."""
    documents = {name: None if text is None else checkout.composed_document(text) for name, text in files.items()}

    def calls(name: str) -> list[str]:
        return [uses.value for uses in checkout.job_calls(documents[name].root)]

    return checkout.reached_workflows(documents, roots, calls)


def calling(*uses: str) -> str:
    return "jobs:\n" + "".join(f"  j{number}:\n    uses: {value}\n" for number, value in enumerate(uses))


A, B, C = ".github/workflows/a.yml", ".github/workflows/b.yml", ".github/workflows/c.yaml"


@pytest.mark.parametrize(
    ("files", "roots", "expected"),
    [
        ({A: "jobs: {}\n"}, [A], [A]),
        ({A: calling(f"./{B}"), B: "jobs: {}\n"}, [A], [A, B]),
        ({A: calling(f"$/{B}"), B: "jobs: {}\n"}, [A], [A, B]),
        ({A: calling(f"./{B}"), B: calling(f"./{C}"), C: "jobs: {}\n"}, [A], [A, B, C]),
        ({C: "jobs: {}\n", B: "jobs: {}\n", A: calling(f"./{B}", f"./{C}")}, [A], [C, B, A]),
        ({A: calling(f"./{A}", f"$/{A}")}, [A], [A]),
        ({A: calling(f"./{B}"), B: calling(f"./{A}")}, [A], [A, B]),
        ({A: calling(f"./{B}"), B: calling(f"./{A}")}, [A, B], [A, B]),
        ({A: calling("owner/repository/.github/workflows/x.yml@v1")}, [A], [A]),
        ({A: "jobs: {}\n", B: "jobs: {}\n"}, [A], [A]),
        ({A: "jobs: {}\n", B: calling("./gone.yml")}, [A], [A]),
        ({A: calling(f"./{B}", f"./{B}"), B: "jobs: {}\n"}, [A], [A, B]),
    ],
    ids=[
        "a root alone", "a local call", "a call by dollar", "two levels", "the listing's order", "a file calling itself",
        "two files calling each other", "two roots calling each other", "a remote call", "a file no root calls",
        "a call in a file that is not judged", "a file called twice",
    ],
)
def test_a_root_reaches_the_workflows_it_calls_through_a_local_uses_each_once(files, roots, expected):
    """TIMEOUT-3: every file judged once, in the order of the listing, a cycle stopping where it closes."""
    assert reached(files, roots) == expected


@pytest.mark.parametrize(
    "uses",
    [
        "./.github/workflows/gone.yml",
        "./actions/x",
        "./.github/workflows/sub/x.yml",
        "./.github/workflows/b.yml@v1",
        "./.github/workflows/../workflows/b.yml",
        "./",
        "$/.github/workflows/b.txt",
    ],
    ids=["not tracked", "an action", "a subfolder", "with a ref", "with a parent step", "the root", "not a workflow suffix"],
)
def test_a_local_call_the_reach_cannot_follow_is_refused_naming_the_caller_and_the_value(uses):
    """TIMEOUT-3, TIMEOUT-7."""
    files = {A: calling(uses), B: "jobs: {}\n"}
    with pytest.raises(checkout.UnfollowableCall) as refusal:
        reached(files, [A])
    assert (refusal.value.caller, refusal.value.uses) == (A, uses)


def test_a_called_workflow_gone_from_the_tree_is_refused():
    """TIMEOUT-3, TIMEOUT-7."""
    files = {A: calling(f"./{B}"), B: None}
    with pytest.raises(checkout.UnfollowableCall) as refusal:
        reached(files, [A])
    assert (refusal.value.caller, refusal.value.uses) == (A, f"./{B}")


@pytest.mark.integration
def test_release_tags_are_the_peeled_commits_of_annotated_and_lightweight_tags(gate_clone, remotes):
    """FLEET-1: `ls-remote` lists an annotated tag twice; the commit is the peeled line. A remote with no release tag
    has none."""
    directory = remotes / gate_clone({"a": "1\n"})
    assert checkout.read_release_tags(process.Anonymous()) == {}
    for tag in (["v0.1.0"], ["-a", "v0.2.0", "-m", "release"], ["not-a-release"]):
        git(directory, "tag", *tag)
    tip = head_commit(directory)
    assert checkout.read_release_tags(process.Anonymous()) == {"v0.1.0": tip, "v0.2.0": tip}
