"""Which tracked files a `[tool.pyright]` table covers, checks and skips, read as pyright finds its files."""

from collections.abc import Mapping, Sequence
from pathlib import PurePosixPath

import pytest

from quality.type_check_table import read_table, strictly_checked

ROOT = PurePosixPath("/work/shop")
SHOP = "src/shop/a.py"
NESTED_PROJECT = ("pyproject.toml", "nested/pyproject.toml", "nested/c.py", "nested/src/d.py", "up/e.py")
EVERY_FILE = (SHOP, "tools/b.py", *NESTED_PROJECT)
PYTHON_FILES = {SHOP, "tools/b.py", "nested/c.py", "nested/src/d.py", "up/e.py"}


def reading(folder: str, settings: Mapping[str, object], paths: Sequence[str]) -> tuple[set[str], dict[str, str]]:
    read = read_table(ROOT, folder, settings, paths, ())
    return set(read.checked), dict(read.skipped)


@pytest.mark.parametrize(
    ("folder", "settings", "checked"),
    [
        pytest.param(".", {}, PYTHON_FILES, id="include absent covers the table's folder"),
        pytest.param(".", {"include": []}, PYTHON_FILES, id="include empty covers the table's folder"),
        pytest.param(".", {"include": ["src"]}, {SHOP}, id="a folder"),
        pytest.param(".", {"include": ["tools/b.py"]}, {"tools/b.py"}, id="a file"),
        pytest.param("nested", {"include": ["../up", "src"]}, {"up/e.py", "nested/src/d.py"}, id="entries are read from the table's folder"),
    ],
)
def test_a_table_covers_the_python_files_under_its_entries(folder, settings, checked):
    """TYPECHECK-1, TYPECHECK-2: an `include` entry is read relative to the table's folder, and a missing or empty
    `include` covers that folder."""
    assert reading(folder, settings, EVERY_FILE) == (checked, {})


@pytest.mark.parametrize(
    ("folder", "settings", "twin", "path", "skipped_at"),
    [
        pytest.param(".", {}, "src/shop/h/b.py", "src/shop/.h/b.py", "src/shop/.h", id="a dot folder"),
        pytest.param(".", {}, "src/shop/b.py", "src/shop/.b.py", "src/shop/.b.py", id="a dot file"),
        pytest.param(".", {}, "src/x.py", "src/__editable__.x.py", "src/__editable__.x.py", id="an editable file"),
        pytest.param(".", {}, "src/modules/b.py", "src/node_modules/b.py", "src/node_modules", id="node_modules"),
        pytest.param(".", {}, "src/cache/b.py", "src/__pycache__/b.py", "src/__pycache__", id="__pycache__"),
        pytest.param(
            ".", {"include": ["src/draft.py", "src/.draft.py"]}, "src/draft.py", "src/.draft.py", "src/.draft.py",
            id="a hidden file that include names",
        ),
    ],
)
def test_a_name_pyright_skips_is_left_unchecked(folder, settings, twin, path, skipped_at):
    """TYPECHECK-3: a part of the path below the table's folder that pyright skips leaves the file unchecked."""
    assert reading(folder, settings, [twin]) == ({twin}, {})
    assert reading(folder, settings, [path]) == (set(), {path: skipped_at})


def test_a_name_pyright_skips_outside_the_tables_folder_is_checked():
    """TYPECHECK-3: the skipped names count only below the table's folder."""
    path = "lib/.h/b.py"
    assert reading("app", {"include": ["../lib"]}, [path]) == ({path}, {})


MARKED = "src/shop/sub/a.py"


@pytest.mark.parametrize("marker", ["pyvenv.cfg", "conda-meta/history", "bin/activate", "Scripts/activate"])
def test_a_folder_with_a_marker_of_an_environment_is_unchecked(marker):
    """TYPECHECK-4: a folder below a start that holds a marker is unchecked with everything in it."""
    paths = [MARKED]
    marker_at = f"src/shop/{marker.split('/history')[0]}"
    assert reading(".", {"include": ["src"]}, paths) == ({MARKED}, {})
    assert reading(".", {"include": ["src"]}, [*paths, f"src/shop/{marker}"]) == (set(), {MARKED: marker_at})


