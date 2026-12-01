import http.client
import json
import re
import urllib.error

import pytest

from quality import architecture, cli, sides, verdict
from quality.config import GateSettings, LegacyMode
from quality.config_entries import CONFIG_PATH
from quality.ratchet import NO_RENAMES
from quality.report import CannotJudge, Instruction
from quality.sides import Side
from quality.verdict import judge
from tests.support.architecture import FORBIDDEN, adapter_contract, contracts_ini, contracts_toml, ini_section
from tests.support.git_repositories import put
from tests.support.sonar import reply
from tests.support.verdict import (
    GREEN_GATE,
    ONLY_DECLARED,
    declaration,
    declared,
    fetch_jobs,
    gate_config,
    job,
    verdict_view,
    without_standing_rows,
)


def running(state="in_progress", name="checks", attempt=1, leg=1):
    return job(name, attempt, state, None, leg)


def stuck(conclusion="success", completed_at="2026-11-16T10:00:00Z", name="checks"):
    """GitHub's entry for a job that has ended but is still listed `in_progress`; a raw entry, as GitHub sends it."""
    entry = {"id": job(name).id, "name": name, "run_attempt": 1, "status": "in_progress", "conclusion": conclusion}
    return {**entry, "completed_at": completed_at}


def page(*jobs, total=None, link=None):
    listed = [
        entry
        if isinstance(entry, dict)
        else {"id": entry.id, "name": entry.name, "run_attempt": entry.run_attempt, "status": entry.status,
              "conclusion": entry.conclusion}
        for entry in jobs
    ]
    return json.dumps({"total_count": len(listed) if total is None else total, "jobs": listed}), link


def bad_gateway():
    return verdict.GitHubServerError(502, "Bad Gateway", "u")


def http_error(status, reason):
    return urllib.error.HTTPError("u", status, reason, {}, None)


RERUN = Instruction("re-run this run's failed jobs")
GRANT_READ = Instruction("grant actions: read in the caller job's permissions")
NEXT_LINES = {
    (): ["next: fix what the error names, then re-run this run's failed jobs"],
    (RERUN,): ["next: re-run this run's failed jobs"],
    (GRANT_READ, RERUN): ["next:", "    grant actions: read in the caller job's permissions", "    re-run this run's failed jobs"],
}
STALE_STEPS = ["next:", "    re-run this run's failed jobs", "    a mandatory job missing from the caller job's needs: add it there"]


def failed_reads():
    """Each way a jobs read can fail, the type it becomes, its fact and its steps."""
    return [
        pytest.param(http_error(502, "Bad Gateway"), verdict.GitHubServerError,
                     "GitHub answered HTTP 502 Bad Gateway for u", (), id="502"),
        pytest.param(http_error(500, "Internal Server Error"), verdict.GitHubServerError,
                     "GitHub answered HTTP 500 Internal Server Error for u", (), id="500"),
        pytest.param(http_error(403, "Forbidden"), CannotJudge,
                     "cannot read u: HTTP Error 403: Forbidden", (GRANT_READ, RERUN), id="403"),
        pytest.param(http_error(404, "Not Found"), CannotJudge,
                     "cannot read u: HTTP Error 404: Not Found", (GRANT_READ, RERUN), id="404"),
        pytest.param(http_error(401, "Unauthorized"), CannotJudge,
                     "cannot read u: HTTP Error 401: Unauthorized", (), id="401"),
        pytest.param(http_error(302, "Found"), CannotJudge, "cannot read u: HTTP Error 302: Found", (), id="302"),
        pytest.param(http.client.IncompleteRead(b"abcd", 96), CannotJudge,
                     "cannot read u: IncompleteRead(4 bytes read, 96 more expected)", (), id="truncated"),
        pytest.param(TimeoutError(), CannotJudge,
                     "GitHub did not answer u within 30s", (RERUN,), id="read timeout"),
        pytest.param(urllib.error.URLError(TimeoutError()), CannotJudge,
                     "GitHub did not answer u within 30s", (RERUN,), id="connect timeout"),
        pytest.param(urllib.error.URLError(ConnectionRefusedError(111, "refused")), CannotJudge,
                     "could not reach GitHub at u: <urlopen error [Errno 111] refused>", (RERUN,),
                     id="refused"),
    ]


