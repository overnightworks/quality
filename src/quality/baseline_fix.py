from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path

from quality import (
    adapter_imports,
    baseline_file,
    checkout,
    clones,
    job_timeout,
    layout,
    process,
    ratchet,
    ratchet_follow,
    repository,
    spec_citations,
    spec_definitions,
    twins,
)
from quality.config import GeneratedFile, SpecCitationDeclarations
from quality.output import SEPARATOR, counted
from quality.report import CannotJudge, Instruction, Note, NoteEvent
from quality.rules import Rule

AdapterCounts = Callable[[], Mapping[str, int] | None]
_Lineage = tuple[baseline_file.Baseline, ratchet.Renames]
RULES_READ_THROUGH = frozenset({Rule.JOB_TIMEOUT})

PLANNED_EVENT = {
    NoteEvent.LOWERED: NoteEvent.LOWER,
    NoteEvent.DROPPED: NoteEvent.DROP,
    NoteEvent.MOVED: NoteEvent.MOVE,
    NoteEvent.RECORDED: NoteEvent.RECORD,
}


def _require_whole_history(root: Path) -> None:
    if checkout.is_shallow(root):
        raise CannotJudge("this clone is shallow, so git cannot show the ceiling is new", (checkout.UNSHALLOW_STEP,))


def _require_no_ceiling_in_git(root: Path, tracked: list[str]) -> None:
    if baseline_file.BASELINE_PATH in tracked or checkout.blobs_of(root, baseline_file.BASELINE_PATH):
        raise CannotJudge(f"{baseline_file.BASELINE_PATH} is gone from the tree but git holds it", (ratchet.RESTORE_STEP,))
    _require_whole_history(root)


def _require_no_table_in_git(root: Path, tracked: list[str], table: str) -> None:
    name = baseline_file.BASELINE_PATH
    revisions = [f":{name}"] if name in tracked else []
    revisions += checkout.blobs_of(root, name)
    try:
        held = any(baseline_file.holds_table(checkout.blob(root, revision), table) for revision in revisions)
    except baseline_file.SizeError as error:
        raise CannotJudge(str(error), (ratchet.RESTORE_STEP,)) from error
    if held:
        raise CannotJudge(f"{name} lost its [{table}] table, which git holds", (ratchet.RESTORE_STEP,))
    _require_whole_history(root)


def written(root: Path, fix: ratchet.CeilingFix, write: bool) -> ratchet.CeilingFix:
    """The ceiling rendered, so one no file can hold refuses a dry run too; written, when it changed or its text
    is not the file's, only where `write` is set."""
    try:
        text = baseline_file.render_baseline(fix.ceiling)
        if not fix.changed:
            fix = replace(fix, text_differs=repository.read_text(root, baseline_file.BASELINE_PATH) != text)
        if fix.changed and write:
            repository.write_text(root, baseline_file.BASELINE_PATH, text)
    except (repository.RepositoryFileError, baseline_file.SizeError) as error:
        raise CannotJudge(str(error)) from error
    return fix


def _with_what_they_held(gone: dict[baseline_file.Key, str], held: baseline_file.SizeEntries) -> dict[baseline_file.Key, str]:
    """Each gone entry's reason, then the value the ceiling held."""
    return {key: SEPARATOR.join((why, f"was {ratchet.describe_value(key.metric, held[key])}")) for key, why in gone.items()}


def _ceiling_lineage(root: Path, rerun_command: str) -> _Lineage | None:
    """The ceiling at its last commit and what git renamed from there to the index; None where no commit holds it."""
    change = checkout.last_change(root, baseline_file.BASELINE_PATH)
    if change is None:
        return None
    if not change.has_parent and checkout.is_shallow(root):
        fact = f"this clone is shallow, so git cannot show where {baseline_file.BASELINE_PATH} last changed"
        raise CannotJudge(fact, (checkout.UNSHALLOW_STEP,))
    where = f"{baseline_file.BASELINE_PATH} at its last commit {change.commit}"
    try:
        text = process.read_blob(root, change.commit, baseline_file.BASELINE_PATH, f"cannot read {where}", f"cannot read {where}")
    except process.ProcessError as error:
        raise CannotJudge(str(error)) from error
    if text is None:
        return None
    try:
        committed = baseline_file.load_baseline(text)
    except baseline_file.SizeError as error:
        repair = Instruction(f"commit the repaired {baseline_file.BASELINE_PATH}, then run {rerun_command} again")
        raise CannotJudge(f"the ceiling at its last commit {change.commit}: {error}", (repair,)) from error
    return committed, ratchet.renames_of(checkout.renamed_since(root, change.commit))


