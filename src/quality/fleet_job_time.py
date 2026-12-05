"""The jobs of the last-ended runs of a sample of a repository's commits: the median chain of jobs waiting on each other
and the median wait that is left of the commit's wall, the 90th percentile of the time a job waited for a runner, counted
apart from its running time, and every job whose running time is above twelve minutes at the 90th percentile; and the
jobs of every run of a sample of its landings: the minutes a landing costs, its runs and the wait from first commit to merge."""

import json
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from email.message import Message
from itertools import accumulate, takewhile

from quality import ci_time, output
from quality.deadline import RunDeadline
from quality.report import CannotJudge

COMMITS_PER_REPOSITORY = 10
JOBS_URL = "https://api.github.com/repos/{name}/actions/runs/{run_id}/jobs?filter={attempts}&per_page=100"
FIRST_COMMIT_URL = "https://api.github.com/repos/{name}/pulls/{number}/commits?per_page=1"
LATEST, ALL = "latest", "all"
JOB_LIMIT = timedelta(minutes=12)
NOT_RAN = frozenset({"skipped", "cancelled"})
FEWEST_SAMPLES_PER_JOB = 5
QUEUE, JOB, MEDIAN = 90, 90, 50
UNREADABLE = "cannot read jobs"
CUT_BY_CAP = "not sampled · call cap"
CUT_BY_TIME = "not sampled · time limit"
DASH = "—"

JobsFetch = Callable[[str, Mapping[str, str], Callable[[Exception], CannotJudge]], tuple[bytes, Message]]


@dataclass(frozen=True)
class CommitToSample:
    """A counted commit of a repository's last seven days that has only first attempts: the run that ended last, the
    moment the commit's first run was created and the commit's wall."""

    run_id: int
    created: datetime
    wall: timedelta


@dataclass(frozen=True)
class Landing:
    """A pull request merged in the report's window: its number, the runs of its pull request and its merge commit's push
    run, the moment its first run was created and the moment it merged."""

    number: int
    run_ids: tuple[int, ...]
    created: datetime
    merged: datetime

    @property
    def calls(self) -> int:
        """The requests reading it takes: its first commit and the jobs of each run."""
        return len(self.run_ids) + 1


@dataclass(frozen=True)
class LandingTime:
    """What the sampled landings come to: the mean running time of every started job of all their runs,
    the mean number of those runs and the median from the first commit of the pull request to its merge,
    over `landings` landings."""

    minutes: timedelta
    runs: float
    wait: timedelta
    landings: int


@dataclass(frozen=True)
class JobTime:
    """What the sampled commits' jobs come to: how many commits were sampled, the medians over those whose run gave a
    chain (None without one) and the commit's wall less it, the queue p90 (None without a job that ran) and the jobs
    above the limit at their p90, the slowest first."""

    commits: int
    chain: timedelta | None
    waiting: timedelta | None
    queue_p90: timedelta | None
    over_limit: tuple[tuple[str, timedelta], ...]


@dataclass(frozen=True)
class _ListedJob:
    """One entry of a run's jobs listing, read as `ci_time.measure` takes it: the listing holds the newest attempt of a
    finished run."""

    name: str
    conclusion: str | None
    created_at: datetime | None
    started_at: datetime | None
    completed_at: datetime | None
    run_attempt: int = 1
    status: str = ci_time.COMPLETED


@dataclass(frozen=True)
class JobsUnread:
    """A repository none of whose jobs listings could be read."""

    reason: str


@dataclass(frozen=True)
class JobsCut:
    """A repository with runs whose jobs the report's call cap or deadline kept from a sample."""

    reason: str


