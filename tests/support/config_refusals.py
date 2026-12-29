import datetime
import json
import tomllib
from dataclasses import dataclass
from typing import Literal

from quality import config, config_allowances, config_entries

CONFIG = "quality/config.toml"
GATE = '[gate]\nmandatory_jobs = ["checks"]\n'
HASH = "a" * 64

type Loader = Literal["tables", "gate", "staged"]
WHOLE: tuple[Loader, ...] = ("tables", "gate")
WHOLE_AND_STAGED: tuple[Loader, ...] = ("tables", "gate", "staged")
GATE_ONLY: tuple[Loader, ...] = ("gate",)
DOCUMENT_AREAS = ("files", "debt", "secrets", "workflows", "dependencies", "code")
# The areas whose rules read each table the check reads; `[gate]` is the verdict's alone.
TABLE_AREAS = {
    "secrets": ("secrets",), "advisories": ("dependencies",), "root": ("files",), "layout": ("files",), "python": ("files",),
    "compose": ("files",), "workflow": ("workflows",), "size": ("debt",), "spec_citations": ("debt",), "marker": ("code",), "dead": ("code",),
    "program": ("code",), "coverage": ("dependencies",),
}

ITEM_NEED = "item as #<number> or <owner>/<repo>#<number>"
DATE_NEED = "date as a TOML date without a time"
ONE_LINE_NEED = "a non-empty one-line reason"
ENDS_NEED = "ends as the open item whose landing removes it: #<number> or <owner>/<repo>#<number>"
RULING_TOGETHER = "an item and a date together or not at all"
ROOT_KEYS_NEED = f"exactly an entry, a reason and an ends, and {RULING_TOGETHER}"
WORKFLOW_FILE_NEED = "file as the exact tracked path of one workflow: no folder, pattern, .. or absolute path"
FILE_PATH_NEED = "path as the exact tracked path of one file: no folder, pattern, .. or absolute path"
LAYOUT_RULE_NEED = "rule as one of agents-md, file-suffix, script-header, script-name, test-import, test-layout"
KNOWN_KEYS = config.KNOWN_KEYS
PREFIX_NEED = "prefix as capital letters and digits, joined by -, like LANG or REQ-AUTH"
OWNER_NEED = "owner as <owner>/<repo>"
MARKER_KEYS_NEED = "exactly a path, a tool, a rule, a count, an upstream, an until, an item, a date and a reason"
MARKER_TOOL_NEED = "tool as python-security or sonar"
MARKER_CODE_NEED = "rule as an S code, like S324, other than S603 and S606"
MARKER_KEY_NEED = "rule as a Sonar rule key, <repository>:S<digits>, like python:S4790"
SONAR_KEYS_NEED = "exactly a path, a rule, an until, an item, a date and a reason"
SONAR_PATH_NEED = "path as the exact tracked path of one file of the characters A-Za-z0-9._/@+- only: no folder, pattern, .. or absolute path"
DEAD_ALLOWANCE_KEYS_NEED = "exactly a path, a name, a count, a reached_by, an item and a date"
DEAD_PATH_NEED = "path as the exact tracked path of one .py file: no folder, pattern, .. or absolute path"
DEAD_NAME_NEED = "name as a top-level name of that file or Class.member"
DEAD_COUNT_NEED = "count as a whole number of at least 1"
DEAD_REACHED_BY_NEED = "reached_by as a non-empty one-line text naming what reads the names"
DEAD_LIBRARY_KEYS_NEED = "exactly a module, a reason, an item and a date"
DEAD_MODULE_NEED = "module as the dotted name of a module of the repository"
COVERAGE_KEYS_NEED = "exactly a path, a floor, an ends, an item, a date and a reason"
COVERAGE_FLOOR_NEED = "floor as a number above 0 and below 100"
PROGRAM_KEYS_NEED = "exactly a program, a reason and an output or a process, or both"
PROGRAM_NAME_NEED = "program as a command of a [project.scripts], like quality"
PROGRAM_PATH_NEED = "{key} as the exact tracked path of one file: no folder, pattern, .. or absolute path"
DOCUMENT_PATH_NEED = "path as the exact tracked path of one .md file: no folder, pattern, .. or absolute path"


