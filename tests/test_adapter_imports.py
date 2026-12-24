"""The adapter-import rule: a core unit test imports no adapter the repository's `core-imports-no-adapter` contract names."""

import pytest

from quality import architecture
from quality.baseline_file import BASELINE_PATH, load_baseline
from quality.report import CannotJudge, FindingEvent, NoteEvent, Unparsable
from quality.rules import Area, Rule
from tests.support.architecture import (
    ADAPTER_IMPORT,
    CORE_TEST,
    adapter_contract,
    adapter_findings,
    adapter_refusal,
    adapter_split,
    adapter_verdict,
    contracts_ini,
    contracts_toml,
    imports_findings,
    pytest_markers,
    shop_with_adapters,
)
from tests.support.baselines import adapter_table
from tests.support.check import check_output, check_result, refusal_row, rule_notes
from tests.support.door import CHECK_WORD, fixed
from tests.support.layout import CONFIG, assert_prints_as_kind, declaring, root_declaring
from tests.support.merge import ONE_JOB

pytestmark = pytest.mark.integration


REPOSITORY_EVENTS = (FindingEvent.UNLISTED, FindingEvent.CONFLICT)
SUPPORT = "tests/support/stores.py"


@pytest.fixture
def red(build_repo):
    def locate(tests: dict[str, str], contract: dict | None = None, extra: dict[str, str] | None = None, **session) -> list[str]:
        repo = build_repo({**shop_with_adapters(tests, contract, **session), **(extra or {})})
        return [finding.location for finding in adapter_findings(repo) if finding.event not in REPOSITORY_EVENTS]

    return locate


@pytest.mark.parametrize(
    "files",
    [
        pytest.param({}, id="no config"),
        pytest.param({"pyproject.toml": "[project]\nname = 'shop'\n"}, id="a config without the section"),
    ],
)
def test_a_repository_without_an_import_config_is_judged_by_nothing(build_repo, files):
    """ADAPTERIMPORT-1, ADAPTERIMPORT-2: without a config the rule judges nothing and refuses nothing."""
    repo = build_repo({"src/shop/__init__.py": "", CORE_TEST: ADAPTER_IMPORT, **files})
    assert adapter_findings(repo) == []


BROKEN_CONTRACT = {"type": "forbidden", "source_modules": ["shop.main"], "forbidden_modules": ["shop.adapters"]}
ON_ANOTHER_TYPE = {"id": architecture.ADAPTER_CONTRACT_ID, "type": "independence", "modules": ["shop.core", "shop.adapters"]}


def configured(config: str, text: str, tests: dict[str, str]) -> dict[str, str]:
    """The `shop` repository whose one import-linter config is `config`, holding `text`."""
    files = shop_with_adapters(tests)
    del files["pyproject.toml"]
    declared = {CONFIG: root_declaring(config)} if config == "setup.cfg" else {}
    return {**files, **declared, config: text}


@pytest.mark.parametrize(
    ("config", "text"),
    [
        pytest.param("pyproject.toml", contracts_toml({"guard": adapter_split()}), id="no id"),
        pytest.param("pyproject.toml", contracts_toml({"guard": adapter_split(id="another-id")}), id="another id"),
        pytest.param("pyproject.toml", contracts_toml({"guard": ON_ANOTHER_TYPE}), id="the id on another contract type"),
        pytest.param("pyproject.toml", contracts_toml({}), id="a config without any contract"),
        pytest.param(".importlinter", contracts_ini({"guard": adapter_split()}), id="in .importlinter"),
        pytest.param("setup.cfg", contracts_ini({"guard": adapter_split()}), id="in setup.cfg"),
    ],
)
def test_a_config_without_the_contract_is_one_missing_finding_at_the_config(build_repo, capsys, config, text):
    """ADAPTERIMPORT-1, ADAPTERIMPORT-2: only a `forbidden` contract with the id answers R11."""
    repo = build_repo(configured(config, text, {CORE_TEST: ADAPTER_IMPORT}))
    (finding,) = adapter_findings(repo)
    assert (finding.location, finding.event) == (config, FindingEvent.MISSING)
    assert all(part in finding.fact for part in (architecture.ADAPTER_CONTRACT_ID, "R11"))
    assert config in finding.fix
    code, output = check_output(capsys, repo)
    assert (code, "1 finding in 1 area" in output.splitlines()[-1], "0 contracts" in output) == (1, True, False)


@pytest.mark.parametrize(
    "files",
    [
        pytest.param({CORE_TEST: ADAPTER_IMPORT, "tests/test_main.py": ADAPTER_IMPORT}, id="tests that reach an adapter"),
        pytest.param({CORE_TEST: ADAPTER_IMPORT, BASELINE_PATH: "[adapter_imports\n"}, id="an unreadable baseline"),
        pytest.param({CORE_TEST: "def broken(:\n"}, id="a test module Python cannot parse"),
    ],
)
def test_without_the_contract_the_missing_finding_is_all_the_imports_rules_say(build_repo, files):
    """ADAPTERIMPORT-2, INTEGRATION-1: the finding reads no test and no baseline, and `integration-marker` stays silent."""
    repo = build_repo(shop_with_adapters(files, adapter_split()))
    result = check_result(repo, named=[Area.IMPORTS])
    assert [verdict.refusal for verdict in result.verdicts if verdict.refusal is not None] == []
    assert [(finding.rule, finding.event) for verdict in result.verdicts for finding in verdict.findings] == [
        (Rule.ADAPTER_IMPORT, FindingEvent.MISSING),
    ]


def test_the_fix_writes_no_contract_and_the_missing_finding_stands(build_repo, capsys):
    """ADAPTERIMPORT-2, ADAPTERIMPORT-27: which modules are the core is the repository's decision."""
    held = {BASELINE_PATH: adapter_table({"tests/core": 5})}
    repo = build_repo({**shop_with_adapters({CORE_TEST: ADAPTER_IMPORT}, adapter_split()), **held})
    before = (repo / "pyproject.toml").read_bytes()
    code, out, _ = fixed(capsys, repo, CHECK_WORD, "--fix")
    assert (code, architecture.ADAPTER_CONTRACT_ID in out, (repo / "pyproject.toml").read_bytes()) == (1, True, before)
    assert load_baseline((repo / BASELINE_PATH).read_text(encoding="utf-8")).adapter_imports == {"tests/core": 5}


def test_a_broken_contract_and_the_missing_one_are_both_found(build_repo):
    """ADAPTERIMPORT-2: the missing contract hides no broken one."""
    repo = build_repo(shop_with_adapters({}) | {"pyproject.toml": contracts_toml({"guard": adapter_split(), "broken": BROKEN_CONTRACT})})
    result = check_result(repo, named=[Area.IMPORTS])
    assert [finding.event for verdict in result.verdicts for finding in verdict.findings] == [FindingEvent.BROKEN, FindingEvent.MISSING]


@pytest.mark.parametrize(
    "files",
    [
        pytest.param({"pyproject.toml": contracts_toml({"guard": adapter_split(type="custom")})}, id="a config that cannot be read"),
        pytest.param({".importlinter": contracts_ini({"guard": adapter_split()})}, id="two configs"),
        pytest.param({"pyproject.toml": contracts_toml({"a": adapter_contract(), "b": adapter_contract()})}, id="two contracts with the id"),
    ],
)
def test_a_config_that_leaves_the_contract_open_is_refused_and_never_missing(build_repo, files):
    """ADAPTERIMPORT-3, ADAPTERIMPORT-20: a refusal wins over the finding."""
    repo = build_repo(shop_with_adapters({}, adapter_split()) | files)
    verdict = adapter_verdict(repo)
    assert (verdict.refusal is None, verdict.findings) == (False, ())


CORE_IMPORTS = [
    pytest.param(ADAPTER_IMPORT, [f"{CORE_TEST}:1"], id="a forbidden module"),
    pytest.param("import shop.adapters\n", [f"{CORE_TEST}:1"], id="a forbidden package"),
    pytest.param("from shop import adapters\n", [f"{CORE_TEST}:1"], id="a from-import of an adapter"),
    pytest.param("from shop.adapters.db import connect\n", [f"{CORE_TEST}:1"], id="a name of an adapter module"),
    pytest.param("from shop import core\n", [], id="an ancestor of an adapter is a namespace"),
    pytest.param("import shop\n", [], id="a bare import of the root package"),
    pytest.param("import shop.core.config_stores\nimport pytest\n", [], id="a core module and a third-party name"),
    pytest.param("def f():\n    import shop.adapters.db\n", [f"{CORE_TEST}:2"], id="inside a function"),
    pytest.param("from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    import shop.adapters.db\n", [f"{CORE_TEST}:3"], id="under TYPE_CHECKING"),
    pytest.param("import shop.main\n", [f"{CORE_TEST}:1"], id="a composition module that imports an adapter"),
]


@pytest.mark.parametrize(("content", "expected"), CORE_IMPORTS)
def test_a_core_test_is_red_for_an_import_that_is_or_reaches_an_adapter(red, content, expected):
    """ADAPTERIMPORT-9, ADAPTERIMPORT-10, ADAPTERIMPORT-11, ADAPTERIMPORT-12, ADAPTERIMPORT-13, ADAPTERIMPORT-15: which names of a core test are red, at which line."""
    assert red({CORE_TEST: content}) == expected


