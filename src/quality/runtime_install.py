"""`runtime-install`: no `run:` script installs through an operating-system package manager or a Python tool outside a lock,
or pipes a download into a shell, unless the step carries a `# runtime-install: <reason>` marker on the line above; the
script is read by the same reader as `pytest-workers`."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from quality.report import FindingEvent, RuleResult
from quality.rules import Rule
from quality.run_script import (
    C_STRING_OPENER,
    LONE_DOLLAR,
    PIPES,
    SHELLS,
    LineReading,
    Segment,
    Tool,
    command_words,
    tool_arguments,
)
from quality.run_script_rule import UNREADABLE_FACT, Problem, ScriptRule, judge_scripts
from quality.workflow_document import Marker

INSTALL_FIX = (
    "take the tool from the lockfile, the runner image or an image pinned by digest, "
    "or explain on the line above: # runtime-install: <reason>"
)
DOWNLOAD_FACT = "a download runs as a shell script"
INSTALL_RUN_TIME_FACT = "command is built at run time, an install cannot be read"
APT_INSTALLS = frozenset({"install", "reinstall", "satisfy", "build-dep", "upgrade", "dist-upgrade", "full-upgrade"})
DNF_INSTALLS = frozenset({"install", "reinstall", "localinstall", "groupinstall", "upgrade", "update"})
INSTALL_WORDS = {
    "apt-get": APT_INSTALLS,
    "apt": APT_INSTALLS,
    "dpkg": frozenset({"-i", "--install"}),
    "dnf": DNF_INSTALLS,
    "yum": DNF_INSTALLS,
    "apk": frozenset({"add", "upgrade"}),
    "brew": frozenset({"install", "reinstall", "bundle", "upgrade"}),
    "snap": frozenset({"install", "refresh"}),
    "pacman": frozenset({"-S", "-Sy", "-Syu", "--sync", "-U"}),
    "zypper": frozenset({"install", "in", "update", "up", "dist-upgrade", "dup"}),
    "choco": frozenset({"install", "upgrade"}),
    "winget": frozenset({"install", "upgrade"}),
    "port": frozenset({"install", "upgrade"}),
}
PLAYWRIGHT = Tool(commands=frozenset({"playwright"}), module="playwright")
PLAYWRIGHT_DEPENDENCY_WORDS = frozenset({"--with-deps", "install-deps"})
HIDDEN_INSTALL_WORDS = {**INSTALL_WORDS, "playwright": PLAYWRIGHT_DEPENDENCY_WORDS}
CRUDE_WORD_BREAKS = re.compile(r"[\s;|&()<>/\"'`$=]+")
DOWNLOADERS = frozenset({"curl", "wget"})
PROCESS_SUBSTITUTION = "<("


def _holds_install_word(text: str) -> bool:
    """Whether the text holds a package manager's name and one of that manager's install words, each as a word of its own."""
    words = frozenset(CRUDE_WORD_BREAKS.split(text))
    return any(manager in words and not install_words.isdisjoint(words) for manager, install_words in HIDDEN_INSTALL_WORDS.items())


def _install_fact(command: Sequence[str]) -> str | None:
    """The words of the call when the command is an install of the closed tables, else None."""
    return _system_install_fact(command) or _playwright_install_fact(command) or _python_install_fact(command)


def _system_install_fact(command: Sequence[str]) -> str | None:
    """`<manager> <install word>` when the command is an install of an operating-system package manager."""
    name = PurePosixPath(command[0]).name if command else ""
    matched = next((word for word in command[1:] if word in INSTALL_WORDS.get(name, ())), None)
    return None if matched is None else f"{name} {matched}"


def _playwright_install_fact(command: Sequence[str]) -> str | None:
    arguments = tool_arguments(command, PLAYWRIGHT)
    if arguments is None:
        return None
    if "install-deps" in arguments:
        return "playwright install-deps"
    return "playwright install --with-deps" if {"install", "--with-deps"} <= set(arguments) else None


UV_WITH_OPTIONS = frozenset({"-w", "--with"})
REQUIREMENT_FILE_OPTIONS = frozenset({"-r", "--requirement", "--requirements"})
REQUIREMENT_SOURCE_OPTIONS = frozenset({"-e", "--editable", "--group"})
HASHES_OPTION = "--require-hashes"
NO_HASHES_OPTION = "--no-require-hashes"
INSTALL_VALUE_OPTIONS = frozenset(
    {
        "-c", "--constraint", "--constraints",
        "-i", "--index-url", "--extra-index-url", "--index", "--default-index", "--index-strategy",
        "-f", "--find-links",
        "-p", "--python",
        "-t", "--target", "--prefix", "--cache-dir",
        "--no-binary", "--only-binary", "--extra", "--proxy",
    }
)
PIP_VALUE_OPTIONS = REQUIREMENT_FILE_OPTIONS | REQUIREMENT_SOURCE_OPTIONS | INSTALL_VALUE_OPTIONS
UV_RUN_VALUE_OPTIONS = UV_WITH_OPTIONS | frozenset(
    {
        "--extra", "--no-extra", "--group", "--no-group", "--only-group",
        "--env-file", "--with-editable", "--with-requirements", "--package",
        "--python-platform", "--index", "--default-index", "-i", "--index-url", "--extra-index-url", "-f", "--find-links",
        "--index-strategy", "--keyring-provider", "-P", "--upgrade-package",
        "--resolution", "--prerelease", "--fork-strategy", "--exclude-newer", "--exclude-newer-package",
        "--no-sources-package", "--reinstall-package", "--link-mode", "-C", "--config-setting", "--config-settings-package",
        "--no-build-isolation-package", "--no-build-package", "--no-binary-package",
        "--cache-dir", "--refresh-package", "-p", "--python",
        "--color", "--allow-insecure-host", "--directory", "--project", "--config-file",
    }
)


@dataclass(frozen=True)
class PythonInstall:
    """A call that fetches a Python tool or package outside a lock: the tool, the words its arguments open with once the options between them are dropped, the options of the call that make `opening` fetch (none when `opening` alone does), the fact it is reported as, the options of the tool that take a value (the next word is theirs), and whether `--require-hashes` with `-r` files alone locks it."""

    tool: Tool
    opening: tuple[str, ...]
    fact: str
    fetching_options: frozenset[str] = frozenset()
    value_options: frozenset[str] = PIP_VALUE_OPTIONS
    lockable_by_hash: bool = False

    def reads(self, arguments: Sequence[str]) -> bool:
        words = _without_redirections(arguments)
        for opener in self.opening:
            _, words = _leading_options(words, self.value_options)
            if words[:1] != (opener,):
                return False
            words = words[1:]
        if self.fetching_options:
            options, _ = _leading_options(words, self.value_options)
            return any(name in self.fetching_options for name, _ in options)
        return not (self.lockable_by_hash and _is_locked_by_hash(words, self.value_options))


PIP = Tool(commands=frozenset({"pip", "pip3"}), module="pip")
PIPX = Tool(commands=frozenset({"pipx"}), module=None)
UV = Tool(commands=frozenset({"uv"}), module=None)
UVX = Tool(commands=frozenset({"uvx"}), module=None)
PYTHON_INSTALLS = (
    PythonInstall(PIP, ("install",), "pip install", lockable_by_hash=True),
    PythonInstall(UV, ("pip", "install"), "uv pip install", lockable_by_hash=True),
    PythonInstall(PIPX, ("install",), "pipx install"),
    PythonInstall(PIPX, ("run",), "pipx run"),
    PythonInstall(UV, ("tool", "install"), "uv tool install"),
    PythonInstall(UV, ("tool", "run"), "uv tool run"),
    PythonInstall(UVX, (), "uvx"),
    PythonInstall(UV, ("run",), "uv run --with", fetching_options=UV_WITH_OPTIONS, value_options=UV_RUN_VALUE_OPTIONS),
)
REDIRECTION = re.compile(r"&?[<>]+&?")
FILE_DESCRIPTOR = re.compile(r"\d+")
URL_SCHEME = "://"
STANDARD_INPUT = "-"
OPTIONS_END = "--"


def _without_redirections(words: Sequence[str]) -> tuple[str, ...]:
    """The words without the shell's redirections: an operator, the file descriptor before it and the target after it."""
    kept: list[str] = []
    index = 0
    while index < len(words):
        if FILE_DESCRIPTOR.fullmatch(words[index]) and REDIRECTION.fullmatch(words[index + 1] if index + 1 < len(words) else ""):
            index += 1
        if REDIRECTION.fullmatch(words[index]):
            index += 2
        else:
            kept.append(words[index])
            index += 1
    return tuple(kept)


