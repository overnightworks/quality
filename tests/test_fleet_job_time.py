"""The jobs of a sample of commits: the even sample, the chain and waiting medians, the queue p90 and the jobs above twelve minutes at their p90."""

import json
from datetime import UTC, datetime, timedelta
from email.message import Message

import pytest

from quality.deadline import RunDeadline
from quality.fleet_job_time import (
    COMMITS_PER_REPOSITORY,
    CUT_BY_CAP,
    CommitToSample,
    JobsCut,
    JobsUnread,
    JobTime,
    Landing,
    evenly,
    read_job_time,
    read_landing_time,
    sample_size,
    table_cells,
)
from tests.support.clock import Clock

START = datetime(2026, 11, 20, 10, tzinfo=UTC)


def job(name="tests", queued=0, ran=60, conclusion="success", created=0):
    """A job of a listing whose moments are seconds after START."""
    stamp = lambda seconds: (START + timedelta(seconds=seconds)).isoformat()
    return {"name": name, "conclusion": conclusion, "created_at": stamp(created), "started_at": stamp(created + queued), "completed_at": stamp(created + queued + ran)}


def read(*pages, walls=()):
    """The read of one listing per commit; the commit's wall is its entry of `walls` in seconds, 600 without one."""
    served = iter(pages)

    def fetch(url, headers, unreadable):
        page = next(served)
        if isinstance(page, Exception):
            raise unreadable(page)
        return (page if isinstance(page, bytes) else json.dumps({"jobs": page}).encode()), Message()

    commits = [CommitToSample(number, START, timedelta(seconds=walls[number] if number < len(walls) else 600)) for number, _ in enumerate(pages)]
    return read_job_time("o/a", commits, {}, fetch, RunDeadline(1e9, Clock()))


def test_the_sample_spreads_over_the_commits_by_their_creation():
    """FLEET-137."""
    commits = [CommitToSample(number, START + timedelta(hours=number), timedelta()) for number in reversed(range(40))]
    assert [commit.run_id for commit in evenly(commits, 4)] == [5, 15, 25, 35]


@pytest.mark.parametrize(
    ("available", "budget", "repositories", "size"),
    [(100, 600, 3, COMMITS_PER_REPOSITORY), (4, 600, 3, 4), (100, 40, 5, 8), (100, 0, 2, 0), (100, 30, 0, COMMITS_PER_REPOSITORY)],
    ids=["capped", "fewer commits", "budget share", "no budget", "no repository"],
)
def test_a_repository_reads_the_fewest_of_its_commits_the_cap_and_its_share_of_the_budget(available, budget, repositories, size):
    """FLEET-137."""
    assert sample_size(available, budget, repositories) == size


def test_queue_time_is_the_wait_before_the_start_counted_apart_from_the_running_time_and_skipped_jobs_are_left_out():
    reading, calls = read([job(queued=2, ran=900), job("lint", queued=30), job("later", queued=500, conclusion="skipped"), job("gone", conclusion="cancelled")])
    assert (calls, reading.commits, reading.queue_p90, reading.over_limit) == (1, 1, timedelta(seconds=30), ())


def test_a_job_is_above_the_limit_at_its_p90_only_from_five_samples_and_the_slowest_comes_first():
    pages = [[job("tests", ran=800), job("e2e", ran=900), job("rare", ran=5000)] if number else [job("tests", ran=800), job("e2e", ran=900)] for number in range(5)]
    reading, _ = read(*pages)
    assert reading.over_limit == (("e2e", timedelta(seconds=900)), ("tests", timedelta(seconds=800)))


UNREADABLE_PAGES = [
    pytest.param(OSError("down"), id="read fails"),
    pytest.param(b"not json", id="page is no json"),
    pytest.param(json.dumps({"jobs": [{"name": "x"}]}).encode(), id="job lacks its moments"),
    pytest.param(json.dumps({"jobs": [{**job(), "name": 7}]}).encode(), id="job name is no string"),
    pytest.param(json.dumps({"jobs": [{**job(), "started_at": None}]}).encode(), id="job has not started"),
    pytest.param(json.dumps({"total_count": 2, "jobs": [job()]}).encode(), id="listing shorter than its total"),
]


@pytest.mark.parametrize("page", UNREADABLE_PAGES)
def test_a_listing_that_cannot_be_read_leaves_its_commit_out_of_the_sample_and_still_counts_as_a_call(page):
    """FLEET-143."""
    reading, calls = read([job(ran=60)], page, [job(ran=60)])
    assert (reading.commits, reading.queue_p90, calls) == (2, timedelta(0), 3)


