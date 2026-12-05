"""The weekly CI time of the fleet's repositories: each one's workflow runs of the last seven days read from GitHub,
grouped by head commit, and the commits' median, p90 and red shares, then the jobs of a sample of those commits and the
cost of a sample of the pull requests merged in the window."""

import json
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from email.message import Message
from enum import StrEnum
from pathlib import Path

from quality import ci_time, fleet_job_time, output
from quality.deadline import RunDeadline
from quality.report import CannotJudge

WINDOW_DAYS = 7
PAGE_SIZE = 100
CALLS_PER_REPORT = 600
RUNS_URL = "https://api.github.com/repos/{name}/actions/runs?per_page={size}&page={page}"
PULLS_URL = "https://api.github.com/repos/{name}/pulls?state=closed&sort=updated&direction=desc&per_page=100"
PULL_REQUEST, PUSH = "pull_request", "push"
COUNTED_EVENTS = frozenset({PULL_REQUEST, PUSH})
RED_CONCLUSIONS = frozenset({"failure", "timed_out"})
CANCELLED, SUCCESS = "cancelled", "success"
UNREADABLE = "cannot read CI time"
MEDIAN, P90 = 50, 90
LANDING_WORKERS = 6
COLUMNS = (
    "Repo", "Commits", "Median", "p90", "Breach", "Red", "Red on main", "Re-runs", "Green on re-run", "Jobs sampled", "Chain", "Waiting", "Queue p90", "Over 12 min",
    "Landings sampled", "Minutes per landing", "Runs per landing", "Landing wait",
)
PARTLY_READ = "partly read"
DASH = "—"
LIMIT = timedelta(minutes=10)
DOCUMENT_SCHEMA = 1
DOCUMENT_PATH = Path("site") / "fleet-ci-time.json"


class Breach(StrEnum):
    """What keeps a median above LIMIT: the chain of jobs, or the waiting for runners; a dash is a breach without a chain
    to attribute it by."""

    NONE = "none"
    CHAIN = "chain"
    WAITING = "waiting"
    UNATTRIBUTED = DASH


RunsFetch = Callable[[str, Mapping[str, str], Callable[[Exception], CannotJudge]], tuple[bytes, Message]]


@dataclass(frozen=True)
class RedShare:
    """The commits of one population that are red, of all those the population counted."""

    red: int
    of: int

    def cell(self) -> str:
        return f"{round(100 * self.red / self.of)} % ({self.red} of {self.of})" if self.of else DASH


@dataclass(frozen=True)
class WeeklyCiTime:
    """What a repository's counted commits come to; the walls are None when no commit was counted. `red` is over the
    commits with a pull_request run, `red_on_main` over those with a push run on the default branch. `reruns` counts the
    finished runs whose `run_attempt` is above 1, `green_on_rerun` those among them whose latest attempt succeeded."""

    commits: int
    median: timedelta | None
    p90: timedelta | None
    red: RedShare
    red_on_main: RedShare
    reruns: int
    green_on_rerun: int


@dataclass(frozen=True)
class PartlyRead:
    """A repository whose runs a cap, the deadline or a failed read kept from a number."""

    reason: str


@dataclass(frozen=True)
class FleetCiTime:
    """One entry per repository, the calls the whole read made and the instant from which a run counts."""

    window_start: datetime
    rows: dict[str, WeeklyCiTime | PartlyRead]
    jobs: dict[str, fleet_job_time.JobTime | fleet_job_time.JobsUnread | fleet_job_time.JobsCut]
    landings: dict[str, fleet_job_time.LandingTime | fleet_job_time.JobsUnread | fleet_job_time.JobsCut | None]
    calls: int


@dataclass(frozen=True)
class _Run:
    run_id: int
    workflow_id: int
    sha: str
    event: str
    branch: str
    created: datetime
    updated: datetime
    finished: bool
    conclusion: str | None
    attempt: int


def api_headers(token: str) -> dict[str, str]:
    """GitHub's API headers; the token goes to the API only, never to git, and a local run reads anonymously."""
    return {"Accept": "application/vnd.github+json", **({"Authorization": f"Bearer {token}"} if token else {})}


