"""A repository seeded as text, judged by the dead-code rule the way the door judges it."""

from datetime import date
from operator import attrgetter
from pathlib import PurePosixPath

from quality import dead_code, process
from quality.config_allowances import DeadAllowance, DeadLibrary, DeadTable
from quality.report import RuleResult

REGULAR_FILE = min(process.REGULAR_FILE_MODES)
APP = "src/shop/app.py"
SHOP = {"pyproject.toml": "", "src/shop/__init__.py": ""}
USE = "use("
NO_ENTRIES = DeadTable((), ())


def judge(files: dict[str, str], table: DeadTable = NO_ENTRIES) -> RuleResult:
    """The rule over `files`, every tracked `.py` file and every `pyproject.toml` read as the door reads them, and the
    `[dead]` entries of `table`."""
    return dead_code.check_dead_code(
        {path: REGULAR_FILE for path in files},
        {path: text.encode() for path, text in files.items() if path.endswith(".py")},
        {path: text.encode() for path, text in files.items() if PurePosixPath(path).name == "pyproject.toml"},
        table,
    )


def places(files: dict[str, str], table: DeadTable = NO_ENTRIES) -> list[tuple[str, int | None, str]]:
    """The path, line and fact of each finding, in the order the rule gives them."""
    return list(map(attrgetter("path", "line", "fact"), judge(files, table).findings))


def allowance(path: str, name: str, count: int = 1, position: int = 1) -> DeadAllowance:
    """A `[[dead.allow]]` entry; the item, date and reached_by are not what a test judges."""
    return DeadAllowance(position, path, name, count, "the export job", "#1", date(2026, 12, 7))


def library(module: str, position: int = 1) -> DeadLibrary:
    return DeadLibrary(position, module, "the storefront imports it", "#2", date(2026, 12, 7))


def in_app(text: str, *, used: tuple[str, ...] = ()) -> dict[str, str]:
    """A repository whose `src/shop/app.py` holds `text` and, after it, one call that uses each name of `used`."""
    call = f"\n\n{USE}{', '.join(used)})\n" if used else ""
    return {**SHOP, APP: text.rstrip("\n") + "\n" + call}
