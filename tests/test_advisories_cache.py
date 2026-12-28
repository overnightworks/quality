import json
import os
import stat
import zipfile
from functools import partial
from pathlib import Path

import pytest

from quality import advisories, process, web
from tests.support.advisories import (
    OSV,
    PublishedDatabases,
    advisory,
    copy_file,
    etag_of,
    reporting,
    tracked_lock_repo,
    uv_lock,
    zipped,
)
from tests.support.check import is_clean
from tests.support.door import check_door
from tests.support.scanners import OUTPUTS, fake_scanner

pytestmark = pytest.mark.integration

NPM_LOCK = "pnpm-lock.yaml"
NEW_ADVISORY = advisory("GHSA-dddd-eeee-ffff")
MISSING = object()


@pytest.fixture
def copy_of(cache_home):
    """Where the copy of an ecosystem's archive lives in this test's user cache directory."""
    cache = process.user_cache_directory({"XDG_CACHE_HOME": str(cache_home)})
    return lambda ecosystem="PyPI": advisories.cached_archive(cache, ecosystem)


@pytest.fixture
def run(build_repo, run_gate):
    """Runs the gate over a repository with a uv.lock; returns (exit code, output)."""
    repo = tracked_lock_repo(build_repo)
    return lambda: run_gate(repo)


@pytest.fixture
def scanned(served_scanners, tmp_path):
    """The archive osv-scanner finds in its database directory at each run, as its bytes; `before_reading` is shell
    that runs first."""
    seen = tmp_path / "scanned.zip"

    def watch(before_reading: str = "") -> Path:
        script = (
            'for argument; do case "$argument" in --local-db-path=*) database="${argument#--local-db-path=}";; esac; done\n'
            f'{before_reading}\ncp "$database/osv-scalibr/PyPI/all.zip" {seen}\n'
            + reporting(OUTPUTS / "osv-scanner-clean.json", 0)
        )
        fake_scanner(served_scanners, OSV, script)
        return seen

    return watch


def statuses(published_databases) -> list[int]:
    return [asked.status for asked in published_databases.asked]


def published_bytes(database_root: Path) -> bytes:
    return (database_root / "PyPI" / "all.zip").read_bytes()


def directory_of(copy: Path) -> dict[str, bytes]:
    """Every file beside `copy`, itself included, by name."""
    return {file.name: file.read_bytes() for file in copy.parent.iterdir()} if copy.parent.exists() else {}


def records_zip(*records: dict, compression: int = zipfile.ZIP_STORED) -> bytes:
    return zipped({f"{record['id']}.json": json.dumps(record) for record in records}, compression)


def patched(archive: bytes, offset: int, value: bytes) -> bytes:
    return archive[:offset] + value + archive[offset + len(value):]


def with_a_wrong_crc(archive: bytes) -> bytes:
    crc = archive.index(b"PK\x01\x02") + 16
    return patched(archive, crc, bytes([archive[crc] ^ 0xFF]))


def with_a_broken_stream(archive: bytes) -> bytes:
    data = 30 + int.from_bytes(archive[26:28], "little") + int.from_bytes(archive[28:30], "little")
    return patched(archive, data, b"\xff")  # a deflate block of the reserved type


def with_an_unknown_method(archive: bytes) -> bytes:
    return patched(archive, archive.index(b"PK\x01\x02") + 10, (99).to_bytes(2, "little"))


def with_an_encrypted_entry(archive: bytes) -> bytes:
    flags = archive.index(b"PK\x01\x02") + 8
    return patched(archive, flags, bytes([archive[flags] | 1]))


DAMAGES = [
    pytest.param(lambda archive: archive[:-30], id="cut short"),
    pytest.param(with_a_wrong_crc, id="a wrong CRC"),
    pytest.param(with_a_broken_stream, id="a broken compressed stream"),
    pytest.param(with_an_unknown_method, id="an unknown compression method"),
    pytest.param(with_an_encrypted_entry, id="an encrypted entry"),
]
WITH_AND_WITHOUT_A_COPY = pytest.mark.parametrize("with_copy", [False, True], ids=["without a copy", "with a copy"])