@pytest.mark.parametrize(("error", "kind", "fact", "steps"), failed_reads())
def test_a_failed_jobs_read_names_its_cause(error, kind, fact, steps):
    """READ-5, READ-6, VERDICT-47: a 5xx is GitHub's, only 403 and 404 carry the actions step, a timeout says
    re-run."""
    classified = verdict.unreadable_jobs("u", error)
    assert (type(classified), classified.reason.fact, classified.reason.next_steps) == (kind, fact, steps)


@pytest.mark.integration
def test_a_502_jobs_page_is_named_as_githubs(stub_server):
    """READ-5: the real fetcher names GitHub's 502 as GitHub's answer, a type the re-read retries."""
    origin, _ = stub_server(reply(502, b""))
    with pytest.raises(CannotJudge) as failed:
        fetch_jobs(origin)
    assert (type(failed.value), str(failed.value)) == (
        verdict.GitHubServerError,
        f"GitHub answered HTTP 502 Bad Gateway for {origin}/jobs",
    )


def test_an_unsettled_job_prints_no_failure_and_is_never_green():
    """READ-1: a judged job GitHub lists as running is unsettled, adds no failure, and is never green."""
    result = judge(Side(GateSettings(("checks",), LegacyMode.REPORT), None), None, [running()], GREEN_GATE, 1, NO_RENAMES)
    assert (result.unsettled, result.failed, result.green) == (
        (verdict.Unsettled("checks", 1, "in_progress"),),
        (),
        False,
    )


def shown(out):
    """The verdict's stdout without the base row and the rows that need nothing, each other row's columns one space
    apart; the lines below a row and the closing line stand as printed."""
    kept = [line for line in out.splitlines() if not line.startswith(("  · base ", "  ✓ "))]
    return [" ".join(line.split()) if line.startswith("  ") and not line.startswith("    ") else line for line in kept]


@pytest.fixture
def reread(capsys, monkeypatch, run_env, pull_request):
    """The verdict's door over a scripted fetcher and a recording sleep. Each page read takes the next
    answer: a page, an error the fetcher raises, or a fetcher that reads the page itself."""
    (repo, summary), (_, commit_base) = run_env, pull_request

    def run(*answers, needs=(), attempt=1, base=None, head=None):
        if base:
            commit_base(None, base)
        put(repo / CONFIG_PATH, gate_config("checks") if head is None else head)
        if base:
            commit_base.merge()
        gate_needs = {name: {"result": result} for name, result in {**GREEN_GATE, **dict(needs)}.items()}
        monkeypatch.setenv("GATE_NEEDS", json.dumps(gate_needs))
        monkeypatch.setenv("GITHUB_RUN_ATTEMPT", str(attempt))
        script, slept = iter(answers), []

        def fetch(url):
            answer = next(script)
            if isinstance(answer, Exception):
                raise answer
            return answer(url) if callable(answer) else answer

        code = cli.main(["verdict"], fetcher_for=lambda token: fetch, sleep=slept.append, clock=lambda: 0.0)
        out, err = capsys.readouterr()
        out, written = without_standing_rows(out), without_standing_rows(summary.read_text())
        assert (next(script, None), err.startswith("error: "), written) == (None, code == 2, f"```\n{out}{err}```\n")
        return code, [*shown(out), *err.splitlines()], sum(slept)

    return run


