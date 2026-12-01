import json
from pathlib import Path

from quality import verdict
from quality.baseline_file import BASELINE_PATH
from quality.config_entries import CONFIG_PATH
from quality.verdict import Job
from tests.support.door import door_in
from tests.support.git_repositories import git, head_commit, merge_onto, put

GREEN_GATE = {"check": "success"}
DEFAULT_BRANCH = "trunk"


def job(name="checks", attempt=1, status="completed", conclusion="success", leg=1):
    """One entry of the run's jobs; GitHub gives each leg of a name, in each attempt, an id of its own."""
    return Job(name, attempt, status, conclusion, int.from_bytes(f"{name}/{attempt}/{leg}".encode()))


CHECKS_GREEN = json.dumps(
    {"total_count": 1, "jobs": [{"id": 1, "name": "checks", "run_attempt": 1, "status": "completed", "conclusion": "success"}]}
)


def jobs_page(*jobs: tuple[str, str, str | None]) -> str:
    """One page of a run's jobs, each `(name, status, conclusion)` in attempt 1."""
    listed = [
        {"id": number, "name": name, "run_attempt": 1, "status": status, "conclusion": conclusion}
        for number, (name, status, conclusion) in enumerate(jobs, start=1)
    ]
    return json.dumps({"total_count": len(listed), "jobs": listed})


def set_gate_variables(monkeypatch) -> None:
    """The variables gate.yml's verdict step hands the verdict on a push to the default branch, `trunk`: the pull
    request's own are set but unread until `join_pull_request` makes the run a pull request's."""
    for name, value in {
        "GITHUB_EVENT_NAME": "push",
        "GITHUB_REF_NAME": DEFAULT_BRANCH,
        "DEFAULT_BRANCH": DEFAULT_BRANCH,
        "GITHUB_REPOSITORY": "o/r",
        "GITHUB_RUN_ID": "1",
        "GITHUB_RUN_ATTEMPT": "1",
        "GITHUB_TOKEN": "t",
        "GATE_NEEDS": json.dumps({"check": {"result": "success"}}),
        "GITHUB_BASE_REF": "main",
        "GATE_PULL_REQUEST": "7",
        "GATE_HEAD_SHA": "5d1e0b7" + "c" * 33,
    }.items():
        monkeypatch.setenv(name, value)


def join_pull_request(monkeypatch, repo: Path, base: str) -> str:
    """Makes the checkout what gate.yml's verdict job checks out of a pull request, the merge of HEAD onto `base`, and
    the run that pull request's; returns the head's sha."""
    head = merge_onto(repo, base)
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    monkeypatch.setenv("GATE_HEAD_SHA", head)
    return head


class BaseCommitter:
    """Commits the base side of a pull request a test builds in `repo`; the head is what the test leaves in the work
    tree or commits after it."""

    def __init__(self, monkeypatch, repo: Path) -> None:
        self._monkeypatch = monkeypatch
        self._repo = repo
        self._last = ""

    def __call__(self, base: str | bytes | None, config: str | None = None) -> str:
        put(self._repo / BASELINE_PATH, base)
        if config is not None:
            put(self._repo / CONFIG_PATH, config)
        git(self._repo, "add", "-A")
        git(self._repo, "commit", "-q", "--allow-empty", "-m", "base")
        self._last = head_commit(self._repo)
        return self._last

    def merge(self, base: str | None = None) -> str:
        """The checkout of the pull request's verdict job: HEAD merged onto the last committed base, or onto `base`."""
        return join_pull_request(self._monkeypatch, self._repo, base or self._last)


def without_standing_rows(text: str) -> str:
    """`text` without the rows every verdict frame carries whatever the run judged: the release row, which must stand
    first among its rows, and the time row, which the jobs' timestamps decide."""
    lines = text.splitlines(keepends=True)
    at = next(index for index, line in enumerate(lines) if line.startswith("  "))
    assert lines[at].split()[:2] == ["·", "release"], text
    return "".join(line for index, line in enumerate(lines) if index != at and line.split()[:2] != ["·", "time"])


def verdict_streams(repo: Path, capsys) -> tuple[int, str, str]:
    """The verdict's exit and streams, its stdout after the release row."""
    code = door_in(repo, "verdict", fetcher_for=lambda token: lambda url: (CHECKS_GREEN, None), clock=lambda: 0.0)
    captured = capsys.readouterr()
    return code, without_standing_rows(captured.out), captured.err


def verdict_of(repo: Path, capsys) -> tuple[int, str]:
    code, out, err = verdict_streams(repo, capsys)
    return code, out + err


def viewed(repo: Path, capsys) -> tuple[int, list[str]]:
    """The verdict's exit and what its stdout says about the loosenings (`verdict_view`)."""
    code, out, _ = verdict_streams(repo, capsys)
    return code, verdict_view(out)


def fetch_jobs(origin: str) -> str:
    body, _ = verdict.github_fetcher("t")(origin + "/jobs")
    return body


SONGMAKER = "overnightworks/songmaker#1345"


ONLY_DECLARED = "! red · only declared loosenings · only the door merges it"


def declared(what: str, ruling: str = f"{SONGMAKER} of 2026-10-20") -> str:
    """A declaration's line under the verdict's `loosenings` or `declarations` row."""
    return f"    ! {what} · {ruling}"


def verdict_view(out: str) -> list[str]:
    """What a verdict's stdout says about its loosenings: each line under a row that needs you, then the closing
    line's verdict, the only-declared one whole and any other up to its first part."""
    lines = out.splitlines()
    closing = lines[-1] if lines else ""
    word = ONLY_DECLARED if closing.startswith(ONLY_DECLARED) else closing.split(" · ")[0]
    return [*(line for line in lines if line.startswith("    ! ")), word]


def declaration(what: str, item: str = SONGMAKER, date: str = "2026-10-20") -> str:
    """A [[gate.loosened]] entry; JSON's string escapes are TOML's, so `what` is written as the TOML escape."""
    return f'[[gate.loosened]]\nwhat = {json.dumps(what)}\nitem = "{item}"\ndate = {date}\nreason = "ruled"\n'


def gate_config(*jobs: str, legacy: str = "report", declared: tuple[str, ...] = ()) -> str:
    return f"[gate]\nmandatory_jobs = {json.dumps(jobs)}\nlegacy = \"{legacy}\"\n" + "".join(declared)
