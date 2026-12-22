"""Each loosening stands under the verdict's `loosenings` row as its `what`, and the text a person copies from an
undeclared line declares it."""

import datetime

import pytest

from quality import output, verdict
from quality.architecture import ADAPTER_CONTRACT_ID
from quality.baseline_file import BASELINE_PATH
from quality.config_allowances import ConfigSide
from quality.ratchet import NO_RENAMES
from quality.report import CannotJudge
from quality.sides import side_of
from quality.verdict import judge
from tests.support.advisories import allowance_config
from tests.support.architecture import (
    FORBIDDEN,
    adapter_contract,
    adapter_split,
    contracts_ini,
    contracts_toml,
    loosened,
)
from tests.support.baselines import adapter_table, spec_table, twin_table
from tests.support.config_refusals import SONAR_ALLOW
from tests.support.generated_files import generated_config
from tests.support.marker_allowances import marker_config
from tests.support.python_lint import program_config
from tests.support.verdict import declaration, gate_config, job, verdict_of
from tests.support.verdict_renames import moved_in_head

pytestmark = pytest.mark.integration

CHECKS = gate_config("checks")
GUARDED = contracts_ini({"guarded": FORBIDDEN})
QWEN = "GHSA-462x-pgg6-55fp in speech/providers/qwen/uv.lock"
PRESENTATOR = "overnightworks/agent-presentator#371 of 2026-10-21"
TEST_A, TEST_B = "tests/test_a.py", "tests/test_b.py"
TEST_OLD, TEST_NEW = "tests/test_old.py", "tests/test_new.py"
GRADIO = "        reason: gradio caps pillow<13; no image input"
MARKED = "python-security S307 in src/p/a.py"
MARKER_REASON = "        reason: the advisory server states only md5"
LATER_RULING, LATER_UNTIL = datetime.date(2026, 11, 12), datetime.date(2027, 12, 31)
SONAR_ALLOWED = "python:S4790 in src/a.py"
SONAR_LATER_UNTIL = datetime.date(3000, 12, 31)


def kind(base_config, head_config, baselines=("", ""), imports=(None, None), *, id):
    """One kind of loosening: the base and head config, baseline and `.importlinter` texts."""
    return pytest.param(base_config, head_config, baselines, imports, id=id)


def secret_allowance(rule="api-key", file="src/app.py", hash_digit="a", reason="a test key"):
    """One (rule, file, secret_sha256, reason) allowance; `hash_digit` fills the first 12 hex digits of the hash."""
    return (rule, file, hash_digit * 12 + "0" * 52, reason)


def secret_blocks(*allowances: tuple[str, str, str, str]) -> str:
    """Each (rule, file, secret_sha256, reason) as a [[secrets.allow]] block."""
    return "".join(
        f'[[secrets.allow]]\nrule = "{rule}"\nfile = "{file}"\nsecret_sha256 = "{sha256}"\nreason = "{reason}"\n'
        for rule, file, sha256, reason in allowances
    )


def judged(base_config, head_config, baselines, imports):
    """The verdict over a base and head config with their baselines and imports."""
    base = side_of(base_config, baselines[0], "the base", {".importlinter": imports[0]}, side=ConfigSide.BASE)
    head = side_of(head_config, baselines[1], "the head", {".importlinter": imports[1]}, side=ConfigSide.HEAD)
    return judge(head, base, [job(), job("B")], {}, 1, NO_RENAMES)


def secret_inline(*allowances: tuple[str, str, str, str]) -> str:
    """The same entries as one inline `allow = [...]` list."""
    rows = ", ".join(
        f'{{ rule = "{rule}", file = "{file}", secret_sha256 = "{sha256}", reason = "{reason}" }}'
        for rule, file, sha256, reason in allowances
    )
    return f"[secrets]\nallow = [{rows}]\n"


def settled(base_config, head_config):
    """The verdict's loosenings as `(what, declared)`, the `what`s of its unmatched declarations, and whether it is blocked."""
    result = judged(base_config, head_config, ("", ""), (None, None))
    return [(each.what, each.declaration is not None) for each in result.loosenings], [each.what for each in result.stale], result.blocked


def printed(judged_verdict) -> list[str]:
    """The lines under the verdict's rows, as a pipe shows them."""
    pull_request = verdict.PullRequest(7, "main", "4e1a9c2" + "0" * 33, "5d1e0b7" + "0" * 33)
    rows = verdict.verdict_rows(judged_verdict, verdict.GateRun("acme/widgets", "1", 1, "t", {}, pull_request), 1, None)
    lines = output.rendered(lambda channels: output.write_rows(rows, channels.out))
    return [line for line in lines if line.startswith("    ")]


def symbol(metric, path, name, count):
    return f'[{metric}."{path}"]\n"{name}" = {count}\n'


def pair(first, second):
    return f'[clones."{first[0]}"]\n{first[1]} = [["{second[0]}", "{second[1]}"]]\n'


CI = ".github/workflows/ci.yml"


def jobs(**limits):
    """A `[job_minutes]` table holding `limits` for the job ids of one workflow file."""
    return f'[job_minutes."{CI}"]\n' + "".join(f"{job_id} = {minutes}\n" for job_id, minutes in limits.items())


