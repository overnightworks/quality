"""The weekly CI time of a repository: its runs read from GitHub, grouped by head commit and counted."""

import json
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta, timezone
from email.message import Message
from zlib import crc32

import pytest

from quality.deadline import RunDeadline
from quality.fleet_ci_time import (
    CALLS_PER_REPORT,
    COLUMNS,
    FleetCiTime,
    PartlyRead,
    RedShare,
    WeeklyCiTime,
    document,
    read_fleet_ci_time,
    table_cells,
)
from quality.fleet_job_time import COMMITS_PER_REPOSITORY, JobsCut, JobsUnread, JobTime
from quality.report import CannotJudge
from tests.support.clock import Clock

pytestmark = pytest.mark.integration

TODAY = date(2026, 11, 21)
START = datetime(2026, 11, 20, 10, tzinfo=UTC)
DEFAULT_BRANCH = "trunk"
WINDOW_START = datetime(2026, 11, 14, tzinfo=UTC)
WINDOW_START_SECONDS = int((WINDOW_START - START).total_seconds())
SEARCH_RESULT_LIMIT = 1000
PAGE_SIZE = 100


def run(sha, created=0, updated=60, event="pull_request", status="completed", conclusion="success", branch="feature", run_id=None, attempt=1, workflow_id=1):
    """A workflow run of `sha` on `branch` whose moments are seconds after START; without a `run_id` it gets one derived from its other fields."""
    return {
        "id": crc32(repr((sha, created, updated, event, status, conclusion, branch, attempt, workflow_id)).encode()) if run_id is None else run_id,
        "workflow_id": workflow_id,
        "head_branch": branch,
        "head_sha": sha,
        "event": event,
        "status": status,
        "conclusion": conclusion,
        "run_attempt": attempt,
        "pull_requests": [],
        "created_at": (START + timedelta(seconds=created)).isoformat(),
        "updated_at": (START + timedelta(seconds=updated)).isoformat(),
    }


@dataclass
class Runs:
    """A fake runs listing as GitHub documents it: per repository the runs newest first by creation and id, 100 to a page,
    or a failure; a url with a `created` filter returns at most 1,000 results and `total_count` 0 past them. Every url it
    was asked."""

    served: dict[str, list[dict] | Exception]
    jobs: dict[int | tuple[int, str], list[dict] | Exception] = field(default_factory=dict)
    listed_beyond: dict[int, int] = field(default_factory=dict)
    first_commits: dict[int, int] = field(default_factory=dict)
    pulls: dict[str, list[dict] | Exception] = field(default_factory=dict)
    urls: list[str] = field(default_factory=list)
    clock: Clock = field(default_factory=Clock)
    seconds_per_call: float = 0.0
    commit_answers: dict[int, bytes | Exception] = field(default_factory=dict)

    def __call__(self, url: str, headers: Mapping[str, str], unreadable: Callable[[Exception], CannotJudge]) -> tuple[bytes, Message]:
        self.urls.append(url)
        self.clock.now += self.seconds_per_call
        if "/commits?" in url:
            number = int(url.split("/pulls/")[1].split("/commits")[0])
            answer = self.commit_answers.get(number)
            if isinstance(answer, Exception):
                raise unreadable(answer)
            if answer is not None:
                return answer, Message()
            authored = (START + timedelta(seconds=self.first_commits.get(number, 0))).isoformat()
            return json.dumps([{"commit": {"author": {"date": authored}}}]).encode(), Message()
        if "/pulls?" in url:
            pulls = self.pulls.get(url.split("/repos/")[1].split("/pulls")[0], [])
            if isinstance(pulls, Exception):
                raise unreadable(pulls)
            return json.dumps(pulls).encode(), Message()
        name = url.split("/repos/")[1].split("/actions")[0]
        runs = self.served[name]
        if isinstance(runs, Exception):
            raise unreadable(runs)
        if "/jobs?" in url:
            run_id = int(url.split("/runs/")[1].split("/jobs")[0])
            attempts = url.split("filter=")[1].split("&")[0]
            entries = self.jobs.get((run_id, attempts), self.jobs.get(run_id, []))
            if isinstance(entries, Exception):
                raise unreadable(entries)
            return json.dumps({"total_count": len(entries) + self.listed_beyond.get(run_id, 0), "jobs": entries}).encode(), Message()
        page = int(url.split("&page=")[1])
        newest_first = sorted(runs, key=lambda entry: (entry["created_at"], entry["id"]), reverse=True)
        first = (page - 1) * PAGE_SIZE
        last = page * PAGE_SIZE
        if "created=" in url and first >= SEARCH_RESULT_LIMIT:
            body = {"total_count": 0, "workflow_runs": []}
        else:
            reachable = newest_first[:SEARCH_RESULT_LIMIT] if "created=" in url else newest_first
            body = {"total_count": len(newest_first), "workflow_runs": reachable[first:last]}
        return json.dumps(body).encode(), Message()


def read(served, *names, jobs=None, pulls=None, first_commits=None, listed_beyond=None, commit_answers=None, seconds_per_call=0.0, seconds_left=1e9):
    """The read under a deadline `seconds_left` after the start, every request costing `seconds_per_call` on the clock."""
    clock = Clock()
    fetch = Runs(served, jobs or {}, listed_beyond or {}, first_commits or {}, pulls or {}, clock=clock, seconds_per_call=seconds_per_call, commit_answers=commit_answers or {})
    return read_fleet_ci_time(names or tuple(served), TODAY, "", fetch, DEFAULT_BRANCH, RunDeadline(seconds_left, clock)), fetch


