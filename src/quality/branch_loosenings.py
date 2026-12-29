"""What the pull request of the checked-out commit would loosen, asked from the branch alone before one exists: `HEAD`
against its merge base with origin/main. What counts as a loosening is `loosenings.collect_loosenings`'s."""

import os
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from quality import checkout, process
from quality.loosenings import collect_loosenings
from quality.output import SEPARATOR, Channels, ExitCode, Glyph, Row, format_duration, write_closing_line, write_rows
from quality.report import CannotJudge, Instruction
from quality.sides import SIDE_FILES, read_base, read_head
from quality.verdict import Verdict, VerdictEvent, changed_files, loosening_counts, loosening_rows, read_side

COMMAND = "quality loosenings"
COMMIT_FIRST = Instruction(f"commit or undo the change, then run {COMMAND} again")
NO_BASE_FACT = f"the loosenings cannot be compared, HEAD has no merge base with {checkout.REMOTE_DEFAULT_BRANCH}"
FIX_ON_MAIN = Instruction(f"fix it on {checkout.DEFAULT_BRANCH} first, then merge {checkout.DEFAULT_BRANCH} into this branch")
FIX_AND_COMMIT = Instruction(f"fix and commit it, then run {COMMAND} again")


@dataclass(frozen=True)
class Comparison:
    """The two commits compared and the judgement of their loosenings, a verdict without jobs."""

    base_sha: str
    head_sha: str
    verdict: Verdict


def write_comparison(folder: Path, clock: Callable[[], float], started: float, channels: Channels) -> int:
    """Writes the base, the loosenings and the closing line for the checkout `folder` lies in; returns the exit."""
    compared = compare(folder)
    commits = f"{compared.base_sha[:7]}{SEPARATOR}head {compared.head_sha[:7]}"
    base = Row(Glyph.NOTE, "base", VerdictEvent.COMPARED, f"merge base with {checkout.REMOTE_DEFAULT_BRANCH} {commits}")
    write_rows((base, *loosening_rows(compared.verdict)), channels.out)
    glyph, parts = _closing(compared.verdict)
    write_closing_line(glyph, (*parts, format_duration(clock() - started)), channels.out)
    return ExitCode.NO if compared.verdict.blocked else ExitCode.YES


def compare(folder: Path) -> Comparison:
    """`HEAD` against its merge base with origin/main as last fetched, so what main changed since is none of the
    branch's; the base is read first, so a refusal the branch inherits is named at the base."""
    root = checkout.work_tree_top(folder)
    try:
        head_sha = process.unborn_aware_head_commit(root, dict(os.environ))
    except process.ProcessError as error:
        raise CannotJudge(str(error)) from error
    if head_sha is None:
        raise CannotJudge(NO_BASE_FACT, (checkout.FETCH_DEFAULT_BRANCH_STEP,))
    _require_the_commit(root)
    base_sha = checkout.merge_base_with_default_branch(root, NO_BASE_FACT)
    base = read_side(partial(read_base, root, base_sha), FIX_ON_MAIN)
    head = read_side(partial(read_head, root), FIX_AND_COMMIT)
    pull_tree, renames = changed_files(root, base, head, base_sha)
    loosenings, stale = collect_loosenings(head, base, renames, pull_tree)
    return Comparison(base_sha, head_sha, Verdict(loosenings, stale, (), ()))


def _require_the_commit(root: Path) -> None:
    """A pull request holds commits and the head is read from the tree, where CI's checkout holds only the commit's
    files: a tracked file that differs, or a side's file the commit lacks, ignored or not, is refused."""
    checkout.require_unchanged_tracked_files(root, COMMIT_FIRST)
    tracked = set(checkout.tracked_files(root))
    lacking = checkout.on_disk(root, [name for name in SIDE_FILES if name not in tracked])
    if lacking:
        raise CannotJudge(f"{lacking[0]} is not in the checked-out commit", (COMMIT_FIRST,))


def _closing(verdict: Verdict) -> tuple[Glyph, tuple[str, ...]]:
    """What the closing line says before its duration; no `✓` here says the gate is green."""
    if verdict.blocked:
        return Glyph.NEEDS_YOU, loosening_counts(verdict)
    if verdict.declared:
        return Glyph.CLEAN, ("every loosening declared", "only the door merges it")
    return Glyph.CLEAN, ("no loosening",)