def pages(**counts):
    """A `[literal_text]` table holding `counts` for page paths under `frontend/src/lib`, named `A` to `C`."""
    return "[literal_text]\n" + "".join(f'"frontend/src/lib/{name}.svelte" = {count}\n' for name, count in counts.items())


UNDECLARED_KINDS = [
    kind(gate_config("checks", "B"), CHECKS, id="a mandatory job removed"),
    kind(gate_config("checks", legacy="fail"), CHECKS, id="legacy lowered"),
    kind(CHECKS, CHECKS + "sonar = false\n", id="sonar off"),
    kind(CHECKS, CHECKS, (symbol("function_lines", "src/a.py", "f", 70), None), id="the baseline removed"),
    kind(CHECKS, CHECKS, ("", symbol("function_lines", "src/a.py", "f", 70)), id="a function ceiling added"),
    kind(CHECKS, CHECKS, ("", symbol("function_lines", "src/a.ts", "f", 60)), id="a script function ceiling added"),
    kind(CHECKS, CHECKS, (symbol("function_lines", "src/shop/orders.py", "place_order", 64),
                          symbol("function_lines", "src/shop/orders.py", "place_order", 71)), id="a function ceiling raised"),
    kind(CHECKS, CHECKS, ("", symbol("ccn", "src/a.py", "f", 18)), id="a CCN ceiling added"),
    kind(CHECKS, CHECKS, (symbol("ccn", "src/a.py", "f", 18), symbol("ccn", "src/a.py", "f", 20)), id="a CCN ceiling raised"),
    kind(CHECKS, CHECKS, (pair(("src/a.py", "f"), ("src/b.py", "g")), ""), id="the clone baseline removed"),
    kind(CHECKS, CHECKS, ("[clones]\n", pair(("src/a.py", "f"), ("src/b.py", "g"))), id="a clone pair added"),
    kind(CHECKS, CHECKS, (jobs(e2e=40), jobs(e2e=45)), id="a job limit raised"),
    kind(CHECKS, CHECKS, (jobs(e2e=40), jobs(e2e=40, other=20)), id="a job limit added"),
    kind(CHECKS, CHECKS, (jobs(e2e=40), ""), id="the job limit baseline removed"),
    kind(CHECKS, CHECKS, (adapter_table({"tests/api": 2}), adapter_table({"tests/api": 3})), id="an adapter import count raised"),
    kind(CHECKS, CHECKS, (adapter_table({"tests/api": 2}), adapter_table({"tests/api": 2, "tests/app": 1})), id="an adapter import directory added"),
    kind(CHECKS, CHECKS, (twin_table({TEST_A: {"twins": 1}}), twin_table({TEST_A: {"twins": 2}})), id="a test twin count raised"),
    kind(CHECKS, CHECKS, (twin_table({TEST_A: {"twins": 1}}), twin_table({TEST_A: {"twins": 1, "helpers": 1}})), id="a copied test helper kind added"),
    kind(CHECKS, CHECKS, (twin_table({TEST_A: {"twins": 1}}), twin_table({TEST_A: {"twins": 1}, TEST_B: {"helpers": 1}})), id="a test twin file added"),
    kind(CHECKS, CHECKS, (twin_table({TEST_A: {"twins": 1}}), ""), id="the test twin baseline removed"),
    kind(CHECKS, CHECKS, imports=(GUARDED, None), id="an import-linter config removed"),
    kind(CHECKS, CHECKS, imports=(GUARDED, contracts_ini({"guarded": FORBIDDEN}, roots=("shop", "extra"))),
         id="a session option changed"),
    kind(CHECKS, CHECKS, imports=(GUARDED, contracts_ini({"other": FORBIDDEN})), id="a contract removed"),
    kind(CHECKS, CHECKS, imports=(GUARDED, contracts_ini({"guarded": {"type": "layers", "layers": ["shop.web", "shop.db"]}})),
         id="a contract's type changed"),
    kind(CHECKS, CHECKS, imports=(GUARDED, contracts_ini({"guarded": {**FORBIDDEN, "ignore_imports": ["shop.db -> shop.web"]}})),
         id="an ignore added"),
    kind(CHECKS, CHECKS, imports=(GUARDED, contracts_ini({"guarded": {**FORBIDDEN, "allow_indirect_imports": True}})),
         id="a contract option changed"),
    kind(CHECKS, CHECKS + secret_blocks(secret_allowance()), id="a secret allowance added"),
    kind(CHECKS, CHECKS, imports=(contracts_ini({"guarded": adapter_contract()}), contracts_ini({"guarded": adapter_split()})),
         id="the adapter id removed"),
    kind(CHECKS, CHECKS, imports=(contracts_ini({"guarded": adapter_contract(), "other": adapter_split()}),
                                  contracts_ini({"guarded": adapter_split(), "other": adapter_contract()})), id="the adapter id moved"),
]
SELF_DECLARED_KINDS = [
    kind(CHECKS, CHECKS + allowance_config(), id="an advisory allowance added"),
    kind(CHECKS + allowance_config(), CHECKS + allowance_config(until=datetime.date(2027, 7, 31), date=datetime.date(2026, 11, 2)),
         id="an advisory allowance extended"),
    kind(CHECKS, CHECKS + generated_config(), id="a generated file"),
    kind(CHECKS, CHECKS + marker_config(), id="a marker allowance added"),
    kind(CHECKS, CHECKS + marker_config(tool="sonar", rule="python:S4790"), id="a sonar entry added"),
    kind(CHECKS + marker_config(), CHECKS + marker_config(count=2, date=LATER_RULING), id="a marker allowance raised"),
    kind(CHECKS + marker_config(), CHECKS + marker_config(until=LATER_UNTIL, date=LATER_RULING), id="a marker allowance extended"),
    kind(CHECKS, CHECKS + SONAR_ALLOW.entry(), id="a sonar allowance added"),
    kind(CHECKS + SONAR_ALLOW.entry(), CHECKS + SONAR_ALLOW.entry(until=SONAR_LATER_UNTIL, date=LATER_RULING), id="a sonar allowance extended"),
]
PRINTED = {
    "a mandatory job removed": ['    ! mandatory job "B" removed'],
    "legacy lowered": ["    ! legacy fail → report"],
    "sonar off": ["    ! sonar true → false"],
    "the baseline removed": ["    ! quality/baseline.toml removed"],
    "a function ceiling added": ["    ! size baseline adds function_lines src/a.py f 70"],
    "a script function ceiling added": ["    ! size baseline adds function_lines src/a.ts f 60"],
    "a function ceiling raised": ["    ! size baseline raises function_lines src/shop/orders.py place_order 64 -> 71"],
    "a CCN ceiling added": ["    ! size baseline adds ccn src/a.py f 18"],
    "a CCN ceiling raised": ["    ! size baseline raises ccn src/a.py f 18 -> 20"],
    "the clone baseline removed": ["    ! clone baseline removed"],
    "a clone pair added": ["    ! clone baseline adds src/a.py f <-> src/b.py g"],
    "a job limit raised": [f"    ! job limit baseline raises {CI} e2e 40 -> 45"],
    "a job limit added": [f"    ! job limit baseline adds {CI} other 20"],
    "the job limit baseline removed": ["    ! job limit baseline removed"],
    "an adapter import count raised": ["    ! adapter import baseline raises tests/api 2 -> 3"],
    "an adapter import directory added": ["    ! adapter import baseline adds tests/app 1"],
    "a test twin count raised": [f"    ! test twin baseline raises {TEST_A} twins 1 -> 2"],
    "a copied test helper kind added": [f"    ! test twin baseline adds {TEST_A} helpers 1"],
    "a test twin file added": [f"    ! test twin baseline adds {TEST_B} helpers 1"],
    "the test twin baseline removed": ["    ! test twin baseline removed"],
    "an import-linter config removed": ["    ! import-linter config in .importlinter removed"],
    "a session option changed": ["    ! import-linter changes root_packages"],
    "a contract removed": ['    ! import contract "guarded" removed'],
    "a contract's type changed": ['    ! import contract "guarded" changes type'],
    "an ignore added": ['    ! import contract "guarded" ignores shop.db -> shop.web'],
    "a contract option changed": ['    ! import contract "guarded" changes allow_indirect_imports'],
    "the adapter id removed": [f"    ! import contract id {ADAPTER_CONTRACT_ID} removed"],
    "the adapter id moved": [f'    ! import contract id {ADAPTER_CONTRACT_ID} moves "guarded" -> "other"'],
    "a secret allowance added": [f"    ! secret allowance adds api-key in src/app.py{output.SEPARATOR}sha256 aaaaaaaaaaaa"],
    "an advisory allowance added": [f"    ! advisory allowance adds {QWEN} until 2027-01-31 · {PRESENTATOR}", GRADIO],
    "an advisory allowance extended": [f"    ! advisory allowance extends {QWEN} to 2027-07-31 · overnightworks/agent-presentator#371 of 2026-11-02", GRADIO],
    "a marker allowance added": [f"    ! marker allowance adds {MARKED} · 1 until 2027-06-30 · #768 of 2026-11-11", MARKER_REASON],
    "a sonar entry added": [
        "    ! marker allowance adds sonar python:S4790 in src/p/a.py · 1 until 2027-06-30 · #768 of 2026-11-11", MARKER_REASON
    ],
    "a marker allowance raised": [f"    ! marker allowance raises {MARKED} to 2 · #768 of 2026-11-12", MARKER_REASON],
    "a marker allowance extended": [f"    ! marker allowance extends {MARKED} to 2027-12-31 · #768 of 2026-11-12", MARKER_REASON],
    "a sonar allowance added": [f"    ! sonar allowance adds {SONAR_ALLOWED} until 2999-12-31 · #1 of 2026-11-11", "        reason: ruled"],
    "a sonar allowance extended": [f"    ! sonar allowance extends {SONAR_ALLOWED} to 3000-12-31 · #1 of 2026-11-12", "        reason: ruled"],
    "a generated file": [
        "    ! size leaves out generated file frontend/src/lib/api/types.ts · #174 of 2026-10-30",
        "        reason: written by scripts/generate_types.py, proven by its --check",
    ],
}