def test_an_unchanged_archive_is_not_downloaded_again(run, published_databases, copy_of, database_root):
    """ADVISORY-43, ADVISORY-44: the server confirms the copy: the second run sends the ETag the server sent, receives
    no body and judges as the first."""
    first, second = run(), run()
    archive = published_bytes(database_root)
    assert (first[0], second[0], is_clean(second[1])) == (0, 0, True)
    assert statuses(published_databases) == [200, 304]
    assert published_databases.asked[1].if_none_match == etag_of(archive)
    assert copy_of().read_bytes() == copy_file(etag_of(archive), archive)
    assert [stat.S_IMODE(level.stat().st_mode) for level in (copy_of().parent.parent, copy_of().parent)] == [0o700, 0o700]


@pytest.mark.parametrize("an_older_copy_is_put_back", [False, True], ids=["the archive changed", "an older copy was put back"])
def test_the_servers_newer_archive_is_scanned_and_replaces_the_copy(
    run, scanned, published_databases, publish_database, copy_of, database_root, an_older_copy_is_put_back
):
    """ADVISORY-44, ADVISORY-53: the server names another ETag than the copy's: the archive comes in full, is scanned,
    replaces the copy and is confirmed by the next run."""
    seen = scanned()
    run()
    older = copy_of().read_bytes()
    publish_database([NEW_ADVISORY])
    if an_older_copy_is_put_back:
        run()
        copy_of().write_bytes(older)
    code, _ = run()
    newer = published_bytes(database_root)
    assert (code, seen.read_bytes()) == (0, newer)
    assert directory_of(copy_of()) == {copy_of().name: copy_file(etag_of(newer), newer)}
    run()
    assert statuses(published_databases)[-2:] == [200, 304]


@pytest.mark.parametrize(
    "named", [lambda held, newer: newer, lambda held, newer: f"W/{held}"], ids=["another ETag", "the weak form of the copy's"]
)
def test_a_not_modified_that_names_another_etag_is_followed_by_a_plain_request(
    run, scanned, published_databases, publish_database, copy_of, database_root, named
):
    """ADVISORY-52: the copy is not confirmed: the archive the plain request brings is scanned and kept."""
    seen = scanned()
    run()
    held = etag_of(published_bytes(database_root))
    publish_database([NEW_ADVISORY])
    newer = published_bytes(database_root)
    stated = iter([named(held, etag_of(newer)), etag_of(newer)])
    published_databases.etag = lambda body: next(stated)
    published_databases.not_modified = lambda sent, current: sent is not None
    code, _ = run()
    assert (code, seen.read_bytes(), statuses(published_databases)) == (0, newer, [200, 304, 200])
    assert published_databases.asked[-1].if_none_match is None
    assert copy_of().read_bytes() == copy_file(etag_of(newer), newer)


def test_a_not_modified_without_an_etag_is_exit_2(run, published_databases, copy_of):
    """ADVISORY-45: the server names no copy, so it confirms none."""
    run()
    held = copy_of().read_bytes()
    published_databases.etag = lambda body: None
    published_databases.not_modified = lambda sent, current: True
    code, output = run()
    assert (code, "PyPI advisory database" in output, copy_of().read_bytes()) == (2, True, held)


@pytest.mark.parametrize(
    ("copied", "stated"),
    [
        pytest.param(None, lambda held: [held], id="without a copy"),
        pytest.param(lambda archive: archive, lambda held: ['"another"', held], id="after a 304 for another ETag"),
        pytest.param(lambda archive: b"not a zip", lambda held: [held, held], id="after an unreadable copy"),
    ],
)
def test_a_not_modified_to_a_request_that_sent_no_etag_is_exit_2_and_keeps_nothing(
    run, published_databases, copy_of, database_root, copied, stated
):
    """ADVISORY-45: a 304 to a plain request confirms nothing, though it names the ETag of a copy that exists."""
    archive = published_bytes(database_root)
    held = etag_of(archive)
    if copied is not None:
        copy_of().parent.mkdir(parents=True)
        copy_of().write_bytes(copy_file(held, copied(archive)))
    before = directory_of(copy_of())
    named = stated(held)
    in_turn = iter(named)
    published_databases.etag = lambda body: next(in_turn)
    published_databases.not_modified = lambda sent, current: True
    code, output = run()
    assert (code, "PyPI advisory database" in output, directory_of(copy_of())) == (2, True, before)
    assert statuses(published_databases) == [304] * len(named)


