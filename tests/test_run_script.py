import pytest

from quality.run_script import (
    LineReading,
    ScriptLine,
    Tool,
    command_words,
    line_problems,
    logical_lines,
    segments,
    tool_arguments,
)

PYTEST = Tool(commands=frozenset({"pytest", "py.test"}), module="pytest")
PLAYWRIGHT = Tool(commands=frozenset({"playwright"}), module="playwright")


def opened(text: str) -> list[tuple[tuple[str, ...], str]]:
    return [(part.words, part.opened_by) for part in segments(text)]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("a b", [(("a", "b"), "")]),
        ("a | b", [(("a",), ""), (("b",), "|")]),
        ("a |& b", [(("a",), ""), (("b",), "|&")]),
        ("a && b", [(("a",), ""), (("b",), "&&")]),
        ("a || b", [(("a",), ""), (("b",), "||")]),
        ("a; b", [(("a",), ""), (("b",), ";")]),
        ("a & b", [(("a",), ""), (("b",), "&")]),
        ("a | b | c", [(("a",), ""), (("b",), "|"), (("c",), "|")]),
        ("x=$(a b)", [(("x=$",), ""), (("a", "b"), "(")]),
        ("(a; b)", [(("a",), "("), (("b",), ";")]),
    ],
    ids=[
        "the line's start", "pipe", "pipe with standard error", "and", "or", "semicolon", "background", "pipeline of three",
        "substitution", "group",
    ],
)
def test_a_segment_keeps_the_separator_that_opened_it(text, expected):
    """RUNTIME-2."""
    assert opened(text) == expected


def test_the_segments_of_a_shells_c_string_stand_after_the_shell_opened_by_the_flag():
    """RUNTIME-2, RUNTIME-3."""
    assert opened("bash -c 'a | b' && c") == [
        (("bash", "-c", "a | b"), ""),
        (("a",), "-c"),
        (("b",), "|"),
        (("c",), "&&"),
    ]


def test_a_c_string_with_a_substitution_is_read_whole():
    """RUNTIME-3: the string is split as a script of its own, not at its substitution."""
    assert opened('bash -c "apt-get install $(cat pkgs)"') == [
        (("bash", "-c", "apt-get install $(cat pkgs)"), ""),
        (("apt-get", "install", "$"), "-c"),
        (("cat", "pkgs"), "("),
    ]


def test_a_c_string_the_reader_cannot_split_is_refused():
    """RUNTIME-6."""
    with pytest.raises(ValueError, match="quotation"):
        segments("bash -c \"apt-get install 'x\"")


@pytest.mark.parametrize(
    ("words", "expected"),
    [
        (["pytest", "-q"], ("-q",)),
        (["py.test"], ()),
        (["./.venv/bin/pytest", "x"], ("x",)),
        (["python", "-m", "pytest", "-n", "2"], ("-n", "2")),
        (["python3.14", "-W", "error", "-m", "pytest"], ()),
        (["python", "-u"], None),
        (["python", "-W", "error"], None),
        (["uv", "run", "--locked", "pytest", "-q"], ("-q",)),
        (["uv", "run", "python", "-m", "pytest"], ()),
        (["uvx", "pytest@8", "-q"], ("-q",)),
        (["npx", "pytest@8", "-q"], ("-q",)),
        (["npx", "--yes", "pytest", "-q"], ("-q",)),
        (["npx", "-p", "pkg", "pytest", "-q"], ("-q",)),
        (["bunx", "pytest", "-q"], ("-q",)),
        (["pnpm", "exec", "pytest", "-q"], ("-q",)),
        (["pnpm", "dlx", "pytest", "-q"], ("-q",)),
        (["npm", "exec", "pytest", "-q"], ("-q",)),
        (["yarn", "pytest", "-q"], ("-q",)),
        (["yarn", "dlx", "pytest", "-q"], None),
        (["yarn", "exec", "pytest", "-q"], None),
        (["pnpm", "pytest", "-q"], None),
        (["bun", "x", "pytest", "-q"], None),
        (["npx", "other"], None),
        (["uv", "run", "pytest@8"], None),
        (["pip", "install", "pytest"], None),
        (["pytest-cov"], None),
    ],
)
def test_the_arguments_of_a_pytest_call_follow_the_command_the_module_or_a_runner(words, expected):
    """RUNTIME-3: PYTEST-3's reading, shared."""
    assert tool_arguments(words, PYTEST) == expected