def _followed(tracked: list[str], lineage: _Lineage | None, held: baseline_file.Baseline) -> ratchet.CeilingFix:
    if lineage is None:
        return ratchet.CeilingFix(held, ())
    committed, renames = lineage
    return ratchet_follow.follow_renames(held, committed, renames, frozenset(tracked))


def _marked_moves(root: Path, tracked: list[str], sources: dict[str, bytes], renames: ratchet.Renames) -> dict[str, str]:
    """The renames that move a test module carrying the registered mark, read from the sources the fix measures and the
    working tree."""

    def read(path: str) -> str | None:
        return sources[path].decode("utf-8", "replace") if path in sources else checkout.judged(repository.read_text, root, path)

    return adapter_imports.with_marks(renames, read, layout.test_project_files(tracked)).marked_moves()


def _recording(
    root: Path, tracked: list[str], made: ratchet.CeilingFix, table: str, fact: str, ceiling: baseline_file.Baseline
) -> ratchet.CeilingFix:
    """The fix with a held table recorded in `ceiling`, once git is known never to have held it; a first recording
    carries the table in the ceiling alone, which its row counts, so only a later one is noted."""
    _require_no_table_in_git(root, tracked, table)
    recorded = () if made.first else (Note(baseline_file.BASELINE_PATH, NoteEvent.RECORDED, fact),)
    return replace(made, ceiling=ceiling, changes=(*made.changes, *recorded))


def _with_recorded_jobs(root: Path, tracked: list[str], made: ratchet.CeilingFix) -> ratchet.CeilingFix:
    """The fix with the job table recorded where the ceiling has none, git never held one and a judged job is debt;
    a first recording carries the table in the ceiling alone, which its row counts."""
    if made.ceiling.job_minutes is not None:
        return made
    limits = job_timeout.recordable_job_limits(root, tracked)
    if not limits:
        return made
    return _recording(root, tracked, made, baseline_file.JOB_MINUTES, counted(len(limits), baseline_file.JOB_LIMIT), replace(made.ceiling, job_minutes=limits))


def _with_spec_citations(
    root: Path, tracked: list[str], sources: dict[str, bytes], citations: SpecCitationDeclarations, made: ratchet.CeilingFix
) -> ratchet.CeilingFix:
    """The fix with the spec table made: a held table keeps only the IDs that are still defined and uncited, and never
    gains one; a ceiling without it records the table where the tree is clean and git never held one, which a first
    recording carries in the ceiling alone, as its row counts."""
    tree = spec_citations.read_tree(spec_definitions.read_markdown(root, tracked), tracked, sources, citations)
    held = made.ceiling.spec_citations
    if held is not None:
        spec_citations.require_read(tree)
        dropped = {identifier: reason for identifier in sorted(held) if (reason := tree.fall_reason(identifier))}
        changes = tuple(Note(baseline_file.BASELINE_PATH, NoteEvent.DROPPED, reason) for reason in dropped.values())
        kept = held.difference(dropped)
        return replace(made, ceiling=replace(made.ceiling, spec_citations=kept), changes=(*made.changes, *changes))
    uncited = tree.recordable()
    if uncited is None:
        return made
    fact = counted(len(uncited), baseline_file.UNCITED_SPEC_ID)
    return _recording(root, tracked, made, baseline_file.SPEC_CITATIONS, fact, replace(made.ceiling, spec_citations=uncited))


