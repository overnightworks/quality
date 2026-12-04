"""The private-name rule: a private name of a repository's module that another module reaches."""

import pytest

from quality import private_names, process, ratchet
from quality.report import FindingEvent, RuleResult, Unparsable
from quality.rules import Area, Rule
from tests.support.check import area_finding_rows, check_streams, rule_verdict

APP = "src/shop/app.py"
SHOP = {
    "pyproject.toml": "",
    "src/shop/__init__.py": "",
    "src/shop/clients.py": "_send = 1\n",
    "src/shop/_runtime.py": "",
    "src/shop/pay/__init__.py": "",
    "src/shop/pay/gateway.py": "_token = 1\n_send = 1\n",
}
REGULAR_FILE = min(process.REGULAR_FILE_MODES)


def judge(files: dict[str, str]) -> RuleResult:
    """The rule over `files`, every tracked `.py` file read as the door reads them."""
    return private_names.check_private_names(
        {path: REGULAR_FILE for path in files},
        {path: text.encode() for path, text in files.items() if path.endswith(".py")},
    )


def places(files: dict[str, str]) -> list[tuple[str, int | None, str]]:
    return [(finding.path, finding.line, finding.fact) for finding in judge(files).findings]


def reaches(text: str, expected: list[tuple[int, str]], path: str = APP) -> pytest.ParameterSet:
    return pytest.param(path, text, [(path, line, fact) for line, fact in expected], id=text.replace("\n", " ; "))


SEND = "_send from shop.clients"
CLIENT = "_Client from shop.clients"
HELPER = "_helper from shop._runtime"


@pytest.mark.parametrize(
    ("path", "text", "expected"),
    [
        reaches("from shop.clients import _send", [(1, SEND)]),
        reaches("from .clients import _send", [(1, SEND)]),
        reaches("from . import _flag", [(1, "_flag from shop")]),
        reaches("from ..clients import _send", [(1, SEND)], "src/shop/pay/gateway.py"),
        reaches("from shop.clients import _send as send", [(1, SEND)]),
        reaches("from shop import _runtime", []),
        reaches("from shop import clients, _flag", [(1, "_flag from shop")]),
        reaches("from shop.clients import *", []),
        reaches("from . import _flag", [], "scripts/tool.py"),
        reaches("from ... import _flag", []),
        reaches("from .. import _flag", []),
        reaches("from shop.clients import (\n    _send,\n)", [(2, SEND)]),
        reaches("from shop import (\n    clients,\n    _flag,\n    _other as other,\n)", [(3, "_flag from shop"), (4, "_other from shop")]),
    ],
)
def test_a_private_name_taken_by_a_from_import_counts(path, text, expected):
    """PRIVATE-4, PRIVATE-5, PRIVATE-9: a from-import counts, absolute or relative, but not of a private module."""
    assert places({**SHOP, path: text}) == expected


@pytest.mark.parametrize(
    ("path", "text", "expected"),
    [
        reaches("import shop._runtime\nshop._runtime.run()", []),
        reaches("import shop._runtime\nshop._runtime._helper", [(2, HELPER)]),
        reaches("import shop.pay.gateway\nshop.pay.gateway._token", [(2, "_token from shop.pay.gateway")]),
        reaches("import shop.clients as c\nc._send", [(2, SEND)]),
        reaches("from shop import clients\nclients._send", [(2, SEND)]),
        reaches("from shop import clients as c\nc._send", [(2, SEND)]),
        reaches("from shop.clients import _Client\n_Client.send()", [(1, CLIENT)]),
        reaches("from shop.clients import _send as send\nsend.cache_clear()", [(1, SEND)]),
        reaches("from shop import clients\ndef f():\n    return clients._send", [(3, SEND)]),
        reaches("from shop import clients\nclients._Client.send", [(2, CLIENT)]),
        reaches("from . import clients\nclients._send", [(2, SEND)]),
        reaches("import shop\nshop._flag", [(2, "_flag from shop")]),
        reaches("from shop import clients\nclients.Client._send", []),
        reaches("def f(obj):\n    return obj._x", []),
        reaches("import other\nother._x", []),
        reaches("import shop\nshop.make()._x", []),
    ],
)
def test_a_private_name_read_as_an_attribute_of_a_bound_module_counts(path, text, expected):
    """PRIVATE-4, PRIVATE-6, PRIVATE-10: `m._x` counts where `m` or a chain names a module the file imports, with or
    without more attributes; a class member and a local object do not."""
    assert places({**SHOP, path: text}) == expected


