import errno
import http.client
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request
from http import HTTPStatus

import pytest

from quality import web
from quality.deadline import Deadline
from quality.report import CannotJudge
from tests.support.check import clock_past_the_deadline
from tests.support.http_errors import raised_status

pytestmark = pytest.mark.integration


def within(seconds: float) -> Deadline:
    return Deadline(time.monotonic() + seconds, time.monotonic)


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (TimeoutError(), True),
        (urllib.error.URLError(TimeoutError()), True),
        (urllib.error.URLError(ConnectionRefusedError()), False),
        (OSError(), False),
    ],
)
def test_recognises_which_transport_failures_ran_out_of_time(error, expected):
    """A timeout is told apart from other transport failures, also when it arrives wrapped in a URLError."""
    assert web.timed_out(error) is expected


def test_a_redirect_is_refused_and_its_target_hears_nothing(stub_server):
    """The credential `fetch` sends must never follow a redirect to another host."""
    target, target_heard = stub_server(lambda handler: (handler.send_response(200), handler.end_headers()))

    def redirect(handler):
        handler.send_response(302)
        handler.send_header("Location", f"{target}/elsewhere")
        handler.end_headers()

    origin, origin_heard = stub_server(redirect)
    refused = CannotJudge("refused")
    with pytest.raises(CannotJudge) as raised:
        web.fetch(f"{origin}/listing", {"Authorization": "Bearer dummy-token"}, lambda error: refused)
    assert (raised.value, len(origin_heard), target_heard) == (refused, 1, [])


DEADLINE_SECONDS = 1.0
MARGIN_SECONDS = 0.7  # what scheduling of the worker threads may add to a deadline
DRIP_SECONDS = 0.9  # shorter than the deadline, so no single socket operation of `timeout` runs out


def drips_the_body(handler, release) -> None:
    handler.send_response(200)
    handler.send_header("Content-Length", "100")
    handler.end_headers()
    for _ in range(10):
        if release.wait(DRIP_SECONDS):
            return
        handler.wfile.write(b"x")
        handler.wfile.flush()


def drips_the_headers(handler, release) -> None:
    handler.wfile.write(b"HTTP/1.0 200 OK\r\n")
    handler.wfile.flush()
    for _ in range(4):
        if release.wait(DRIP_SECONDS):
            return
        handler.wfile.write(b"X-Drip: 1\r\n")
        handler.wfile.flush()
    handler.wfile.write(b"\r\n")


@pytest.mark.parametrize("respond", [drips_the_body, drips_the_headers], ids=["body", "headers"])
def test_a_server_that_drips_ends_at_the_deadline_though_every_socket_operation_is_in_time(stub_server, respond):
    """SONAR-115: the deadline ends the read however the bytes arrive; the operation timeout is far longer than it"""
    release = threading.Event()
    origin, _ = stub_server(lambda handler: respond(handler, release))
    started = time.monotonic()
    deadline = Deadline(started + DEADLINE_SECONDS, time.monotonic)
    try:
        with pytest.raises(web.CutAtDeadline):
            web.fetch_within(f"{origin}/zip", {}, deadline, timeout=15)
    finally:
        release.set()
    assert time.monotonic() - started < DEADLINE_SECONDS + MARGIN_SECONDS


def test_a_body_that_arrives_whole_within_the_deadline_is_returned_as_sent(stub_server):
    """SONAR-115: the body is returned as the server sent it"""
    body = b"abc" * (1 << 20)

    def answer(handler):
        handler.send_response(200)
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)

    origin, _ = stub_server(answer)
    assert web.fetch_within(f"{origin}/zip", {}, within(30))[0] == body


def test_an_error_answer_is_raised_as_its_status(stub_server):
    """SONAR-115: a failure of the request is raised to the caller, not an error of the thread that made it"""
    origin, _ = stub_server(lambda handler: (handler.send_response(HTTPStatus.NOT_FOUND), handler.end_headers()))
    deadline = within(30)
    with pytest.raises(urllib.error.HTTPError) as raised:
        web.fetch_within(f"{origin}/zip", {}, deadline)
    assert raised.value.code == HTTPStatus.NOT_FOUND


def status_from_fetch(url):
    with pytest.raises(CannotJudge) as raised:
        web.fetch(url, {}, lambda error: CannotJudge("refused"))
    return raised.value.__cause__


def status_from_fetch_within(url):
    deadline = within(30)
    with pytest.raises(urllib.error.HTTPError) as raised:
        web.fetch_within(url, {}, deadline)
    return raised.value