@pytest.mark.parametrize(("base_config", "head_config", "baselines", "imports"), UNDECLARED_KINDS + SELF_DECLARED_KINDS)
def test_each_loosening_stands_under_its_row_as_its_what(request, base_config, head_config, baselines, imports):
    """VERDICT-53, VERDICT-96, VERDICT-97, VERDICT-99, VERDICT-104, VERDICT-105, VERDICT-107."""
    lines = printed(judged(base_config, head_config, baselines, imports))
    assert lines == PRINTED[request.node.callspec.id]


@pytest.mark.parametrize(("base_config", "head_config", "baselines", "imports"), UNDECLARED_KINDS)
def test_the_text_to_copy_declares_its_loosening(base_config, head_config, baselines, imports):
    """VERDICT-53, LOOSE-1: The copy text is everything after `! ` on an undeclared line; written into a new entry it
    declares that loosening and nothing stays unmatched."""
    (line,) = printed(judged(base_config, head_config, baselines, imports))
    copied = head_config + declaration(line.removeprefix("    ! "))
    again = judged(base_config, copied, baselines, imports)
    assert ([loosening.declaration is not None for loosening in again.loosenings], again.stale) == ([True], ())


@pytest.mark.parametrize(("base_config", "head_config", "baselines", "imports"), SELF_DECLARED_KINDS)
def test_an_allowance_or_generated_text_copied_into_a_declaration_matches_nothing(base_config, head_config, baselines, imports):
    """VERDICT-67, VERDICT-70: An advisory allowance and a generated file declare themselves: their text copied into an
    entry binds nothing."""
    first = printed(judged(base_config, head_config, baselines, imports))[0]
    what = first.removeprefix("    ! ").rsplit(output.SEPARATOR, 1)[0]
    again = judged(base_config, head_config + declaration(what), baselines, imports)
    assert ([declared.what for declared in again.stale], again.blocked) == ([what], True)


