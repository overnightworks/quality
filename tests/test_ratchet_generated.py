"""A file `quality/config.toml` declares generated leaves the size rule and the fix."""

import pytest

from quality.baseline_file import BASELINE_PATH, load_baseline
from quality.config_entries import CONFIG_PATH
from quality.report import FindingEvent
from quality.rules import Rule
from tests.support.check import (
    area_fact,
    area_finding_rows,
    assert_finding_vocabulary,
    assert_row_prints_finding,
    leading_count,
    recorded_entries,
    refusals,
    rows_of,
    rule_findings,
    rule_notes,
)
from tests.support.check import check_output as run
from tests.support.door import FIX_WORDS, door_in
from tests.support.generated_files import MANDATORY_JOB, TYPES_FILE, generated_config
from tests.support.source_code import long_function, typescript_branchy_function, typescript_function

pytestmark = pytest.mark.integration

GATE = f'[gate]\nmandatory_jobs = ["{MANDATORY_JOB}"]\n'
TYPES_FUNCTION_ENTRY = f'[function_lines."{TYPES_FILE}"]\nbig = 70\n'
UNMEASURED_FACT = "[[size.generated]] matches no tracked file in a measured language"
DEBT_FREE_FACT = "[[size.generated]] leaves out no debt"


@pytest.mark.parametrize(
    ("files", "declared", "baseline", "expected"),
    [
        ({TYPES_FILE: typescript_function(70)}, True, "", []),
        ({TYPES_FILE: typescript_function(70)}, False, "", [(f"{TYPES_FILE}:1", FindingEvent.NEW_DEBT)]),
        ({TYPES_FILE: typescript_function(70)}, True, TYPES_FUNCTION_ENTRY, [(TYPES_FILE, FindingEvent.CAN_FALL)]),
        ({"gen/api.py": long_function(70)}, True, "", []),
        ({"gen/api.py": long_function(70)}, False, "", [("gen/api.py:1", FindingEvent.NEW_DEBT)]),
        ({"gen/bundle.ts": typescript_branchy_function(16)}, True, "", []),
        ({"gen/bundle.ts": typescript_branchy_function(16)}, False, "", [("gen/bundle.ts:1", FindingEvent.NEW_DEBT)]),
    ],
    ids=[
        "a declared TypeScript function",
        "the same function undeclared",
        "a declared file past its leftover entry",
        "a declared Python function",
        "undeclared Python function",
        "a declared TypeScript bundle's CCN",
        "undeclared TypeScript bundle's CCN",
    ],
)
def test_a_declared_files_functions_are_not_judged_where_the_same_file_undeclared_is_debt(build_repo, capsys, files, declared, baseline, expected):
    """GENERATED-1, GENERATED-10: functions and the held entry of a declared file are not judged, where the same
    file undeclared is debt; an entry the declared file has grown past can fall and never grew."""
    path = next(iter(files))
    config = GATE + (generated_config(path=path) if declared else "")
    repo = build_repo({**files, CONFIG_PATH: config, BASELINE_PATH: baseline})
    _, output = run(capsys, repo)
    assert [(finding.location, finding.event) for finding in rule_findings(repo, Rule.SIZE)] == expected
    assert [(location, row.event) for location, row in area_finding_rows(output, "debt")] == expected


def test_a_declared_file_without_debt_is_unused_while_its_leftover_entry_can_fall(build_repo, capsys):
    """GENERATED-10, GENERATED-12: a declaration whose file holds no debt is `unused` even where an entry is left under
    its path, and that entry can fall."""
    repo = build_repo({TYPES_FILE: typescript_function(59), CONFIG_PATH: GATE + generated_config(), BASELINE_PATH: TYPES_FUNCTION_ENTRY})
    _, output = run(capsys, repo)
    expected = [(TYPES_FILE, FindingEvent.UNUSED), (TYPES_FILE, FindingEvent.CAN_FALL)]
    assert [(finding.location, finding.event) for finding in rule_findings(repo, Rule.SIZE)] == expected
    assert [(location, row.event) for location, row in area_finding_rows(output, "debt")] == expected


@pytest.mark.parametrize("declared", [True, False], ids=["declared", "undeclared"])
def test_the_not_recorded_count_leaves_a_declared_file_out(build_repo, capsys, declared):
    """GENERATED-2, GENERATED-3, SIZE-6: without a baseline the not-recorded count leaves a declared file out and equals
    the entries a first fix records."""
    config = GATE + (generated_config() if declared else "")
    repo = build_repo({TYPES_FILE: typescript_function(70), CONFIG_PATH: config})
    _, output = run(capsys, repo)
    assert leading_count(area_fact(output, "debt")) == recorded_entries(repo) == (0 if declared else 1)


