"""One `[[dead.allow]]` or `[[dead.library]]` entry, as the config writes it."""

import datetime

from tests.support.config_refusals import entry_text

RULED_ON = datetime.date(2026, 12, 7)
LATER_RULING = datetime.date(2026, 12, 8)
ALLOWANCE = {"path": "src/p/orders.py", "name": "Order", "count": 2, "reached_by": "the export job", "item": "#1356", "date": RULED_ON}
LIBRARY = {"module": "p.contract", "reason": "the storefront imports it", "item": "#1356", "date": RULED_ON}


def allowance_config(**changes: object) -> str:
    """One `[[dead.allow]]` entry of `ALLOWANCE` with `changes`; a value of None drops its key."""
    return entry_text("dead.allow", ALLOWANCE | changes)


def library_config(**changes: object) -> str:
    """One `[[dead.library]]` entry of `LIBRARY` with `changes`; a value of None drops its key."""
    return entry_text("dead.library", LIBRARY | changes)