def test_a_later_until_without_a_later_date_is_undeclared_with_its_fix():
    """VERDICT-84."""
    head = CHECKS + allowance_config(until=datetime.date(2027, 7, 31))
    assert printed(judged(CHECKS + allowance_config(), head, ("", ""), (None, None))) == [
        f"    ! advisory allowance extends {QWEN} to 2027-07-31",
        (
            "        fix: write the operator's ruling for the later until on the entry in quality/config.toml, "
            "its item and a date after 2026-10-21"
        ),
    ]


LATER_DATE_FIX_LINE = "        fix: write the operator's ruling for the {change} on the entry in quality/config.toml, its item and a date after 2026-11-11"
UNDECLARED_MARKER_CHANGES = {
    "a raised count": (
        {"count": 2}, [f"    ! marker allowance raises {MARKED} to 2", LATER_DATE_FIX_LINE.format(change="higher count")],
    ),
    "a later until": (
        {"until": LATER_UNTIL},
        [f"    ! marker allowance extends {MARKED} to 2027-12-31", LATER_DATE_FIX_LINE.format(change="later until")],
    ),
    "both on the date of the base entry": (
        {"count": 2, "until": LATER_UNTIL},
        [
            f"    ! marker allowance raises {MARKED} to 2", LATER_DATE_FIX_LINE.format(change="higher count"),
            f"    ! marker allowance extends {MARKED} to 2027-12-31", LATER_DATE_FIX_LINE.format(change="later until"),
        ],
    ),
    "an earlier date": (
        {"count": 2, "date": datetime.date(2026, 11, 10)},
        [f"    ! marker allowance raises {MARKED} to 2", LATER_DATE_FIX_LINE.format(change="higher count")],
    ),
}


@pytest.mark.parametrize(("changes", "lines"), UNDECLARED_MARKER_CHANGES.values(), ids=UNDECLARED_MARKER_CHANGES.keys())
def test_a_raised_count_or_a_later_until_without_a_later_date_is_undeclared_with_its_fix(changes, lines):
    """VERDICT-84, VERDICT-97, VERDICT-99: a marker allowance whose count or until the head raises is declared only by a
    date later than the base entry's; otherwise its line is undeclared, with the later-date fix beneath."""
    assert printed(judged(CHECKS + marker_config(), CHECKS + marker_config(**changes), ("", ""), (None, None))) == lines


MARKER_CHANGES_THAT_LOOSEN_NOTHING = {
    "a lower count": ({"count": 3}, {"count": 2}),
    "an earlier until": ({}, {"until": datetime.date(2027, 1, 31)}),
    "a changed upstream": ({}, {"upstream": "https://example.org/other"}),
    "a changed reason": ({}, {"reason": "reworded"}),
    "a changed item": ({}, {"item": "#9"}),
    "a changed date": ({}, {"date": datetime.date(2026, 12, 1)}),
    "a deleted entry": ({}, None),
}


@pytest.mark.parametrize(("base", "head"), MARKER_CHANGES_THAT_LOOSEN_NOTHING.values(), ids=MARKER_CHANGES_THAT_LOOSEN_NOTHING.keys())
def test_a_marker_allowance_loosens_nothing_by_a_lower_count_an_earlier_until_a_changed_text_or_a_deletion(base, head):
    """VERDICT-98: a lower count, an earlier until, a changed upstream, reason, item or date and a deleted entry loosen nothing."""
    head_text = "" if head is None else marker_config(**head)
    assert printed(judged(CHECKS + marker_config(**base), CHECKS + head_text, ("", ""), (None, None))) == []


UNDECLARED_SONAR_EXTENSIONS = {
    "the date of the base entry": {},
    "an earlier date": {"date": datetime.date(2026, 11, 10)},
}