@pytest.mark.integration
@pytest.mark.parametrize(
    ("answers", "options", "code", "expected", "slept"),
    [
        pytest.param((page(job()),), {}, 0, ["✓ green · 1 mandatory job · <1s"], 0, id="green on the first read"),
        pytest.param(
            (page(running()), page(job())),
            {},
            0,
            ['· run 2 reads GitHub first listed "checks" (attempt 1) as in_progress',
             "✓ green · 1 mandatory job · <1s"],
            10,
            id="in_progress is re-read",
        ),
        pytest.param(
            (page(stuck()),), {}, 0, ["✓ green · 1 mandatory job · <1s"], 0,
            id="an in_progress entry with a conclusion and completed_at is green on the first read",
        ),
        pytest.param(
            (page(stuck("failure")),), {}, 1,
            ["! checks failure attempt 1", "! red · 1 of 1 mandatory job failed · <1s"], 0,
            id="an in_progress entry concluded failure is red on the first read",
        ),
        pytest.param(
            (page(stuck(conclusion=None)), page(job())),
            {},
            0,
            ['· run 2 reads GitHub first listed "checks" (attempt 1) as in_progress',
             "✓ green · 1 mandatory job · <1s"],
            10,
            id="an in_progress entry with completed_at and no conclusion is re-read",
        ),
        pytest.param(
            (page(stuck(completed_at=None)), page(job())),
            {},
            0,
            ['· run 2 reads GitHub first listed "checks" (attempt 1) as in_progress',
             "✓ green · 1 mandatory job · <1s"],
            10,
            id="an in_progress entry with a conclusion and no completed_at is re-read",
        ),
        pytest.param(
            (page(running()), page(stuck())),
            {},
            0,
            ['· run 2 reads GitHub first listed "checks" (attempt 1) as in_progress',
             "✓ green · 1 mandatory job · <1s"],
            10,
            id="a later concluded answer settles an earlier in_progress one",
        ),
        pytest.param(
            (page(running("queued")), page(running()), page(job())),
            {},
            0,
            ['· run 3 reads GitHub first listed "checks" (attempt 1) as queued',
             "✓ green · 1 mandatory job · <1s"],
            20,
            id="queued, then in_progress, then green",
        ),
        pytest.param(
            (page(running()), page(job(conclusion="failure"))),
            {},
            1,
            ['· run 2 reads GitHub first listed "checks" (attempt 1) as in_progress',
             '! checks failure attempt 1',
             "! red · 1 of 1 mandatory job failed · <1s"],
            10,
            id="in_progress, then a failed job",
        ),
        *(
            pytest.param(
                (page(running(state)), page(job())),
                {},
                0,
                [f'· run 2 reads GitHub first listed "checks" (attempt 1) as {state}',
                 "✓ green · 1 mandatory job · <1s"],
                10,
                id=f"{state} is re-read",
            )
            for state in ("waiting", "pending", "requested")
        ),
        pytest.param(
            (page(running(name="quality / verdict"), job()),), {}, 0, ["✓ green · 1 mandatory job · <1s"], 0,
            id="the verdict job itself is not waited for",
        ),
        pytest.param(
            (page(job(), running(name="B")),),
            {"base": gate_config("checks", "B"),
             "head": gate_config("checks", declared=(declaration('mandatory job "B" removed'),))},
            1,
            ["! loosenings 1 declared", declared('mandatory job "B" removed'), "        reason: ruled",
             f"{ONLY_DECLARED} · <1s", "next: quality merge o/r#7"],
            0,
            id="an unsettled job removed by a declared loosening",
        ),
        pytest.param(
            (page(job(), running("queued", "B")), page(job(), job("B"))),
            {"base": gate_config("checks", "B"), "head": gate_config("checks", "B")},
            0,
            ['· run 2 reads GitHub first listed "B" (attempt 1) as queued', "✓ green · 2 mandatory jobs · <1s"],
            10,
            id="a queued second job is re-read",
        ),
        pytest.param(
            (page(job(), running(attempt=2)), page(job(), job(attempt=2), running(attempt=3))),
            {"attempt": 2},
            0,
            ['· run 2 reads GitHub first listed "checks" (attempt 2) as in_progress',
             "✓ green · 1 mandatory job · <1s"],
            10,
            id="attempt 2 reads only its own attempt",
        ),
        pytest.param(
            (page(job(), running(leg=2)), page(job(), job(leg=2))),
            {},
            0,
            ['· run 2 reads GitHub first listed "checks" (attempt 1) as in_progress',
             "✓ green · 1 mandatory job · <1s"],
            10,
            id="a second leg in progress is re-read",
        ),
        pytest.param(
            (bad_gateway(), page(job())),
            {},
            0,
            ["· run 2 reads GitHub first answered HTTP 502 Bad Gateway", "✓ green · 1 mandatory job · <1s"],
            10,
            id="a 502 is re-read",
        ),
        pytest.param(
            (page(running()), page(job())),
            {"needs": {"sonar": "failure"}},
            1,
            ['· run 2 reads GitHub first listed "checks" (attempt 1) as in_progress',
             '! quality / sonar failure',
             "! red · 1 gate job failed · <1s"],
            10,
            id="a red sonar job beside an unsettled read",
        ),
        pytest.param(
            (page(job(), running(attempt=2)), page(job()), page(job(), job(attempt=2, conclusion="failure"))),
            {"attempt": 2},
            1,
            ['· run 3 reads GitHub first listed "checks" (attempt 2) as in_progress',
             '! checks failure attempt 2',
             "! red · 1 of 1 mandatory job failed · <1s"],
            20,
            id="attempt 2 is read three times and fails",
        ),
        pytest.param(
            (
                page(job("other"), total=2, link='<n>; rel="next"'),
                bad_gateway(),
                page(job("other"), total=2, link='<n>; rel="next"'),
                page(job(), total=2),
            ),
            {},
            0,
            ["· run 2 reads GitHub first answered HTTP 502 Bad Gateway", "✓ green · 1 mandatory job · <1s"],
            10,
            id="a 502 on the second page starts a new read",
        ),
        pytest.param(
            (page(job(), job(conclusion="failure", leg=2), running(name="X")), page(job(), job("X"))),
            {"head": gate_config("checks", "X")},
            1,
            ['· run 2 reads GitHub first listed "X" (attempt 1) as in_progress',
             '! checks several entries 2 entries in attempt 1, not all success',
             "! red · 1 of 2 mandatory jobs failed · <1s"],
            10,
            id="several entries, one failed, another job in progress",
        ),
        pytest.param(
            (page(job(conclusion="failure"), running(leg=2)), page(job(leg=2))),
            {},
            1,
            ['· run 2 reads GitHub first listed "checks" (attempt 1) as in_progress',
             '! checks several entries 2 entries in attempt 1, not all success',
             "! red · 1 of 1 mandatory job failed · <1s"],
            10,
            id="two legs, one failed, one in progress",
        ),
        pytest.param(
            (page(job(conclusion="failure"), running(name="X")), page(job(leg=2), job("X"))),
            {"head": gate_config("checks", "X")},
            1,
            ['· run 2 reads GitHub first listed "X" (attempt 1) as in_progress',
             '! checks several entries 2 entries in attempt 1, not all success',
             "! red · 1 of 2 mandatory jobs failed · <1s"],
            10,
            id="a failed leg stays beside a green leg of a later read",
        ),
        pytest.param(
            (page(running()),) * 13,
            {},
            2,
            ['· run 13 reads GitHub first listed "checks" (attempt 1) as in_progress',
             '! checks running attempt 1 · in_progress',
             ('error: GitHub still lists "checks" (attempt 1) as in_progress after 13 reads · the gate starts after every '
              "mandatory job, so this answer is stale"), *STALE_STEPS],
            120,
            id="in_progress after 13 reads",
        ),
        pytest.param(
            (bad_gateway(),) * 13,
            {},
            2,
            ["· run 13 reads GitHub first answered HTTP 502 Bad Gateway",
             "error: GitHub answered HTTP 502 Bad Gateway for u after 13 reads · GitHub's fault, not the caller's", *NEXT_LINES[(RERUN,)]],
            120,
            id="a 502 on all 13 reads",
        ),
        pytest.param(
            (page(running()),) * 13,
            {"needs": {"sonar": "failure"}},
            2,
            ['· run 13 reads GitHub first listed "checks" (attempt 1) as in_progress',
             '! checks running attempt 1 · in_progress', '! quality / sonar failure',
             ('error: GitHub still lists "checks" (attempt 1) as in_progress after 13 reads · the gate starts after every '
              "mandatory job, so this answer is stale"), *STALE_STEPS],
            120,
            id="in_progress after 13 reads beside a red sonar job",
        ),
        pytest.param(
            (page(running()), *(bad_gateway(),) * 12),
            {},
            2,
            ['· run 13 reads GitHub first listed "checks" (attempt 1) as in_progress',
             '! checks running attempt 1 · in_progress',
             "error: GitHub answered HTTP 502 Bad Gateway for u after 13 reads · GitHub's fault, not the caller's", *NEXT_LINES[(RERUN,)]],
            120,
            id="in_progress, then a 502 on the rest",
        ),
        pytest.param(
            (page(running()), *(bad_gateway(),) * 12),
            {"needs": {"sonar": "failure"}},
            2,
            ['· run 13 reads GitHub first listed "checks" (attempt 1) as in_progress',
             '! checks running attempt 1 · in_progress', '! quality / sonar failure',
             "error: GitHub answered HTTP 502 Bad Gateway for u after 13 reads · GitHub's fault, not the caller's", *NEXT_LINES[(RERUN,)]],
            120,
            id="in_progress, then a 502 on the rest, beside a red sonar job",
        ),
        pytest.param(
            (page(running(attempt=2)), *(page(),) * 12),
            {"attempt": 2},
            2,
            ['· run 13 reads GitHub first listed "checks" (attempt 2) as in_progress',
             '! checks running attempt 2 · in_progress',
             ('error: GitHub still lists "checks" (attempt 2) as in_progress after 13 reads · the gate starts after every '
              "mandatory job, so this answer is stale"), *STALE_STEPS],
            120,
            id="attempt 2 in_progress after 13 reads",
        ),
        pytest.param(
            (page(job(), job(conclusion="failure", leg=2), running(name="X")), *(page(job()),) * 12),
            {"head": gate_config("checks", "X")},
            2,
            ['· run 13 reads GitHub first listed "X" (attempt 1) as in_progress',
             '! checks several entries 2 entries in attempt 1, not all success', '! X running attempt 1 · in_progress',
             ('error: GitHub still lists "X" (attempt 1) as in_progress after 13 reads · the gate starts after every '
              "mandatory job, so this answer is stale"), *STALE_STEPS],
            120,
            id="a failed leg and X in_progress after 13 reads",
        ),
        pytest.param(
            (
                page(running()),
                CannotJudge("cannot read u: HTTP Error 403: Forbidden"),
            ),
            {},
            2,
            ['· run 2 reads GitHub first listed "checks" (attempt 1) as in_progress',
             '! checks running attempt 1 · in_progress',
             "error: cannot read u: HTTP Error 403: Forbidden", *NEXT_LINES[()]],
            10,
            id="in_progress, then a read GitHub refuses with 403",
        ),
        pytest.param(
            (page(running()), ('{"jobs": []}', None)),
            {},
            2,
            ['· run 2 reads GitHub first listed "checks" (attempt 1) as in_progress',
             '! checks running attempt 1 · in_progress',
             (f"error: {verdict.JOBS_URL.format(repo='o/r', run_id='1')} "
             "did not return the expected jobs page: KeyError('total_count')"), *NEXT_LINES[()]],
            10,
            id="in_progress, then a page without total_count",
        ),
        pytest.param(
            (page(running()), page(job(), total=2)),
            {},
            2,
            ['· run 2 reads GitHub first listed "checks" (attempt 1) as in_progress',
             '! checks running attempt 1 · in_progress',
             "error: read 1 jobs but the run has 2", *NEXT_LINES[()]],
            10,
            id="in_progress, then a listing short of its total",
        ),
    ],
)
def test_the_verdict_judges_the_first_settled_read_and_never_lets_a_red_reason_go(
    reread, answers, options, code, expected, slept
):
    """READ-1, READ-2, READ-3, READ-4, READ-5, VERDICT-1, VERDICT-9, VERDICT-10, VERDICT-12, VERDICT-14,
    VERDICT-20, VERDICT-21: a stale answer or a 5xx is re-read every 10 s, at most 12 times; the first settled
    read decides after the note of READ-4; out of reads, or on any other failure, exit 2 keeps the last judged
    read's blocking lines; a red read is never green and an unsettled job never prints a failure line."""
    assert reread(*answers, **options) == (code, expected, slept)


