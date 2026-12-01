"""The one reader of coverage.py's configurations and of the coverage calls a workflow makes.

A configuration is a `pyproject.toml` that holds a `[tool.coverage.*]` table, or a file a call names with `--rcfile` or
`--cov-config`: a name ending in `.toml` is read as TOML, any other as INI, as coverage.py reads a file named to it. A
configuration holds its floor as `fail_under` in its report table (`[tool.coverage.report]`, `[report]` or
`[coverage:report]`); the reader says where the floor stands and whether it is a number above zero, never what it is worth.

A call is read as words, never run. A coverage call is `coverage`, `python -m coverage` or a runner's call of either; its
first word names its command, and its options run to the first word that is neither an option nor an option's value, so the
script of `coverage run script.py` keeps its own options. The options that take a value are declared here, not read from
coverage.py at run time: coverage.py is the caller's, and a test holds the table against the parser installed with quality's
own development dependencies. A long option is read by its full name only; the abbreviations coverage.py's parser accepts
are not read. A pytest call is read by the reader of `pytest-workers`, behind `coverage run -m pytest` too."""

import configparser
import posixpath
import re
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path, PurePosixPath

from yaml.nodes import Node, ScalarNode

from quality import repository
from quality.pytest_options import (
    COVERAGE_CONFIG_NAMES,
    MEASURE_NAMES,
    Option,
    next_word,
    pytest_arguments,
    running_options,
)
from quality.report import CannotJudge
from quality.run_script import LineReading, Segment, Tool, command_words, line_problems, logical_lines, tool_arguments
from quality.workflow_document import (
    Document,
    Job,
    composed,
    guarded,
    jobs,
    mapping_values,
    physical_lines,
    readable_workflows,
    run_steps,
    steps,
)

COVERAGE = Tool(commands=frozenset({"coverage"}), module="coverage")
RCFILE_NAMES = frozenset({"--rcfile"})
FAIL_UNDER_NAMES = frozenset({"--fail-under"})
LONG_VALUE_OPTIONS = frozenset(
    {
        "--concurrency",
        "--context",
        "--contexts",
        "--data-file",
        "--debug",
        "--directory",
        "--fail-under",
        "--format",
        "--include",
        "--omit",
        "--precision",
        "--rcfile",
        "--save-signal",
        "--sort",
        "--source",
        "--title",
    }
)
VALUE_LETTERS = frozenset("do")
FAIL_UNDER_KEY = "fail_under"
COVERAGE_WORD = re.compile(r"(?<![\w.-])coverage(?![\w.-])")
WORKING_DIRECTORY = "working-directory"
ROOT = PurePosixPath(".")
TOML_SUFFIX = ".toml"
TOML_REPORT = "tool.coverage.report"
INI_REPORT = "report"
INI_PREFIXED_REPORT = "coverage:report"
HEADING = re.compile(r"\s*\[+\s*(?P<name>[^\[\]]+?)\s*\]+")
KEY = re.compile(rf"\s*{FAIL_UNDER_KEY}\s*[=:]")


class Unreadable(Enum):
    """What keeps a line that names coverage from being read: it cannot be finished, or its command is built at run time."""

    TO_ITS_END = auto()
    BUILT_AT_RUN_TIME = auto()


@dataclass(frozen=True)
class Calls:
    """The coverage call and the pytest call that one command holds (`coverage run -m pytest` holds both), each with its options, None where it holds none."""

    coverage: tuple[Option, ...] | None
    pytest: tuple[Option, ...] | None

    @property
    def measures(self) -> bool:
        """Whether the command measures coverage: it is a coverage call, or a pytest call that passes `--cov`."""
        return self.coverage is not None or has_option(self.pytest, MEASURE_NAMES)

    @property
    def configuration_names(self) -> list[str]:
        """The files the command names as its configuration, as written."""
        names = (option_value(self.coverage, RCFILE_NAMES), option_value(self.pytest, COVERAGE_CONFIG_NAMES))
        return [name for name in names if name]


@dataclass(frozen=True)
class WorkflowCall:
    """The calls of one command of a `run:` script, the line of the script's logical line it starts on, and the directory its step runs in."""

    workflow: str
    line: int
    directory: PurePosixPath
    calls: Calls


@dataclass(frozen=True)
class UnreadableLine:
    """A line of a script that names coverage and that the reader cannot read."""

    workflow: str
    line: int
    reason: Unreadable


