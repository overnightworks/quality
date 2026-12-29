"""Which unallowed advisories a run holds against a change: those the default branch's side does not hold already."""

import datetime
import json
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path

import pytest

from quality import checkout
from quality.report import FindingEvent, NoteEvent
from quality.rules import Area
from tests.support.advisories import (
    ADVISORY_ID,
    OSV,
    UV_LOCK_ALLOWANCE,
    advisory,
    allowance_config,
    reporting_by_content,
    uv_lock,
)
from tests.support.check import FindingLine, NoteLine, area_block, area_row, refused
from tests.support.door import CHECK_WORD, door_in
from tests.support.git_repositories import (
    as_default_branch,
    commit,
    git,
    head_commit,
    merge_onto,
    put,
    shallow_clone_short_of_merge_base,
)
from tests.support.scanners import fake_scanner

pytestmark = pytest.mark.integration

FURTHER_ID = "GHSA-bbbb-bbbb-bbbb"
MALICIOUS_ID = "MAL-2024-1"
MALICIOUS_ALIASED_ID = "GHSA-mmmm-mmmm-mmmm"
EMBEDDED_CODE_ID = "GHSA-cccc-cccc-cccc"
WEAKNESS_ID = "GHSA-dddd-dddd-dddd"
NPM_ID = "GHSA-eeee-eeee-eeee"

ORDINARY = advisory(
    also_affected=[{"package": {"name": "other", "ecosystem": "PyPI"}, "ranges": []}]
)
TABLE = {
    "PyPI pyyaml 5.3.1": [ORDINARY],
    "PyPI pyyaml 5.3": [ORDINARY],
    "PyPI pyyaml 5.2": [ORDINARY, advisory(FURTHER_ID, aliases=())],
    "PyPI pyyaml 5.1": [advisory("CVE-2020-1", aliases=())],
    "PyPI other 1.0": [ORDINARY],
    "PyPI evil 1.0": [advisory(MALICIOUS_ID, aliases=(), fixed=(), package="evil")],
    "PyPI aliased 1.0": [advisory(MALICIOUS_ALIASED_ID, aliases=("MAL-2024-2",), package="aliased")],
    "PyPI embedded 1.0": [advisory(EMBEDDED_CODE_ID, aliases=(), package="embedded", cwes=("CWE-506",))],
    "PyPI weak 1.0": [advisory(WEAKNESS_ID, aliases=(), package="weak", cwes=("CWE-79",))],
    "npm foo.bar 1.0.0": [advisory(NPM_ID, aliases=(), package="foo.bar", ecosystem="npm")],
    "npm foo-bar 1.0.0": [advisory(NPM_ID, aliases=(), package="foo-bar", ecosystem="npm")],
}

ROOT_LOCK = "uv.lock"
OTHER_LOCK = "speech/uv.lock"
REQUIREMENTS = "tests/requirements.txt"
CONFIG = "quality/config.toml"

HELD = uv_lock()
SAFE = uv_lock((("pyyaml", "6.0.2"),))
UNRELATED = {"notes.txt": "unrelated\n"}
WHEEL = "pyyaml @ https://h/pyyaml-5.3.1-py3-none-any.whl --hash=sha256:" + "ab" * 32 + "\n"
PINNED = "safe==1.0\n"
REFUSAL_PREFIX = "advisories cannot be judged, "
RAN_OUT = datetime.date(2000, 1, 1)
IN_FORCE = datetime.date(2999, 12, 31)
RAN_OUT_WORDS = f"allowance ran out on {RAN_OUT} ({UV_LOCK_ALLOWANCE['item']})"
ON_MAIN = "already on main"


def pnpm_lock(name: str) -> str:
    return f"lockfileVersion: '9.0'\n\npackages:\n\n  {name}@1.0.0:\n    resolution: {{integrity: sha512-abc}}\n"


def ran_out(identifier: str = ADVISORY_ID) -> str:
    return allowance_config(identifier, ROOT_LOCK, RAN_OUT, item=UV_LOCK_ALLOWANCE["item"])


def in_force(identifier: str = ADVISORY_ID) -> str:
    return allowance_config(identifier, ROOT_LOCK, IN_FORCE, item=UV_LOCK_ALLOWANCE["item"])