@pytest.mark.parametrize(
    ("words", "expected"),
    [
        (["playwright", "install", "--with-deps"], ("install", "--with-deps")),
        (["npx", "playwright", "install", "--with-deps", "chromium"], ("install", "--with-deps", "chromium")),
        (["npx", "playwright@1.49.0", "install", "--with-deps"], ("install", "--with-deps")),
        (["uvx", "playwright@1.49", "install", "--with-deps"], ("install", "--with-deps")),
        (["python", "-m", "playwright", "install-deps"], ("install-deps",)),
        (["uv", "run", "playwright", "install", "--with-deps"], ("install", "--with-deps")),
        (["pnpm", "exec", "playwright", "install"], ("install",)),
        (["pnpm", "dlx", "playwright@1", "install"], ("install",)),
        (["yarn", "playwright", "install", "--with-deps"], ("install", "--with-deps")),
        (["yarn", "dlx", "playwright", "install", "--with-deps"], None),
        (["pnpm", "playwright", "install", "--with-deps"], None),
        (["bun", "x", "playwright", "install", "--with-deps"], None),
        (["pytest", "-q"], None),
    ],
)
def test_the_arguments_of_a_playwright_call_follow_the_command_the_module_or_a_runner(words, expected):
    """RUNTIME-3."""
    assert tool_arguments(words, PLAYWRIGHT) == expected


@pytest.mark.parametrize(
    ("physical", "expected"),
    [
        ([("pytest -q \\", 3), ("  tests", 4)], [ScriptLine("pytest -q   tests", 3, 4)]),
        ([("pytest -q \\", 3)], [ScriptLine("pytest -q ", 3, 3)]),
    ],
    ids=["a backslash joins the next line", "a backslash on the last line joins nothing"],
)
def test_a_line_ending_in_a_backslash_is_one_command_from_its_first_line(physical, expected):
    """PYTEST-2."""
    assert list(logical_lines(physical)) == expected


