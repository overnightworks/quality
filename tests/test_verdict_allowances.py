"""An added `[[root.allow]]` or `[[layout.allow]]` entry is a loosening the verdict judges: the one judgement of both tables."""

import datetime
from collections.abc import Callable
from dataclasses import dataclass

import pytest

from quality.config_allowances import ConfigSide
from quality.ratchet import NO_RENAMES, Renames
from quality.sides import UnusableConfig, read_base, side_of
from quality.verdict import judge, loosening_lines
from tests.support import advisories
from tests.support.allowances import EACH_TABLE, FIX, RULED, RULING, TABLES, Table
from tests.support.config_refusals import SONAR_ALLOW
from tests.support.coverage_allowances import coverage_allowance
from tests.support.dead_allowances import LATER_RULING, RULED_ON, allowance_config, library_config
from tests.support.git_repositories import head_commit
from tests.support.layout import declaring, root_declaring
from tests.support.verdict import declaration, gate_config, job

pytestmark = pytest.mark.integration

CHECKS = gate_config("checks")


def judged(base: str | None, head: str, renames: Renames = NO_RENAMES):
    """What the verdict prints under its loosenings row as `(text, lines below it)`, its unmatched declarations' `what`s
    and whether it is blocked and green; a base of None is a base without quality/config.toml."""
    result = judge(
        side_of(head, None, "the head", side=ConfigSide.HEAD),
        side_of(base, None, "the base", side=ConfigSide.BASE),
        [job()], {}, 1, renames,
    )
    printed = tuple((line.text, line.below) for line in loosening_lines(result))
    return printed, tuple(stale.what for stale in result.stale), result.blocked, result.green


def green():
    return (), (), False, True


def declared(table: Table, name: str, ends: str = "#2"):
    """The only line is the entry's, declared by its own ruling: red, and only the door lands it."""
    return (((f"{table.what(name, ends)} · {RULED}", ("reason: stands apart",)),), (), False, False)


def undeclared(table: Table, *names: str):
    """Each line is the entry's, with the fix for the missing ruling beneath it: red, and nothing lands it."""
    return (tuple((table.what(name), (FIX,)) for name in names), (), True, False)


@EACH_TABLE
@pytest.mark.parametrize("ruled", [True, False], ids=["with its ruling", "without a ruling"])
def test_an_added_entry_is_red_declared_by_its_ruling_or_undeclared_with_a_fix(table, ruled):
    """VERDICT-76, VERDICT-77, VERDICT-82, VERDICT-83: a head entry whose identity the base lacks prints its line, declared with
    its own item and date and its reason beneath, or undeclared with the fix beneath."""
    entry = table.entry(table.first, reason="stands apart", ruling=RULING if ruled else None)
    expected = declared(table, table.first) if ruled else undeclared(table, table.first)
    assert judged(CHECKS, CHECKS + entry) == expected


CHANGES = {
    "inherited": lambda table: (table.entry(table.first), table.entry(table.first), green()),
    "a pin move that writes ends": lambda table: (table.entry(table.first, ends=None), table.entry(table.first), green()),
    "a changed reason": lambda table: (table.entry(table.first), table.entry(table.first, reason="reworded"), green()),
    "a changed ends": lambda table: (table.entry(table.first), table.entry(table.first, ends="#3"), green()),
    "a ruling written": lambda table: (table.entry(table.first), table.entry(table.first, ruling=RULING), green()),
    "a changed ruling": lambda table: (
        table.entry(table.first, ruling=("#8", datetime.date(2026, 11, 1))), table.entry(table.first, ruling=RULING), green()
    ),
    "a deleted entry": lambda table: (table.entry(table.first), "", green()),
    "a second entry added": lambda table: (
        table.entry(table.first), table.entry(table.first) + table.entry(table.second), undeclared(table, table.second)
    ),
}


@EACH_TABLE
@pytest.mark.parametrize("change", CHANGES.values(), ids=CHANGES.keys())
def test_only_an_identity_the_base_lacks_loosens(table, change):
    """VERDICT-76, VERDICT-78: an inherited entry, a pin move, a changed reason, ends or ruling and a deletion loosen
    nothing."""
    base, head, expected = change(table)
    assert judged(CHECKS + base, CHECKS + head) == expected


