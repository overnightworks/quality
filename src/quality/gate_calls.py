"""The gate, CodeQL and install-action calls a checkout's workflows make and the pin they name: each job-level reusable
call of quality's `gate.yml` and `codeql.yml` and each step that uses its install action, with the release its line
names, and what those calls pin of the gate."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from yaml.nodes import ScalarNode

from quality.checkout import (
    GATE_REPOSITORY,
    RELEASE_TAG,
    WORKFLOW_DIRECTORY,
    Unread,
    commit_of,
    is_quality_checkout,
    release_order,
    tracked_files,
    work_tree_top,
    workflow_texts,
)
from quality.report import Instruction, Reason
from quality.workflow_document import (
    BLOCK_STYLES,
    LOCAL_PREFIXES,
    UnreadableWorkflow,
    composed_document,
    job_calls,
    step_calls,
)

# The caller contract's job id (gate.yml's first lines): GitHub names each gate job's check `quality / <job>`.
CALLER_JOB = "quality"
VERDICT_CHECK = f"{CALLER_JOB} / verdict"
GATE_PATH = f"{WORKFLOW_DIRECTORY}/gate.yml"
CODEQL_PATH = f"{WORKFLOW_DIRECTORY}/codeql.yml"
INSTALL_PATH = ".github/actions/install"
RELEASE_COMMENT = re.compile(rf"\s+# ?(?P<release>{RELEASE_TAG.pattern})\s*")
SHORT_COMMIT = 7
LINE_BREAKS = re.compile("[\r\n\x85\u2028\u2029]")
PIN_FORM = "as docs/gate.md shows: @<commit sha> # v<tag>"
NOT_PINNED_STEP = Instruction(f"pin the gate {PIN_FORM}")


@dataclass(frozen=True)
class Call:
    """One `uses:` of a reusable workflow of a job or of the install action of a step: the ref after `@`, None for the
    repository's own file; the workflow file it stands in; and the release the comment after it on its line names, None
    where none does."""

    ref: str | None
    workflow: str
    release: str | None


@dataclass(frozen=True)
class Workflows:
    """What a clone's workflow files say about the gate, CodeQL and the install action, read as data."""

    gate: tuple[Call, ...]
    codeql: tuple[Call, ...]
    install: tuple[Call, ...]
    unreadable: tuple[str, ...]
    absent: tuple[str, ...]

    @property
    def unknown(self) -> tuple[str, ...]:
        """The workflows whose calls are unknown: those that cannot be read and those tracked but gone from the disk."""
        return (*self.unreadable, *self.absent)


def workflows_of(texts: Mapping[str, str | Unread]) -> Workflows:
    """Parses each workflow text as data, never running anything, and keeps its job-level reusable calls and its steps
    that use the install action, with the release each call's line names."""
    gate: list[Call] = []
    codeql: list[Call] = []
    install: list[Call] = []
    unreadable: list[str] = []
    absent: list[str] = []
    for name, text in texts.items():
        if text is Unread.ABSENT:
            absent.append(name)
            continue
        if text is Unread.REFUSED:
            unreadable.append(name)
            continue
        try:
            document = composed_document(text).root
        except UnreadableWorkflow:
            unreadable.append(name)
            continue
        for uses in job_calls(document):
            release = _release_after(text, uses)
            gate.extend(calls_of(uses.value, GATE_PATH, name, release))
            codeql.extend(calls_of(uses.value, CODEQL_PATH, name, release))
        for uses in step_calls(document):
            install.extend(calls_of(uses.value, INSTALL_PATH, name, _release_after(text, uses)))
    return Workflows(tuple(gate), tuple(codeql), tuple(install), tuple(unreadable), tuple(absent))


def read_workflows(clone: Path, tracked: list[str]) -> Workflows:
    return workflows_of(workflow_texts(clone, tracked))


def _release_after(text: str, uses: ScalarNode) -> str | None:
    """The release the comment after the `uses:` value names, on the line the value ends on and with nothing after it;
    a block scalar ends on the line after its text, so none stands after it."""
    if uses.style in BLOCK_STYLES:
        return None
    rest = LINE_BREAKS.split(text[uses.end_mark.index :], maxsplit=1)[0]
    comment = RELEASE_COMMENT.fullmatch(rest)
    return comment["release"] if comment else None


