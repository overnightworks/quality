import contextlib
import datetime
import hashlib
import io
import json
import secrets
import shlex
import subprocess
import sys
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from pathlib import Path

from quality import advisories, scanners

OSV = scanners.OSV_SCANNER
LOCK_SCANNER = Path(__file__).with_name("lock_scanner.py")
ADVISORY_ID = "GHSA-aaaa-bbbb-cccc"
UV_LOCK_ALLOWANCE = {"identifier": ADVISORY_ID, "lock": "uv.lock", "item": "#116", "reason": "fixture"}
ADVISORY_LINK = f"{advisories.OSV_URL}{ADVISORY_ID}"
PACKAGE_NAME = "pyyaml"
VULNERABLE = ((PACKAGE_NAME, "5.3.1"),)
SAFE = (("pyyaml", "6.0.2"),)
FLOORED_WORD = "'pyyaml>=5.4'"  # the word a uv command names for VULNERABLE, which 5.4 fixes


def upgrade_fix(lock: str = "uv.lock", package: str = FLOORED_WORD) -> str:
    """The hint of `lock`'s kind for the shell word `package`, which is the fix of a lock at the repository root."""
    return advisories.lock_kind(lock).upgrade_hint.format(package=package)


def uv_lock(packages=VULNERABLE) -> str:
    registry = "".join(
        f'\n[[package]]\nname = "{name}"\nversion = "{version}"\nsource = {{ registry = "https://pypi.org/simple" }}\n'
        for name, version in packages
    )
    root = '[[package]]\nname = "demo"\nversion = "0.1.0"\nsource = { editable = "." }\n'
    return f'version = 1\nrequires-python = ">=3.12"\n\n{root}{registry}'


VIRTUAL_ROOT_ONLY = 'version = 1\n\n[[package]]\nname = "demo"\nversion = "0.1.0"\nsource = { virtual = "." }\n'


def advisory(
    identifier=ADVISORY_ID, *, fixed=("5.4",), aliases=("CVE-2020-1",), also_affected=(), package="pyyaml", ecosystem="PyPI",
    versions=(), cwes=(),
) -> dict:
    """An osv record; `versions` are the exact versions it lists beside its ranges, `cwes` the weaknesses it names."""
    ranges = [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}, {"fixed": version}]} for version in fixed]
    ranges = ranges or [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}]}]
    affected = {"package": {"name": package, "ecosystem": ecosystem}, "ranges": ranges}
    if versions:
        affected["versions"] = list(versions)
    record = {
        "schema_version": "1.9.0", "id": identifier, "modified": "2026-01-01T00:00:00Z", "aliases": list(aliases),
        "affected": [affected, *also_affected],
    }
    if cwes:
        record["database_specific"] = {"cwe_ids": list(cwes)}
    return record


def zipped(entries: dict[str, str], compression: int = zipfile.ZIP_STORED) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression) as archive:
        for name, text in entries.items():
            archive.writestr(name, text)
    return buffer.getvalue()


def etag_of(body: bytes) -> str:
    """The fake server's ETag of `body`: quality reads an ETag as opaque, so any strong one of the body's own serves."""
    return f'"{hashlib.sha256(body).hexdigest()[:32]}"'


def copy_file(etag: str, archive: bytes) -> bytes:
    """What a copy holds: the ETag on its first line, the archive's bytes after it."""
    return etag.encode() + b"\n" + archive


def write_copy(path: Path, content: bytes) -> None:
    """A copy file at `path` that holds `content`, in a cache directory that did not exist."""
    path.parent.mkdir(parents=True)
    path.write_bytes(content)


def reporting(report: Path, exit_code: int, stderr: str = "") -> str:
    """Shell for a fake osv-scanner that prints `report` (@LOCK@ read as the last lock passed) and exits."""
    return (
        f'for argument; do lock="${{argument#--lockfile=*:}}"; done\n'
        f'sed "s|@LOCK@|$lock|" {shlex.quote(str(report))}\necho {shlex.quote(stderr)} >&2\nexit {exit_code}'
    )


def reporting_by_content(table: Path) -> str:
    """Shell for a fake osv-scanner that answers by what each lock it is passed lists, after the table at `table`."""
    return f'exec {shlex.quote(sys.executable)} {shlex.quote(str(LOCK_SCANNER))} {shlex.quote(str(table))} "$@"'


def package_of(report: dict) -> dict:
    return report["results"][0]["packages"][0]


def tracked_lock_repo(build_repo, text: str = uv_lock()) -> Path:
    return build_repo({"uv.lock": text})