@pytest.mark.parametrize("changes", UNDECLARED_SONAR_EXTENSIONS.values(), ids=UNDECLARED_SONAR_EXTENSIONS.keys())
def test_a_later_sonar_until_without_a_later_date_is_undeclared_with_its_fix(changes):
    """VERDICT-84, VERDICT-105: a sonar allowance whose until the head moves later is declared only by a date later than
    the base entry's; otherwise its line is undeclared, with the later-date fix beneath."""
    head = CHECKS + SONAR_ALLOW.entry(until=SONAR_LATER_UNTIL, **changes)
    assert printed(judged(CHECKS + SONAR_ALLOW.entry(), head, ("", ""), (None, None))) == [
        f"    ! sonar allowance extends {SONAR_ALLOWED} to 3000-12-31", LATER_DATE_FIX_LINE.format(change="later until"),
    ]


SONAR_CHANGES_THAT_LOOSEN_NOTHING = {
    "an earlier until": {"until": datetime.date(2999, 1, 31)},
    "a changed reason": {"reason": "reworded"},
    "a changed item": {"item": "#9"},
    "a changed date": {"date": datetime.date(2026, 12, 1)},
    "a deleted entry": None,
}


@pytest.mark.parametrize("head", SONAR_CHANGES_THAT_LOOSEN_NOTHING.values(), ids=SONAR_CHANGES_THAT_LOOSEN_NOTHING.keys())
def test_a_sonar_allowance_loosens_nothing_by_an_earlier_until_a_changed_text_or_a_deletion(head):
    """VERDICT-106: an earlier until, a changed reason, item or date and a deleted entry loosen nothing."""
    head_text = "" if head is None else SONAR_ALLOW.entry(**head)
    assert printed(judged(CHECKS + SONAR_ALLOW.entry(), CHECKS + head_text, ("", ""), (None, None))) == []


@pytest.mark.parametrize(
    ("changes", "added"), [({"path": "src/b.py"}, "python:S4790 in src/b.py"), ({"rule": "python:S5332"}, "python:S5332 in src/a.py")], ids=["path", "rule"]
)
def test_a_changed_path_or_rule_is_a_new_sonar_allowance(changes, added):
    """VERDICT-106: a changed path or rule is a new entry, so it needs its own ruling."""
    (line, _reason) = printed(judged(CHECKS + SONAR_ALLOW.entry(), CHECKS + SONAR_ALLOW.entry(**changes), ("", ""), (None, None)))
    assert line == f"    ! sonar allowance adds {added} until 2999-12-31 · #1 of 2026-11-11"


def test_an_added_program_owner_entry_loosens_nothing():
    """OWNER-19: an entry is a declaration of the no-loosening family, so the verdict asks for no [[gate.loosened]] entry."""
    assert printed(judged(CHECKS, CHECKS + program_config(), ("", ""), (None, None))) == []


@pytest.mark.parametrize("changes", [{"path": "src/p/b.py"}, {"tool": "sonar", "rule": "python:S4790"}, {"rule": "S324"}], ids=["path", "tool", "rule"])
def test_a_changed_path_tool_or_rule_is_a_new_marker_allowance(changes):
    """VERDICT-98: a changed path, tool or rule is a new entry, so it needs its own ruling."""
    (line, _reason) = printed(judged(CHECKS + marker_config(), CHECKS + marker_config(**changes), ("", ""), (None, None)))
    assert line.startswith("    ! marker allowance adds ")


@pytest.mark.parametrize(
    ("baselines", "expected"),
    [
        pytest.param(("", jobs(e2e=40)), [], id="a base without the table: adoption"),
        pytest.param((None, jobs(e2e=40)), [], id="no base file: adoption of the file"),
        pytest.param((jobs(e2e=40), jobs(e2e=40)), [], id="equal"),
        pytest.param((jobs(e2e=40), jobs(e2e=35)), [], id="lowered"),
        pytest.param((jobs(e2e=40, other=20), jobs(e2e=40)), [], id="an entry dropped"),
        pytest.param(("", ""), [], id="neither side holds the table"),
        pytest.param(
            (symbol("function_lines", "src/a.py", "f", 70), symbol("function_lines", "src/a.py", "f", 80) + jobs(e2e=40)),
            ["    ! size baseline raises function_lines src/a.py f 70 -> 80"],
            id="adoption beside a size entry that rises",
        ),
        pytest.param(
            (jobs(e2e=40), "[job_minutes]\n"), [], id="the table held and emptied",
        ),
    ],
)
def test_a_job_limit_table_adopted_equal_lowered_or_dropped_loosens_nothing(baselines, expected):
    """TIMEOUT-18, BASELINE-9, BASELINE-10."""
    assert printed(judged(CHECKS, CHECKS, baselines, (None, None))) == expected


@pytest.mark.parametrize(
    ("option", "before", "after", "expected"),
    [
        pytest.param("include_external_packages", "false", "true", [], id="an option that only adds imports is no loosening"),
        pytest.param("include_external_packages", "true", "false",
                     ["    ! import-linter changes include_external_packages"], id="the opposite direction stays a loosening"),
    ],
)
def test_the_doors_read_of_a_session_option_agrees_with_its_direction(option, before, after, expected):
    """LOOSE-12, LOOSE-37."""
    imports = tuple(contracts_ini({"guarded": FORBIDDEN}, **{option: value}) for value in (before, after))
    assert printed(judged(CHECKS, CHECKS, ("", ""), imports)) == expected


