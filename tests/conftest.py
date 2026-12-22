import contextlib
import http.server
import json
import os
import shutil
import sys
import tempfile
import threading
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path, PosixPath, PurePosixPath

import pytest

from quality import advisories, checkout, cli
from quality import fleet as fleet_module

pytest.register_assert_rewrite("tests.support")  # before the first import of a support module, so its asserts are rewritten

from tests.support.advisories import PublishedDatabases, SharedDatabaseServer, advisory, zipped
from tests.support.door import check_door
from tests.support.fleet import (
    GITHUB_BASE_VARIABLE,
    GITHUB_REDIRECT,
    RELEASES,
    TEST_OWNER,
    Listing,
    dated,
    write_fleet,
)
from tests.support.git_repositories import make_repo
from tests.support.github_remote import with_github_remote
from tests.support.scanners import CLEAN_SCANS, OUTPUTS, fake_scanner, serving, write_mise
from tests.support.secrets import FAKE_KEY
from tests.support.terminal import PseudoTerminal
from tests.support.verdict import BaseCommitter, set_gate_variables
from tests.support.workflow_scripts import BLOCK_LINE, QUOTED_LINE, block_run, quoted_run

REAL_DATABASE_ROOT = advisories.DATABASE_ROOT
MISE_DIRECTORIES = (
    ("MISE_DATA_DIR", "XDG_DATA_HOME", ".local/share"),
    ("MISE_CACHE_DIR", "XDG_CACHE_HOME", ".cache"),
    ("MISE_STATE_DIR", "XDG_STATE_HOME", ".local/state"),
)
REAL_XDG_VARIABLES = {variable: os.environ.get(variable) for _, variable, _ in MISE_DIRECTORIES}
# The one owner of the audit events a test without the `integration` mark may not raise.
STARTING_EVENTS = frozenset(
    {
        "subprocess.Popen",
        "os.system",
        "os.posix_spawn",
        "os.exec",
        "os.spawn",
        "os.fork",
        "os.forkpty",
        "socket.connect",
        "socket.bind",
    }
)
EVENT_DETAIL_ARGUMENTS = {
    "subprocess.Popen": slice(0, 2),
    "os.system": slice(0, 1),
    "os.posix_spawn": slice(0, 2),
    "os.exec": slice(0, 2),
    "os.spawn": slice(1, 3),
    "socket.connect": slice(1, 2),
    "socket.bind": slice(1, 2),
}

# What an integration module gets without naming it, so no test of it reaches a real scanner or github.com by accident.
STAND_INS = pytest.mark.usefixtures("served_scanners", "unserved_github")

RepoBuilder = Callable[[dict[str, str]], Path]
Responder = Callable[[http.server.BaseHTTPRequestHandler], None]


# Exact built-in types whose repr is safe for the values these events carry; any other type, subclasses included, prints as its name.
REPRESENTABLE_TYPES = frozenset({int, float, bool, bytes, type(None), PurePosixPath, PosixPath})

_recording: list[tuple[str, tuple]] | None = None


def _record_starting_event(event: str, arguments: tuple) -> None:
    if event in STARTING_EVENTS and _recording is not None:
        _recording.append((event, arguments[EVENT_DETAIL_ARGUMENTS.get(event, slice(0, 0))]))  # never the environment: run_env puts a token there


sys.addaudithook(_record_starting_event)


@contextlib.contextmanager
def _unrecorded() -> Iterator[None]:
    """For a start that belongs to the worker, not to the test whose setup first needs it."""
    global _recording
    recording, _recording = _recording, None
    try:
        yield
    finally:
        _recording = recording


def _describe_value(value: object) -> str:
    """Never calls the value's own `__repr__`, which may raise."""
    if isinstance(value, str):
        return str.__repr__(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_describe_value(item) for item in value) + "]"
    if type(value) in REPRESENTABLE_TYPES:
        return repr(value)
    return f"<{type(value).__name__}>"


def _describe(event: str, detail: tuple) -> str:
    return f"{event} {', '.join(_describe_value(value) for value in detail)}" if detail else event


def _stop_recording_and_judge(item) -> None:
    global _recording
    events, _recording = _recording, None
    if events and not item.get_closest_marker("integration"):
        pytest.fail(
            f"a test without the integration mark started a process or opened a socket: {_describe(*events[0])}. "
            "Move a core test to the adapter's test module; any other module declares pytestmark = pytest.mark.integration.",
            pytrace=False,
        )


