"""A tracked workflow as quality reads it: its text, the node tree the one YAML loader composes with where an alias stood, the
events that trigger it (a pull request, a push to main), the workflows it reaches through a local `uses:`, the one guarded
walk over its jobs, steps and `env:` mappings, a `run:` script's physical lines, the job names a run lists, the comment marker
that clears a finding, and the `run:` steps of the workflows a pull request triggers. An alias or a merge key that could hide
what a rule reads, and a `jobs` or a job that is no mapping, make the workflow one the rules cannot judge. The module reads
text only; its callers judge what it yields."""

import fnmatch
import re
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path, PurePosixPath

import yaml

from quality import checkout
from quality.checkout import DEFAULT_BRANCH, is_workflow
from quality.report import CannotJudge, Instruction
from quality.rules import Rule
from quality.run_script import ScriptLine, logical_lines

MERGE_KEY = "<<"
LOCAL_PREFIXES = ("./", "$/")
NULL_WORDS = frozenset({"", "~", "null", "Null", "NULL"})
LITERAL_BLOCK_STYLE = "|"
BLOCK_STYLES = frozenset({LITERAL_BLOCK_STYLE, ">"})
RUN_EXPRESSION = re.compile(r"\$\{\{.*?\}\}")
DYNAMIC_EXPRESSION = "$EXPRESSION"


class _AliasMarkingLoader(yaml.BaseLoader):
    """A loader whose alias is a node of its own, standing where the alias stands, so a comment is read after the alias
    and never after its anchor; `alias_starts` holds where each alias stood."""

    def __init__(self, stream: str) -> None:
        super().__init__(stream)
        self.alias_starts: set[int] = set()

    def compose_node(self, parent: yaml.Node | None, index: object) -> yaml.Node | None:
        alias = self.peek_event() if self.check_event(yaml.AliasEvent) else None
        node = super().compose_node(parent, index)
        if alias is None or node is None:
            return node
        self.alias_starts.add(alias.start_mark.index)
        return _standing_at(node, alias)


def _standing_at(node: yaml.Node, alias: yaml.Event) -> yaml.Node:
    """A node of the anchored node's kind and content, marked as standing where `alias` stands."""
    if isinstance(node, yaml.ScalarNode):
        return yaml.ScalarNode(node.tag, node.value, alias.start_mark, alias.end_mark, style="")
    return type(node)(node.tag, list(node.value), alias.start_mark, alias.end_mark, flow_style=node.flow_style)


@dataclass(frozen=True)
class Document:
    """A workflow's node tree, and where in its text an alias stood."""

    root: yaml.Node | None
    alias_starts: frozenset[int]

    def is_alias(self, node: yaml.Node) -> bool:
        return node.start_mark.index in self.alias_starts


def _construct(loader: yaml.BaseLoader) -> None:
    try:
        loader.get_single_data()
    finally:
        loader.dispose()


class UnreadableWorkflow(Exception):
    """The loader refuses a workflow's text."""


def composed_document(text: str) -> Document:
    """The document's node tree, once the loader has accepted the text, so a text it refuses is refused here too and
    never read through the copies the alias marking makes."""
    try:
        # BaseLoader keeps scalars strings, so no conversion can fail; ValueError is the scanner's chr() on a \U escape past U+10FFFF
        _construct(yaml.BaseLoader(text))
        loader = _AliasMarkingLoader(text)
        try:
            return Document(loader.get_single_node(), frozenset(loader.alias_starts))
        finally:
            loader.dispose()
    except (yaml.YAMLError, RecursionError, ValueError) as error:
        raise UnreadableWorkflow(str(error)) from error


def mapping_entries(node: object) -> dict[str, tuple[yaml.ScalarNode, yaml.Node]]:
    """A mapping node's scalar keys with their key node and value, the last of a repeated key winning, as the loader's dict keeps it."""
    if not isinstance(node, yaml.MappingNode):
        return {}
    return {key.value: (key, value) for key, value in node.value if isinstance(key, yaml.ScalarNode)}


def mapping_values(node: object) -> dict[str, yaml.Node]:
    return {name: value for name, (_, value) in mapping_entries(node).items()}


class PullRequestEvent(StrEnum):
    """The events whose runs belong to a pull request."""

    PULL_REQUEST = "pull_request"
    PULL_REQUEST_TARGET = "pull_request_target"
    PULL_REQUEST_REVIEW = "pull_request_review"