@dataclass(frozen=True)
class Refusal:
    """One way the config is refused: the text, who reads it, the whole fact and the example it carries; `table` is the table
    whose reader refuses it, None where the document is."""

    id: str
    text: str | None
    fact: str
    example: config_entries.ExampleLines | None
    loaders: tuple[Loader, ...] = WHOLE
    directory: bool = False
    table: str | None = None

    @property
    def reaches_check(self) -> bool:
        return "tables" in self.loaders

    @property
    def areas(self) -> tuple[str, ...]:
        """The areas of `check` that print this refusal on their row."""
        return DOCUMENT_AREAS if self.table is None else TABLE_AREAS[self.table]


def toml_value(value: object) -> str:
    if isinstance(value, datetime.date):
        return value.isoformat()
    return json.dumps(value)


def entry_text(table: str, fields: dict[str, object]) -> str:
    """One `[[table]]` entry; a field whose value is None is left out."""
    body = "".join(f"{key} = {toml_value(value)}\n" for key, value in fields.items() if value is not None)
    return f"[[{table}]]\n{body}"


@dataclass(frozen=True)
class ArrayTable:
    """An array of tables the config holds: its valid entry, the ways an entry fails and how a duplicate reads."""

    name: str
    example: config_entries.ExampleLines
    defaults: dict[str, object]
    keys_need: str
    needs: tuple[tuple[dict[str, object], str], ...]
    duplicate: str
    duplicate_example: bool = True
    loaders: tuple[Loader, ...] = WHOLE

    @property
    def header(self) -> str:
        return f"[[{self.name}]]"

    def entry(self, **changes: object) -> str:
        return entry_text(self.name, self.defaults | changes)


