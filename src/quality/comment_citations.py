"""The heads of the leading comments that cite spec IDs in the files no test runner names: a shell script a workflow `run:` step
names, an OpenTofu test `tofu test` collects by default, and a literal `run:` block, which is a script of its own."""

from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import NamedTuple

from quality import repository
from quality.run_script import ScriptLine, segments
from quality.spec_definitions import Site
from quality.workflow_document import LITERAL_BLOCK_STYLE, composed, physical_lines, readable_workflows, run_scripts

SHEBANG = "#!"
SHELL_SUFFIX = ".sh"
OPENTOFU_SOURCE_SUFFIX = ".tf"
OPENTOFU_TEST_SUFFIX = ".tftest.hcl"
OPENTOFU_TESTS_DIRECTORY = "tests"
SHELL_COMMENTS = ("#",)
OPENTOFU_COMMENTS = ("#", "//")


class Head(NamedTuple):
    """The text of a leading comment after its marker, and the line it stands on."""

    text: str
    site: Site


@dataclass(frozen=True)
class CommentHeads:
    """The heads of the leading comments of every file that cites in a comment, and the files that could not be read."""

    heads: tuple[Head, ...]
    unread: tuple[str, ...]


def read_comment_heads(root: Path, tracked: list[str]) -> CommentHeads:
    """The heads of the tracked files a workflow step runs or `tofu test` collects and of the workflows' literal `run:` blocks; a
    file that is absent from the tree, cannot be read or is not UTF-8 is named, and a workflow that cannot be read refuses."""
    named, heads = _workflow_scripts(root, tracked)
    unread: list[str] = []
    files = [*sorted(named.intersection(tracked)), *_collected_opentofu_tests(tracked)]
    for name in files:
        text = _text(root, name)
        if text is None:
            unread.append(name)
        elif head := _leading_comment(_numbered(text), OPENTOFU_COMMENTS if name.endswith(OPENTOFU_TEST_SUFFIX) else SHELL_COMMENTS, name):
            heads.append(head)
    return CommentHeads(tuple(heads), tuple(unread))


def _workflow_scripts(root: Path, tracked: list[str]) -> tuple[set[str], list[Head]]:
    """The `.sh` paths the `run:` steps of the tracked workflows name as words, and the heads of their literal blocks."""
    named: set[str] = set()
    heads: list[Head] = []
    for name, text in readable_workflows(root, tracked):
        for script in run_scripts(name, composed(name, text)):
            named.update(_shell_paths(script.lines))
            if script.run.style == LITERAL_BLOCK_STYLE and (head := _leading_comment(physical_lines(script.run), SHELL_COMMENTS, name)):
                heads.append(head)
    return named, heads


def _shell_paths(lines: Iterable[ScriptLine]) -> Iterator[str]:
    """Each word of the script that names a `.sh` file, a leading `./` dropped; a line the lexer refuses names none."""
    for line in lines:
        try:
            words = [word for segment in segments(line.text) for word in segment.words]
        except ValueError:
            continue
        yield from (word.removeprefix("./") for word in words if word.endswith(SHELL_SUFFIX))


def _collected_opentofu_tests(tracked: list[str]) -> Iterator[str]:
    """The tracked OpenTofu tests in a directory that holds a tracked `.tf` file, or in that directory's `tests/`."""
    roots = {PurePosixPath(name).parent for name in tracked if PurePosixPath(name).suffix == OPENTOFU_SOURCE_SUFFIX}
    for name in tracked:
        directory = PurePosixPath(name).parent
        if name.endswith(OPENTOFU_TEST_SUFFIX) and (directory in roots or (directory.name == OPENTOFU_TESTS_DIRECTORY and directory.parent in roots)):
            yield name


def _text(root: Path, name: str) -> str | None:
    try:
        return repository.read_text(root, name)
    except repository.RepositoryFileError:
        return None


def _numbered(text: str) -> list[tuple[str, int]]:
    return [(line, number) for number, line in enumerate(text.splitlines(), 1)]


def _leading_comment(lines: Sequence[tuple[str, int]], markers: tuple[str, ...], path: str) -> Head | None:
    """The head of the first line after an optional `#!` line when it is a comment of the `markers`."""
    after_shebang = lines[1:] if lines and lines[0][0].startswith(SHEBANG) else lines
    if not after_shebang:
        return None
    line, number = after_shebang[0]
    comment = line.lstrip()
    marker = next((each for each in markers if comment.startswith(each)), None)
    return None if marker is None else Head(comment.removeprefix(marker), Site(path, number))