class FloorReading(Enum):
    """What a configuration says about its floor."""

    SET = auto()
    MISSING = auto()
    NOT_ABOVE_ZERO = auto()


@dataclass(frozen=True)
class Configuration:
    """A coverage configuration: its file, the heading its floor belongs under as a fix writes it, what it says of its floor,
    and the line to report that at: the key's, else the report table's, else the first coverage table's (None where the file
    shows none)."""

    name: str
    heading: str
    floor: FloorReading
    line: int | None


def has_option(options: Sequence[Option] | None, names: frozenset[str]) -> bool:
    return options is not None and any(option.name in names for option in options)


def option_value(options: Sequence[Option] | None, names: frozenset[str]) -> str | None:
    """The value of the last option of `names`; None where the call passes none."""
    values = [option.value for option in options or () if option.name in names]
    return values[-1] if values else None


def coverage_options(command: Sequence[str]) -> tuple[Option, ...] | None:
    """The options of a coverage call, None when `command` is no coverage call."""
    arguments = tool_arguments(command, COVERAGE)
    return None if arguments is None else tuple(_options(arguments[1:]))


def _options(arguments: Sequence[str]) -> Iterator[Option]:
    """The options before the first word that is neither an option nor an option's value; a lone `-` or `--` ends them."""
    index = 0
    while index < len(arguments) and arguments[index].startswith("-") and arguments[index] not in ("-", "--"):
        word = arguments[index]
        index += 1
        if word.startswith("--"):
            name, equals, glued = word.partition("=")
            value, index = (glued, index) if equals or name not in LONG_VALUE_OPTIONS else next_word(arguments, index)
            yield Option(name, value, True)
        else:
            found, index = _short_cluster(word, arguments, index)
            yield from found


def _short_cluster(word: str, arguments: Sequence[str], index: int) -> tuple[list[Option], int]:
    """The options of a `-abc` cluster, ended by the first letter that takes a value, and the index past that value."""
    found = []
    for position, letter in enumerate(word[1:], 1):
        if letter in VALUE_LETTERS:
            glued = word[position + 1 :]
            value, index = (glued, index) if glued else next_word(arguments, index)
            found.append(Option(f"-{letter}", value, position == 1))
            break
        found.append(Option(f"-{letter}", "", position == 1))
    return found, index


def _calls_of(parts: Sequence[Segment], index: int) -> Calls | None:
    coverage = coverage_options(command_words(parts[index]))
    called = running_options(parts[index])
    return None if coverage is None and called is None else Calls(coverage, None if called is None else tuple(called))


def _starts_call(command: Sequence[str]) -> bool:
    return coverage_options(command) is not None or pytest_arguments(command) is not None


READING: LineReading[Calls | Unreadable] = LineReading(
    judge=_calls_of,
    starts_call=_starts_call,
    holds_hidden_word=lambda text: bool(COVERAGE_WORD.search(text)),
    unreadable=Unreadable.TO_ITS_END,
    built_at_run_time=Unreadable.BUILT_AT_RUN_TIME,
)


def workflow_calls(root: Path, tracked: list[str]) -> Iterator[WorkflowCall | UnreadableLine]:
    """The commands of each `run:` script of each tracked workflow that hold a coverage or a pytest call, and the lines that name coverage and cannot be read, in file order."""
    for name, text in readable_workflows(root, tracked):
        document = composed(name, text)
        # The steps are the document's own nodes, so a step `run_steps` yields is found again by identity.
        job_of_step = {id(step): job for job in jobs(name, document) for step in steps(name, document, job)}
        for step, run in run_steps(name, document):
            directory = _working_directory(name, document, step, job_of_step[id(step)])
            yield from _script_calls(name, directory, run)


def _script_calls(workflow: str, directory: PurePosixPath, run: ScalarNode) -> Iterator[WorkflowCall | UnreadableLine]:
    lines = list(logical_lines(physical_lines(run)))
    holds_hidden_word = READING.holds_hidden_word("\n".join(line.text for line in lines))
    for line in lines:
        for read in line_problems(line.text, READING, holds_hidden_word):
            yield UnreadableLine(workflow, line.first, read) if isinstance(read, Unreadable) else WorkflowCall(workflow, line.first, directory, read)


