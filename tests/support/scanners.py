import json
import shlex
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import NoReturn

import pytest

from quality import deadline, installation, scanners
from tests.support.advisories import reporting
from tests.support.check import heard
from tests.support.door import check_door
from tests.support.git_repositories import GIT_IDENTITY

Locator = Callable[[], str]
OUTPUTS = Path(__file__).parents[1] / "fixtures" / "scanner-outputs"


CLEAN_SCANS = {
    scanners.GITLEAKS: 'while [ $# -gt 0 ]; do [ "$1" = --report-path ] && report=$2; shift; done\necho "[]" > "$report"',
    scanners.ACTIONLINT: "echo '[]'",
    scanners.OSV_SCANNER: reporting(OUTPUTS / "osv-scanner-clean.json", 0),
}


def fake_scanner(
    directory: Path, name: str, on_scan: str, version: str | None = None, on_version: str = "exit 0"
) -> Path:
    """Writes a fake `name` into `directory` that prints `version` (the manifest's by default) and runs `on_version`
    (shell) after it, and runs `on_scan` (shell) for any other call."""
    version_arguments = " ".join(scanners.VERSION_ARGUMENTS[name])
    reported = version or scanners.pinned_tool(name).version
    binary = directory / name
    version_branch = f'if [ "$*" = "{version_arguments}" ]; then echo {reported}; {on_version}; fi'
    binary.write_text(f"#!/bin/sh\n{version_branch}\n{on_scan}\n")
    binary.chmod(0o755)
    return binary


def noting_on_every_call(binary: Path) -> Path:
    """Makes the fake `binary` write `noted` to stderr first, on every call, its version call included; fails loud
    when it has no shell header to extend."""
    header = "#!/bin/sh\n"
    text = binary.read_text()
    assert text.startswith(header), f"{binary.name} has no shell header to extend"
    binary.write_text(f"{header}echo noted >&2\n{text.removeprefix(header)}")
    return binary


def write_mise(directory: Path, body: str) -> Path:
    """Writes a `mise` that runs `body` (shell) for any call; the arguments of `mise --cd DIR which NAME --tool TOOL`
    are $1 to $6."""
    directory.mkdir(parents=True, exist_ok=True)
    binary = directory / "mise"
    binary.write_text(f"#!/bin/sh\n{body}\n")
    binary.chmod(0o755)
    return binary


def serving(directory: Path) -> str:
    """The body of a mise that has every scanner in `directory`."""
    return f'echo "{directory}/$4"'


NOT_INSTALLED = 'echo "mise ERROR no version is installed" >&2; exit 1'


def lacking(served: Path, *names: str) -> str:
    """The body of a mise that has not installed `names` and serves every other scanner from `served`."""
    return f'case "$4" in {"|".join(names)}) {NOT_INSTALLED};; esac\n{serving(served)}'


def recording(record: Path, body: str) -> str:
    """`body` after a line that appends one line to `record` for each call: the arguments, `|`, MISE_CEILING_PATHS, `|`, the
    working directory."""
    return f'printf "%s\\n" "$*|$MISE_CEILING_PATHS|$(pwd -P)" >> {record}\n{body}'


def fake_zizmor(directory: Path, on_scan: str, version: str | None = None, on_version: str = "exit 0") -> Locator:
    """Writes a fake zizmor that reports `version` (quality's pin by default), then runs `on_version` (shell), and runs
    `on_scan` (shell) for any other call, and returns the locator that names it."""
    reported = version or installation.required_version(scanners.ZIZMOR)
    version_arguments = " ".join(scanners.VERSION_ARGUMENTS[scanners.ZIZMOR])
    directory.mkdir(parents=True, exist_ok=True)
    binary = directory / scanners.ZIZMOR
    version_branch = f'if [ "$*" = "{version_arguments}" ]; then echo {scanners.ZIZMOR} {reported}; {on_version}; fi'
    binary.write_text(f"#!/bin/sh\n{version_branch}\n{on_scan}\n")
    binary.chmod(0o755)
    return lambda: str(binary)


def nothing_installed() -> NoReturn:
    """A locator for a scanner that quality's installation does not hold."""
    raise FileNotFoundError


def never_located() -> NoReturn:
    """A locator for a run that must locate nothing."""
    pytest.fail("a scanner was located where nothing needed one")