@pytest.mark.integration
@pytest.mark.parametrize(
    ("error", "fact", "steps"),
    [
        pytest.param(error, fact, steps, id=read.id)
        for read in failed_reads()
        for error, kind, fact, steps in [read.values]
        if kind is CannotJudge
    ],
)
def test_a_failed_read_that_is_not_githubs_server_error_ends_the_verdict_at_once(reread, error, fact, steps):
    """READ-5, READ-6, VERDICT-20: only a server error is read again; any other failure exits 2 at once."""
    assert reread(verdict.unreadable_jobs("u", error)) == (2, [f"error: {fact}", *NEXT_LINES[steps]], 0)


@pytest.mark.integration
def test_a_body_that_is_not_utf_8_after_a_stale_read_keeps_the_note(reread, stub_server):
    """READ-4: the real fetcher names a body that is not UTF-8 as unreadable, after the note."""
    origin, _ = stub_server(reply(200, b"\xff"))
    read_page = verdict.github_fetcher("t")
    assert reread(page(running()), lambda url: read_page(origin + "/jobs")) == (
        2,
        ['· run 2 reads GitHub first listed "checks" (attempt 1) as in_progress', "! checks running attempt 1 · in_progress",
         (f"error: cannot read {origin}/jobs: 'utf-8' codec can't decode byte 0xff in position 0: "
         "invalid start byte"), *NEXT_LINES[()]],
        10,
    )