def test_a_server_that_does_not_answer_is_exit_2_even_with_a_valid_copy(run, monkeypatch, copy_of):
    """ADVISORY-45: a copy is never used unconfirmed."""
    run()
    held = copy_of().read_bytes()
    monkeypatch.setattr(advisories, "DATABASE_ROOT", "file:///no/such/root")
    code, output = run()
    assert (code, "PyPI advisory database" in output, copy_of().read_bytes()) == (2, True, held)


@WITH_AND_WITHOUT_A_COPY
@pytest.mark.parametrize(
    "etag", [None, 'W/"abc"', '""', "abc", '"a b"'], ids=["missing", "weak", "empty", "without quotes", "holds a space"]
)
def test_a_download_under_an_etag_quality_does_not_keep_is_judged_and_kept_nowhere(
    run, scanned, published_databases, publish_database, copy_of, database_root, etag, with_copy
):
    """ADVISORY-54: the archive is scanned, and the cache directory stays as it was."""
    seen = scanned()
    if with_copy:
        run()
        publish_database([NEW_ADVISORY])
    before = directory_of(copy_of())
    published_databases.etag = lambda body: etag
    code, _ = run()
    assert (code, seen.read_bytes(), directory_of(copy_of())) == (0, published_bytes(database_root), before)


@pytest.mark.parametrize(
    "etag",
    ['"-CKicn4fknbUCEAE="', '"0123456789ABCDEF0123456789ABCDEF"', '"../../x"', '"not-hex"', f'"{"0" * 32}"'],
    ids=["base64", "uppercase hex", "a path", "not hex", "another body's hash"],
)
def test_a_strong_etag_of_any_form_is_kept_with_its_archive_and_confirmed(
    run, published_databases, publish_database, copy_of, database_root, etag
):
    """ADVISORY-43, ADVISORY-54: an ETag is opaque: it is the copy's first line, never a name or a hash of the bytes."""
    run()
    publish_database([NEW_ADVISORY])
    published_databases.etag = lambda body: etag
    first, second = run(), run()
    assert (first[0], second[0], statuses(published_databases)) == (0, 0, [200, 200, 304])
    assert directory_of(copy_of()) == {copy_of().name: copy_file(etag, published_bytes(database_root))}


@pytest.mark.parametrize("damage", DAMAGES)
def test_a_confirmed_copy_that_cannot_be_read_whole_is_downloaded_again(
    run, scanned, published_databases, publish_database, copy_of, database_root, damage
):
    """ADVISORY-55: whatever its reading raises, such a copy is no copy: the server's archive is scanned and kept."""
    publish_database(archive=records_zip(advisory(), compression=zipfile.ZIP_DEFLATED))
    archive = published_bytes(database_root)
    copy_of().parent.mkdir(parents=True)
    copy_of().write_bytes(copy_file(etag_of(archive), damage(archive)))
    seen = scanned()
    code, _ = run()
    assert (code, seen.read_bytes(), statuses(published_databases)) == (0, archive, [304, 200])
    assert published_databases.asked[-1].if_none_match is None
    run()
    assert statuses(published_databases) == [304, 200, 304]


@WITH_AND_WITHOUT_A_COPY
@pytest.mark.parametrize("damage", DAMAGES)
def test_a_download_that_cannot_be_read_whole_is_exit_2_and_kept_nowhere(
    run, publish_database, copy_of, database_root, damage, with_copy
):
    """ADVISORY-11, ADVISORY-53: the refusal names the database, and the cache directory stays as it was."""
    publish_database(archive=records_zip(advisory(), compression=zipfile.ZIP_DEFLATED))
    if with_copy:
        run()
    before = directory_of(copy_of())
    publish_database(archive=damage(published_bytes(database_root)))
    code, output = run()
    assert (code, "PyPI advisory database" in output, directory_of(copy_of())) == (2, True, before)