@pytest.mark.parametrize(
    ("init", "expected"),
    [
        pytest.param("from shop import adapters\n", [f"{CORE_TEST}:1"], id="an ancestor whose init imports the forbidden child is red"),
        pytest.param("from shop.main import compose\n", [f"{CORE_TEST}:1"], id="an ancestor whose init imports a module that reaches an adapter is red"),
        pytest.param("", [], id="an ancestor whose init imports nothing is clean"),
        pytest.param("from shop.core import config\n", [], id="an ancestor whose init imports a pure sibling is clean"),
    ],
)
def test_an_ancestor_of_an_adapter_is_red_only_by_what_its_own_init_imports(red, init, expected):
    """ADAPTERIMPORT-12: the ancestor stays a namespace below it; its `__init__` imports are judged."""
    assert red({CORE_TEST: "import shop\n"}, extra={"src/shop/__init__.py": init}) == expected


def test_a_finding_names_the_adapter_a_name_is_or_reaches_and_prints_as_its_kind(build_repo, capsys):
    """ADAPTERIMPORT-16: the fact names the forbidden module a name is or reaches."""
    repo = build_repo(shop_with_adapters({CORE_TEST: "import shop.main\nimport shop.adapters.db\n"}))
    assert [(finding.event, finding.fact) for finding in adapter_findings(repo)] == [
        (FindingEvent.ADAPTER_IMPORT, "imports shop.adapters (through shop.main)"), (FindingEvent.ADAPTER_IMPORT, "imports shop.adapters"),
    ]
    assert check_output(capsys, repo)[0] == 1


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        pytest.param("from shop.adapters import db, queries\n", "imports shop.adapters", id="several names of one forbidden module"),
        pytest.param("from shop.adapters.db import connect, close\n", "imports shop.adapters", id="several names of one forbidden submodule"),
        pytest.param("from shop import adapters, web\n", "imports shop.adapters, shop.web", id="names of two forbidden modules"),
    ],
)
def test_a_finding_names_each_forbidden_module_once_per_statement(build_repo, content, expected):
    """ADAPTERIMPORT-16: one statement is one finding whose fact names each forbidden module once."""
    web = {"src/shop/web/__init__.py": "", "src/shop/web/views.py": ""}
    files = {CORE_TEST: content, "src/shop/adapters/queries.py": "", **web}
    forbidden = adapter_contract(forbidden=("shop.adapters", "shop.web"))
    (finding,) = adapter_findings(build_repo(shop_with_adapters(files, forbidden)))
    assert finding.fact == expected


def test_a_finding_names_each_support_module_that_carried_a_forbidden_module_once(build_repo):
    """ADAPTERIMPORT-16: the carriers of one forbidden module are listed once each, sorted."""
    files = {
        CORE_TEST: "from tests.support import stores, other\n", SUPPORT: "from shop.adapters import db, queries\n",
        "tests/support/other.py": "import shop.adapters.db\nimport shop.adapters.queries\n", "src/shop/adapters/queries.py": "",
    }
    (finding,) = adapter_findings(build_repo(shop_with_adapters(files)))
    assert finding.fact == f"imports shop.adapters (through tests/support/other.py, {SUPPORT})"


def test_a_finding_keeps_a_direct_import_visible_beside_the_support_module_that_also_carried_it(build_repo):
    """ADAPTERIMPORT-16: a statement that is a forbidden module and also reaches it through support names both."""
    files = {CORE_TEST: "import tests.support.stores, shop.adapters.db\n", SUPPORT: "import shop.adapters.db\n"}
    (finding,) = adapter_findings(build_repo(shop_with_adapters(files)))
    assert finding.fact == f"imports shop.adapters (directly, through {SUPPORT})"


@pytest.mark.parametrize(
    ("content", "init", "expected"),
    [
        pytest.param("import shop.adapters.db, tests.support.stores\n", "", f"imports shop.adapters (directly, through {SUPPORT})",
                     id="a statement that is the adapter says directly"),
        pytest.param("import shop.main, tests.support.stores\n", "", f"imports shop.adapters (through shop.main, {SUPPORT})",
                     id="a statement that reaches the adapter names the module it reaches through"),
        pytest.param("import shop, tests.support.stores\n", "from shop import adapters\n", f"imports shop.adapters (through shop, {SUPPORT})",
                     id="an ancestor whose init reaches the adapter names the ancestor"),
    ],
)
def test_a_row_says_directly_only_where_the_statement_is_or_lies_inside_the_forbidden_module(build_repo, content, init, expected):
    """ADAPTERIMPORT-16, ADAPTERIMPORT-37: `directly` is the statement's own forbidden module; a reached one names what it came through."""
    files = {CORE_TEST: content, SUPPORT: "import shop.adapters.db\n", "src/shop/__init__.py": init}
    (finding,) = adapter_findings(build_repo(shop_with_adapters(files)))
    assert finding.fact == expected


def test_a_finding_prints_as_one_row_of_its_own_kind(build_repo, capsys):
    """ADAPTERIMPORT-16, ROW-7, ROW-14: one finding at `path:line`, its fact naming the adapter."""
    repo = build_repo(shop_with_adapters({CORE_TEST: ADAPTER_IMPORT}))
    assert_prints_as_kind(capsys, repo, Rule.ADAPTER_IMPORT, FindingEvent.ADAPTER_IMPORT, "shop.adapters")


def test_a_clean_imports_row_counts_its_contracts_with_the_adapter_contract_declared(build_repo, capsys):
    """ADAPTERIMPORT-16, ROW-11: judging the declared split leaves the imports row its contract count."""
    repo = build_repo(shop_with_adapters({CORE_TEST: "import shop.core.config\n"}))
    code, out = check_output(capsys, repo)
    (row,) = [line for line in out.splitlines() if line.split()[1:2] == ["imports"]]
    assert (code, row.split()[2:]) == (0, ["clean", "1", "contract"])


FOUND = [f"{CORE_TEST}:1"]


@pytest.mark.parametrize(
    ("contract", "content", "main", "expected"),
    [
        pytest.param(adapter_contract(forbidden=("uvicorn",)), "import shop.main\n", "import uvicorn.config\n", {True: FOUND, False: []},
                     id="a module that reaches a squashed external"),
        pytest.param(adapter_contract(forbidden=("agent_runtime_client",)), "import shop.main\nimport shop.core.config\n", "", {True: [], False: []},
                     id="a forbidden external nothing imports"),
        pytest.param(adapter_contract(forbidden=("psycopg",)), "import psycopg.pool\n", "", {True: FOUND, False: FOUND},
                     id="an imported external forbidden module"),
    ],
)
@pytest.mark.parametrize("external", [True, False], ids=["with external packages", "without"])
def test_a_forbidden_external_package_is_an_adapter_by_its_name_and_by_what_reaches_it(red, contract, content, main, expected, external):
    """ADAPTERIMPORT-13, ADAPTERIMPORT-14: a forbidden external package stands in the graph only as a squashed module,
    and one nothing imports is no module there at all."""
    judged = red({CORE_TEST: content}, contract, {"src/shop/main.py": main}, include_external_packages=external)
    assert judged == expected[external]


SUBMODULE_CONTRACT = adapter_contract(forbidden=("shop.adapters", "agents.mcp_server"))


@pytest.mark.parametrize(
    ("content", "support", "expected"),
    [
        pytest.param("import agents.mcp_server\n", "", FOUND, id="a core test importing the forbidden submodule"),
        pytest.param("import shop.core.support\n", "import agents.mcp_server\n", FOUND, id="through a support module"),
        pytest.param("import agents.client\n", "", [], id="a sibling submodule that is not forbidden"),
    ],
)
def test_a_forbidden_external_submodule_is_an_adapter_the_core_test_is_judged_by(red, content, support, expected):
    """ADAPTERIMPORT-13, ADAPTERIMPORT-14: the reach is computed on the graph the contract is judged on, which holds
    the external submodules the contract names."""
    importers = {"src/shop/main.py": "import agents.mcp_server\nimport agents.client\n", "src/shop/core/support.py": support}
    assert red({CORE_TEST: content}, SUBMODULE_CONTRACT, importers, include_external_packages=True) == expected


@pytest.mark.parametrize(
    ("importer", "expected"),
    [
        pytest.param("import agents.mcp_server\n", [], id="a module importing the forbidden submodule"),
        pytest.param("import agents.client\n", ["src/shop/pricing.py"], id="a module importing a sibling submodule"),
    ],
)
def test_a_module_importing_a_forbidden_external_submodule_is_not_unlisted(build_repo, importer, expected):
    """ADAPTERIMPORT-32: the module reaches the adapter by the reach of ADAPTERIMPORT-14."""
    repo = build_repo(shop_plus({"src/shop/pricing.py": importer}, contract=SUBMODULE_CONTRACT, include_external_packages=True))
    assert unlisted_files(repo) == expected