@pytest.fixture
def judged_contracts(capsys, pull_request):
    """Commits the base side's import-linter files, writes the head side's, and returns the verdict's exit code and
    what its stdout says about the loosenings, or the refusal it printed instead."""
    repo, commit_base = pull_request

    def run(base_files, head_files, declared=()):
        put(repo / CONFIG_PATH, gate_config("A"))
        for name, text in base_files.items():
            put(repo / name, text)
        commit_base(None)
        for name in architecture.CONFIG_FILES:
            put(repo / name, head_files.get(name))
        put(repo / CONFIG_PATH, gate_config("A", declared=tuple(declaration(what) for what in declared)))
        commit_base.merge()
        page = json.dumps({"total_count": 1, "jobs": [{"id": 1, "name": "A", "run_attempt": 1, "status": "completed", "conclusion": "success"}]})
        code = cli.main(["verdict"], fetcher_for=lambda token: lambda url: (page, None), clock=lambda: 0.0)
        out, err = capsys.readouterr()
        out = without_standing_rows(out)
        return code, verdict_view(out) if out else err.splitlines()

    return run


TWO_CONTRACTS = {"a": FORBIDDEN, "b": FORBIDDEN}
DUPLICATE_A = contracts_ini({"a": FORBIDDEN}) + ini_section("importlinter:contract:again", {"name": "a", **FORBIDDEN})
B_CONTRACT_REMOVED = 'import contract "b" removed'
FILE_REMOVED = "import-linter config in .importlinter removed"
IGNORES_WEB = {**FORBIDDEN, "ignore_imports": ["shop.db -> shop.web"]}
LOOSENED = "    ! "