WRAPPER_ROWS = [
    ("time pytest -q", ("pytest", "-q")),
    ("exec pytest -q", ("pytest", "-q")),
    ("command pytest -q", ("pytest", "-q")),
    ("nohup pytest -q", ("pytest", "-q")),
    ("if pytest -q", ("pytest", "-q")),
    ("then pytest -q", ("pytest", "-q")),
    ("elif pytest -q", ("pytest", "-q")),
    ("else pytest -q", ("pytest", "-q")),
    ("do pytest -q", ("pytest", "-q")),
    ("while pytest -q", ("pytest", "-q")),
    ("until pytest -q", ("pytest", "-q")),
    ("! pytest -q", ("pytest", "-q")),
    ("{ pytest -q", ("pytest", "-q")),
    ("env A=b pytest -q", ("pytest", "-q")),
    ("env -i A=b pytest -q", ("pytest", "-q")),
    ("env -u NAME pytest -q", ("pytest", "-q")),
    ("env --unset NAME pytest -q", ("pytest", "-q")),
    ("env -C dir pytest -q", ("pytest", "-q")),
    ("env --chdir dir pytest -q", ("pytest", "-q")),
    ("env -a name pytest -q", ("pytest", "-q")),
    ("env --argv0 name pytest -q", ("pytest", "-q")),
    ("env -i -u NAME A=b pytest -q", ("pytest", "-q")),
    ("env -u NAME ruff check", ("ruff", "check")),
    ("env -S 'pytest -q' tests", ("pytest", "-q", "tests")),
    ('env -S "A=1 uv run pytest -q"', ("uv", "run", "pytest", "-q")),
    ("env -S'pytest -q'", ("pytest", "-q")),
    ("env --split-string 'pytest -q'", ("pytest", "-q")),
    ("env --split-string='pytest -q'", ("pytest", "-q")),
    ("env -S", ()),
    ("sudo pytest -q", ("pytest", "-q")),
    ("sudo -E pytest -q", ("pytest", "-q")),
    ("sudo -n pytest -q", ("pytest", "-q")),
    ("sudo --user=runner pytest -q", ("pytest", "-q")),
    ("sudo -u runner pytest -q", ("pytest", "-q")),
    ("sudo -u runner -E uv run pytest -q", ("uv", "run", "pytest", "-q")),
    ("sudo -g staff pytest -q", ("pytest", "-q")),
    ("sudo -D dir pytest -q", ("pytest", "-q")),
    ("sudo -C 3 pytest -q", ("pytest", "-q")),
    ("sudo -h host pytest -q", ("pytest", "-q")),
    ("sudo -p prompt pytest -q", ("pytest", "-q")),
    ("sudo -r role pytest -q", ("pytest", "-q")),
    ("sudo -t type pytest -q", ("pytest", "-q")),
    ("sudo -T 60 pytest -q", ("pytest", "-q")),
    ("sudo -U runner pytest -q", ("pytest", "-q")),
    ("sudo -R dir pytest -q", ("pytest", "-q")),
    ("sudo apt-get install pytest", ("apt-get", "install", "pytest")),
    ("timeout 600 pytest", ("pytest",)),
    ("timeout 600 uv run pytest -q", ("uv", "run", "pytest", "-q")),
    ("timeout -k 10 600 pytest -q", ("pytest", "-q")),
    ("timeout --kill-after 10 600 pytest -q", ("pytest", "-q")),
    ("timeout -s KILL 600 pytest", ("pytest",)),
    ("timeout --signal KILL 600 pytest", ("pytest",)),
    ("timeout --signal=KILL 600 pytest", ("pytest",)),
    ("timeout 600 make test", ("make", "test")),
    ("timeout 600 xvfb-run pytest", ("xvfb-run", "pytest")),
    ("timeout 60", ()),
    ("nice pytest", ("pytest",)),
    ("nice -n 5 pytest", ("pytest",)),
    ("nice --adjustment 5 pytest", ("pytest",)),
    ("nice make", ("make",)),
    ("xargs", ()),
    ("xargs pytest -q", ("pytest", "-q")),
    ("xargs -I {} pytest -q {}", ("pytest", "-q", "{}")),
    ("xargs -n 1 pytest", ("pytest",)),
    ("xargs -P 4 pytest", ("pytest",)),
    ("xargs -d , pytest", ("pytest",)),
    ("xargs -E end pytest", ("pytest",)),
    ("xargs -L 1 pytest", ("pytest",)),
    ("xargs -s 100 pytest", ("pytest",)),
    ("xargs -a files pytest", ("pytest",)),
    ("xargs --max-args 1 pytest", ("pytest",)),
    ("xargs --max-procs 4 pytest", ("pytest",)),
    ("xargs --delimiter , pytest", ("pytest",)),
    ("xargs --max-chars 100 pytest", ("pytest",)),
    ("xargs --arg-file files pytest", ("pytest",)),
    ("xargs -i pytest -q {}", ("pytest", "-q", "{}")),
    ("xargs -e pytest -q", ("pytest", "-q")),
    ("xargs -l pytest -q", ("pytest", "-q")),
    ("xargs --replace pytest -q {}", ("pytest", "-q", "{}")),
    ("xargs --replace apt-get install -y {}", ("apt-get", "install", "-y", "{}")),
    ("xargs --eof pytest -q", ("pytest", "-q")),
    ("xargs --max-lines pytest -q", ("pytest", "-q")),
    ("time nice timeout 60 pytest", ("pytest",)),
]


@pytest.mark.parametrize(("text", "expected"), WRAPPER_ROWS, ids=[row[0] for row in WRAPPER_ROWS])
def test_the_command_words_stand_behind_the_prefix_words_and_the_wrappers(text, expected):
    """PYTEST-3, PYTEST-14."""
    reading = LineReading(
        judge=lambda parts, index: command_words(parts[index]),
        starts_call=lambda words: False,
        holds_hidden_word=lambda text: False,
        unreadable=(),
        built_at_run_time=(),
    )
    assert list(line_problems(text, reading, False)) == [expected]