def pytest_pycollect_makeitem(collector):
    """Ahead of the module's items, so a test's own fake on PATH wins when its fixture is a parameter of the test.
    A fake from `usefixtures` or from an autouse fixture is set up before the stand-ins and loses."""
    if isinstance(collector, pytest.Module) and collector.get_closest_marker("integration") and STAND_INS.mark not in collector.own_markers:
        collector.add_marker(STAND_INS)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_setup(item):
    global _recording
    _recording = []
    try:
        return (yield)
    except (pytest.skip.Exception, pytest.xfail.Exception):  # a skipped or xfailed setup never reaches the call phase
        _stop_recording_and_judge(item)
        raise


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item):
    try:
        return (yield)
    finally:
        _stop_recording_and_judge(item)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_teardown(item):
    global _recording
    _recording = None
    return (yield)


@pytest.fixture(autouse=True)
def isolated_git_config(monkeypatch):
    """Fixture repositories never see the developer's global git config, hooks included."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


@pytest.fixture(params=[(block_run, BLOCK_LINE), (quoted_run, QUOTED_LINE)], ids=["literal block", "quoted"])
def scalar(request) -> tuple[Callable[[str], str], int]:
    """How a one-line script stands in a workflow, and the line of its finding."""
    return request.param


@pytest.fixture(autouse=True)
def local_door(monkeypatch):
    """Under GitHub Actions the door stops workflow commands; tests that expect the local door must not inherit that."""
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)


@pytest.fixture(autouse=True)
def no_runner_event(monkeypatch):
    """Under GitHub Actions the runner names the event; a test that judges a run names its own."""
    monkeypatch.delenv("GITHUB_EVENT_NAME", raising=False)


@pytest.fixture
def summary(tmp_path, monkeypatch) -> Path:
    """The step summary path `verdict` and `report` would write; `check` writes none, so it stays absent after a check."""
    path = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(path))
    return path


@pytest.fixture
def fixture_origin() -> str | None:
    """The `owner/name` of the GitHub remote `origin` that `build_repo` gives its repository, since the naming rule
    refuses a checkout without one; a test module that writes names for the rule to judge overrides it, and None
    leaves the repository with no remote."""
    return "acme/guidance"


@pytest.fixture
def build_repo(tmp_path: Path, fixture_origin: str | None) -> RepoBuilder:
    def build(files: dict[str, str]) -> Path:
        repo = make_repo(tmp_path, files)
        return repo if fixture_origin is None else with_github_remote(repo, fixture_origin)

    return build


@pytest.fixture
def keyed_repo(build_repo) -> Path:
    return build_repo({"config.txt": f"aws_access_key_id = {FAKE_KEY}\n"})


@pytest.fixture
def clean_repo(build_repo) -> Path:
    return build_repo({"README.md": "x\n"})


@pytest.fixture
def elsewhere(tmp_path_factory) -> Path:
    """A scratch directory outside every fixture repository."""
    return tmp_path_factory.mktemp("elsewhere")


@pytest.fixture
def own_home(tmp_path_factory, monkeypatch) -> Path:
    """A home folder of the test's own, set as `HOME`, so no folder of the test reads as the developer's `~`."""
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    return home


@pytest.fixture
def use_mise(tmp_path_factory, monkeypatch):
    """`use_mise(body)` puts a `mise` that runs `body` (shell) first on PATH and returns its directory."""

    def put(body: str) -> Path:
        directory = tmp_path_factory.mktemp("fake-mise")
        write_mise(directory, body)
        monkeypatch.setenv("PATH", f"{directory}:{os.environ['PATH']}")
        return directory

    return put


@pytest.fixture
def path_without_mise(tmp_path_factory, monkeypatch):
    """A PATH that holds git and nothing else, so no mise is found whatever the machine has installed."""
    directory = tmp_path_factory.mktemp("only-git")
    (directory / "git").symlink_to(shutil.which("git"))
    monkeypatch.setenv("PATH", str(directory))


@pytest.fixture
def served_scanners(tmp_path_factory, monkeypatch, publish_database) -> Path:
    """The directory whose clean fake gitleaks, actionlint and osv-scanner a fake `mise` on PATH serves, so no
    integration test reaches a real scanner or the network by accident; a valid advisory database for each ecosystem is
    published locally for the same reason."""
    toolchain = tmp_path_factory.mktemp("toolchain")
    directory = toolchain / "scanners"
    directory.mkdir()
    for name, on_scan in CLEAN_SCANS.items():
        fake_scanner(directory, name, on_scan)
    write_mise(toolchain / "bin", serving(directory))
    monkeypatch.setenv("PATH", f"{toolchain / 'bin'}:{os.environ['PATH']}")
    for ecosystem in sorted({kind.ecosystem for kind in advisories.LOCK_KINDS.values()}):
        publish_database(ecosystem=ecosystem)
    return directory


@pytest.fixture(autouse=True)
def cache_home(tmp_path_factory, monkeypatch) -> Path:
    """The user cache directory of this test, so no run reads or leaves a copy of another; mise's own directories are
    pinned to the real ones by `installed_scanners`."""
    directory = tmp_path_factory.mktemp("cache-home")
    monkeypatch.setenv("XDG_CACHE_HOME", str(directory))
    return directory


@pytest.fixture
def installed_scanners(served_scanners, monkeypatch) -> None:
    """The real mise and the real scanners it installed from quality's manifest.

    mise keeps its installs under the user's home, which some tests move; its directories are pinned first.
    """
    fake_mise_directory = str(served_scanners.parent / "bin")
    on_path = [entry for entry in os.environ["PATH"].split(os.pathsep) if entry != fake_mise_directory]
    monkeypatch.setenv("PATH", os.pathsep.join(on_path))
    for variable, xdg_variable, fallback in MISE_DIRECTORIES:
        default = Path(REAL_XDG_VARIABLES[xdg_variable] or Path.home() / fallback) / "mise"
        monkeypatch.setenv(variable, os.environ.get(variable, str(default)))


@pytest.fixture
def live_database(monkeypatch) -> None:
    """The advisory database the gate reads is the real one, over the network."""
    monkeypatch.setattr(advisories, "DATABASE_ROOT", REAL_DATABASE_ROOT)


@pytest.fixture
def fake_git(tmp_path_factory, monkeypatch):
    """Puts a `git` first on PATH that runs every `preamble` (shell) installed so far, in order, and then the real git;
    it lies outside the test's `tmp_path`, which a repository a test builds there would track."""
    real_git = shutil.which("git")
    fake_bin = tmp_path_factory.mktemp("fake-git")
    preambles: list[str] = []

    def install(preamble: str) -> None:
        if not preambles:
            monkeypatch.setenv("PATH", f"{fake_bin}:{os.environ['PATH']}")
        preambles.append(preamble)
        (fake_bin / "git").write_text("#!/bin/sh\n" + "\n".join(preambles) + f'\nexec {real_git} "$@"\n')
        (fake_bin / "git").chmod(0o755)

    return install


