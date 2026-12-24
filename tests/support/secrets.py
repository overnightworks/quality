import hashlib
from pathlib import Path

import pytest

from quality.report import FindingEvent, printable
from quality.rules import Area
from tests.support.check import area_finding_rows
from tests.support.scanners import scan

FAKE_KEY = "AKIA" + "QYLPMTYX3QZ5ABCD"  # assembled so quality's own scan stays green
OTHER_KEY = "AKIA" + "QYLPMTYX3QZ5WXYZ"  # a second assembled key, to prove another value stays red
PASSWORD_RULE = "password-literal"
HYBRID_AGE_RULE = "age-hybrid-secret-key"
WEAK_PASSWORD_PROBES = {
    "constant named for a database password": "DATABASE_PASSWORD = 'admin123'\n",
    "constant named for an admin password": "ADMIN_PASSWORD = 'sommer2026'\n",
    "constant with a noqa comment for the old rule": "ADMIN_PASSWORD = 'sommer2026'  # noqa: S105 - reason\n",
    "constant named for a token": "API_TOKEN = 'changeme'\n",
    "dictionary item": "config['password'] = 'admin123'\n",
    "comparison": "if password == 'letmein':\n    pass\n",
    "keyword argument": "client.login(user='admin', password='geheim')\n",
}
NAMES_NOT_PASSWORDS = {
    "environment variable name": 'JOB_TOKEN_VARIABLE = "GITHUB_TOKEN"\n',
    "enum member holding itself": 'SECRET = "secret"\n',
    "header name": 'TOKEN_HEADER = "X-Board-Token"\n',
    "refusal word": 'REFUSED = "missing-token"\n',
    "key named after itself": 'resume_token = "resume_token"\n',
    "pattern": '_PENDING_SECRET: Final = r"[A-Za-z0-9_-]{43}"\n',
}
PYTHON_PROJECT = {"pyproject.toml": "[project]\nname = 'scenario'\n"}  # makes tests/ a Python project's, which test-import judges
HOSTILE_FILE = 'k\x1b"\u202e.txt'  # a file name with an escape, a quote and a bidi override
UNKNOWN_TABLE_CONFIG = '[gate]\nmandatory_jobs = ["checks"]\n[future]\nkey = 1\n'
UNKNOWN_KEY_CONFIGS = pytest.mark.parametrize(
    "config",
    ['[gate]\nmandatory_jobs = ["checks"]\nwhatever = 1\n', UNKNOWN_TABLE_CONFIG],
    ids=["unknown gate key", "unknown table"],
)


def sha256_of(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def allow_config(*entries: tuple[str, str, str, str]) -> str:
    """Entries are (rule, file, secret, reason); the config holds the secret's hash only."""
    rows = ", ".join(
        f'{{ rule = "{rule}", file = "{file}", secret_sha256 = "{sha256_of(secret)}", reason = "{reason}" }}'
        for rule, file, secret, reason in entries
    )
    return f"[gate]\nmandatory_jobs = [\"checks\"]\n[secrets]\nallow = [{rows}]\n"


def assert_key_found(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Exit 1 of `check secrets` alone proves nothing: one secret row at the key's place is asserted."""
    assert scan(repo, Area.SECRETS) == 1
    printed = capsys.readouterr().out
    rows = area_finding_rows(printed, "secrets")
    assert [(location, row.event) for location, row in rows] == [("config.txt:1", FindingEvent.SECRET)]
    assert FAKE_KEY not in printed


def multi_line_key() -> str:
    """A PEM private key over eight lines, assembled so quality's own scan stays green."""
    body = ("MIIEowIBAAKCAQEA7bq3" + "x" * 44 + "\n") * 6
    return "-----BEGIN " + "RSA PRIVATE KEY-----\n" + body + "-----END " + "RSA PRIVATE KEY-----\n"


def hybrid_age_key() -> str:
    """A hybrid age private key in the form `age-keygen -pq` writes, assembled so quality's own scan stays green."""
    return "AGE-SECRET-KEY-" + "PQ-1" + ("QPZRY9X8GF2TVDW0S3JN54KHCE6MUA7L" * 2)[:58]


def hybrid_age_recipient() -> str:
    """The public side of a hybrid age key, 1959 characters as the real one."""
    return "age1pq1" + ("qpzry9x8gf2tvdw0s3jn54khce6mua7l" * 61)


def assert_no_value(value: str, printed: str) -> None:
    """Neither `value` nor its escaped form stands in `printed`."""
    assert [form for form in (value, printable(value)) if form in printed] == []