DATE = datetime.date(2026, 10, 21)
ENDS_AND_RULING_NEEDS = (
    ({"ends": None}, ENDS_NEED), ({"ends": "soon"}, ENDS_NEED), ({"ends": "#0"}, ENDS_NEED),
    ({"item": "#2"}, DATE_NEED), ({"date": DATE}, ITEM_NEED), ({"item": "siehe Chat", "date": DATE}, ITEM_NEED),
)
# The scan reads the table with the whole config, `check` reads none of it, so only the gate's loader refuses it.
SONAR_ALLOW = ArrayTable(
    "sonar.allow", config_allowances.SONAR_ALLOWANCE_EXAMPLE,
    {"path": "src/a.py", "rule": "python:S4790", "until": datetime.date(2999, 12, 31), "item": "#1", "date": datetime.date(2026, 11, 11), "reason": "ruled"},
    SONAR_KEYS_NEED,
    (({"path": "dir/"}, SONAR_PATH_NEED), ({"path": "src/*.py"}, SONAR_PATH_NEED), ({"path": "../a.py"}, SONAR_PATH_NEED),
     ({"path": "/a.py"}, SONAR_PATH_NEED), ({"path": 3}, SONAR_PATH_NEED),
     ({"path": "a.py -Dsonar.host.url=https://example.invalid"}, SONAR_PATH_NEED), ({"path": "a.py\nsonar=off"}, SONAR_PATH_NEED),
     ({"path": "a=b.py"}, SONAR_PATH_NEED), ({"path": "a.py -X"}, SONAR_PATH_NEED), ({"rule": "S4790"}, MARKER_KEY_NEED), ({"rule": "python:S"}, MARKER_KEY_NEED),
     ({"rule": "python:S47a"}, MARKER_KEY_NEED), ({"rule": "python:S\u0664"}, MARKER_KEY_NEED), ({"rule": 3}, MARKER_KEY_NEED),
     ({"until": "2999-12-31"}, "until as a TOML date without a time"),
     ({"item": "siehe Chat"}, ITEM_NEED), ({"date": "x"}, DATE_NEED), ({"reason": "two\nlines"}, ONE_LINE_NEED)),
    'allows python:S4790 in path = "src/a.py" twice; one entry per file and rule',
    loaders=GATE_ONLY,
)
ARRAY_TABLES = (
    ArrayTable(
        "gate.loosened", config.LOOSENED_EXAMPLE,
        {"what": "mandatory job removed", "item": "#1", "date": DATE, "reason": "ruled"},
        "exactly a what, an item, a date and a reason",
        (({"what": "  "}, "a non-empty what"), ({"item": "siehe Chat"}, ITEM_NEED), ({"date": "x"}, DATE_NEED),
         ({"reason": ""}, ONE_LINE_NEED)),
        'declares what = "mandatory job removed" twice; one entry per loosening',
        loaders=GATE_ONLY,
    ),
    ArrayTable(
        "advisories.allow", config.ADVISORY_ALLOWANCE_EXAMPLE,
        {"id": "GHSA-aaaa-bbbb-cccc", "lock": "uv.lock", "until": DATE, "date": DATE, "item": "#1", "reason": "ruled"},
        "exactly an id, a lock, an until, a date, an item and a reason",
        (({"id": ""}, "a non-empty one-line id, lock and reason"), ({"item": "siehe Chat"}, ITEM_NEED),
         ({"until": "2027-01-31"}, "until and date as TOML dates without a time"),
         ({"reason": "two\nlines"}, "a non-empty one-line id, lock and reason")),
        'allows id = "GHSA-aaaa-bbbb-cccc" in lock = "uv.lock" twice; one entry per advisory and lock file',
        duplicate_example=False,
    ),
    ArrayTable(
        "root.allow", config_allowances.ROOT_ALLOWANCE_EXAMPLE, {"entry": "plans/", "reason": "ruled", "ends": "#1"},
        ROOT_KEYS_NEED,
        (({"entry": "a/b"}, "entry as one name directly in the root, a directory with a trailing /, not a path"),
         ({"reason": ""}, ONE_LINE_NEED), *ENDS_AND_RULING_NEEDS),
        'declares entry = "plans/" twice; one entry per root entry',
    ),
    ArrayTable(
        "layout.allow", config_allowances.LAYOUT_ALLOWANCE_EXAMPLE,
        {"path": "NOTES", "rule": "file-suffix", "reason": "ruled", "ends": "#1"},
        f"exactly a path, a rule, a reason and an ends, and {RULING_TOGETHER}",
        (({"path": "dir/"}, FILE_PATH_NEED),
         ({"rule": "size"}, LAYOUT_RULE_NEED),
         ({"rule": [1]}, LAYOUT_RULE_NEED),
         ({"reason": ""}, ONE_LINE_NEED), *ENDS_AND_RULING_NEEDS),
        'declares path = "NOTES" for rule = "file-suffix" twice; one declaration per rule and path',
    ),
    ArrayTable(
        "python.allow", config_allowances.PYTHON_ALLOWANCE_EXAMPLE, {"path": "speech/pyproject.toml", "reason": "ruled"},
        "exactly a path and a reason",
        (({"path": "speech/"}, "path as the exact tracked path of one pyproject.toml, no folder, pattern or .."),
         ({"reason": ""}, ONE_LINE_NEED)),
        'declares path = "speech/pyproject.toml" twice; one entry per path',
    ),
    ArrayTable(
        "compose.allow", config_allowances.COMPOSE_ALLOWANCE_EXAMPLE, {"file": "compose.yaml", "service": "web", "reason": "ruled"},
        "exactly a file, a service and a reason",
        (({"file": "dir/"}, "file as the exact tracked path of one compose file: no folder, pattern, .. or absolute path"),
         ({"service": ""}, "service as the one-line name of a service in that file"), ({"reason": ""}, ONE_LINE_NEED)),
        'declares service = "web" of file = "compose.yaml" twice; one declaration per file and service',
    ),
    ArrayTable(
        "workflow.allow", config_allowances.WORKFLOW_ALLOWANCE_EXAMPLE, {"file": ".github/workflows/preview.yml", "reason": "ruled"},
        "exactly a file and a reason",
        (({"file": ".github/workflows/"}, WORKFLOW_FILE_NEED), ({"file": ".github/workflows/*.yml"}, WORKFLOW_FILE_NEED),
         ({"file": "../preview.yml"}, WORKFLOW_FILE_NEED), ({"file": "/preview.yml"}, WORKFLOW_FILE_NEED),
         ({"reason": "two\nlines"}, ONE_LINE_NEED)),
        'declares file = ".github/workflows/preview.yml" twice; one entry per workflow',
    ),
    ArrayTable(
        "marker.allow", config_allowances.MARKER_ALLOWANCE_EXAMPLE,
        {
            "path": "src/a.py", "tool": "python-security", "rule": "S324", "count": 1, "upstream": "https://example.org/limit",
            "until": DATE, "item": "#1", "date": DATE, "reason": "ruled",
        },
        MARKER_KEYS_NEED,
        (({"path": "dir/"}, FILE_PATH_NEED), ({"tool": "ruff"}, MARKER_TOOL_NEED), ({"tool": 3}, MARKER_TOOL_NEED),
         ({"rule": "324"}, MARKER_CODE_NEED), ({"rule": "S603"}, MARKER_CODE_NEED), ({"rule": "S606"}, MARKER_CODE_NEED),
         ({"tool": "sonar", "rule": "S4790"}, MARKER_KEY_NEED), ({"tool": "sonar", "rule": "python:S"}, MARKER_KEY_NEED),
         ({"count": 0}, "count as a whole number of at least 1"), ({"count": "1"}, "count as a whole number of at least 1"),
         ({"count": True}, "count as a whole number of at least 1"),
         ({"upstream": "http://example.org/limit"}, "upstream as an https URL"), ({"upstream": "https://"}, "upstream as an https URL"),
         ({"upstream": "https://example.org/a b"}, "upstream as an https URL"), ({"upstream": 3}, "upstream as an https URL"),
         ({"until": "2027-01-31"}, "until as a TOML date without a time"),
         ({"item": "siehe Chat"}, ITEM_NEED), ({"date": "x"}, DATE_NEED), ({"reason": "two\nlines"}, ONE_LINE_NEED)),
        'allows python-security S324 in path = "src/a.py" twice; one entry per file, tool and rule',
    ),
    SONAR_ALLOW,
    ArrayTable(
        "dead.allow", config_allowances.DEAD_ALLOWANCE_EXAMPLE,
        {"path": "src/shop/orders.py", "name": "Order", "count": 3, "reached_by": "the export job", "item": "#1", "date": DATE},
        DEAD_ALLOWANCE_KEYS_NEED,
        (({"path": "dir/"}, DEAD_PATH_NEED), ({"path": "src/shop/orders.txt"}, DEAD_PATH_NEED), ({"path": "../orders.py"}, DEAD_PATH_NEED),
         ({"name": "Order.size.x"}, DEAD_NAME_NEED), ({"name": "1Order"}, DEAD_NAME_NEED), ({"name": ""}, DEAD_NAME_NEED),
         ({"name": 3}, DEAD_NAME_NEED), ({"count": 0}, DEAD_COUNT_NEED), ({"count": "1"}, DEAD_COUNT_NEED),
         ({"count": True}, DEAD_COUNT_NEED), ({"reached_by": ""}, DEAD_REACHED_BY_NEED),
         ({"reached_by": "two\nlines"}, DEAD_REACHED_BY_NEED), ({"item": "siehe Chat"}, ITEM_NEED), ({"date": "x"}, DATE_NEED),
         ({"count": None}, DEAD_ALLOWANCE_KEYS_NEED)),
        'entry 2 declares name = "Order" of path = "src/shop/orders.py" twice; one entry per path and name',
    ),
    ArrayTable(
        "dead.library", config_allowances.DEAD_LIBRARY_EXAMPLE,
        {"module": "shop.contract", "reason": "ruled", "item": "#1", "date": DATE},
        DEAD_LIBRARY_KEYS_NEED,
        (({"module": ""}, DEAD_MODULE_NEED), ({"module": "shop..contract"}, DEAD_MODULE_NEED), ({"module": "src/shop"}, DEAD_MODULE_NEED),
         ({"module": 3}, DEAD_MODULE_NEED), ({"item": "siehe Chat"}, ITEM_NEED), ({"date": "x"}, DATE_NEED),
         ({"reason": "two\nlines"}, ONE_LINE_NEED), ({"reason": None}, DEAD_LIBRARY_KEYS_NEED)),
        'entry 2 declares module = "shop.contract" twice; one entry per module',
    ),
    ArrayTable(
        "coverage.allow", config_allowances.COVERAGE_ALLOWANCE_EXAMPLE,
        {"path": "ci/coverage.ini", "floor": 98.7, "ends": "#2", "item": "#1", "date": DATE, "reason": "ruled"},
        COVERAGE_KEYS_NEED,
        (({"path": "dir/"}, FILE_PATH_NEED), ({"path": "../coverage.ini"}, FILE_PATH_NEED), ({"floor": 0}, COVERAGE_FLOOR_NEED),
         ({"floor": 100}, COVERAGE_FLOOR_NEED), ({"floor": "98.7"}, COVERAGE_FLOOR_NEED), ({"floor": True}, COVERAGE_FLOOR_NEED),
         ({"ends": None}, COVERAGE_KEYS_NEED), ({"ends": "soon"}, ENDS_NEED), ({"item": "siehe Chat"}, ITEM_NEED), ({"date": "x"}, DATE_NEED),
         ({"reason": "two\nlines"}, ONE_LINE_NEED)),
        'declares path = "ci/coverage.ini" twice; one entry per configuration',
    ),
    ArrayTable(
        "program.owner", config_allowances.PROGRAM_OWNER_EXAMPLE,
        {"program": "quality", "process": "src/quality/process.py", "reason": "ruled"},
        PROGRAM_KEYS_NEED,
        (({"program": None}, PROGRAM_KEYS_NEED), ({"reason": None}, PROGRAM_KEYS_NEED), ({"process": None}, PROGRAM_KEYS_NEED),
         ({"program": ""}, PROGRAM_NAME_NEED), ({"program": "a b"}, PROGRAM_NAME_NEED), ({"program": 3}, PROGRAM_NAME_NEED),
         ({"output": "dir/"}, PROGRAM_PATH_NEED.format(key="output")), ({"output": "src/*.py"}, PROGRAM_PATH_NEED.format(key="output")),
         ({"process": "../p.py"}, PROGRAM_PATH_NEED.format(key="process")), ({"process": "/p.py"}, PROGRAM_PATH_NEED.format(key="process")),
         ({"process": 3}, PROGRAM_PATH_NEED.format(key="process")), ({"reason": "two\nlines"}, ONE_LINE_NEED)),
        'entries 1 and 2 both name program = "quality"; one entry per program',
    ),
    ArrayTable(
        "size.generated", config.GENERATED_FILE_EXAMPLE,
        {"path": "types.ts", "job": "checks", "item": "#1", "date": DATE, "reason": "ruled"},
        "exactly a path, a job, an item, a date and a reason",
        (({"path": "dir/"}, FILE_PATH_NEED),
         ({"job": "other"}, "job as one of [gate] mandatory_jobs, the job whose generator check proves the file"),
         ({"item": "siehe Chat"}, ITEM_NEED), ({"date": "x"}, DATE_NEED), ({"reason": ""}, ONE_LINE_NEED)),
        'declares path = "types.ts" twice; one entry per file',
    ),
    ArrayTable(
        "spec_citations.foreign", config.FOREIGN_PREFIX_EXAMPLE, {"prefix": "LANG", "owner": "overnightworks/design"},
        "exactly a prefix and an owner",
        (({"prefix": "lang"}, PREFIX_NEED), ({"prefix": "LANG-7"}, PREFIX_NEED), ({"prefix": 7}, PREFIX_NEED),
         ({"owner": "design"}, OWNER_NEED), ({"owner": "a/b/c"}, OWNER_NEED)),
        'declares prefix = "LANG" twice; one entry per prefix',
    ),
    ArrayTable(
        "spec_citations.implemented", config.IMPLEMENTED_DOCUMENT_EXAMPLE,
        {"path": "docs/calling.md", "item": "#1", "date": DATE, "reason": "ruled"},
        "exactly a path, an item, a date and a reason",
        (({"path": "docs/"}, DOCUMENT_PATH_NEED), ({"path": "docs/*.md"}, DOCUMENT_PATH_NEED),
         ({"path": "../calling.md"}, DOCUMENT_PATH_NEED), ({"path": "docs/calling.txt"}, DOCUMENT_PATH_NEED),
         ({"item": "siehe Chat"}, ITEM_NEED), ({"date": "x"}, DATE_NEED), ({"reason": "two\nlines"}, ONE_LINE_NEED)),
        'declares path = "docs/calling.md" twice; one entry per document',
    ),
)
NOT_A_LIST_TEXT = {
    "gate.loosened": GATE + 'loosened = "x"\n', "advisories.allow": '[advisories]\nallow = "x"\n',
    "root.allow": '[root]\nallow = "x"\n', "layout.allow": '[layout]\nallow = "x"\n',
    "python.allow": '[python]\nallow = "x"\n', "compose.allow": '[compose]\nallow = "x"\n',
    "workflow.allow": '[workflow]\nallow = "x"\n', "marker.allow": '[marker]\nallow = "x"\n',
    "sonar.allow": '[sonar]\nallow = "x"\n',
    "dead.allow": '[dead]\nallow = "x"\n', "dead.library": '[dead]\nlibrary = "x"\n',
    "program.owner": '[program]\nowner = "x"\n', "coverage.allow": '[coverage]\nallow = "x"\n',
    "size.generated": '[size]\ngenerated = "x"\n', "spec_citations.foreign": '[spec_citations]\nforeign = "x"\n',
    "spec_citations.implemented": '[spec_citations]\nimplemented = "x"\n',
}


