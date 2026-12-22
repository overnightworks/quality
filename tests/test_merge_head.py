"""The head the door merges is the one it is given: a full commit sha, compared whole with the pull request's head."""

import pytest

from tests.support.door import RELEASE_ROW
from tests.support.merge import (
    SHA,
    FakeGh,
    changed_nothing,
    head_row,
    pull_row,
    run,
)

pytestmark = pytest.mark.integration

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


@pytest.mark.parametrize("words", [[], DRY_RUN], ids=["a merge", "a dry run"])
def test_a_body_the_landing_refuses_stops_before_the_head_row(words, capsys):
    """MERGE-126: a body the landing refuses stops at its row first, with no head row."""
    refused = run(FakeGh(body="a body without the line"), capsys, head=None, words=words)[1]
    assert refused.startswith(RELEASE_ROW + pull_row() + "  ! landing       refused")
    assert len(refused.splitlines()) == 3
