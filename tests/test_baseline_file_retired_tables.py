"""The `[file_lines]`, `[literal_text]` and `[spec_citations]` tables of earlier releases in the ceiling file: each is read
and ignored, and `--fix` rewrites it away."""

import pytest

from quality.baseline_file import BASELINE_PATH, load_baseline, render_baseline
from tests.support.baselines import EMPTY_CLONES_TABLE, rendered, spec_table
from tests.support.door import CHECK_WORD, FIX_WORDS, both, digest, door_in, fixed
from tests.support.git_repositories import put
from tests.support.source_code import long_function
from tests.support.specs import spec_with

pytestmark = pytest.mark.integration

COVERED = {
    "pyproject.toml": '[project]\nname = "app"\nversion = "0.1"\ndependencies = ["overnightworks-design[catalogs]>=1"]\n'
}
PAGE = "frontend/src/lib/A.svelte"
CLONES = "[clones]\n"
TABLES = {
    "file_lines, an empty table": "[file_lines]\n",
    "file_lines, a populated table": '[file_lines]\n"src/a.py" = 820\n',
    "file_lines, a count of zero": '[file_lines]\n"src/a.py" = 0\n',
    "file_lines, a count that is a string": '[file_lines]\n"src/a.py" = "many"\n',
    "file_lines, a table that is none": "file_lines = 3\n",
    "literal_text, an empty table": "[literal_text]\n",
    "literal_text, a populated table": f'[literal_text]\n"{PAGE}" = 3\n',
    "literal_text, a count of zero": f'[literal_text]\n"{PAGE}" = 0\n',
    "literal_text, a count that is a string": f'[literal_text]\n"{PAGE}" = "3"\n',
    "literal_text, a table that is none": "literal_text = 3\n",
    "spec_citations, an empty table": "[spec_citations]\n",
    "spec_citations, a list of IDs": spec_table("X-1", "X-2"),
    "spec_citations, a list that is a string": '[spec_citations]\nuncited = "X-1"\n',
    "spec_citations, a number in the list": "[spec_citations]\nuncited = [1]\n",
    "spec_citations, another key": "[spec_citations]\nother = []\n",
    "spec_citations, a table that is none": "spec_citations = 3\n",
}


@pytest.mark.parametrize("table", TABLES.values(), ids=TABLES.keys())
def test_a_retired_table_loads_as_no_table_whatever_it_holds(table):
    """SIZE-14, LITERAL-16, CITE-28: the table is read and ignored, malformed or not, and the baseline renders without it."""
    assert (load_baseline(table), render_baseline(load_baseline(table))) == (load_baseline(""), render_baseline(load_baseline("")))


@pytest.mark.parametrize("table", TABLES.values(), ids=TABLES.keys())
def test_a_run_over_a_ceiling_file_holding_the_table_judges_as_without_it(build_repo, capsys, table):
    """SIZE-14, LITERAL-16, CITE-28: the table is no exit 2 and no finding, and the debt verdict is the one of the file without it."""
    held = door_in(build_repo({**COVERED, BASELINE_PATH: table + CLONES}), CHECK_WORD, "debt")
    capsys.readouterr()
    plain = door_in(build_repo({**COVERED, BASELINE_PATH: CLONES}), CHECK_WORD, "debt")
    assert (held, plain) == (0, 0)


@pytest.mark.parametrize("table", TABLES.values(), ids=TABLES.keys())
def test_the_fix_rewrites_the_ceiling_file_without_the_table_and_a_second_fix_changes_nothing(build_repo, capsys, table):
    """SIZE-14, SIZE-15, LITERAL-16, CITE-29, FIX-16: `--fix` writes the file as it renders without the table; the same command again leaves it."""
    repo = build_repo({**COVERED, BASELINE_PATH: table + CLONES})
    assert door_in(repo, *FIX_WORDS) == 0
    first = (repo / BASELINE_PATH).read_text()
    out = capsys.readouterr().out
    assert door_in(repo, *FIX_WORDS) == 0
    assert (first, "rewritten" in out, (repo / BASELINE_PATH).read_text()) == (rendered(CLONES), True, first)
    assert not any(name in first for name in ("file_lines", "literal_text", "spec_citations"))