def secret_entry(**changes: object) -> str:
    fields = {"rule": "aws-access-token", "file": "tests/fixture.py", "secret_sha256": HASH, "reason": "fixture value"}
    inline = ", ".join(f"{key} = {toml_value(value)}" for key, value in (fields | changes).items() if value is not None)
    return "{ " + inline + " }"


def secrets_text(*entries: str) -> str:
    return f"[secrets]\nallow = [{', '.join(entries)}]\n"


SECRET_NEEDS = (
    ({"extra": 1}, "exactly a rule, a file, a secret_sha256 and a reason (the old fingerprint form is gone)", config.ALLOWANCE_EXAMPLE),
    ({"rule": ""}, "a non-empty rule, file and reason", config.ALLOWANCE_EXAMPLE),
    ({"secret_sha256": "a" * 63}, "secret_sha256 as 64 lowercase hex digits", config.ALLOWANCE_EXAMPLE),
    ({"reason": "two\nlines"}, "a one-line reason", None),
)
TABLE_VALUES = (("gate", config.EXAMPLE), ("secrets", config.ALLOWANCE_EXAMPLE), ("advisories", config.ADVISORY_ALLOWANCE_EXAMPLE),
                       ("root", config_allowances.ROOT_ALLOWANCE_EXAMPLE), ("layout", config_allowances.LAYOUT_ALLOWANCE_EXAMPLE),
                       ("python", config_allowances.PYTHON_ALLOWANCE_EXAMPLE), ("compose", config_allowances.COMPOSE_ALLOWANCE_EXAMPLE),
                       ("workflow", config_allowances.WORKFLOW_ALLOWANCE_EXAMPLE), ("marker", config_allowances.MARKER_ALLOWANCE_EXAMPLE),
                       ("sonar", config_allowances.SONAR_ALLOWANCE_EXAMPLE),
                       ("dead", config_allowances.DEAD_ALLOWANCE_EXAMPLE), ("program", config_allowances.PROGRAM_OWNER_EXAMPLE), ("size", config.GENERATED_FILE_EXAMPLE),
                       ("spec_citations", config.FOREIGN_PREFIX_EXAMPLE), ("coverage", config_allowances.COVERAGE_ALLOWANCE_EXAMPLE))