@pytest.fixture
def scanner(tmp_path_factory, served_scanners) -> Path:
    """Replaces the served osv-scanner by one that answers each lock by what it lists, after `TABLE`; returns the file
    that holds the table."""
    table = tmp_path_factory.mktemp("advisory-table") / "table.json"
    table.write_text(json.dumps(TABLE))
    fake_scanner(served_scanners, OSV, reporting_by_content(table))
    return table


@pytest.fixture
def on_main(build_repo) -> Callable[[dict[str, str]], Path]:
    """`on_main(files)`: a repository on its default branch, whose tip tracks `files`."""
    return lambda files: as_default_branch(build_repo(files))


def branch_off(repo: Path, changes: dict[str, str | None]) -> Path:
    git(repo, "checkout", "-q", "-b", "lane")
    commit(repo, changes)
    return repo


@dataclass(frozen=True)
class Judged:
    """What one run of the dependencies area said: its exit, each finding and note as (location, event, advisory or
    fact), and the printed text."""

    code: int
    findings: list[tuple[str, FindingEvent, str]]
    notes: list[tuple[str, NoteEvent, str]]
    facts: list[str]
    output: str


def judged_dependencies(capsys, repo: Path, *words: str) -> Judged:
    code = door_in(repo, CHECK_WORD, Area.DEPENDENCIES.value, *words)
    captured = capsys.readouterr()
    lines = area_block(captured.out, Area.DEPENDENCIES)
    findings = [line for line in lines if isinstance(line, FindingLine)]
    notes = [line for line in lines if isinstance(line, NoteLine) and line.row.event is not NoteEvent.EXITED]
    return Judged(
        code,
        [(line.location, line.row.event, named(line.row.event, line.row.fact)) for line in findings],
        [(line.location, line.row.event, named(line.row.event, line.row.fact)) for line in notes],
        [line.row.fact for line in (*findings, *notes)],
        captured.out + captured.err,
    )


@pytest.fixture
def judge(scanner, capsys) -> Callable[..., Judged]:
    """`judge(repo, *words)`: the dependencies area of `repo`, scanned by the fake that answers after `TABLE`."""
    return partial(judged_dependencies, capsys)


def named(event: FindingEvent | NoteEvent, fact: str) -> str:
    """The advisory an `affected` or `allowed` row names, else the whole fact."""
    return fact.split(" · ")[1] if event in (FindingEvent.AFFECTED, NoteEvent.AFFECTED, NoteEvent.ALLOWED) else fact


def held(lock: str = ROOT_LOCK, identifier: str = ADVISORY_ID) -> tuple[str, NoteEvent, str]:
    return lock, NoteEvent.AFFECTED, identifier


def added(lock: str = ROOT_LOCK, identifier: str = ADVISORY_ID) -> tuple[str, FindingEvent, str]:
    return lock, FindingEvent.AFFECTED, identifier


# ---- which run ----


def pull_request_merge(on_main) -> Path:
    repo = on_main({ROOT_LOCK: HELD})
    base = head_commit(repo)
    branch_off(repo, UNRELATED)
    git(repo, "checkout", "-q", "--detach")
    merge_onto(repo, base)
    return repo


def merge_commit_whose_base_main_has_passed(on_main) -> Path:
    repo = on_main({ROOT_LOCK: SAFE})
    base = head_commit(repo)
    branch_off(repo, {ROOT_LOCK: HELD})
    change = head_commit(repo)
    git(repo, "checkout", "-q", "--detach")
    merge_onto(repo, base)
    gained = git(repo, "commit-tree", f"{change}^{{tree}}", "-p", base, "-m", "gained").stdout.strip()
    git(repo, "update-ref", checkout.DEFAULT_BRANCH_REF, gained)
    return repo


def merge_queue(on_main) -> Path:
    repo = on_main({ROOT_LOCK: HELD})
    git(repo, "checkout", "-q", "--detach")
    commit(repo, UNRELATED)
    return repo


def lane_commit(main_lock: str, lock: str) -> Callable:
    def arrange(on_main) -> Path:
        return branch_off(on_main({ROOT_LOCK: main_lock}), {ROOT_LOCK: lock, **UNRELATED})

    return arrange


def main_itself(on_main) -> Path:
    return on_main({ROOT_LOCK: HELD})