@pytest.mark.parametrize(
    ("contract", "content", "expected"),
    [
        pytest.param(adapter_contract(as_packages=True), ADAPTER_IMPORT, [f"{CORE_TEST}:1"], id="inside a forbidden package"),
        pytest.param(adapter_contract(source=("shop.core.config",), as_packages=False), ADAPTER_IMPORT, FOUND, id="inside it, not as packages"),
        pytest.param(adapter_contract(source=("shop.core.config",), as_packages=False), "import shop.adapters\n", [f"{CORE_TEST}:1"], id="the module itself, not as packages"),
        pytest.param(adapter_contract(source=("shop.core.config",), as_packages=False), "import shop.main\n", FOUND, id="a module reaching a submodule, not as packages"),
        pytest.param(adapter_contract(as_packages=False), ADAPTER_IMPORT, [], id="a subject below an exact source module"),
    ],
)
def test_as_packages_decides_only_what_lies_inside_the_core(red, contract, content, expected):
    """ADAPTERIMPORT-5, ADAPTERIMPORT-11, ADAPTERIMPORT-14: only the core is matched by prefix with `as_packages`; an adapter
    is a module and every module inside it, and its importers are found as a package."""
    assert red({CORE_TEST: content}, contract) == expected


@pytest.mark.parametrize(
    ("contract", "path", "expected"),
    [
        pytest.param(adapter_contract(), CORE_TEST, True, id="a core test"),
        pytest.param(adapter_contract(source=("shop",)), "tests/adapters/test_db.py", False, id="a subject inside an adapter package"),
        pytest.param(adapter_contract(source=("shop",), forbidden=("shop.adapters.db",)), "tests/adapters/test_db.py", False, id="a subject that is an adapter module"),
        pytest.param(adapter_contract(), "tests/test_main.py", False, id="a composition module outside the core"),
        pytest.param(adapter_contract(source=("shop",)), "tests/test_shop.py", True, id="a test named after its package, the package inside the core"),
        pytest.param(adapter_contract(), "tests/test_shop.py", False, id="a test named after its package, the package outside the core"),
        pytest.param(adapter_contract(), "tests/core/test_config_extra.py", True, id="an aspect after the subject"),
        pytest.param(adapter_contract(forbidden=("shop.core.config_stores",)), "tests/core/test_config_stores.py", False, id="the longest key is the subject"),
        pytest.param(adapter_contract(), "tests/core/test_nothing_known.py", True, id="a test that mirrors nothing has no subject"),
        pytest.param(adapter_contract(), "tests/scripts/test_tool.py", False, id="a script test"),
        pytest.param(adapter_contract(), "tests/workflows/test_gate.py", False, id="a workflow test"),
        pytest.param(adapter_contract(), "tests/e2e/test_flow.py", False, id="an end-to-end test"),
        pytest.param(adapter_contract(), "tests/core/conftest.py", False, id="a conftest"),
        pytest.param(adapter_contract(source=("shop",)), "tests/api/test_db.py", True, id="a test whose folder mirrors no package"),
    ],
)
def test_a_test_is_judged_when_its_subject_lies_in_the_core_outside_every_adapter(red, contract, path, expected):
    """ADAPTERIMPORT-4, ADAPTERIMPORT-5, ADAPTERIMPORT-6, ADAPTERIMPORT-7, ADAPTERIMPORT-8: the module a test is named after decides whether it is a core test, by names alone."""
    assert red({path: ADAPTER_IMPORT}, contract) == ([f"{path}:1"] if expected else [])


def test_a_test_named_after_its_package_is_that_packages_even_beside_a_module_of_the_same_name(red):
    """ADAPTERIMPORT-4, ADAPTERIMPORT-5: `shop` the package, not `shop.shop` the module, is the subject of `test_shop.py`."""
    contract = adapter_contract(source=("shop",), forbidden=("shop.adapters", "shop.shop"))
    assert red({"tests/test_shop.py": ADAPTER_IMPORT}, contract, extra={"src/shop/shop.py": ""}) == ["tests/test_shop.py:1"]


def test_a_test_a_layout_declaration_exempts_has_no_subject_and_is_judged(red):
    """ADAPTERIMPORT-6: a `test-layout` declaration is no path allowlist for this rule."""
    path = "tests/adapters/test_db.py"
    contract = adapter_contract(source=("shop",))
    assert red({path: ADAPTER_IMPORT}, contract) == []
    declared = {CONFIG: ONE_JOB + declaring(path, rule="test-layout")}
    assert red({path: ADAPTER_IMPORT}, contract, extra=declared) == [f"{path}:1"]


@pytest.mark.parametrize(
    ("path", "code", "helper", "contract", "expected"),
    [
        pytest.param("tests/core/test_config_process.py", "import shop.core.config\n", "tests/core/support/config_process.py",
                     adapter_contract(forbidden=("shop.core.config",)), False, id="a helper key never replaces the module key as subject"),
        pytest.param("tests/test_restart_wait.py", ADAPTER_IMPORT, "tests/support/restart.py", adapter_contract(), True,
                     id="a test only the helper case accepts has no subject"),
    ],
)
def test_a_helper_key_names_no_subject(red, path, code, helper, contract, expected):
    """ADAPTERIMPORT-6, LAYOUT-50: a helper in `support/` that accepts a test is no module the test is named after."""
    assert red({path: code, helper: ""}, contract) == ([f"{path}:1"] if expected else [])


def test_a_test_of_a_project_the_layout_rules_do_not_judge_is_judged(red):
    """ADAPTERIMPORT-6: a project without a package has no mirror, so its tests have no subject."""
    member = {"tool/pyproject.toml": "", "tool/tests/test_db.py": ADAPTER_IMPORT}
    assert red({}, adapter_contract(source=("shop",)), extra=member) == ["tool/tests/test_db.py:1"]


@pytest.mark.parametrize(
    ("support", "test", "expected"),
    [
        pytest.param({SUPPORT: ADAPTER_IMPORT}, "from tests.support import stores\n", [f"{CORE_TEST}:1"], id="one hop"),
        pytest.param({SUPPORT: ADAPTER_IMPORT}, "import tests.support.stores\n", [f"{CORE_TEST}:1"], id="a dotted module"),
        pytest.param({SUPPORT: "import tests.support.deeper\n", "tests/support/deeper.py": ADAPTER_IMPORT}, "from tests.support import stores\n",
                     [f"{CORE_TEST}:1"], id="two hops"),
        pytest.param({SUPPORT: "import tests.support.other\n", "tests/support/other.py": "import tests.support.stores\n" + ADAPTER_IMPORT},
                     "from tests.support import stores\n", [f"{CORE_TEST}:1"], id="a cycle of support modules"),
        pytest.param({"tests/support/__init__.py": ADAPTER_IMPORT}, "import tests.support\n", [f"{CORE_TEST}:1"], id="a package initializer"),
        pytest.param({"tests/support/__init__.py": ADAPTER_IMPORT}, "from .. import support\n", [f"{CORE_TEST}:1"], id="a package initializer, relative"),
        pytest.param({SUPPORT: "import shop.core.config\n"}, "from tests.support import stores\n", [], id="a clean support module"),
        pytest.param({SUPPORT: "", "tests/support/unused.py": ADAPTER_IMPORT}, "from tests.support import stores\n", [], id="a support module no core test imports"),
    ],
)
def test_the_imports_of_the_support_modules_a_core_test_imports_are_its_own(red, support, test, expected):
    """ADAPTERIMPORT-9: support modules are followed through further support modules and judged as the test's imports."""
    findings = red({CORE_TEST: test, **support})
    assert findings == expected


def test_a_cycle_of_support_modules_is_one_finding_naming_the_module_that_imports_the_adapter(build_repo):
    """ADAPTERIMPORT-9, ADAPTERIMPORT-16: each support module is read once and the finding names the one that carried the adapter."""
    files = {
        CORE_TEST: "from tests.support import stores\n", SUPPORT: "import tests.support.other\n",
        "tests/support/other.py": "import tests.support.stores\n" + ADAPTER_IMPORT,
    }
    (finding,) = adapter_findings(build_repo(shop_with_adapters(files)))
    assert finding.fact == "imports shop.adapters (through tests/support/other.py)"


def test_findings_are_all_printed_sorted_by_path_and_line(red):
    """ADAPTERIMPORT-17: findings are sorted by path and line, not in the order the walk finds them."""
    tests = {
        "tests/core/test_config_stores.py": "x = 1\n" + ADAPTER_IMPORT,
        CORE_TEST: "import os\nimport shop.main\n\n" + ADAPTER_IMPORT,
    }
    assert red(tests) == [f"{CORE_TEST}:2", f"{CORE_TEST}:4", "tests/core/test_config_stores.py:2"]


def shop_plus(files: dict[str, str], tests: dict[str, str] | None = None, contract: dict | None = None, **session) -> dict[str, str]:
    """The `shop` repository with `files` added to its source."""
    return {**shop_with_adapters(tests or {}, contract, **session), **files}


def unlisted_files(repo) -> list[str]:
    return [finding.path for finding in adapter_findings(repo) if finding.event is FindingEvent.UNLISTED]


PRICING = {"src/shop/pricing.py": ""}
WEB = {"src/shop/web/__init__.py": "", "src/shop/web/views.py": "import shop.main\n", "src/shop/web/forms.py": ""}
PRICING_PACKAGE = {"src/shop/pricing/__init__.py": "", "src/shop/pricing/rules.py": ""}
CORE_MODULES = ["src/shop/core/config.py", "src/shop/core/config_stores.py"]
FOLDED = {True: ["src/shop/pricing/__init__.py"], False: [*CORE_MODULES, "src/shop/pricing/__init__.py", "src/shop/pricing/rules.py"]}


