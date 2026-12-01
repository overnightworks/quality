"""`job-timeout`: every job of a workflow a pull request or a push to main triggers, and of the workflows those call through a
local `uses:`, declares `timeout-minutes` as a plain number of at most 15, or of the whole minutes its baseline entry holds.
`--fix` lowers and records its `[job_minutes]` table from the jobs this rule judges."""

import math
import re
from collections.abc import Iterator
from dataclasses import replace
from decimal import Decimal
from enum import Enum, auto
from pathlib import Path, PurePosixPath

from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode

from quality import checkout
from quality.baseline_file import FIX_COMMAND, Baseline, JobKey, JobMinutes
from quality.output import SEPARATOR
from quality.ratchet import CeilingFix
from quality.report import CannotJudge, Finding, FindingEvent, Note, NoteEvent, RuleResult
from quality.rules import Rule
from quality.workflow_document import (
    PUSH_FILTER_KEYS,
    Document,
    Job,
    UnfollowableCall,
    UnreadableTrigger,
    guarded,
    hidden,
    hides_keys,
    jobs,
    line_of,
    mapping_entries,
    mapping_values,
    parsed,
    pull_request_events,
    pushes_to_main,
    reached_workflows,
    readable_workflows,
    unreadable,
)

MAXIMUM_MINUTES = 15
TIMEOUT_KEY = "timeout-minutes"
MINUTES = re.compile(r"\d+(?:\.\d+)?", re.ASCII)
SET_TIMEOUT_FIX = f"set {TIMEOUT_KEY} to a number of at most {MAXIMUM_MINUTES}"
LOWER_TIMEOUT_FIX = f"lower {TIMEOUT_KEY} to {MAXIMUM_MINUTES} or less"
RECORD_TIMEOUT_FIX = f"{LOWER_TIMEOUT_FIX}, or run {FIX_COMMAND} to record it"


class Unmeasured(Enum):
    """Why a held entry has no limit to be measured against."""

    UNREADABLE = auto()
    ABSENT = auto()


Limits = dict[JobKey, int | Unmeasured]


class Fall(Enum):
    """What a held entry does against its job: it stands, falls to the job's limit, which is debt, or goes."""

    STANDS = auto()
    LOWERS = auto()
    LIMIT_IS_NO_DEBT = auto()
    ENTRY_IS_NO_DEBT = auto()
    JOB_IS_GONE = auto()


UNMEASURED_FALL_REASONS = {Fall.ENTRY_IS_NO_DEBT: "has no debt", Fall.JOB_IS_GONE: "is gone"}


def _fall_of(entry: int, limit: int | Unmeasured) -> Fall:
    """The one decision whether a held entry can fall, for the rule's findings and the fix alike; a job whose limit
    cannot be read leaves its entry standing."""
    if limit is Unmeasured.UNREADABLE:
        return Fall.STANDS
    if entry <= MAXIMUM_MINUTES:
        return Fall.ENTRY_IS_NO_DEBT
    if limit is Unmeasured.ABSENT:
        return Fall.JOB_IS_GONE
    if limit >= entry:
        return Fall.STANDS
    return Fall.LOWERS if limit > MAXIMUM_MINUTES else Fall.LIMIT_IS_NO_DEBT


def check_job_timeouts(root: Path, tracked: list[str], baseline: Baseline | None) -> RuleResult:
    """Every job of a workflow a pull request or a push to main triggers, and of the local workflows those call, judged
    against the baseline's job limits; the extent is the number of jobs the held `[job_minutes]` table holds."""
    table = baseline.job_minutes if baseline else None
    held = table or {}
    debt = {key: minutes for key, minutes in held.items() if minutes > MAXIMUM_MINUTES}
    new_debt_fix = RECORD_TIMEOUT_FIX if table is None else LOWER_TIMEOUT_FIX
    judged = _judged_jobs(root, tracked)
    findings: list[Finding] = []
    for name, document, job in judged:
        findings.extend(_limit_findings(name, document, job, debt.get(JobKey(name, job.id)), new_debt_fix))
    findings.extend(_unmeasured_entries(held, _limits(judged)))
    return RuleResult(findings, len(held), False)