BASES_READ_BY_IDENTITY = {
    "written before the keys": Table.written_before_the_keys,
    "declaring one identity twice": lambda table: table.entry(table.first) * 2,
}


@EACH_TABLE
@pytest.mark.parametrize("base", BASES_READ_BY_IDENTITY.values(), ids=BASES_READ_BY_IDENTITY.keys())
def test_the_base_commit_is_read_by_identity_only(table, base, build_repo):
    """VERDICT-79: the verdict's own base reader, `sides.read_base`, reads only each entry's identity, so a base this
    release's head reading refuses is read, and the pull request that repairs it is green."""
    repo = build_repo({"quality/config.toml": CHECKS + base(table)})
    head = side_of(CHECKS + table.entry(table.first), None, "the head", side=ConfigSide.HEAD)
    result = judge(head, read_base(repo, head_commit(repo)), [job()], {}, 1, NO_RENAMES)
    assert (result.blocked, result.green) == (False, True)


def test_a_layout_entry_for_another_rule_of_the_same_path_is_an_add():
    """SUFFIX-20, VERDICT-78: the identity of a layout entry is its rule and its path."""
    table = TABLES["layout"]
    other_rule = declaring(table.first, rule="script-name")
    expected = ((("layout allowance adds tests/a.py for test-layout until #2", (FIX,)),), (), True, False)
    assert judged(CHECKS + other_rule, CHECKS + other_rule + table.entry(table.first)) == expected


@EACH_TABLE
def test_an_adoption_adds_every_entry(table):
    """VERDICT-76: a base without quality/config.toml holds no entry."""
    head = CHECKS + table.entry(table.first) + table.entry(table.second)
    assert judged(None, head) == undeclared(table, table.first, table.second)


@EACH_TABLE
def test_a_run_without_a_base_judges_no_entry(table):
    """VERDICT-61: a push judges no loosening."""
    head = side_of(CHECKS + table.entry(table.first), None, "the head", side=ConfigSide.HEAD)
    assert judge(head, None, [job()], {}, 1, NO_RENAMES).green


@EACH_TABLE
def test_a_gate_loosened_entry_with_the_printed_text_matches_nothing(table):
    """VERDICT-80: an added entry declares itself, so a [[gate.loosened]] entry naming its line binds nothing and is red."""
    what = table.what(table.first)
    head = CHECKS + declaration(what) + table.entry(table.first)
    assert judged(CHECKS, head) == ((((what, (FIX,)),), (what,), True, False))


@EACH_TABLE
def test_a_file_git_renamed_moves_its_entry(table):
    """VERDICT-81: the head entry at the new path is inherited, whichever table holds it."""
    renames = Renames({table.first: table.second}, frozenset({table.second}))
    assert judged(CHECKS + table.entry(table.first), CHECKS + table.entry(table.second), renames) == green()


@EACH_TABLE
def test_an_entry_the_base_holds_at_a_rename_target_stays_inherited(table):
    """VERDICT-78: an inherited entry is never a loosening, whether or not git lists a rename onto its path."""
    renames = Renames({table.first: table.second}, frozenset({table.second}))
    both = CHECKS + table.entry(table.second)
    assert judged(both, both, renames) == green()


@EACH_TABLE
def test_a_head_that_still_declares_the_old_name_adds_the_new_one(table):
    """VERDICT-81: the entry moves rather than being copied."""
    renames = Renames({table.first: table.second}, frozenset({table.second}))
    head = CHECKS + table.entry(table.first) + table.entry(table.second)
    assert judged(CHECKS + table.entry(table.first), head, renames) == undeclared(table, table.second)