def test_a_module_that_reaches_no_adapter_and_is_neither_core_nor_an_adapter_is_unlisted_at_its_file(build_repo):
    """ADAPTERIMPORT-32, ADAPTERIMPORT-33: the row names the module and the lists that would take it."""
    (finding,) = adapter_findings(build_repo(shop_plus(PRICING)))
    assert (finding.event, finding.path, finding.line, finding.fact) == (
        FindingEvent.UNLISTED, "src/shop/pricing.py", None, "shop.pricing reaches no adapter and is neither core nor an adapter",
    )
    assert finding.fix == (
        'list shop.pricing in source_modules of "guard" in pyproject.toml, or in forbidden_modules where the core must not import it'
    )


@pytest.mark.parametrize(
    ("pricing", "session"),
    [
        pytest.param("import shop.main\n", {}, id="two hops to an adapter"),
        pytest.param("import uvicorn.config\n", {"include_external_packages": True}, id="a forbidden external package"),
    ],
)
def test_a_module_that_reaches_an_adapter_by_any_hop_is_not_unlisted(build_repo, pricing, session):
    """ADAPTERIMPORT-32: the one reach of ADAPTERIMPORT-14 decides, not the module's own imports or an adapter's name."""
    contract = adapter_contract(forbidden=("shop.adapters", "uvicorn"))
    repo = build_repo(shop_plus({"src/shop/pricing.py": pricing}, contract=contract, **session))
    assert unlisted_files(repo) == []


@pytest.mark.parametrize(
    ("path", "as_packages", "expected"),
    [
        pytest.param("src/shop/adapters/cache.py", True, [], id="inside an adapter"),
        pytest.param("src/shop/core/rates.py", True, [], id="inside the core as packages"),
        pytest.param("src/shop/core/rates.py", False, [*CORE_MODULES, "src/shop/core/rates.py"],
                     id="inside the core, not as packages"),
    ],
)
def test_a_module_is_listed_when_it_is_core_or_inside_an_adapter(build_repo, path, as_packages, expected):
    """ADAPTERIMPORT-31: core by ADAPTERIMPORT-5's match, an adapter with everything inside it."""
    repo = build_repo(shop_plus({path: ""}, contract=adapter_contract(as_packages=as_packages)))
    assert unlisted_files(repo) == expected


def test_an_untracked_module_is_no_module_of_the_repository(build_repo):
    """ADAPTERIMPORT-31: only a `.py` that git tracks is a module."""
    repo = build_repo(shop_with_adapters({}))
    (repo / "src/shop/scratch.py").write_text("", encoding="utf-8")
    assert unlisted_files(repo) == []


@pytest.mark.parametrize(
    ("files", "as_packages", "expected"),
    [
        pytest.param(WEB, True, ["src/shop/web/forms.py"], id="a mixed package is not named as packages"),
        pytest.param(WEB, False, [*CORE_MODULES, "src/shop/web/__init__.py", "src/shop/web/forms.py"], id="a mixed package is named, not as packages"),
        pytest.param(PRICING_PACKAGE, True, FOLDED[True], id="a pure package is one row as packages"),
        pytest.param(PRICING_PACKAGE, False, FOLDED[False], id="each module of a pure package is named, not as packages"),
    ],
)
def test_a_package_is_named_when_listing_it_takes_in_no_adapter_and_its_modules_fold_into_it(build_repo, files, as_packages, expected):
    """ADAPTERIMPORT-34, ADAPTERIMPORT-35: with `as_packages` listing a package lists what lies inside it."""
    repo = build_repo(shop_plus(files, contract=adapter_contract(as_packages=as_packages)))
    assert unlisted_files(repo) == expected


def test_the_namespace_above_the_core_and_the_adapters_is_not_named(build_repo):
    """ADAPTERIMPORT-34: an ancestor of a listed module is a namespace."""
    assert unlisted_files(build_repo(shop_with_adapters({}))) == []


def test_an_unlisted_module_is_sorted_with_the_other_findings(build_repo):
    """ADAPTERIMPORT-17: the findings print sorted by path and line, the unlisted row among them."""
    repo = build_repo(shop_plus(PRICING, {CORE_TEST: ADAPTER_IMPORT}))
    assert [finding.location for finding in adapter_findings(repo)] == ["src/shop/pricing.py", f"{CORE_TEST}:1"]


@pytest.mark.parametrize(
    ("files", "contract", "event", "module"),
    [
        pytest.param(PRICING, None, FindingEvent.UNLISTED, "shop.pricing", id="an unlisted module"),
        pytest.param(
            {"src/shop/core/foo.py": ""},
            adapter_contract(forbidden=("shop.adapters", "shop.core.foo")),
            FindingEvent.CONFLICT,
            "shop.core.foo",
            id="a forbidden module overlapping the core",
        ),
    ],
)
def test_a_listing_finding_fails_the_check_and_prints_as_its_kind(build_repo, capsys, files, contract, event, module):
    """ADAPTERIMPORT-32, ADAPTERIMPORT-36, ROW-14: the finding is a row of the run under `imports`, whose exit is 1."""
    repo = build_repo(shop_plus(files, contract=contract))
    assert_prints_as_kind(capsys, repo, Rule.ADAPTER_IMPORT, event, module)
    assert check_output(capsys, repo)[0] == 1


@pytest.mark.parametrize(
    ("forbidden", "as_packages", "overlapping"),
    [
        pytest.param(("shop.adapters", "shop.core.foo"), True, "shop.core.foo", id="a module inside the core"),
        pytest.param(("shop.adapters", "shop.core"), True, "shop.core", id="the core module itself"),
        pytest.param(("shop.adapters", "shop"), True, "shop", id="a package holding the core"),
        pytest.param(("shop.adapters", "shop.core.foo"), False, None, id="inside the core, not as packages"),
        pytest.param(("shop.adapters", "shop.core"), False, "shop.core", id="the core module itself, not as packages"),
    ],
)
def test_a_forbidden_module_that_overlaps_the_core_is_refused_at_the_config(build_repo, forbidden, as_packages, overlapping):
    """ADAPTERIMPORT-36: import-linter skips an overlapping pair, so the module would leave the core unseen."""
    contract = adapter_contract(forbidden=forbidden, as_packages=as_packages)
    repo = build_repo(shop_plus({"src/shop/core/foo.py": ""}, contract=contract))
    refused = [finding for finding in adapter_findings(repo) if finding.event is FindingEvent.CONFLICT]
    assert [(finding.path, finding.fact) for finding in refused] == (
        [] if overlapping is None else [("pyproject.toml", f"{overlapping} overlaps the core module shop.core")]
    )
    assert all("source_modules" in finding.fix for finding in refused)


@pytest.mark.parametrize(
    "contract",
    [
        pytest.param(adapter_contract(source=("shop.*",)), id="a wildcard in the source modules"),
        pytest.param(adapter_contract(forbidden=("shop.adapters.*",)), id="a wildcard in the forbidden modules"),
    ],
)
def test_a_wildcard_in_either_list_cannot_be_judged_and_refuses_only_this_rule(build_repo, contract):
    """ADAPTERIMPORT-3, ADAPTERIMPORT-20: a refusal of the rule's own leaves the import contracts judged."""
    result = check_result(build_repo(shop_with_adapters({CORE_TEST: ADAPTER_IMPORT}, contract)), named=[Area.IMPORTS])
    refusals = {verdict.rule: verdict.refusal for verdict in result.verdicts}
    assert (type(refusals[Rule.ADAPTER_IMPORT]), refusals[Rule.IMPORT_CONTRACT]) == (CannotJudge, None)
    assert "wildcard" in str(refusals[Rule.ADAPTER_IMPORT])


def test_a_forbidden_external_submodule_with_modules_not_as_packages_refuses_only_this_rule(build_repo):
    """ADAPTERIMPORT-20, IMPORT-32: a contract that cannot be judged is a refusal of the rule, never a crash."""
    contract = adapter_contract(forbidden=("shop.adapters", "agents.mcp_server"), as_packages=False)
    repo = build_repo(shop_plus({"src/shop/pricing.py": "import agents.mcp_server\n"}, contract=contract, include_external_packages=True))
    result = check_result(repo, named=[Area.IMPORTS])
    refusals = {verdict.rule: verdict.refusal for verdict in result.verdicts}
    assert (type(refusals[Rule.ADAPTER_IMPORT]), type(refusals[Rule.IMPORT_CONTRACT])) == (CannotJudge, CannotJudge)
    assert "as_packages" in str(refusals[Rule.ADAPTER_IMPORT])


def test_two_contracts_carrying_the_id_cannot_be_judged(build_repo):
    """ADAPTERIMPORT-3: two contracts with the id leave it open which one is the split."""
    repo = build_repo(shop_with_adapters({CORE_TEST: ADAPTER_IMPORT}))
    (repo / "pyproject.toml").write_text(
        (repo / "pyproject.toml").read_text(encoding="utf-8") + "\n[[tool.importlinter.contracts]]\n"
        'name = "again"\nid = "core-imports-no-adapter"\ntype = "forbidden"\nsource_modules = ["shop.core"]\nforbidden_modules = ["shop.adapters"]\n',
        encoding="utf-8",
    )
    assert "carry" in str(adapter_refusal(repo))