def pull_request_events(document: Document) -> frozenset[PullRequestEvent]:
    """The pull-request events a workflow's `on:` names, as a string, a list or the keys of a mapping."""
    triggers = mapping_values(document.root).get("on")
    if isinstance(triggers, yaml.ScalarNode):
        names = {triggers.value}
    elif isinstance(triggers, yaml.SequenceNode):
        names = {item.value for item in triggers.value if isinstance(item, yaml.ScalarNode)}
    else:
        names = set(mapping_values(triggers))
    return frozenset(event for event in PullRequestEvent if event.value in names)


class UnreadableTrigger(Exception):
    """A `push:` the reader cannot take to its end; `reason` says which part."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def pushes_to_main(document: Document) -> bool:
    """Whether the workflow's `on:` names `push` in a way that can run for the default branch: the bare event, or a
    mapping whose `branches` match it or whose `branches-ignore` leave it; a mapping with only `tags` does not. A pattern
    matches as `fnmatch` reads it with `**` as `*`; a `!` pattern is not read, so the reading errs toward a root. A `push`
    that is neither empty nor a mapping, and a filter that is not a string or a list of strings, are refused."""
    triggers = mapping_values(document.root).get("on")
    if isinstance(triggers, yaml.ScalarNode):
        return triggers.value == "push"
    if isinstance(triggers, yaml.SequenceNode):
        return any(isinstance(item, yaml.ScalarNode) and item.value == "push" for item in triggers.value)
    push = mapping_values(triggers).get("push")
    if push is None:
        return False
    if isinstance(push, yaml.MappingNode):
        return _filters_admit_default_branch(mapping_values(push))
    if isinstance(push, yaml.ScalarNode) and not push.style and push.value in NULL_WORDS:
        return True
    raise UnreadableTrigger("push is neither empty nor a mapping")


def _patterns(filters: Mapping[str, yaml.Node], key: str) -> list[str] | None:
    """The patterns of a push filter: a string is one pattern; None where the filter is not given."""
    node = filters.get(key)
    if node is None:
        return None
    items = node.value if isinstance(node, yaml.SequenceNode) else [node]
    if not all(isinstance(item, yaml.ScalarNode) for item in items):
        raise UnreadableTrigger(f"{key} is not a string or a list of strings")
    return [item.value for item in items]


def _matches_default_branch(pattern: str) -> bool:
    return fnmatch.fnmatchcase(DEFAULT_BRANCH, pattern.replace("**", "*"))


PUSH_FILTER_KEYS = ("branches", "branches-ignore", "tags")


def _filters_admit_default_branch(filters: Mapping[str, yaml.Node]) -> bool:
    branches, ignored, tags = (_patterns(filters, key) for key in PUSH_FILTER_KEYS)
    if branches is not None:
        return any(_matches_default_branch(pattern) for pattern in branches if not pattern.startswith("!"))
    if ignored is not None:
        return not any(_matches_default_branch(pattern) for pattern in ignored)
    return tags is None


class UnfollowableCall(Exception):
    """A local `uses:` of a judged workflow that names no tracked workflow in the tree."""

    def __init__(self, caller: str, uses: str, because: str) -> None:
        super().__init__(f"{caller} calls {uses}, which {because}")
        self.caller = caller
        self.uses = uses
        self.because = because


def reached_workflows(
    documents: Mapping[str, Document | None], roots: Collection[str], local_calls: Callable[[str], Iterable[str]]
) -> list[str]:
    """The roots and every workflow they call through a local `uses:`, each once, in the order of `documents`, which
    maps each tracked workflow to its document, None for one gone from the tree. `local_calls` gives the `uses:` values
    of a judged workflow; one that names no tracked workflow in the tree is refused."""
    judged_names: set[str] = set()
    pending = [name for name in documents if name in roots]
    while pending:
        caller = pending.pop()
        if caller in judged_names:
            continue
        judged_names.add(caller)
        pending.extend(_called(documents, caller, uses) for uses in local_calls(caller) if uses.startswith(LOCAL_PREFIXES))
    return [name for name in documents if name in judged_names]


def _called(documents: Mapping[str, Document | None], caller: str, uses: str) -> str:
    """The tracked workflow a local `uses:` names, which the tree holds."""
    path = uses.removeprefix(next(prefix for prefix in LOCAL_PREFIXES if uses.startswith(prefix)))
    if not is_workflow(PurePosixPath(path)) or str(PurePosixPath(path)) != path:
        raise UnfollowableCall(caller, uses, "is no workflow file of the workflow folder")
    if path not in documents:
        raise UnfollowableCall(caller, uses, "is not a tracked workflow")
    if documents[path] is None:
        raise UnfollowableCall(caller, uses, "is not in the tree")
    return path


def job_calls(document: object) -> Iterator[yaml.ScalarNode]:
    for job in mapping_values(mapping_values(document).get("jobs")).values():
        uses = mapping_values(job).get("uses")
        if isinstance(uses, yaml.ScalarNode):
            yield uses


def step_calls(document: object) -> Iterator[yaml.ScalarNode]:
    """The `uses:` value of every step of every job."""
    for job in mapping_values(mapping_values(document).get("jobs")).values():
        listed = mapping_values(job).get("steps")
        for step in listed.value if isinstance(listed, yaml.SequenceNode) else []:
            uses = mapping_values(step).get("uses")
            if isinstance(uses, yaml.ScalarNode):
                yield uses


def unreadable(name: str, reason: str) -> CannotJudge:
    return CannotJudge(f"cannot read {name}: {reason}", (Instruction(f"fix {name}"),))


def hidden(name: str) -> CannotJudge:
    return unreadable(name, "an alias or a merge key can hide what the rule reads")


def readable_workflows(root: Path, tracked: list[str]) -> Iterator[tuple[str, str]]:
    return readable(checkout.workflow_texts(root, tracked))


def readable(texts: Mapping[str, str | checkout.Unread]) -> Iterator[tuple[str, str]]:
    """Each workflow with its text; one gone from the tree is skipped and one the reader refuses cannot be judged."""
    for name, text in texts.items():
        if text is checkout.Unread.REFUSED:
            raise unreadable(name, "the file cannot be read")
        if text is not checkout.Unread.ABSENT:
            yield name, text


def composed(name: str, text: str) -> Document:
    try:
        return composed_document(text)
    except UnreadableWorkflow as error:
        raise unreadable(name, "it is no YAML quality can read") from error


def parsed(name: str, text: str) -> Document:
    """The parsed workflow; one whose top mapping or `on:` an alias or a merge key could hide the keys of cannot be judged."""
    document = composed(name, text)
    top = mapping_entries(document.root)
    triggers = top.get("on")
    hidden_at_top = hides_keys(document, document.root)
    hidden_in_triggers = triggers is not None and _hides_events(document, triggers[1])
    if hidden_at_top or hidden_in_triggers:
        raise hidden(name)
    return document


def hides_keys(document: Document, mapping: yaml.Node | None) -> bool:
    """Whether a merge key stands in the mapping, or an alias stands as one of its keys."""
    entries = mapping_entries(mapping)
    return MERGE_KEY in entries or any(document.is_alias(key) for key, _ in entries.values())


def _hides_events(document: Document, triggers: yaml.Node) -> bool:
    if document.is_alias(triggers):
        return True
    if isinstance(triggers, yaml.SequenceNode):
        return any(document.is_alias(item) for item in triggers.value)
    return hides_keys(document, triggers)


def guarded(name: str, document: Document, node: yaml.Node | None) -> yaml.Node | None:
    """The node, unless an alias or a merge key could hide the script it leads to."""
    if node is not None and (document.is_alias(node) or hides_keys(document, node)):
        raise hidden(name)
    return node


def scalar_text(node: yaml.ScalarNode) -> str:
    """A block scalar is read by its content: the loader keeps its final line breaks, which `>-` would drop."""
    return node.value.rstrip("\n") if node.style in BLOCK_STYLES else node.value


def scalar_at(name: str, document: Document, node: yaml.Node | None, *keys: str) -> str | None:
    """The text of the scalar at the key path below `node`; None where a key is missing or the node there is not a scalar."""
    for key in keys:
        node = guarded(name, document, mapping_values(node).get(key))
    return scalar_or_none(node)


def scalar_or_none(node: yaml.Node | None) -> str | None:
    """The node's text when it is a scalar, else None."""
    return scalar_text(node) if isinstance(node, yaml.ScalarNode) else None