@pytest.mark.parametrize(
    ("baselines", "expected"),
    [
        pytest.param(
            (jobs(e2e=40), jobs(e2e=45)), [f"    ! job limit baseline raises {CI} e2e 40 -> 45"], id="a base without clones, a raise"
        ),
        pytest.param(
            ("[clones]\n" + jobs(e2e=40), pair(("src/a.py", "f"), ("src/b.py", "g")) + jobs(e2e=45)),
            ["    ! clone baseline adds src/a.py f <-> src/b.py g", f"    ! job limit baseline raises {CI} e2e 40 -> 45"],
            id="a base with clones, a raise and a clone pair",
        ),
        pytest.param(
            ("[clones]\n" + jobs(e2e=40), "[clones]\n" + jobs(e2e=45)),
            [f"    ! job limit baseline raises {CI} e2e 40 -> 45"],
            id="a base with clones, a raise",
        ),
        pytest.param(
            (symbol("function_lines", "src/a.py", "f", 70) + jobs(e2e=40), symbol("function_lines", "src/a.py", "f", 80) + jobs(e2e=45)),
            ["    ! size baseline raises function_lines src/a.py f 70 -> 80", f"    ! job limit baseline raises {CI} e2e 40 -> 45"],
            id="a size raise before a job raise",
        ),
        pytest.param(
            (jobs(e2e=40), ""), ["    ! job limit baseline removed"], id="a base without clones, the table removed"
        ),
        pytest.param(
            (jobs(z=10, a=10), jobs(z=20, a=20)),
            [f"    ! job limit baseline raises {CI} z 10 -> 20", f"    ! job limit baseline raises {CI} a 10 -> 20"],
            id="job raises in the head file's order",
        ),
    ],
)
def test_the_job_lines_come_after_the_size_and_clone_lines_whatever_the_base_clone_state_is(baselines, expected):
    """TIMEOUT-18."""
    assert printed(judged(CHECKS, CHECKS, baselines, (None, None))) == expected


@pytest.mark.parametrize("side", ["base", "head"])
@pytest.mark.parametrize(
    "table",
    [f'[job_minutes."{CI}"]\ne2e = 40.5\n', f'[job_minutes."{CI}"]\ne2e = -3\n', f'[job_minutes."{CI}".e2e]\nx = 3\n', "[job_minutes]\nci = 3\n"],
    ids=["a float", "a negative", "a table under a job", "a path that is no table"],
)
def test_a_malformed_job_table_on_either_side_cannot_be_judged_naming_the_side(side, table):
    """TIMEOUT-18, BASELINE-20."""
    with pytest.raises(CannotJudge, match=rf"{BASELINE_PATH} at the {side}: "):
        side_of(CHECKS, table, f"the {side}", side=ConfigSide(side))


def test_a_job_limit_raise_judged_without_a_base_loosens_nothing():
    """TIMEOUT-18, BASELINE-27: a push or a merge group has no base, so no loosening is judged."""
    head = side_of(CHECKS, jobs(e2e=45), "the head", side=ConfigSide.HEAD)
    assert judge(head, None, [job(), job("B")], {}, 1, NO_RENAMES).loosenings == ()


def test_a_job_limit_typo_in_a_declaration_matches_nothing_and_leaves_the_raise_undeclared():
    """TIMEOUT-18: the declaration's `what` must equal the printed text."""
    typo = declaration(f"job limit baseline raises {CI} e2e 40 -> 46")
    again = judged(CHECKS, CHECKS + typo, (jobs(e2e=40), jobs(e2e=45)), (None, None))
    assert ([loosening.declaration for loosening in again.loosenings], [stale.what for stale in again.stale]) == (
        [None],
        [f"job limit baseline raises {CI} e2e 40 -> 46"],
    )


@pytest.mark.parametrize(
    "baselines",
    [
        pytest.param((pages(A=3), ""), id="the table held in the base and gone from the head"),
        pytest.param((pages(A=3), pages(A=5)), id="a count raised"),
        pytest.param((pages(A=3), pages(A=3, B=1)), id="a page added"),
        pytest.param(("", pages(A=3)), id="the table adopted"),
        pytest.param(('[literal_text]\n"a.svelte" = 0\n', '[literal_text]\n"a.svelte" = "3"\n'), id="a malformed table on both sides"),
        pytest.param((spec_table("ST-01"), ""), id="a spec table held in the base and gone from the head"),
        pytest.param((spec_table("ST-01"), spec_table("ST-01", "ST-02")), id="a spec ID added"),
        pytest.param(("", spec_table("ST-01")), id="a spec table adopted"),
        pytest.param((None, spec_table("ST-01")), id="a spec table beside no base file"),
        pytest.param(("spec_citations = 3\n", ""), id="a malformed spec table in the base"),
        pytest.param(("", '[spec_citations]\nuncited = "ST-01"\n'), id="a malformed spec table in the head"),
        pytest.param(('[file_lines]\n"src/a.py" = 820\n', ""), id="a file table held in the base and gone from the head"),
        pytest.param(('[file_lines]\n"src/a.py" = 820\n', '[file_lines]\n"src/a.py" = 900\n"src/b.py" = 810\n'), id="a file count raised and a file added"),
        pytest.param(("", '[file_lines]\n"src/a.py" = "many"\n'), id="a malformed file table in the head"),
    ],
)
def test_a_retired_table_is_ignored_so_whatever_it_holds_loosens_nothing(baselines):
    """SIZE-14, LITERAL-16, CITE-28: the table is read and ignored, so no change of it, a malformed one included, is a loosening or exit 2."""
    assert printed(judged(CHECKS, CHECKS, baselines, (None, None))) == []