@pytest.mark.parametrize("request_status", [status_from_fetch, status_from_fetch_within], ids=["fetch", "fetch_within"])
def test_a_status_answer_is_closed_when_it_is_raised(stub_server, request_status):
    """A raised status holds no open response for the garbage collector to finalise."""
    origin, _ = stub_server(lambda handler: (handler.send_response(HTTPStatus.NOT_FOUND), handler.end_headers()))
    assert request_status(origin).fp.closed


def drips_forever(handler, release, client_gone) -> None:
    handler.send_response(200)
    handler.send_header("Content-Length", "100000")
    handler.end_headers()
    try:
        while not release.wait(0.05):
            handler.wfile.write(b"x")
            handler.wfile.flush()
    except OSError:
        client_gone.set()


def drips_a_chunk_size(handler, release, client_gone) -> None:
    handler.send_response(200)
    handler.send_header("Transfer-Encoding", "chunked")
    handler.end_headers()
    try:
        handler.wfile.write(b"1;")
        while not release.wait(0.05):
            handler.wfile.write(b"x")
            handler.wfile.flush()
    except OSError:
        client_gone.set()


@pytest.mark.parametrize("respond", [drips_forever, drips_a_chunk_size], ids=["length", "chunked"])
def test_the_thread_of_a_read_that_ran_past_the_deadline_closes_its_connection_by_itself(stub_server, respond):
    """SONAR-115: every read of the thread is bounded by the time left, so the abandoned thread ends without the caller's help"""
    release, client_gone = threading.Event(), threading.Event()
    origin, _ = stub_server(lambda handler: respond(handler, release, client_gone))
    deadline = within(DEADLINE_SECONDS)
    try:
        with pytest.raises(web.CutAtDeadline):
            web.fetch_within(f"{origin}/zip", {}, deadline, timeout=15)
        ended_by_itself = client_gone.wait(MARGIN_SECONDS)
    finally:
        release.set()
    assert ended_by_itself


def test_a_body_that_ends_short_of_its_length_is_refused(stub_server):
    """SONAR-115: a truncated body is raised, never a shorter body returned as whole"""

    def answer(handler):
        handler.send_response(200)
        handler.send_header("Content-Length", "100")
        handler.end_headers()
        handler.wfile.write(b"x" * 10)

    origin, _ = stub_server(answer)
    deadline = within(30)
    with pytest.raises(http.client.IncompleteRead):
        web.fetch_within(f"{origin}/zip", {}, deadline)


def test_a_read_that_starts_after_the_deadline_asks_nobody():
    """SONAR-115: a spent deadline ends the read before a request goes out"""
    with pytest.raises(web.CutAtDeadline):
        web.fetch_within("http://unreachable.invalid/zip", {}, Deadline(10.0, lambda: 10.0))


def never_answers(stub_server, monkeypatch, release) -> str:
    origin, _ = stub_server(lambda handler: release.wait())
    return origin


def sends_the_headers_and_no_body(stub_server, monkeypatch, release) -> str:
    def respond(handler):
        handler.send_response(200)
        handler.send_header("Content-Length", "100")
        handler.end_headers()
        release.wait()

    origin, _ = stub_server(respond)
    return origin


def never_resolves_the_name(stub_server, monkeypatch, release) -> str:
    def lookup(*_arguments, **_options):
        release.wait()
        raise socket.gaierror

    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    return "http://stalled.invalid"


def spent_once_the_request_has_started() -> Deadline:
    return Deadline(30.0, clock_past_the_deadline())


def never_advancing() -> Deadline:
    return Deadline(0.05, lambda: 0.0)


@pytest.mark.parametrize(
    ("stall", "deadline_of", "timeout"),
    [
        (never_answers, spent_once_the_request_has_started, 0.05),
        (sends_the_headers_and_no_body, spent_once_the_request_has_started, 15),
        (never_resolves_the_name, never_advancing, 15),
    ],
    ids=["a socket wait ends and the deadline is spent", "spent before a receive of the body", "a name lookup outlasts the wait"],
)
def test_a_request_that_gets_no_answer_in_time_is_cut_at_the_deadline(stub_server, monkeypatch, stall, deadline_of, timeout):
    """SONAR-115: whichever thread notices the deadline first, the caller gets `CutAtDeadline`, not a bare `TimeoutError`"""
    release = threading.Event()
    url = stall(stub_server, monkeypatch, release)
    deadline = deadline_of()
    try:
        with pytest.raises(web.CutAtDeadline):
            web.fetch_within(f"{url}/zip", {}, deadline, timeout=timeout)
    finally:
        release.set()


def test_a_thread_that_dies_without_an_outcome_is_stopped_unexpectedly_at_once(monkeypatch):
    """SONAR-115, ADVISORY-9: a failure nobody anticipated ends the read with its own error long before the deadline"""
    reported = []
    monkeypatch.setattr(threading, "excepthook", lambda arguments: reported.append(arguments.exc_type))
    started = time.monotonic()
    deadline = within(30)
    with pytest.raises(web.StoppedUnexpectedly):
        web.fetch_within("http://unreachable.invalid/zip", {"X-Header": "a\nb"}, deadline)  # a header the connection refuses is no OSError
    assert (reported, time.monotonic() - started < MARGIN_SECONDS) == ([ValueError], True)


