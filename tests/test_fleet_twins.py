"""Unit tests for `quality.fleet_twins`: discovery, GraphQL freshness, config/package reading, cache and formatting."""

import io
import json
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from quality import checkout, fleet, fleet_twins, fleet_twins_index, fleet_twins_shapes, gh, output, process
from quality.fleet_twins import CachedBlob, LocalClone, SearchTarget, TwinsPorts
from quality.fleet_twins_format import TwinsKind
from quality.report import CannotJudge, Command

pytestmark = pytest.mark.integration

CERT_PY = (
    b"def write_self_signed_certificate(target_path, hostname, days=365):\n"
    b"    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)\n"
    b"    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, hostname)])\n"
    b"    builder = x509.CertificateBuilder()\n"
    b"    builder = builder.subject_name(subject)\n"
    b"    builder = builder.issuer_name(subject)\n"
    b"    builder = builder.public_key(private_key.public_key())\n"
    b"    builder = builder.serial_number(x509.random_serial_number())\n"
    b"    builder = builder.not_valid_before(datetime.now(UTC))\n"
    b"    builder = builder.not_valid_after(datetime.now(UTC) + timedelta(days=days))\n"
    b"    cert_bytes = builder.sign(private_key, hashes.SHA256()).public_bytes(Encoding.PEM)\n"
    b"    key_bytes = private_key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())\n"
    b"    target_path.write_bytes(cert_bytes + key_bytes)\n"
    b"    return target_path\n"
)

CERT_PY_VARIANT = CERT_PY.replace(b"subject", b"identity").replace(b"write_self_signed_certificate", b"make_loopback_certificate")

TS_ACCOUNT = (
    b"export async function readSignedInAccount(endpoint: string, token: string): Promise<Account | null> {\n"
    b"  if (!endpoint || !token) {\n"
    b"    return null;\n"
    b"  }\n"
    b"  const headers = { Authorization: `Bearer ${token}`, Accept: 'application/json' };\n"
    b"  const response = await fetch(`${endpoint}/session/account`, { headers });\n"
    b"  if (response.status === 401 || response.status === 403) {\n"
    b"    return null;\n"
    b"  }\n"
    b"  if (!response.ok) {\n"
    b"    throw new Error(`account request failed with ${response.status}`);\n"
    b"  }\n"
    b"  const payload = await response.json();\n"
    b"  const label = payload.displayName ?? payload.email ?? 'anonymous';\n"
    b"  return { accountId: payload.sub, label, roles: payload.roles ?? [] };\n"
    b"}\n"
)


def channels_pair() -> tuple[output.Channels, io.StringIO, io.StringIO]:
    out, err = io.StringIO(), io.StringIO()
    return output.Channels(output.Channel(out, False, None), output.Channel(err, False, None)), out, err


def fake_ports(
    work_root: Path,
    clones: Mapping[str, LocalClone],
    trees: Mapping[Path, Mapping[str, bytes]],
    *,
    commits: Mapping[tuple[Path, str], str] = (),
    branches: Mapping[Path, str] = (),
    fleet_spec: fleet.Fleet | None = None,
    origin: str | None = "overnightworks/alpha",
    diffs: Sequence[checkout.Difference] = (),
    base_blobs: Mapping[str, bytes] = (),
    tracked: Sequence[str] = (),
) -> TwinsPorts:
    commit_map = dict(commits)
    branch_map = dict(branches)

    def list_blobs(clone: Path, _commit: str) -> dict[str, str]:
        return {path: f"blob-{abs(hash(content))}" for path, content in trees[clone].items()}

    def read_blobs(clone: Path, _commit: str, paths: Sequence[str]) -> dict[str, bytes]:
        return {path: trees[clone][path] for path in paths if path in trees[clone]}

    return TwinsPorts(
        sibling_root=lambda _p: work_root.parent,
        discover_clones=lambda _p: dict(clones),
        resolve_fleet=lambda _p: fleet_spec or fleet.Fleet(("overnightworks",), (), ()),
        local_default_branch=lambda p: branch_map.get(p, "main"),
        resolve_commit=lambda p, rev: commit_map.get((p, rev)),
        list_blobs=list_blobs,
        read_blobs=read_blobs,
        differences_from=lambda _p, _c: list(diffs),
        read_base_blob=lambda _p, spec: base_blobs[spec],
        tracked_files=lambda _p: list(tracked),
        origin_repository=lambda _p: origin,
        work_tree_top=lambda _p: work_root,
    )


def graphql_response(org_nodes: list[object], repo_nodes: Mapping[str, object] = ()) -> str:
    data: dict[str, object] = {"org0": {"repositories": {"nodes": org_nodes}}}
    data.update(repo_nodes)
    return json.dumps({"data": data})