@pytest.mark.parametrize(
    ("path", "content"),
    [
        pytest.param(CORE_TEST, "def broken(:\n", id="a core test"),
        pytest.param("tests/support/stores.py", "def broken(:\n", id="a support module a core test imports"),
        pytest.param("tests/support/__init__.py", "def broken(:\n", id="a support package initializer"),
        pytest.param(
            CORE_TEST,
            "import pytest\n\npytestmark = pytest.mark.imports_adapter\nx = " + " + ".join(["1"] * 200_000) + "\n",
            id="a marked core test nested too deeply to parse",
        ),
    ],
)
def test_a_module_that_does_not_parse_makes_the_imports_row_not_checked(build_repo, capsys, path, content):
    """ADAPTERIMPORT-18: a test or support module Python cannot parse is exit 2, named."""
    tests = {CORE_TEST: "from tests.support import stores\n", "tests/support/stores.py": "", path: content}
    repo = build_repo(shop_with_adapters(tests))
    assert isinstance(adapter_refusal(repo), Unparsable)
    code, output = check_output(capsys, repo)
    assert (code, f"{refusal_row('imports')}{path} is not valid Python (" in output) == (2, True)


def test_a_config_that_cannot_be_read_refuses_every_rule_of_the_area_with_one_row(build_repo, capsys):
    """ADAPTERIMPORT-20: a read that cannot judge refuses every rule of the area, and the area says it once."""
    contract = adapter_contract(type="custom")
    repo = build_repo(shop_with_adapters({CORE_TEST: ADAPTER_IMPORT}, contract))
    result = check_result(repo, named=[Area.IMPORTS])
    refusals = {verdict.rule: str(verdict.refusal) for verdict in result.verdicts if verdict.refusal is not None}
    assert set(refusals) == {Rule.IMPORT_CONTRACT, Rule.ADAPTER_IMPORT, Rule.INTEGRATION_MARKER}
    assert len(set(refusals.values())) == 1
    code, output = check_output(capsys, repo)
    assert (code, output.count(refusal_row("imports"))) == (2, 1)


def test_the_warnings_grimp_gives_while_reading_are_printed_once_as_the_import_contracts_notes(build_repo):
    """ADAPTERIMPORT-20: the graph is built once, so a grimp warning is one note and none is the adapter rule's."""
    repo = build_repo(shop_with_adapters({CORE_TEST: ADAPTER_IMPORT}, adapter_contract(), ) | {"src/shop/some.module.py": ""})
    assert ([note.event for note in rule_notes(repo, Rule.IMPORT_CONTRACT)], rule_notes(repo, Rule.ADAPTER_IMPORT)) == ([NoteEvent.WARNING], [])


def test_a_layout_declaration_for_the_rule_is_refused_like_any_rule_outside_the_layout_rules(build_repo, capsys):
    """ADAPTERIMPORT-19: `[[layout.allow]]` names no path an adapter import is excused for."""
    config = ONE_JOB + declaring(CORE_TEST, rule="adapter-import")
    code, output = check_output(capsys, build_repo(shop_with_adapters({CORE_TEST: ADAPTER_IMPORT, CONFIG: config})))
    assert (code, "[[layout.allow]] entry 1 needs rule as one of" in output, "adapter-import," in output) == (2, True, False)


REGISTERED = ("imports_adapter: reads a real service",)
MARK = "pytestmark = pytest.mark.imports_adapter\n"
MARKED = "import pytest\n\n" + MARK + ADAPTER_IMPORT
FEW_HELD = {BASELINE_PATH: adapter_table({"tests/core": 1})}


def test_a_registered_module_mark_exempts_a_core_test(red):
    """ADAPTERIMPORT-22: the module's `pytestmark` exempts; the forms it can take are `pytest_marks`' to judge."""
    assert red({CORE_TEST: MARKED}, extra=FEW_HELD, markers=REGISTERED) == []


def test_a_module_that_binds_pytestmark_twice_exempts_nothing(red):
    """ADAPTERIMPORT-22: a module's `pytestmark` is read only where one binding holds it."""
    module = "import pytest\n\n" + MARK + MARK + ADAPTER_IMPORT
    assert red({CORE_TEST: module}, markers=REGISTERED) == [f"{CORE_TEST}:5"]


def test_a_test_mark_exempts_nothing(red):
    """ADAPTERIMPORT-22: only the module's own `pytestmark` is the module marker; which other marks are not is
    `pytest_marks`' to judge."""
    assert red({CORE_TEST: ADAPTER_IMPORT + "\n\n@pytest.mark.imports_adapter\ndef test_a(): ...\n"}, markers=REGISTERED) == [f"{CORE_TEST}:1"]


def test_an_unregistered_mark_exempts_nothing_and_the_fix_names_the_registration(build_repo):
    """ADAPTERIMPORT-23: the finding stands, its fix registers the mark in the project's pytest markers."""
    (finding,) = adapter_findings(build_repo(shop_with_adapters({CORE_TEST: MARKED}, markers=("unit: fast",))))
    assert (finding.location, finding.event, finding.fix) == (
        f"{CORE_TEST}:4", FindingEvent.ADAPTER_IMPORT, "register imports_adapter in [tool.pytest.ini_options] markers",
    )


MEMBER_TEST = "tool/tests/test_db.py"


@pytest.mark.parametrize(
    ("member_config", "held", "expected"),
    [
        pytest.param({}, {BASELINE_PATH: adapter_table({"tool/tests": 1})}, [], id="a member without a table uses the root's registration"),
        pytest.param({"tool/pyproject.toml": pytest_markers("unit")}, {}, [f"{MEMBER_TEST}:4"], id="the nearest table decides, not the root's"),
        pytest.param({"tool/pytest.ini": "[pytest]\nmarkers = unit\n"}, {}, [f"{MEMBER_TEST}:4"], id="a pytest.ini beside the member decides"),
    ],
)
def test_a_mark_is_registered_by_the_pytest_config_pytest_uses_for_the_module(red, member_config, held, expected):
    """ADAPTERIMPORT-38: the registration is the nearest pytest config above the test module."""
    member = {MEMBER_TEST: MARKED, "tool/pyproject.toml": "", **held, **member_config}
    assert red({}, adapter_contract(source=("shop",)), extra=member, markers=REGISTERED) == expected


def test_a_project_inside_a_tests_folder_is_registered_by_its_own_pyproject(red):
    """ADAPTERIMPORT-38, LAYOUT-1: the project of a test module is the one layout judges it under, also where its
    directory has a `tests` part of its own."""
    harness = "qa/tests/harness"
    member = {
        f"{harness}/pyproject.toml": pytest_markers(*REGISTERED), f"{harness}/tests/test_db.py": MARKED,
        BASELINE_PATH: adapter_table({f"{harness}/tests": 1}),
    }
    assert red({}, adapter_contract(source=("shop",)), extra=member) == []


def test_the_marked_modules_count_toward_their_direct_parent_directory_and_parents_are_never_summed(red):
    """ADAPTERIMPORT-24: two marked modules in `tests/core` and one in `tests/core/deep` are held apart."""
    tests = {CORE_TEST: MARKED, "tests/core/test_config_stores.py": MARKED, "tests/core/deep/test_nothing_known.py": MARKED}
    held = {BASELINE_PATH: adapter_table({"tests/core": 2})}
    assert red(tests, extra=held, markers=REGISTERED) == ["tests/core/deep"]


UNUSED = [
    pytest.param(CORE_TEST, "import pytest\n\n" + MARK + "import shop.core.config\n", REGISTERED, 3, id="a core test that imports no adapter"),
    pytest.param("tests/test_main.py", MARKED, REGISTERED, 3, id="a test that is no core test"),
    pytest.param(CORE_TEST, "import pytest\n\n" + MARK, (), 3, id="an unregistered mark on a clean test"),
    pytest.param("tests/test_main.py", MARKED, (), 3, id="an unregistered mark on a test that is no core test"),
]


@pytest.mark.parametrize(("path", "content", "markers", "line"), UNUSED)
def test_a_marked_module_the_rule_would_not_report_is_unused_at_its_pytestmark_line_only(build_repo, path, content, markers, line):
    """ADAPTERIMPORT-25: a stale mark cannot let a later adapter import in silently, registered or not."""
    (finding,) = adapter_findings(build_repo(shop_with_adapters({path: content}, markers=markers)))
    assert (finding.location, finding.event, finding.fix) == (f"{path}:{line}", FindingEvent.UNUSED, "remove the imports_adapter mark")


@pytest.mark.parametrize("path", [pytest.param("tests/scripts/test_tool.py", id="a script test"), pytest.param("tests/workflows/test_gate.py", id="a workflow test")])
def test_a_script_or_workflow_test_with_the_adapter_mark_is_neither_unused_nor_reported(build_repo, path):
    """ADAPTERIMPORT-8, ADAPTERIMPORT-25: `adapter-import` judges no module of these folders, an `imports_adapter` mark included."""
    markers = (*REGISTERED, "integration: reaches a real adapter")
    module = "import pytest\n\npytestmark = [pytest.mark.imports_adapter, pytest.mark.integration]\n" + ADAPTER_IMPORT
    assert adapter_findings(build_repo(shop_with_adapters({path: module}, markers=markers))) == []