ADDED = "dead allowance adds Order in src/p/orders.py · 2 · #1356 of 2026-12-07"
LIBRARY_ADDED = "dead library adds p.contract · #1356 of 2026-12-07"
LATER_DATE_FIX = "fix: write the operator's ruling for the {change} on the entry in quality/config.toml, its item and a date after {date}"
COVERAGE_ADDS = "coverage allowance adds ci/coverage.ini at 98.7 until #2481"
LOOSENS_NOTHING = {
    "a lower count": (allowance_config(), allowance_config(count=1)),
    "a changed reached_by": (allowance_config(), allowance_config(reached_by="the nightly job")),
    "a changed item and date": (allowance_config(), allowance_config(item="#9", date=LATER_RULING)),
    "a deleted allowance": (allowance_config(), ""),
    "a changed library reason": (library_config(), library_config(reason="reworded")),
    "a changed library item and date": (library_config(), library_config(item="#9", date=LATER_RULING)),
    "a deleted library": (library_config(), ""),
    "a higher floor": (coverage_allowance(), coverage_allowance(floor=99.1)),
    "the same floor written otherwise": (coverage_allowance(), coverage_allowance().replace("floor = 98.7", "floor = 98.70")),
    "a changed ends and reason": (coverage_allowance(), coverage_allowance(ends="#9", reason="reworded")),
    "a changed item and date of a coverage entry": (coverage_allowance(), coverage_allowance(item="#9", date=LATER_RULING)),
    "a deleted coverage entry": (coverage_allowance(), ""),
}


def test_an_added_dead_allowance_and_library_are_declared_by_their_own_ruling():
    """VERDICT-100, VERDICT-102: an entry the base lacks prints its line with its own item and date, its reason beneath."""
    assert judged(CHECKS, CHECKS + allowance_config() + library_config()) == (
        ((f"{ADDED}", ("reason: the export job",)), (LIBRARY_ADDED, ("reason: the storefront imports it",))), (), False, False,
    )


@pytest.mark.parametrize("adopting", [False, True], ids=["beside a base config", "a base without a config"])
def test_an_added_coverage_allowance_is_declared_by_its_own_ruling_alone(adopting):
    """VERDICT-108, VERDICT-67, VERDICT-66: an entry the base lacks, or a base without a config, prints its line with its own item and
    date, and a `[[gate.loosened]]` entry of the same text matches nothing and is red."""
    head = CHECKS + coverage_allowance() + declaration(COVERAGE_ADDS)
    printed, stale, blocked, green_ = judged(None if adopting else CHECKS, head)
    assert printed == ((f"{COVERAGE_ADDS} · #2481 of 2026-12-07", ("reason: the ratchet raises it to 100",)),)
    assert (stale, blocked, green_) == ((COVERAGE_ADDS,), True, False)


@dataclass(frozen=True)
class Dated:
    """One kind of allowance whose date the comparison holds: its entry and the ruling written on it, how the date's
    line names it, and a looser and a stricter value of the key that bounds it, with the looser value's line."""

    entry: Callable[..., str]
    ruled_on: datetime.date
    named: str
    looser: dict[str, object]
    stricter: dict[str, object]
    looser_line: str
    change: str
    item: str
    reason: str


DATED = {
    "advisory": Dated(
        advisories.allowance_config, datetime.date(2026, 10, 21),
        "advisory allowance dates GHSA-462x-pgg6-55fp in speech/providers/qwen/uv.lock",
        {"until": datetime.date(2027, 7, 31)}, {"until": datetime.date(2026, 12, 31)},
        "advisory allowance extends GHSA-462x-pgg6-55fp in speech/providers/qwen/uv.lock to 2027-07-31", "later until",
        "overnightworks/agent-presentator#371", "gradio caps pillow<13; no image input",
    ),
    "sonar": Dated(
        SONAR_ALLOW.entry, datetime.date(2026, 11, 11), "sonar allowance dates python:S4790 in src/a.py",
        {"until": datetime.date(3000, 12, 31)}, {"until": datetime.date(2999, 1, 31)},
        "sonar allowance extends python:S4790 in src/a.py to 3000-12-31", "later until", "#1", "ruled",
    ),
    "coverage": Dated(
        coverage_allowance, RULED_ON, "coverage allowance dates ci/coverage.ini", {"floor": 98.5}, {"floor": 99.1},
        "coverage allowance lowers ci/coverage.ini to 98.5", "lower floor", "#2481", "the ratchet raises it to 100",
    ),
    "dead": Dated(
        allowance_config, RULED_ON, "dead allowance dates Order in src/p/orders.py", {"count": 3}, {"count": 1},
        "dead allowance raises Order in src/p/orders.py to 3", "higher count", "#1356", "the export job",
    ),
}
EACH_DATED = pytest.mark.parametrize("kind", DATED.values(), ids=DATED.keys())
ONE_DAY = datetime.timedelta(days=1)


