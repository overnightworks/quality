import datetime
import http.server
import threading
from http import HTTPStatus
from types import SimpleNamespace

import pytest

from quality import advisories, deadline, web
from quality.scanners import ScannerError
from tests.support.advisories import copy_file, etag_of, uv_lock, zipped

pytestmark = pytest.mark.integration

DATABASE = zipped({"GHSA-aaaa-bbbb-cccc.json": "{}"})
TODAY = datetime.date(2026, 11, 9)
GATEWAY_TIMEOUT = 504
TRUNCATED = "truncated"
NOT_MODIFIED = "not modified"  # a 304 whose ETag is not that of the copy sent
CONFIRMED = "confirmed"  # a 304 that names the ETag of the database
SERVED = "served"
NOT_A_ZIP = "not a zip"
REDIRECT = HTTPStatus.FOUND  # to `served.redirect_to`


@pytest.fixture
def scripted_server(monkeypatch):
    """A local HTTP server that answers request n with script[n] (the last entry repeats): an HTTP status, `SERVED`
    for the database, or `TRUNCATED` for a body cut short. It refuses connections until `.open()`, and each request
    is recorded as it arrives; it is stopped at teardown."""
    served = SimpleNamespace(script=[SERVED], requested=[], on_request=lambda: None, redirect_to="")

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            step = served.script[min(len(served.requested), len(served.script) - 1)]
            served.requested.append(self.path)
            served.on_request()
            if step in (SERVED, NOT_A_ZIP):
                body = DATABASE if step == SERVED else step.encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("ETag", etag_of(body))
                self.end_headers()
                self.wfile.write(body)
            elif step in (NOT_MODIFIED, CONFIRMED):
                self.send_response(304)
                self.send_header("ETag", etag_of(DATABASE) if step == CONFIRMED else f'"{"0" * 32}"')
                self.end_headers()
            elif step == REDIRECT:
                self.send_response(step)
                self.send_header("Location", f"{served.redirect_to}/elsewhere")
                self.end_headers()
            elif step == TRUNCATED:
                self.send_response(200)
                self.send_header("Content-Length", str(len(DATABASE) + 100))
                self.end_headers()
                self.wfile.write(DATABASE)
                self.close_connection = True
            else:
                self.send_error(step)

        def log_message(self, *arguments):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler, bind_and_activate=False)
    server.daemon_threads = True
    server.server_bind()
    serving = threading.Thread(target=server.serve_forever)

    def open_for_connections() -> None:
        server.server_activate()
        serving.start()

    served.open = open_for_connections
    monkeypatch.setattr(advisories, "DATABASE_ROOT", f"http://127.0.0.1:{server.server_address[1]}")
    yield served
    if serving.is_alive():
        server.shutdown()
        serving.join()
    server.server_close()


@pytest.fixture
def scan(build_repo, tmp_path):
    """Scans a repository with a uv.lock; returns (the result or the refusal, the seconds slept) with a clock that
    moves only by sleeping, and the ports (`fetch`) a test replaces. `.copy` is where the copy of the PyPI archive lives."""
    repo = build_repo({"uv.lock": uv_lock()})
    cache = tmp_path / "cache"
    state = SimpleNamespace(now=0.0, slept=[], on_sleep=lambda: None)

    def sleep(seconds: float) -> None:
        state.on_sleep()
        state.slept.append(seconds)
        state.now += seconds

    def run(**ports):
        try:
            return advisories.scan(
                {"uv.lock": repo / "uv.lock"}, repo, [], TODAY, deadline.RunDeadline.starting(lambda: state.now),
                sleep=sleep, cache=cache, **ports,
            )
        except (ScannerError, deadline.RunDeadlineSpent) as refusal:
            return refusal

    def keep_copy(archive: bytes) -> None:
        """A copy of the database's ETag beside `archive`."""
        run.copy.parent.mkdir(parents=True)
        run.copy.write_bytes(copy_file(etag_of(DATABASE), archive))

    run.state = state
    run.copy = advisories.cached_archive(cache, "PyPI")
    run.keep_copy = keep_copy
    return run


def test_a_gateway_timeout_is_tried_again_after_three_seconds_and_then_used(scan, scripted_server):
    """ADVISORY-9: a transient failure is retried; the first delay is 3 seconds."""
    scripted_server.script = [GATEWAY_TIMEOUT, SERVED]
    scripted_server.open()
    result = scan()
    assert (isinstance(result, ScannerError), len(scripted_server.requested), scan.state.slept) == (False, 2, [3])