def _split_option(word: str) -> tuple[str, str | None]:
    """The name of an option and the value written on it, `--name=value` or `-Xvalue`, None when it has none."""
    if word.startswith("--"):
        name, equals, value = word.partition("=")
        return name, value if equals else None
    if len(word) > 2:
        return word[:2], word[2:]
    return word, None


def _leading_options(words: Sequence[str], value_options: frozenset[str]) -> tuple[list[tuple[str, str | None]], tuple[str, ...]]:
    """The options the words open with, each as its name and its value (the next word for an option of `value_options` that carries none), and the words from the first one that is no option; `--` and a lone `-` are no option."""
    options: list[tuple[str, str | None]] = []
    index = 0
    while index < len(words) and words[index].startswith("-") and words[index] not in {OPTIONS_END, STANDARD_INPUT}:
        name, value = _split_option(words[index])
        index += 1
        if value is None and name in value_options:
            value = words[index] if index < len(words) else None
            index += 1
        options.append((name, value))
    return options, tuple(words[index:])


def _is_file_operand(value: str | None) -> bool:
    return value is not None and value != STANDARD_INPUT and URL_SCHEME not in value


def _is_locked_by_hash(words: Sequence[str], value_options: frozenset[str]) -> bool:
    """Whether the words after `install` are only options, hold `--require-hashes` and no `--no-require-hashes`, and take every requirement from a `-r <file>` that is a file and no URL or standard input; `-e`, `--editable` and `--group` add a requirement outside a file. An option that takes a value and is not in `value_options` leaves its value a requirement, so the call is reported."""
    options, rest = _leading_options(words, value_options)
    names = {name for name, _ in options}
    files = [value for name, value in options if name in REQUIREMENT_FILE_OPTIONS]
    return (
        not rest
        and HASHES_OPTION in names
        and not names & {NO_HASHES_OPTION, *REQUIREMENT_SOURCE_OPTIONS}
        and bool(files)
        and all(map(_is_file_operand, files))
    )