def secret_allowance_scenarios():
    """(base config, head config, expected) of the secret allowance loosenings: the loosenings, the stale declarations
    and whether the verdict is blocked."""
    key, other_hash = secret_allowance(), secret_allowance(hash_digit="b")
    inherited = CHECKS + secret_blocks(key)
    nothing = ([], [], False)
    key_text = f"secret allowance adds api-key in src/app.py{output.SEPARATOR}sha256 aaaaaaaaaaaa"
    other_hash_text = f"secret allowance adds api-key in src/app.py{output.SEPARATOR}sha256 bbbbbbbbbbbb"
    added = ([(key_text, False)], [], True)
    return [
        pytest.param(CHECKS, inherited, added, id="added"),
        pytest.param(CHECKS, CHECKS + secret_inline(key), added, id="added inline"),
        pytest.param(CHECKS + secret_inline(key), inherited, nothing, id="inherited, written another way"),
        pytest.param(
            None, CHECKS + secret_blocks(key, other_hash), ([(key_text, False), (other_hash_text, False)], [], True),
            id="a base without config: adoption",
        ),
        pytest.param(inherited, inherited, nothing, id="inherited"),
        pytest.param(inherited, CHECKS, nothing, id="deleted"),
        pytest.param(inherited, CHECKS + secret_blocks(secret_allowance(reason="reworded")), nothing, id="reason changed"),
        pytest.param(
            inherited, CHECKS + secret_blocks(secret_allowance(rule="token")),
            ([(f"secret allowance adds token in src/app.py{output.SEPARATOR}sha256 aaaaaaaaaaaa", False)], [], True), id="rule changed",
        ),
        pytest.param(
            inherited, CHECKS + secret_blocks(secret_allowance(file="src/other.py")),
            ([(f"secret allowance adds api-key in src/other.py{output.SEPARATOR}sha256 aaaaaaaaaaaa", False)], [], True), id="file changed",
        ),
        pytest.param(inherited, CHECKS + secret_blocks(other_hash), ([(other_hash_text, False)], [], True), id="hash changed"),
        pytest.param(
            inherited, CHECKS + secret_blocks(key, other_hash), ([(other_hash_text, False)], [], True),
            id="a second value added beside an inherited one",
        ),
    ]


@pytest.mark.parametrize(("base_config", "head_config", "expected"), secret_allowance_scenarios())
def test_a_secret_allowance_the_base_lacks_is_a_loosening_that_needs_a_declaration(base_config, head_config, expected):
    """VERDICT-71, VERDICT-72, VERDICT-73: a head (rule, file, secret_sha256) the base lacks is a loosening and, without
    a [[gate.loosened]] entry, undeclared; an inherited or deleted entry and a changed reason loosen nothing; a base
    without config, a changed rule, file or hash makes the entry new, and an inline list reads as blocks do."""
    assert settled(base_config, head_config) == expected


def test_a_declaration_with_the_secret_allowance_text_declares_it_and_stays_red_for_the_door():
    """VERDICT-71: a [[gate.loosened]] entry with that text as `what` binds the loosening, which stays red for the door."""
    text = f"secret allowance adds api-key in src/app.py{output.SEPARATOR}sha256 aaaaaaaaaaaa"
    head = CHECKS + secret_blocks(secret_allowance()) + declaration(text)
    result = judged(CHECKS, head, ("", ""), (None, None))
    assert ([(each.what, each.declaration is not None) for each in result.loosenings], result.stale, result.green) == (
        [(text, True)], (), False,
    )


ID_LINE = f"import contract id {ADAPTER_CONTRACT_ID} "
CARRYING = {"a": adapter_contract(), "b": adapter_split()}


@pytest.mark.parametrize(
    ("base", "head", "expected"),
    [
        (CARRYING, CARRYING, []),
        ({"a": adapter_split(), "b": adapter_split()}, CARRYING, []),
        (CARRYING, {"b": adapter_contract(), "c": adapter_split()}, ['import contract "a" removed']),
        (CARRYING, {"b": adapter_split()}, ['import contract "a" removed']),
        (CARRYING, {"a": {**adapter_contract(), "id": "another"}, "b": adapter_split()}, [ID_LINE + "removed"]),
        (CARRYING, {"a": {"type": "layers", "layers": ["shop.web", "shop.db"]}, "b": adapter_split()},
         ['import contract "a" changes type', ID_LINE + "removed"]),
    ],
    ids=["the id kept", "the id adopted", "the carrier renamed", "the carrier removed", "the id changed",
         "the carrier made another type"],
)
def test_a_carrier_that_loses_the_adapter_id_or_is_gone_gives_the_lines_of_its_own_case(base, head, expected):
    """LOOSE-36, LOOSE-5, LOOSE-7: a carrier that stays without the id is its own line, a gone carrier is LOOSE-7's line only."""
    assert loosened({"pyproject.toml": contracts_toml(base)}, {"pyproject.toml": contracts_toml(head)}) == expected


