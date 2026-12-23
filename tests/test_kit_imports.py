"""The kit-import rule: a shipped module that imports a fleet package's test kit."""

import pytest

from quality import kit_imports, process
from quality.report import FindingEvent, RuleResult
from quality.rules import Area, Rule
from tests.support.check import area_finding_rows, check_streams, rule_verdict

pytestmark = pytest.mark.integration

APP = "src/shop/sign_in.py"
SHOP = {"pyproject.toml": "", "src/shop/__init__.py": ""}
FIX = "use the package's production API, or move the code that needs the kit under tests/"
ISSUER = "webauth.testing.FakeIssuer of overnightworks-webauth"
TESTING = "webauth.testing of overnightworks-webauth"
IMPORT_ISSUER = "from webauth.testing import FakeIssuer\n"


TAGGED = f'{{ git = "https://github.com/overnightworks/webauth?tag=v1.0.0#{"0" * 40}" }}'


def lock(*distributions: str, source: str = TAGGED) -> str:
    """A uv.lock that resolves `distributions`."""
    packages = "".join(f'\n[[package]]\nname = "{name}"\nversion = "1.0.0"\nsource = {source}\n' for name in distributions)
    return f"version = 1\n{packages}"


WEBAUTH = lock("overnightworks-webauth")
LOCKED_SHOP = {**SHOP, "uv.lock": WEBAUTH}
LIBRARY = {
    "pyproject.toml": "",
    "uv.lock": lock("overnightworks-webauth", source='{ editable = "." }'),
    "src/webauth/__init__.py": "",
}


def findings(build_repo, files: dict[str, str]) -> list[tuple[str, str]]:
    """The location and fact of each finding of the rule over `files`, which it judged."""
    verdict = rule_verdict(build_repo(files), Rule.KIT_IMPORT)
    assert verdict.refusal is None
    return [(finding.location, finding.fact) for finding in verdict.findings]


def form(text: str, expected: list[tuple[int, str]], path: str = APP) -> pytest.ParameterSet:
    base = LIBRARY if path.startswith("src/webauth/") else LOCKED_SHOP
    return pytest.param({**base, path: text}, [(f"{path}:{line}", fact) for line, fact in expected], id=" ; ".join(text.splitlines()))


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        form("import webauth.testing\n", [(1, TESTING)]),
        form("import webauth.testing as fakes  # noqa\n", [(1, TESTING)]),
        form("from webauth import testing\n", [(1, TESTING)]),
        form(IMPORT_ISSUER, [(1, ISSUER)]),
        form("from webauth.testing.tokens import mint\n", [(1, "webauth.testing.tokens.mint of overnightworks-webauth")]),
        form("import webauth.testing.tokens\n", [(1, "webauth.testing.tokens of overnightworks-webauth")]),
        form("from webauth.testing import *\n", [(1, TESTING)]),
        form("from webauth.testing import (\n    FakeIssuer,\n)\n", [(2, ISSUER)]),
        form("def sign_in():\n    from webauth.testing import FakeIssuer\n", [(2, ISSUER)]),
        form("from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from webauth.testing import FakeIssuer\n", [(3, ISSUER)]),
        form("from . import testing\n", [(1, TESTING)], "src/webauth/app.py"),
        form("from .testing import FakeIssuer\n", [(1, ISSUER)], "src/webauth/__init__.py"),
        form("from ..testing import *\n", [(1, TESTING)], "src/webauth/flows/app.py"),
        form("from webauth.testing import FakeIssuer, mint\n", [(1, ISSUER), (1, "webauth.testing.mint of overnightworks-webauth")]),
        form(IMPORT_ISSUER * 2, [(1, ISSUER), (2, ISSUER)]),
    ],
)
def test_every_import_statement_that_names_a_kit_is_a_finding_at_its_line(build_repo, files, expected):
    """KITIMPORT-1, KITIMPORT-3, KITIMPORT-5, KITIMPORT-6, KITIMPORT-7: every form of import statement counts, absolute or
    relative, in a function or under `TYPE_CHECKING`, and a `noqa` clears nothing."""
    assert findings(build_repo, files) == expected


@pytest.mark.parametrize(
    "path",
    ["tests/test_sign_in.py", "tests/conftest.py", "src/shop/conftest.py", "scripts/prove.py"],
    ids=["a test file", "a conftest", "a conftest inside a package", "a script"],
)
def test_a_test_file_and_a_file_outside_a_package_may_import_a_kit(build_repo, path):
    """KITIMPORT-1, KITIMPORT-2: only a module of a package that is no test file is judged."""
    assert findings(build_repo, {**LOCKED_SHOP, path: IMPORT_ISSUER}) == []