def older_commit_of_main(on_main) -> Path:
    repo = on_main({ROOT_LOCK: HELD})
    commit(repo, UNRELATED)
    git(repo, "update-ref", checkout.DEFAULT_BRANCH_REF, "HEAD")
    git(repo, "reset", "-q", "--hard", "HEAD~1")
    return repo


def main_with_an_uncommitted_edit(on_main) -> Path:
    repo = on_main({ROOT_LOCK: HELD})
    put(repo / ROOT_LOCK, HELD + "# edited\n")
    return repo


def lane_at_main_with_an_uncommitted_edit(main_lock: str) -> Callable:
    def arrange(on_main) -> Path:
        repo = on_main({ROOT_LOCK: main_lock})
        git(repo, "checkout", "-q", "-b", "lane")
        put(repo / ROOT_LOCK, HELD + "# edited\n")
        return repo

    return arrange


def detached_at_main(on_main) -> Path:
    repo = on_main({ROOT_LOCK: HELD})
    git(repo, "checkout", "-q", "--detach")
    return repo


@pytest.mark.parametrize(
    ("arrange", "found", "noted"),
    [
        (pull_request_merge, [], [held()]),
        (merge_commit_whose_base_main_has_passed, [added()], []),
        (merge_queue, [], [held()]),
        (lane_commit(HELD, HELD), [], [held()]),
        (lane_commit(SAFE, HELD), [added()], []),
        (main_itself, [added()], []),
        (older_commit_of_main, [added()], []),
        (main_with_an_uncommitted_edit, [added()], []),
        (lane_at_main_with_an_uncommitted_edit(HELD), [], [held()]),
        (lane_at_main_with_an_uncommitted_edit(SAFE), [added()], []),
        (detached_at_main, [added()], []),
    ],
    ids=[
        "a pull request's merge commit holds it",
        "a merge commit adds what main gained after its base",
        "a merge queue's commit holds it",
        "a lane commit holds it",
        "a lane commit adds it",
        "main's own commit",
        "an older commit of main",
        "main's own commit with uncommitted edits",
        "a lane branch at main's commit with an edit holds it",
        "a lane branch at main's commit with an edit adds it",
        "a detached HEAD at main's commit",
    ],
)
def test_a_change_is_red_only_for_what_it_adds_and_the_default_branch_for_every_advisory(on_main, judge, arrange, found, noted):
    """ADVISORY-57, ADVISORY-58, ADVISORY-59: the default branch's side is the merge base with origin/main, and where
    origin/main holds HEAD and HEAD is detached or on main every unallowed advisory is a finding."""
    judged = judge(arrange(on_main))
    assert (judged.code, judged.findings, judged.notes) == (int(bool(found)), found, noted), judged.output


# ---- identity ----


@pytest.mark.parametrize(
    ("main", "changes", "found", "noted"),
    [
        ({ROOT_LOCK: HELD}, UNRELATED, [], [held()]),
        ({ROOT_LOCK: uv_lock((("pyyaml", "5.3"),))}, {ROOT_LOCK: HELD}, [], [held()]),
        ({ROOT_LOCK: HELD}, {ROOT_LOCK: uv_lock((("pyyaml", "5.2"),))}, [added(identifier=FURTHER_ID)], [held()]),
        ({ROOT_LOCK: HELD}, {OTHER_LOCK: HELD}, [added(OTHER_LOCK)], [held()]),
        ({ROOT_LOCK: HELD}, {ROOT_LOCK: None, OTHER_LOCK: HELD}, [added(OTHER_LOCK)], []),
        ({"README.md": "x\n"}, {ROOT_LOCK: HELD}, [added()], []),
        ({ROOT_LOCK: SAFE}, {ROOT_LOCK: HELD}, [added()], []),
        ({ROOT_LOCK: HELD}, {ROOT_LOCK: uv_lock((("other", "1.0"),))}, [added()], []),
        ({ROOT_LOCK: uv_lock((("pyyaml", "5.1"),))}, {ROOT_LOCK: HELD}, [], [held()]),
        ({ROOT_LOCK: uv_lock((("PyYAML", "5.3.1"),))}, {ROOT_LOCK: HELD}, [], [held()]),
        ({"pnpm-lock.yaml": pnpm_lock("foo.bar")}, {"pnpm-lock.yaml": pnpm_lock("foo-bar")},
         [added("pnpm-lock.yaml", NPM_ID)], []),
        ({REQUIREMENTS: PINNED}, {REQUIREMENTS: PINNED + WHEEL}, [added(REQUIREMENTS)], []),
        ({REQUIREMENTS: WHEEL}, {REQUIREMENTS: WHEEL + PINNED}, [], [held(REQUIREMENTS)]),
    ],
    ids=[
        "the same advisory", "a higher version still affected", "a lower version with one more advisory",
        "a second lock", "a renamed lock", "a new lock", "a package main removed, added again",
        "the same id on another package", "a CVE id on main and a GHSA id on the change",
        "a PyPI name in another spelling", "npm names that differ only in punctuation",
        "a requirements file that gains an affected wheel pin", "a wheel pin main holds",
    ],
)
def test_the_default_branch_holds_an_advisory_of_the_same_package_in_the_same_lock(on_main, judge, main, changes, found, noted):
    """ADVISORY-60, ADVISORY-61: held is the same package and ecosystem in the lock at the same tracked path under a shared
    id or alias, at any version; everything else is added."""
    judged = judge(branch_off(on_main(main), changes))
    assert (judged.code, judged.findings, judged.notes) == (int(bool(found)), found, noted), judged.output


