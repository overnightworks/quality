"""A pytest argument vector as pytest reads it: the options before the first `--`, each with its value.

A short option letter that takes a value ends its cluster, and the rest of the word, else the next word, is its value; one
leading `=` of a glued value is dropped. A long option is read by its full name only (`--opt=value` or `--opt value`),
because pytest's parser refuses abbreviations. The letters that take a value and the spellings of every option the rules
read are declared here, not read from pytest at run time: pytest and its plugins are the caller's, not quality's, and a
test holds the tables against the parsers installed with quality's own development dependencies. A `@file` argument and an
option a repository's own plugin adds are not read.

The same options stand in a pyproject's pytest table as its `addopts`, which `pytest_table` reads."""

import re
import shlex
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass

from quality import repository
from quality.report import CannotJudge
from quality.run_script import Segment, Tool, command_words, tool_arguments

PYTEST_PACKAGE = "pytest"
PYTEST = Tool(commands=frozenset({PYTEST_PACKAGE, "py.test"}), module=PYTEST_PACKAGE)
WORKERS_NAMES = frozenset({"-n", "--numprocesses"})
LISTING_NAMES = frozenset({"--collect-only", "--collectonly", "--co"})
PLUGIN_NAMES = frozenset({"-p"})
VERBOSE_NAMES = frozenset({"-v", "--verbose"})
QUIET_NAMES = frozenset({"-q", "--quiet"})
VERBOSITY_NAMES = frozenset({"--verbosity"})
HEADER_NAMES = frozenset({"--no-header"})
SEED_NAMES = frozenset({"--randomly-seed"})
REORDER_NAMES = frozenset({"--randomly-dont-reorganize"})
AUTOLOAD_NAMES = frozenset({"--disable-plugin-autoload"})
DURATIONS_NAMES = frozenset({"--durations"})
DURATIONS_MIN_NAMES = frozenset({"--durations-min"})
# `--cov` takes its source only glued (`--cov=src`), so a word after it is never read as its value.
MEASURE_NAMES = frozenset({"--cov"})
COVERAGE_CONFIG_NAMES = frozenset({"--cov-config"})
COVERAGE_FLOOR_NAMES = frozenset({"--cov-fail-under"})
# The options of the tables above that take a value, and the value-taking letters no table names.
_VALUE_NAMES = (
    WORKERS_NAMES | PLUGIN_NAMES | VERBOSITY_NAMES | SEED_NAMES | DURATIONS_NAMES | DURATIONS_MIN_NAMES | COVERAGE_CONFIG_NAMES | COVERAGE_FLOOR_NAMES
)
VALUE_LETTERS = frozenset("orkmcW") | {name[1] for name in _VALUE_NAMES if len(name) == 2}
LONG_VALUE_OPTIONS = frozenset(name for name in _VALUE_NAMES if len(name) > 2)
SEPARATOR = "--"
ADDOPTS_KEY = "addopts"
# Pytest reads its configuration from `[tool.pytest.ini_options]` (ini strings) or from `[tool.pytest]` (native TOML types).
TABLES = (("tool", "pytest", "ini_options"), ("tool", "pytest"))


def table_heading(path: Sequence[str]) -> str:
    return f"[{'.'.join(path)}]"


FIRST_TABLE_HEADING = table_heading(TABLES[0])
PYTEST_HEADING = re.compile(r"\s*\[\s*tool\s*\.\s*pytest\s*(\.\s*ini_options\s*)?\]")
ADDOPTS_ASSIGNMENT = re.compile(r"\s*addopts\s*=")


@dataclass(frozen=True)
class Option:
    """One option of a call: its name, its value ("" for a flag), and whether it starts its word, which a `-p` must for pytest to load or switch off a plugin."""

    name: str
    value: str
    starts_word: bool


def pytest_arguments(command: Sequence[str]) -> tuple[str, ...] | None:
    return tool_arguments(command, PYTEST)


def options(arguments: Sequence[str]) -> Iterator[Option]:
    """The options before the first `--`, each short option of a cluster apart, with its value."""
    index = 0
    while index < len(arguments) and arguments[index] != SEPARATOR:
        word = arguments[index]
        index += 1
        if word.startswith(SEPARATOR):
            found, index = _long_option(word, arguments, index)
        elif word.startswith("-"):
            found, index = _short_cluster(word, arguments, index)
        else:
            continue
        yield from found