@pytest.mark.parametrize(
    ("path", "text", "expected"),
    [
        reaches('patch("shop._runtime")', []),
        reaches('patch("shop._runtime._helper")', [(1, HELPER)]),
        reaches('patch("shop.clients._send")', [(1, SEND)]),
        reaches('def f():\n    patch("shop.clients._send")', [(2, SEND)]),
        reaches('target = "shop.clients._Client.send"', [(1, CLIENT)]),
        reaches('target = "shop.clients.Client._send"', []),
        reaches('patch("other._x")', []),
        reaches('message = "shop.clients._send is private"', []),
    ],
)
def test_a_private_name_inside_a_dotted_string_counts(path, text, expected):
    """PRIVATE-4, PRIVATE-7, PRIVATE-10: a string that is a dotted name counts as the same name in code would."""
    assert places({**SHOP, path: text}) == expected


@pytest.mark.parametrize(
    ("path", "text", "expected"),
    [
        reaches('import shop.clients as m\npatch.object(m, "_send")', [(2, SEND)]),
        reaches('from shop import clients\nmonkeypatch.setattr(clients, "_send", f)', [(2, SEND)]),
        reaches('from shop import clients\ngetattr(clients, "_send")', [(2, SEND)]),
        reaches('from shop import clients\ndef f():\n    getattr(clients, "_send")', [(3, SEND)]),
        reaches('from shop import clients\ngetattr(\n    clients,\n    "_send",\n)', [(4, SEND)]),
        reaches('import shop\ngetattr(shop, "_runtime")', []),
        reaches('def f(obj):\n    return getattr(obj, "_x")', []),
        reaches('from shop import clients\nsetattr(clients, name, 1)', []),
    ],
)
def test_a_private_name_given_to_a_call_beside_a_bound_module_counts(path, text, expected):
    """PRIVATE-4, PRIVATE-8: a call counts when its first argument names a module the file imports and its second is a
    string holding a private name, whoever the callee is."""
    assert places({**SHOP, path: text}) == expected


@pytest.mark.parametrize(
    ("name", "counts"),
    [("__version__", False), ("__cache", True), ("_", False), ("_x", True)],
    ids=["a dunder", "a double underscore", "the throwaway name", "a single underscore"],
)
def test_a_private_name_starts_with_an_underscore_is_longer_than_one_and_is_no_dunder(name, counts):
    """PRIVATE-2: `_x` and `__x` are private, `_` and `__version__` are not."""
    assert bool(places({**SHOP, APP: f"from shop.clients import {name}"})) is counts


@pytest.mark.parametrize(
    ("path", "text", "expected"),
    [
        reaches("def f():\n    from shop.clients import _send", [(2, SEND)]),
        reaches("if TYPE_CHECKING:\n    from shop.clients import _Client", [(2, CLIENT)]),
        reaches("from shop import clients\nif TYPE_CHECKING:\n    x = clients._send", [(3, SEND)]),
        reaches("from shop.clients import _send\nfrom shop.clients import _send", [(1, SEND), (2, SEND)]),
        reaches("from shop import clients\nx = clients._send + clients._send", [(2, SEND)]),
        reaches("from shop import clients\nfrom shop.pay import gateway\nx = clients._send + gateway._send", [(3, SEND)]),
        reaches("from .clients import _send", [(1, SEND)], "src/shop/__init__.py"),
        reaches("from shop.clients import _send\n__all__ = ['_send']", [(1, SEND)]),
        reaches("from shop.clients import _send  # noqa: SLF001", [(1, SEND)]),
        reaches("from shop.clients import _send  # pyright: ignore[reportPrivateUsage]", [(1, SEND)]),
        reaches("from shop import _flag\nfrom shop.clients import _send", [(1, "_flag from shop"), (2, SEND)]),
        reaches("x = 'shop.clients._send'\nfrom shop.clients import _Client", [(1, SEND), (2, CLIENT)]),
    ],
)
def test_every_occurrence_counts_once_per_name_and_line_whatever_marks_it(path, text, expected):
    """PRIVATE-1, PRIVATE-11, PRIVATE-12, PRIVATE-14, PRIVATE-17: an import in a function or under TYPE_CHECKING, a
    re-export in an `__init__`, a name in `__all__` and a line with a marker all count; two statements are two
    findings and one line is one; the findings of a file come sorted by line."""
    assert places({**SHOP, path: text}) == expected


@pytest.mark.parametrize(
    ("path", "text"),
    [
        ("src/shop/clients.py", "from shop.clients import _send"),
        ("src/shop/clients.py", "import shop.clients\nshop.clients._send"),
        ("src/shop/clients.py", "from . import clients\nclients._send"),
        ("src/shop/__init__.py", "from . import _flag"),
    ],
    ids=["from-import", "attribute", "relative binding", "package init"],
)
def test_a_file_reaching_into_its_own_module_counts_nothing(path, text):
    """PRIVATE-9: a file's reach into its own module is no reach."""
    assert places({**SHOP, path: text}) == []