@pytest.mark.parametrize(
    ("folder", "settings", "marker", "checked", "skipped"),
    [
        pytest.param(".", {"include": ["src/shop"]}, "src/pyvenv.cfg", {MARKED}, {}, id="a marker above the include entry does nothing"),
        pytest.param(".", {"include": [MARKED]}, "src/shop/pyvenv.cfg", {MARKED}, {}, id="a file named itself"),
        pytest.param(".", {"include": ["src", "src/shop/sub"]}, "src/shop/pyvenv.cfg", {MARKED}, {}, id="a deeper folder named"),
        pytest.param(".", {}, "pyvenv.cfg", set(), {MARKED: "pyvenv.cfg"}, id="a marker beside a table without include"),
    ],
)
def test_a_marker_counts_in_the_folders_pyright_walks_into(folder, settings, marker, checked, skipped):
    """TYPECHECK-4: pyright looks for a marker in the folders it walks into, from where it starts; what `include` names deeper is checked."""
    assert reading(folder, settings, [MARKED, marker]) == (checked, skipped)


@pytest.mark.parametrize(
    ("settings", "strict"),
    [
        pytest.param({"typeCheckingMode": "strict"}, {SHOP, "tools/b.py"}, id="mode strict is every checked file"),
        pytest.param({"typeCheckingMode": "standard"}, set(), id="another mode without a list"),
        pytest.param({"typeCheckingMode": "standard", "strict": ["src"]}, {SHOP}, id="a strict list beside mode standard"),
        pytest.param({"strict": ["src"]}, {SHOP}, id="a strict list without a mode"),
        pytest.param({"include": ["tools"], "strict": ["src", "tools"]}, {"tools/b.py"}, id="a strict entry outside include"),
        pytest.param({"exclude": ["src"], "strict": ["src"]}, set(), id="a strict entry under exclude"),
        pytest.param({"strict": ["tools", "src/shop/test_*.py"]}, {"tools/b.py"}, id="a folder beside a pattern that matches no file"),
        pytest.param({"strict": ["src/*"]}, {SHOP}, id="a pattern that matches a folder holds what is in it"),
        pytest.param({"strict": ["src/*.py"]}, set(), id="`*` stays inside one name"),
        pytest.param({"strict": ["src/shop/a*.py"]}, {SHOP}, id="`*` is also no character"),
        pytest.param({"strict": ["src/**/?.py"]}, {SHOP}, id="`**` is any folders and `?` one character"),
        pytest.param({"strict": ["src/s?", "src/shop?", "src/shop?a.py"]}, set(), id="`?` is exactly one character"),
        pytest.param({"strict": ["src/sho"]}, set(), id="an entry ends at the end of a name"),
        pytest.param({"strict": ["src/shop/a.p."]}, set(), id="any other character stands for itself"),
        pytest.param({"strict": ["src/shop/**/a.py"]}, {SHOP}, id="`**` is also no folder"),
        pytest.param({"strict": ["**/a.py"]}, {SHOP}, id="`**` passes more than one folder"),
        pytest.param({"strict": ["src\\shop"]}, {SHOP}, id="a backslash parts names"),
        pytest.param({"strict": ["tools", 3, str(ROOT / "src")]}, {"tools/b.py"}, id="a refused entry counts as absent alone"),
        pytest.param({"strict": "src"}, set(), id="a value that is no list counts as absent"),
        pytest.param({"typeCheckingMode": "Strict"}, set(), id="a refused mode counts as absent"),
    ],
)
def test_a_table_checks_strictly_what_it_checks_in_mode_strict_or_under_its_strict_list(settings, strict):
    """FLEET-180: only a file the table checks is checked strictly, never one pyright skips by its name (TYPECHECK-3)
    or by the marker of an environment (TYPECHECK-4)."""
    paths = [SHOP, "tools/b.py", ".hidden/c.py", "env/pyvenv.cfg", "env/d.py"]
    assert set(strictly_checked(ROOT, ".", settings, paths, ())) == strict


@pytest.mark.parametrize(
    ("settings", "paths", "strict"),
    [
        pytest.param({"strict": ["src"]}, ["app/src/a.py", "src/b.py"], {"app/src/a.py"}, id="relative like include"),
        pytest.param({"include": ["../lib"], "strict": ["../lib/**/b.py"]}, ["lib/.h/b.py"], {"lib/.h/b.py"}, id="`**` passes a dot folder"),
    ],
)
def test_a_strict_entry_is_read_from_the_tables_folder(settings, paths, strict):
    """FLEET-180: a `strict` entry is relative to the table's folder, like `include`, and its `**` is any folders."""
    assert strictly_checked(ROOT, "app", settings, paths, ()) == strict