def _long_option(word: str, arguments: Sequence[str], index: int) -> tuple[list[Option], int]:
    """The option of a `--name[=value]` word and the index past its value."""
    name, equals, glued = word.partition("=")
    value, index = (glued, index) if equals or name not in LONG_VALUE_OPTIONS else next_word(arguments, index)
    return [Option(name, value, True)], index


def _short_cluster(word: str, arguments: Sequence[str], index: int) -> tuple[list[Option], int]:
    """The options of a `-abc` cluster, ended by the first letter that takes a value, and the index past that value."""
    found = []
    for position, letter in enumerate(word[1:], 1):
        if letter in VALUE_LETTERS:
            glued = word[position + 1 :]
            value, index = (glued.removeprefix("="), index) if glued else next_word(arguments, index)
            found.append(Option(f"-{letter}", value, position == 1))
            break
        found.append(Option(f"-{letter}", "", position == 1))
    return found, index


def next_word(arguments: Sequence[str], index: int) -> tuple[str, int]:
    """The word at `index` and the index past it; empty at the end."""
    return (arguments[index], index + 1) if index < len(arguments) else ("", index)


def running_options(segment: Segment) -> list[Option] | None:
    """The options of the segment's pytest call, or None when it calls no pytest or only lists tests."""
    arguments = pytest_arguments(command_words(segment))
    called = None if arguments is None else list(options(arguments))
    return None if called is None or lists_only(called) else called


def lists_only(called: Sequence[Option]) -> bool:
    """Whether the call lists tests and runs none."""
    return any(option.name in LISTING_NAMES for option in called)


@dataclass(frozen=True)
class PytestTable:
    """The pytest table of one pyproject: its heading as written in the fix, its `addopts` (None when it sets none), and the
    lines of the key and of the table's first heading (None where the file's text does not tell)."""

    heading: str
    addopts: tuple[Option, ...] | None
    addopts_line: int | None
    heading_line: int | None


def pytest_table(name: str, content: bytes) -> PytestTable | None:
    """The pytest table of the pyproject `content` (the one that sets `addopts`, else the first present), or None when it holds none."""
    try:
        document = repository.parse_toml_file(name, content)
    except repository.TomlError as error:
        raise CannotJudge(str(error)) from error
    tables = [(path, table) for path in TABLES if (table := _table(path, document)) is not None]
    found = next((found for found in tables if ADDOPTS_KEY in found[1]), next(iter(tables), None))
    if found is None:
        return None
    path, table = found
    addopts = tuple(options(_addopts_words(name, table[ADDOPTS_KEY]))) if ADDOPTS_KEY in table else None
    addopts_line, heading_line = _lines(content.decode("utf-8"))
    return PytestTable(table_heading(path), addopts, addopts_line, heading_line)


def _table(path: Sequence[str], document: Mapping) -> dict | None:
    table: object = document
    for section in path:
        table = table.get(section) if isinstance(table, dict) else None
    return table if isinstance(table, dict) else None


def _addopts_words(name: str, addopts: object) -> list[str]:
    if isinstance(addopts, list) and all(isinstance(word, str) for word in addopts):
        return addopts
    if not isinstance(addopts, str):
        raise CannotJudge(f"{name}: {ADDOPTS_KEY} is not a string or a list of strings")
    try:
        return shlex.split(addopts)
    except ValueError as error:
        raise CannotJudge(f"{name}: {ADDOPTS_KEY} is not shell words ({error})") from error


def _lines(text: str) -> tuple[int | None, int | None]:
    """The line of the `addopts =` key in a pytest table and of the first pytest table heading."""
    in_table = False
    addopts_line = heading_line = None
    for number, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("["):
            in_table = PYTEST_HEADING.match(line) is not None
            heading_line = heading_line or (number if in_table else None)
        elif in_table and addopts_line is None and ADDOPTS_ASSIGNMENT.match(line):
            addopts_line = number
    return addopts_line, heading_line