def lower_job_entries(root: Path, tracked: list[str], held: Baseline) -> CeilingFix:
    """The held job entries lowered to their jobs' rounded-up limits and dropped where they are no debt or their job is
    gone, from the jobs the rule judges; an entry whose job's limit cannot be read stands, and nothing rises or enters.
    A table with no entry reads no workflow."""
    entries = held.job_minutes
    if not entries:
        return CeilingFix(held, ())
    limits = _limits(_judged_jobs(root, tracked))
    kept, changes = dict(entries), []
    for key in sorted(entries):
        fall = _entry_fall(key, entries[key], limits.get(key, Unmeasured.ABSENT))
        if fall is not None:
            note, lowered = fall
            changes.append(note)
            if lowered is None:
                del kept[key]
            else:
                kept[key] = lowered
    return CeilingFix(replace(held, job_minutes=kept), tuple(changes))


def recordable_job_limits(root: Path, tracked: list[str]) -> JobMinutes:
    """The jobs the rule judges whose limit is debt, each at its rounded-up limit: what a table recorded now holds.
    No job where a workflow the rule must read cannot be read, because a table once held never gains an entry and so
    could not be completed; the rule reports that file itself."""
    try:
        limits = _limits(_judged_jobs(root, tracked))
    except CannotJudge:
        return {}
    return {key: limit for key, limit in limits.items() if isinstance(limit, int) and limit > MAXIMUM_MINUTES}


def _entry_fall(key: JobKey, entry: int, limit: int | Unmeasured) -> tuple[Note, int | None] | None:
    """The note of an entry that falls and the value it falls to, None where it goes; None where it stands."""
    fall = _fall_of(entry, limit)
    match fall:
        case Fall.STANDS:
            return None
        case Fall.LOWERS:
            return Note(key.path, NoteEvent.LOWERED, f"job {key.job} {entry} → {limit} minutes"), limit
        case Fall.LIMIT_IS_NO_DEBT:
            lowered = f"job {key.job} {entry} → {limit} minutes"
            return Note(key.path, NoteEvent.DROPPED, SEPARATOR.join((lowered, f"debt from {MAXIMUM_MINUTES + 1} minutes"))), None
    return Note(key.path, NoteEvent.DROPPED, f"job {key.job} {UNMEASURED_FALL_REASONS[fall]} · was {entry} minutes"), None


def _limits(judged: list[tuple[str, Document, Job]]) -> Limits:
    return {JobKey(name, job.id): _job_debt(name, document, job) for name, document, job in judged}


def _judged_jobs(root: Path, tracked: list[str]) -> list[tuple[str, Document, Job]]:
    """Each job the rule judges with its file's document: the jobs of the roots and of what they call that are no call."""
    read = {name: _root_document(name, text) for name, text in readable_workflows(root, tracked)}
    documents = {name: read.get(name) for name in tracked if checkout.is_workflow(PurePosixPath(name))}
    roots = frozenset(name for name, document in read.items() if _is_root(name, document))
    return [
        (name, documents[name], job)
        for name in _reached(documents, roots)
        for job in jobs(name, documents[name])
        if "uses" not in mapping_values(job.mapping)
    ]


def _unmeasured_entries(held: JobMinutes, limits: Limits) -> Iterator[Finding]:
    """Each entry that can fall with no limit to measure: an entry that is no debt, unless its job is there with a limit
    that cannot be read, and a debt entry whose job is gone."""
    for key in sorted(held):
        reason = UNMEASURED_FALL_REASONS.get(_fall_of(held[key], limits.get(key, Unmeasured.ABSENT)))
        if reason is not None:
            fact = f"job {key.job} {reason} · ceiling {held[key]}"
            yield Finding(Rule.JOB_TIMEOUT, key.path, None, fact, FIX_COMMAND, event=FindingEvent.CAN_FALL)


def _root_document(name: str, text: str) -> Document:
    """The parsed workflow; one whose `push` filters an alias or a merge key could hide cannot be judged."""
    document = parsed(name, text)
    if _hides_push(document, mapping_values(document.root).get("on")):
        raise hidden(name)
    return document