COUNTS = [
    pytest.param({CORE_TEST: MARKED, "tests/core/test_config_stores.py": MARKED}, FEW_HELD,
                 [("tests/core", FindingEvent.GREW, "2 marked modules import an adapter · ceiling 1")], id="above the held count"),
    pytest.param({CORE_TEST: MARKED}, {BASELINE_PATH: "[adapter_imports]\n"},
                 [("tests/core", FindingEvent.NEW_DEBT, "1 marked module imports an adapter · ceiling 0")], id="a directory with no entry"),
    pytest.param({CORE_TEST: MARKED}, {},
                 [("tests/core", FindingEvent.NEW_DEBT, "1 marked module imports an adapter · ceiling 0")], id="no baseline file holds 0"),
    pytest.param({CORE_TEST: MARKED}, {BASELINE_PATH: "[clones]\n"},
                 [("tests/core", FindingEvent.NEW_DEBT, "1 marked module imports an adapter · ceiling 0")], id="a baseline without the table holds 0"),
    pytest.param({CORE_TEST: MARKED}, {BASELINE_PATH: adapter_table({"tests/core": 3})},
                 [(BASELINE_PATH, FindingEvent.CAN_FALL, "tests/core · 1 marked module imports an adapter · ceiling 3")], id="below the held count"),
    pytest.param({CORE_TEST: "import shop.core.config\n"}, FEW_HELD,
                 [(BASELINE_PATH, FindingEvent.CAN_FALL, "tests/core · 0 marked modules import an adapter · ceiling 1")], id="a mark gone"),
    pytest.param({CORE_TEST: MARKED}, FEW_HELD, [], id="equal"),
]


@pytest.mark.parametrize(("tests", "held", "expected"), COUNTS)
def test_the_marked_count_of_a_directory_is_held_by_the_baseline(build_repo, tests, held, expected):
    """ADAPTERIMPORT-26, ADAPTERIMPORT-64, ADAPTERIMPORT-67: above the held count `grew`, with no entry `new debt`, below it `can fall`; a missing table or entry holds 0."""
    findings = adapter_findings(build_repo({**shop_with_adapters(tests, markers=REGISTERED), **held}))
    assert [(finding.location, finding.event, finding.fact) for finding in findings] == expected
    assert all(finding.fix == "quality check --fix" for finding in findings if finding.event is FindingEvent.CAN_FALL)


NO_TABLE_FIX = "quality check --fix, or restore quality/baseline.toml from git where git holds the table"
HELD_TABLE_FIX = ("import no adapter in one of them, or move it into the integration suite, "
                  "or run quality check --fix where a staged move carried the count")


@pytest.mark.parametrize(
    ("tests", "held", "fix"),
    [
        pytest.param({CORE_TEST: MARKED}, {}, NO_TABLE_FIX, id="new debt without a baseline file"),
        pytest.param({CORE_TEST: MARKED}, {BASELINE_PATH: "[clones]\n"}, NO_TABLE_FIX, id="new debt while the baseline file has no table"),
        pytest.param({CORE_TEST: MARKED}, {BASELINE_PATH: "[adapter_imports]\n"}, HELD_TABLE_FIX, id="new debt with an empty table"),
        pytest.param({CORE_TEST: MARKED}, {BASELINE_PATH: adapter_table({"tests/other": 1})}, HELD_TABLE_FIX, id="new debt with a table"),
        pytest.param({CORE_TEST: MARKED, "tests/core/test_config_stores.py": MARKED}, FEW_HELD, HELD_TABLE_FIX, id="grew"),
    ],
)
def test_new_debt_and_grew_name_the_fix_that_fits_whether_the_file_holds_a_table(build_repo, tests, held, fix):
    """ADAPTERIMPORT-65, ADAPTERIMPORT-66."""
    findings = adapter_findings(build_repo({**shop_with_adapters(tests, markers=REGISTERED), **held}))
    assert [finding.fix for finding in findings if finding.event in (FindingEvent.NEW_DEBT, FindingEvent.GREW)] == [fix]


def test_without_the_contract_the_table_is_neither_judged_nor_changed(red):
    """ADAPTERIMPORT-27: marked modules and a held table are ignored where no contract carries the id."""
    held = {BASELINE_PATH: adapter_table({"tests/core": 5})}
    assert red({CORE_TEST: MARKED}, adapter_split(), extra=held, markers=REGISTERED) == ["pyproject.toml"]


def test_a_baseline_that_cannot_be_read_refuses_the_rule_while_the_contract_carries_the_id(build_repo):
    """ADAPTERIMPORT-68: the rule judges the held count, so it cannot judge without it."""
    repo = build_repo({**shop_with_adapters({CORE_TEST: MARKED}, markers=REGISTERED), BASELINE_PATH: "[adapter_imports\n"})
    assert BASELINE_PATH in str(adapter_refusal(repo))


CONFTEST = "tests/conftest.py"
PLUGIN = "tests/support/plugin.py"
OTHER_TEST = "tests/test_main.py"
FIXTURE_MARKERS = ("imports_adapter: reads a real service", "integration: reaches a real adapter")
FIXTURE_IMPORT = "import pytest\n\n\n"
CLEAN_TEST = "def test_a(): ...\n"
STORE_TEST = "def test_a(store): ...\n"
ADAPTER_STORE = FIXTURE_IMPORT + "@pytest.fixture\ndef store():\n    import shop.adapters.db\n    return shop.adapters.db\n"
APP = "\n\n@pytest.fixture\ndef app(store):\n    return store\n"
PLAIN = "\n\n@pytest.fixture\ndef plain():\n    return None\n"
OWN_STORE = FIXTURE_IMPORT + "@pytest.fixture\ndef store():\n    return None\n\n\n"
CLASS_STORE = FIXTURE_IMPORT + "class TestA:\n    @pytest.fixture\n    def store(self):\n        return None\n\n    def test_a(self, store): ...\n"
CLASS_TEST = CLASS_STORE.replace("def test_a(self, store)", "def test_a(self)")
BASE_STORE = FIXTURE_IMPORT + "class Base:\n    @pytest.fixture\n    def store(self):\n        return None\n\n\nclass TestA(Base):\n    def test_a(self, store): ...\n"
SCENE = "tests/support/scene.py"
SUPPORTED_STORE = FIXTURE_IMPORT.replace("import pytest", "import pytest\nfrom tests.support import scene") + "@pytest.fixture\ndef store():\n    return scene\n"
CLEAN_SUPPORT = "tests/support/clean.py"
RELATIVE_SUPPORT = FIXTURE_IMPORT + "from .support import scene, clean\n\n\n@pytest.fixture\ndef store():\n    return {used}\n"
THROUGH_STORE = "imports shop.adapters (through fixture store in tests/conftest.py)"
UNMARKED_FACT = f"{THROUGH_STORE} \u00b7 module not marked integration"
MARKED_CORE = FIXTURE_IMPORT + "pytestmark = pytest.mark.imports_adapter\n\n\n" + STORE_TEST
MARKED_OTHER = FIXTURE_IMPORT + "pytestmark = pytest.mark.integration\n\n\n" + STORE_TEST
HELPER_STORE = "def describe(store: str) -> str:\n    return store\n\n\ndef test_a():\n    assert describe('x')\n"
DYNAMIC_TEST = 'def test_a(request, flag):\n    name = "store" if flag else "plain"\n    request.getfixturevalue(name)\n'
ADAPTER_ROW = FindingEvent.ADAPTER_IMPORT
TYPED = (
    "from __future__ import annotations\nfrom typing import TYPE_CHECKING\n\nimport pytest\n\n"
    "if TYPE_CHECKING:\n    from shop.core import config\n    import shop.adapters.db as db\n\n\n"
)