def repo_node(name: str, oid: str, *, branch: str = "main", archived: bool = False, fork: bool = False, private: bool = False, empty: bool = False) -> dict[str, object]:
    return {
        "nameWithOwner": name,
        "isArchived": archived,
        "isFork": fork,
        "isPrivate": private,
        "defaultBranchRef": None if empty else {"name": branch, "target": {"oid": oid}},
    }


def test_discover_local_clones_deduplicates_and_prefers_main_over_worktree(tmp_path):
    (tmp_path / "plain_file").write_text("hi")
    (tmp_path / "not_git").mkdir()
    wt = tmp_path / "a-worktree"
    wt.mkdir()
    (wt / ".git").write_text("gitdir: ../b-main/.git/worktrees/a")
    main = tmp_path / "b-main"
    (main / ".git").mkdir(parents=True)
    second_wt = tmp_path / "c-worktree"
    second_wt.mkdir()
    (second_wt / ".git").write_text("gitdir: ../b-main/.git/worktrees/c")
    no_origin = tmp_path / "d-no-origin"
    (no_origin / ".git").mkdir(parents=True)

    origins = {wt: "overnightworks/alpha", main: "overnightworks/alpha", second_wt: "overnightworks/alpha", no_origin: None}
    found = fleet_twins.discover_local_clones(tmp_path, origin_of=lambda p: origins[p])
    assert list(found) == ["overnightworks/alpha"]
    assert found["overnightworks/alpha"] == LocalClone("overnightworks/alpha", main, True)


def test_resolve_fleet_reads_toml_or_falls_back_to_origin_and_refuses_missing_origin(tmp_path, monkeypatch):
    with_toml = tmp_path / "with_toml"
    (with_toml / "quality").mkdir(parents=True)
    (with_toml / "quality" / "fleet.toml").write_text('organizations = ["acme"]\n')
    assert fleet_twins.resolve_fleet(with_toml) == fleet.Fleet(("acme",), (), ())

    no_toml = tmp_path / "no_toml"
    no_toml.mkdir()
    monkeypatch.setattr(checkout, "origin_repository", lambda _p: "overnightworks/webauth")
    assert fleet_twins.resolve_fleet(no_toml) == fleet.Fleet(("overnightworks",), (), ())

    monkeypatch.setattr(checkout, "origin_repository", lambda _p: None)
    with pytest.raises(CannotJudge, match="no quality/fleet.toml"):
        fleet_twins.resolve_fleet(no_toml)

    bad_toml = tmp_path / "bad_toml"
    (bad_toml / "quality" / "fleet.toml").mkdir(parents=True)
    with pytest.raises(CannotJudge):
        fleet_twins.resolve_fleet(bad_toml)


def test_fetch_remote_fleet_filters_visibility_excludes_and_handles_graphql_failures():
    spec = fleet.Fleet(("overnightworks",), ("other/forked", "other/dropped"), ("overnightworks/excluded", "other/dropped"))
    raw = graphql_response(
        [
            "not-a-dict",
            repo_node("overnightworks/keep", "a" * 40, branch="trunk"),
            repo_node("overnightworks/excluded", "b" * 40),
            repo_node("overnightworks/priv", "c" * 40, private=True),
            repo_node("overnightworks/arch", "d" * 40, archived=True),
            repo_node("overnightworks/fork", "e" * 40, fork=True),
            repo_node("overnightworks/empty", "f" * 40, empty=True),
            {"nameWithOwner": "overnightworks/badref", "defaultBranchRef": {"name": "main", "target": None}},
        ],
        {"repo0": repo_node("other/forked", "9" * 40, fork=True), "repo1": repo_node("other/dropped", "8" * 40)},
    )
    remotes = fleet_twins.fetch_remote_fleet(spec, lambda _args, _stdin: raw, Command("quality twins scan --offline"))
    assert [(r.name, r.default_branch, r.oid) for r in remotes] == [
        ("other/forked", "main", "9" * 40),
        ("overnightworks/keep", "trunk", "a" * 40),
    ]

    def fail_gh(_args, _stdin):
        raise gh.GhFailed("network down")

    for runner, expected in [
        (fail_gh, "GitHub query failed"),
        (lambda _a, _s: "not-json", "invalid JSON"),
        (lambda _a, _s: json.dumps({"errors": [{"message": "boom"}]}), "returned an error"),
    ]:
        with pytest.raises(CannotJudge, match=expected):
            fleet_twins.fetch_remote_fleet(spec, runner, Command("quality twins find --offline"))