PINNED = scanners.pinned_tool(scanners.GITLEAKS).version


def fake_gitleaks(served: Path, version: str = PINNED, on_scan: str = "exit 0", on_version: str = "exit 0") -> Path:
    """Replaces the served gitleaks by one that prints `version`, and on any other command runs `on_scan`."""
    binary = served / "gitleaks"
    binary.write_text(
        "#!/bin/sh\n"
        f'if [ "$1" = version ]; then echo {version}; {on_version}; fi\n'
        'printf "%s\\n" "$@" > "$0.arguments"\n'
        'while [ $# -gt 0 ]; do [ "$1" = --report-path ] && report=$2; shift; done\n'
        f"{on_scan}\n"
    )
    binary.chmod(0o755)
    return binary.parent


def vetting(on_vet: str, on_git: str = 'echo "[]" > "$report"') -> str:
    """The `on_scan` of a `fake_gitleaks` whose `gitleaks stdin` keeps what it read in `$0.vetted`, then runs `on_vet`
    (shell), and whose history scan runs `on_git` (shell), a clean report by default."""
    return f'if grep -qx stdin "$0.arguments"; then cat > "$0.vetted"; {on_vet}; fi\n{on_git}'


def flagging(value: str) -> str:
    """The `on_vet` of a gitleaks that reports a recorded leak for a text holding `value` and clears any other."""
    return (
        f'if grep -q -F -e {shlex.quote(value)} "$0.vetted"; then cp {OUTPUTS / "gitleaks-finding.json"} "$report"; exit 7; fi\n'
        'echo "[]" > "$report"; exit 0'
    )


CLEAN_REPORT = 'echo "[]" > "$report"'


def scanning_directory(on_directory: str = CLEAN_REPORT) -> str:
    """The `on_scan` of a `fake_gitleaks` whose `dir` run first appends a record of itself to `$0.runs`: the working
    directory, its arguments and every file and folder below the working directory with its size; it then runs
    `on_directory` (shell), a clean report by default."""
    return (
        'if grep -qx dir "$0.arguments"; then\n'
        '  { echo run; echo "cwd:$(pwd -P)"; sed "s/^/arg:/" "$0.arguments";\n'
        "    find . -mindepth 1 -type f -printf 'file:%P:%s\\n'; find . -mindepth 1 -type d -printf 'folder:%P\\n'; } >> \"$0.runs\"\n"
        f"  {on_directory}\n"
        "fi"
    )


@dataclass(frozen=True)
class DirectoryRun:
    """One `gitleaks dir` run a fake recorded: where it stood, its arguments, and the files (with their sizes) and folders
    below its working directory."""

    cwd: Path
    arguments: list[str]
    files: dict[str, int]
    folders: set[str]


def directory_runs(served: Path) -> list[DirectoryRun]:
    """The `dir` runs a fake `gitleaks` in `served` recorded through `scanning_directory`, in order."""
    record = served / "gitleaks.runs"
    if not record.exists():
        return []
    runs = []
    for block in record.read_text(encoding="utf-8").split("run\n")[1:]:
        lines = block.splitlines()
        kept = {kind: [line.partition(":")[2] for line in lines if line.partition(":")[0] == kind] for kind in ("cwd", "arg", "file", "folder")}
        files = {name: int(size) for name, _, size in (entry.rpartition(":") for entry in kept["file"])}
        runs.append(DirectoryRun(Path(kept["cwd"][0]), kept["arg"], files, set(kept["folder"])))
    return runs


def run_deadline() -> deadline.RunDeadline:
    """A deadline of the real length that started now, on the real clock."""
    return deadline.RunDeadline.starting(time.monotonic)


def check_exit_2(repo: Path, capsys, locate_zizmor=never_located) -> str:
    assert check_door(repo, locate_zizmor=locate_zizmor) == 2
    return heard(capsys)


def scan(repo: Path) -> int:
    return check_door(repo)


def commit(repo: Path, message: str) -> None:
    git = ["git", "-C", str(repo), *GIT_IDENTITY]
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", message], check=True)


def recorded(name: str) -> str:
    return (OUTPUTS / name).read_text(encoding="utf-8")


FINDING_EXIT = {"actionlint": 1, "zizmor": 12}


def recorded_entry(scanner: str) -> dict:
    return json.loads(recorded(f"{scanner}-finding.json"))[0]