def test_the_numbers_of_a_repository_with_an_unreadable_listing_come_from_the_commits_read():
    """FLEET-143."""
    reading, _ = read([job(ran=100)], OSError("down"), [job(ran=300)], walls=(1000, 0, 2000))
    assert (reading.commits, reading.chain, reading.waiting) == (2, timedelta(seconds=100), timedelta(seconds=900))


@pytest.mark.parametrize("page", UNREADABLE_PAGES)
def test_a_repository_none_of_whose_listings_can_be_read_shows_cannot_read_jobs(page):
    """FLEET-143: the paragraph after it."""
    reading, calls = read(page, page)
    assert (reading, calls) == (JobsUnread("cannot read jobs"), 2)


def read_landings(*landings, budget):
    """The read of landings of one run each, every first commit authored at START and every run of 60 seconds of one job, within `budget` calls."""
    commit = json.dumps([{"commit": {"author": {"date": START.isoformat()}}}]).encode()

    def fetch(url, headers, unreadable):
        return (commit if "/commits?" in url else json.dumps({"jobs": [job(ran=60)]}).encode()), Message()

    return read_landing_time("o/a", [Landing(number, (number,), START, START + timedelta(seconds=600)) for number in landings], {}, fetch, RunDeadline(1e9, Clock()), budget)


def test_a_landing_that_does_not_fit_the_budget_is_cut_by_the_call_cap_and_costs_no_call():
    """FLEET-154, FLEET-159."""
    assert read_landings(1, budget=1) == (JobsCut(CUT_BY_CAP), 0)


def test_the_landings_after_the_one_that_fills_the_budget_are_left_unread():
    """FLEET-154."""
    reading, calls = read_landings(1, 2, budget=3)
    assert (reading.landings, calls) == (1, 2)


def seconds(count):
    return timedelta(seconds=count)


@pytest.mark.parametrize(
    ("reading", "cells"),
    [
        (None, ("—",) * 5),
        (JobTime(3, None, None, None, ()), ("3", "—", "—", "—", "none")),
        (JobsUnread("cannot read jobs"), ("cannot read jobs", "—", "—", "—", "—")),
        (JobTime(5, seconds(300), seconds(75), seconds(75), ()), ("5", "5m00s", "1m15s", "1m15s", "none")),
        (JobTime(5, None, None, seconds(7), ()), ("5", "—", "—", "7s", "none")),
        (
            JobTime(5, seconds(500), seconds(100), seconds(7), (("e2e", seconds(900)), ("tests", seconds(800)))),
            ("5", "8m20s", "1m40s", "7s", "e2e 15m00s, tests 13m20s"),
        ),
    ],
    ids=["no reading", "no job ran", "unreadable", "all measured", "no chain", "jobs over the limit"],
)
def test_the_cells_are_the_sample_size_the_chain_the_waiting_the_queue_p90_and_the_jobs_above_the_limit(reading, cells):
    """FLEET-104, FLEET-138, FLEET-139."""
    assert table_cells(reading) == cells


def test_a_commits_waiting_is_its_wall_less_the_chain_whose_first_job_was_created_late():
    """FLEET-139: a job created 100 seconds into the commit's wall leaves them as waiting, with no queue time in it."""
    reading, _ = read([job("tests", created=100, queued=0, ran=200)], walls=[400])
    assert (reading.chain, reading.waiting, reading.queue_p90) == (seconds(200), seconds(200), seconds(0))


def test_the_chain_and_the_waiting_are_the_nearest_rank_medians_over_the_sampled_commits():
    """FLEET-138, FLEET-139: three commits of chains 100, 300 and 200 seconds and walls 500, 400 and 900."""
    reading, _ = read([job(ran=100)], [job(ran=300)], [job(ran=200)], walls=[500, 400, 900])
    assert (reading.chain, reading.waiting) == (seconds(200), seconds(400))


def test_a_commit_whose_run_has_no_job_that_ran_is_left_out_of_both_medians():
    """FLEET-142: a commit whose only job was skipped gives no chain, so the median is the other commit's."""
    reading, _ = read([job(ran=100)], [job(conclusion="skipped")], walls=[500, 9000])
    assert (reading.commits, reading.chain, reading.waiting) == (2, seconds(100), seconds(400))