@pytest.mark.parametrize(
    ("content", "expected_paths", "expected_unread"),
    [
        pytest.param(None, frozenset(), False, id="absent"),
        pytest.param(b"[unknown]\nfoo = 1\n", frozenset(), False, id="unknown keys ignored"),
        pytest.param(b"[size]\nother = 1\n", frozenset(), False, id="size without generated"),
        pytest.param(b'[size]\n[[size.generated]]\npath = "src/gen.py"\nextra = 1\n', frozenset({"src/gen.py"}), False, id="generated path with extra key"),
        pytest.param(b"not = [toml\n", frozenset(), True, id="invalid toml"),
        pytest.param(b'size = "bad"\n', frozenset(), True, id="size not table"),
        pytest.param(b'[size]\ngenerated = "bad"\n', frozenset(), True, id="generated not list"),
        pytest.param(b'[size]\ngenerated = [{ path = "ok.py" }, { nope = 1 }]\n', frozenset({"ok.py"}), True, id="malformed entry marks unread"),
    ],
)
def test_parse_generated_paths_is_lenient_and_counts_unread(content, expected_paths, expected_unread):
    assert fleet_twins.parse_generated_paths(content) == (expected_paths, expected_unread)


def test_repo_cache_roundtrip_corruption_fingerprint_mismatch_and_noop(tmp_path):
    assert fleet_twins.read_repo_cache(None) == {}
    fleet_twins.write_repo_cache(None, {})

    cache_file = tmp_path / "twins" / "org__repo.json"
    assert fleet_twins.read_repo_cache(cache_file) == {}

    extracted = CachedBlob(
        fleet_twins_index.extract_file("src/tls.py", CERT_PY),
        fleet_twins_shapes.extract_shapes("src/tls.py", CERT_PY),
    )
    fleet_twins.write_repo_cache(cache_file, {".py:abc": extracted})
    assert fleet_twins.read_repo_cache(cache_file) == {".py:abc": extracted}

    cache_file.write_text("{corrupt", encoding="utf-8")
    assert fleet_twins.read_repo_cache(cache_file) == {}

    cache_file.write_text(json.dumps({"fingerprint": "stale", "blobs": {}}), encoding="utf-8")
    assert fleet_twins.read_repo_cache(cache_file) == {}

    cache_file.write_text(json.dumps({"fingerprint": fleet_twins.CACHE_FINGERPRINT, "blobs": {".py:bad": "x"}}), encoding="utf-8")
    assert fleet_twins.read_repo_cache(cache_file) == {}



def test_a_cache_directory_that_refuses_a_write_changes_no_answer(tmp_path, monkeypatch):
    repo_a, _, clones, trees, commits = _offline_fixture(tmp_path)
    ports = fake_ports(
        repo_a,
        clones,
        trees,
        commits=commits,
        branches={repo_a: "trunk", tmp_path / "beta": "main"},
        tracked=["pyproject.toml", "package.json", "src/tls.py"],
    )
    monkeypatch.chdir(repo_a)
    refusing_home = tmp_path / "refusing"
    refusing_home.write_text("a file, not a directory", encoding="utf-8")

    def answer(cache_home):
        channels, out, err = channels_pair()
        code = fleet_twins.run_twins(
            "find", like="src/tls.py:write_self_signed_certificate", as_json=True, offline=True,
            environment={"XDG_CACHE_HOME": str(cache_home)}, channels=channels, ports=ports,
        )
        return code, out.getvalue(), err.getvalue()

    refused = answer(refusing_home)

    assert refused == answer(tmp_path / "accepting")
    assert refused[0] == 0


def test_index_repository_caches_blobs_labels_packages_excludes_generated_and_counts_unread(tmp_path):
    clone = tmp_path / "repo"
    files: dict[str, bytes] = {
        "pyproject.toml": b'[project]\nname = "overnightworks-webauth"\n',
        "frontend/package.json": b'{"name": "webauth-ui"}',
        "badpkg/pyproject.toml": b"not = [toml",
        "badfe/package.json": b"{bad json",
        "quality/config.toml": b'[[size.generated]]\npath = "src/gen.py"\n',
        "src/gen.py": CERT_PY,
        "src/tls.py": CERT_PY,
        "src/copy_same_blob.py": CERT_PY,
        "src/broken.py": b"def broken(:\n",
        "frontend/src/account.ts": TS_ACCOUNT,
        "tests/test_ignored.py": CERT_PY,
    }
    read_calls: list[list[str]] = []

    def list_blobs(_p: Path, _c: str) -> dict[str, str]:
        return {k: f"sha-{abs(hash(v))}" for k, v in files.items()}

    def read_blobs(_p: Path, _c: str, paths: Sequence[str]) -> dict[str, bytes]:
        read_calls.append(list(paths))
        return {k: files[k] for k in paths}

    target = SearchTarget("overnightworks/webauth", clone, "main", "1" * 40)
    first = fleet_twins.index_repository(target, tmp_path / "cache", list_blobs=list_blobs, read_blobs=read_blobs)
    assert first.unread_files == 3  # badpkg pyproject + badfe package.json + src/broken.py
    by_path = {u.path: u for u in first.units}
    assert set(by_path) == {"src/tls.py", "src/copy_same_blob.py", "frontend/src/account.ts"}
    assert by_path["src/tls.py"].package == "overnightworks-webauth"
    assert by_path["frontend/src/account.ts"].package == "app"

    read_calls.clear()
    second = fleet_twins.index_repository(target, tmp_path / "cache", list_blobs=list_blobs, read_blobs=read_blobs)
    assert second == first
    assert len(read_calls) == 1  # manifests only; zero source blobs re-read on warm cache