FIXTURE_ROWS = [
    pytest.param(
        {CONFTEST: ADAPTER_STORE}, STORE_TEST, CLEAN_TEST, [(f"{CORE_TEST}:1", ADAPTER_ROW, THROUGH_STORE)], [],
        id="a core module naming a fixture whose reach is red is a finding at the naming line",
    ),
    pytest.param(
        {CONFTEST: ADAPTER_STORE + APP}, "def test_a(app): ...\n", CLEAN_TEST, [(f"{CORE_TEST}:1", ADAPTER_ROW, THROUGH_STORE)], [],
        id="a core module reaching through a fixture chain is a finding",
    ),
    pytest.param(
        {CONFTEST: ADAPTER_STORE + APP}, "def test_a(app, store): ...\n", CLEAN_TEST, [(f"{CORE_TEST}:1", ADAPTER_ROW, THROUGH_STORE)], [],
        id="a core module naming a fixture and one that asks for it is one finding at the naming line",
    ),
    pytest.param(
        {CONFTEST: ADAPTER_STORE + PLAIN}, "def test_a(plain): ...\n", "def test_a(plain): ...\n", [], [],
        id="a module beneath an adapter conftest that uses another fixture is clean",
    ),
    pytest.param(
        {CONFTEST: ADAPTER_STORE + APP}, OWN_STORE + "def test_a(app): ...\n", OWN_STORE + "def test_a(app): ...\n", [], [],
        id="a module overriding the adapter fixture by name with a pure one is clean",
    ),
    pytest.param(
        {CONFTEST: ADAPTER_STORE.replace("@pytest.fixture", "@pytest.fixture(autouse=True)")}, CLEAN_TEST, CLEAN_TEST,
        [(CORE_TEST, ADAPTER_ROW, THROUGH_STORE)], [(OTHER_TEST, UNMARKED_FACT)],
        id="an autouse fixture whose reach is red is a finding without a line for every module beneath",
    ),
    pytest.param(
        {CONFTEST: 'pytest_plugins = ["tests.support.plugin"]\n', PLUGIN: ADAPTER_STORE}, STORE_TEST, CLEAN_TEST,
        [(f"{CORE_TEST}:1", ADAPTER_ROW, "imports shop.adapters (through fixture store in tests/support/plugin.py)")], [],
        id="a fixture from a pytest_plugins module counts as a conftest fixture",
    ),
    pytest.param(
        {CONFTEST: ADAPTER_STORE}, CLASS_STORE, CLASS_STORE, [], [],
        id="a class overriding the adapter fixture with a pure one is clean",
    ),
    pytest.param(
        {CONFTEST: ADAPTER_STORE}, BASE_STORE, BASE_STORE, [], [],
        id="a class inheriting a pure fixture of a base class the module defines is clean",
    ),
    pytest.param(
        {CONFTEST: ADAPTER_STORE.replace("@pytest.fixture", "@pytest.fixture(autouse=True)")}, CLASS_TEST, CLASS_TEST, [], [],
        id="an autouse adapter fixture overridden by a pure class fixture for every test is clean",
    ),
    pytest.param(
        {CONFTEST: ADAPTER_STORE, "tests/core/conftest.py": OWN_STORE}, STORE_TEST, STORE_TEST, [], [(f"{OTHER_TEST}:1", UNMARKED_FACT)],
        id="the nearest conftest overrides an outer one for the modules beneath it only",
    ),
    pytest.param(
        {PLUGIN: ADAPTER_STORE}, 'pytest_plugins = ["tests.support.plugin"]\n\n\ndef test_a(store): ...\n', CLEAN_TEST,
        [(f"{CORE_TEST}:4", ADAPTER_ROW, "imports shop.adapters (through fixture store in tests/support/plugin.py)")], [],
        id="a pytest_plugins module the test module names itself counts as a conftest fixture",
    ),
    pytest.param(
        {CONFTEST: SUPPORTED_STORE, SCENE: "import shop.adapters.db\n"}, STORE_TEST, CLEAN_TEST,
        [(f"{CORE_TEST}:1", ADAPTER_ROW, f"imports shop.adapters (through fixture store in tests/conftest.py, {SCENE})")], [],
        id="a fixture's import of a support module that reaches the adapter is followed through the support module",
    ),
    pytest.param(
        {CONFTEST: ADAPTER_STORE + PLAIN}, DYNAMIC_TEST, CLEAN_TEST, [(f"{CORE_TEST}:2", ADAPTER_ROW, THROUGH_STORE)], [],
        id="a non-literal getfixturevalue counts the string literals that name a fixture",
    ),
    pytest.param(
        {CONFTEST: ADAPTER_STORE}, CLEAN_TEST, STORE_TEST, [], [(f"{OTHER_TEST}:1", UNMARKED_FACT)],
        id="a non-core module using an adapter fixture without the integration mark is unmarked at its naming line",
    ),
    pytest.param(
        {CONFTEST: ADAPTER_STORE}, HELPER_STORE, HELPER_STORE, [], [],
        id="a helper function parameter named like an adapter fixture is no use of it in either kind of module",
    ),
    pytest.param(
        {CONFTEST: TYPED + "@pytest.fixture\ndef store() -> config:\n    return 1\n"}, STORE_TEST, CLEAN_TEST, [], [],
        id="a fixture annotated with one import of a TYPE_CHECKING block is no use of a sibling import of that block",
    ),
    pytest.param(
        {CONFTEST: TYPED + "@pytest.fixture\ndef store() -> db.Connection:\n    return 1\n"}, STORE_TEST, CLEAN_TEST,
        [(f"{CORE_TEST}:1", ADAPTER_ROW, THROUGH_STORE)], [],
        id="a fixture annotated with the adapter import of a TYPE_CHECKING block reaches it",
    ),
    pytest.param(
        {CONFTEST: FIXTURE_IMPORT + "from shop import adapters, core\n\n\n@pytest.fixture\ndef store():\n    return core\n"}, STORE_TEST, CLEAN_TEST, [], [],
        id="a fixture naming one clean name of a from-import whose other name is an adapter is clean",
    ),
    pytest.param(
        {CONFTEST: FIXTURE_IMPORT + "from shop import adapters, core\n\n\n@pytest.fixture\ndef store():\n    return adapters\n"},
        STORE_TEST, CLEAN_TEST, [(f"{CORE_TEST}:1", ADAPTER_ROW, THROUGH_STORE)], [],
        id="a fixture naming the adapter name of a from-import reaches it",
    ),
    pytest.param(
        {CONFTEST: FIXTURE_IMPORT + "from shop import adapters as db, core\n\n\n@pytest.fixture\ndef store():\n    return db\n"},
        STORE_TEST, CLEAN_TEST, [(f"{CORE_TEST}:1", ADAPTER_ROW, THROUGH_STORE)], [],
        id="a fixture naming the alias of an adapter name of a from-import reaches it",
    ),
    pytest.param(
        {CONFTEST: RELATIVE_SUPPORT.format(used="scene"), SCENE: "import shop.adapters.db\n", CLEAN_SUPPORT: "import shop.core\n"}, STORE_TEST, CLEAN_TEST,
        [(f"{CORE_TEST}:1", ADAPTER_ROW, f"imports shop.adapters (through fixture store in tests/conftest.py, {SCENE})")], [],
        id="a fixture naming a support module of a relative from-import that reaches the adapter is followed through it",
    ),
    pytest.param(
        {CONFTEST: RELATIVE_SUPPORT.format(used="clean"), SCENE: "import shop.adapters.db\n", CLEAN_SUPPORT: "import shop.core\n"}, STORE_TEST, CLEAN_TEST, [], [],
        id="a fixture naming the clean support module of a relative from-import whose other module reaches the adapter is clean",
    ),
    pytest.param(
        {CONFTEST: FIXTURE_IMPORT + "import shop.adapters.db as db, shop.core as core\n\n\n@pytest.fixture\ndef store():\n    return core\n"},
        STORE_TEST, CLEAN_TEST, [], [],
        id="a fixture naming one clean alias of an import whose other alias is an adapter is clean",
    ),
    pytest.param(
        {CONFTEST: FIXTURE_IMPORT + "import shop.core; import shop.adapters.db\n\n\n@pytest.fixture\ndef store():\n    return shop\n"},
        STORE_TEST, CLEAN_TEST, [(f"{CORE_TEST}:1", ADAPTER_ROW, THROUGH_STORE)], [],
        id="a clean import and an adapter import on one line of a fixture file are both judged",
    ),
    pytest.param(
        {CONFTEST: FIXTURE_IMPORT + "@pytest.fixture\ndef store():\n    import shop.core; import shop.adapters.db\n    return shop.adapters.db\n"},
        STORE_TEST, CLEAN_TEST, [(f"{CORE_TEST}:1", ADAPTER_ROW, THROUGH_STORE)], [],
        id="a clean import before an adapter import on one line of a fixture body reaches the adapter",
    ),
    pytest.param(
        {CONFTEST: "import contextlib\n" + FIXTURE_IMPORT + "with contextlib.suppress(ImportError):\n    from shop.core import config\n    import shop.adapters.db as db\n\n\n"
         "@pytest.fixture\ndef store() -> config:\n    return 1\n"},
        STORE_TEST, CLEAN_TEST, [], [],
        id="a fixture annotated with one import of a with block is no use of a sibling import of that block",
    ),
]


def both_rules(build_repo, conftests, core, other, held=None):
    """The `adapter-import` findings and the `integration-marker` findings of a core and a non-core test module beside `conftests`."""
    files = shop_with_adapters({CORE_TEST: core, OTHER_TEST: other, **conftests}, markers=FIXTURE_MARKERS)
    repo = build_repo({**files, **(held or {})})
    adapter = [finding for finding in adapter_findings(repo) if finding.event not in REPOSITORY_EVENTS]
    return (
        [(finding.location, finding.event, finding.fact) for finding in adapter],
        [(finding.location, finding.fact) for finding in imports_findings(repo, Rule.INTEGRATION_MARKER)],
    )


@pytest.mark.parametrize(("conftests", "core", "other", "adapter", "unmarked"), FIXTURE_ROWS)
def test_a_used_fixture_carries_its_reach_into_both_rules(build_repo, conftests, core, other, adapter, unmarked):
    """ADAPTERIMPORT-41, ADAPTERIMPORT-42, ADAPTERIMPORT-45, ADAPTERIMPORT-46, ADAPTERIMPORT-48, ADAPTERIMPORT-49, ADAPTERIMPORT-50, ADAPTERIMPORT-51, ADAPTERIMPORT-58, ADAPTERIMPORT-59, INTEGRATION-12: a core and a non-core module are judged by the fixtures they use."""
    assert both_rules(build_repo, conftests, core, other) == (adapter, unmarked)


def test_a_marked_module_reaching_an_adapter_only_through_a_used_fixture_is_clean_and_counted_not_unused(build_repo):
    """ADAPTERIMPORT-52: the mark exempts the module and counts toward its directory, which the held count proves."""
    held = {BASELINE_PATH: adapter_table({"tests/core": 1})}
    assert both_rules(build_repo, {CONFTEST: ADAPTER_STORE}, MARKED_CORE, MARKED_OTHER, held) == ([], [])


ROOT_CONFTEST = "conftest.py"


