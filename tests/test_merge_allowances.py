"""The door reads an added `[[root.allow]]` or `[[layout.allow]]` entry through the verdict's one judgement."""

import datetime

import pytest

from tests.support.allowances import EACH_TABLE, FIX, RULED, RULING
from tests.support.coverage_allowances import coverage_allowance
from tests.support.dead_allowances import allowance_config, library_config
from tests.support.merge import GATE_CONFIG, ONE_JOB, SONAR_GREEN, FakeGh, run
from tests.support.verdict_renames import pulled

pytestmark = pytest.mark.integration


def declared_lines(table) -> str:
    return f"    ! {table.what(table.first)} · {RULED}\n        reason: stands apart\n"


def undeclared_lines(table) -> str:
    return f"    ! {table.what(table.second)}\n        {FIX}\n"


@EACH_TABLE
def test_the_door_lands_an_added_entry_with_its_ruling_as_the_verdict_prints_it(table, tmp_path, capsys):
    """VERDICT-76, VERDICT-77, VERDICT-83: a declared entry is landable, shown with its ruling and reason."""
    entry = table.entry(table.first, reason="stands apart", ruling=RULING)
    gh = pulled(tmp_path, None, None, base_config=ONE_JOB, merge_config=ONE_JOB + entry, checks=SONAR_GREEN)
    code, out, _ = run(gh, capsys)
    assert (code, declared_lines(table) in out) == (0, True)


@EACH_TABLE
def test_the_door_stops_at_an_added_entry_without_a_ruling_and_shows_its_fix(table, tmp_path, capsys):
    """VERDICT-77, VERDICT-82, VERDICT-83: the undeclared line stands in the stopped row with the fix beneath it, and nothing is merged, though
    a declared entry stands beside it."""
    entries = table.entry(table.first, reason="stands apart", ruling=RULING) + table.entry(table.second)
    gh = pulled(tmp_path, None, None, base_config=ONE_JOB, merge_config=ONE_JOB + entries, checks=SONAR_GREEN)
    code, out, _ = run(gh, capsys)
    assert (code, undeclared_lines(table) in out, gh.merge_calls) == (1, True, [])


@EACH_TABLE
def test_the_door_reads_a_base_written_before_the_keys_and_finds_no_loosening(table, capsys):
    """VERDICT-79: the pin move that writes `ends` is no loosening at the door, and no pull request file is fetched; the base's
    extra key and multi-line reason are not read."""
    gh = FakeGh(base_config=GATE_CONFIG + table.written_before_the_keys(), merge_config=GATE_CONFIG + table.entry(table.first))
    code, out, _ = run(gh, capsys)
    assert (code, "  ✓ loosenings    none\n" in out) == (0, True)


@EACH_TABLE
def test_the_door_reads_a_file_git_moved_as_the_move_of_its_allow_entry(table, tmp_path, capsys):
    """VERDICT-81: the head entry at the path git moved a declared file to is inherited, so the door finds no loosening."""
    gh = pulled(
        tmp_path, None, None, [(table.first, table.second)],
        base_config=GATE_CONFIG + table.entry(table.first), merge_config=GATE_CONFIG + table.entry(table.second),
    )
    code, out, _ = run(gh, capsys)
    assert (code, "  ✓ loosenings    none\n" in out) == (0, True)


@pytest.mark.parametrize("entry", ["[[root.allow]]\nreason = 'r'\n", "[[layout.allow]]\npath = 'tests/a.py'\n"], ids=["root", "layout"])
def test_the_door_refuses_a_base_entry_without_its_identity_naming_the_base(entry, capsys):
    """VERDICT-79: the refusal sends the fix to the base branch."""
    gh = FakeGh(base_config=ONE_JOB + entry, merge_config=ONE_JOB)
    code, _, err = run(gh, capsys)
    assert (code, "fix it on main first" in err, gh.merge_calls) == (2, True, [])


BASE_REFUSALS = {
    "a root entry without its name": "[[root.allow]]\nreason = 'r'\n",
    "a layout entry without its rule": "[[layout.allow]]\npath = 'tests/a.py'\n",
    "a root allow that is no list": "[root]\nallow = 3\n",
    "a layout allow that is no list": "[layout]\nallow = 3\n",
}


@pytest.mark.parametrize("entry", BASE_REFUSALS.values(), ids=BASE_REFUSALS.keys())
def test_the_door_shows_a_refused_base_without_an_ends_example_and_names_the_base(entry, capsys):
    """VERDICT-79: the base is read by identity, so the refusal shows no `ends` key to write and its step names the base."""
    gh = FakeGh(base_config=ONE_JOB + entry, merge_config=ONE_JOB)
    code, _, err = run(gh, capsys)
    assert (code, "ends" in err, "fix it on main first" in err) == (2, False, True)


def test_the_door_lands_added_dead_and_coverage_entries_with_their_rulings_as_the_verdict_prints_them(tmp_path, capsys):
    """VERDICT-100, VERDICT-102, VERDICT-108: each entry is declared by its own item and date, shown with its reason, and landable."""
    entries = allowance_config() + library_config() + coverage_allowance()
    gh = pulled(tmp_path, None, None, base_config=ONE_JOB, merge_config=ONE_JOB + entries, checks=SONAR_GREEN)
    code, out, _ = run(gh, capsys)
    assert code == 0
    assert (
        "    ! coverage allowance adds ci/coverage.ini at 98.7 until #2481 · #2481 of 2026-12-07\n        reason: the ratchet raises it to 100\n"
    ) in out
    assert "    ! dead allowance adds Order in src/p/orders.py · 2 · #1356 of 2026-12-07\n        reason: the export job\n" in out
    assert "    ! dead library adds p.contract · #1356 of 2026-12-07\n        reason: the storefront imports it\n" in out


def test_the_door_stops_at_a_date_moved_back_and_shows_its_fix(tmp_path, capsys):
    """VERDICT-111: the first of two steps that would loosen by the first ruling is refused, so nothing is merged."""
    gh = pulled(
        tmp_path, None, None, base_config=ONE_JOB + coverage_allowance(),
        merge_config=ONE_JOB + coverage_allowance(date=datetime.date(2026, 11, 1)), checks=SONAR_GREEN,
    )
    code, out, _ = run(gh, capsys)
    lines = (
        "    ! coverage allowance dates ci/coverage.ini back to 2026-11-01\n"
        "        fix: write its date 2026-12-07 back; a new ruling carries a later date\n"
    )
    assert (code, lines in out, gh.merge_calls) == (1, True, [])