def allowance_config(
    identifier: str | None = "GHSA-462x-pgg6-55fp",
    lock: str | None = "speech/providers/qwen/uv.lock",
    until: datetime.date | str | None = datetime.date(2027, 1, 31),
    date: datetime.date | str | None = datetime.date(2026, 10, 21),
    item: str | None = "overnightworks/agent-presentator#371",
    reason: str | None = "gradio caps pillow<13; no image input",
) -> str:
    """One [[advisories.allow]] entry; a string is written as a TOML string, a date as a TOML date, None drops the key."""
    values = {"id": identifier, "lock": lock, "until": until, "date": date, "item": item, "reason": reason}
    entries = "".join(
        f"{key} = {value.isoformat() if isinstance(value, datetime.date) else json.dumps(value)}\n"
        for key, value in values.items() if value is not None
    )
    return "[[advisories.allow]]\n" + entries


def drop_fixed_versions(report: dict) -> None:
    for vulnerability in package_of(report)["vulnerabilities"]:
        for versions in vulnerability["affected"][0]["ranges"]:
            versions["events"] = [event for event in versions["events"] if "fixed" not in event]


def npm_report(package: str, affected_name: str, *, locked: str = "4.6.0"):
    """An edit of the finding fixture into an npm finding for `package` at `locked` whose osv record fixes `affected_name`."""
    def edit(report: dict) -> None:
        found = package_of(report)
        found["package"].update(name=package, ecosystem="npm", version=locked)
        found["vulnerabilities"][0]["affected"][0]["package"] = {"name": affected_name, "ecosystem": "npm"}
    return edit


def listing_only(*packages: tuple[str, str], ecosystem: str = "PyPI"):
    """An edit of the clean fixture into a report that lists these (name, version) packages and no advisory."""
    def edit(report: dict) -> None:
        listed = [{"package": {"name": name, "version": version, "ecosystem": ecosystem}} for name, version in packages]
        report["results"] = [{"source": {"path": "@LOCK@", "type": "lockfile"}, "packages": listed}]
    return edit


def linked_lock_repo(build_repo) -> Path:
    """uv.lock, and speech/uv.lock as a tracked link to it: two tracked names for one resolved file."""
    repo = build_repo({"uv.lock": uv_lock(), "speech/keep": "x\n"})
    (repo / "speech/uv.lock").symlink_to("../uv.lock")
    subprocess.run(["git", "-C", str(repo), "add", "speech/uv.lock"], check=True)
    return repo


@dataclass(frozen=True)
class Asked:
    """One request the published databases received: the file, the `If-None-Match` it sent, and the status it got."""

    path: str
    if_none_match: str | None
    status: int


class PublishedDatabases:
    """The advisory bucket: the files below `root` with `etag_of` their bytes as `ETag`, a 304 for an `If-None-Match`
    that names the file's ETag, a 404 for a missing file. `respond` answers a request of a loopback server.

    `etag` and `not_modified` are what a test changes to play a server that contradicts itself."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.asked: list[Asked] = []
        self.etag: Callable[[bytes], str | None] = etag_of
        self.not_modified: Callable[[str | None, str | None], bool] = lambda sent, current: sent is not None and sent == current

    @property
    def requested(self) -> list[str]:
        return [asked.path for asked in self.asked]

    @property
    def bodies_served(self) -> int:
        return sum(asked.status == HTTPStatus.OK for asked in self.asked)

    def respond(self, handler: BaseHTTPRequestHandler) -> None:
        path = handler.path
        sent = handler.headers.get("If-None-Match")
        file = self.root / path.lstrip("/")
        body = file.read_bytes() if file.is_file() else None
        etag = None if body is None else self.etag(body)
        if body is None:
            status = HTTPStatus.NOT_FOUND
        elif self.not_modified(sent, etag):
            status = HTTPStatus.NOT_MODIFIED
        else:
            status = HTTPStatus.OK
        self.asked.append(Asked(path, sent, status))
        handler.send_response(status)
        if etag is not None:
            handler.send_header("ETag", etag)
        payload = body if status == HTTPStatus.OK else b""
        handler.send_header("Content-Length", str(len(payload)))
        handler.end_headers()
        handler.wfile.write(payload)


class SharedDatabaseServer:
    """One loopback server's many database origins: `serving` gives a `PublishedDatabases` a path prefix of its own,
    which `respond` strips before it answers."""

    def __init__(self) -> None:
        self.origin = ""  # of the server that calls `respond`, set once it listens
        self._published: dict[str, PublishedDatabases] = {}

    def respond(self, handler: BaseHTTPRequestHandler) -> None:
        _, prefix, path = handler.path.split("/", 2)
        handler.path = f"/{path}"
        self._published[prefix].respond(handler)

    @contextlib.contextmanager
    def serving(self, databases: PublishedDatabases) -> Iterator[str]:
        prefix = secrets.token_hex(16)
        self._published[prefix] = databases
        try:
            yield f"{self.origin}/{prefix}"
        finally:
            del self._published[prefix]