# ---- allowances ----


def test_an_allowance_that_ran_out_on_a_held_advisory_is_a_note_the_clean_row_counts(on_main, judge):
    """ALLOW-4, ALLOW-8, ADVISORY-60, ROW-41, ROW-44: the note says the allowance ran out before `already on main`, has no
    `fix:`, is counted last on the clean row, and `-v` calls main's lock `uv.lock on origin/main`."""
    repo = branch_off(on_main({ROOT_LOCK: HELD, CONFIG: ran_out()}), UNRELATED)
    judged = judge(repo, "-v")
    ((location, event, identifier),) = judged.notes
    (fact,) = judged.facts
    assert (judged.code, judged.findings, location, event, identifier) == (0, [], *held()), judged.output
    assert fact.endswith(f" · {RAN_OUT_WORDS} · {ON_MAIN}"), fact
    assert "fix:" not in judged.output, judged.output
    assert area_row(judged.output, Area.DEPENDENCIES).fact.endswith(" · 1 affected on main"), judged.output
    assert f"{ROOT_LOCK} on origin/main" in judged.output, judged.output


@pytest.mark.parametrize(
    ("main", "changes", "found", "noted", "in_fact"),
    [
        ({ROOT_LOCK: SAFE, CONFIG: ran_out()}, {ROOT_LOCK: HELD}, [added()], [], RAN_OUT_WORDS),
        ({ROOT_LOCK: HELD, CONFIG: in_force()}, {CONFIG: None}, [], [held()], ON_MAIN),
        ({ROOT_LOCK: SAFE, CONFIG: in_force()}, {ROOT_LOCK: HELD, CONFIG: None}, [added()], [], ""),
        ({ROOT_LOCK: HELD}, {CONFIG: in_force() + in_force("CVE-2020-1")},
         [(CONFIG, FindingEvent.CONFLICT, f"{ADVISORY_ID} and CVE-2020-1 in {ROOT_LOCK} match one advisory · none allows it")],
         [held()], ON_MAIN),
    ],
    ids=["ran out and added", "deleted and held", "deleted and added", "two allowances on a held advisory"],
)
def test_allowances_change_nothing_about_what_is_added(on_main, judge, main, changes, found, noted, in_fact):
    """ALLOW-4, ALLOW-8, ADVISORY-60: an allowance that ran out or was deleted leaves the advisory to be judged as held or
    added, and two on one group are a finding beside the note."""
    judged = judge(branch_off(on_main(main), changes))
    assert (judged.code, judged.findings, judged.notes) == (int(bool(found)), found, noted), judged.output
    assert any(in_fact in fact for fact in judged.facts), judged.facts
    assert (ON_MAIN in " ".join(judged.facts)) == bool(noted), judged.facts


# ---- malicious packages ----