def weekly(served, name="o/a"):
    reading, _ = read(served)
    return reading.rows[name]


def test_the_runs_of_a_commit_count_from_the_earliest_creation_to_the_latest_update():
    counted = weekly({"o/a": [run("x", created=0, updated=100), run("x", created=30, updated=500, event="push")]})
    assert counted == WeeklyCiTime(commits=1, median=timedelta(seconds=500), p90=timedelta(seconds=500), red=RedShare(0, 1), red_on_main=RedShare(0, 0), reruns=0, green_on_rerun=0)


def test_median_and_p90_are_the_nearest_rank_over_the_commit_walls():
    runs = [run(f"c{wall}", updated=wall) for wall in range(10, 110, 10)]
    counted = weekly({"o/a": runs})
    assert (counted.commits, counted.median.total_seconds(), counted.p90.total_seconds()) == (10, 50, 90)


def test_a_commit_with_a_run_in_progress_or_only_cancelled_runs_is_left_out():
    runs = [
        run("busy", status="in_progress", conclusion=None),
        run("busy", updated=900),
        run("gone", conclusion="cancelled"),
        run("mixed", conclusion="cancelled"),
        run("mixed", updated=70),
        run("kept", updated=40),
    ]
    counted = weekly({"o/a": runs})
    assert (counted.commits, counted.median.total_seconds()) == (2, 40)


def test_only_pull_request_and_push_runs_count():
    counted = weekly({"o/a": [run("x", event="schedule", updated=9000), run("y", updated=20)]})
    assert (counted.commits, counted.median.total_seconds()) == (1, 20)


@pytest.mark.parametrize("conclusion", ["failure", "timed_out"])
def test_a_commit_with_a_failed_or_timed_out_run_is_red_and_a_skipped_one_is_not(conclusion):
    counted = weekly({"o/a": [run("x"), run("x", conclusion=conclusion), run("y", conclusion="skipped"), run("z")]})
    assert (counted.commits, counted.red) == (3, RedShare(1, 3))


@pytest.mark.parametrize(
    ("runs", "reruns", "green"),
    [
        pytest.param([run("x")], 0, 0, id="a first attempt is no re-run"),
        pytest.param([run("x", attempt=2, conclusion="success")], 1, 1, id="a re-run that ends green"),
        pytest.param([run("x", attempt=3, conclusion="failure")], 1, 0, id="a re-run that ends red"),
        pytest.param([run("x", attempt=2, status="in_progress", conclusion=None)], 0, 0, id="a re-run still in progress is not counted"),
        pytest.param([run("x", attempt=2, event="schedule")], 0, 0, id="an event no commit counts is not counted"),
    ],
)
def test_re_runs_and_those_green_on_the_latest_attempt_count_over_the_finished_runs(runs, reruns, green):
    counted = weekly({"o/a": runs})
    assert (counted.reruns, counted.green_on_rerun) == (reruns, green)


@pytest.mark.parametrize("attempt", ["2", None, True, 1.5])
def test_a_run_attempt_that_is_not_an_integer_cannot_be_read(attempt):
    assert weekly({"o/a": [run("x", attempt=attempt)]}) == PartlyRead("cannot read CI time")


def test_a_repository_without_counted_commits_reads_zero_commits():
    assert weekly({"o/a": []}) == WeeklyCiTime(commits=0, median=None, p90=None, red=RedShare(0, 0), red_on_main=RedShare(0, 0), reruns=0, green_on_rerun=0)


def test_a_repository_with_many_pages_is_read_whole_within_the_call_cap():
    runs = [run(f"c{number}") for number in range(25 * 100 + 1)]
    reading, fetch = read({"o/a": runs})
    pages = runs_listing_calls(fetch)
    assert (reading.rows["o/a"].commits, len(pages)) == (2501, 26)


