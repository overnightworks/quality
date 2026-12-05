"""One `[[marker.allow]]` entry, as the reader holds it and as the config writes it."""

import datetime
from dataclasses import asdict, replace

from quality.config_allowances import MarkerAllowance, MarkerTool
from tests.support.config_refusals import entry_text

TODAY = datetime.date(2026, 12, 5)
MARKER = MarkerAllowance(
    "src/p/a.py", MarkerTool.PYTHON_SECURITY, "S307", 1, "https://github.com/overnightworks/quality/issues/768",
    datetime.date(2027, 6, 30), "#768", datetime.date(2026, 11, 11), "the advisory server states only md5",
)


def marker_allowance(**changes: object) -> MarkerAllowance:
    return replace(MARKER, **changes)


def marker_config(**changes: object) -> str:
    """One `[[marker.allow]]` entry of `MARKER` with `changes`; a value of None drops its key."""
    return entry_text("marker.allow", asdict(MARKER) | changes)
