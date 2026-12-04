"""The spec rules a repository's Markdown files define, which `spec-citation` and `spec-length` both judge.

A Markdown list item that opens with `ID:` defines a live ID and `ID (retired).` a retired one; the first cell of a table row
under such an item, or of a table whose header's first cell is `ID`, defines one too. A live rule's text is what follows its
ID: the rest of the item's first line and each later line indented deeper than the item's marker, a blank line included, or the
row's cells after the first. A nested item or a row that defines an ID is a rule of its own, and a fenced block, a table line
that defines no ID and a retired rule's text belong to no rule. A word is a whitespace-separated token with a letter or a digit.

A section runs from a heading to the next heading of its level or above and holds its subsections; a whole file is one too. It
names its authority where its first non-blank line opens with an authority line, `Ruled by the operator.` or `Decided by the
head.`, either ending in `:` too. An ID in a heading, in parentheses at a line's end or in bold at an item's start that no rule
defines is an unread form. A live ID under no section that names its authority and an authority line over no live ID are found
too.
"""

import re
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import chain
from pathlib import Path, PurePosixPath
from typing import NamedTuple

from quality import repository
from quality.config import ID_PREFIX, MARKDOWN_SUFFIX
from quality.markdown_fences import live_line_indexes

BYTE_ORDER_MARK = "\ufeff"
ID = rf"{ID_PREFIX}-(?a:\d+)"
ID_PATTERN = re.compile(ID)
ID_HEADER = "ID"
LIST_MARKER = r"(?:[-*+]|(?a:\d+)[.)])"
LEADING_MARKER = re.compile(rf"\A{LIST_MARKER}\s+")
DEFINING_ITEM = re.compile(rf"\s*{LIST_MARKER}\s+(?P<id>{ID})(?::|(?P<retired> \(retired\)\.))")
AUTHORITY_LINES = ("Ruled by the operator.", "Decided by the head.")
AUTHORITY = re.compile("(?:" + "|".join(re.escape(line.removesuffix(".")) for line in AUTHORITY_LINES) + ")[.:]")
HEADING_OPENING = r" {0,3}(?P<hashes>#{1,6})"
HEADING = re.compile(rf"{HEADING_OPENING}(?:\s|\Z)")


class Site(NamedTuple):
    """A line of a file: where an ID is defined or a test cites it."""

    path: str
    line: int

    def __str__(self) -> str:
        return f"{self.path}:{self.line}"


class Definition(NamedTuple):
    """One definition of an ID: where it stands, whether it is live, and the words of its text, none for a retired ID."""

    site: Site
    live: bool
    words: tuple[str, ...]


class UnreadForm(NamedTuple):
    """An ID-shaped token that stands in a form no rule is read from, and the line it stands on."""

    site: Site
    token: str


class Unauthorised(NamedTuple):
    """The live IDs one section holds under no authority line: the section's heading line, how many and the first."""

    site: Site
    count: int
    first: str


@dataclass
class _OpenRule:
    identifier: str
    line: int
    live: bool
    indent: int
    words: list[str] = field(default_factory=list)


@dataclass
class _Section:
    """A heading's section, or the whole file at level 0: where it opens, the line that names its authority if any, and the
    live IDs it defines itself."""

    line: int
    level: int
    authority_line: int | None
    parent: _Section | None = None
    identifiers: list[str] = field(default_factory=list)
    holds_a_rule: bool = False

    @property
    def under_authority(self) -> bool:
        return self.authority_line is not None or (self.parent is not None and self.parent.under_authority)


@dataclass(frozen=True)
class Markdown:
    """The text of each tracked Markdown file the tree holds as text, what they define in file and line order, the files that
    could not be read, and what their sections and forms leave for `spec-citation` to find."""

    texts: dict[str, str]
    definitions: dict[str, list[Definition]]
    unread: list[str]
    unread_forms: list[UnreadForm]
    unauthorised: list[Unauthorised]
    idle_authorities: list[Site]


def _words(text: str) -> list[str]:
    return [token for token in text.split() if any(character.isalnum() for character in token)]


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def _first_cell(line: str) -> str:
    return line.strip().removeprefix("|").split("|", 1)[0].strip()


def _cells_after_the_first(line: str) -> str:
    return line.strip().removeprefix("|").partition("|")[2]