def parser_message(text: str) -> str:
    try:
        tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        return str(error)
    raise AssertionError("the text is valid TOML")


def _array_table_refusals(table: ArrayTable) -> list[Refusal]:
    where = f"{CONFIG} {table.header}"
    owner = table.name.split(".")[0]
    loaders = table.loaders
    refusals = [
        Refusal(f"{table.name} not a list", NOT_A_LIST_TEXT[table.name], f"{CONFIG} needs {table.header} as an array of tables", table.example, loaders, table=owner),
        Refusal(f"{table.name} keys", GATE + table.entry(extra=1), f"{where} entry 1 needs {table.keys_need}", table.example, loaders, table=owner),
        Refusal(
            f"{table.name} entry not a table", NOT_A_LIST_TEXT[table.name].replace('= "x"', "= [1]"),
            f"{where} entry 1 needs {table.keys_need}", table.example, loaders, table=owner,
        ),
        Refusal(
            f"{table.name} duplicate", GATE + table.entry() * 2, f"{where} {table.duplicate}",
            table.example if table.duplicate_example else None, loaders, table=owner,
        ),
    ]
    for changes, need in table.needs:
        refusals.append(Refusal(f"{table.name} {need}", GATE + table.entry(**changes), f"{where} entry 1 needs {need}", table.example, loaders, table=owner))
    return refusals