def test_a_removed_config_is_the_only_line_whatever_the_adapter_id_was():
    """LOOSE-36, LOOSE-8."""
    assert loosened({"pyproject.toml": contracts_toml(CARRYING)}, {"pyproject.toml": "[project]\nname = 'x'\n"}) == [
        "import-linter config in pyproject.toml removed"
    ]


@pytest.mark.parametrize(
    ("baselines", "expected"),
    [
        pytest.param(("", adapter_table({"tests/api": 2})), [], id="a base without the table: adoption"),
        pytest.param((None, adapter_table({"tests/api": 2})), [], id="no base file: adoption of the file"),
        pytest.param((adapter_table({"tests/api": 2}), adapter_table({"tests/api": 2})), [], id="equal"),
        pytest.param((adapter_table({"tests/api": 2, "tests/app": 1}), adapter_table({"tests/api": 1})), [], id="lowered and a directory dropped"),
        pytest.param((adapter_table({"tests/api": 2}), "[adapter_imports]\n"), [], id="the table held and emptied"),
        pytest.param(("", ""), [], id="neither side holds the table"),
        pytest.param((adapter_table({"tests/api": 2}), ""), [], id="the table with counts removed: every count falls to 0"),
        pytest.param(("[adapter_imports]\n", ""), [], id="the empty table removed"),
        pytest.param(
            (adapter_table({"tests/api": 2}), adapter_table({"tests/api": 2, "tests/app": 1})),
            ["    ! adapter import baseline adds tests/app 1"],
            id="a count added where the base table had no entry",
        ),
        pytest.param(
            (jobs(e2e=40) + adapter_table({"tests/api": 1}), jobs(e2e=45) + adapter_table({"tests/api": 2})),
            [f"    ! job limit baseline raises {CI} e2e 40 -> 45", "    ! adapter import baseline raises tests/api 1 -> 2"],
            id="the adapter lines stand after the job lines",
        ),
    ],
)
def test_an_adapter_import_table_loosens_only_by_a_raised_or_added_count(baselines, expected):
    """ADAPTERIMPORT-26, ADAPTERIMPORT-29, BASELINE-8: a missing table holds 0, so its removal is no loosening; a base without the table is an adoption, and the lines stand after the job lines."""
    assert printed(judged(CHECKS, CHECKS, baselines, (None, None))) == expected


@pytest.mark.parametrize(
    ("baselines", "expected"),
    [
        pytest.param(("", twin_table({TEST_A: {"twins": 2}})), [], id="a base without the table: adoption"),
        pytest.param((None, twin_table({TEST_A: {"twins": 2}})), [], id="no base file: adoption of the file"),
        pytest.param((twin_table({TEST_A: {"twins": 2}}), twin_table({TEST_A: {"twins": 2}})), [], id="equal"),
        pytest.param(
            (twin_table({TEST_A: {"twins": 2, "helpers": 1}, TEST_B: {"twins": 1}}), twin_table({TEST_A: {"twins": 1}})),
            [], id="lowered, a kind and a file dropped",
        ),
        pytest.param((twin_table({TEST_A: {"twins": 2}}), "[test_twins]\n"), [], id="the table held and emptied"),
        pytest.param(("", ""), [], id="neither side holds the table"),
        pytest.param(
            (adapter_table({"tests/api": 1}) + twin_table({TEST_A: {"twins": 1}}), adapter_table({"tests/api": 2}) + twin_table({TEST_A: {"twins": 2}})),
            ["    ! adapter import baseline raises tests/api 1 -> 2", f"    ! test twin baseline raises {TEST_A} twins 1 -> 2"],
            id="the twin lines stand after the adapter lines",
        ),
    ],
)
def test_a_test_twin_table_loosens_only_by_a_raised_or_added_count_or_its_removal(baselines, expected):
    """TWIN-22, BASELINE-8: a base without the table is an adoption, and the lines stand last."""
    assert printed(judged(CHECKS, CHECKS, baselines, (None, None))) == expected


@pytest.mark.parametrize(
    ("head", "code", "expected"),
    [
        (twin_table({TEST_NEW: {"twins": 2}}), 0, None),
        (twin_table({TEST_NEW: {"twins": 1}}), 0, None),
        (twin_table({TEST_NEW: {"twins": 3}}), 1, f"test twin baseline raises {TEST_NEW} twins 2 -> 3"),
        (twin_table({TEST_NEW: {"twins": 2, "helpers": 1}}), 1, f"test twin baseline adds {TEST_NEW} helpers 1"),
    ],
    ids=["moved and equal", "moved and lowered", "moved and raised", "moved and a kind added"],
)
def test_a_renamed_test_file_meets_the_test_twin_counts_of_its_predecessor(capsys, pull_request, head, code, expected):
    """TWIN-23, BASELINE-12: git's pairing moves the base counts to the new path, and a raise names the head path."""
    moved_in_head(pull_request, twin_table({TEST_OLD: {"twins": 2}}), head, old=TEST_OLD, new=TEST_NEW)
    actual_code, output = verdict_of(pull_request[0], capsys)
    assert (actual_code, expected is None or expected in output, output.count("\n    ! ")) == (code, True, int(code))