def _with_adapter_imports(
    root: Path, tracked: list[str], sources: dict[str, bytes], adapter_counts: AdapterCounts, lineage: _Lineage | None,
    made: ratchet.CeilingFix,
) -> ratchet.CeilingFix:
    """The fix with the adapter import table made: a held table follows the committed one through the moves of marked
    modules, falls to the measured counts and never gains one beyond a carried move, and a contract read that cannot
    judge refuses; a ceiling without it records the counts where a marked module exempts an import and git never held
    one, which a first recording carries in the ceiling alone, as its row counts. Without the contract nothing is
    judged or changed, not even followed, and without a table a read that cannot judge records none: the imports area
    refuses on its own."""
    held = made.ceiling.adapter_imports
    try:
        measured = adapter_counts()
    except CannotJudge:
        if held is not None:
            raise
        return made
    if measured is None:
        return made
    if held is None:
        if not measured:
            return made
        fact = counted(sum(measured.values()), baseline_file.ADAPTER_EXCEPTION)
        return _recording(root, tracked, made, baseline_file.ADAPTER_IMPORTS, fact, replace(made.ceiling, adapter_imports=dict(measured)))
    committed = None if lineage is None else lineage[0].adapter_imports
    moves = {} if committed is None else _marked_moves(root, tracked, sources, lineage[1])
    counts, changes = baseline_file.fixed_adapter_counts(held, committed, moves, measured)
    return replace(made, ceiling=replace(made.ceiling, adapter_imports=counts), changes=(*made.changes, *changes))


def _with_test_twins(root: Path, tracked: list[str], sources: dict[str, bytes], made: ratchet.CeilingFix) -> ratchet.CeilingFix:
    """The fix with the test twin table made: a held table needs every tracked test file on disk and falls to the measured
    counts, never gaining one; a ceiling without it records the counts where the tree holds a Python test file, every one
    on disk, and git never held the table, which a first recording carries in the ceiling alone, as its row counts."""
    held = made.ceiling.test_twins
    if held is not None:
        twins.require_read(sources, tracked)
        counts, changes = twins.lowered(held, tracked, sources)
        return replace(made, ceiling=replace(made.ceiling, test_twins=counts), changes=(*made.changes, *changes))
    if (recorded := twins.recordable(sources, tracked)) is None:
        return made
    fact = ", ".join(baseline_file.counted_twins(recorded))
    return _recording(root, tracked, made, baseline_file.TEST_TWINS, fact, replace(made.ceiling, test_twins=recorded))


def fix_ceiling(
    root: Path,
    tracked: list[str],
    sources: dict[str, bytes],
    held: baseline_file.Baseline | None,
    generated_files: Callable[[], tuple[GeneratedFile, ...]],
    citations: Callable[[], SpecCitationDeclarations],
    adapter_counts: AdapterCounts,
    dry_run: bool,
    rerun_command: str,
) -> ratchet.CeilingFix:
    """The ceiling lowered, or recorded where git never held one; the caller writes it."""
    tree = ratchet.measure(sources)
    ratchet.complete(tree)
    # read after the tree is judged complete, so that refusal comes first
    generated, declared = generated_files(), citations()
    measurements = ratchet.without_generated(tree, generated).measurements
    pairs = clones.find_pairs(sources).pairs
    if held is None:
        _require_no_ceiling_in_git(root, tracked)
        first = ratchet.CeilingFix(baseline_file.Baseline(ratchet.debt(measurements), pairs), (), first=True)
        recorded = _with_spec_citations(root, tracked, sources, declared, _with_recorded_jobs(root, tracked, first))
        adapted = _with_adapter_imports(root, tracked, sources, adapter_counts, None, recorded)
        return _with_test_twins(root, tracked, sources, adapted)
    if held.clones is None:
        _require_no_table_in_git(root, tracked, baseline_file.CLONES)
    lineage = _ceiling_lineage(root, rerun_command)
    followed = _followed(tracked, lineage, held)  # renames first, so a renamed file's entries move instead of falling as gone
    gone = ratchet.gone_entries(followed.ceiling.size, measurements, frozenset(tracked), generated)
    if dry_run:
        gone = _with_what_they_held(gone, followed.ceiling.size)
    lowered = ratchet.lower_ceiling(followed.ceiling, measurements, pairs, gone)
    jobs = job_timeout.lower_job_entries(root, tracked, lowered.ceiling)
    changes = (*followed.changes, *lowered.changes, *jobs.changes)
    recorded_jobs = _with_recorded_jobs(root, tracked, replace(jobs, changes=changes))
    cited = _with_spec_citations(root, tracked, sources, declared, recorded_jobs)
    adapted = _with_adapter_imports(root, tracked, sources, adapter_counts, lineage, cited)
    return _with_test_twins(root, tracked, sources, adapted)


def reported(fix: ratchet.CeilingFix, planned: bool) -> ratchet.CeilingFix:
    """The fix whose changes the debt rows list: done, or under a dry run planned."""
    if not planned:
        return fix
    return replace(fix, changes=tuple(replace(change, event=PLANNED_EVENT[change.event]) for change in fix.changes))
