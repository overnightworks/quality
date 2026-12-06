"""Values and builders that the Python rules' tests share."""

from dataclasses import replace
from pathlib import Path

from quality import installation
from quality.config_allowances import ProgramOwner
from tests.support.config_refusals import entry_text

EVAL = 'eval("1")\n'
EVAL_REASON = "S307 Use of possibly insecure function; consider using `ast.literal_eval`"
PRINT = 'print("x")'
PRINT_REASON = "T201 `print` found"
OWNER = "# ruff: noqa: T201 - the command line owns its output"


def fake_ruff(directory: Path, on_check: str, version: str | None = None, on_version: str = "exit 0") -> Path:
    """A ruff that reports `version`, then runs `on_version` (shell), and runs `on_check` (shell) for any other call."""
    binary = directory / "ruff"
    reported = version or installation.required_version("ruff")
    version_branch = f'if [ "$1" = "--version" ]; then echo "ruff {reported}"; {on_version}; fi'
    binary.write_text(f"#!/bin/sh\n{version_branch}\n{on_check}\n")
    binary.chmod(0o755)
    return binary


def ruff_entry(code: str = "S307", filename: str = "/r/src/a.py", noqa_row: int | None = 1) -> dict:
    return {"code": code, "message": "m", "filename": filename, "location": {"row": 1, "column": 1}, "noqa_row": noqa_row}


def program_owner(**changes: object) -> ProgramOwner:
    """An entry of the program `quality` with no file yet; `changes` name its files."""
    return replace(ProgramOwner(1, "quality", None, None, "the command line owns it"), **changes)


def program_config(**changes: object) -> str:
    """One `[[program.owner]]` entry of the program `tool`; a value of None drops its key."""
    return entry_text("program.owner", {"program": "tool", "process": "src/p/process.py", "reason": "it starts every process"} | changes)
