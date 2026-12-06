"""The comments of a tracked file and the one table of tool directives; reads text only."""

import io
import re
import tokenize
from dataclasses import dataclass

BYTE_ORDER_MARK = "﻿"
OPENER = re.compile(r"(#|//|/\*)\s*")


class CommentsUnreadable(Exception):
    """Python's tokenizer cannot read the text, so its comments are unknown."""


@dataclass(frozen=True)
class Comment:
    line: int
    column: int
    text: str
    alone: bool


@dataclass(frozen=True)
class Directive:
    """A comment a tool reads, not a person: `follows` matches what comes after the comment opener."""

    tool: str
    follows: re.Pattern[str]


DIRECTIVES = (
    Directive("shellcheck", re.compile(r"shellcheck\b")),
    Directive("emacs", re.compile(r"-\*-")),
    Directive("encoding", re.compile(r"coding[:=]")),
    Directive("noqa", re.compile(r"noqa\b")),
    Directive("mypy", re.compile(r"type:")),
    Directive("pyright", re.compile(r"pyright:")),
    Directive("ruff", re.compile(r"ruff:")),
    Directive("eslint", re.compile(r"eslint")),
)


def python_comments(text: str) -> tuple[Comment, ...]:
    """The comments as Python's tokenizer reads them, so a `#` inside a string is no comment."""
    readline = io.StringIO(text.removeprefix(BYTE_ORDER_MARK), newline=None).readline
    try:
        return tuple(
            Comment(token.start[0], token.start[1], token.string, not token.line[: token.start[1]].strip())
            for token in tokenize.generate_tokens(readline)
            if token.type == tokenize.COMMENT
        )
    except (tokenize.TokenError, SyntaxError) as error:
        raise CommentsUnreadable(str(error)) from error


def comment_by_line(comments: tuple[Comment, ...]) -> dict[int, str]:
    return {comment.line: comment.text for comment in comments}


def carries_directive(stripped_line: str) -> bool:
    """Whether the line is a comment a tool reads."""
    opener = OPENER.match(stripped_line)
    return opener is not None and any(row.follows.match(stripped_line, opener.end()) for row in DIRECTIVES)
