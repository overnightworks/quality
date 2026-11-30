"""The head the door merges is the one it is given: a full commit sha, compared whole with the pull request's head."""

import pytest

from quality import cli
from tests.support.door import RELEASE_ROW
from tests.support.merge import (
    SHA,
    FakeGh,
    changed_nothing,
    head_row,
    pull_row,
    rows_before_the_attempt,
    run,
)

DRY_RUN = ["--dry-run"]
OTHER_HEAD = "b" * 40
SAME_START_HEAD = SHA[:7] + "c" * 33
RELEASE_READ = {"repository", "pull", "listing", "workflow"}
MISSING_ROW = "  ! head          missing\n"
MISSING_PAIR = (
    "error: not merged · quality merge needs --head <sha>, the head its reviewers judged · nothing changed\n"
    "next: name the head its reviewers judged: quality merge acme/widgets#7 --head <sha>\n"
)


def moved_row(live=SHA):
    return f"  ! head          moved          now {live[:7]}\n"


def moved_pair(named, live=SHA):
    return (
        f"error: not merged · the pull request's head is {live}, not {named} · nothing changed\n"
        "next: have the head reviewed as it is now, then name it with --head\n"
    )


def requests_made(gh):
    return {FakeGh.step_of(call) for call in gh.calls}


@pytest.mark.parametrize("words", [[], DRY_RUN], ids=["a merge", "a dry run"])
def test_a_door_without_a_head_stops_at_the_missing_row_before_any_check(words, capsys):
    """MERGE-127: a door run without `--head` stops at `! head  missing` with its pair, a dry run too, and asks for no base,
    check or gate."""
    gh = FakeGh()
    assert run(gh, capsys, head=None, words=words) == (1, RELEASE_ROW + pull_row() + MISSING_ROW, MISSING_PAIR)
    assert requests_made(gh) <= RELEASE_READ
    changed_nothing(gh)


@pytest.mark.parametrize("named", [OTHER_HEAD, SAME_START_HEAD], ids=["another commit", "a commit that starts like the head"])
@pytest.mark.parametrize("words", [[], DRY_RUN], ids=["a merge", "a dry run"])
def test_a_head_that_is_not_the_one_named_stops_at_the_moved_row_with_both_heads_in_full(named, words, capsys):
    """MERGE-128, MERGE-138: a pull request whose head is not the value stops at `! head  moved` with the head it has now and the pair
    naming both in full, the gate untouched."""
    gh = FakeGh()
    assert run(gh, capsys, head=named, words=words) == (1, RELEASE_ROW + pull_row() + moved_row(), moved_pair(named))
    assert requests_made(gh) <= RELEASE_READ
    changed_nothing(gh)


def test_a_head_that_is_the_one_named_is_the_row_as_named_and_the_merge_names_it_as_sha(capsys):
    """MERGE-129: a head that is the value is `✓ head  as named`, and the merge request carries it as `sha`."""
    gh = FakeGh()
    code, out, _ = run(gh, capsys)
    assert (code, head_row() in out, [body["sha"] for body in gh.merge_bodies]) == (0, True, [SHA])


def test_the_rows_of_a_run_that_merges_stand_in_the_door_order(capsys):
    """MERGE-2, MERGE-103, MERGE-126: the release, the pull request, the head, the base, the checks, the loosenings, the
    legacy count, the method and the landing, then the steps."""
    out = run(FakeGh(), capsys)[1]
    subjects = [line[4:18].strip() for line in out.splitlines() if line.startswith("  ")]
    assert subjects == [
        "release", "#7", "head", "base", "checks", "loosenings", "sonar", "merge", "landing", "quality_gate", "#7", "quality_gate", "log comment",
    ]


@pytest.mark.parametrize("words", [[], DRY_RUN], ids=["a merge", "a dry run"])
def test_the_head_is_judged_after_the_landing_line_and_before_the_base(words, capsys):
    """MERGE-126: a body the landing refuses stops at its row first, with no head row; a head that is named stands before
    the base row."""
    refused = run(FakeGh(body="a body without the line"), capsys, head=None, words=words)[1]
    assert refused.startswith(RELEASE_ROW + pull_row() + "  ! landing       refused")
    assert len(refused.splitlines()) == 3
    assert run(FakeGh(), capsys, words=words)[1].startswith(RELEASE_ROW + pull_row() + head_row() + "  ✓ base ")


def test_a_dry_run_shows_every_row_the_head_row_included_and_ends_as_a_dry_run(capsys):
    """MERGE-25, MERGE-131: a dry run shows every row, the head row among them, then its closing line, and changes nothing."""
    gh = FakeGh()
    code, out, err = run(gh, capsys, words=DRY_RUN)
    assert (code, out, err) == (
        0,
        rows_before_the_attempt() + "~ dry run · would switch quality_gate off, merge #7, switch it on · nothing changed\n",
        "",
    )
    changed_nothing(gh)


@pytest.mark.parametrize("word", ["a" * 7, "a" * 39, "A" * 40, "a" * 41, "g" * 40, ""], ids=["7", "39", "upper case", "41", "no hexadecimal", "empty"])
def test_a_head_that_is_no_full_sha_is_refused_before_any_request(word, capsys):
    """MERGE-125: a `--head` word that is no 40 hexadecimal digits in lower case is the usage refusal, exit 2, before any
    request."""
    gh = FakeGh()
    assert run(gh, capsys, head=word) == (
        2, "",
        f"error: no commit {word} · --head reads a full commit sha, 40 hexadecimal digits in lower case\nnext: quality merge --help\n",
    )
    assert gh.calls == []


def test_the_command_the_door_prints_for_a_head_it_matched_names_that_head(capsys):
    """MERGE-130: the command printed for a run at the same head parses back to the pull request and the head."""
    gh = FakeGh(fail_on=["merge"])
    err = run(gh, capsys)[2]
    command = err.splitlines()[-1].removeprefix("next: ").split()
    arguments = cli.read_invocation(command[1:])
    assert (command[0], arguments.pull_request, arguments.head) == ("quality", cli.PullRequestName("acme/widgets", 7), SHA)