@pytest.mark.parametrize(
    "held",
    [
        pytest.param(lambda archive: copy_file(etag_of(archive)[:-1], archive), id="a lost quote"),
        pytest.param(lambda archive: b'"\xff"\n' + archive, id="a byte that is not ASCII"),
        pytest.param(lambda archive: b"", id="an empty file"),
    ],
)
def test_a_copy_whose_first_line_is_no_etag_is_no_copy(run, published_databases, copy_of, database_root, held):
    """ADVISORY-51: the run asks with a plain request and keeps what it brings."""
    copy_of().parent.mkdir(parents=True)
    copy_of().write_bytes(held(published_bytes(database_root)))
    code, _ = run()
    assert (code, statuses(published_databases), published_databases.asked[0].if_none_match) == (0, [200], None)
    run()
    assert statuses(published_databases) == [200, 304]


def fifo_with_a_writer(path: Path, content: bytes) -> int:
    """A FIFO at `path` that holds `content`; the returned descriptor keeps it open."""
    os.mkfifo(path)
    writer = os.open(path, os.O_RDWR)
    os.write(writer, content)
    return writer


@pytest.mark.parametrize(
    "place",
    [
        pytest.param(lambda copy, content: copy.mkdir(), id="a directory"),
        pytest.param(lambda copy, content: os.mkfifo(copy), id="a FIFO without a writer"),
        pytest.param(fifo_with_a_writer, id="a FIFO whose writer wrote a whole copy"),
        pytest.param(lambda copy, content: copy.symlink_to(copy), id="a link to itself"),
        # reading the process's own memory from offset 0 fails after the open
        pytest.param(
            lambda copy, content: copy.symlink_to("/proc/self/mem"),
            id="a file whose read fails",
            marks=pytest.mark.skipif(not Path("/proc/self/mem").exists(), reason="needs Linux procfs"),
        ),
    ],
)
def test_a_cache_file_that_cannot_be_read_as_a_regular_file_is_no_copy(
    run, published_databases, copy_of, database_root, request, place
):
    """ADVISORY-51, ADVISORY-46: the run neither hangs nor fails: it asks with a plain request."""
    copy_of().parent.mkdir(parents=True)
    archive = published_bytes(database_root)
    writer = place(copy_of(), copy_file(etag_of(archive), archive))
    if writer is not None:
        request.addfinalizer(partial(os.close, writer))
    code, output = run()
    assert (code, is_clean(output), statuses(published_databases)) == (0, True, [200])
    assert published_databases.asked[-1].if_none_match is None


def test_the_archive_an_older_release_kept_is_neither_read_nor_changed(run, published_databases, copy_of, database_root):
    """ADVISORY-43: the copy is one file of its own name, and no other file beside it is touched."""
    older = copy_of().parent / "all.zip"
    older.parent.mkdir(parents=True)
    older.write_bytes(published_bytes(database_root))
    code, _ = run()
    assert (code, statuses(published_databases), published_databases.asked[0].if_none_match) == (0, [200], None)
    assert older.read_bytes() == published_bytes(database_root)


def test_a_copy_another_run_replaces_while_the_request_is_under_way_stays(
    run, scanned, published_databases, copy_of, database_root
):
    """ADVISORY-51, ADVISORY-56: the scanner gets the bytes read before the request, the file keeps the other run's."""
    seen = scanned()
    run()
    archive = published_bytes(database_root)
    others = copy_file('"another-run"', records_zip(NEW_ADVISORY))

    def replaced_meanwhile(sent, current):
        copy_of().write_bytes(others)
        return sent == current

    published_databases.not_modified = replaced_meanwhile
    code, _ = run()
    assert (code, statuses(published_databases)[-1], seen.read_bytes(), copy_of().read_bytes()) == (0, 304, archive, others)