def test_online_scan_refuses_stale_and_missing_while_find_warns_and_continues(tmp_path):
    repo_a, repo_b = tmp_path / "alpha", tmp_path / "beta"
    repo_a.mkdir()
    repo_b.mkdir()
    clones = {"overnightworks/alpha": LocalClone("overnightworks/alpha", repo_a, True), "overnightworks/beta": LocalClone("overnightworks/beta", repo_b, True)}
    trees = {repo_a: {"src/tls.py": CERT_PY}, repo_b: {"src/tls.py": CERT_PY_VARIANT}}
    ports = fake_ports(
        repo_a,
        clones,
        trees,
        commits={(repo_a, "refs/remotes/origin/main"): "1" * 40},  # beta missing origin/main; gamma missing clone
    )
    raw = graphql_response([repo_node("overnightworks/alpha", "2" * 40), repo_node("overnightworks/beta", "3" * 40), repo_node("overnightworks/gamma", "4" * 40)])
    gh_ok = lambda _a, _s: raw

    channels, out, err = channels_pair()
    code = fleet_twins.run_twins("scan", gh_runner=gh_ok, environment={}, channels=channels, ports=ports)
    assert code == 2
    assert out.getvalue() == ""
    assert "2 repositories missing, 1 repository behind" in err.getvalue()
    assert "fetch origin main" in err.getvalue()

    fresh_raw = graphql_response([repo_node("overnightworks/alpha", "1" * 40)])
    channels, out, err = channels_pair()
    assert fleet_twins.run_twins("scan", gh_runner=lambda _a, _s: fresh_raw, environment={}, channels=channels, ports=ports) == 0
    assert "checked: online" in out.getvalue()
    assert err.getvalue() == ""

    channels, out, err = channels_pair()
    code = fleet_twins.run_twins("scan", as_json=True, gh_runner=gh_ok, environment={}, channels=channels, ports=ports)
    payload = json.loads(out.getvalue())
    assert (code, err.getvalue(), payload["ok"]) == (2, "", False)

    channels, out, err = channels_pair()
    code = fleet_twins.run_twins("find", words=["self", "signed", "cert"], gh_runner=gh_ok, environment={}, channels=channels, ports=ports)
    assert code == 0
    assert err.getvalue() == ""
    text = out.getvalue()
    assert "checked: online" in text
    assert "not searched:" in text
    assert "behind:" in text
    assert "overnightworks/alpha" in text


def paged_gh(with_next_page: str):
    """A `gh` that says which organization has a next page only to a query that asks for `pageInfo`."""

    def run(arguments: list[str], _stdin: str | None) -> str:
        given = dict(argument.split("=", 1) for argument in arguments if "=" in argument)
        data = {}
        for name, organization in given.items():
            if name.startswith("org"):
                repositories: dict[str, object] = {"nodes": []}
                if "pageInfo { hasNextPage }" in given["query"]:
                    repositories["pageInfo"] = {"hasNextPage": organization == with_next_page}
                data[name] = {"repositories": repositories}
        return json.dumps({"data": data})

    return run


