from dataclasses import dataclass
from enum import Enum, StrEnum
from typing import Self


class Switch(Enum):
    """What decides whether a gate that knows a rule enforces it."""

    ALWAYS = "always"
    SIZE_BASELINE = "a size baseline"
    IMPORT_LINTER_CONFIG = "an import-linter config"
    ADAPTER_CONTRACT = "an import contract with the id core-imports-no-adapter"
    CLONE_TABLE = "a clone table"
    LITERAL_TABLE = "a literal text table"
    SPEC_TABLE = "a spec citation table"
    TWIN_TABLE = "a test twin table"
    JUDGED_PROJECT = "a judged project"
    REPORT_ONLY = "report only"
    CATALOG_DECLARATION = "a catalogs declaration"
    LOGLINE_DECLARATION = "a logline declaration"


@dataclass(frozen=True)
class SwitchChange:
    """From `release` on (None: main only) `switch` decides what the gate does with the rule."""

    release: str | None
    switch: Switch


STANDS_AS_NOTE_WITHOUT_TABLE = frozenset({Switch.TWIN_TABLE})


@dataclass(frozen=True)
class RuleRelease:
    """A rule of the door, the first gate release that judges it (None: main only), what switches it on and how that
    changes at later releases, oldest first."""

    rule: str
    first_release: str | None
    switch: Switch
    switched: tuple[SwitchChange, ...] = ()

    @property
    def switch_on_main(self) -> Switch:
        """What decides the rule on main: its last switch change, else its first switch."""
        return self.switched[-1].switch if self.switched else self.switch

    @property
    def decides_measurement(self) -> bool:
        """Whether a switch turns the rule on or off on main. One that is always on or only reports leaves the area's
        state as it is, and so does one whose table switch is in `STANDS_AS_NOTE_WITHOUT_TABLE`: its note stands without
        the table and is never measured only."""
        on_main = self.switch_on_main
        return on_main not in {Switch.ALWAYS, Switch.REPORT_ONLY} | STANDS_AS_NOTE_WITHOUT_TABLE


RELEASE_0_1 = "v0.1.0"
RELEASE_0_3 = "v0.3.0"
RELEASE_0_7 = "v0.7.0"
RELEASE_0_11 = "v0.11.0"
RELEASE_0_12 = "v0.12.0"
RELEASE_0_13 = "v0.13.0"
RELEASE_0_16 = "v0.16.0"
RELEASE_0_17 = "v0.17.0"
RELEASE_0_20 = "v0.20.0"
RELEASE_0_21 = "v0.21.0"
RELEASE_0_23 = "v0.23.0"
RELEASE_0_24 = "v0.24.0"
RELEASE_0_25 = "v0.25.0"
RELEASE_0_26 = "v0.26.0"
RELEASE_0_27 = "v0.27.0"
RELEASE_0_28 = "v0.28.0"
RELEASE_0_29 = "v0.29.0"
RELEASE_0_30 = "v0.30.0"
RELEASE_0_31 = "v0.31.0"
RELEASE_0_34 = "v0.34.0"
RELEASE_0_37 = "v0.37.0"
RELEASE_0_39 = "v0.39.0"
RELEASE_0_40 = "v0.40.0"
RELEASE_0_41 = "v0.41.0"


class Area(StrEnum):
    """What a run judges and reports on, in the order its areas run and its rows stand; every rule belongs to one, and
    each says in a sentence what `quality check --help` shows of it."""

    help_line: str

    FILES = "files", "what the repository tracks: layout, tests, env files, compose ports, the Python floor, literal page text, catalog texts in test locators, comments that silence a tool"
    DEBT = "debt", "size, near copies, test twins, copied test helpers and job time limits against the debt ceiling (quality/baseline.toml), spec IDs no test cites, and spec rules a change makes too long"
    IMPORTS = "imports", "the import contracts"
    SECRETS = "secrets", "secrets in the committed history"
    WORKFLOWS = "workflows", "GitHub workflows: lint, security, concurrency, the workflows a pull request triggers, pytest -n, pytest calls that can run the live layer, run-time installs, the lag of the gate pin behind quality's releases, the languages standard's catalog-check and render-pass, the mandatory coverage join, and the Dependabot entry that moves quality's pins"
    DEPENDENCIES = "dependencies", "known advisories, fleet package sources and their Dependabot entry, the shuffling of pytest (plugin in lockfiles, addopts, workflow calls), of vitest (config) and of node --test (workflow calls), pytest's per-test durations (addopts) and coverage floors (configurations, workflow calls)"
    CODE = "code", "Python source: security findings, print calls, logging, private names, test kits, pyright tables and dead code"

    def __new__(cls, word: str, help_line: str) -> Self:
        member = str.__new__(cls, word)
        member._value_ = word
        member.help_line = help_line
        return member