def line_of(node: yaml.Node) -> int:
    return node.start_mark.line + 1


@dataclass(frozen=True)
class Job:
    """An entry of `jobs`: its id, the node of its id and its mapping."""

    id: str
    key: yaml.ScalarNode
    mapping: yaml.MappingNode


def jobs(name: str, document: Document) -> list[Job]:
    """The entries of `jobs`, which an alias or a merge key could hide, and each of which must be a mapping."""
    top = guarded(name, document, document.root)
    entries = guarded(name, document, mapping_values(top).get("jobs"))
    if entries is None:
        return []
    if not isinstance(entries, yaml.MappingNode):
        raise unreadable(name, "jobs is not a mapping")
    found = []
    for job_id, (key, job) in mapping_entries(entries).items():
        if not isinstance(guarded(name, document, job), yaml.MappingNode):
            raise unreadable(name, f"job {job_id} is not a mapping")
        found.append(Job(job_id, key, job))
    return found


def steps(name: str, document: Document, job: Job) -> list[yaml.Node]:
    """The steps of the job, each of which an alias or a merge key could hide."""
    listed = guarded(name, document, mapping_values(job.mapping).get("steps"))
    return [guarded(name, document, step) for step in listed.value] if isinstance(listed, yaml.SequenceNode) else []