@pytest.mark.parametrize("status", [GATEWAY_TIMEOUT, 429])
def test_a_database_that_never_arrives_is_refused_after_four_attempts_with_growing_delays(
    scan, scripted_server, status
):
    """ADVISORY-9, ADVISORY-42: 429 and 5xx are transient; four attempts wait 3, 9 and 27 seconds, then the refusal
    names the database, the last error and the attempts."""
    scripted_server.script = [status]
    scripted_server.open()
    refusal = scan()
    assert isinstance(refusal, ScannerError)
    message = str(refusal)
    prefix = "cannot download the PyPI advisory database from "
    observed = (message.startswith(prefix), message.endswith(" after 4 attempts"))
    assert observed == (True, True)
    assert (len(scripted_server.requested), scan.state.slept) == (4, [3, 9, 27])


def test_a_redirect_is_refused_at_once_and_its_target_hears_nothing(scan, scripted_server, stub_server):
    """ADVISORY-47: a 3xx answer is exit 2 naming the database and the status, and no other host is asked."""
    target, target_heard = stub_server(lambda handler: (handler.send_response(HTTPStatus.OK), handler.end_headers()))
    scripted_server.script = [REDIRECT]
    scripted_server.redirect_to = target
    scripted_server.open()
    refusal = scan()
    message = str(refusal)
    observed = (isinstance(refusal, ScannerError), "the PyPI advisory database" in message, "HTTP Error 302" in message)
    assert (*observed, "attempts" in message) == (True, True, True, False)
    assert (len(scripted_server.requested), target_heard, scan.state.slept) == (1, [], [])


def test_a_missing_database_is_not_tried_again(scan, scripted_server):
    """ADVISORY-42: another 4xx is permanent."""
    scripted_server.script = [404]
    scripted_server.open()
    refusal = scan()
    message = str(refusal)
    observed = (isinstance(refusal, ScannerError), "cannot download the PyPI advisory database" in message)
    assert (*observed, "attempts" in message) == (True, True, False)
    assert (len(scripted_server.requested), scan.state.slept) == (1, [])


def test_a_database_missing_from_a_local_root_is_not_tried_again(scan, database_root):
    """ADVISORY-42: a missing file is permanent."""
    (database_root / "PyPI" / "all.zip").unlink()
    refusal = scan()
    message = str(refusal)
    observed = (isinstance(refusal, ScannerError), "cannot download the PyPI advisory database" in message)
    assert (*observed, scan.state.slept) == (True, True, [])


def test_a_refused_connection_is_tried_again_until_the_server_listens(scan, scripted_server):
    """ADVISORY-9: a refused connection is transient."""
    scan.state.on_sleep = scripted_server.open
    result = scan()
    observed = (isinstance(result, ScannerError), scripted_server.requested, scan.state.slept)
    assert observed == (False, ["/PyPI/all.zip"], [3])


def test_a_body_cut_short_is_tried_again(scan, scripted_server):
    """ADVISORY-9: a truncated body is transient."""
    scripted_server.script = [TRUNCATED, SERVED]
    scripted_server.open()
    result = scan()
    assert (isinstance(result, ScannerError), len(scripted_server.requested), scan.state.slept) == (False, 2, [3])


def test_a_body_that_arrived_whole_but_is_not_a_zip_is_not_tried_again(scan, scripted_server):
    """ADVISORY-42: every error after the body is whole is permanent."""
    scripted_server.script = [NOT_A_ZIP]
    scripted_server.open()
    refusal = scan()
    assert (isinstance(refusal, ScannerError), "is not a valid zip" in str(refusal)) == (True, True)
    assert (len(scripted_server.requested), scan.state.slept) == (1, [])


def test_the_attempts_of_one_database_and_their_waits_fit_the_download_deadline():
    """ADVISORY-9, ADVISORY-42: a download that stalls on every attempt is retried until its last attempt, because
    the attempts and the waits between them add up to no more than the downloads' deadline."""
    attempts = len(advisories.RETRY_DELAYS_SECONDS) + 1
    spent = attempts * advisories.DOWNLOAD_TIMEOUT_SECONDS + sum(advisories.RETRY_DELAYS_SECONDS)
    assert spent <= advisories.DATABASE_DOWNLOAD_DEADLINE_SECONDS


DOWNLOAD_REFUSAL = "the PyPI advisory database download exceeded 300 seconds"
RUN_REFUSAL = "the run's 100 seconds are spent"


