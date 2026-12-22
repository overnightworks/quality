"""The languages the size rule measures, the area a file belongs to and what it reports of a script file."""

import pytest

from quality.baseline_file import BASELINE_PATH, Metric
from quality.ratchet import Area, Language, area_of, language_lines, measure
from quality.report import FindingEvent, NoteEvent
from quality.rules import Rule
from tests.support.check import check_output as run
from tests.support.check import refusal_row, rule_findings, rule_notes
from tests.support.door import FIX_WORDS, door_in
from tests.support.git_repositories import build_repo_with_source
from tests.support.source_code import long_file, minified_bundle, typescript_file, typescript_function

EMPTY_BASELINE = ""

MIXED_TREE = {
    "src/app.py": long_file(100),
    "src/frontend/src/lib/api/types.ts": typescript_file(50),
    "src/frontend/src/Card.svelte": typescript_file(20),
    "src/frontend/src/legacy.js": typescript_file(5),
    "scripts/deploy_app.sh": "# Deploys the app.\n" + "echo hi\n" * 399,
    "src/frontend/src/app.css": "a { color: red; }\n" * 400,
    "src/frontend/src/Page.tsx": typescript_file(500),
}


@pytest.mark.parametrize(
    ("files", "languages"),
    [
        ({"src/a.py": long_file(3)}, [Language.PYTHON]),
        (MIXED_TREE, [Language.PYTHON, Language.TYPESCRIPT, Language.SVELTE, Language.JAVASCRIPT]),
        ({"src/a.svelte": long_file(5), "src/b.js": long_file(5), "src/c.vue": long_file(5)}, [Language.JAVASCRIPT, Language.SVELTE, Language.VUE]),
        ({"src/a.py": long_file(3), "src/dist/index.js": minified_bundle()}, [Language.PYTHON, Language.JAVASCRIPT]),
    ],
    ids=[
        "a Python-only tree names Python",
        "a mixed tree lists its languages largest first, shell, stylesheets and lines-only suffixes absent",
        "equal lines are ordered by name",
        "a minified bundle's language is listed",
    ],
)
def test_the_measured_languages_are_listed_largest_first_and_by_name_on_a_tie(files, languages):
    """FLEET-77, FLEET-81, SIZE-1: the report's reading of a tree names each measured language, largest first, ties by
    name; a stylesheet and a `.tsx` file are no part of it."""
    assert list(language_lines(measure({path: text.encode() for path, text in files.items()}))) == languages


@pytest.mark.parametrize(
    ("path", "area"),
    [
        ("src/a.test.ts", Area.TESTS),
        pytest.param("src/a.test-d.ts", Area.TESTS, id="test-d"),
        pytest.param("src/a.spec-d.ts", Area.TESTS, id="spec-d"),
        ("e2e/login.spec.ts", Area.TESTS),
        ("src/decision.svelte.test.ts", Area.TESTS),
        ("src/__tests__/x.ts", Area.TESTS),
        ("tests/Harness.svelte", Area.TESTS),
        ("frontend/e2e/helpers.ts", Area.PRODUCTION),
        ("src/lib/test-utils/x.ts", Area.PRODUCTION),
        ("src/test_x.ts", Area.PRODUCTION),
        ("src/Card.test.svelte", Area.PRODUCTION),
        ("src/__tests__/Card.svelte", Area.PRODUCTION),
    ],
)
def test_the_name_rule_of_a_typescript_or_javascript_file_is_the_runners_defaults(path, area):
    """FLEET-83: `*.test.*`, `*.spec.*` and `__tests__/` for TS and JS; Svelte and Vue by directory only."""
    assert area_of(f"src/{path}") is area


def reading(suffix: str, code: str) -> list[tuple[str, int, int, int]]:
    """Each function as the size rule keys it: symbol, first line, lines and CCN, in source order."""
    measurements = measure({f"src/file{suffix}": code.encode()}).measurements
    lengths = {key.symbol: measured for key, measured in measurements.items() if key.metric is Metric.FUNCTION_LINES}
    complexities = {key.symbol: measured.value for key, measured in measurements.items() if key.metric is Metric.CCN}
    return [(symbol, measured.line, measured.value, complexities[symbol]) for symbol, measured in lengths.items()]


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        pytest.param(
            "export function mount<P>(c: C<P>, p: P): R;\nexport function mount(c: C): R;\nexport function mount(c: C, p?: unknown): R {\n  return go(c, p);\n}\n",
            [("mount", 1, 1, 1), ("mount#2", 2, 1, 1), ("mount#3", 3, 3, 1)],
            id="each overload signature reads as a function of its own",
        ),
        pytest.param(
            "class A {\n  render() {\n    return 1;\n  }\n}\nclass B {\n  render() {\n    return 2;\n  }\n}\n",
            [("render", 2, 3, 1), ("render#2", 7, 3, 1)],
            id="the same method name in two classes is numbered without its class",
        ),
        pytest.param(
            "function f() {\n  return 1;\n}\nconst o = { f() { return 2; } };\nfunction f2() {\n  return 3;\n}\nfunction f() {\n  return 4;\n}\n",
            [("f", 1, 3, 1), ("f#2", 4, 1, 1), ("f2", 5, 3, 1), ("f#3", 8, 3, 1)],
            id="a repeated name is numbered in source order whatever lizard lists first",
        ),
    ],
)
def test_a_repeated_function_name_of_a_typescript_file_is_keyed_by_its_number_in_source_order(code, expected):
    assert reading(".ts", code) == expected