def _python_install_fact(command: Sequence[str]) -> str | None:
    """The fact of the first row of `PYTHON_INSTALLS` whose tool the command calls and which reads its arguments, else None."""
    for install in PYTHON_INSTALLS:
        arguments = tool_arguments(command, install.tool)
        if arguments is not None and install.reads(arguments):
            return install.fact
    return None


def _names_one_of(command: Sequence[str], names: frozenset[str]) -> bool:
    return bool(command) and PurePosixPath(command[0]).name in names


def _is_download_into_shell(parts: Sequence[Segment], index: int) -> bool:
    """A shell fed by a pipeline that starts or continues with a downloader, a shell that runs a process substitution of a downloader, or the `$` of a shell's `-c` string that is a command substitution of a downloader."""
    command = command_words(parts[index])
    if _names_one_of(command, SHELLS):
        return _is_piped_from_downloader(parts, index) or _runs_substitution_of_downloader(command)
    following = parts[index + 1 :][:1]
    return (
        parts[index].opened_by == C_STRING_OPENER
        and command == LONE_DOLLAR
        and any(part.opened_by == "(" and _names_one_of(command_words(part), DOWNLOADERS) for part in following)
    )


def _is_piped_from_downloader(parts: Sequence[Segment], index: int) -> bool:
    """Whether a segment of the pipeline of the segment at `index` is a downloader; the segments of a shell's `-c` string stand in a pipeline of their own."""
    depth = parts[index].depth
    while parts[index].opened_by in PIPES and index > 0:
        index -= 1
        while parts[index].depth > depth:
            index -= 1
        if _names_one_of(command_words(parts[index]), DOWNLOADERS):
            return True
    return False


def _runs_substitution_of_downloader(command: Sequence[str]) -> bool:
    return PROCESS_SUBSTITUTION in command and _names_one_of(command[command.index(PROCESS_SUBSTITUTION) + 1 :], DOWNLOADERS)


def _install_problem(parts: Sequence[Segment], index: int) -> Problem | None:
    fact = _install_fact(command_words(parts[index]))
    if fact is None and _is_download_into_shell(parts, index):
        fact = DOWNLOAD_FACT
    return None if fact is None else (FindingEvent.INSTALLS, fact)


INSTALL_RULE = ScriptRule(
    Rule.RUNTIME_INSTALL,
    Marker.of(Rule.RUNTIME_INSTALL, above_step=True),
    LineReading(
        judge=_install_problem,
        starts_call=lambda command: _install_fact(command) is not None,
        holds_hidden_word=_holds_install_word,
        unreadable=(FindingEvent.INVALID, UNREADABLE_FACT),
        built_at_run_time=(FindingEvent.INVALID, INSTALL_RUN_TIME_FACT),
    ),
    INSTALL_FIX,
)


def check_runtime_install(root: Path, tracked: list[str]) -> RuleResult:
    """Every install and every download run as a shell in a `run:` of a tracked workflow, judged; the extent is how many workflows were read."""
    return judge_scripts(INSTALL_RULE, root, tracked)