@pytest.mark.parametrize("path", ["src/webauth/testing.py", "src/webauth/testing/issuer.py"], ids=["a module", "a package"])
def test_a_librarys_kit_may_import_itself_and_another_kit(build_repo, path):
    """KITIMPORT-2: the `testing` module or package of a top package is not judged."""
    files = {
        **LIBRARY,
        "uv.lock": lock("overnightworks-webauth", "overnightworks-tandem"),
        path: "from webauth.testing.tokens import mint\nimport tandem.testing\n",
    }
    assert findings(build_repo, files) == []


@pytest.mark.parametrize(
    "path",
    ["src/webauth/app.py", "src/webauth/flows/testing.py", "src/webauth/flows/testing/issuer.py"],
    ids=["a module", "a testing module deeper down", "a module under a testing package deeper down"],
)
def test_a_librarys_production_module_importing_its_own_kit_is_a_finding(build_repo, path):
    """KITIMPORT-2, KITIMPORT-3: the repository's own package is a fleet package too, and only the `testing` directly in a top
    package is its kit."""
    assert findings(build_repo, {**LIBRARY, path: IMPORT_ISSUER}) == [(f"{path}:1", ISSUER)]


def test_the_import_name_is_the_distribution_name_without_its_prefix_with_underscores():
    """KITIMPORT-4: `overnightworks-speech-client` means `speech_client.testing`."""
    files = {**SHOP, APP: "import speech_client.testing\n"}
    result: RuleResult = kit_imports.check_kit_imports(
        {path: min(process.REGULAR_FILE_MODES) for path in files},
        {path: text.encode() for path, text in files.items() if path.endswith(".py")},
        [{"package": [{"name": "overnightworks-speech-client"}]}],
    )
    assert [finding.fact for finding in result.findings] == ["speech_client.testing of overnightworks-speech-client"]


@pytest.mark.parametrize(
    ("distribution", "text"),
    [("django", "from django.testing import Client\n"), ("overnightworks-webauth", "import webauth.testing_extra\n")],
    ids=["a testing module of a package outside the fleet", "a name that only starts like the kit"],
)
def test_an_import_that_names_no_fleet_kit_is_clean(build_repo, distribution, text):
    """KITIMPORT-3, KITIMPORT-4: only the `testing` of an `overnightworks-*` package is a kit."""
    assert findings(build_repo, {**SHOP, "uv.lock": lock(distribution), APP: text}) == []


def test_a_kit_that_only_a_members_lock_resolves_counts(build_repo):
    """KITIMPORT-3: every tracked uv.lock names kits."""
    files = {
        **SHOP,
        "uv.lock": lock("django"),
        "services/api/uv.lock": WEBAUTH,
        APP: IMPORT_ISSUER,
    }
    assert findings(build_repo, files) == [(f"{APP}:1", ISSUER)]


@pytest.mark.parametrize(
    ("files", "reason"),
    [
        ({"uv.lock": "package = 1\n"}, "uv.lock is not a uv lock"),
        ({"uv.lock": WEBAUTH, APP: "def (:\n"}, f"{APP} is not valid Python"),
    ],
    ids=["an unreadable lock", "a file Python cannot parse"],
)
def test_a_lock_or_a_file_that_cannot_be_read_refuses_the_rule(build_repo, files, reason):
    """KITIMPORT-7."""
    verdict = rule_verdict(build_repo({**SHOP, **files}), Rule.KIT_IMPORT)
    assert reason in str(verdict.refusal)


def test_an_unreadable_lock_leaves_the_other_rules_of_the_area_judged(build_repo):
    """KITIMPORT-7: the refusal stays with the rule that reads the lock."""
    verdict = rule_verdict(build_repo({**SHOP, "uv.lock": "package = 1\n"}), Rule.PRIVATE_NAME)
    assert verdict.refusal is None


def test_a_repository_without_a_lock_is_clean(build_repo):
    """KITIMPORT-3: no lock, no kit."""
    assert findings(build_repo, {**SHOP, APP: IMPORT_ISSUER}) == []


@pytest.mark.parametrize(
    "text",
    ["from webauth.testing import FakeIssuer, FakeIssuer as other\n", "import webauth.testing.FakeIssuer, webauth.testing.FakeIssuer as other\n"],
    ids=["a from-import", "an import"],
)
def test_the_same_name_twice_on_one_line_is_one_finding(build_repo, text):
    """KITIMPORT-6."""
    assert findings(build_repo, {**LOCKED_SHOP, APP: text}) == [(f"{APP}:1", ISSUER)]


def test_the_code_row_stands_with_a_test_kit_row_and_its_fix(build_repo, capsys):
    """KITIMPORT-6: the row is a `test kit` at the import's line with the imported name, its distribution and the way out."""
    files = {**LOCKED_SHOP, APP: "\n" * 11 + IMPORT_ISSUER + "\nuse(FakeIssuer)\n"}
    code, out, err = check_streams(capsys, build_repo(files))
    rows = [(location, row.event, row.fact, row.fix) for location, row in area_finding_rows(out, Area.CODE)]
    assert rows == [(f"{APP}:12", FindingEvent.TEST_KIT, ISSUER, FIX)]
    assert (code, err) == (1, "")