def _secret_refusals() -> list[Refusal]:
    where = f"{CONFIG} [secrets] allow"
    refusals = [
        Refusal("secrets not a list", '[secrets]\nallow = "x"\n', f"{CONFIG} needs [secrets] allow as a list", config.ALLOWANCE_EXAMPLE, WHOLE_AND_STAGED, table="secrets"),
        Refusal(
            "secrets duplicate", secrets_text(secret_entry(), secret_entry(reason="again")),
            f'{where} lists rule = "aws-access-token" in file = "tests/fixture.py" twice for one value', None, WHOLE_AND_STAGED, table="secrets",
        ),
        Refusal("secrets bare string", f'[secrets]\nallow = ["{HASH}"]\n', f"{where} entry 1 needs {SECRET_NEEDS[0][1]}", config.ALLOWANCE_EXAMPLE, WHOLE_AND_STAGED, table="secrets"),
        Refusal(
            "secrets second entry", secrets_text(secret_entry(), secret_entry(rule="")),
            f"{where} entry 2 needs {SECRET_NEEDS[1][1]}", config.ALLOWANCE_EXAMPLE, WHOLE_AND_STAGED, table="secrets",
        ),
    ]
    for changes, need, example in SECRET_NEEDS:
        refusals.append(Refusal(f"secrets {next(iter(changes))}", secrets_text(secret_entry(**changes)), f"{where} entry 1 needs {need}", example, WHOLE_AND_STAGED, table="secrets"))
    return refusals