@pytest.mark.parametrize(
    ("conftest", "expected"),
    [
        pytest.param(CONFTEST, [f"{CORE_TEST}:1"], id="a conftest in the tests folder"),
        pytest.param("tests/core/conftest.py", [f"{CORE_TEST}:1"], id="a conftest in the module's own directory"),
        pytest.param(ROOT_CONFTEST, [f"{CORE_TEST}:1"], id="a conftest at the repository root"),
        pytest.param("tests/other/conftest.py", [], id="a conftest in another directory"),
        pytest.param("tests/core/deep/conftest.py", [], id="a conftest in a directory beneath the module's"),
    ],
)
def test_a_module_is_in_the_scope_of_the_conftests_in_its_directory_and_each_ancestor_up_to_the_root(red, conftest, expected):
    """ADAPTERIMPORT-40: the conftests that apply to a test module are those above it, wherever they lie."""
    assert red({CORE_TEST: STORE_TEST, conftest: ADAPTER_STORE}) == expected


ADMITTED_EDGE = "shop.core.** -> shop.adapters.db"
ADMITTING = adapter_contract(ignore_imports=[ADMITTED_EDGE])
ADMITTED_CORE = {"src/shop/core/config.py": ADAPTER_IMPORT}
SUBJECT_IMPORT = "import shop.core.config\n"
QUERIES = {"src/shop/adapters/queries.py": ""}


@pytest.mark.parametrize(
    ("contract", "content", "expected"),
    [
        pytest.param(ADMITTING, SUBJECT_IMPORT, [], id="a subject reaching an adapter only by the ignored edge is clean"),
        pytest.param(adapter_contract(), SUBJECT_IMPORT, [f"{CORE_TEST}:1"], id="the same edge without the ignore line is red"),
        pytest.param(ADMITTING, "import shop.main\n", [f"{CORE_TEST}:1"], id="an edge to the adapter from another module stays red"),
        pytest.param(adapter_contract(ignore_imports=["shop.** -> shop.adapters.db"]), SUBJECT_IMPORT, [], id="a ** line matches any number of segments"),
        pytest.param(adapter_contract(ignore_imports=["shop.* -> shop.adapters.db"]), SUBJECT_IMPORT, [f"{CORE_TEST}:1"], id="a * line does not match two segments"),
        pytest.param(adapter_contract(ignore_imports=["shop.* -> shop.adapters.db"]), "import shop.main\n", [], id="a * line matches one segment"),
    ],
)
def test_an_ignored_edge_carries_no_reach(red, contract, content, expected):
    """ADAPTERIMPORT-60: the reach leaves out an edge a line of the contract's ignore_imports matches."""
    assert red({CORE_TEST: content}, contract, ADMITTED_CORE) == expected


def test_a_second_edge_to_an_adapter_beside_the_ignored_one_stays_red(red):
    """ADAPTERIMPORT-60: only the ignored edge is left out."""
    core = {"src/shop/core/config.py": ADAPTER_IMPORT + "import shop.adapters.queries\n"}
    assert red({CORE_TEST: SUBJECT_IMPORT}, ADMITTING, {**core, **QUERIES}) == [f"{CORE_TEST}:1"]


def test_an_ignore_line_of_another_contract_changes_nothing(build_repo):
    """ADAPTERIMPORT-60: only the lines of the contract with the id are read."""
    contracts = {"guard": adapter_contract(), "other": adapter_split(ignore_imports=[ADMITTED_EDGE])}
    files = {**shop_with_adapters({CORE_TEST: SUBJECT_IMPORT}), **ADMITTED_CORE, "pyproject.toml": contracts_toml(contracts)}
    assert [finding.location for finding in adapter_findings(build_repo(files))] == [f"{CORE_TEST}:1"]


@pytest.mark.parametrize(
    ("line", "content", "expected"),
    [
        pytest.param(ADMITTED_EDGE, ADAPTER_IMPORT, [], id="the admitted module is clean"),
        pytest.param(ADMITTED_EDGE, "from shop.adapters import db\n", [], id="a from-import of the admitted module is clean"),
        pytest.param(ADMITTED_EDGE, "from shop.adapters.db import connect\n", [], id="a name of the admitted module is clean"),
        pytest.param(ADMITTED_EDGE, "from shop.adapters import db, queries\n", [f"{CORE_TEST}:1"], id="an unadmitted module beside it stays red"),
        pytest.param(ADMITTED_EDGE, "import shop.adapters.queries\n", [f"{CORE_TEST}:1"], id="another module stays red"),
        pytest.param(ADMITTED_EDGE, "import shop.adapters\n", [f"{CORE_TEST}:1"], id="the package above the admitted module stays red"),
        pytest.param("shop.core.config -> shop.adapters.*", "from shop.adapters import db, queries\n", [], id="a * on the imported side"),
        pytest.param("shop.core.other -> shop.adapters.db", ADAPTER_IMPORT, [f"{CORE_TEST}:1"], id="an importer that does not match the subject stays red"),
    ],
)
def test_a_core_test_imports_cleanly_what_a_line_admits_to_its_subject(red, line, content, expected):
    """ADAPTERIMPORT-61, ADAPTERIMPORT-62: the line's importer matches the subject, its imported side the module, though the subject imports nothing."""
    assert red({CORE_TEST: content}, adapter_contract(ignore_imports=[line]), QUERIES) == expected


@pytest.mark.parametrize(
    ("package", "admitted", "content"),
    [
        pytest.param("src/shop/ports/__init__.py", "shop.ports.store", "from shop.ports import store\n", id="a parent of the admitted module"),
        pytest.param("src/shop/__init__.py", "shop.main", "from shop import main\n", id="a package above the adapters"),
    ],
)
def test_a_from_import_stays_red_where_its_package_reaches_an_adapter_by_its_own_edge(red, package, admitted, content):
    """ADAPTERIMPORT-12, ADAPTERIMPORT-62: a line admits the module it names, never what the package imported from imports."""
    files = {"src/shop/ports/__init__.py": "", "src/shop/ports/store.py": "", package: "import shop.adapters.db\n"}
    contract = adapter_contract(ignore_imports=[f"shop.core.config -> {admitted}"])
    assert red({CORE_TEST: content}, contract, files) == [f"{CORE_TEST}:1"]


def test_a_test_with_no_subject_is_admitted_nothing(red):
    """ADAPTERIMPORT-61: without a subject no importer pattern matches."""
    declared = {CONFIG: declaring("test-layout", "tests/core/test_other.py")}
    assert red({"tests/core/test_other.py": ADAPTER_IMPORT}, adapter_contract(ignore_imports=["shop.** -> shop.adapters.db"]), declared) == ["tests/core/test_other.py:1"]


@pytest.mark.parametrize(
    "files",
    [
        pytest.param({CORE_TEST: "import tests.support.stores\n", SUPPORT: ADAPTER_IMPORT}, id="through a support module"),
        pytest.param({CORE_TEST: STORE_TEST, CONFTEST: ADAPTER_STORE}, id="through a conftest fixture"),
    ],
)
def test_only_the_test_modules_own_import_is_admitted(red, files):
    """ADAPTERIMPORT-61: the admission covers the test module's own statements, not what carries an import to it."""
    assert red(files, ADMITTING) == [f"{CORE_TEST}:1"]


MEMBER_CONTRACT = adapter_contract(forbidden=("agents",), ignore_imports=["shop.core.** -> agents.member"])


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        pytest.param("from agents.member import Standing\n", [], id="a name of the admitted external submodule"),
        pytest.param("from agents import member\n", [], id="a from-import of it"),
        pytest.param("import shop.core.config\n", [], id="its subject, which imports it"),
        pytest.param("from agents import turn\n", [f"{CORE_TEST}:1"], id="another submodule of the package"),
        pytest.param("import agents\n", [f"{CORE_TEST}:1"], id="the package"),
    ],
)
def test_an_admitted_external_submodule_is_held_as_the_contract_holds_it(red, content, expected):
    """ADAPTERIMPORT-60, ADAPTERIMPORT-61, ADAPTERIMPORT-62: a forbidden external package keeps the submodule an ignore line names."""
    core = {"src/shop/core/config.py": "import agents.member\n"}
    assert red({CORE_TEST: content}, MEMBER_CONTRACT, core, include_external_packages=True) == expected


def test_an_ignored_edge_is_left_out_for_all_three_judgements(build_repo):
    """ADAPTERIMPORT-60, ADAPTERIMPORT-63, ADAPTERIMPORT-32, INTEGRATION-3: a module whose sole edge to an adapter is ignored reaches none,
    so it is unlisted and its non-core test is not adapter-bound."""
    contract = adapter_contract(ignore_imports=["shop.main -> shop.adapters.db"])
    repo = build_repo(shop_with_adapters({"tests/test_main.py": "import shop.main\n"}, contract))
    assert unlisted_files(repo) == ["src/shop/main.py"]
    assert imports_findings(repo, Rule.INTEGRATION_MARKER) == []


def test_a_non_core_tests_own_import_of_an_admitted_adapter_is_still_adapter_bound(build_repo):
    """ADAPTERIMPORT-61: the admission is a core test's."""
    repo = build_repo(shop_with_adapters({"tests/test_main.py": ADAPTER_IMPORT}, adapter_contract(ignore_imports=["shop.** -> shop.adapters.db"])))
    assert [finding.location for finding in imports_findings(repo, Rule.INTEGRATION_MARKER)] == ["tests/test_main.py:1"]
