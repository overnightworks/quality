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


def reaches_by(behaviour: str):
    """The builder of the cases of one behaviour, whose ids read `behaviour: the source`."""

    def reaches(text: str, expected: list[tuple[int, str]], path: str = APP) -> pytest.ParameterSet:
        return pytest.param(path, text, [(path, line, fact) for line, fact in expected], id=behaviour + ": " + " ; ".join(text.splitlines()))

    return reaches


SEND = "_send from shop.clients"
CLIENT = "_Client from shop.clients"
HELPER = "_helper from shop._runtime"


from_import = reaches_by("a from-import")
attribute = reaches_by("an attribute of a bound module")
dotted_string = reaches_by("a dotted string")
call = reaches_by("a call beside a bound module")
occurrence = reaches_by("a marked or repeated occurrence")


@pytest.mark.parametrize(
    ("path", "text", "expected"),
    [
        from_import("from shop.clients import _send", [(1, SEND)]),
        from_import("from .clients import _send", [(1, SEND)]),
        from_import("from . import _flag", [(1, "_flag from shop")]),
        from_import("from ..clients import _send", [(1, SEND)], "src/shop/pay/gateway.py"),
        from_import("from shop.clients import _send as send", [(1, SEND)]),
        from_import("from shop import _runtime", []),
        from_import("from shop import clients, _flag", [(1, "_flag from shop")]),
        from_import("from shop.clients import *", []),
        from_import("from . import _flag", [], "scripts/tool.py"),
        from_import("from ... import _flag", []),
        from_import("from .. import _flag", []),
        from_import("from shop.clients import (\n    _send,\n)", [(2, SEND)]),
        from_import("from shop import (\n    clients,\n    _flag,\n    _other as other,\n)", [(3, "_flag from shop"), (4, "_other from shop")]),
        attribute("import shop._runtime\nshop._runtime.run()", []),
        attribute("import shop._runtime\nshop._runtime._helper", [(2, HELPER)]),
        attribute("import shop.pay.gateway\nshop.pay.gateway._token", [(2, "_token from shop.pay.gateway")]),
        attribute("import shop.clients as c\nc._send", [(2, SEND)]),
        attribute("from shop import clients\nclients._send", [(2, SEND)]),
        attribute("from shop import clients as c\nc._send", [(2, SEND)]),
        attribute("from shop.clients import _Client\n_Client.send()", [(1, CLIENT)]),
        attribute("from shop.clients import _send as send\nsend.cache_clear()", [(1, SEND)]),
        attribute("from shop import clients\ndef f():\n    return clients._send", [(3, SEND)]),
        attribute("from shop import clients\nclients._Client.send", [(2, CLIENT)]),
        attribute("from shop import clients\nx = (clients\n    ._send)", [(3, SEND)]),
        attribute("from shop import clients\nx = (\n    clients.\n    _send\n)", [(4, SEND)]),
        attribute("from shop import clients\nx = (clients._Client\n    .send)", [(2, CLIENT)]),
        attribute("from . import clients\nclients._send", [(2, SEND)]),
        attribute("import shop\nshop._flag", [(2, "_flag from shop")]),
        attribute("from shop import clients\nclients.Client._send", []),
        attribute("def f(obj):\n    return obj._x", []),
        attribute("import other\nother._x", []),
        attribute("import shop\nshop.make()._x", []),
        dotted_string('patch("shop._runtime")', []),
        dotted_string('patch("shop._runtime._helper")', [(1, HELPER)]),
        dotted_string('patch("shop.clients._send")', [(1, SEND)]),
        dotted_string('def f():\n    patch("shop.clients._send")', [(2, SEND)]),
        dotted_string('target = "shop.clients._Client.send"', [(1, CLIENT)]),
        dotted_string('target = "shop.clients.Client._send"', []),
        dotted_string('patch("other._x")', []),
        dotted_string('message = "shop.clients._send is private"', []),
        call('import shop.clients as m\npatch.object(m, "_send")', [(2, SEND)]),
        call('from shop import clients\nmonkeypatch.setattr(clients, "_send", f)', [(2, SEND)]),
        call('from shop import clients\ngetattr(clients, "_send")', [(2, SEND)]),
        call('from shop import clients\ndef f():\n    getattr(clients, "_send")', [(3, SEND)]),
        call('from shop import clients\ngetattr(\n    clients,\n    "_send",\n)', [(4, SEND)]),
        call('import shop\ngetattr(shop, "_runtime")', []),
        call('def f(obj):\n    return getattr(obj, "_x")', []),
        call('from shop import clients\nsetattr(clients, name, 1)', []),
        occurrence("def f():\n    from shop.clients import _send", [(2, SEND)]),
        occurrence("if TYPE_CHECKING:\n    from shop.clients import _Client", [(2, CLIENT)]),
        occurrence("from shop import clients\nif TYPE_CHECKING:\n    x = clients._send", [(3, SEND)]),
        occurrence("from shop.clients import _send\nfrom shop.clients import _send", [(1, SEND), (2, SEND)]),
        occurrence("from shop import clients\nx = clients._send + clients._send", [(2, SEND)]),
        occurrence("from shop import clients\nfrom shop.pay import gateway\nx = clients._send + gateway._send", [(3, SEND), (3, "_send from shop.pay.gateway")]),
        occurrence("from .clients import _send", [(1, SEND)], "src/shop/__init__.py"),
        occurrence("from shop.clients import _send\n__all__ = ['_send']", [(1, SEND)]),
        occurrence("from shop.clients import _send  # noqa: SLF001", [(1, SEND)]),
        occurrence("from shop.clients import _send  # pyright: ignore[reportPrivateUsage]", [(1, SEND)]),
        occurrence("from shop import _flag\nfrom shop.clients import _send", [(1, "_flag from shop"), (2, SEND)]),
        occurrence("x = 'shop.clients._send'\nfrom shop.clients import _Client", [(1, SEND), (2, CLIENT)]),
    ]
)
def test_every_occurrence_counts_at_the_line_of_its_name_once_per_name_module_and_line(path, text, expected):
    """PRIVATE-1, PRIVATE-4, PRIVATE-5, PRIVATE-6, PRIVATE-7, PRIVATE-8, PRIVATE-9, PRIVATE-10, PRIVATE-11, PRIVATE-12,
    PRIVATE-14, PRIVATE-17: a from-import (absolute or relative, not of a private module), an attribute of a bound
    module, a dotted string and a call beside a bound module count wherever a marker or a function or `TYPE_CHECKING`
    puts them, at the line that holds the private name; two statements are two findings, one name on one line is one and
    two owners' same name on one line are two; the findings of a file come sorted by line."""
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