class Rule(StrEnum):
    """Every rule quality judges, with its release facts, in its area's order."""

    area: Area
    release: RuleRelease

    ENV_FILE = "env-file", Area.FILES, RELEASE_0_1, Switch.ALWAYS
    COMPOSE_PORT = "compose-port", Area.FILES, RELEASE_0_1, Switch.ALWAYS
    SIZE = "size", Area.DEBT, RELEASE_0_3, Switch.SIZE_BASELINE
    CLONE = "clone", Area.DEBT, "v0.4.0", Switch.REPORT_ONLY, SwitchChange("v0.5.0", Switch.CLONE_TABLE)
    JOB_TIMEOUT = "job-timeout", Area.DEBT, RELEASE_0_12, Switch.ALWAYS
    TEST_TWIN = "test-twin", Area.DEBT, RELEASE_0_23, Switch.REPORT_ONLY, SwitchChange(RELEASE_0_30, Switch.TWIN_TABLE)
    SPEC_CITATION = (
        "spec-citation", Area.DEBT, RELEASE_0_25, Switch.REPORT_ONLY,
        SwitchChange(RELEASE_0_26, Switch.SPEC_TABLE), SwitchChange(RELEASE_0_31, Switch.ALWAYS),
    )
    SPEC_LENGTH = "spec-length", Area.DEBT, RELEASE_0_29, Switch.ALWAYS
    IMPORT_CONTRACT = "import-contract", Area.IMPORTS, RELEASE_0_3, Switch.IMPORT_LINTER_CONFIG
    ADAPTER_IMPORT = (
        "adapter-import", Area.IMPORTS, RELEASE_0_27, Switch.ADAPTER_CONTRACT, SwitchChange(RELEASE_0_41, Switch.IMPORT_LINTER_CONFIG)
    )
    INTEGRATION_MARKER = "integration-marker", Area.IMPORTS, RELEASE_0_28, Switch.ADAPTER_CONTRACT
    CLAUDE_MD = "claude-md", Area.FILES, RELEASE_0_3, Switch.ALWAYS
    AGENTS_MD = "agents-md", Area.FILES, RELEASE_0_11, Switch.ALWAYS
    ROOT_LAYOUT = "root-layout", Area.FILES, "v0.6.0", Switch.ALWAYS
    FILE_SUFFIX = "file-suffix", Area.FILES, RELEASE_0_7, Switch.ALWAYS
    SCRIPT_NAME = "script-name", Area.FILES, RELEASE_0_7, Switch.ALWAYS
    SCRIPT_HEADER = "script-header", Area.FILES, RELEASE_0_7, Switch.ALWAYS
    TEST_LAYOUT = "test-layout", Area.FILES, RELEASE_0_7, Switch.JUDGED_PROJECT
    TEST_IMPORT = "test-import", Area.FILES, RELEASE_0_7, Switch.ALWAYS
    LITERAL_TEXT = (
        "literal-text", Area.FILES, RELEASE_0_13, Switch.REPORT_ONLY,
        SwitchChange(RELEASE_0_16, Switch.LITERAL_TABLE), SwitchChange(RELEASE_0_20, Switch.CATALOG_DECLARATION),
    )
    LOCATOR_TEXT = "locator-text", Area.FILES, RELEASE_0_21, Switch.CATALOG_DECLARATION
    PYTHON_FLOOR = "python-floor", Area.FILES, "v0.8.0", Switch.ALWAYS
    NAMING = "naming", Area.FILES, RELEASE_0_23, Switch.ALWAYS
    SUPPRESSION_COMMENT = "suppression-comment", Area.FILES, None, Switch.ALWAYS
    PYTHON_SECURITY = "python-security", Area.CODE, "v0.9.0", Switch.ALWAYS
    PYTHON_PRINT = "python-print", Area.CODE, "v0.9.0", Switch.ALWAYS
    LOGGING = "logging", Area.CODE, RELEASE_0_23, Switch.REPORT_ONLY, SwitchChange(RELEASE_0_39, Switch.LOGLINE_DECLARATION)
    PRIVATE_NAME = "private-name", Area.CODE, RELEASE_0_31, Switch.ALWAYS
    KIT_IMPORT = "kit-import", Area.CODE, RELEASE_0_40, Switch.ALWAYS
    TYPE_CHECK = "type-check", Area.CODE, None, Switch.ALWAYS
    DEAD_CODE = "dead-code", Area.CODE, RELEASE_0_37, Switch.ALWAYS
    LEAK = "secret", Area.SECRETS, RELEASE_0_1, Switch.ALWAYS
    WORKFLOW_LINT = "workflow-lint", Area.WORKFLOWS, RELEASE_0_1, Switch.ALWAYS
    WORKFLOW_SECURITY = "workflow-security", Area.WORKFLOWS, RELEASE_0_1, Switch.ALWAYS
    PR_CONCURRENCY = "pr-concurrency", Area.WORKFLOWS, RELEASE_0_11, Switch.ALWAYS
    PR_WORKFLOWS = "pr-workflows", Area.WORKFLOWS, RELEASE_0_23, Switch.ALWAYS
    PYTEST_WORKERS = "pytest-workers", Area.WORKFLOWS, RELEASE_0_11, Switch.ALWAYS
    RUNTIME_INSTALL = "runtime-install", Area.WORKFLOWS, RELEASE_0_12, Switch.ALWAYS
    LIVE_LAYER = "live-layer", Area.WORKFLOWS, RELEASE_0_25, Switch.ALWAYS
    PIN_LAG = "pin-lag", Area.WORKFLOWS, RELEASE_0_30, Switch.ALWAYS
    CATALOG_CHECK = (
        "catalog-check", Area.WORKFLOWS, RELEASE_0_12, Switch.REPORT_ONLY, SwitchChange(RELEASE_0_13, Switch.CATALOG_DECLARATION)
    )
    RENDER_PASS = "render-pass", Area.WORKFLOWS, RELEASE_0_17, Switch.CATALOG_DECLARATION
    COVERAGE_JOIN = "coverage-join", Area.WORKFLOWS, RELEASE_0_31, Switch.ALWAYS
    DEPENDABOT_UPDATES = "dependabot-updates", Area.WORKFLOWS, RELEASE_0_34, Switch.ALWAYS
    ADVISORY = "advisory", Area.DEPENDENCIES, RELEASE_0_3, Switch.ALWAYS
    FLEET_SOURCE = "fleet-source", Area.DEPENDENCIES, RELEASE_0_21, Switch.ALWAYS
    PYTEST_RANDOM = "pytest-random", Area.DEPENDENCIES, RELEASE_0_24, Switch.ALWAYS
    VITEST_RANDOM = "vitest-random", Area.DEPENDENCIES, RELEASE_0_25, Switch.ALWAYS
    NODE_TEST_RANDOM = "node-test-random", Area.DEPENDENCIES, RELEASE_0_26, Switch.ALWAYS
    PYTEST_DURATIONS = "pytest-durations", Area.DEPENDENCIES, RELEASE_0_29, Switch.ALWAYS
    COVERAGE_FLOOR = "coverage-floor", Area.DEPENDENCIES, RELEASE_0_31, Switch.ALWAYS

    def __new__(
        cls, rule_id: str, area: Area, first_release: str | None, switch: Switch, *switched: SwitchChange
    ) -> Self:
        member = str.__new__(cls, rule_id)
        member._value_ = rule_id
        member.area = area
        member.release = RuleRelease(rule_id, first_release, switch, switched)
        return member