def moved_back(kind: Dated, date: datetime.date):
    """The only line is the date's, undeclared, asking for the base entry's date: red, and nothing lands it."""
    fix = f"fix: write its date {kind.ruled_on} back; a new ruling carries a later date"
    return (((f"{kind.named} back to {date}", (fix,)),), (), True, False)


@EACH_DATED
def test_a_looser_value_is_declared_only_by_a_later_date(kind):
    """VERDICT-84, VERDICT-101, VERDICT-105, VERDICT-109, VERDICT-111: a looser value with a later date is declared by
    it; with the base's date or an earlier one its line alone is undeclared and asks for a later one."""
    base = CHECKS + kind.entry()
    later = kind.ruled_on + ONE_DAY
    declared_line = (f"{kind.looser_line} · {kind.item} of {later}", (f"reason: {kind.reason}",))
    assert judged(base, CHECKS + kind.entry(**kind.looser, date=later)) == ((declared_line,), (), False, False)
    fix = LATER_DATE_FIX.format(change=kind.change, date=kind.ruled_on)
    undeclared_line = (((kind.looser_line, (fix,)),), (), True, False)
    for date in (kind.ruled_on, kind.ruled_on - ONE_DAY):
        assert judged(base, CHECKS + kind.entry(**kind.looser, date=date)) == undeclared_line


@EACH_DATED
def test_a_date_moved_back_is_one_undeclared_line_with_its_fix(kind):
    """VERDICT-111: a date earlier than the base entry's, with nothing else changed."""
    earlier = kind.ruled_on - ONE_DAY
    assert judged(CHECKS + kind.entry(), CHECKS + kind.entry(date=earlier)) == moved_back(kind, earlier)


@EACH_DATED
def test_a_stricter_value_with_an_earlier_date_is_the_dates_line(kind):
    """VERDICT-111: a value that is no looser does not excuse the date."""
    earlier = kind.ruled_on - ONE_DAY
    head = CHECKS + kind.entry(**kind.stricter, date=earlier)
    assert judged(CHECKS + kind.entry(), head) == moved_back(kind, earlier)


@EACH_DATED
@pytest.mark.parametrize("later_by", [0 * ONE_DAY, ONE_DAY], ids=["the same date", "a later date"])
def test_an_equal_or_later_date_loosens_nothing(kind, later_by):
    """VERDICT-111, VERDICT-103, VERDICT-106, VERDICT-110."""
    assert judged(CHECKS + kind.entry(), CHECKS + kind.entry(date=kind.ruled_on + later_by)) == green()


@pytest.mark.parametrize("change", LOOSENS_NOTHING.values(), ids=LOOSENS_NOTHING.keys())
def test_a_stricter_value_a_changed_text_and_a_deletion_loosen_nothing(change):
    """VERDICT-103, VERDICT-110: a lower count, a higher floor, a changed reached_by, ends, reason or item, a later date
    and a deletion loosen nothing."""
    base, head = change
    assert judged(CHECKS + base, CHECKS + head) == green()


@pytest.mark.parametrize(
    ("entry", "changes", "line"),
    [
        (allowance_config, {"path": "src/p/other.py"}, "dead allowance adds Order in src/p/other.py"),
        (allowance_config, {"name": "Order.size"}, "dead allowance adds Order.size in src/p/orders.py"),
        (coverage_allowance, {"path": "ci/other.ini"}, "coverage allowance adds ci/other.ini at 98.7"),
    ],
    ids=["a changed path", "a changed name", "a changed coverage path"],
)
def test_a_changed_identity_of_a_dead_or_coverage_allowance_is_a_new_entry(entry, changes, line):
    """VERDICT-103, VERDICT-110: a dead entry's identity is its path and name, a coverage entry's its path."""
    (text, _below), = judged(CHECKS + entry(), CHECKS + entry(**changes))[0]
    assert text.startswith(line)


