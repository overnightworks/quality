"""A repository seeded as text, judged by the dead-code rule the way the door judges it."""

from operator import attrgetter
from pathlib import PurePosixPath

from quality import dead_code, process
from quality.report import RuleResult

REGULAR_FILE = min(process.REGULAR_FILE_MODES)
APP = "src/shop/app.py"
SHOP = {"pyproject.toml": "", "src/shop/__init__.py": ""}
USE = "use("


def judge(files: dict[str, str]) -> RuleResult:
    """The rule over `files`, every tracked `.py` file and every `pyproject.toml` read as the door reads them."""
    return dead_code.check_dead_code(
        {path: REGULAR_FILE for path in files},
        {path: text.encode() for path, text in files.items() if path.endswith(".py")},
        {path: text.encode() for path, text in files.items() if PurePosixPath(path).name == "pyproject.toml"},
    )


def places(files: dict[str, str]) -> list[tuple[str, int | None, str]]:
    """The path, line and fact of each finding, in the order the rule gives them."""
    return list(map(attrgetter("path", "line", "fact"), judge(files).findings))


def in_app(text: str, *, used: tuple[str, ...] = ()) -> dict[str, str]:
    """A repository whose `src/shop/app.py` holds `text` and, after it, one call that uses each name of `used`."""
    call = f"\n\n{USE}{', '.join(used)})\n" if used else ""
    return {**SHOP, APP: text.rstrip("\n") + "\n" + call}