def read_fleet_ci_time(
    names: tuple[str, ...], today: date, token: str, fetch: RunsFetch, default_branch: str, deadline: RunDeadline
) -> FleetCiTime:
    """Each repository's weekly CI time, read page by page within the report's call cap and deadline, then the jobs of
    a sample of each one's commits within what both leave."""
    window_start = datetime.combine(today - timedelta(days=WINDOW_DAYS), time.min, UTC)
    headers = api_headers(token)
    rows: dict[str, WeeklyCiTime | PartlyRead] = {}
    sampled: dict[str, list[fleet_job_time.CommitToSample]] = {}
    window_runs: dict[str, list[_Run]] = {}
    calls = 0
    for name in names:
        rows[name], sampled[name], window_runs[name], used = _read_repository(name, window_start, headers, fetch, default_branch, CALLS_PER_REPORT - calls, deadline)
        calls += used
    jobs = {}
    share = sum(bool(runs) for runs in sampled.values())
    for name, runs in sampled.items():
        size = fleet_job_time.sample_size(len(runs), CALLS_PER_REPORT - calls, share)
        if size:
            jobs[name], used = fleet_job_time.read_job_time(name, fleet_job_time.evenly(runs, size), headers, fetch, deadline)
            calls += used
        elif runs:
            jobs[name] = fleet_job_time.JobsCut(fleet_job_time.CUT_BY_CAP)
        share -= bool(runs)
    landings, used = _read_landings(window_runs, window_start, headers, fetch, default_branch, CALLS_PER_REPORT - calls, deadline)
    calls += used
    return FleetCiTime(window_start, rows, jobs, landings, calls)


def table_cells(name: str, fleet: FleetCiTime) -> tuple[str, ...]:
    """The cells of the repository's row under COLUMNS."""
    reading = fleet.rows[name]
    if isinstance(reading, PartlyRead):
        return (name, f"{PARTLY_READ}{output.SEPARATOR}{reading.reason}", *[DASH] * (len(COLUMNS) - 2))
    if reading.median is None or reading.p90 is None:
        return (name, "0", *[DASH] * (len(COLUMNS) - 2))
    jobs = fleet.jobs.get(name)
    walls = (str(reading.commits), _duration(reading.median), _duration(reading.p90), _breach(reading.median, jobs), reading.red.cell(), reading.red_on_main.cell(), str(reading.reruns), str(reading.green_on_rerun))
    return (name, *walls, *fleet_job_time.table_cells(jobs), *fleet_job_time.landing_cells(fleet.landings.get(name)))


def _breach(median: timedelta, jobs: fleet_job_time.JobTime | fleet_job_time.JobsUnread | fleet_job_time.JobsCut | None) -> Breach:
    if median <= LIMIT:
        return Breach.NONE
    if not isinstance(jobs, fleet_job_time.JobTime) or jobs.chain is None:
        return Breach.UNATTRIBUTED
    return Breach.CHAIN if jobs.chain > LIMIT else Breach.WAITING


def document(fleet: FleetCiTime, generated_at: datetime) -> str:
    """The weekly numbers as the JSON document platform's alert reads: one flat row per repository in the report's order,
    only numbers and booleans beside the name. A repository is measured when it has a median over at least one counted
    commit, and breaches when that median is strictly above LIMIT; `complete` is false when any repository's runs were
    cut by the call cap or the deadline or could not be read. The window is the runs read: midnight UTC
    seven days before the report's day, up to the moment the document is made."""
    generated = generated_at.astimezone(UTC)
    return json.dumps(
        {
            "schema": DOCUMENT_SCHEMA,
            "generated_at": _instant(generated),
            "window_start": _instant(fleet.window_start),
            "window_end": _instant(generated),
            "limit_seconds": int(LIMIT.total_seconds()),
            "complete": not any(isinstance(reading, PartlyRead) for reading in fleet.rows.values()),
            "repositories": [_document_row(name, reading) for name, reading in fleet.rows.items()],
        },
        indent=2,
    ) + "\n"


def write_document(fleet: FleetCiTime, generated_at: datetime) -> None:
    """Writes the document to DOCUMENT_PATH, creating its folder when it is missing; raises OSError when it cannot."""
    DOCUMENT_PATH.parent.mkdir(exist_ok=True)
    DOCUMENT_PATH.write_text(document(fleet, generated_at), encoding="utf-8")