def listed_name(name: str, document: Document, job: Job) -> str | None:
    """The name the run lists for the job: its `name:` when it is a plain string, else its id. A `name:` that holds an expression is no name the run lists, so it gives None."""
    label = guarded(name, document, mapping_values(job.mapping).get("name"))
    if label is None:
        return job.id
    return label.value if isinstance(label, yaml.ScalarNode) and label.value and "${{" not in label.value else None


def job_names(root: Path, tracked: list[str]) -> frozenset[str]:
    """The names the run lists for the jobs of every tracked workflow, as `listed_name` gives them."""
    names: set[str] = set()
    for name, text in readable_workflows(root, tracked):
        document = parsed(name, text)
        names.update(listed for job in jobs(name, document) if (listed := listed_name(name, document, job)) is not None)
    return frozenset(names)


def run_steps(name: str, document: Document) -> Iterator[tuple[yaml.Node, yaml.ScalarNode]]:
    """Every step of every job that has a `run:`, with that `run:`."""
    for job in jobs(name, document):
        yield from job_run_steps(name, document, job)


def job_run_steps(name: str, document: Document, job: Job) -> Iterator[tuple[yaml.Node, yaml.ScalarNode]]:
    """Every step of the job that has a `run:`, with that `run:`, in step order."""
    for step in steps(name, document, job):
        run = mapping_values(step).get("run")
        if run is not None:
            yield step, _script(name, document, run)


def _script(name: str, document: Document, run: yaml.Node) -> yaml.ScalarNode:
    if document.is_alias(run):
        raise hidden(name)
    if not isinstance(run, yaml.ScalarNode):
        raise unreadable(name, "run is not a string")
    return run


def physical_lines(run: yaml.ScalarNode) -> list[tuple[str, int]]:
    """The value line by line, as the shell reads it; a literal block scalar keeps each file line, any other style the first."""
    lines = run.value.split("\n")
    if run.style == LITERAL_BLOCK_STYLE:
        first = run.start_mark.line + 2
        return [(RUN_EXPRESSION.sub(DYNAMIC_EXPRESSION, line), first + offset) for offset, line in enumerate(lines[: len(lines) - run.value.endswith("\n")])]
    first = run.start_mark.line + (2 if run.style == ">" else 1)
    return [(RUN_EXPRESSION.sub(DYNAMIC_EXPRESSION, line), first) for line in lines]


@dataclass(frozen=True)
class RunScript:
    """A `run:` step of a workflow: the step's mapping, its `run:` and its script's logical lines."""

    step: yaml.Node
    run: yaml.ScalarNode
    lines: tuple[ScriptLine, ...]


def run_scripts(name: str, document: Document) -> Iterator[RunScript]:
    """Every `run:` step of the workflow with its script read line by line; the walk the rules over `run:` scripts share."""
    for step, run in run_steps(name, document):
        yield RunScript(step, run, tuple(logical_lines(physical_lines(run))))


@dataclass(frozen=True)
class PullRequestRunStep:
    """A `run:` step of a workflow a pull request triggers: the workflow's name and document, the step's mapping and its script's logical lines."""

    workflow: str
    document: Document
    step: yaml.Node
    lines: tuple[ScriptLine, ...]


def pull_request_run_steps(root: Path, tracked: list[str]) -> Iterator[PullRequestRunStep]:
    """Every `run:` step of every workflow a pull request triggers, its script read line by line."""
    for name, text in readable_workflows(root, tracked):
        document = parsed(name, text)
        if pull_request_events(document):
            yield from (PullRequestRunStep(name, document, script.step, script.lines) for script in run_scripts(name, document))