def calls_of(uses: str, target: str, caller: str, release: str | None) -> list[Call]:
    """The calls `uses`, standing in the workflow file `caller`, makes of quality's `target`, a workflow file or an
    action directory given as its path from the repository's root; a slash after the path still names it, as the path of
    a pin that zizmor refuses but whose release disagreement the refusal names."""
    if uses in (f"{prefix}{target}" for prefix in LOCAL_PREFIXES):
        return [Call(None, caller, release)]
    file, _, ref = uses.partition("@")
    owner_and_repository, separator, rest = file.partition(f"/{target}")
    matches = bool(separator) and rest in ("", "/") and owner_and_repository.lower() == GATE_REPOSITORY
    return [Call(ref, caller, release)] if matches and ref else []


@dataclass(frozen=True)
class NoGatePin:
    """No tracked workflow calls quality's gate.yml."""

    def version_words(self) -> str:
        return "no workflow here calls quality's gate.yml"


@dataclass(frozen=True)
class OwnGate:
    """quality's own checkout calls its own gate.yml: the checkout judges itself."""

    def version_words(self) -> str:
        return "this checkout of quality judges itself"


@dataclass(frozen=True)
class GatePin:
    """Every gate call and install-action pin names this commit, which its line names as this release."""

    commit: str
    release: str
    workflows: tuple[str, ...]

    def version_words(self) -> str:
        return f"this repository's gate pins {self.release}"


@dataclass(frozen=True)
class UnknownGatePin:
    """The workflows do not say which release the gate runs at; `reason` says why and how to pin."""

    reason: Reason

    def version_words(self) -> str:
        return self.reason.fact


GateState = NoGatePin | OwnGate | GatePin | UnknownGatePin


def gate_pin(root: Path) -> GateState:
    """What the tracked workflows of the checkout at `root` pin of quality's gate."""
    top = work_tree_top(root)
    return gate_pin_of(workflow_texts(top, tracked_files(top)), is_quality_checkout(top))


def gate_pin_of(texts: Mapping[str, str | Unread], is_quality: bool) -> GateState:
    """What these workflow texts pin of quality's gate; a call of the repository's own gate.yml counts only in quality's
    repository, which `is_quality` says this is."""
    workflows = workflows_of(texts)
    if workflows.unknown:
        name = workflows.unknown[0]
        return UnknownGatePin(Reason(f"cannot read {name}, so the gate pin is unknown", (Instruction(f"fix {name}"),)))
    if is_quality and any(call.ref is None for call in workflows.gate):
        return OwnGate()
    gate_pins = [call for call in workflows.gate if call.ref is not None]
    if not gate_pins:
        return NoGatePin()
    pins: dict[tuple[str, str], list[str]] = {}
    for call in (*gate_pins, *(call for call in workflows.install if call.ref is not None)):
        commit = commit_of(call.ref)
        if commit is None or call.release is None:
            return UnknownGatePin(Reason(f"the gate pin in {call.workflow} is not @<commit sha> # v<tag>", (NOT_PINNED_STEP,)))
        pins.setdefault((commit, call.release), []).append(call.workflow)
    ordered = sorted(pins.items(), key=lambda pin: (release_order(pin[0][1]), pin[0][0]))
    (commit, release), workflows_pinning = ordered[0]
    if len(ordered) > 1:
        return UnknownGatePin(Reason(_two_pins_words(ordered[0], ordered[1]), (Instruction("pin one release in every workflow"),)))
    return GatePin(commit, release, tuple(sorted(set(workflows_pinning))))


def _pin_words(release: str, commit: str | None) -> str:
    """The release, with its short commit beside it where another pin names the same release at another commit."""
    return release if commit is None else f"{release} ({commit[:SHORT_COMMIT]})"


def _two_pins_words(first: tuple[tuple[str, str], list[str]], second: tuple[tuple[str, str], list[str]]) -> str:
    """The refusal's fact for two pins, each with its earliest workflow; a release both name by comment shows its commit."""
    (commit, release), workflows = first
    (other_commit, other), other_workflows = second
    same_release = release == other
    pinned = _pin_words(release, commit if same_release else None)
    other_pinned = _pin_words(other, other_commit if same_release else None)
    return f"the workflows pin {pinned} in {min(workflows)} and {other_pinned} in {min(other_workflows)}"