@pytest.mark.parametrize("subcommand", ["find", "diff", "scan"])
@pytest.mark.parametrize(
    "with_next_page",
    [pytest.param("overnightworks", id="first organization"), pytest.param("second-org", id="second organization")],
)
@pytest.mark.parametrize("as_json", [False, True], ids=["text", "json"])
def test_an_organization_with_a_next_page_refuses(tmp_path, subcommand, with_next_page, as_json):
    spec = fleet.Fleet(("overnightworks", "second-org"), (), ())
    ports = fake_ports(tmp_path, {}, {}, commits={(tmp_path, "origin/main"): "1" * 40}, fleet_spec=spec)
    channels, out, err = channels_pair()
    code = fleet_twins.run_twins(
        subcommand,
        words=["certificate"] if subcommand == "find" else (),
        as_json=as_json,
        gh_runner=paged_gh(with_next_page),
        environment={},
        channels=channels,
        ports=ports,
    )
    fact = f"{with_next_page} has more than 100 public repositories · quality twins reads one page"
    step = f"quality twins {subcommand} --offline"
    assert code == 2
    if as_json:
        assert (json.loads(out.getvalue()), err.getvalue()) == ({"ok": False, "reason": fact, "next": [step]}, "")
    else:
        assert (out.getvalue(), err.getvalue()) == ("", f"error: {fact}\nnext: {step}\n")


@pytest.mark.parametrize(
    "record",
    [pytest.param(b"100644 blob\ta.py", id="too few fields"), pytest.param(b"100644 blob " + b"a" * 40, id="no path")],
)
def test_a_malformed_ls_tree_record_refuses_the_listing(tmp_path, monkeypatch, record):
    listing = subprocess.CompletedProcess([], 0, stdout=record + b"\0", stderr="")
    monkeypatch.setattr(process, "run", lambda *_args, **_kwargs: listing)
    with pytest.raises(CannotJudge) as refused:
        fleet_twins.ls_tree_blobs(tmp_path / "beta", "1" * 40)
    assert refused.value.reason.fact == "cannot list tracked files of beta at 1111111"


def _offline_fixture(tmp_path: Path) -> tuple[Path, Path, dict[str, LocalClone], dict[Path, dict[str, bytes]], dict[tuple[Path, str], str]]:
    repo_a, repo_b, repo_c = tmp_path / "alpha", tmp_path / "beta", tmp_path / "other"
    for folder in (repo_a, repo_b, repo_c):
        folder.mkdir()
    (repo_a / "src").mkdir()
    (repo_a / "src" / "tls.py").write_bytes(CERT_PY)
    (repo_a / "src" / "two.py").write_bytes(CERT_PY + b"\n" + CERT_PY_VARIANT)
    (repo_a / "src" / "fresh.py").write_bytes(CERT_PY_VARIANT)
    (repo_a / "src" / "broken.py").write_bytes(b"def broken(:\n")
    outside = tmp_path / "outside.py"
    outside.write_bytes(CERT_PY)
    clones = {
        "overnightworks/alpha": LocalClone("overnightworks/alpha", repo_a, True),
        "overnightworks/beta": LocalClone("overnightworks/beta", repo_b, True),
        "stranger/other": LocalClone("stranger/other", repo_c, True),
    }
    trees = {
        repo_a: {"pyproject.toml": b'[project]\nname = "overnightworks-alpha"\n', "src/tls.py": CERT_PY},
        repo_b: {"src/cert.py": CERT_PY_VARIANT},
    }
    commits = {
        (repo_a, "refs/remotes/origin/trunk"): "a" * 40,
        (repo_a, "origin/trunk"): "a" * 40,
        (repo_b, "refs/remotes/origin/main"): "b" * 40,
    }
    return repo_a, outside, clones, trees, commits


def test_offline_find_like_and_scan_text_and_json_paths(tmp_path, monkeypatch):
    repo_a, outside, clones, trees, commits = _offline_fixture(tmp_path)
    ports = fake_ports(
        repo_a,
        clones,
        trees,
        commits=commits,
        branches={repo_a: "trunk", tmp_path / "beta": "main"},
        tracked=["pyproject.toml", "package.json", "src/tls.py"],
    )
    monkeypatch.chdir(repo_a)

    channels, out, err = channels_pair()
    assert fleet_twins.run_twins("find", like="src/tls.py:write_self_signed_certificate", offline=True, environment={}, channels=channels, ports=ports) == 0
    assert err.getvalue() == ""
    assert "overnightworks/beta" in out.getvalue()
    assert "overnightworks/alpha" not in out.getvalue()

    channels, out, err = channels_pair()
    assert fleet_twins.run_twins("find", like="src/two.py", as_json=True, offline=True, environment={}, channels=channels, ports=ports) == 0
    two_payload = json.loads(out.getvalue())
    assert (err.getvalue(), two_payload["ok"], two_payload["query"]) == ("", True, {"like": "src/two.py"})
    assert {hit["for_symbol"] for hit in two_payload["hits"]} == {"write_self_signed_certificate", "make_loopback_certificate"}

    channels, out, err = channels_pair()
    assert fleet_twins.run_twins("find", like=str(outside), offline=True, environment={}, channels=channels, ports=ports) == 0
    assert err.getvalue() == ""
    assert "overnightworks/alpha" in out.getvalue()
    assert "overnightworks/beta" in out.getvalue()

    for spec, expected_err in [
        ("missing.py", "cannot read missing.py"),
        ("src/broken.py", "no qualifying functions or shapes in src/broken.py"),
    ]:
        channels, out, err = channels_pair()
        assert fleet_twins.run_twins("find", like=spec, offline=True, environment={}, channels=channels, ports=ports) == 2
        assert out.getvalue() == ""
        assert expected_err in err.getvalue()
        assert "next:" in err.getvalue()

    channels, out, err = channels_pair()
    assert fleet_twins.run_twins("find", like="src/tls.py:nonexistent", as_json=True, offline=True, environment={}, channels=channels, ports=ports) == 2
    refusal = json.loads(out.getvalue())
    assert (err.getvalue(), refusal["ok"]) == ("", False)
    assert "nonexistent" in refusal["reason"]
    assert refusal["next"]

    channels, out, _ = channels_pair()
    assert fleet_twins.run_twins("find", words=["zzzzunknown"], offline=True, environment={}, channels=channels, ports=ports) == 0
    assert "no matches" in out.getvalue()