@pytest.mark.parametrize(
    ("package", "identifier"),
    [("evil", MALICIOUS_ID), ("aliased", MALICIOUS_ALIASED_ID), ("embedded", EMBEDDED_CODE_ID)],
    ids=["a MAL- id", "a MAL- alias", "a CWE-506 record"],
)
def test_a_malicious_package_the_default_branch_holds_is_a_finding(on_main, judge, package, identifier):
    """ADVISORY-62: an id or alias starting with `MAL-`, or a record of CWE-506, is a finding in every run."""
    lock = uv_lock(((package, "1.0"),))
    judged = judge(branch_off(on_main({ROOT_LOCK: lock}), UNRELATED))
    assert (judged.code, judged.findings, judged.notes) == (1, [added(identifier=identifier)], []), judged.output


def test_an_advisory_of_another_weakness_is_held_like_any_other(on_main, judge):
    """ADVISORY-62: only CWE-506 marks a record malicious."""
    judged = judge(branch_off(on_main({ROOT_LOCK: uv_lock((("weak", "1.0"),))}), UNRELATED))
    assert (judged.code, judged.findings, judged.notes) == (0, [], [held(identifier=WEAKNESS_ID)]), judged.output


def test_an_allowance_in_force_clears_a_malicious_package(on_main, judge):
    """ADVISORY-62, ALLOW-6: an operator's allowance clears a malicious package like any other advisory."""
    files = {ROOT_LOCK: uv_lock((("evil", "1.0"),)), CONFIG: in_force(MALICIOUS_ID)}
    judged = judge(branch_off(on_main(files), UNRELATED))
    assert (judged.code, judged.findings, judged.notes) == (0, [], [(ROOT_LOCK, NoteEvent.ALLOWED, MALICIOUS_ID)]), judged.output


def test_a_malicious_package_whose_allowance_ran_out_is_a_finding_that_says_so(on_main, judge):
    """ADVISORY-62, ALLOW-4: an allowance that ran out leaves a held malicious package a finding."""
    files = {ROOT_LOCK: uv_lock((("evil", "1.0"),)), CONFIG: ran_out(MALICIOUS_ID)}
    judged = judge(branch_off(on_main(files), UNRELATED))
    assert (judged.code, judged.findings, judged.notes) == (1, [added(identifier=MALICIOUS_ID)], []), judged.output
    assert any(RAN_OUT_WORDS in fact for fact in judged.facts), judged.facts


# ---- a side that cannot be judged ----


def assert_cannot_judge(judged: Judged, reason: str, step: str = "", found: tuple = ()) -> None:
    """Exit 2 with `reason` and `step`, no note and no finding but `found`."""
    assert (judged.code, judged.findings, judged.notes) == (2, list(found), []), judged.output
    assert refused(judged.output, Area.DEPENDENCIES), judged.output
    assert REFUSAL_PREFIX + reason in judged.output, judged.output
    assert step in judged.output, judged.output


NO_MERGE_BASE = "HEAD has no merge base with origin/main"


def test_a_clone_without_origin_main_cannot_judge_and_names_the_fetch_step(build_repo, judge):
    """ADVISORY-64: with no merge base, a finding that depends on the default branch is exit 2 with the step that fetches
    it, never a note."""
    judged = judge(build_repo({ROOT_LOCK: HELD}))
    assert_cannot_judge(judged, NO_MERGE_BASE, checkout.FETCH_DEFAULT_BRANCH_STEP.text)


def test_a_shallow_clone_that_does_not_reach_the_merge_base_names_the_unshallow_step(build_repo, elsewhere, judge):
    """ADVISORY-64: a shallow clone that holds `origin/main` but no merge base is told to unshallow."""
    clone = shallow_clone_short_of_merge_base(
        build_repo({ROOT_LOCK: HELD}), elsewhere,
        lambda origin: commit(origin, UNRELATED), lambda origin: commit(origin, {"main.txt": "x\n"}),
    )
    assert_cannot_judge(judge(clone), NO_MERGE_BASE, checkout.UNSHALLOW_STEP.text)