REFUSED_URLS = [
    pytest.param("file:///etc/passwd", id="file"),
    pytest.param("ftp://example.invalid/archive", id="ftp"),
    pytest.param("data:text/plain,hello", id="data"),
    pytest.param("unserved://database", id="unknown scheme"),
    pytest.param("/etc/passwd", id="no scheme"),
    pytest.param("http:/a.example/x://evil.example/p", id="host only after a later separator"),
    pytest.param("https:/a.example/?next=http://elsewhere.invalid/", id="next page named in the query"),
    pytest.param("http://[::1/x", id="unparsable host"),
]


@pytest.fixture
def nothing_is_opened(monkeypatch):
    """Any attempt to open a connection fails the test."""
    def opener_that_must_not_be_built(*_handlers):
        pytest.fail("the transport built an opener for a scheme it refuses")

    monkeypatch.setattr(urllib.request, "build_opener", opener_that_must_not_be_built)


@pytest.mark.usefixtures("nothing_is_opened")
@pytest.mark.parametrize("url", REFUSED_URLS)
def test_a_url_but_an_http_or_https_url_with_a_host_is_the_callers_unreadable_error_and_opens_nothing(url):
    """A url that is not http(s):// followed by a host is the caller's `unreadable` error; no request is made and no header is sent."""
    unreadable = CannotJudge("unreadable")
    with pytest.raises(CannotJudge) as raised:
        web.fetch(url, {"Authorization": "Bearer dummy-token"}, lambda error: unreadable)
    assert raised.value is unreadable


@pytest.mark.usefixtures("nothing_is_opened")
@pytest.mark.parametrize("url", REFUSED_URLS)
def test_a_url_but_an_http_or_https_url_with_a_host_fails_a_bounded_read_at_once_and_no_retry_repeats_it(url):
    """`fetch_within` raises the refusal as a transport failure that is not transient."""
    deadline = within(30)
    with pytest.raises(urllib.error.URLError) as raised:
        web.fetch_within(url, {}, deadline)
    assert web.is_transient(raised.value) is False


@pytest.mark.parametrize("spelling", [str.upper, str.lower], ids=["upper case", "lower case"])
def test_the_scheme_is_read_whatever_its_case(stub_server, spelling):
    """`HTTP://` is the scheme `http`: the page is read as sent."""
    origin, _ = stub_server(lambda handler: (handler.send_response(200), handler.send_header("Content-Length", "2"), handler.end_headers(), handler.wfile.write(b"ok")))
    scheme, locator = origin.split("://")
    assert web.fetch(f"{spelling(scheme)}://{locator}/page", {}, lambda error: error)[0] == b"ok"


def status(code: int, expected: bool, label: str):
    return pytest.param(raised_status(code, label), expected, id=f"{code} {label}")


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        status(HTTPStatus.TOO_MANY_REQUESTS, True, "busy"),
        status(HTTPStatus.GATEWAY_TIMEOUT, True, "late"),
        status(599, True, "last server error"),
        status(HTTPStatus.NOT_FOUND, False, "missing"),
        status(HTTPStatus.FOUND, False, "moved"),
        pytest.param(urllib.error.URLError(ConnectionRefusedError()), True, id="refused connection"),
        pytest.param(ConnectionResetError(), True, id="reset connection"),
        pytest.param(TimeoutError(), True, id="timeout"),
        pytest.param(urllib.error.URLError(socket.gaierror()), True, id="name that does not resolve"),
        pytest.param(http.client.IncompleteRead(b""), True, id="body cut short"),
        pytest.param(urllib.error.URLError(OSError(errno.ENETUNREACH, "unreachable")), True, id="unreachable network"),
        pytest.param(OSError(errno.EHOSTUNREACH, "no route"), True, id="unreachable host"),
        pytest.param(urllib.error.URLError(ssl.SSLCertVerificationError()), False, id="certificate failure"),
        pytest.param(urllib.error.URLError("unknown url type"), False, id="url of no known type"),
        pytest.param(OSError(), False, id="other os error"),
        pytest.param(http.client.BadStatusLine("x"), False, id="other http failure"),
        pytest.param(web.StoppedUnexpectedly(), False, id="thread that died"),
    ],
)
def test_which_transport_failures_may_not_come_again(error, expected):
    """ADVISORY-9: transient failures are retried, a certificate failure, a missing file and a redirect are not"""
    assert web.is_transient(error) is expected