@dataclass
class _Scan:
    """What reading a Markdown text line by line has found so far, and the state its next line is read in."""

    rules: list[_OpenRule] = field(default_factory=list)
    standing: list[_OpenRule] = field(default_factory=list)
    under_rule: bool = False
    id_table: bool = False
    last_row: int = -2

    def item(self, match: re.Match[str], line: str, index: int) -> None:
        self.under_rule = True
        rule = _OpenRule(match["id"], index + 1, match["retired"] is None, _indent(line))
        if rule.live:
            rule.words.extend(_words(line[match.end():]))
        self.rules.append(rule)
        self.standing.append(rule)

    def row(self, line: str, index: int) -> None:
        cell = _first_cell(line)
        if index != self.last_row + 1:
            self.id_table = cell == ID_HEADER
        self.last_row = index
        if (self.under_rule or self.id_table) and ID_PATTERN.fullmatch(cell):
            self.rules.append(_OpenRule(cell, index + 1, True, _indent(line), _words(_cells_after_the_first(line))))

    def other(self, line: str) -> None:
        if not self.standing:
            self.under_rule = self.under_rule and line[0].isspace()
        elif self.standing[-1].live:
            self.standing[-1].words.extend(_words(LEADING_MARKER.sub("", line.strip(), count=1)))


def _lines(text: str) -> list[str]:
    return text.removeprefix(BYTE_ORDER_MARK).splitlines()


def _rules_of(text: str) -> list[_OpenRule]:
    """Each rule a Markdown text defines: a list item as the rules say, a table row while a rule's table is open and in every
    table whose header's first cell is exactly `ID`."""
    scan = _Scan()
    lines = _lines(text)
    for index in live_line_indexes(lines):
        line = lines[index]
        if not line.strip():
            continue
        while scan.standing and scan.standing[-1].indent >= _indent(line):
            scan.standing.pop()
        if item := DEFINING_ITEM.match(line):
            scan.item(item, line, index)
        elif line.strip().startswith("|"):
            scan.row(line, index)
        else:
            scan.other(line)
    return scan.rules


def _definitions(rules: dict[str, list[_OpenRule]]) -> dict[str, list[Definition]]:
    definitions: dict[str, list[Definition]] = {}
    for path, defined in rules.items():
        for rule in defined:
            definitions.setdefault(rule.identifier, []).append(Definition(Site(path, rule.line), rule.live, tuple(rule.words)))
    return definitions


def define(texts: dict[str, str]) -> dict[str, list[Definition]]:
    """The definitions of each ID in the Markdown `texts` (file name to text), in file and line order."""
    return _definitions({path: _rules_of(text) for path, text in texts.items()})


def _authority_line(lines: list[str], start: int) -> int | None:
    """The line number of the first non-blank line from index `start` on if it names an authority."""
    first = next((index for index in range(start, len(lines)) if lines[index].strip()), None)
    return first + 1 if first is not None and AUTHORITY.match(lines[first]) else None


def _opens_a_span(line: str) -> bool:
    """Whether `line` starts something of its own: a heading, a rule or an unread form."""
    return bool(HEADING.match(line) or DEFINING_ITEM.match(line) or _forms_on(line))


def _until_the_next_span(texts: list[str], at: int, ends: Callable[[str], bool]) -> int:
    return next((index for index in range(at + 1, len(texts)) if _opens_a_span(texts[index]) or ends(texts[index])), len(texts))


def _heading_span(texts: list[str], at: int) -> range:
    """The heading and everything under it up to the next heading, rule or unread form."""
    return range(at, _until_the_next_span(texts, at, lambda line: False))


def _item_span(texts: list[str], at: int) -> range:
    """The item and each later line indented deeper than its marker, a blank line included."""
    return range(at, _until_the_next_span(texts, at, lambda line: bool(line.strip()) and _indent(line) <= _indent(texts[at])))


def _paragraph_span(texts: list[str], at: int) -> range:
    """The paragraph, or the list item, that the line closes, from where it opens up to the line."""
    start = at
    while start > 0 and not LEADING_MARKER.match(texts[start].lstrip()) and texts[start - 1].strip() and not _opens_a_span(texts[start - 1]):
        start -= 1
    return range(start, at + 1)


class _FormKind(NamedTuple):
    """How an unread form is written and which lines are its own text."""

    pattern: re.Pattern[str]
    span: Callable[[list[str], int], range]


UNREAD_FORMS = (
    _FormKind(re.compile(rf"\A{HEADING_OPENING}\s+(?P<id>{ID}):"), _heading_span),
    _FormKind(re.compile(rf"\A\s*{LIST_MARKER}\s+\*\*(?P<id>[A-Z0-9-]*(?a:\d))\.?\*\*"), _item_span),
    _FormKind(re.compile(rf"\((?P<id>{ID})\)\s*\Z"), _paragraph_span),
)


def _kinds_on(line: str) -> list[tuple[_FormKind, re.Match[str]]]:
    return [(kind, found) for kind in UNREAD_FORMS if (found := kind.pattern.search(line))]


def _forms_on(line: str) -> list[re.Match[str]]:
    return [found for _, found in _kinds_on(line)]