@pytest.mark.parametrize(
    ("main", "changes", "reason"),
    [
        ({ROOT_LOCK: ""}, {ROOT_LOCK: HELD}, "uv.lock on origin/main is empty"),
        ({REQUIREMENTS: "safe>=1.0\n"}, {REQUIREMENTS: PINNED + WHEEL},
         "tests/requirements.txt on origin/main: line 1 is neither"),
    ],
    ids=["an empty lock on main", "a requirements line on main that quality refuses"],
)
def test_a_lock_on_the_default_branch_that_cannot_be_read_cannot_be_judged(on_main, judge, main, changes, reason):
    """ADVISORY-64: a lock on main that quality cannot read is exit 2 calling it `<lock> on origin/main`."""
    assert_cannot_judge(judge(branch_off(on_main(main), changes)), reason)


def test_a_listed_record_the_scan_of_main_does_not_report_cannot_be_judged(on_main, judge, publish_database):
    """ADVISORY-64, ADVISORY-18: the records each side's locks list must be reported for that side too."""
    publish_database([advisory(versions=("5.3.0",))])
    repo = branch_off(on_main({ROOT_LOCK: uv_lock((("pyyaml", "5.3.0"),))}), {ROOT_LOCK: HELD})
    assert_cannot_judge(judge(repo), f"{OSV} did not report {ADVISORY_ID} for pyyaml 5.3.0 in uv.lock on origin/main")


def linked_lock_main(on_main) -> Path:
    """A lane that changes only the file main's `uv.lock` links to."""
    repo = on_main({"locks/real": uv_lock((("pyyaml", "5.3"),))})
    (repo / ROOT_LOCK).symlink_to("locks/real")
    commit(repo, {})
    git(repo, "update-ref", checkout.DEFAULT_BRANCH_REF, "HEAD")
    return branch_off(repo, {"locks/real": HELD})


def plain_lock_main(on_main) -> Path:
    return branch_off(on_main({ROOT_LOCK: uv_lock((("pyyaml", "5.3"),))}), {ROOT_LOCK: HELD})


def partial_clone(origin: Path, elsewhere: Path, object_filter: str) -> Path:
    """A clone of `origin`'s lane that left out what `object_filter` names and has lost its remote."""
    git(origin, "config", "uploadpack.allowFilter", "true")
    clone = elsewhere / "partial"
    git(elsewhere, "clone", "-q", f"--filter={object_filter}", "--branch", "lane", f"file://{origin}", str(clone))
    git(clone, "remote", "set-url", "origin", f"file://{elsewhere / 'nowhere'}")
    return clone


