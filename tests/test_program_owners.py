import pytest

from quality import layout, program_owners
from quality.report import CannotJudge, Unparsable
from tests.support.python_lint import program_owner

pytestmark = pytest.mark.integration

GUARDED = 'def main():\n    pass\n\n\nif __name__ == "__main__":\n    main()\n'
PROJECT = {"pyproject.toml": "[project]\nname = 'p'\n"}


def one_file_programs(files: dict[str, str]) -> set[str]:
    modes = {path: "100644" for path in files}
    texts = {path: text for path, text in files.items() if path.endswith(".py")}
    return set(program_owners.one_file_programs(modes, texts, layout.test_import_candidates(modes)))


@pytest.mark.parametrize(
    ("files", "programs"),
    [
        ({"scripts/x.py": GUARDED}, {"scripts/x.py"}),
        ({"scripts/x.py": GUARDED, "scripts/y.py": "use(1)\n"}, {"scripts/x.py"}),
        ({"scripts/x.py": GUARDED, "tests/scripts/test_x.py": "import x\n", **PROJECT}, {"scripts/x.py"}),
        ({"scripts/x.py": GUARDED, "tests/scripts/test_x.py": "from scripts import x\n", **PROJECT}, {"scripts/x.py"}),
        ({"scripts/x.py": GUARDED, "scripts/y.py": "def main():\n    import z\n"}, {"scripts/x.py"}),
        ({"scripts/x.py": "use(1)\n"}, set()),
        ({"tests/support/child.py": GUARDED, "tests/test_child.py": "import child\n", **PROJECT}, set()),
        ({"tests/test_a.py": GUARDED, **PROJECT}, set()),
        ({"scripts/x.py": 'def main():\n    if __name__ == "__main__":\n        pass\n'}, set()),
        ({"scripts/x.py": 'if __name__ != "__main__":\n    pass\n'}, set()),
        ({"scripts/x.py": GUARDED, "scripts/y.py": "import x\n"}, set()),
        ({"scripts/x.py": GUARDED, "scripts/y.py": "from scripts import x\n"}, set()),
        ({"scripts/x.py": GUARDED, "scripts/y.py": "import scripts.x\n"}, set()),
        ({"scripts/x.py": GUARDED, "scripts/y.py": "from scripts.x import main\n"}, set()),
        ({"scripts/x.py": GUARDED, "scripts/y.py": "from . import x\n"}, set()),
        ({"scripts/x.py": GUARDED, "scripts/y.py": "from .x import main\n"}, set()),
        ({"scripts/x.py": GUARDED, "scripts/y.py": "def main():\n    import x\n"}, set()),
        ({"scripts/x.py": GUARDED, "tests/fixtures/y.py": "import x\n", **PROJECT}, set()),
        ({"scripts/x.py": GUARDED, "src/p/y.py": "import x\n", **PROJECT}, set()),
        ({"scripts/x.py": GUARDED, "scripts/__init__.py": ""}, set()),
        ({"src/p/cli.py": GUARDED, "src/p/__init__.py": "", **PROJECT}, set()),
        ({"src/p/cli.py": GUARDED, **PROJECT}, set()),
        ({"src/p/sub/cli.py": GUARDED, **PROJECT}, set()),
    ],
    ids=[
        "a guarded script",
        "beside an unrelated script",
        "imported by a test as a name",
        "imported by a test as a dotted name",
        "imported by no module that names it",
        "no guard",
        "a guarded file under tests, imported by a test",
        "a guarded test file",
        "a guard inside a function",
        "a guard that is no guard",
        "imported by a sibling script",
        "imported from its folder by a sibling",
        "imported by its dotted name",
        "imported for its names by its dotted name",
        "imported by a relative from-import",
        "imported by a relative module import",
        "imported inside a function",
        "imported by a file under fixtures",
        "imported by a package module",
        "in a folder with an __init__.py",
        "a package module with a guard",
        "a module of a package without an __init__.py",
        "a module of a nested package",
    ],
)
def test_a_guarded_script_outside_every_package_that_no_module_imports_is_a_one_file_program(files, programs):
    """OWNER-6, OWNER-7, OWNER-8, OWNER-9: a one-file program has a top-level `__main__` guard, lies outside every package, is no file `test-import`
    judges and is imported by no file that `test-import` does not judge; an import by a test does not count and a name that might be the file's does."""
    assert one_file_programs(files) == programs


