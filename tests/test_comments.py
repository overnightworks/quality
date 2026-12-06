"""The reading of comments and the table of tool directives (PRINT-16, SCRIPT-14)."""

import pytest

from quality import comments

DIRECTIVE_LINES = {
    "shellcheck": ["# shellcheck disable=SC2086", "#shellcheck source=x"],
    "emacs": ["# -*- mode: python -*-"],
    "encoding": ["# -*- coding: utf-8 -*-", "# coding: utf-8", "# coding=latin-1"],
    "noqa": ["# noqa: E501", "# noqa"],
    "mypy": ["# type: ignore"],
    "pyright": ["# pyright: basic"],
    "ruff": ["# ruff: noqa"],
    "eslint": ["// eslint-disable", "/* eslint-disable */", "# eslint"],
}


@pytest.mark.parametrize(
    "line",
    [pytest.param(line, id=f"{tool}: {line}") for tool, lines in DIRECTIVE_LINES.items() for line in lines],
)
def test_each_row_of_the_table_marks_its_directive_under_each_opener(line):
    assert comments.carries_directive(line)


def test_every_row_of_the_table_has_a_case():
    assert {row.tool for row in comments.DIRECTIVES} == set(DIRECTIVE_LINES)


@pytest.mark.parametrize(
    "line",
    [
        pytest.param(line, id=f"{case}: {line!r}")
        for case, lines in {
            "prose and a near miss": [
                "# Builds it.",
                "# types: are fine",
                "// Builds it.",
                "/* a note */",
                "",
                "#",
                "# noqas",
                "# shellchecks",
            ],
            "opener not at the start": ["x = 1  # noqa: E501", "-- noqa", "; shellcheck disable=SC1", "noqa # a"],
        }.items()
        for line in lines
    ],
)
def test_prose_a_near_miss_and_a_late_opener_are_no_directive(line):
    assert not comments.carries_directive(line)


@pytest.mark.parametrize(
    "text",
    ['x = "# not a comment"\n', 'x = """\n# not a comment\n"""\n', "x = f'{1} # not a comment'\n"],
    ids=["plain string", "triple-quoted string", "f-string"],
)
def test_a_hash_inside_a_string_is_no_comment(text):
    assert comments.python_comments(text) == ()


def test_a_comment_is_read_with_its_line_its_column_and_whether_it_stands_alone():
    read = comments.python_comments("# first\nx = 1  # second\n")

    assert read == (comments.Comment(1, 0, "# first", True), comments.Comment(2, 7, "# second", False))
    assert comments.comment_by_line(read) == {1: "# first", 2: "# second"}


@pytest.mark.parametrize("text", ["﻿x = 1\n# c\n", "x = 1\r\n# c\r\n", "x = 1\r# c\r"], ids=["bom", "crlf", "cr"])
def test_a_byte_order_mark_and_crlf_do_not_move_a_comment(text):
    assert comments.python_comments(text) == (comments.Comment(2, 0, "# c", True),)


def test_a_text_the_tokenizer_cannot_read_raises_the_modules_error():
    with pytest.raises(comments.CommentsUnreadable):
        comments.python_comments('x = """unclosed\n')