def test_offline_scan_text_json_and_empty_clusters(tmp_path, monkeypatch):
    repo_a, _, clones, trees, commits = _offline_fixture(tmp_path)
    ports = fake_ports(repo_a, clones, trees, commits=commits, branches={repo_a: "trunk", tmp_path / "beta": "main"})
    monkeypatch.chdir(repo_a)

    channels, out, err = channels_pair()
    assert fleet_twins.run_twins("scan", offline=True, environment={}, channels=channels, ports=ports) == 0
    assert err.getvalue() == ""
    assert "files:" in out.getvalue()
    assert "functions:" in out.getvalue()

    channels, out, err = channels_pair()
    assert fleet_twins.run_twins("scan", as_json=True, offline=True, environment={}, channels=channels, ports=ports) == 0
    scan_payload = json.loads(out.getvalue())
    assert (err.getvalue(), scan_payload["ok"], len(scan_payload["clusters"])) == ("", True, 1)

    empty_ports = fake_ports(repo_a, {"overnightworks/alpha": LocalClone("overnightworks/alpha", repo_a, True)}, {repo_a: {}}, commits={})
    channels, out, _ = channels_pair()
    assert fleet_twins.run_twins("scan", offline=True, environment={}, channels=channels, ports=empty_ports) == 0
    assert "no clusters" in out.getvalue()
    assert "missing origin/main" in out.getvalue()


def test_offline_diff_uses_default_branch_skips_unchanged_and_handles_missing_base(tmp_path, monkeypatch):
    repo_a, _, clones, trees, commits = _offline_fixture(tmp_path)
    ports = fake_ports(
        repo_a,
        clones,
        trees,
        commits=commits,
        branches={repo_a: "trunk", tmp_path / "beta": "main"},
        diffs=[
            checkout.Difference("src/tls.py", True),
            checkout.Difference("src/two.py", True),
            checkout.Difference("src/fresh.py", False),
            checkout.Difference("src/deleted.py", True),
            checkout.Difference("src/broken.py", False),
            checkout.Difference("README.md", False),
        ],
        base_blobs={
            f"{'a' * 40}:src/tls.py": CERT_PY.replace(b"days=365", b"days=30"),
            f"{'a' * 40}:src/two.py": CERT_PY,
        },
        tracked=["pyproject.toml", "package.json", "src/tls.py"],
    )
    monkeypatch.chdir(repo_a)

    for as_json in (False, True):
        channels, out, err = channels_pair()
        assert fleet_twins.run_twins("diff", as_json=as_json, offline=True, environment={}, channels=channels, ports=ports) == 0
        assert err.getvalue() == ""
        if as_json:
            data = json.loads(out.getvalue())
            assert (data["ok"], data["base"], len(data["matches"]), len(data["edited_twins"]), data["unread_files"]) == (True, "origin/trunk", 3, 1, 1)
        else:
            assert "base: origin/trunk" in out.getvalue()
            assert "edited twins:" in out.getvalue()

    channels, _, err = channels_pair()
    assert fleet_twins.run_twins("diff", base="origin/nope", offline=True, environment={}, channels=channels, ports=ports) == 2
    assert "unknown base revision" in err.getvalue()

    new_only_ports = fake_ports(repo_a, clones, trees, commits=commits, branches={repo_a: "trunk"}, diffs=[checkout.Difference("src/fresh.py", False)])
    channels, out, _ = channels_pair()
    assert fleet_twins.run_twins("diff", offline=True, environment={}, channels=channels, ports=new_only_ports) == 0
    assert "matches:" in out.getvalue()
    assert "edited twins:" not in out.getvalue()

    clean_diff_ports = fake_ports(repo_a, clones, trees, commits=commits, branches={repo_a: "trunk"}, diffs=[])
    channels, out, _ = channels_pair()
    assert fleet_twins.run_twins("diff", offline=True, environment={}, channels=channels, ports=clean_diff_ports) == 0
    assert "no matches" in out.getvalue()