@pytest.fixture
def run_env(monkeypatch, build_repo, tmp_path):
    repo = build_repo({"quality/config.toml": '[gate]\nmandatory_jobs = ["checks"]\n'})
    summary = tmp_path / "summary.md"
    set_gate_variables(monkeypatch)
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.chdir(repo)
    return repo, summary


@pytest.fixture
def pull_request(monkeypatch, run_env):
    """The repository and the step that commits `base` as the pull request's base baseline; `commit_base.merge()` makes
    the checkout the merge a verdict job checks out."""
    repo, _ = run_env
    return repo, BaseCommitter(monkeypatch, repo)


def _loopback_server(respond: Responder) -> tuple[http.server.ThreadingHTTPServer, str]:
    """A server on a free loopback port that answers every GET with `respond`, and its origin."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            respond(self)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()  # a short poll keeps `shutdown` from waiting half a second
    return server, f"http://127.0.0.1:{server.server_address[1]}"


@pytest.fixture
def stub_server():
    """`serve(responder)` starts a loopback server and returns its origin and the headers of each request it got."""
    servers = []

    def serve(responder: Responder) -> tuple[str, list[dict[str, str]]]:
        heard: list[dict[str, str]] = []

        def respond(handler: http.server.BaseHTTPRequestHandler) -> None:
            heard.append(dict(handler.headers))
            responder(handler)

        server, origin = _loopback_server(respond)
        servers.append(server)
        return origin, heard

    yield serve
    for server in servers:
        server.shutdown()
        server.server_close()


@pytest.fixture(scope="session")
def database_server() -> Iterator[SharedDatabaseServer]:
    """The one server of this worker for `published_databases`, so no test pays for a start and a shutdown of its own."""
    databases = SharedDatabaseServer()
    with _unrecorded():
        server, databases.origin = _loopback_server(databases.respond)
    yield databases
    server.shutdown()
    server.server_close()


PublicRepo = Callable[..., str]


@pytest.fixture
def fleet_report(capsys, tmp_path, public, monkeypatch) -> Callable[..., tuple[int, str]]:
    """Runs `quality report` in a folder whose fleet file lists the given `owner/name`s."""

    def run(*repositories: str, tags: fleet_module.TagReader = lambda: dated(RELEASES), now: datetime | None = None) -> tuple[int, str]:
        monkeypatch.chdir(write_fleet(tmp_path / "fleet", repositories))
        code = cli.main(["report"], release_tags=tags, fetch_listing=Listing({}), **({} if now is None else {"now": lambda: now}))
        return code, capsys.readouterr().out

    return run


@pytest.fixture
def scratch(tmp_path, monkeypatch) -> Path:
    """The directory every temporary clone is made in, so a test can see what is left behind."""
    directory = tmp_path / "scratch"
    directory.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(directory))
    return directory


@pytest.fixture
def remotes(tmp_path) -> Path:
    """The directory standing in for github.com: `<owner>/<name>` lies at `remotes/<owner>/<name>`."""
    return tmp_path / "remotes"


@pytest.fixture
def github_base(remotes, monkeypatch) -> None:
    """Where `https://github.com/` is served from; a test may point it at a local HTTP host instead."""
    monkeypatch.setenv(GITHUB_BASE_VARIABLE, f"{remotes}/")


@pytest.fixture
def unserved_github(fake_git, github_base) -> None:
    """Looks up below `remotes` every git call that names `https://github.com/`, where nothing is served unless a test
    serves it, so no such call reaches github.com by accident."""
    fake_git(GITHUB_REDIRECT)


@pytest.fixture
def public(remotes, scratch, github_base) -> PublicRepo:
    """Serves a repository as `https://github.com/<owner>/<name>`, which the report clones as it clones a public one.
    A repository nobody served fails with git exit 128 and never reaches the network."""

    def build(name: str, files: dict[str, str], owner: str = TEST_OWNER) -> str:
        directory = remotes / owner / name
        directory.mkdir(parents=True)
        make_repo(directory, files)
        return f"{owner}/{name}"

    return build


@pytest.fixture
def missing(public) -> str:
    return f"{TEST_OWNER}/gone"


@pytest.fixture
def published_databases(tmp_path_factory, monkeypatch, database_server) -> Iterator[PublishedDatabases]:
    """The advisory database root a loopback server gives the gate instead of the live one; nothing is published in
    it."""
    databases = PublishedDatabases(tmp_path_factory.mktemp("osv-database"))
    with database_server.serving(databases) as origin:
        monkeypatch.setattr(advisories, "DATABASE_ROOT", origin)
        yield databases


@pytest.fixture
def database_root(published_databases) -> Path:
    """The directory whose files `published_databases` serves."""
    return published_databases.root


@pytest.fixture
def publish_database(database_root):
    """Publishes an ecosystem's archive at the local database root (PyPI unless told otherwise)."""

    def publish(records=None, archive: bytes | None = None, ecosystem: str = "PyPI") -> None:
        records = [advisory()] if records is None else records
        archive = zipped({f"{record['id']}.json": json.dumps(record) for record in records}) if archive is None else archive
        (database_root / ecosystem).mkdir(exist_ok=True)
        (database_root / ecosystem / "all.zip").write_bytes(archive)

    return publish