@pytest.mark.parametrize("baseline", [{BASELINE_PATH: ""}, {}], ids=["with a baseline", "without a baseline"])
@pytest.mark.parametrize(
    ("files", "arrange", "fact"),
    [
        ({"src/a.py": "use(1)\n"}, None, UNMEASURED_FACT),
        ({"src/a.py": "use(1)\n", TYPES_FILE.replace(".ts", ".txt"): "text\n"}, "tracked, a text file", UNMEASURED_FACT),
        ({"src/a.py": "use(1)\n", TYPES_FILE.replace(".ts", ".tsx"): "export {};\n"}, "tracked, a tsx file", UNMEASURED_FACT),
        ({"src/a.py": "use(1)\n", TYPES_FILE: "export {};\n"}, "deleted from disk", UNMEASURED_FACT),
        ({"src/a.py": "use(1)\n", TYPES_FILE: "export {};\n"}, "tracked, no function", DEBT_FREE_FACT),
        ({"src/a.py": "use(1)\n", "gen/api.py": long_function(59)}, "tracked, Python under the thresholds", DEBT_FREE_FACT),
        ({"src/a.py": "use(1)\n", TYPES_FILE: typescript_function(59)}, "tracked, TypeScript under the length threshold", DEBT_FREE_FACT),
        ({"src/a.py": "use(1)\n", "gen/bundle.ts": typescript_branchy_function(15)}, "tracked, TypeScript at the CCN limit", DEBT_FREE_FACT),
    ],
    ids=[
        "absent",
        "tracked in no measured language",
        "tracked tsx",
        "deleted from disk",
        "a file without a function",
        "a Python file without debt",
        "a TypeScript file without a long function",
        "a TypeScript file without a branchy function",
    ],
)
def test_a_declaration_that_leaves_no_debt_out_is_one_size_finding_with_the_delete_fix(build_repo, capsys, files, arrange, fact, baseline):
    """GENERATED-9, GENERATED-12, ROW-7, ROW-14: a declaration whose path holds no tracked file in a measured language (a
    `.tsx` file included, which the size rule does not read), or a file without debt, is one `unused` finding on that
    path, with and without a baseline, and deleting the entry clears it."""
    declared = next((path for path in files if path != "src/a.py" and arrange.startswith("tracked")), TYPES_FILE)
    repo = build_repo({**files, CONFIG_PATH: GATE + generated_config(path=declared), **baseline})
    if arrange == "deleted from disk":
        (repo / TYPES_FILE).unlink()
    code, output = run(capsys, repo)
    (finding,) = rule_findings(repo, Rule.SIZE)
    assert (code, finding.location, finding.event, finding.fact) == (1, declared, FindingEvent.UNUSED, fact), output
    assert_finding_vocabulary(finding)
    (row,) = rows_of(output, finding)
    assert_row_prints_finding(row, finding)
    (repo / CONFIG_PATH).write_text(GATE, encoding="utf-8")
    assert rule_findings(repo, Rule.SIZE) == []


def test_a_declared_python_file_python_cannot_parse_leaves_the_size_rule_judgeable_but_not_the_fix(build_repo, capsys):
    """GENERATED-4, GENERATED-11, SIZE-10: a declared Python file Python cannot parse leaves the size rule with no
    finding and no refusal, but the fix refuses it, exit 2, and writes nothing."""
    seeded = '[clones."src/a.py"]\nlong_one = [["src/b.py", "long_one"]]\n'
    repo = build_repo({"gen/api.py": "def broken(:\n", CONFIG_PATH: GATE + generated_config(path="gen/api.py"), BASELINE_PATH: seeded})
    seeded_bytes = (repo / BASELINE_PATH).read_bytes()
    _, output = run(capsys, repo)
    assert rule_findings(repo, Rule.SIZE) == []
    assert area_finding_rows(output, "debt") == []
    assert Rule.SIZE not in refusals(repo)
    capsys.readouterr()
    assert door_in(repo, *FIX_WORDS) == 2
    assert "  ✗ debt          not checked    gen/api.py is not valid Python" in capsys.readouterr().out
    assert (repo / BASELINE_PATH).read_bytes() == seeded_bytes


@pytest.mark.parametrize(
    ("path", "source"),
    [("gen/api.py", b"def broken(:\n"), (TYPES_FILE, b"\xff\xfe")],
    ids=["Python cannot parse", "a script that is not UTF-8"],
)
def test_a_declared_file_that_cannot_be_read_is_neither_a_note_nor_a_finding_without_a_baseline(build_repo, path, source):
    """GENERATED-4, GENERATED-12: whether a declared file that cannot be read holds debt is unknown, so without a
    baseline no note names it and no finding asks for its entry to be deleted."""
    repo = build_repo({path: "", CONFIG_PATH: GATE + generated_config(path=path)})
    (repo / path).write_bytes(source)
    assert (rule_notes(repo, Rule.SIZE), rule_findings(repo, Rule.SIZE)) == ([], [])


def test_a_fix_drops_the_entry_of_a_declared_file(build_repo, capsys):
    """GENERATED-3, GENERATED-10: the fix leaves a declared file out of its measurement and drops the entries held under
    its path."""
    files = {TYPES_FILE: typescript_function(70), "gen/api.py": long_function(70), CONFIG_PATH: GATE + generated_config(path="gen/api.py") + generated_config(path=TYPES_FILE)}
    repo = build_repo({**files, BASELINE_PATH: TYPES_FUNCTION_ENTRY})
    assert door_in(repo, *FIX_WORDS) == 0
    capsys.readouterr()
    assert load_baseline((repo / BASELINE_PATH).read_text()).size == {}
