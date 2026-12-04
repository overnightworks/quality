import pytest

from quality import baseline_file, fleet, fleet_matrix
from quality.rules import Area, Rule
from tests.support.door import ROOT


def test_every_rule_has_an_area():
    assert all(isinstance(rule.area, Area) for rule in Rule)


def test_every_area_holds_a_rule():
    assert {rule.area for rule in Rule} == set(Area)


def test_the_debt_help_line_explains_the_ceiling_file():
    assert f"debt ceiling ({baseline_file.BASELINE_PATH})" in Area.DEBT.help_line


@pytest.mark.integration
def test_quality_holds_no_table_whose_switch_no_release_names_yet():
    """A gate older than the release that names a table's switch refuses the table as unknown (BASELINE-25), so a table
    whose switch is main only stays out of quality's own baseline until that release."""
    declared = fleet.read_declared(ROOT, [])
    assert baseline_file.BASELINE_PATH not in declared.unreadable
    held = sorted(
        {
            fleet_matrix.TABLE_OF_SWITCH[switch]
            for rule in Rule
            for switch in [
                *([rule.release.switch] if rule.release.first_release is None else []),
                *(change.switch for change in rule.release.switched if change.release is None),
            ]
            if switch in fleet_matrix.TABLE_OF_SWITCH and fleet_matrix.switch_words(switch, declared) == fleet_matrix.ENFORCED
        }
    )
    assert held == [], f"{baseline_file.BASELINE_PATH} holds [{', '.join(held)}], whose switch no release names yet: strip it before committing"