@pytest.fixture
def run_gate(capsys, served_scanners):
    """Runs the gate over a repository and returns (exit code, all output); no output names the checkout or the scanner
    directory."""
    def run(repo: Path) -> tuple[int, str]:
        code = check_door(repo)
        captured = capsys.readouterr()
        output = captured.out + captured.err
        assert str(repo) not in output
        assert str(repo).lstrip("/") not in output
        assert str(served_scanners) not in output
        assert str(served_scanners).lstrip("/") not in output
        return code, captured.out + captured.err
    return run


@pytest.fixture
def edited_report(tmp_path_factory):
    """Writes the scanner-output fixture, edited, outside the fixture repository."""
    def write(fixture: str, edit) -> Path:
        report = json.loads((OUTPUTS / fixture).read_text())
        edit(report)
        path = tmp_path_factory.mktemp("report") / "report.json"
        path.write_text(json.dumps(report))
        return path
    return write


@pytest.fixture
def gate_clone(public):
    """The gate's own repository, served from a local repository holding `files`; returns its name."""

    def build(files: dict[str, str]) -> str:
        owner, name = checkout.GATE_REPOSITORY.split("/")
        return public(name, files, owner=owner)

    return build


@pytest.fixture
def window() -> Iterator[Callable[[int], PseudoTerminal]]:
    """Opens a pseudo-terminal of the given width; every one still open is closed at teardown."""
    opened: list[PseudoTerminal] = []

    def open_window(columns: int) -> PseudoTerminal:
        opened.append(PseudoTerminal(columns))
        return opened[-1]

    yield open_window
    for terminal in opened:
        terminal.close()