def test_a_second_ecosystem_is_judged_on_its_own_etag(build_repo, run_gate, publish_database, published_databases):
    """One archive changed and one not: the changed one is downloaded and the other reused."""
    repo = build_repo({"uv.lock": uv_lock(), NPM_LOCK: "lockfileVersion: '9.0'\n"})
    publish_database(ecosystem="npm")
    run_gate(repo)
    publish_database([NEW_ADVISORY], ecosystem="npm")
    published_databases.asked.clear()
    code, _ = run_gate(repo)
    assert code == 0
    assert {(asked.path, asked.status) for asked in published_databases.asked} == {("/PyPI/all.zip", 304), ("/npm/all.zip", 200)}


def test_a_cache_directory_that_cannot_be_written_is_a_run_without_a_copy(run, published_databases, cache_home):
    """ADVISORY-46: a cache directory that cannot be created keeps no copy and changes no verdict."""
    blocker = cache_home / "overnightworks-quality"
    blocker.write_text("not a directory")
    results = [run(), run()]
    assert ([code for code, _ in results], statuses(published_databases), blocker.read_text()) == (
        [0, 0], [200, 200], "not a directory")
    assert all(is_clean(output) for _, output in results)


def test_without_a_usable_cache_base_every_run_downloads(build_repo, published_databases):
    """ADVISORY-50: with no absolute `XDG_CACHE_HOME` or `HOME`, no copy is kept and every run downloads."""
    repo = tracked_lock_repo(build_repo)
    codes = [check_door(repo, environment=os.environ | {"XDG_CACHE_HOME": "relative", "HOME": "also/relative"}) for _ in range(2)]
    assert (codes, statuses(published_databases)) == ([0, 0], [200, 200])
    assert not (repo / "relative").exists()
    assert not (repo / "also").exists()


@pytest.mark.parametrize(
    "archive",
    [b"not a zip", zipped({"readme.txt": "x"}), zipped({"a.json": "{not json"})],
    ids=["not a zip", "no advisory", "not json"],
)
def test_an_archive_that_cannot_be_used_is_never_kept(run, publish_database, copy_of, archive):
    """ADVISORY-53: an archive that is not a valid zip with an advisory is exit 2 and kept nowhere."""
    publish_database(archive=archive)
    code, _ = run()
    assert (code, copy_of().exists()) == (2, False)


def test_the_scanner_reads_the_verified_bytes_although_the_copy_changes_after_the_check(run, scanned, copy_of, database_root):
    """ADVISORY-56: osv-scanner reads a private copy of the checked bytes, so a change of the cache file during the scan changes nothing."""
    run()
    seen = scanned(before_reading=f"printf altered > {copy_of()}")
    code, _ = run()
    assert (code, seen.read_bytes(), copy_of().read_bytes()) == (0, published_bytes(database_root), b"altered")


def test_no_run_leaves_a_temporary_file_and_a_failed_replacement_keeps_no_copy(run, copy_of, monkeypatch):
    """ADVISORY-53, ADVISORY-46: the temporary file has its fixed prefix and goes on every exit path."""
    names = []

    def refused(source, destination):
        names.extend(path.name for path in Path(source).parent.iterdir())
        raise OSError("refused")

    monkeypatch.setattr(os, "replace", refused)
    code, _ = run()
    assert code == 0
    assert (len(names) == 1 and names[0].startswith(copy_of().name + process.CACHE_TEMPORARY_INFIX), list(copy_of().parent.iterdir())) == (True, [])


def test_each_origin_of_the_shared_server_serves_and_records_only_its_own_databases(
    database_server, published_databases, publish_database, database_root, tmp_path
):
    publish_database()
    other = PublishedDatabases(tmp_path / "other")

    def fetched(origin: str) -> bytes:
        return web.fetch(f"{origin}/PyPI/all.zip", {}, lambda error: LookupError(str(error)))[0]

    with database_server.serving(other) as origin:
        with pytest.raises(LookupError, match="404"):
            fetched(origin)
        assert fetched(advisories.DATABASE_ROOT) == published_bytes(database_root)

    assert (other.requested, published_databases.requested) == (["/PyPI/all.zip"], ["/PyPI/all.zip"])