@pytest.mark.integration
@pytest.mark.parametrize(
    "path", ["src/api.tsx", "src/api.jsx", "src/api.mts", "src/api.cts", "src/api.cjs", "src/app.css"]
)
def test_a_file_of_a_suffix_whose_functions_are_not_read_is_not_measured(build_repo, capsys, path):
    """SIZE-1, SIZE-4: a 120-line function in a file of a suffix whose functions are not read is no finding and no note,
    and so is a stylesheet: the size rule does not measure such a file."""
    repo = build_repo({"src/a.py": "use(1)\n", path: typescript_function(120), BASELINE_PATH: EMPTY_BASELINE})
    code, output = run(capsys, repo)
    assert (code, rule_notes(repo, Rule.SIZE), rule_findings(repo, Rule.SIZE)) == (0, [], []), output


@pytest.mark.integration
@pytest.mark.parametrize("suffix", ["ts", "js", "mjs", "svelte", "vue"])
def test_a_function_of_120_lines_in_a_measured_script_suffix_is_new_debt_at_its_own_line(build_repo, capsys, suffix):
    """SIZE-4: against a baseline the 120-line function of a script file is new debt at the line the file has it."""
    path = f"src/api.{suffix}"
    source = typescript_function(120)
    repo = build_repo({"src/a.py": "use(1)\n", path: f"<script lang=\"ts\">\n{source}</script>\n" if suffix in {"svelte", "vue"} else source, BASELINE_PATH: EMPTY_BASELINE})
    code, output = run(capsys, repo)
    (finding,) = rule_findings(repo, Rule.SIZE)
    assert (code, finding.path, finding.event, finding.line, "function big has 120 lines" in finding.fact) == (
        1,
        path,
        FindingEvent.NEW_DEBT,
        2 if suffix in {"svelte", "vue"} else 1,
        True,
    ), output


NESTED = "(" * 5_000 + "1" + ")" * 5_000
UNREADABLE_SCRIPTS = pytest.mark.parametrize(
    ("name", "source", "reason"),
    [
        ("src/api.ts", b"export const a = '\xe9';\n", "not UTF-8"),
        ("src/api.ts", f"export function f() {{\n  return {NESTED};\n}}\n".encode(), "nested too deeply to read"),
        ("src/api.js", f"function f() {{\n  return {NESTED};\n}}\n".encode(), "nested too deeply to read"),
        ("src/Page.vue", f"<script>\nfunction f() {{\n  return {NESTED};\n}}\n</script>\n".encode(), "nested too deeply to read"),
        ("src/Page.svelte", f"<script>\nfunction f() {{\n  return {NESTED};\n}}\n</script>\n".encode(), "nested too deeply to read"),
    ],
    ids=["not-utf-8", "typescript-nested", "javascript-nested", "vue-nested", "svelte-nested"],
)


@pytest.mark.integration
@UNREADABLE_SCRIPTS
def test_without_a_baseline_the_size_rule_notes_an_unreadable_script_file(build_repo, capsys, name, source, reason):
    """SIZE-9: with no baseline a script file that is not UTF-8 or nested too deeply to read is a note naming the
    reason; the verdict is unchanged."""
    repo = build_repo_with_source(build_repo, {"src/ok.py": "use(1)\n"}, name, source)
    code, output = run(capsys, repo)
    (note,) = rule_notes(repo, Rule.SIZE)
    assert (code, note.path, note.event, note.fact) == (0, name, NoteEvent.NOT_MEASURED, reason), output


@pytest.mark.integration
@UNREADABLE_SCRIPTS
def test_against_a_baseline_an_unreadable_script_file_is_unparsable(build_repo, capsys, name, source, reason):
    """SIZE-10: with a baseline such a file makes the debt row `✗ not checked`, naming it, exit 2."""
    repo = build_repo_with_source(build_repo, {BASELINE_PATH: EMPTY_BASELINE}, name, source)
    code, output = run(capsys, repo)
    assert code == 2
    assert f"{refusal_row('debt')}{name} is {reason}" in output


@pytest.mark.integration
@UNREADABLE_SCRIPTS
def test_a_fix_refuses_an_unreadable_script_file_and_writes_nothing(build_repo, capsys, name, source, reason):
    """SIZE-11: a fix refuses such a file with `✗ not fixed`, exit 2, writing no baseline."""
    repo = build_repo_with_source(build_repo, {}, name, source)
    assert door_in(repo, *FIX_WORDS) == 2
    assert f"{refusal_row('debt', 'not fixed')}{name} is {reason}" in capsys.readouterr().out
    assert not (repo / BASELINE_PATH).exists()
