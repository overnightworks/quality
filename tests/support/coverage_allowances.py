"""One `[[coverage.allow]]` entry, as the config writes it."""

from tests.support.config_refusals import entry_text
from tests.support.dead_allowances import RULED_ON

ALLOWANCE = {
    "path": "ci/coverage.ini", "floor": 98.7, "ends": "#2481", "item": "#2481", "date": RULED_ON, "reason": "the ratchet raises it to 100",
}


def coverage_allowance(**changes: object) -> str:
    """One `[[coverage.allow]]` entry of `ALLOWANCE` with `changes`; a value of None drops its key."""
    return entry_text("coverage.allow", ALLOWANCE | changes)