def _hides_push(document: Document, triggers: Node | None) -> bool:
    push = mapping_values(triggers).get("push")
    if push is None:
        return False
    if document.is_alias(push) or hides_keys(document, push):
        return True
    filters = mapping_values(push)
    return any(_hides_items(document, filters[key]) for key in PUSH_FILTER_KEYS if key in filters)


def _hides_items(document: Document, node: Node) -> bool:
    items = node.value if isinstance(node, SequenceNode) else []
    return document.is_alias(node) or any(document.is_alias(item) for item in items)


def _is_root(name: str, document: Document) -> bool:
    try:
        pushes = pushes_to_main(document)
    except UnreadableTrigger as error:
        raise unreadable(name, error.reason) from error
    return pushes or bool(pull_request_events(document))


def _reached(documents: dict[str, Document | None], roots: frozenset[str]) -> list[str]:
    try:
        return reached_workflows(documents, roots, lambda name: _called_files(name, documents[name]))
    except UnfollowableCall as error:
        raise unreadable(error.caller, f"it calls {error.uses}, which {error.because}") from error


def _called_files(name: str, document: Document) -> list[str]:
    calls = (guarded(name, document, mapping_values(job.mapping).get("uses")) for job in jobs(name, document))
    return [call.value for call in calls if isinstance(call, ScalarNode)]


def _limit_findings(name: str, document: Document, job: Job, ceiling: int | None, new_debt_fix: str) -> Iterator[Finding]:
    """The job's finding against the debt entry that holds it, if any; a job with no entry that is debt is new debt,
    whose fix is `new_debt_fix`."""

    def finding(event: FindingEvent, line: int, fact: str, fix: str) -> Finding:
        return Finding(Rule.JOB_TIMEOUT, name, line, fact, fix, event=event)

    limit, minutes = _read_limit(name, document, job.mapping)
    if limit is None:
        yield finding(FindingEvent.MISSING, line_of(job.key), f"job {job.id} has no {TIMEOUT_KEY}", SET_TIMEOUT_FIX)
        return
    key, value = limit
    if minutes is None:
        fact = f"job {job.id} has a {TIMEOUT_KEY} that is not a number above zero"
        yield finding(FindingEvent.INVALID, line_of(key), fact, SET_TIMEOUT_FIX)
        return
    debt = _debt_minutes(minutes)
    given = f"job {job.id} has {TIMEOUT_KEY} {value.value}"
    if ceiling is None and debt > MAXIMUM_MINUTES:
        yield finding(FindingEvent.NEW_DEBT, line_of(key), f"{given} · limit {MAXIMUM_MINUTES}", new_debt_fix)
    elif ceiling is not None and debt > ceiling:
        yield finding(FindingEvent.GREW, line_of(key), f"{given} · ceiling {ceiling}", f"bring it back to {ceiling} or below")
    elif ceiling is not None and _fall_of(ceiling, debt) is not Fall.STANDS:
        yield finding(FindingEvent.CAN_FALL, line_of(key), f"{given} · ceiling {ceiling}", FIX_COMMAND)


def _read_limit(name: str, document: Document, mapping: MappingNode) -> tuple[tuple[Node, Node] | None, Decimal | None]:
    """The job's `timeout-minutes` key and value, and the minutes the value spells, each None where there is none."""
    limit = mapping_entries(mapping).get(TIMEOUT_KEY)
    return limit, None if limit is None else _minutes(guarded(name, document, limit[1]))


def _job_debt(name: str, document: Document, job: Job) -> int | Unmeasured:
    """The whole minutes the job's limit counts as debt, unmeasured where the limit is missing or invalid."""
    minutes = _read_limit(name, document, job.mapping)[1]
    return Unmeasured.UNREADABLE if minutes is None else _debt_minutes(minutes)


def _debt_minutes(limit: Decimal) -> int:
    """The whole minutes a limit counts as debt: rounded up, so 17.5 is held by an entry of 18."""
    return math.ceil(limit)


def _minutes(value: Node | None) -> Decimal | None:
    """The limit a plain scalar spells as a decimal number above zero, else None."""
    if not isinstance(value, ScalarNode) or value.style or not MINUTES.fullmatch(value.value):
        return None
    return Decimal(value.value) or None