def exhaustive_layers(*layers: str) -> dict:
    return {"a": {"type": "layers", "layers": list(layers), "containers": ["shop"], "exhaustive": True}}


@pytest.mark.integration
@pytest.mark.parametrize(
    ("base", "head", "declared", "expected"),
    [
        ({".importlinter": contracts_ini(TWO_CONTRACTS)}, {".importlinter": contracts_ini({"a": FORBIDDEN})}, (),
         [LOOSENED + B_CONTRACT_REMOVED, "! red"]),
        ({"pyproject.toml": contracts_toml(TWO_CONTRACTS)}, {"pyproject.toml": contracts_toml({"a": FORBIDDEN})},
         (B_CONTRACT_REMOVED,), [declared(B_CONTRACT_REMOVED), ONLY_DECLARED]),
        ({".importlinter": contracts_ini(TWO_CONTRACTS)}, {}, (), [LOOSENED + FILE_REMOVED, "! red"]),
        ({".importlinter": contracts_ini(TWO_CONTRACTS)}, {}, (FILE_REMOVED,), [declared(FILE_REMOVED), ONLY_DECLARED]),
        ({"setup.cfg": contracts_ini({"a": FORBIDDEN})}, {"setup.cfg": "[metadata]\nname = shop\n"}, (),
         [LOOSENED + "import-linter config in setup.cfg removed", "! red"]),
        ({"pyproject.toml": contracts_toml({"a": FORBIDDEN})}, {"pyproject.toml": contracts_toml({"a": IGNORES_WEB})}, (),
         [LOOSENED + 'import contract "a" ignores shop.db -> shop.web', "! red"]),
        ({".importlinter": contracts_ini({"a": FORBIDDEN})}, {".importlinter": contracts_ini({"a": FORBIDDEN}, roots=("shop", "x"))},
         (), [LOOSENED + "import-linter changes root_packages", "! red"]),
        ({".importlinter": contracts_ini({"a": FORBIDDEN})}, {"pyproject.toml": contracts_toml({"a": FORBIDDEN})}, (), ["✓ green"]),
        ({}, {".importlinter": contracts_ini({"a": FORBIDDEN})}, (), ["✓ green"]),
        ({".importlinter": contracts_ini({"a": FORBIDDEN})}, {".importlinter": contracts_ini({"a": FORBIDDEN})}, (FILE_REMOVED,),
         [declared(FILE_REMOVED), "! red"]),
        ({".importlinter": contracts_ini(TWO_CONTRACTS)},
         {".importlinter": contracts_ini({"b": {**FORBIDDEN, "allow_indirect_imports": True}})}, (),
         [LOOSENED + 'import contract "a" removed', LOOSENED + 'import contract "b" changes allow_indirect_imports', "! red"]),
        ({"pyproject.toml": contracts_toml(exhaustive_layers("a", "b"))}, {"pyproject.toml": contracts_toml(exhaustive_layers("a", "new", "b"))},
         (), ["✓ green"]),
    ],
    ids=[
        "undeclared removal", "declared removal in pyproject.toml", "the file removed",
        "the file removed and declared", "setup.cfg loses its section", "a new ignore",
        "root_packages", "INI to TOML", "adoption", "a declaration that matches nothing",
        "several lines, one each", "a module inserted into an exhaustive layers contract",
    ],
)
def test_an_import_contract_loosening_is_a_loosening_the_verdict_names(judged_contracts, base, head, declared, expected):
    """LOOSE-1, LOOSE-3, LOOSE-6: each import-contract loosening is red and declarable with its exact text, several
    stand one line each under the row; a moved or adopted config stays green."""
    assert judged_contracts(base, head, declared) == (0 if expected == ["✓ green"] else 1, expected)


