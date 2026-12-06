"""Integration tests for `quality twins` across real sibling git repositories and a linked worktree."""

import json
from pathlib import Path

import pytest

from quality import cli, fleet_twins
from tests.support.door import door_in
from tests.support.git_repositories import git, make_repo

pytestmark = pytest.mark.integration

CERT_SOURCE = (
    "def write_self_signed_certificate(target_path, hostname, days=365):\n"
    "    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)\n"
    "    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, hostname)])\n"
    "    builder = x509.CertificateBuilder()\n"
    "    builder = builder.subject_name(subject)\n"
    "    builder = builder.issuer_name(subject)\n"
    "    builder = builder.public_key(private_key.public_key())\n"
    "    builder = builder.serial_number(x509.random_serial_number())\n"
    "    builder = builder.not_valid_before(datetime.now(UTC))\n"
    "    builder = builder.not_valid_after(datetime.now(UTC) + timedelta(days=days))\n"
    "    cert_bytes = builder.sign(private_key, hashes.SHA256()).public_bytes(Encoding.PEM)\n"
    "    key_bytes = private_key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())\n"
    "    target_path.write_bytes(cert_bytes + key_bytes)\n"
    "    return target_path\n"
)


ACCOUNT_PY = (
    "from dataclasses import dataclass\n\n"
    "@dataclass(frozen=True)\n"
    "class AccountRecord:\n"
    "    id: str\n    kind: str\n    role: str\n    username: str\n"
)
ACCOUNT_TS = "export interface StoredAccount {\n  id: string;\n  kind: string;\n  role: string;\n  username: string;\n}\n"


def seed_sibling_repo(root: Path, folder: str, remote_slug: str, files: dict[str, str], *, branch: str = "main") -> Path:
    repo = root / folder
    repo.mkdir()
    make_repo(repo, files)
    git(repo, "branch", "-M", branch)
    git(repo, "remote", "add", "origin", f"https://github.com/{remote_slug}.git")
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    git(repo, "update-ref", f"refs/remotes/origin/{branch}", head)
    git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", f"refs/remotes/origin/{branch}")
    return repo


def test_real_sibling_repos_and_linked_worktree_drive_find_diff_scan_and_cache(tmp_path, capsys):
    workspace = tmp_path / "fleet"
    workspace.mkdir()
    cache_home = tmp_path / "cache"
    alpha_files = {
        ".gitattributes": "src/tls.py export-ignore\n",
        "pyproject.toml": '[project]\nname = "overnightworks-alpha"\n',
        "src/tls.py": CERT_SOURCE,
        "src/account.py": ACCOUNT_PY,
    }
    beta_files = {
        "pyproject.toml": '[project]\nname = "beta"\n',
        "src/cert.py": CERT_SOURCE.replace("subject", "identity").replace("write_self_signed_certificate", "make_loopback_cert"),
        "frontend/src/account.ts": ACCOUNT_TS,
    }
    alpha = seed_sibling_repo(workspace, "alpha", "overnightworks/alpha", alpha_files, branch="trunk")
    beta = seed_sibling_repo(workspace, "beta", "overnightworks/beta", beta_files)
    (beta / "src" / "link.py").symlink_to("cert.py")
    git(beta, "add", "src/link.py")
    git(beta, "commit", "-q", "-m", "symlink")
    git(beta, "update-ref", "refs/remotes/origin/main", git(beta, "rev-parse", "HEAD").stdout.strip())
    (workspace / "corrupt-clone").mkdir()
    (workspace / "corrupt-clone" / ".git").write_text("gitdir: /nonexistent\n")
    worktree = tmp_path / "worktrees" / "alpha-feature"
    worktree.parent.mkdir(parents=True)
    git(alpha, "worktree", "add", "-q", "-b", "feature", str(worktree))

    # sibling_root resolves identically from both main checkout and linked worktree
    assert fleet_twins.sibling_root(alpha) == workspace
    assert fleet_twins.sibling_root(worktree) == workspace
    assert fleet_twins.local_default_branch(alpha) == "trunk"
    assert fleet_twins.local_default_branch(beta) == "main"

    env = {"XDG_CACHE_HOME": str(cache_home)}
    # Fresh find --offline from linked worktree populates cache and ignores export-ignore
    assert door_in(worktree, "twins", "find", "--offline", "--json", "self", "signed", "cert", environment=env) == 0
    found = json.loads(capsys.readouterr().out)
    assert (found["ok"], found["checked"], found["repos_searched"], found["unread_files"]) == (True, "offline", 2, 0)
    assert {hit["repo"] for hit in found["hits"]} == {"overnightworks/alpha", "overnightworks/beta"}
    assert (cache_home / "overnightworks-quality" / "twins" / "overnightworks__alpha.json").is_file()

    # Repeated scan --offline reuses warm cache and clusters both functions and cross-language shapes
    assert door_in(worktree, "twins", "scan", "--offline", "--json", environment=env) == 0
    scanned = json.loads(capsys.readouterr().out)
    assert scanned["ok"] is True
    assert sorted(c["kind"] for c in scanned["clusters"]) == ["function", "shape"]
    shape_cluster = next(c for c in scanned["clusters"] if c["kind"] == "shape")
    assert (shape_cluster["lang"], shape_cluster["repos"]) == ("py+ts", ["overnightworks/alpha", "overnightworks/beta"])

    assert door_in(worktree, "twins", "scan", "--kind", "shapes", "--offline", "--json", environment=env) == 0
    shapes_only = json.loads(capsys.readouterr().out)
    assert [c["kind"] for c in shapes_only["clusters"]] == ["shape"]

    # Edit twin function in worktree -> diff --offline detects match + edited twin notice using origin/trunk
    (worktree / "src" / "tls.py").write_text(CERT_SOURCE.replace("days=365", "days=90"))
    assert door_in(worktree, "twins", "diff", "--offline", "--json", environment=env) == 0
    diffed = json.loads(capsys.readouterr().out)
    assert (diffed["ok"], diffed["base"], len(diffed["matches"]), len(diffed["edited_twins"])) == (True, "origin/trunk", 1, 1)


def test_git_plumbing_refusals_outside_work_tree_and_bad_revisions(tmp_path, capsys):
    outside = tmp_path / "not_a_repo"
    outside.mkdir()
    assert door_in(outside, "twins", "scan", "--offline", environment={}) == 2
    assert "error:" in capsys.readouterr().err

    repo = tmp_path / "bare_check"
    repo.mkdir()
    make_repo(repo, {"a.py": "x = 1\n"})
    assert fleet_twins.local_default_branch(repo) == "main"
    assert fleet_twins.resolve_commit(repo, "nonexistent-ref") is None
    with pytest.raises(fleet_twins.CannotJudge):
        fleet_twins.common_git_dir(outside)
    with pytest.raises(fleet_twins.CannotJudge):
        fleet_twins.ls_tree_blobs(repo, "0" * 40)
    with pytest.raises(fleet_twins.CannotJudge):
        fleet_twins.read_archive_blobs(repo, "0" * 40, ["a.py"])
    assert cli.main(["twins", "find", "--offline", "--json"], environment={}) == 2
    assert json.loads(capsys.readouterr().out)["ok"] is False