def test_a_changed_module_of_a_dead_library_is_a_new_entry():
    """VERDICT-103: the library's identity is its module."""
    (text, _below), = judged(CHECKS + library_config(), CHECKS + library_config(module="p.other"))[0]
    assert text.startswith("dead library adds p.other")


@pytest.mark.parametrize(
    ("entry", "old", "new", "line"),
    [
        (allowance_config, "src/p/orders.py", "src/p/sales.py", "dead allowance adds Order in src/p/sales.py"),
        (coverage_allowance, "ci/coverage.ini", "ci/other.ini", "coverage allowance adds ci/other.ini"),
    ],
    ids=["dead", "coverage"],
)
def test_a_file_git_renamed_does_not_move_a_dead_or_coverage_allowance(entry, old, new, line):
    """VERDICT-103, VERDICT-110: the entry at the new path is added and needs a new ruling."""
    renames = Renames({old: new}, frozenset({new}))
    printed, _stale, blocked, _green = judged(CHECKS + entry(), CHECKS + entry(path=new), renames)
    assert [text.startswith(line) for text, _below in printed] == [True]
    assert blocked is False


def test_a_root_directory_declared_under_a_new_name_is_an_add():
    """VERDICT-81: git reports file moves only, so a moved directory is not read as a rename."""
    renames = Renames({"frontend/app.js": "web/app.js"}, frozenset({"web/app.js"}))
    expected = undeclared(TABLES["root"], "web/")
    assert judged(CHECKS + root_declaring("frontend/"), CHECKS + root_declaring("web/"), renames) == expected


REFUSED_BASES = {
    "a root entry without its name": "[[root.allow]]\nreason = 'r'\n",
    "a root entry that is no text": "[[root.allow]]\nentry = 3\n",
    "a layout entry without its path": "[[layout.allow]]\nrule = 'test-layout'\n",
    "a layout entry without its rule": "[[layout.allow]]\npath = 'tests/a.py'\n",
    "a layout path that is no text": "[[layout.allow]]\npath = 3\nrule = 'test-layout'\n",
    "a layout rule that is no text": "[[layout.allow]]\npath = 'tests/a.py'\nrule = 3\n",
}


@pytest.mark.parametrize("entry", REFUSED_BASES.values(), ids=REFUSED_BASES.keys())
def test_a_base_entry_without_its_identity_is_refused_naming_the_base(entry):
    """VERDICT-79: only the identity is read, and a base lacking it cannot be judged."""
    with pytest.raises(UnusableConfig) as refused:
        side_of(CHECKS + entry, None, "the base", side=ConfigSide.BASE)
    assert refused.value.where == "the base"


TABLE_REFUSED_BASES = {
    "a root allow that is no list": "[root]\nallow = 3\n",
    "a layout allow that is no list": "[layout]\nallow = 3\n",
    "a root table with an unknown key": "[root]\nunknown = 1\n",
    "a layout table with an unknown key": "[layout]\nunknown = 1\n",
    "a root table that is no table": "root = 3\n",
}


@pytest.mark.parametrize("entry", [*REFUSED_BASES.values(), *TABLE_REFUSED_BASES.values()], ids=[*REFUSED_BASES, *TABLE_REFUSED_BASES])
def test_a_refused_base_shows_no_example_with_an_ends_key(entry):
    """VERDICT-79: the base is read by identity only, so no example of its refusal asks for `ends`."""
    with pytest.raises(UnusableConfig) as refused:
        side_of(CHECKS + entry, None, "the base", side=ConfigSide.BASE)
    assert not any(line.startswith("ends") for line in refused.value.error.example or ())


@pytest.mark.parametrize("entry", TABLE_REFUSED_BASES.values(), ids=TABLE_REFUSED_BASES.keys())
def test_a_base_whose_allow_table_cannot_be_read_is_refused_naming_the_base(entry):
    """VERDICT-79: a malformed `[root]` or `[layout]` table is refused on the base too."""
    with pytest.raises(UnusableConfig) as refused:
        side_of(CHECKS + entry, None, "the base", side=ConfigSide.BASE)
    assert refused.value.where == "the base"