def forbidden_with(**fields) -> dict:
    return {**FORBIDDEN, **fields}


def contract_of(type_name: str, **fields) -> dict:
    defaults = {
        "protected": {"type": "protected", "protected_modules": ["shop.db"], "allowed_importers": ["shop.api"]},
        "independence": {"type": "independence", "modules": ["shop.web", "shop.api"]},
        "layers": {"type": "layers", "layers": ["shop.web", "shop.db"], "containers": ["shop"]},
    }[type_name]
    return {**defaults, **fields}


def toml_pair(base: dict, head: dict) -> tuple[dict, dict]:
    return {"pyproject.toml": contracts_toml({"a": base})}, {"pyproject.toml": contracts_toml({"a": head})}


def changes(field: str) -> list[str]:
    return [LOOSENED + f'import contract "a" changes {field}', "! red"]


GREEN = ["✓ green"]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("base", "head", "declared", "expected"),
    [
        (*toml_pair(forbidden_with(allow_indirect_imports=True), FORBIDDEN), (), GREEN),
        ({".importlinter": contracts_ini({"a": forbidden_with(allow_indirect_imports=True)})}, {".importlinter": contracts_ini({"a": FORBIDDEN})}, (), GREEN),
        (*toml_pair(FORBIDDEN, forbidden_with(source_modules=["shop.db", "shop.api"])), (), GREEN),
        (*toml_pair(FORBIDDEN, forbidden_with(forbidden_modules=["shop.web", "shop.api"])), (), GREEN),
        (*toml_pair(FORBIDDEN, forbidden_with(forbidden_modules=["shop.web", "shop.*"])), (), GREEN),
        (*toml_pair(contract_of("independence"), contract_of("independence", modules=["shop.web", "shop.api", "shop.db"])), (), GREEN),
        (*toml_pair(forbidden_with(allow_indirect_imports=True), forbidden_with(source_modules=["shop.db", "shop.api"], forbidden_modules=["shop.web", "shop.api"])),
         (), GREEN),
        (*toml_pair(FORBIDDEN, forbidden_with(forbidden_modules=[])), (), changes("forbidden_modules")),
        (*toml_pair(contract_of("independence"), contract_of("independence", modules=["shop.web"])), (), changes("modules")),
        (*toml_pair(FORBIDDEN, forbidden_with(source_modules=["shop.api"])), (), changes("source_modules")),
        (*toml_pair(FORBIDDEN, forbidden_with(source_modules=["shop.api", "shop.web"])), (), changes("source_modules")),
        (*toml_pair(forbidden_with(source_modules=["shop.db", "shop.api"], forbidden_modules=["shop.web", "shop.cli"]),
                    forbidden_with(source_modules=["shop.*"], forbidden_modules=["shop.*"])), (), GREEN),
        (*toml_pair(forbidden_with(forbidden_modules=["shop.web", "shop.web.page"]), forbidden_with(forbidden_modules=["shop.**"])), (), GREEN),
        (*toml_pair(contract_of("independence", modules=["shop.web", "shop.api"]), contract_of("independence", modules=["shop.*"])), (), GREEN),
        (*toml_pair(forbidden_with(forbidden_modules=["shop.*"]), forbidden_with(forbidden_modules=["shop.web"])), (),
         changes("forbidden_modules")),
        (*toml_pair(forbidden_with(forbidden_modules=["shop.web.page"]), forbidden_with(forbidden_modules=["shop.*"])), (),
         changes("forbidden_modules")),
        (*toml_pair(forbidden_with(forbidden_modules=["shop.*"]), forbidden_with(forbidden_modules=["shop.web", "shop.api"])), (),
         changes("forbidden_modules")),
        (*toml_pair(forbidden_with(forbidden_modules=["shop.*"]), forbidden_with(forbidden_modules=["shop.web.*"])), (),
         changes("forbidden_modules")),
        (*toml_pair(FORBIDDEN, forbidden_with(source_modules=["shop.db", "shop.api"], allow_indirect_imports=True)), (),
         changes("allow_indirect_imports")),
        (*toml_pair(contract_of("layers"), contract_of("layers", exhaustive=True)), (), changes("exhaustive")),
        (*toml_pair(contract_of("protected"), contract_of("protected", protected_modules=["shop.db", "shop.web"])), (), changes("protected_modules")),
        (*toml_pair(FORBIDDEN, forbidden_with(as_packages=False)), (), changes("as_packages")),
        (*toml_pair(FORBIDDEN, forbidden_with(source_modules=["shop.db", "shop.api"])), ('import contract "a" changes source_modules',),
         [declared('import contract "a" changes source_modules'), "! red"]),
    ],
    ids=[
        "indirect imports forbidden", "the indirect line dropped in INI", "source module added",
        "forbidden module added", "wildcard added", "independence module added", "three tightenings in one contract",
        "forbidden module removed", "independence module removed", "source module renamed",
        "one added and one removed", "listed modules replaced by a wildcard", "deeper module covered by **",
        "independence modules replaced by a wildcard", "wildcard narrowed to a name", "module no head wildcard matches",
        "wildcard replaced by names", "wildcard replaced by a deeper wildcard", "indirect imports allowed again",
        "exhaustive switched on", "protected module added", "as_packages switched",
        "a declaration of a tightening",
    ],
)
def test_a_change_that_only_forbids_more_is_no_loosening_and_every_other_change_is(judged_contracts, base, head, declared, expected):
    """LOOSE-25, LOOSE-26, LOOSE-27, LOOSE-28, LOOSE-31, LOOSE-32, LOOSE-33, LOOSE-35: The listed tightenings are green;
    every other change of a contract field stays a loosening."""
    assert judged_contracts(base, head, declared) == (0 if expected == GREEN else 1, expected)


