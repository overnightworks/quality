"""A program's one output owner and one process owner: the file its `[[program.owner]]` entry names, or, with no entry,
the program's own file when that is a one-file program, a script that runs on its own and that no module imports."""

import ast
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath

from quality import layout, naming, python_imports, ratchet
from quality.config_allowances import PROCESS_OWNER_CODES, PROGRAM_OWNER_HEADING, ProgramOwner
from quality.config_entries import CONFIG_PATH, entry_name, toml_string
from quality.output import SEPARATOR
from quality.report import CannotJudge, Finding, FindingEvent, Instruction, Note, NoteEvent, Unparsable
from quality.rules import Rule

ONE_FILE_FACT = "one-file program"
MAIN_GUARD = "__name__ == '__main__'"


@dataclass(frozen=True)
class Role:
    """What a program's file owns: the key of the entry that names it, what the file owns, and the findings it clears."""

    key: str
    owns: str
    codes: str
    path: Callable[[ProgramOwner], str | None]


OUTPUT = Role("output", "output", "T20", lambda entry: entry.output)
PROCESS = Role("process", "processes", " or ".join(sorted(PROCESS_OWNER_CODES)), lambda entry: entry.process)


def one_file_programs(modes: Mapping[str, str], texts: Mapping[str, str], test_files: Collection[str]) -> frozenset[str]:
    """The tracked `.py` files, by path, that own their program: each has a top-level `if __name__ == "__main__":`, lies in
    no package (no `__init__.py` beside it, nowhere `test-layout` finds a package), is no file `test-import` judges and is
    imported by no file that it does not judge. A test that imports it to call its functions does not make it a library; a
    name that only might be the file's, such as `x` for `scripts/x.py`, counts as its import, so a doubt leaves a finding red."""
    packaged = layout.module_names(modes)
    standalone = {
        path: text
        for path, text in texts.items()
        if path not in packaged and path not in test_files and _folder_init(path) not in modes
    }
    guarded = {path for path, text in standalone.items() if "__main__" in text and _has_main_guard(path, text)}
    if not guarded:
        return frozenset()
    targets = layout.ImportTargets.among(PurePosixPath(path) for path in guarded)
    imported = {
        module
        for importer, text in texts.items()
        if importer not in test_files
        for module in _imported_modules(importer, text, targets)
    }
    return frozenset(guarded - imported)


def _folder_init(path: str) -> str:
    return str(PurePosixPath(path).with_name(layout.INIT_FILE))


def _has_main_guard(path: str, text: str) -> bool:
    try:
        tree = python_imports.parsed(path, text.encode())
    except ratchet.PARSE_ERRORS as error:
        raise Unparsable(f"{path} is not valid Python ({error})") from error
    return any(isinstance(node, ast.If) and ast.unparse(node.test) == MAIN_GUARD for node in tree.body)


def _imported_modules(importer: str, text: str, targets: layout.ImportTargets) -> frozenset[str]:
    try:
        return frozenset().union(*(statement.modules for statement in layout.module_imports(importer, text.encode(), targets)))
    except layout.UnparsableTestModule as error:
        raise Unparsable(str(error)) from error


def require_resolvable(
    entries: tuple[ProgramOwner, ...],
    modes: dict[str, str] | CannotJudge,
    pyprojects: Callable[[dict[str, str]], Mapping[str, bytes]],
) -> tuple[ProgramOwner, ...]:
    """The entries, each naming only tracked files, a missing file, a folder and a path in any other form refused, and a
    command of a tracked `pyproject.toml`'s `[project.scripts]`; the tree is read only for a config that has an entry."""
    if not entries:
        return entries
    if isinstance(modes, CannotJudge):
        raise modes
    _require_tracked(entries, modes)
    declared = {
        script.command
        for path, content in pyprojects(modes).items()
        for script in naming.scripts(naming.parsed_pyproject(path, content))
    }
    for entry in entries:
        if entry.program not in declared:
            raise CannotJudge(
                f"{CONFIG_PATH} {entry_name(PROGRAM_OWNER_HEADING, entry.position)} names program = {toml_string(entry.program)}, "
                "which no tracked pyproject.toml declares in [project.scripts]",
                (Instruction("name a command of [project.scripts] as its program, or delete the entry"),),
            )
    return entries


def _require_tracked(entries: tuple[ProgramOwner, ...], modes: Mapping[str, str]) -> None:
    for entry in entries:
        for role in (OUTPUT, PROCESS):
            path = role.path(entry)
            if path is not None and modes.get(path, layout.GITLINK_MODE) == layout.GITLINK_MODE:
                raise CannotJudge(
                    f"{CONFIG_PATH} {entry_name(PROGRAM_OWNER_HEADING, entry.position)} names {role.key} = {toml_string(path)}, "
                    "which is not a tracked file",
                    (Instruction(f"name the exact path of a tracked file as its {role.key}, or delete the entry"),),
                )


@dataclass(frozen=True)
class ProgramOwners:
    """The entries of the config and the one-file programs: together, every file that owns the output or the processes of a
    program."""

    entries: tuple[ProgramOwner, ...]
    one_file: frozenset[str]

    def note(self, role: Role, path: str) -> Note | None:
        """The row of the file that owns `role` there, None for a file that owns nothing. A one-file program's rule comes
        first, so an entry that names it is the unused one."""
        if path in self.one_file:
            return Note(path, NoteEvent.ALLOWED, ONE_FILE_FACT)
        entry = next((entry for entry in self.entries if role.path(entry) == path), None)
        if entry is None:
            return None
        return Note(path, NoteEvent.ALLOWED, SEPARATOR.join((f"{role.key} owner of {entry.program}", entry.reason)))

    def unused(self, role: Role, rule: Rule, cleared: Collection[str]) -> list[Finding]:
        """The entries whose file of `role` clears nothing, or is a one-file program that owns it by rule."""
        return [
            Finding(
                rule, CONFIG_PATH, None, self._unused_fact(role, entry, path),
                f"delete {role.key} from its {PROGRAM_OWNER_HEADING} entry in {CONFIG_PATH}", event=FindingEvent.UNUSED,
            )
            for entry in self.entries
            if (path := role.path(entry)) is not None and (path in self.one_file or path not in cleared)
        ]

    def _unused_fact(self, role: Role, entry: ProgramOwner, path: str) -> str:
        if path in self.one_file:
            return f"{path} is a one-file program and owns its {role.owns}"
        return f"{path} is the {role.key} owner of {entry.program} and has no {role.codes} finding"