def _working_directory(name: str, document: Document, step: Node, job: Job) -> PurePosixPath:
    """The step's `working-directory`, else its job's default; the root where neither stands or the one that does holds an expression."""
    written = _scalar(name, document, step, WORKING_DIRECTORY) or _scalar(name, document, job.mapping, "defaults", "run", WORKING_DIRECTORY)
    return ROOT if written is None or "${{" in written else PurePosixPath(written)


def _scalar(name: str, document: Document, node: Node | None, *keys: str) -> str | None:
    for key in keys:
        node = guarded(name, document, mapping_values(node).get(key))
    return node.value if isinstance(node, ScalarNode) else None


def resolved_name(directory: PurePosixPath, written: str) -> str:
    """The name a file `written` in a call that runs in `directory` has in the repository."""
    return posixpath.normpath(directory / written)


def pyproject_configuration(name: str, content: bytes) -> Configuration | None:
    """The configuration a `pyproject.toml` holds; None where it holds no `[tool.coverage.*]` table."""
    document = _toml(name, content)
    return _toml_configuration(name, document, content) if isinstance(_table(document, "tool", "coverage"), dict) else None


def named_configuration(name: str, content: bytes) -> Configuration:
    """The configuration of a file a call names: TOML where its name ends in `.toml`, INI otherwise."""
    if name.endswith(TOML_SUFFIX):
        return _toml_configuration(name, _toml(name, content), content)
    return _ini_configuration(name, content)


def _toml(name: str, content: bytes) -> dict:
    try:
        return repository.parse_toml_file(name, content)
    except repository.TomlError as error:
        raise CannotJudge(str(error)) from error


def _table(document: dict, *path: str) -> object:
    table: object = document
    for key in path:
        table = table.get(key) if isinstance(table, dict) else None
    return table


def _toml_configuration(name: str, document: dict, content: bytes) -> Configuration:
    report = _table(document, "tool", "coverage", "report")
    floor = _toml_floor(report[FAIL_UNDER_KEY]) if isinstance(report, dict) and FAIL_UNDER_KEY in report else FloorReading.MISSING
    return Configuration(name, f"[{TOML_REPORT}]", floor, _line_to_report(content, _toml_name, TOML_REPORT))


def _toml_floor(value: object) -> FloorReading:
    is_number = isinstance(value, (int, float)) and not isinstance(value, bool)
    return FloorReading.SET if is_number and value > 0 else FloorReading.NOT_ABOVE_ZERO


def _toml_name(heading: str) -> str | None:
    """The dotted name of a `[tool.coverage…]` heading without its whitespace; None for any other table."""
    dotted = re.sub(r"\s", "", heading)
    return dotted if dotted == "tool.coverage" or dotted.startswith("tool.coverage.") else None


def _ini_configuration(name: str, content: bytes) -> Configuration:
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read_string(content.decode("utf-8"), name)
    except (UnicodeDecodeError, configparser.Error) as error:
        raise CannotJudge(f"{name} is not UTF-8 INI that coverage.py reads ({error})") from error
    section = INI_PREFIXED_REPORT if parser.has_section(INI_PREFIXED_REPORT) else INI_REPORT
    floor = _ini_floor(parser.get(section, FAIL_UNDER_KEY)) if parser.has_option(section, FAIL_UNDER_KEY) else FloorReading.MISSING
    return Configuration(name, f"[{section}]", floor, _line_to_report(content, lambda heading: heading, section))


def _ini_floor(value: str) -> FloorReading:
    try:
        return FloorReading.SET if float(value) > 0 else FloorReading.NOT_ABOVE_ZERO
    except ValueError:
        return FloorReading.NOT_ABOVE_ZERO


def _line_to_report(content: bytes, coverage_name: Callable[[str], str | None], report: str) -> int | None:
    """The line of the `fail_under` key in the report table, else of that table's heading, else of the first coverage heading; `coverage_name` gives the name of a heading that belongs to coverage, None for any other."""
    first = report_line = key_line = None
    in_report = False
    for number, line in enumerate(content.decode("utf-8").splitlines(), 1):
        if (heading := HEADING.match(line)) is not None:
            name = coverage_name(heading["name"])
            first = first or (number if name is not None else None)
            in_report = name == report
            report_line = report_line or (number if in_report else None)
        elif in_report and key_line is None and KEY.match(line):
            key_line = number
    return key_line or report_line or first