def test_the_shipped_judged_halves_judge_a_test_file():
    """PRIVATE-16: the halves the rule ships with are production and tests."""
    assert judge({**SHOP, "tests/test_app.py": "from shop.clients import _send"}).findings


def test_the_extent_is_the_number_of_files_of_the_judged_halves():
    """PRIVATE-1, PRIVATE-16: the rule's extent counts the files it judged."""
    python_files = [path for path in SHOP if path.endswith(".py")]
    assert judge({**SHOP, "tests/test_a.py": "x = 1\n"}).extent == len(python_files) + 1


@pytest.mark.parametrize(
    ("source", "reason"),
    [
        ("def (:\n", "src/shop/app.py is not valid Python"),
        ("x = " + " + ".join(["1"] * 200_000) + "\n", "src/shop/app.py is nested too deeply to read"),
    ],
    ids=["not Python", "nested too deeply to parse"],
)
def test_a_file_that_does_not_parse_leaves_the_rule_unable_to_judge(source, reason):
    """PRIVATE-15: a file Python cannot parse is `unparsable`, and so is the rule's verdict."""
    with pytest.raises(Unparsable, match=reason):
        judge({**SHOP, APP: source})


@pytest.mark.integration
def test_a_repository_with_a_malformed_configuration_still_gets_the_rule_judged(build_repo):
    """PRIVATE-17: no configuration, readable or not, takes part in the rule."""
    repo = build_repo({**SHOP, APP: "from shop.clients import _send\n", "quality/config.toml": "[secrets]\nignore = []\n"})
    verdict = rule_verdict(repo, Rule.PRIVATE_NAME)
    assert (verdict.refusal, [finding.location for finding in verdict.findings]) == (None, [f"{APP}:1"])


@pytest.mark.integration
def test_the_code_row_stands_with_a_private_name_row_and_exits_one(build_repo, capsys):
    """PRIVATE-13: a reach stands as a `private name` row at its line under the `code` row."""
    code, out, err = check_streams(capsys, build_repo({**SHOP, APP: "from shop.clients import _send\n\nuse(_send)\n"}))
    assert [(location, row.event) for location, row in area_finding_rows(out, Area.CODE)] == [(f"{APP}:1", FindingEvent.PRIVATE_NAME)]
    assert (code, err) == (1, "")