def test_a_stored_file_entry_for_a_file_of_any_length_is_dropped_by_the_fix_and_no_finding(build_repo, capsys):
    """SIZE-14, SIZE-15, FIX-16: a caller's `[file_lines]` entry, over its file's length or under it, is no refusal and no finding;
    the dry run says `to rewrite` and the fix drops it."""
    repo = build_repo({"src/a.py": "use(1)\n" * 900, BASELINE_PATH: '[file_lines]\n"src/a.py" = 850\n\n' + CLONES})
    assert door_in(repo, CHECK_WORD, "debt") == 0
    capsys.readouterr()
    before = digest(repo)
    code, planned, _ = fixed(capsys, repo, *FIX_WORDS, "--dry-run")
    assert (code, digest(repo), "to rewrite" in planned) == (1, before, True)
    code, done, _ = fixed(capsys, repo, *FIX_WORDS)
    assert (code, (repo / BASELINE_PATH).read_text(), "rewritten" in done) == (0, rendered(CLONES), True)
    assert door_in(repo, CHECK_WORD, "debt") == 0


HELD = EMPTY_CLONES_TABLE + "\n[test_twins]\n"
UNCITED_IDS = spec_with("- X-1: a.", "- X-2: b.")


def test_a_first_fix_records_no_spec_table_and_the_findings_stay(build_repo, capsys):
    """CITE-8, CITE-29: no `[spec_citations]` table is written and no row counts uncited IDs."""
    repo = build_repo({"src/old.py": long_function(70), **UNCITED_IDS})
    planned, done = both(capsys, repo)
    assert (done[0], planned[0]) == (1, 1)
    assert "spec_citations" not in (repo / BASELINE_PATH).read_text()
    assert ("ceiling recorded" in done[1], "spec IDs" in done[1], "spec ID X-2 is cited by no test" in done[1]) == (True, False, True)


def test_the_fix_rewrites_a_table_holding_ids_away_and_its_ids_stay_uncited(build_repo, capsys):
    """CITE-29: the dry run says `to rewrite` and changes nothing, the fix says `rewritten`."""
    repo = build_repo({**UNCITED_IDS, BASELINE_PATH: HELD + spec_table("X-1", "X-2")})
    before = digest(repo)
    code, planned, _ = fixed(capsys, repo, *FIX_WORDS, "--dry-run")
    assert (code, digest(repo), "to rewrite" in planned) == (1, before, True)
    code, done, _ = fixed(capsys, repo, *FIX_WORDS)
    assert (code, (repo / BASELINE_PATH).read_text(), "rewritten" in done, "spec ID X-1 is cited by no test" in done) == (
        1, rendered(HELD), True, True
    )
    assert "spec_citations" not in (repo / BASELINE_PATH).read_text()


def test_a_table_git_held_is_no_refusal_for_the_fix(build_repo, capsys):
    """CITE-28: the table no longer records, so its loss is no loss and the fix refuses nothing."""
    repo = build_repo({**UNCITED_IDS, BASELINE_PATH: HELD + spec_table("X-1")})
    put(repo / BASELINE_PATH, rendered(HELD))
    code, out, _ = fixed(capsys, repo, *FIX_WORDS)
    assert (code, "lost its [spec_citations] table" in out) == (1, False)


def test_an_unread_markdown_file_stops_the_rule_and_not_the_fix(build_repo, capsys):
    """CITE-9, CITE-29: the fix writes its other tables, and the rule alone cannot judge."""
    repo = build_repo({**UNCITED_IDS, "docs/x.md": "", BASELINE_PATH: HELD + spec_table("X-1")})
    put(repo / "docs/x.md", b"\xff")
    code, out, _ = fixed(capsys, repo, *FIX_WORDS)
    assert (code, "docs/x.md" in out, (repo / BASELINE_PATH).read_text()) == (2, True, rendered(HELD))