def sample_size(commits_available: int, budget: int, repositories: int) -> int:
    """How many commits one of `repositories` reads: an even share of the `budget`, at most COMMITS_PER_REPOSITORY."""
    return min(commits_available, COMMITS_PER_REPOSITORY, budget // max(repositories, 1))


def evenly[Sampled: (CommitToSample, Landing)](commits: Sequence[Sampled], size: int) -> list[Sampled]:
    """`size` of the commits or landings spread evenly over their creation order."""
    ordered = sorted(commits, key=lambda commit: commit.created)
    return [ordered[(2 * position + 1) * len(ordered) // (2 * size)] for position in range(size)]


def read_job_time(
    name: str, commits: Sequence[CommitToSample], headers: Mapping[str, str], fetch: JobsFetch, deadline: RunDeadline
) -> tuple[JobTime | JobsUnread | JobsCut, int]:
    """The sample's job numbers over the commits whose listing was read before the deadline and the calls it made; a commit whose listing
    cannot be read is left out, no listing read is JobsUnread, and a deadline spent before the first call is JobsCut."""
    queues: list[timedelta] = []
    durations: dict[str, list[timedelta]] = defaultdict(list)
    chains: list[timedelta] = []
    waits: list[timedelta] = []
    calls = read = 0
    for commit in commits:
        if deadline.left() <= 0:
            break
        calls += 1
        try:
            body, _ = fetch(JOBS_URL.format(name=name, run_id=commit.run_id, attempts=LATEST), headers, _unreadable)
            listed, timed = _listed_jobs(body)
        except CannotJudge:
            continue
        read += 1
        for job_name, queued, ran in timed:
            queues.append(queued)
            durations[job_name].append(ran)
        measured = ci_time.measure(listed)
        if measured is not None and measured.chain_running is not None:
            chains.append(measured.chain_running)
            waits.append(commit.wall - measured.chain_running)
    if not calls:
        return JobsCut(CUT_BY_TIME), calls
    if not read:
        return JobsUnread(UNREADABLE), calls
    return JobTime(read, _at_percent(chains, MEDIAN), _at_percent(waits, MEDIAN), _at_percent(queues, QUEUE), _over_limit(durations)), calls


def fitting_landings(candidates: Mapping[str, Sequence[Landing]], budget: int) -> dict[str, list[Landing]]:
    """The landings to read within `budget` calls: the same number of them, spread evenly, from every repository that has
    landings, the most of at most ten that all fit; when not even one each fits, one each from the cheapest repositories."""
    for size in range(COMMITS_PER_REPOSITORY, 0, -1):
        sample = {name: evenly(landings, min(size, len(landings))) for name, landings in candidates.items()}
        if sum(landing.calls for landings in sample.values() for landing in landings) <= budget:
            return sample
    cheapest = sorted(((evenly(landings, 1)[0], name) for name, landings in candidates.items()), key=lambda pair: (pair[0].calls, pair[1]))
    costs = accumulate(landing.calls for landing, _ in cheapest)
    fitting = takewhile(lambda pair: pair[1] <= budget, zip(cheapest, costs, strict=True))
    return {name: [landing] for (landing, name), _ in fitting}


def read_landing(name: str, landing: Landing, headers: Mapping[str, str], fetch: JobsFetch, deadline: RunDeadline) -> LandingTime | JobsUnread | JobsCut:
    """What one landing costs: the running time of all its runs' jobs, those runs and the wait from its first commit to
    its merge; JobsCut when the deadline is spent before its first call and JobsUnread when a listing cannot be read."""
    if deadline.left() <= 0:
        return JobsCut(CUT_BY_TIME)
    try:
        first_commit = _first_commit(fetch(FIRST_COMMIT_URL.format(name=name, number=landing.number), headers, _unreadable)[0])
        running = [_running(fetch(JOBS_URL.format(name=name, run_id=run_id, attempts=ALL), headers, _unreadable)[0]) for run_id in landing.run_ids]
    except CannotJudge:
        return JobsUnread(UNREADABLE)
    return LandingTime(sum(running, timedelta()), float(len(landing.run_ids)), landing.merged - first_commit, 1)


def landing_time(readings: Sequence[LandingTime | JobsUnread | JobsCut]) -> LandingTime | JobsUnread | JobsCut:
    """The means and the median over the landings read; with none read, JobsCut when the deadline cut one, else JobsUnread."""
    read = [reading for reading in readings if isinstance(reading, LandingTime)]
    if not read:
        return next((reading for reading in readings if isinstance(reading, JobsCut)), JobsUnread(UNREADABLE))
    return LandingTime(sum((reading.minutes for reading in read), timedelta()) / len(read), sum(reading.runs for reading in read) / len(read), ci_time.nearest_rank([reading.wait for reading in read], MEDIAN), sum(reading.landings for reading in read))


def landing_cells(reading: LandingTime | JobsUnread | JobsCut | None) -> tuple[str, str, str, str]:
    """The landings read, their minutes, runs and wait under their columns; a repository without a landing shows dashes
    and one the call cap or the deadline left unsampled says so."""
    if isinstance(reading, JobsCut):
        return (reading.reason,) * 4
    if isinstance(reading, JobsUnread):
        return (reading.reason, DASH, DASH, DASH)
    if reading is None:
        return (DASH,) * 4
    return (str(reading.landings), _duration(reading.minutes), f"{reading.runs:.1f}", _duration(reading.wait))


def table_cells(reading: JobTime | JobsUnread | JobsCut | None) -> tuple[str, str, str, str, str]:
    """The sample size, the chain, the waiting, the queue p90 and the jobs above the limit under their columns; a
    repository without commits shows dashes and one the call cap or the deadline left unsampled says so."""
    if isinstance(reading, JobsCut):
        return (reading.reason,) * 5
    if isinstance(reading, JobsUnread):
        return (reading.reason, *[DASH] * 4)
    if reading is None:
        return (DASH,) * 5
    over = ", ".join(f"{name} {output.format_duration(wall.total_seconds())}" for name, wall in reading.over_limit)
    return (str(reading.commits), _duration(reading.chain), _duration(reading.waiting), _duration(reading.queue_p90), over or "none")


def _unreadable(error: Exception) -> CannotJudge:
    return CannotJudge(UNREADABLE)


def _duration(wall: timedelta | None) -> str:
    return DASH if wall is None else output.format_duration(wall.total_seconds())


def _at_percent(walls: list[timedelta], percent: int) -> timedelta | None:
    return ci_time.nearest_rank(walls, percent) if walls else None


def _listed_jobs(body: bytes) -> tuple[list[_ListedJob], list[tuple[str, timedelta, timedelta]]]:
    """Each entry of the listing, and apart from it each job that ran as its name, the time it waited and the time it ran;
    anything else is unreadable."""
    try:
        listed, timed = [], []
        page = json.loads(body)
        entries = page["jobs"]
        if page.get("total_count", 0) > len(entries):
            raise _unreadable(ValueError(page["total_count"]))
        for entry in entries:
            created, started, completed = (ci_time.parsed_moment(entry.get(key)) for key in ("created_at", "started_at", "completed_at"))
            if not isinstance(entry["name"], str):
                raise _unreadable(ValueError(entry))
            listed.append(_ListedJob(entry["name"], entry["conclusion"], created, started, completed))
            if entry["conclusion"] in NOT_RAN:
                continue
            if created is None or started is None or completed is None:
                raise _unreadable(ValueError(entry))
            timed.append((entry["name"], started - created, completed - started))
        return listed, timed
    except (ValueError, KeyError, TypeError, RecursionError) as error:
        raise _unreadable(error) from error


def _running(body: bytes) -> timedelta:
    """The running time of every job of a listing that started, a cancelled one included."""
    return sum((job.completed_at - job.started_at for job in _listed_jobs(body)[0] if job.started_at and job.completed_at), timedelta())


def _first_commit(body: bytes) -> datetime:
    """The moment the oldest commit of a pull request was authored; anything else is unreadable."""
    try:
        authored = ci_time.parsed_moment(json.loads(body)[0]["commit"]["author"]["date"])
    except (ValueError, KeyError, IndexError, TypeError, RecursionError) as error:
        raise _unreadable(error) from error
    if authored is None:
        raise _unreadable(ValueError(body))
    return authored


def _over_limit(durations: Mapping[str, list[timedelta]]) -> tuple[tuple[str, timedelta], ...]:
    at_p90 = {name: ci_time.nearest_rank(walls, JOB) for name, walls in durations.items() if len(walls) >= FEWEST_SAMPLES_PER_JOB}
    return tuple(sorted(((name, wall) for name, wall in at_p90.items() if wall > JOB_LIMIT), key=lambda pair: (-pair[1], pair[0])))