@pytest.mark.integration
@pytest.mark.parametrize(
    ("files", "side", "message"),
    [
        ({".importlinter": DUPLICATE_A},
         "head", 'import contract "a" is declared twice in .importlinter'),
        ({"pyproject.toml": contracts_toml({"a": adapter_contract(), "b": adapter_contract()})},
         "head", "pyproject.toml holds 2 contracts carrying the id core-imports-no-adapter; keep one"),
        ({".importlinter": contracts_ini({"a": FORBIDDEN}), "setup.cfg": contracts_ini({"a": FORBIDDEN})},
         "head", ".importlinter and setup.cfg each hold an import-linter config; keep one"),
        ({".importlinter": DUPLICATE_A},
         "base", 'import contract "a" is declared twice in .importlinter'),
    ],
    ids=["a duplicate name at the head", "two carriers of the adapter id at the head", "two configs at the head",
         "a duplicate name at the base"],
)
def test_import_contracts_that_cannot_be_told_apart_cannot_be_judged_naming_the_side(judged_contracts, files, side, message):
    """LOOSE-16, LOOSE-17, LOOSE-36: an ambiguous side is cannot judge, and the line names the head or the base commit."""
    code, lines = judged_contracts(files if side == "base" else {}, files if side == "head" else {})
    assert code == 2
    place = "the head" if side == "head" else "the base commit [0-9a-f]{40}"
    assert re.fullmatch(f"error: import-linter config at {place}: {re.escape(message)}", lines[0]), lines


@pytest.mark.integration
def test_a_head_import_config_that_links_out_of_the_repository_cannot_be_judged_naming_the_head(build_repo, elsewhere):
    """LOOSE-18: a config the head's tree cannot hand over is named, not read through the link."""
    repo = build_repo({"quality/config.toml": gate_config("A")})
    (elsewhere / "outside").write_text("[importlinter]\n")
    (repo / ".importlinter").symlink_to(elsewhere / "outside")
    with pytest.raises(CannotJudge, match="^import-linter config at the head: .importlinter resolves outside the repository$"):
        sides.read_head(repo)