@pytest.mark.parametrize(
    ("run_seconds", "failure_arrives_at", "refusal_type", "expected"),
    [
        pytest.param(
            None,
            advisories.DATABASE_DOWNLOAD_DEADLINE_SECONDS - 1,
            ScannerError,
            (DOWNLOAD_REFUSAL, [1], 1),
            id="the last wait is cut to the download deadline",
        ),
        pytest.param(
            None,
            advisories.DATABASE_DOWNLOAD_DEADLINE_SECONDS,
            ScannerError,
            (DOWNLOAD_REFUSAL, [], 1),
            id="a failure at the download deadline waits for nothing",
        ),
        pytest.param(
            100, 100, deadline.RunDeadlineSpent, (RUN_REFUSAL, [], 1), id="a run that ends during the attempt waits for nothing"
        ),
        pytest.param(
            100, 99, deadline.RunDeadlineSpent, (RUN_REFUSAL, [1], 1), id="the wait is cut to the end of the run"
        ),
    ],
)
def test_a_wait_is_cut_to_the_time_left_and_no_request_follows_the_end_of_its_deadline(
    scan, scripted_server, monkeypatch, run_seconds, failure_arrives_at, refusal_type, expected
):
    """ADVISORY-9, ADVISORY-34, SCANNER-20, REFUSAL-22: the retries spend the existing deadlines and add none; an
    attempt after the end of the download deadline or of the run sends no request and judges in that deadline's words."""
    if run_seconds is not None:
        monkeypatch.setattr(deadline, "RUN_DEADLINE_SECONDS", run_seconds)
    scripted_server.script = [GATEWAY_TIMEOUT]
    scripted_server.on_request = lambda: setattr(scan.state, "now", failure_arrives_at)
    scripted_server.open()
    refusal = scan()
    assert isinstance(refusal, refusal_type)
    actual = (str(refusal), scan.state.slept, len(scripted_server.requested))
    assert actual == expected


def test_a_download_whose_thread_dies_is_refused_at_once_in_its_own_words(scan):
    """ADVISORY-9: a request that stopped unexpectedly is not a failure to try again."""
    asked = []

    def dies(url, headers, deadline, timeout):
        asked.append(url)
        raise web.StoppedUnexpectedly("the request stopped on an unexpected error")

    refusal = scan(fetch=dies)
    assert isinstance(refusal, ScannerError)
    assert (str(refusal), len(asked), scan.state.slept) == (
        "the PyPI advisory database download stopped on an unexpected error", 1, [])


@pytest.mark.parametrize(
    "script",
    [[NOT_MODIFIED, GATEWAY_TIMEOUT], [GATEWAY_TIMEOUT, GATEWAY_TIMEOUT, GATEWAY_TIMEOUT, NOT_MODIFIED]],
    ids=["the failures after it", "as the last attempt"],
)
def test_a_not_modified_for_another_copy_and_the_failures_after_it_share_the_four_attempts(scan, scripted_server, script):
    """ADVISORY-9, ADVISORY-52: a 304 that does not name the copy costs one of the four attempts of the database, as the
    plain request after it does; as the last attempt it ends the download."""
    scan.keep_copy(DATABASE)
    scripted_server.script = script
    scripted_server.open()
    refusal = scan()
    assert isinstance(refusal, ScannerError)
    assert (str(refusal).endswith(" after 4 attempts"), len(scripted_server.requested)) == (True, 4)


@pytest.mark.parametrize(
    ("confirmation_arrives_at", "expected"),
    [
        pytest.param(None, (" after 4 attempts", 5, [3, 9, 27]), id="with four attempts of its own"),
        pytest.param(
            advisories.DATABASE_DOWNLOAD_DEADLINE_SECONDS - 1,
            (DOWNLOAD_REFUSAL, 2, [1]),
            id="within the same download deadline",
        ),
    ],
)
def test_the_plain_request_after_an_unreadable_copy_has_its_own_attempts_within_the_same_deadline(
    scan, scripted_server, confirmation_arrives_at, expected
):
    """ADVISORY-55: a confirmed copy that cannot be read is no copy; the plain request that follows has four attempts
    of its own and no new download deadline, and a server that fails it leaves the run refused, never clean."""
    scan.keep_copy(NOT_A_ZIP.encode())
    scripted_server.script = [CONFIRMED, GATEWAY_TIMEOUT]
    if confirmation_arrives_at is not None:
        scripted_server.on_request = lambda: setattr(scan.state, "now", confirmation_arrives_at)
    scripted_server.open()
    refusal = scan()
    assert isinstance(refusal, ScannerError)
    ending, requests, slept = expected
    observed = (str(refusal).endswith(ending), len(scripted_server.requested), scan.state.slept)
    assert observed == (True, requests, slept)