def _document_row(name: str, reading: WeeklyCiTime | PartlyRead) -> dict[str, str | int | bool]:
    if isinstance(reading, WeeklyCiTime) and reading.median is not None:
        return {"name": name, "median_seconds": int(reading.median.total_seconds()), "commits_sampled": reading.commits, "measured": True, "breach": reading.median > LIMIT}
    return {"name": name, "median_seconds": 0, "commits_sampled": 0, "measured": False, "breach": False}


def _instant(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def _duration(wall: timedelta) -> str:
    return output.format_duration(wall.total_seconds())


def _read_landings(
    window_runs: Mapping[str, list[_Run]], window_start: datetime, headers: Mapping[str, str], fetch: RunsFetch, default_branch: str, budget: int, deadline: RunDeadline
) -> tuple[dict[str, fleet_job_time.LandingTime | fleet_job_time.JobsUnread | fleet_job_time.JobsCut | None], int]:
    """The cost of a sample of the pull requests merged in the window, per repository with runs, within `budget` calls: one
    for each repository's pulls listing, then the same number of landings from each, as many as fit; None for a repository
    with none merged. The requests go out together, since their number is more than the deadline allows one by one."""
    named = [name for name, runs in window_runs.items() if runs]
    landings: dict[str, fleet_job_time.LandingTime | fleet_job_time.JobsUnread | fleet_job_time.JobsCut | None] = {name: fleet_job_time.JobsCut(fleet_job_time.CUT_BY_CAP) for name in named}
    listed_names = named[:budget]
    with ThreadPoolExecutor(max_workers=LANDING_WORKERS) as pool:
        listed = dict(zip(listed_names, pool.map(lambda name: _pulled_landings(name, window_runs[name], window_start, headers, fetch, default_branch, deadline), listed_names), strict=True))
        candidates = {name: found for name, found in listed.items() if isinstance(found, list) and found}
        landings.update({name: None if isinstance(found, list) else found for name, found in listed.items() if name not in candidates})
        chosen = fleet_job_time.fitting_landings(candidates, budget - len(listed_names))
        tasks = [(name, landing) for name, sample in chosen.items() for landing in sample]
        read = list(pool.map(lambda task: fleet_job_time.read_landing(task[0], task[1], headers, fetch, deadline), tasks))
    landings.update(_landing_times(chosen, tasks, read))
    calls = sum(not isinstance(found, fleet_job_time.JobsCut) for found in listed.values()) + sum(landing.calls for (_, landing), reading in zip(tasks, read, strict=True) if not isinstance(reading, fleet_job_time.JobsCut))
    return landings, calls


def _landing_times(
    chosen: Mapping[str, list[fleet_job_time.Landing]], tasks: list[tuple[str, fleet_job_time.Landing]], read: list[fleet_job_time.LandingTime | fleet_job_time.JobsUnread | fleet_job_time.JobsCut]
) -> dict[str, fleet_job_time.LandingTime | fleet_job_time.JobsUnread | fleet_job_time.JobsCut]:
    """Each repository's landing readings, its means and median."""
    return {name: fleet_job_time.landing_time([reading for (owner, _), reading in zip(tasks, read, strict=True) if owner == name]) for name in chosen}


def _pulled_landings(
    name: str, runs: list[_Run], window_start: datetime, headers: Mapping[str, str], fetch: RunsFetch, default_branch: str, deadline: RunDeadline
) -> list[fleet_job_time.Landing] | fleet_job_time.JobsUnread | fleet_job_time.JobsCut:
    """The merged pull requests of `name` that `runs` has runs of, or why they are not read."""
    if deadline.left() <= 0:
        return fleet_job_time.JobsCut(fleet_job_time.CUT_BY_TIME)
    try:
        body, _ = fetch(PULLS_URL.format(name=name), headers, _unreadable)
        return _landings(body, runs, window_start, default_branch)
    except CannotJudge:
        return fleet_job_time.JobsUnread(fleet_job_time.UNREADABLE)


def _landings(body: bytes, runs: list[_Run], window_start: datetime, default_branch: str) -> list[fleet_job_time.Landing]:
    """The pull requests of the listing merged into the default branch since the window began that have a finished run
    in `runs`, each with its pull_request runs on its head branch created from its opening to its merge, and its merge
    commit's push run; a merged pull request's own `pull_requests` field is empty, so the branch and the lifetime
    stand for it. Anything else is unreadable."""
    by_branch, pushes = _finished_runs_by_branch_and_push(runs, default_branch)
    try:
        landings = []
        for entry in json.loads(body):
            merged = ci_time.parsed_moment(entry["merged_at"])
            if merged is None or merged < window_start or entry["base"]["ref"] != default_branch:
                continue
            opened = ci_time.parsed_moment(entry["created_at"])
            if opened is None:
                raise _unreadable(ValueError(entry))
            own = [run for run in by_branch[entry["head"]["ref"]] if opened <= run.created <= merged]
            if not own:
                continue
            landed = [*own, *pushes[entry["merge_commit_sha"]]]
            landings.append(fleet_job_time.Landing(entry["number"], tuple(run.run_id for run in landed), min(run.created for run in landed), merged))
        return landings
    except (ValueError, KeyError, TypeError, RecursionError) as error:
        raise _unreadable(error) from error


def _finished_runs_by_branch_and_push(runs: list[_Run], default_branch: str) -> tuple[dict[str, list[_Run]], dict[str, list[_Run]]]:
    """The finished pull_request runs by their branch and the finished push runs of the default branch by their commit."""
    by_branch: dict[str, list[_Run]] = defaultdict(list)
    pushes: dict[str, list[_Run]] = defaultdict(list)
    for run in filter(lambda run: run.finished, runs):
        if run.event == PUSH and run.branch == default_branch:
            pushes[run.sha].append(run)
        elif run.event == PULL_REQUEST:
            by_branch[run.branch].append(run)
    return by_branch, pushes


def _read_repository(
    name: str, window_start: datetime, headers: Mapping[str, str], fetch: RunsFetch, default_branch: str, budget: int, deadline: RunDeadline
) -> tuple[WeeklyCiTime | PartlyRead, list[fleet_job_time.CommitToSample], list[_Run], int]:
    runs: dict[int, _Run] = {}
    pages = 0
    try:
        while pages < budget and deadline.left() > 0:
            pages += 1
            body, _ = fetch(RUNS_URL.format(name=name, size=PAGE_SIZE, page=pages), headers, _unreadable)
            page = _parse_page(body)
            runs.update({run.run_id: run for run in page.runs if run.created >= window_start})
            if page.oldest is not None and page.oldest < window_start:
                return _read(runs, default_branch, pages)
            if len(page.entries) < PAGE_SIZE:
                if (pages - 1) * PAGE_SIZE + len(page.entries) < page.total:
                    break
                return _read(runs, default_branch, pages)
    except CannotJudge:
        return PartlyRead(UNREADABLE), [], [], pages
    return PartlyRead(f"{output.counted(pages, 'page')} read"), [], [], pages


def _read(runs: dict[int, _Run], default_branch: str, pages: int) -> tuple[WeeklyCiTime, list[fleet_job_time.CommitToSample], list[_Run], int]:
    commits = _counted_commits(list(runs.values()))
    return _weekly(list(runs.values()), commits, default_branch), [_sampled(commit) for commit in commits if all(run.attempt == 1 for run in commit)], list(runs.values()), pages


def _unreadable(error: Exception) -> CannotJudge:
    return CannotJudge(UNREADABLE)


@dataclass(frozen=True)
class _Page:
    """One page of the listing: its counted runs, the creation of its oldest entry of any event, how many entries it
    held and the total GitHub reports."""

    runs: list[_Run]
    oldest: datetime | None
    entries: list[object]
    total: int


def _parse_page(body: bytes) -> _Page:
    """The counted runs of one page, its oldest creation and the total GitHub reports; anything else is unreadable."""
    try:
        page = json.loads(body)
        total = page["total_count"]
        if not isinstance(total, int):
            raise _unreadable(ValueError(total))
        entries = page["workflow_runs"]
        created = [_created(entry) for entry in entries]
        return _Page([run for entry, moment in zip(entries, created, strict=True) if (run := _run(entry, moment))], min(created, default=None), entries, total)
    except (ValueError, KeyError, TypeError, RecursionError) as error:
        raise _unreadable(error) from error


def _created(entry: Mapping[str, object]) -> datetime:
    created = ci_time.parsed_moment(entry["created_at"])
    if created is None:
        raise _unreadable(ValueError(entry))
    return created


def _run(entry: Mapping[str, object], created: datetime) -> _Run | None:
    """None for an event no commit's CI time counts; a counted run missing its moments is unreadable."""
    if entry["event"] not in COUNTED_EVENTS:
        return None
    updated = ci_time.parsed_moment(entry["updated_at"])
    run_id, workflow_id, sha, branch = entry["id"], entry["workflow_id"], entry["head_sha"], entry["head_branch"] or ""
    attempt = entry["run_attempt"]
    numbers_typed = type(run_id) is int and type(workflow_id) is int and type(attempt) is int
    if updated is None or not numbers_typed or not isinstance(sha, str) or not isinstance(branch, str):
        raise _unreadable(ValueError(entry))
    conclusion = entry["conclusion"]
    return _Run(run_id, workflow_id, sha, entry["event"], branch, created, updated, entry["status"] == ci_time.COMPLETED, conclusion if isinstance(conclusion, str) else None, attempt)


def _counted_commits(runs: list[_Run]) -> list[list[_Run]]:
    """The commits whose runs are all finished, not all cancelled and none cancelled by a newer push."""
    by_commit: dict[str, list[_Run]] = defaultdict(list)
    for run in runs:
        by_commit[run.sha].append(run)
    superseded = _superseded(runs)
    return [
        commit
        for commit in by_commit.values()
        if all(run.finished and run.run_id not in superseded for run in commit) and any(run.conclusion != CANCELLED for run in commit)
    ]


def _superseded(runs: list[_Run]) -> set[int]:
    """The ids of the cancelled runs a newer run of the same workflow on the same branch was created before their end."""
    creations: dict[tuple[int, str], list[datetime]] = defaultdict(list)
    for run in runs:
        creations[run.workflow_id, run.branch].append(run.created)
    for moments in creations.values():
        moments.sort()
    superseded = set()
    for run in runs:
        moments = creations[run.workflow_id, run.branch]
        newer = bisect_right(moments, run.created)
        if run.conclusion == CANCELLED and newer < len(moments) and moments[newer] < run.updated:
            superseded.add(run.run_id)
    return superseded


def _sampled(commit: list[_Run]) -> fleet_job_time.CommitToSample:
    """The run of the commit that ended last, the run that set its wall."""
    last = max(commit, key=lambda run: (run.updated, run.run_id))
    return fleet_job_time.CommitToSample(last.run_id, min(run.created for run in commit), _wall(commit))


def _wall(commit: list[_Run]) -> timedelta:
    return max(run.updated for run in commit) - min(run.created for run in commit)


def _weekly(runs: list[_Run], counted: list[list[_Run]], default_branch: str) -> WeeklyCiTime:
    reruns, green_on_rerun = _reruns(runs)
    none = RedShare(0, 0)
    if not counted:
        return WeeklyCiTime(0, None, None, none, none, reruns, green_on_rerun)
    walls = [_wall(commit) for commit in counted]
    red = _red_share(counted, lambda run: run.event == PULL_REQUEST)
    red_on_main = _red_share(counted, lambda run: run.event == PUSH and run.branch == default_branch)
    return WeeklyCiTime(len(counted), ci_time.nearest_rank(walls, MEDIAN), ci_time.nearest_rank(walls, P90), red, red_on_main, reruns, green_on_rerun)


def _reruns(runs: list[_Run]) -> tuple[int, int]:
    """The finished runs past their first attempt, and those among them that concluded green."""
    reruns = [run for run in runs if run.finished and run.attempt > 1]
    return len(reruns), sum(run.conclusion == SUCCESS for run in reruns)


def _red_share(commits: list[list[_Run]], in_population: Callable[[_Run], bool]) -> RedShare:
    """The commits with a run of the population, and those among them with such a run concluded red."""
    members = [[run for run in commit if in_population(run)] for commit in commits]
    members = [runs for runs in members if runs]
    return RedShare(sum(any(run.conclusion in RED_CONCLUSIONS for run in runs) for runs in members), len(members))