def test_diff_detects_literal_edit_skips_line_shift_and_handles_mixed_case_origin(tmp_path, monkeypatch):
    repo_a, _, clones, trees, commits = _offline_fixture(tmp_path)
    base_cert = CERT_PY.replace(b"    return target_path\n", b"    strict_mode = True\n    return target_path if strict_mode else target_path\n")
    edited_cert = base_cert.replace(b"strict_mode = True", b"strict_mode = False")
    shifted_base = base_cert + b"\n" + CERT_PY_VARIANT
    shifted_now = b"\n\n# shifted down\n" + edited_cert + b"\n\n\n" + CERT_PY_VARIANT
    (repo_a / "src" / "tls.py").write_bytes(shifted_now)
    trees[repo_a]["src/tls.py"] = base_cert
    trees[repo_a]["src/tls_copy.py"] = base_cert.replace(b"write_self_signed_certificate", b"copy_self_signed_certificate")
    clones["overnightworks/beta"] = LocalClone("OvernightWorks/Beta", tmp_path / "beta", True)
    ports = fake_ports(
        repo_a,
        clones,
        trees,
        commits=commits,
        branches={repo_a: "trunk", tmp_path / "beta": "main"},
        origin="OvernightWorks/alpha",
        diffs=[checkout.Difference("src/tls.py", True)],
        base_blobs={f"{'a' * 40}:src/tls.py": shifted_base},
    )
    monkeypatch.chdir(repo_a)

    cache_home = tmp_path / "cache"
    channels, out, err = channels_pair()
    assert fleet_twins.run_twins(
        "diff", as_json=True, offline=True, environment={"XDG_CACHE_HOME": str(cache_home)}, channels=channels, ports=ports
    ) == 0
    data = json.loads(out.getvalue())
    assert (err.getvalue(), data["ok"], data["changed_functions"]) == ("", True, 1)
    assert [m["changed"]["symbol"] for m in data["matches"]] == ["write_self_signed_certificate"]
    assert len(data["edited_twins"]) == 1
    assert [s["repo"] for s in data["edited_twins"][0]["siblings"]] == ["OvernightWorks/Beta"]
    assert all(
        (h["repo"].lower(), h["path"], h["symbol"]) != ("overnightworks/alpha", "src/tls.py", "write_self_signed_certificate")
        for h in data["matches"][0]["hits"]
    )
    assert (cache_home / "overnightworks-quality" / "twins" / "overnightworks__beta.json").is_file()

    channels, out, err = channels_pair()
    assert fleet_twins.run_twins("find", like="src/tls.py:write_self_signed_certificate", as_json=True, offline=True, environment={}, channels=channels, ports=ports) == 0
    like_data = json.loads(out.getvalue())
    assert (err.getvalue(), like_data["ok"]) == ("", True)
    assert all((h["repo"].lower(), h["path"]) != ("overnightworks/alpha", "src/tls.py") for h in like_data["hits"])


def test_diff_counts_unreadable_repository_files_instead_of_crashing(tmp_path, monkeypatch):
    repo_a, outside, clones, trees, commits = _offline_fixture(tmp_path)
    (repo_a / "pyproject.toml").symlink_to(outside)
    (repo_a / "src" / "dangling.py").symlink_to("nowhere.py")
    ports = fake_ports(
        repo_a,
        clones,
        trees,
        commits=commits,
        branches={repo_a: "trunk", tmp_path / "beta": "main"},
        diffs=[checkout.Difference("src/dangling.py", False)],
        tracked=["pyproject.toml", "src/dangling.py"],
    )
    monkeypatch.chdir(repo_a)

    channels, out, err = channels_pair()
    assert fleet_twins.run_twins("diff", as_json=True, offline=True, environment={}, channels=channels, ports=ports) == 0
    data = json.loads(out.getvalue())
    assert (err.getvalue(), data["ok"], data["unread_files"]) == ("", True, 2)