def test_a_module_in_a_namespace_package_and_in_a_member_project_is_a_module_of_the_repository():
    """PRIVATE-3: a package without an `__init__.py` and a package of a member project are packages."""
    files = {
        "pyproject.toml": "",
        "src/space/inner.py": "_x = 1\n",
        "services/api/pyproject.toml": "",
        "services/api/src/api/routes.py": "_y = 1\n",
        "scripts/tool.py": "from space.inner import _x\nfrom api.routes import _y\n",
    }
    assert places(files) == [("scripts/tool.py", 1, "_x from space.inner"), ("scripts/tool.py", 2, "_y from api.routes")]


def test_the_findings_of_files_read_in_any_order_come_sorted_by_path():
    """PRIVATE-14: the files are sorted by path whatever the order they were read in."""
    reach = "from shop.clients import _send"
    paths = [path for path, _, _ in places({**SHOP, "src/shop/z.py": reach, "src/shop/a.py": reach})]
    assert paths == ["src/shop/a.py", "src/shop/z.py"]


def test_a_finding_names_the_name_and_its_module_and_the_ways_out():
    """PRIVATE-13: the event is `private name`, the fact names the name and its module, and the fix says how to leave it."""
    (finding,) = judge({**SHOP, APP: "from shop.clients import _send"}).findings
    assert (finding.rule, finding.event, finding.location, finding.fact) == (
        Rule.PRIVATE_NAME, FindingEvent.PRIVATE_NAME, f"{APP}:1", SEND
    )
    assert finding.fix == (
        "make it public at its owner, move the code that needs it into its owner, or test through the owner's public names"
    )


@pytest.mark.parametrize(
    ("halves", "path", "counts"),
    [
        ({ratchet.Area.PRODUCTION}, APP, True),
        ({ratchet.Area.PRODUCTION}, "scripts/tool.py", True),
        ({ratchet.Area.PRODUCTION}, "tests/test_app.py", False),
        ({ratchet.Area.TESTS}, "tests/test_app.py", True),
        ({ratchet.Area.TESTS}, APP, False),
    ],
    ids=["production in production", "a script is production", "a test with production judged", "a test with tests judged", "production with tests judged"],
)
def test_the_judged_halves_decide_which_importers_count_and_are_read_when_the_rule_runs(monkeypatch, halves, path, counts):
    """PRIVATE-16: the rule judges the halves `JUDGED_HALVES` holds when it runs, production from `ratchet.area_of`."""
    monkeypatch.setattr(private_names, "JUDGED_HALVES", frozenset(halves))
    assert bool(judge({**SHOP, path: "from shop.clients import _send"}).findings) is counts


def test_the_extent_is_the_number_of_files_of_the_judged_halves():
    """PRIVATE-1, PRIVATE-16: the rule's extent counts the files it judged."""
    production = [path for path in SHOP if path.endswith(".py")]
    assert judge({**SHOP, "tests/test_a.py": "x = 1\n"}).extent == len(production)


def test_a_file_that_does_not_parse_leaves_the_rule_unable_to_judge():
    """PRIVATE-15: a file Python cannot parse is `unparsable`, and so is the rule's verdict."""
    with pytest.raises(Unparsable, match="src/shop/app.py is not valid Python"):
        judge({**SHOP, APP: "def (:\n"})


@pytest.mark.integration
def test_a_repository_with_a_malformed_configuration_still_gets_the_rule_judged(build_repo):
    """PRIVATE-17: no configuration, readable or not, takes part in the rule."""
    repo = build_repo({**SHOP, APP: "from shop.clients import _send\n", "quality/config.toml": "[secrets]\nignore = []\n"})
    verdict = rule_verdict(repo, Rule.PRIVATE_NAME)
    assert (verdict.refusal, [finding.location for finding in verdict.findings]) == (None, [f"{APP}:1"])


@pytest.mark.integration
def test_the_code_row_stands_with_a_private_name_row_and_exits_one(build_repo, capsys):
    """PRIVATE-13: a reach stands as a `private name` row at its line under the `code` row."""
    code, out, err = check_streams(capsys, build_repo({**SHOP, APP: "from shop.clients import _send\n"}))
    assert [(location, row.event) for location, row in area_finding_rows(out, Area.CODE)] == [(f"{APP}:1", FindingEvent.PRIVATE_NAME)]
    assert (code, err) == (1, "")