def _unknown_key_refusals() -> list[Refusal]:
    where = f"{CONFIG} has unknown key"
    refusals = [
        Refusal("secrets unknown key", "[secrets]\nignore = []\n", f"{where} ignore in [secrets] - only allow exists", None, WHOLE_AND_STAGED, table="secrets"),
        Refusal("top-level unknown key", "nope = 1\n", f"{where} nope - {KNOWN_KEYS}", None),
        Refusal("gate unknown key", "[gate]\nwhatever = 1\n", f"{where} whatever - {KNOWN_KEYS}", None, GATE_ONLY, table="gate"),
        Refusal("advisories unknown key", "[advisories]\nignore = []\n", f"{where} ignore - {KNOWN_KEYS}", None, table="advisories"),
        Refusal(
            "two unknown keys", '[root]\nextra = 1\n[size]\nignore = []\n', f"{where} extra - {KNOWN_KEYS}",
            config_allowances.ROOT_ALLOWANCE_EXAMPLE, GATE_ONLY,
        ),
        Refusal("odd unknown key", '[root]\n"a b" = 1\nc = 2\n', f'{where}s "a b", c - {KNOWN_KEYS}', config_allowances.ROOT_ALLOWANCE_EXAMPLE, table="root"),
    ]
    for table, example in (("root", config_allowances.ROOT_ALLOWANCE_EXAMPLE), ("layout", config_allowances.LAYOUT_ALLOWANCE_EXAMPLE),
                           ("python", config_allowances.PYTHON_ALLOWANCE_EXAMPLE), ("compose", config_allowances.COMPOSE_ALLOWANCE_EXAMPLE),
                           ("workflow", config_allowances.WORKFLOW_ALLOWANCE_EXAMPLE), ("marker", config_allowances.MARKER_ALLOWANCE_EXAMPLE),
                           ("sonar", config_allowances.SONAR_ALLOWANCE_EXAMPLE),
                           ("dead", config_allowances.DEAD_ALLOWANCE_EXAMPLE), ("program", config_allowances.PROGRAM_OWNER_EXAMPLE), ("size", config.GENERATED_FILE_EXAMPLE),
                           ("spec_citations", config.FOREIGN_PREFIX_EXAMPLE), ("coverage", config_allowances.COVERAGE_ALLOWANCE_EXAMPLE)):
        refusals.append(
            Refusal(f"{table} unknown key", f"[{table}]\nignore = []\n", f"{where} ignore - {KNOWN_KEYS}", example, GATE_ONLY if table == "sonar" else WHOLE, table=table)
        )
    return refusals