def test_the_calls_of_the_whole_report_are_capped_and_the_repository_it_stops_is_partly_read():
    served = {f"o/r{number}": [run(f"c{number}-{page}") for page in range(30 * 100 - 1)] for number in range(CALLS_PER_REPORT // 30 + 1)}
    served["o/r0"] = [run("only")]
    reading, fetch = read(served)
    assert (reading.calls, len(fetch.urls)) == (CALLS_PER_REPORT, CALLS_PER_REPORT)
    assert reading.rows[f"o/r{CALLS_PER_REPORT // 30}"] == PartlyRead(f"{29} pages read")
    assert table_cells("o/r0", reading)[-9:] == ("not sampled · call cap",) * 9


def test_a_run_without_a_head_branch_counts_in_neither_red_cell_of_the_default_branch_and_does_not_hide_the_repository():
    counted = weekly({"o/a": [run("x", event="push", branch=None, conclusion="failure"), run("y", event="push", branch=DEFAULT_BRANCH)]})
    assert (counted.commits, counted.red_on_main) == (2, RedShare(0, 1))


@pytest.mark.parametrize("failure", [OSError("down"), ValueError("not json")], ids=["request", "answer"])
def test_a_repository_that_cannot_be_read_is_partly_read_and_the_others_stay(failure):
    served = {"o/a": failure, "o/b": [run("x")]}
    reading, _ = read(served)
    assert (reading.rows["o/a"], reading.rows["o/b"].commits) == (PartlyRead("cannot read CI time"), 1)


@pytest.mark.parametrize(
    "body",
    [
        {"total_count": "many", "workflow_runs": []},
        {"total_count": 1},
        {"total_count": 1, "workflow_runs": ["not an object"]},
        {"total_count": 1, "workflow_runs": [{"event": "push"}]},
    ],
    ids=["total-not-integer", "runs-missing", "run-not-object", "run-missing-fields"],
)
def test_an_answer_of_the_wrong_shape_is_partly_read_and_the_others_stay(body):
    served = {"o/b": [run("x")]}

    def fetch(url, headers, unreadable):
        if "/o/a/" in url:
            return json.dumps(body).encode(), Message()
        return Runs(served)(url, headers, unreadable)

    reading = read_fleet_ci_time(("o/a", "o/b"), TODAY, "", fetch, DEFAULT_BRANCH, RunDeadline(1e9, Clock()))
    assert (reading.rows["o/a"], reading.rows["o/b"].commits) == (PartlyRead("cannot read CI time"), 1)


def test_a_run_without_its_moments_cannot_be_read():
    broken = {**run("x"), "created_at": None}
    assert weekly({"o/a": [broken]}) == PartlyRead("cannot read CI time")


@pytest.mark.parametrize(("seconds_from_start", "commits"), [(0, 1), (-1, 0)], ids=["at the window start", "a second before"])
def test_a_run_counts_from_midnight_seven_days_before_the_report_day(seconds_from_start, commits):
    """FLEET-105, FLEET-128: a run created at the window's start counts, one created a second earlier does not."""
    assert weekly({"o/a": [run("x", created=WINDOW_START_SECONDS + seconds_from_start)]}).commits == commits


def runs_listing_calls(fetch):
    return [url for url in fetch.urls if "/jobs?" not in url and "/pulls?" not in url]


def test_a_window_of_more_than_a_thousand_runs_is_counted_whole():
    """FLEET-128: a window of 1,235 runs is counted whole, past the 1,000 results a filtered listing returns."""
    runs = [run(f"c{number}", created=-number) for number in range(1235)]
    assert weekly({"o/a": runs}).commits == 1235


def test_a_run_that_a_new_run_pushes_onto_the_next_page_counts_once():
    """FLEET-129: a run listed on two pages counts once."""
    shifted = run("c99", created=-100, run_id=1, attempt=2)
    served = {"o/a": [run(f"c{number}", created=-number - 1) for number in range(99)] + [shifted] + [run(f"c{number}", created=-number - 1) for number in range(100, 150)]}
    listing = Runs(served)

    def fetch(url, headers, unreadable):
        answer = listing(url, headers, unreadable)
        if "&page=1" in url:
            served["o/a"].append(run("newest", created=1000))
            served["o/a"][served["o/a"].index(shifted)] = run("c99", created=-100, run_id=1, attempt=2, conclusion="failure")
        return answer

    reading = read_fleet_ci_time(("o/a",), TODAY, "", fetch, DEFAULT_BRANCH, RunDeadline(1e9, Clock()))
    counted = reading.rows["o/a"]
    assert (counted.commits, counted.reruns, counted.green_on_rerun, counted.red) == (150, 1, 0, RedShare(1, 150))


def test_the_read_stops_at_the_first_page_whose_oldest_run_predates_the_window():
    """FLEET-128: the runs before the window are not counted and no page past that one is read."""
    in_window = [run(f"in{number}", created=-number) for number in range(150)]
    older = [run(f"old{number}", created=WINDOW_START_SECONDS - 1 - number) for number in range(300)]
    reading, fetch = read({"o/a": in_window + older})
    assert (reading.rows["o/a"].commits, len(runs_listing_calls(fetch))) == (150, 2)


def test_a_page_of_runs_of_an_uncounted_event_older_than_the_window_stops_the_read():
    """FLEET-128: the oldest run of any event decides the stop."""
    in_window = [run(f"in{number}", created=-number) for number in range(30)]
    scheduled = [run(f"old{number}", created=WINDOW_START_SECONDS - 1 - number, event="schedule") for number in range(170)]
    reading, fetch = read({"o/a": in_window + scheduled})
    assert (reading.rows["o/a"].commits, len(runs_listing_calls(fetch))) == (30, 1)


def test_a_listing_that_ends_short_of_its_total_is_partly_read_and_the_report_is_not_complete():
    """FLEET-130: the pages read are named and `complete` is false."""
    page = {"total_count": 150, "workflow_runs": [run(f"c{number}", created=-number) for number in range(40)]}
    reading = read_fleet_ci_time(("o/a",), TODAY, "", lambda *_: (json.dumps(page).encode(), Message()), DEFAULT_BRANCH, RunDeadline(1e9, Clock()))
    assert reading.rows["o/a"] == PartlyRead("1 page read")
    assert json.loads(document(reading, datetime.combine(TODAY, time(1), UTC)))["complete"] is False


def test_an_uncounted_event_without_its_creation_moment_cannot_be_read():
    """FLEET-128: the stop reads every entry's `created_at`, whatever its event."""
    assert weekly({"o/a": [{**run("x", event="schedule"), "created_at": None}]}) == PartlyRead("cannot read CI time")


def test_a_request_that_failed_still_counts_as_a_call():
    reading, _ = read({"o/a": OSError("down")})
    assert reading.calls == 1


def test_the_red_share_splits_into_pull_request_commits_and_push_commits_on_main_each_over_its_own_population():
    runs = [
        run("pr-red", conclusion="failure"),
        run("pr-green"),
        run("main-red", event="push", branch=DEFAULT_BRANCH, conclusion="failure"),
        run("main-green", event="push", branch=DEFAULT_BRANCH),
        run("main-green-too", event="push", branch=DEFAULT_BRANCH),
        run("side-red", event="push", branch="feature", conclusion="failure"),
    ]
    counted = weekly({"o/a": runs})
    assert (counted.commits, counted.red, counted.red_on_main) == (6, RedShare(1, 2), RedShare(1, 3))


def test_a_pull_request_run_red_on_a_commit_whose_push_on_main_is_green_is_red_in_the_pull_request_share_only():
    counted = weekly({"o/a": [run("x", conclusion="failure"), run("x", event="push", branch=DEFAULT_BRANCH)]})
    assert (counted.red, counted.red_on_main) == (RedShare(1, 1), RedShare(0, 1))


def job(name, queued=0, ran=60, conclusion="success"):
    return {"name": name, "status": "completed", "conclusion": conclusion, **moments(queued, ran)}


def moments(queued, ran):
    stamp = lambda seconds: (START + timedelta(seconds=seconds)).isoformat()
    return {"created_at": stamp(0), "started_at": stamp(queued), "completed_at": stamp(queued + ran)}


def test_the_jobs_of_a_sample_of_commits_spread_over_the_window_give_the_queue_p90_and_the_jobs_above_twelve_minutes():
    """FLEET-137."""
    runs = [run(f"c{number}", created=number * 86400 // 10, run_id=number) for number in range(10)]
    jobs = {number: [job("tests", queued=number, ran=800), job("lint", queued=0, ran=30)] for number in range(10)}
    reading, fetch = read({"o/a": runs}, jobs=jobs)
    sampled = reading.jobs["o/a"]
    assert (sampled.commits, sampled.queue_p90.total_seconds(), [(name, wall.total_seconds()) for name, wall in sampled.over_limit]) == (10, 7, [("tests", 800)])
    assert [url.split("/runs/")[1].split("/jobs")[0] for url in fetch.urls if "/jobs?" in url] == [str(number) for number in range(10)]


def test_a_repository_without_runs_takes_no_share_of_the_calls_left_for_jobs():
    names = [f"o/r{number}" for number in range(61)]
    served = {"o/empty": [], **{name: [run(f"{name}-{number}", created=number, run_id=number) for number in range(30)] for name in names}}
    _, fetch = read(served)
    job_calls = [sum(f"/repos/{name}/" in url and "/jobs?" in url for url in fetch.urls) for name in names]
    assert job_calls[:10] == [(CALLS_PER_REPORT - len(served)) // len(names)] * 10


def test_the_deadline_stops_a_runs_read_and_the_repository_is_partly_read_with_the_pages_it_read():
    served = {"o/a": [run(f"c{number}", run_id=number) for number in range(5 * 100)], "o/b": [run("late")]}
    reading, fetch = read(served, seconds_per_call=4, seconds_left=10)
    assert reading.rows == {"o/a": PartlyRead("3 pages read"), "o/b": PartlyRead("0 pages read")}
    assert (reading.calls, len(fetch.urls)) == (3, 3)
    assert not json.loads(document(reading, START))["complete"]


def test_a_jobs_sample_the_deadline_stops_before_its_first_call_is_not_sampled_for_the_time_limit():
    reading, fetch = read({"o/a": [run("x", run_id=1)]}, seconds_per_call=5, seconds_left=5)
    assert (table_cells("o/a", reading)[-9:], reading.calls, len(fetch.urls)) == (("not sampled · time limit",) * 9, 1, 1)


def test_a_jobs_sample_the_deadline_stops_midway_shows_the_runs_it_read():
    runs = [run(f"c{number}", created=number, run_id=number) for number in range(30)]
    jobs = {number: [job("tests")] for number in range(30)}
    reading, fetch = read({"o/a": runs}, jobs=jobs, seconds_per_call=3, seconds_left=8)
    assert (reading.jobs["o/a"].commits, reading.calls, len(fetch.urls)) == (2, 3, 3)


def pull(number, merged, merge_sha=None, base=DEFAULT_BRANCH, opened=-10**6):
    """An entry of the closed pulls listing from branch `pr-<number>`, opened `opened` and merged `merged` seconds after
    START, or closed unmerged when that is None."""
    merged_at = None if merged is None else (START + timedelta(seconds=merged)).isoformat()
    return {"number": number, "created_at": (START + timedelta(seconds=opened)).isoformat(), "merged_at": merged_at, "merge_commit_sha": merge_sha, "base": {"ref": base}, "head": {"ref": f"pr-{number}"}}


def landing_cells(reading, name="o/a"):
    return table_cells(name, reading)[-4:]


def test_a_landing_costs_the_running_time_of_every_started_job_of_every_run_of_its_pull_request_and_its_push_run():
    """FLEET-152, FLEET-154, FLEET-155, FLEET-156, FLEET-157, FLEET-163: a red run and a cancelled run count, a job that never started does not."""
    runs = [
        run("a1", created=0, updated=200, conclusion="failure", branch="pr-7", run_id=1),
        run("a2", created=300, updated=400, conclusion="cancelled", branch="pr-7", run_id=2),
        run("m7", created=1000, updated=1100, event="push", branch=DEFAULT_BRANCH, run_id=3),
        run("b1", created=2000, updated=2100, branch="pr-8", run_id=4),
        run("m8", created=2600, updated=2700, event="push", branch=DEFAULT_BRANCH, run_id=5),
        run("elsewhere", created=100, updated=200, branch="pr-9", run_id=6),
        run("other base", created=100, updated=200, branch="pr-10", run_id=7),
        run("old", created=100, updated=200, branch="pr-11", run_id=8),
    ]
    never_started = {"name": "late", "conclusion": "cancelled", "created_at": START.isoformat(), "started_at": None, "completed_at": START.isoformat()}
    jobs = {
        1: [job("tests", ran=60, conclusion="failure"), job("lint", ran=120)],
        2: [job("tests", queued=5, ran=30, conclusion="cancelled"), never_started],
        3: [job("tests", ran=300)],
        4: [job("tests", ran=90)],
        5: [job("tests", ran=10)],
        7: [job("tests", ran=5000)],
        8: [job("tests", ran=5000)],
    }
    pulls = [pull(7, 1000, "m7"), pull(8, 2600, "m8"), pull(9, None), pull(10, 1500, "gone", base="release"), pull(11, -10**7, "old"), pull(12, 1200, "runless")]
    reading, _ = read({"o/a": runs}, jobs=jobs, pulls={"o/a": pulls}, first_commits={7: -200, 8: 1800})
    assert landing_cells(reading) == ("2", "5m05s", "2.5", "13m20s")


def test_a_landing_has_only_the_pull_request_runs_of_its_branch_from_its_opening_to_its_merge():
    """FLEET-160, FLEET-163: GitHub empties `pull_requests` of a merged pull request's runs, so its branch and lifetime match them; a push run of the branch and a run of an earlier pull request on that name are not its own."""
    runs = [
        run("early", created=100, run_id=1, branch="pr-7"),
        run("own", created=600, run_id=2, branch="pr-7"),
        run("pushed", created=650, run_id=3, event="push", branch="pr-7"),
        run("late", created=900, run_id=4, branch="pr-7"),
    ]
    jobs = {number: [job("tests", ran=60)] for number in (1, 2, 3, 4)}
    reading, _ = read({"o/a": runs}, jobs=jobs, pulls={"o/a": [pull(7, 800, opened=500)]})
    assert landing_cells(reading)[:3] == ("1", "1m00s", "1.0")


def test_a_landing_counts_the_jobs_of_every_attempt_of_a_run():
    """FLEET-153."""
    jobs = {(1, "latest"): [job("tests", ran=60)], (1, "all"): [job("tests", ran=60), job("tests", ran=120)]}
    reading, _ = read({"o/a": [run("a", branch="pr-7", run_id=1)]}, jobs=jobs, pulls={"o/a": [pull(7, 500)]})
    assert landing_cells(reading)[1] == "3m00s"


def test_at_most_ten_landings_are_sampled_spread_evenly():
    """FLEET-152."""
    runs = [run(f"p{number}", created=number * 100, branch=f"pr-{number}", run_id=number) for number in range(1, 15)]
    pulls = [pull(number, number * 100 + 50, f"m{number}") for number in range(1, 15)]
    _, fetch = read({"o/a": runs}, pulls={"o/a": pulls})
    asked = {int(url.split("/pulls/")[1].split("/commits")[0]) for url in fetch.urls if "/commits?" in url}
    assert len(asked) == 10
    assert {1, 14} <= asked


@pytest.mark.parametrize(
    ("jobs", "listed_beyond"),
    [({1: OSError("down")}, {}), ({1: [job("tests", ran=600)]}, {1: 1})],
    ids=["listing fails", "listing shorter than its total"],
)
def test_a_landing_whose_jobs_listing_cannot_be_read_is_left_out_and_the_others_stay(jobs, listed_beyond):
    """FLEET-154, FLEET-163."""
    runs = [run("a", created=0, branch="pr-7", run_id=1), run("b", created=100, branch="pr-8", run_id=2)]
    jobs = {**jobs, 2: [job("tests", ran=60)]}
    reading, _ = read({"o/a": runs}, jobs=jobs, listed_beyond=listed_beyond, pulls={"o/a": [pull(7, 500), pull(8, 600)]})
    assert landing_cells(reading)[:3] == ("1", "1m00s", "1.0")


@pytest.mark.parametrize(
    "answer",
    [OSError("down"), b"[]", json.dumps([{"commit": {"author": {"date": None}}}]).encode()],
    ids=["commits read fails", "no commit listed", "no author date"],
)
def test_a_landing_whose_first_commit_cannot_be_read_is_left_out_and_the_others_stay(answer):
    """FLEET-154, FLEET-163."""
    runs = [run("a", created=0, branch="pr-7", run_id=1), run("b", created=100, branch="pr-8", run_id=2)]
    jobs = {1: [job("tests", ran=600)], 2: [job("tests", ran=60)]}
    reading, _ = read({"o/a": runs}, jobs=jobs, commit_answers={7: answer}, pulls={"o/a": [pull(7, 500), pull(8, 600)]})
    assert landing_cells(reading)[:3] == ("1", "1m00s", "1.0")


def test_a_repository_none_of_whose_landings_jobs_can_be_read_shows_cannot_read_jobs():
    """FLEET-158."""
    reading, _ = read({"o/a": [run("a", branch="pr-7", run_id=1)]}, jobs={1: OSError("down")}, pulls={"o/a": [pull(7, 500)]})
    assert landing_cells(reading) == ("cannot read jobs", "—", "—", "—")


def test_a_repository_without_a_merged_pull_request_shows_dashes_for_its_landings():
    """FLEET-158."""
    reading, _ = read({"o/a": [run("a", run_id=1)]}, pulls={"o/a": [pull(7, None)]})
    assert landing_cells(reading) == ("—",) * 4


@pytest.mark.parametrize(
    "entry",
    [{}, {**pull(7, 500), "created_at": None}],
    ids=["entry lacks its fields", "pull request has no opening"],
)
def test_a_repository_whose_pulls_listing_holds_an_unreadable_entry_shows_cannot_read_jobs(entry):
    """FLEET-158."""
    reading, _ = read({"o/a": [run("a", branch="pr-7", run_id=1)]}, pulls={"o/a": [entry]})
    assert landing_cells(reading) == ("cannot read jobs", "—", "—", "—")


@pytest.mark.parametrize("failure", [OSError("down"), ValueError("bad")], ids=["request", "answer"])
def test_a_repository_whose_landings_cannot_be_read_shows_cannot_read_jobs(failure):
    """FLEET-158."""
    reading, _ = read({"o/a": [run("a", branch="pr-7", run_id=1)]}, pulls={"o/a": failure})
    assert landing_cells(reading) == ("cannot read jobs", "—", "—", "—")


def test_the_landings_of_the_repositories_the_call_cap_leaves_nothing_for_are_not_sampled_and_the_cap_holds():
    """FLEET-154, FLEET-159."""
    names = [f"o/r{number}" for number in range(61)]
    served = {name: [run(f"{name}-{number}", created=number, run_id=number, branch="pr-1") for number in range(30)] for name in names}
    pulls = {name: [pull(1, 10, "x")] for name in names}
    reading, fetch = read(served, pulls=pulls)
    assert (landing_cells(reading, names[-1]), reading.calls, len(fetch.urls)) == (("not sampled · call cap",) * 4, CALLS_PER_REPORT, CALLS_PER_REPORT)


def test_a_landing_sample_the_deadline_stops_before_its_first_call_is_not_sampled_for_the_time_limit():
    """FLEET-159."""
    reading, fetch = read({"o/a": [run("a", branch="pr-7", run_id=1)]}, pulls={"o/a": [pull(7, 500)]}, seconds_per_call=5, seconds_left=10)
    assert (landing_cells(reading), len(fetch.urls)) == (("not sampled · time limit",) * 4, 2)


def test_the_requests_of_two_landings_are_in_flight_together():
    """FLEET-162: each jobs read waits for the other's, which only meets when they overlap."""
    meeting = threading.Barrier(2, timeout=10)
    clock = Clock()
    runs = [run("a", created=0, branch="pr-7", run_id=1), run("b", created=100, branch="pr-8", run_id=2)]
    answers = Runs({"o/a": runs}, {1: [job("tests", ran=60)], 2: [job("tests", ran=60)]}, {}, {}, {"o/a": [pull(7, 500), pull(8, 600)]}, clock=clock)

    def fetch(url, headers, unreadable):
        if "filter=all" in url:
            meeting.wait()
        return answers(url, headers, unreadable)

    reading = read_fleet_ci_time(("o/a",), TODAY, "", fetch, DEFAULT_BRANCH, RunDeadline(1e9, clock))
    assert landing_cells(reading)[:3] == ("2", "1m00s", "1.0")


def jobs_read(fetch):
    return [int(url.split("/runs/")[1].split("/jobs")[0]) for url in fetch.urls if "/jobs?" in url]


def test_the_jobs_of_the_run_of_a_commit_that_ended_last_are_read():
    """FLEET-137: the commit's earlier run is not read."""
    runs = [run("x", created=0, updated=100, run_id=1), run("x", created=10, updated=500, run_id=2, event="push"), run("x", created=20, updated=300, run_id=3, workflow_id=2)]
    _, fetch = read({"o/a": runs}, jobs={2: [job("tests")]})
    assert jobs_read(fetch) == [2]


def test_the_waiting_of_a_commit_of_several_runs_is_the_wall_from_its_earliest_creation_to_its_latest_update_less_the_chain():
    """FLEET-139: the commit's wall is 500 seconds, not the 400 of the run that ended last."""
    runs = [run("x", created=0, updated=300, run_id=1), run("x", created=100, updated=500, run_id=2, event="push")]
    reading, _ = read({"o/a": runs}, jobs={2: [job("tests", ran=200)]})
    assert (reading.jobs["o/a"].chain, reading.jobs["o/a"].waiting) == (timedelta(seconds=200), timedelta(seconds=300))


def test_a_commit_with_a_re_run_is_not_sampled():
    """FLEET-137: a re-run's gap is a person's, so the commit counts in the median and is read for no chain."""
    runs = [run("rerun", attempt=2, run_id=1), run("first", run_id=2)]
    reading, fetch = read({"o/a": runs}, jobs={1: [job("tests")], 2: [job("tests")]})
    assert (reading.rows["o/a"].commits, jobs_read(fetch)) == (2, [2])


def test_at_most_the_commits_per_repository_are_sampled_for_their_jobs():
    """FLEET-137."""
    runs = [run(f"c{number}", created=number, run_id=number) for number in range(30)]
    reading, fetch = read({"o/a": runs}, jobs={number: [job("tests")] for number in range(30)})
    assert (reading.rows["o/a"].commits, reading.jobs["o/a"].commits, len(jobs_read(fetch))) == (30, COMMITS_PER_REPOSITORY, COMMITS_PER_REPOSITORY)


def test_the_sampled_commits_are_spread_over_the_creation_of_each_commit_s_earliest_run():
    """FLEET-137: a commit whose last-ended run was created late still sits where its first run was created."""
    count = 2 * COMMITS_PER_REPOSITORY
    runs = []
    for number in range(count):
        runs += [run(f"c{number}", created=10 * number, updated=10 * number + 60, run_id=number), run(f"c{number}", created=10000 - number, updated=20000 - number, run_id=1000 + number, event="push")]
    _, fetch = read({"o/a": runs}, jobs={number: [job("tests")] for number in (*range(count), *range(1000, 1000 + count))})
    sampled_ids = jobs_read(fetch)
    assert (len(sampled_ids), sampled_ids == sorted(sampled_ids), 1000 + count - 1 in sampled_ids) == (COMMITS_PER_REPOSITORY, True, True)


def with_a_cancelled(**cancelled):
    """A commit whose cancelled run is described by `cancelled` beside one that succeeded, and a newer run of the same
    workflow on the same branch created at second 50."""
    return [run("old", conclusion="cancelled", **{"created": 0, "updated": 100, **cancelled}), run("old", created=0, updated=100, workflow_id=9), run("new", created=50, updated=140)]


@pytest.mark.parametrize(
    ("runs", "commits"),
    [
        pytest.param(with_a_cancelled(), 1, id="cancelled with a newer run of its workflow and branch created before its end"),
        pytest.param([run("new", created=101, updated=140), *with_a_cancelled()[:2]], 2, id="the newer run created after the end"),
        pytest.param([*with_a_cancelled()[:2], run("new", created=50, updated=140, workflow_id=2)], 2, id="the newer run of another workflow"),
        pytest.param([*with_a_cancelled()[:2], run("new", created=50, updated=140, branch="other")], 2, id="the newer run on another branch"),
        pytest.param([*with_a_cancelled(created=50)[:2], run("new", created=50, updated=140)], 2, id="the other run created at the same moment"),
        pytest.param([*with_a_cancelled()[:2], run("new", created=100, updated=140)], 2, id="the newer run created at the very second the cancelled run ended"),
        pytest.param([run("old", created=0, updated=100), run("old", created=0, updated=100, workflow_id=9), run("new", created=50, updated=140)], 2, id="a succeeded run overlapped by a newer run of its workflow and branch"),
    ],
)
def test_a_commit_is_left_out_when_a_newer_run_of_the_same_workflow_and_branch_superseded_its_cancelled_run(runs, commits):
    """FLEET-141: superseded commits leave the count; a run cancelled any other way keeps its commit counted."""
    assert weekly({"o/a": runs}).commits == commits


def test_the_median_of_the_document_leaves_the_superseded_commits_out():
    """FLEET-106, FLEET-141: the median is over the counted commits, and the keys and schema stay."""
    reading, _ = read({"o/a": with_a_cancelled() + [run("slow", created=0, updated=900, workflow_id=3)]})
    row = json.loads(document(reading, START))["repositories"][0]
    assert (row["commits_sampled"], row["median_seconds"], list(row)) == (2, 90, ["name", "median_seconds", "commits_sampled", "measured", "breach"])


def sampled(chain=None, commits=20):
    """A reading of the jobs with a chain of `chain` seconds, or none."""
    return JobTime(commits, None if chain is None else timedelta(seconds=chain), None if chain is None else timedelta(seconds=1), timedelta(seconds=5), ())


@pytest.mark.parametrize(
    ("median", "jobs", "breach"),
    [
        pytest.param(600, sampled(600), "none", id="a median of exactly ten minutes"),
        pytest.param(400, sampled(700), "none", id="a median below the limit whatever the chain"),
        pytest.param(601, sampled(600), "waiting", id="a median above the limit and a chain of exactly ten minutes"),
        pytest.param(900, sampled(601), "chain", id="a median above the limit and a longer chain"),
        pytest.param(900, sampled(), "—", id="a median above the limit without a chain"),
        pytest.param(900, None, "—", id="a median above the limit without a sample"),
        pytest.param(600, None, "none", id="a median at the limit without a sample"),
        pytest.param(900, JobsUnread("cannot read jobs"), "—", id="a median above the limit whose jobs cannot be read"),
        pytest.param(900, JobsCut("not sampled · call cap"), "—", id="a median above the limit whose jobs the call cap left"),
        pytest.param(900, JobsCut("not sampled · time limit"), "—", id="a median above the limit whose jobs the deadline left"),
    ],
)
def test_the_breach_cell_names_who_acts_on_a_median_above_ten_minutes(median, jobs, breach):
    """FLEET-140."""
    fleet = FleetCiTime(WINDOW_START, {"o/a": counted_week(median)}, {} if jobs is None else {"o/a": jobs}, {}, 0)
    assert dict(zip(COLUMNS, table_cells("o/a", fleet), strict=True))["Breach"] == breach


def counted_week(seconds: int, commits: int = 12) -> WeeklyCiTime:
    wall = timedelta(seconds=seconds)
    return WeeklyCiTime(commits, wall, wall, RedShare(0, 0), RedShare(0, 0), 0, 0)


def quiet_week() -> WeeklyCiTime:
    return WeeklyCiTime(0, None, None, RedShare(0, 0), RedShare(0, 0), 0, 0)


def written_text(rows: dict[str, WeeklyCiTime | PartlyRead]) -> str:
    return document(FleetCiTime(datetime(2026, 11, 14, tzinfo=UTC), rows, {}, {}, 0), datetime(2026, 11, 21, 5, 17, 42, tzinfo=UTC))


def written(rows: dict[str, WeeklyCiTime | PartlyRead]) -> dict:
    return json.loads(written_text(rows))


@pytest.mark.parametrize(
    ("reading", "expected"),
    [
        (counted_week(660), {"median_seconds": 660, "commits_sampled": 12, "measured": True, "breach": True}),
        (counted_week(600), {"median_seconds": 600, "commits_sampled": 12, "measured": True, "breach": False}),
        (counted_week(599), {"median_seconds": 599, "commits_sampled": 12, "measured": True, "breach": False}),
        (counted_week(601, commits=1), {"median_seconds": 601, "commits_sampled": 1, "measured": True, "breach": True}),
        (PartlyRead("29 pages read"), {"median_seconds": 0, "commits_sampled": 0, "measured": False, "breach": False}),
        (PartlyRead("cannot read CI time"), {"median_seconds": 0, "commits_sampled": 0, "measured": False, "breach": False}),
        (quiet_week(), {"median_seconds": 0, "commits_sampled": 0, "measured": False, "breach": False}),
    ],
    ids=["above the limit", "exactly the limit", "below the limit", "one counted commit", "cut by the cap", "unreadable", "no counted commit"],
)
def test_a_repository_is_a_row_of_numbers_and_breaches_only_above_ten_minutes(reading, expected):
    """FLEET-107: a measured repository carries its median and commits and breaches when the median is strictly above
    600 seconds; one the cap or a failed read left unmeasured, or with no counted commit, is 0, 0, false, false."""
    assert written({"o/a": reading})["repositories"] == [{"name": "o/a", **expected}]


def test_the_document_holds_the_agreed_keys_in_order_and_flat_values_only():
    """FLEET-106: schema 1, the window as RFC 3339 UTC instants ending at the generation moment, the limit, the
    completeness and one row per repository in the order of the report; nothing nested, no reason text."""
    rows = {"o/a": counted_week(660), "o/b": PartlyRead("cannot read CI time"), "o/c": counted_week(30)}
    text = written_text(rows)
    parsed = json.loads(text)
    assert list(parsed) == ["schema", "generated_at", "window_start", "window_end", "limit_seconds", "complete", "repositories"]
    assert (parsed["schema"], parsed["limit_seconds"]) == (1, 600)
    assert (parsed["generated_at"], parsed["window_end"], parsed["window_start"]) == ("2026-11-21T05:17:42Z", "2026-11-21T05:17:42Z", "2026-11-14T00:00:00Z")
    assert [list(entry) for entry in parsed["repositories"]] == [["name", "median_seconds", "commits_sampled", "measured", "breach"]] * 3
    assert [entry["name"] for entry in parsed["repositories"]] == ["o/a", "o/b", "o/c"]
    assert all(isinstance(value, str | int | bool) for entry in parsed["repositories"] for value in entry.values())
    assert text.endswith("}\n")
    assert "cannot read" not in text


@pytest.mark.parametrize(
    ("rows", "complete"),
    [
        ({"o/a": counted_week(30), "o/b": quiet_week()}, True),
        ({"o/a": counted_week(30), "o/b": PartlyRead("29 pages read")}, False),
        ({"o/a": counted_week(30), "o/b": PartlyRead("cannot read CI time")}, False),
    ],
    ids=["a quiet repository", "cut by the cap", "unreadable"],
)
def test_the_document_is_complete_unless_a_repository_is_partly_read(rows, complete):
    """FLEET-108: `complete` is false when any repository's CI time was cut by the cap or could not be read; zero counted
    commits leave it true."""
    assert written(rows)["complete"] is complete


@pytest.mark.parametrize("zone", [UTC, timezone(timedelta(hours=-10)), timezone(timedelta(hours=13))], ids=["UTC", "ten hours behind", "thirteen hours ahead"])
def test_the_document_window_starts_where_the_runs_count_starts_whatever_the_clock_zone(zone):
    """FLEET-106: `window_start` is the instant from which a run counts, taken from the report's day and not from the
    instant or the zone the document is made in."""
    reading, _ = read({"o/a": []})
    edge = datetime.fromisoformat(json.loads(document(reading, datetime.combine(TODAY, time(0, 30), zone)))["window_start"])
    seconds = int((edge - START).total_seconds())
    assert (weekly({"o/a": [run("at", created=seconds)]}).commits, weekly({"o/a": [run("before", created=seconds - 1)]}).commits) == (1, 0)