@pytest.mark.parametrize(
    "files",
    [{"scripts/x.py": "if __name__ == '__main__':\n    pass\ndef (:\n"}, {"scripts/x.py": GUARDED, "scripts/y.py": "def (:\n"}],
    ids=["a guarded script Python cannot parse", "an importer Python cannot parse"],
)
def test_a_module_python_cannot_parse_is_unparsable(files):
    """OWNER-6: the files the rule reads are read as Python reads them, and one it cannot parse is `unparsable`."""
    with pytest.raises(Unparsable, match="is not valid Python"):
        one_file_programs(files)


def modes() -> dict[str, str]:
    return {"a.py": "100644"}


def pyprojects(_modes: dict[str, str]) -> dict[str, bytes]:
    return {"pyproject.toml": b'[project]\nname = "p"\n[project.scripts]\ntool = "p:main"\n', "sub/pyproject.toml": b"[tool.x]\n"}


def test_an_entry_names_a_command_of_a_tracked_pyproject():
    """OWNER-2: an entry whose program is a key of some tracked `[project.scripts]` is read."""
    entries = (program_owner(program="tool", process="a.py"),)
    assert program_owners.require_resolvable(entries, modes(), pyprojects) == entries


def test_an_entry_for_a_program_no_pyproject_declares_cannot_be_judged_and_names_the_entry():
    """OWNER-5: an entry whose program no tracked `[project.scripts]` declares is `cannot judge`, naming the entry and the program."""
    entries = (program_owner(program="tool", process="a.py"), program_owner(position=2, program="other"))
    tracked = modes()
    with pytest.raises(CannotJudge) as refusal:
        program_owners.require_resolvable(entries, tracked, pyprojects)
    assert refusal.value.reason.fact == (
        'quality/config.toml [[program.owner]] entry 2 names program = "other", '
        "which no tracked pyproject.toml declares in [project.scripts]"
    )


@pytest.mark.parametrize(
    ("key", "path", "printed"),
    [
        ("process", "src/demo/missing.py", "src/demo/missing.py"),
        ("output", "src/demo", "src/demo"),
        ("output", "src\\demo\\door.py", "src\\\\demo\\\\door.py"),
        ("process", "src/demo/door.py ", "src/demo/door.py "),
        ("process", "src/demo/gitlink", "src/demo/gitlink"),
    ],
    ids=["a file no one tracks", "a folder without a trailing slash", "a backslash path", "a path with a trailing space", "a gitlink"],
)
def test_an_entry_whose_path_is_no_tracked_file_cannot_be_judged_and_names_the_entry(key, path, printed):
    """OWNER-21: an `output` or `process` that is no tracked file is `cannot judge`, naming the entry, the key and the path."""
    tracked = {"src/demo/door.py": "100644", "src/demo/gitlink": layout.GITLINK_MODE}
    entries = (program_owner(position=3, **{key: path}),)
    with pytest.raises(CannotJudge) as refusal:
        program_owners.require_resolvable(entries, tracked, pyprojects)
    assert refusal.value.reason.fact == (
        f'quality/config.toml [[program.owner]] entry 3 names {key} = "{printed}", which is not a tracked file'
    )


def test_an_entry_naming_tracked_files_is_read():
    """OWNER-21: an `output` and a `process` that are tracked files are read."""
    entries = (program_owner(program="tool", output="a.py", process="b.py"),)
    assert program_owners.require_resolvable(entries, {"a.py": "100644", "b.py": "100755"}, pyprojects) == entries


def test_a_config_without_an_entry_reads_no_pyproject():
    """OWNER-5: the pyprojects are read only for a config that has an entry."""

    def unread(_modes: dict[str, str]) -> dict[str, bytes]:
        raise AssertionError("a pyproject was read")

    program_owners.require_resolvable((), CannotJudge("modes unread"), unread)


def test_a_pyproject_python_cannot_read_is_unparsable_for_an_entry():
    """OWNER-5: a tracked `pyproject.toml` that is no TOML cannot be searched for the program of an entry."""
    entries = (program_owner(program="tool"),)
    tracked = modes()
    with pytest.raises(Unparsable, match="pyproject.toml is not UTF-8 TOML"):
        program_owners.require_resolvable(entries, tracked, lambda _modes: {"pyproject.toml": b"x = [\n"})


def test_a_tree_that_cannot_be_read_refuses_an_entry_with_its_own_refusal():
    """OWNER-5: an entry cannot be judged against a tree that could not be read, and the refusal is that tree's."""
    unread = CannotJudge("the tree is unreadable")
    entries = (program_owner(),)
    with pytest.raises(CannotJudge) as refusal:
        program_owners.require_resolvable(entries, unread, pyprojects)
    assert refusal.value is unread
