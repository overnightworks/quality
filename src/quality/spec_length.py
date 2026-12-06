"""The `spec-length` rule: a spec rule that a change adds or edits and that holds more than `WORD_LIMIT` words is `too long`.

A change is what the work tree holds beyond the merge base of `HEAD` and `origin/main`, uncommitted edits included. A rule is
untouched when the base defines its ID with the same words in any file, so a re-wrap or a move touches nothing, or holds its ID
in an unread form whose own text has the rule's words, so converting that form touches nothing. Words that only lose some of a
base definition's words, in order, are untouched too, since a deletion never makes a rule longer. Git is asked only where the
tree holds a live rule over the limit, and a clone without that merge base cannot judge.
"""

from collections import defaultdict
from collections.abc import Iterator
from itertools import chain
from pathlib import Path

from quality import checkout, spec_definitions
from quality.output import SEPARATOR
from quality.report import Finding, FindingEvent, RuleResult
from quality.rules import Rule
from quality.spec_definitions import Definition, Markdown

WORD_LIMIT = 40
NO_BASE_FACT = f"spec rule length cannot be judged, HEAD has no merge base with {checkout.REMOTE_DEFAULT_BRANCH}"
FIX = "shorten it, or split it into rules that each have an ID and a citing test"


def too_long_fact(identifier: str, count: int) -> str:
    return SEPARATOR.join((f"spec rule {identifier} has {count} words", f"limit {WORD_LIMIT}"))


def _live(definitions: dict[str, list[Definition]]) -> Iterator[tuple[str, Definition]]:
    return ((identifier, definition) for identifier, defined in definitions.items() for definition in defined if definition.live)


def _base_texts(root: Path, base: str, differences: list[checkout.Difference]) -> dict[str, str]:
    """The text at `base` of each changed Markdown file it holds; one that is not UTF-8 defines nothing."""
    texts: dict[str, str] = {}
    for difference in differences:
        if difference.in_commit and spec_definitions.is_spec_file(difference.path):
            text = spec_definitions.spec_text(checkout.blob(root, f"{base}:{difference.path}"))
            if text is not None:
                texts[difference.path] = text
    return texts


def _unread_forms(base_texts: dict[str, str], defined: set[str]) -> defaultdict[str, set[tuple[str, ...]]]:
    """The words of each unread form of the base files, by its ID, for each ID that no rule defines."""
    unread: defaultdict[str, set[tuple[str, ...]]] = defaultdict(set)
    for text in base_texts.values():
        for identifier, runs in spec_definitions.unread_form_words(text).items():
            if identifier not in defined:
                unread[identifier].update(runs)
    return unread


def _only_removes(base_words: tuple[str, ...], words: tuple[str, ...]) -> bool:
    """Whether `words` are `base_words` with some removed, keeping their order; equal words remove none."""
    remaining = iter(base_words)
    return all(word in remaining for word in words)


def _base_words(
    root: Path, base: str, differences: list[checkout.Difference], markdown: Markdown, changed: set[str]
) -> tuple[defaultdict[str, set[tuple[str, ...]]], defaultdict[str, list[tuple[str, ...]]]]:
    """The words the base holds for each ID: `held` from definitions and unread forms, `defined` from definitions alone."""
    unchanged = ((identifier, definition) for identifier, definition in _live(markdown.definitions) if definition.site.path not in changed)
    unchanged_texts = {name: text for name, text in markdown.texts.items() if name not in changed}
    held: defaultdict[str, set[tuple[str, ...]]] = defaultdict(set)
    defined: defaultdict[str, list[tuple[str, ...]]] = defaultdict(list)
    base_texts = _base_texts(root, base, differences)
    for identifier, definition in chain(_live(spec_definitions.define(base_texts)), unchanged):
        held[identifier].add(definition.words)
        defined[identifier].append(definition.words)
    for identifier, runs in _unread_forms({**unchanged_texts, **base_texts}, set(held)).items():
        held[identifier].update(runs)
    return held, defined


def check_spec_length(root: Path, markdown: Markdown) -> RuleResult:
    """The live rules over the limit that the base neither defines with the same words, or with them only removed, nor holds in an unread form whose own text
    has them; no finding and no git where none is over."""
    over = sorted((definition, identifier) for identifier, definition in _live(markdown.definitions) if len(definition.words) > WORD_LIMIT)
    if not over:
        return RuleResult([], 0, False)
    base = checkout.merge_base_with_default_branch(root, NO_BASE_FACT)
    differences = checkout.differences_from(root, base)
    changed = {difference.path for difference in differences}
    held, defined = _base_words(root, base, differences, markdown, changed)
    findings = [
        Finding(Rule.SPEC_LENGTH, definition.site.path, definition.site.line, too_long_fact(identifier, len(definition.words)), FIX, event=FindingEvent.TOO_LONG)
        for definition, identifier in over
        if definition.site.path in changed
        and definition.words not in held[identifier]
        and not any(_only_removes(base_words, definition.words) for base_words in defined[identifier])
    ]
    return RuleResult(findings, 0, False)