def _unread_token(line: str, definitions: dict[str, list[Definition]]) -> str | None:
    """The first token of a form on `line` that no rule of the tree defines."""
    return next((found["id"] for found in _forms_on(line) if found["id"] not in definitions), None)


def _without_ids(line: str) -> str:
    for found in sorted(_forms_on(line), key=lambda each: each.start("id"), reverse=True):
        line = line[:found.start("id")] + line[found.end("id"):]
    return line


def unread_form_words(text: str) -> dict[str, list[tuple[str, ...]]]:
    """The words of each unread form's own text by its ID, one run per form: a heading's up to the next heading, rule or form, a
    bold item's with its deeper lines, a parenthesised form's from where its paragraph or item opens. List markers and the IDs of
    the forms count none, so `**GH-1** text` and `- GH-1: text` yield the same words. A fenced block reads as blank lines, so it
    ends the paragraph before it."""
    lines = _lines(text)
    live = set(live_line_indexes(lines))
    texts = [line if index in live else "" for index, line in enumerate(lines)]
    words: defaultdict[str, list[tuple[str, ...]]] = defaultdict(list)
    for at, line in enumerate(texts):
        for kind, found in _kinds_on(line):
            span = kind.span(texts, at)
            words[found["id"]].append(tuple(chain.from_iterable(_words(LEADING_MARKER.sub("", _without_ids(texts[index]).strip(), count=1)) for index in span)))
    return dict(words)


def _sections_and_forms(path: str, text: str, definitions: dict[str, list[Definition]]) -> tuple[list[_Section], list[UnreadForm]]:
    """The sections of a text, the file first and each heading's after it, and the unread forms no rule of the tree defines."""
    lines = _lines(text)
    sections = [_Section(1, 0, _authority_line(lines, 0))]
    open_sections = list(sections)
    forms: list[UnreadForm] = []
    for index in live_line_indexes(lines):
        if heading := HEADING.match(lines[index]):
            level = len(heading["hashes"])
            while open_sections[-1].level >= level:
                open_sections.pop()
            sections.append(_Section(index + 1, level, _authority_line(lines, index + 1), open_sections[-1]))
            open_sections.append(sections[-1])
        if token := _unread_token(lines[index], definitions):
            forms.append(UnreadForm(Site(path, index + 1), token))
    return sections, forms


def _place_live_rules(sections: list[_Section], rules: list[_OpenRule]) -> None:
    """Each live rule belongs to the section its line stands in, and every section above holds a rule then."""
    opening_lines = [section.line for section in sections]
    for rule in filter(lambda each: each.live, rules):
        section: _Section | None = sections[bisect_right(opening_lines, rule.line) - 1]
        section.identifiers.append(rule.identifier)
        while section is not None and not section.holds_a_rule:
            section.holds_a_rule = True
            section = section.parent


def is_spec_file(name: str) -> bool:
    return PurePosixPath(name).suffix == MARKDOWN_SUFFIX


def spec_text(content: bytes) -> str | None:
    """The text of a spec file's bytes; one that is not UTF-8 defines nothing, so None."""
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _read_texts(root: Path, tracked: list[str]) -> tuple[dict[str, str], list[str]]:
    """The tracked Markdown files the tree holds as text, and those that are absent from it, cannot be read or are not UTF-8."""
    texts: dict[str, str] = {}
    unread: list[str] = []
    for name in filter(is_spec_file, tracked):
        try:
            content = repository.read_bytes(root, name) if repository.is_on_disk(root, name) else None
        except repository.RepositoryFileError:
            content = None
        text = None if content is None else spec_text(content)
        if text is None:
            unread.append(name)
        else:
            texts[name] = text
    return texts, unread


def read_markdown(root: Path, tracked: list[str]) -> Markdown:
    """The definitions, the unread forms and the sections without an authority or without a rule of the tracked Markdown files
    the tree holds as text; those that are absent from it, cannot be read or are not UTF-8 are named, never guessed."""
    texts, unread = _read_texts(root, tracked)
    rules = {path: _rules_of(text) for path, text in texts.items()}
    definitions = _definitions(rules)
    forms: list[UnreadForm] = []
    unauthorised: list[Unauthorised] = []
    idle: list[Site] = []
    for path, text in texts.items():
        sections, found = _sections_and_forms(path, text, definitions)
        _place_live_rules(sections, rules[path])
        forms += found
        unauthorised += [Unauthorised(Site(path, each.line), len(each.identifiers), each.identifiers[0]) for each in sections if each.identifiers and not each.under_authority]
        idle += [Site(path, each.authority_line) for each in sections if each.authority_line is not None and not each.holds_a_rule]
    return Markdown(texts, definitions, unread, forms, unauthorised, idle)