def damaged_link_target(origin: Path, elsewhere: Path) -> Path:
    """`origin`, where the object of the file main's link leads to is cut short after its header."""
    name = git(origin, "rev-parse", f"{checkout.DEFAULT_BRANCH_REF}:locks/real").stdout.strip()
    stored = origin / ".git" / "objects" / name[:2] / name[2:]
    stored.chmod(0o644)
    stored.write_bytes(stored.read_bytes()[: stored.stat().st_size * 3 // 4])
    return origin


BLOBLESS = partial(partial_clone, object_filter="blob:none")


@pytest.mark.parametrize(
    ("arrange", "lose_content", "environment"),
    [
        (plain_lock_main, BLOBLESS, {}),
        (linked_lock_main, BLOBLESS, {}),
        (plain_lock_main, BLOBLESS, {"GIT_NO_LAZY_FETCH": "1"}),
        (plain_lock_main, partial(partial_clone, object_filter="tree:0"), {}),
        (linked_lock_main, damaged_link_target, {}),
    ],
    ids=[
        "a lock", "a link whose target git cannot fetch", "a lock git is told not to fetch", "a tree git cannot fetch",
        "a link whose target object is damaged",
    ],
)
def test_a_lock_on_the_default_branch_whose_content_git_does_not_hand_over_cannot_be_judged(
    on_main, elsewhere, judge, monkeypatch, arrange, lose_content, environment
):
    """ADVISORY-64: content git cannot hand over is exit 2 calling the lock `<lock> on origin/main`, and the printed step
    fails as quality's read did."""
    checked_out = lose_content(arrange(on_main), elsewhere)
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    judged = judge(checked_out)
    assert_cannot_judge(judged, f"{ROOT_LOCK} on origin/main: its content could not be fetched", "cat-file")
    step = judged.output.split("next: ", 1)[1].splitlines()[0]
    asked = subprocess.run(["sh", "-c", step], cwd=checked_out, capture_output=True, check=False)
    assert asked.returncode != 0, (step, asked.stdout)


def test_a_git_that_fails_otherwise_while_reading_main_s_lock_keeps_its_own_reason(on_main, judge, fake_git):
    """ADVISORY-64: only content git cannot hand over is called unfetched."""
    repo = plain_lock_main(on_main)
    fake_git('case "$*" in *"cat-file --batch-check"*) exit 129;; esac')
    judged = judge(repo)
    assert (judged.code, judged.findings, judged.notes) == (2, [], []), judged.output
    assert "git cat-file exited 129" in judged.output, judged.output


def linked_main(on_main, target: str, files: dict[str, str] | None = None) -> Path:
    """A lane that replaces main's `uv.lock`, a link to `target` beside `files`, with an affected file."""
    repo = on_main(files or {"README.md": "x\n"})
    (repo / ROOT_LOCK).symlink_to(target)
    commit(repo, {})
    git(repo, "update-ref", checkout.DEFAULT_BRANCH_REF, "HEAD")
    git(repo, "checkout", "-q", "-b", "lane")
    (repo / ROOT_LOCK).unlink()
    commit(repo, {ROOT_LOCK: HELD})
    return repo


def test_a_lock_on_main_that_links_out_of_the_commit_cannot_be_judged(on_main, judge):
    """ADVISORY-65: a link that leads out of the commit is not followed."""
    judged = judge(linked_main(on_main, "../elsewhere/uv.lock"))
    assert_cannot_judge(judged, "uv.lock on origin/main is a link that leads out of the commit")


def dangling_link_main(on_main) -> Path:
    return linked_main(on_main, "nowhere/uv.lock")


def submodule_main(on_main) -> Path:
    """A lane that replaces a submodule main holds at `uv.lock` with an affected file."""
    repo = on_main({"README.md": "x\n"})
    git(repo, "update-index", "--add", "--cacheinfo", f"160000,{head_commit(repo)},{ROOT_LOCK}")
    git(repo, "commit", "-qm", "submodule")
    git(repo, "update-ref", checkout.DEFAULT_BRANCH_REF, "HEAD")
    git(repo, "checkout", "-q", "-b", "lane")
    git(repo, "rm", "-q", "--cached", ROOT_LOCK)
    commit(repo, {ROOT_LOCK: HELD})
    return repo


@pytest.mark.parametrize("arrange", [dangling_link_main, submodule_main], ids=["a link to nothing", "a submodule"])
def test_a_lock_name_on_main_that_holds_no_file_holds_no_advisory(on_main, judge, arrange):
    """ADVISORY-61, ADVISORY-65: main holds no lock there, so the advisory is added."""
    judged = judge(arrange(on_main))
    assert (judged.code, judged.findings, judged.notes) == (1, [added()], []), judged.output


def test_a_lock_on_main_that_links_inside_the_commit_is_followed(on_main, judge):
    """ADVISORY-65: a link inside the commit is followed to the file it names there."""
    judged = judge(linked_main(on_main, "locks/real", {"locks/real": HELD}))
    assert (judged.code, judged.findings, judged.notes) == (0, [], [held()]), judged.output


@pytest.mark.parametrize(
    ("changes", "noted"),
    [({}, [held("real/uv.lock")]), ({"real/uv.lock": None}, [])],
    ids=["a second lock", "a moved lock"],
)
def test_a_lock_the_default_branch_reaches_only_through_a_directory_link_is_added(on_main, judge, changes, noted):
    """ADVISORY-60, ADVISORY-61: held is the lock at the same tracked path; `sub/uv.lock` is none on the default branch."""
    repo = on_main({"real/uv.lock": HELD})
    (repo / "sub").symlink_to("real")
    commit(repo, {})
    git(repo, "update-ref", checkout.DEFAULT_BRANCH_REF, "HEAD")
    git(repo, "checkout", "-q", "-b", "lane")
    (repo / "sub").unlink()
    commit(repo, {**changes, "sub/uv.lock": HELD})
    judged = judge(repo)
    assert (judged.code, judged.findings, judged.notes) == (1, [added("sub/uv.lock")], noted), judged.output


BOTH = uv_lock((("pyyaml", "5.3.1"), ("evil", "1.0")))
MALICIOUS = (added(identifier=MALICIOUS_ID),)
UNUSED_ALLOWANCE = (CONFIG, FindingEvent.UNUSED, f"CVE-2020-9 in {ROOT_LOCK} matches no advisory")


@pytest.mark.parametrize(
    ("arrange", "reason", "found"),
    [
        (lambda build_repo: build_repo({ROOT_LOCK: BOTH}), NO_MERGE_BASE, MALICIOUS),
        (lambda build_repo: branch_off(as_default_branch(build_repo({ROOT_LOCK: ""})), {ROOT_LOCK: BOTH}),
         "uv.lock on origin/main is empty", MALICIOUS),
        (lambda build_repo: build_repo({ROOT_LOCK: HELD, CONFIG: in_force("CVE-2020-9")}), NO_MERGE_BASE,
         (UNUSED_ALLOWANCE,)),
    ],
    ids=["malicious, no merge base", "malicious, a lock on main", "an unused allowance, no merge base"],
)
def test_a_finding_that_needs_no_default_branch_prints_beside_the_refusal(build_repo, judge, arrange, reason, found):
    """ADVISORY-62, ADVISORY-64: the findings that do not depend on main's side still print beside the refusal."""
    assert_cannot_judge(judge(arrange(build_repo)), reason, found=found)


def test_main_s_lock_that_cannot_be_written_for_the_scan_cannot_be_judged(on_main, judge, scanner, served_scanners):
    """ADVISORY-64: a scratch directory that cannot take main's locks is exit 2 naming the lock, never a traceback."""
    # The scan of the change runs in the scratch directory, so it leaves a file where main's locks belong.
    fake_scanner(served_scanners, OSV, f": > default-branch; {reporting_by_content(scanner)}")
    judged = judge(branch_off(on_main({ROOT_LOCK: HELD}), UNRELATED))
    assert_cannot_judge(judged, "uv.lock on origin/main: cannot write it for the scan")


# ---- one set of data, asked only when needed ----


@pytest.mark.parametrize(
    ("arrange", "found", "noted"),
    [
        (lambda build_repo: build_repo({ROOT_LOCK: SAFE}), [], []),
        (lambda build_repo: build_repo({ROOT_LOCK: uv_lock((("evil", "1.0"),))}), [added(identifier=MALICIOUS_ID)], []),
        (lambda build_repo: branch_off(as_default_branch(build_repo({ROOT_LOCK: HELD, OTHER_LOCK: ""})), {OTHER_LOCK: SAFE}),
         [], [held()]),
    ],
    ids=[
        "a clean tree without origin/main",
        "only a malicious package without origin/main",
        "a broken lock on main that no finding depends on",
    ],
)
def test_the_default_branch_is_read_only_where_a_finding_depends_on_it(build_repo, judge, arrange, found, noted):
    """ADVISORY-63: neither origin/main nor a lock of the default branch that no finding depends on is asked."""
    judged = judge(arrange(build_repo))
    assert (judged.code, judged.findings, judged.notes) == (int(bool(found)), found, noted), judged.output


def test_both_sides_are_scanned_with_one_database_request(on_main, judge, published_databases):
    """ADVISORY-63: one run places the archives once and scans both sides with them."""
    judged = judge(branch_off(on_main({ROOT_LOCK: HELD}), UNRELATED))
    assert (judged.notes, published_databases.requested) == ([held()], ["/PyPI/all.zip"]), judged.output


# ---- the real osv-scanner ----


@pytest.mark.scanner
@pytest.mark.parametrize(
    ("record", "code", "found", "noted"),
    [
        (advisory(), 0, [], [held()]),
        (advisory(cwes=("CWE-506",)), 1, [added()], []),
    ],
    ids=["an ordinary advisory is held", "a CWE-506 record is a finding"],
)
def test_the_real_osv_report_of_both_sides_tells_held_from_malicious(
    on_main, publish_database, installed_scanners, capsys, record, code, found, noted
):
    """ADVISORY-57, ADVISORY-62: the real osv-scanner reports the same groups for both sides and carries the weaknesses of
    a record."""
    publish_database([record])
    repo = branch_off(on_main({ROOT_LOCK: HELD}), UNRELATED)
    judged = judged_dependencies(capsys, repo)
    assert (judged.code, judged.findings, judged.notes) == (code, found, noted), judged.output