def pull_request_workflows(texts: Mapping[str, str | checkout.Unread]) -> list[str]:
    """The paths of the workflows a pull request triggers among `texts` (`checkout.workflow_texts`' mapping), in its order."""
    return [name for name, text in readable(texts) if pull_request_events(parsed(name, text))]


def environment_values(name: str, document: Document, variables: Collection[str]) -> Iterator[tuple[str, str, int]]:
    """Each of the `variables` in an `env:` mapping of the workflow, a job or a step, with its text and line; an alias or a merge key that could hide one cannot be judged."""
    owners = [guarded(name, document, document.root)]
    for job in jobs(name, document):
        owners += [job.mapping, *steps(name, document, job)]
    for owner in owners:
        environment = guarded(name, document, mapping_values(owner).get("env"))
        for variable, (_, value) in mapping_entries(environment).items():
            if variable in variables and isinstance(guarded(name, document, value), yaml.ScalarNode):
                yield variable, scalar_text(value), line_of(value)


COMMENT_ONLY_LINE = re.compile(r"[ \t]*(?:-[ \t]+)?#")
BLOCK_SCALAR_RUN_LINE = re.compile(r".*\brun:[ \t]*[|>][-+\d]*[ \t]+#")


def _is_mark_carrier(line: str) -> bool:
    """Whether a line holds nothing but a comment, or is a block scalar's `run:` line with a comment."""
    return COMMENT_ONLY_LINE.match(line) is not None or BLOCK_SCALAR_RUN_LINE.match(line) is not None


def _mark_carrier_run(file_lines: list[str], first: int) -> range:
    """The numbers of the unbroken run of mark carriers directly above the line `first`; a block scalar's `run:` line with a comment is its top."""
    top = first
    while top > 1 and _is_mark_carrier(file_lines[top - 2]):
        top -= 1
        if BLOCK_SCALAR_RUN_LINE.match(file_lines[top - 1]):
            break
    return range(top, first)


@dataclass(frozen=True)
class Marker:
    """The comment `# <rule>: <reason>` that clears a rule's findings: on a call's logical line or in the unbroken run of comment-only lines (the run ends at a block scalar's `run:` line that carries a comment) directly above it, and, where the rule allows it, in the column of a step's `-` directly above the step."""

    pattern: re.Pattern[str]
    above_step: bool

    @classmethod
    def of(cls, rule: Rule, above_step: bool) -> Marker:
        return cls(re.compile(rf"#[ \t]*{re.escape(rule.value)}:[^\n]*?[^\W\d_]"), above_step)

    def lines(self, file_lines: list[str]) -> frozenset[int]:
        """The numbers of the file lines that carry the marker."""
        return frozenset(number for number, line in enumerate(file_lines, 1) if self.pattern.search(line))

    def clears(self, file_lines: list[str], marked: frozenset[int], first: int, last: int) -> bool:
        """Whether a mark stands on a line of `first..last`, or in the run of comment lines directly above; a mark trailing another command clears that command only."""
        return any(number in marked for number in range(first, last + 1)) or any(
            number in marked for number in _mark_carrier_run(file_lines, first)
        )

    def per_line_marks(self, file_lines: list[str], marked: frozenset[int], step: yaml.Node, run: yaml.Node) -> frozenset[int]:
        """The marked lines the per-line form reads for the step's `run:`; where the rule has a step form, the comment run above a step whose `run:` stands on the step's own first line after its `-` (`- run: x`), and above a flow step, is read by the step form alone."""
        number = step.start_mark.line
        before_step = file_lines[number][: step.start_mark.column]
        if self.above_step and run.start_mark.line == number and (step.flow_style or before_step.strip()):
            return marked - set(_mark_carrier_run(file_lines, number + 1)) - {number}
        return marked

    def clears_step(self, file_lines: list[str], step: yaml.Node) -> bool:
        """Whether the marker stands directly above the step's first line, its `#` in the column of the `-` on that line; a step whose `-` stands alone on its line has no such column."""
        number = step.start_mark.line
        before_step = file_lines[number][: step.start_mark.column]
        if not self.above_step or number == 0 or before_step.strip() != "-":
            return False
        column = len(before_step) - len(before_step.lstrip())
        above = file_lines[number - 1]
        return not above[:column].strip() and self.pattern.match(above, column) is not None


# A pattern no comment matches: a rule with no marker.
NO_MARKER = Marker(re.compile(r"\b\B"), above_step=False)