def _document_refusals() -> list[Refusal]:
    broken = "x = [\n"
    return [
        Refusal("not valid TOML", broken, f"{CONFIG} is not valid TOML ({parser_message(broken)})", config.EXAMPLE, WHOLE),
        Refusal("not valid TOML, staged", broken, f"{CONFIG} is not valid TOML ({parser_message(broken)})", config.ALLOWANCE_EXAMPLE, ("staged",)),
        Refusal("config missing", None, f"{CONFIG} is missing", config.EXAMPLE, ("gate",)),
        Refusal("mandatory_jobs", "[gate]\nmandatory_jobs = 3\n", f"{CONFIG} needs [gate] mandatory_jobs as a non-empty list of job names", config.EXAMPLE, ("gate",)),
        Refusal(
            "mandatory_jobs before legacy", '[gate]\nmandatory_jobs = 3\nlegacy = "x"\n',
            f"{CONFIG} needs [gate] mandatory_jobs as a non-empty list of job names", config.EXAMPLE, ("gate",),
        ),
        Refusal("legacy", GATE + 'legacy = "x"\n', f'{CONFIG} [gate] legacy must be "report" or "fail"', config.LEGACY_EXAMPLE, ("gate",)),
        *(Refusal(f"sonar {kind}", GATE + f"sonar = {value}\n", f"{CONFIG} [gate] sonar must be true or false", config.SONAR_EXAMPLE, ("gate",))
          for kind, value in (("string", '"false"'), ("integer", "0"), ("array", "[]"))),
        Refusal(
            "sonar off beside legacy fail", GATE + 'legacy = "fail"\nsonar = false\n',
            f'{CONFIG} [gate] legacy = "fail" judges SonarCloud findings, which [gate] sonar = false turns off',
            config.SONAR_OFF_EXAMPLE, ("gate",),
        ),
        Refusal("config is a directory", None, f"{CONFIG} is not a file", None, directory=True),
        *(Refusal(f"{table} as a value", f"{table} = 1\n", f"{CONFIG} has [{table}] as a value, not a table", example,
                  {"secrets": WHOLE_AND_STAGED, "gate": GATE_ONLY, "sonar": GATE_ONLY}.get(table, WHOLE), table=table) for table, example in TABLE_VALUES),
    ]


def second_entry_refusal(table: ArrayTable) -> Refusal:
    changes, need = table.needs[0]
    owner = table.name.split(".")[0]
    return Refusal(
        f"{table.name} second entry", GATE + table.entry() + table.entry(**changes),
        f"{CONFIG} {table.header} entry 2 needs {need}", table.example, table.loaders, table=owner,
    )


def all_refusals() -> list[Refusal]:
    refusals = [*_document_refusals(), *_unknown_key_refusals(), *_secret_refusals()]
    for table in ARRAY_TABLES:
        refusals.extend(_array_table_refusals(table))
        refusals.append(second_entry_refusal(table))
    return refusals


def check_refusals() -> list[Refusal]:
    return [refusal for refusal in all_refusals() if refusal.reaches_check]