def _kind_fixture(tmp_path: Path, *, unchanged_shape: bool = False) -> tuple[Path, TwinsPorts]:
    py_account = b"from dataclasses import dataclass\n\n@dataclass(frozen=True)\nclass AccountRecord:\n    id: str\n    kind: str\n    role: str\n    username: str\n"
    ts_account = b"export interface StoredAccount {\n  id: string;\n  kind: string;\n  role: string;\n  username: string;\n}\n"
    repo_a, repo_b = tmp_path / "alpha", tmp_path / "beta"
    (repo_a / "src").mkdir(parents=True, exist_ok=True)
    repo_b.mkdir(exist_ok=True)
    (repo_a / "src" / "account.py").write_bytes(py_account)
    clones = {
        "overnightworks/alpha": LocalClone("overnightworks/alpha", repo_a, True),
        "overnightworks/beta": LocalClone("overnightworks/beta", repo_b, True),
    }
    trees = {
        repo_a: {"src/tls.py": CERT_PY, "src/account.py": py_account},
        repo_b: {"src/cert.py": CERT_PY_VARIANT, "frontend/src/account.ts": ts_account},
    }
    commits = {
        (repo_a, "refs/remotes/origin/main"): "a" * 40,
        (repo_a, "origin/main"): "a" * 40,
        (repo_b, "refs/remotes/origin/main"): "b" * 40,
    }
    base_account = py_account if unchanged_shape else py_account.replace(b"username", b"user_name")
    ports = fake_ports(
        repo_a, clones, trees, commits=commits,
        diffs=[checkout.Difference("src/account.py", True)],
        base_blobs={f"{'a' * 40}:src/account.py": base_account},
    )
    return repo_a, ports


def test_kind_filtering_drives_shapes_and_functions_across_find_diff_and_scan(tmp_path, monkeypatch):
    repo_a, ports = _kind_fixture(tmp_path)
    monkeypatch.chdir(repo_a)

    for kwargs, expected_kind, expected_hit_kind in [
        ({"words": ["account", "username"], "kind": TwinsKind.SHAPES}, "shapes", "shape"),
        ({"words": ["certificate"], "kind": TwinsKind.FUNCTIONS}, "functions", "function"),
    ]:
        channels, out, err = channels_pair()
        assert fleet_twins.run_twins("find", as_json=True, offline=True, environment={}, channels=channels, ports=ports, **kwargs) == 0
        found = json.loads(out.getvalue())
        assert (err.getvalue(), found["kind"], found["shapes_indexed"]) == ("", expected_kind, 2)
        assert all(h["kind"] == expected_hit_kind for h in found["hits"])

    channels, out, err = channels_pair()
    assert fleet_twins.run_twins("find", like="src/account.py:AccountRecord", kind=TwinsKind.SHAPES, as_json=True, offline=True, environment={}, channels=channels, ports=ports) == 0
    assert (err.getvalue(), [h["symbol"] for h in json.loads(out.getvalue())["hits"]]) == ("", ["StoredAccount"])

    for kind, expected_kinds in [(TwinsKind.SHAPES, ["shape"]), (TwinsKind.FUNCTIONS, ["function"]), (TwinsKind.ALL, ["function", "shape"])]:
        channels, out, err = channels_pair()
        assert fleet_twins.run_twins("scan", kind=kind, as_json=True, offline=True, environment={}, channels=channels, ports=ports) == 0
        assert (err.getvalue(), sorted(c["kind"] for c in json.loads(out.getvalue())["clusters"])) == ("", expected_kinds)

    channels, out, err = channels_pair()
    assert fleet_twins.run_twins("diff", kind=TwinsKind.SHAPES, as_json=True, offline=True, environment={}, channels=channels, ports=ports) == 0
    diffed = json.loads(out.getvalue())
    assert (err.getvalue(), diffed["changed_functions"], diffed["changed_shapes"], len(diffed["edited_twins"])) == ("", 0, 1, 1)
    assert diffed["edited_twins"][0]["siblings"][0]["symbol"] == "StoredAccount"

    channels, out, err = channels_pair()
    assert fleet_twins.run_twins("diff", kind=TwinsKind.FUNCTIONS, as_json=True, offline=True, environment={}, channels=channels, ports=ports) == 0
    diffed_fn = json.loads(out.getvalue())
    assert (err.getvalue(), diffed_fn["changed_functions"], diffed_fn["changed_shapes"], diffed_fn["matches"]) == ("", 0, 0, [])

    _, same_ports = _kind_fixture(tmp_path, unchanged_shape=True)
    channels, out, _ = channels_pair()
    assert fleet_twins.run_twins("diff", kind=TwinsKind.SHAPES, as_json=True, offline=True, environment={}, channels=channels, ports=same_ports) == 0
    assert json.loads(out.getvalue())["changed_shapes"] == 0
