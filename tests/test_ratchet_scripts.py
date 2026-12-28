"""The functions lizard reads out of a script file: which suffix has a reader, how a function is named and what its
span and CCN are once a callback's branches are counted in the function that holds it."""

import pytest

from quality.ratchet_scripts import reads_functions, script_functions


def reading(suffix: str, code: str) -> list[tuple[str, int, int, int]]:
    """Each function as the reader gives it: name, first line, lines and CCN, in source order."""
    return [(function.name, function.line, function.lines, function.ccn) for function in script_functions(suffix, code)]


@pytest.mark.parametrize(
    ("suffix", "expected"),
    [(".ts", True), (".js", True), (".mjs", True), (".svelte", True), (".vue", True)]
    + [(suffix, False) for suffix in (".tsx", ".jsx", ".mts", ".cts", ".cjs", ".css", ".py", ".rs", "")],
)
def test_only_the_five_suffixes_of_the_contract_have_a_function_reader(suffix, expected):
    assert reads_functions(suffix) is expected


FIXED_DEFECTS = [
    pytest.param(
        "function a(): number {\n  return 1;\n}\nconst k = 2;\nfunction b() {\n  return 2;\n}\n",
        [("a", 1, 3, 1), ("b", 5, 3, 1)],
        id="a return type followed by a statement",
    ),
    pytest.param(
        "function first() {\n  wrap(() => {\n    for (const type of items) go();\n  });\n}\nfunction second() {\n  return 1;\n}\n",
        [("first", 1, 5, 2), ("second", 6, 3, 1)],
        id="the identifier type in a nested for-of",
    ),
    pytest.param(
        "function read() {\n  const capturing = () => page.evaluate(() => (window as unknown as {\n    x: number\n  }).x)\n  return capturing\n}\n",
        [("read", 1, 6, 1), ("capturing", 2, 3, 1)],
        id="an expression-bodied arrow runs over as with an object type over lines",
    ),
    pytest.param(
        "function read() {\n  const channels = (color: string) => color.match(/[\\d.]+/g)!.slice(0, 3).map(Number) as [number, number, number]\n  return { track: channels(a), fault: b === null ? null : channels(b) }\n}\n",
        [("read", 1, 4, 2), ("channels", 2, 1, 1)],
        id="an expression body ends at its line after a regex literal before ! that a member call follows",
    ),
]

KEY_NAMED_CALL = "function table(has, c) {\n  return { playing: has\n    ? playing({ a: c.a ?? [], b: c.b ?? null })\n    : null };\n}\n"

OPEN_MISREADINGS = [
    pytest.param(
        "async function created(): Promise<void> {\n  open();\n  type('name', 'talks');\n  await done();\n}\nfunction next() {\n  return 1;\n}\n",
        [("created", 1, 3, 1), ("next", 6, 3, 1)],
        id="a statement calling a function named type ends the function there",
    ),
    pytest.param(
        "const seated = (\n  first: number,\n  second: number,\n) => {\n  go(first, second);\n};\n",
        [("seated", 4, 3, 1)],
        id="an arrow whose parameters span lines starts at their last line",
    ),
    pytest.param(
        "export function compare<\n  T extends { id: string }\n>(a: T, b: T): number {\n  return a.id.localeCompare(b.id);\n}\n",
        [("compare", 3, 3, 1)],
        id="type parameters that span lines start at their last line",
    ),
    pytest.param(
        KEY_NAMED_CALL,
        [("table", 1, 5, 2)],
        id="a call named like its object key in a ternary branch loses the decisions of its object argument",
    ),
    pytest.param(
        "function read() {\n  const channels = (color: string) => color.match(/[\\d.]+/g)!\n  return { track: channels(a), fault: b === null ? null : channels(b) }\n}\n",
        [("read", 1, 4, 1), ("channels", 2, 2, 2)],
        id="an expression body that ends its line with ! and no semicolon runs one statement on",
    ),
    pytest.param(
        "function table(has, c, render) {\n  render = has ? render({ a: c.a ?? [] }) : null;\n  return render;\n}\n",
        [("table", 1, 4, 2), ("render", 2, 1, 2)],
        id="a call named like the variable assigned in a ternary branch reads as a function of its own",
    ),
]

NAMED_ONLY = [
    pytest.param("describe('x', () => {\n  if (a && b && c) go();\n});\n", [], id="a callback no named function holds is no entry"),
    pytest.param("export default () => {\n  if (a) go();\n};\n", [], id="an anonymous default export is no entry"),
    pytest.param("const table = { 'quoted': () => 1 };\n", [], id="an arrow under a quoted key is no entry"),
    pytest.param(
        "describe('x', () => {\n  it('y', () => {\n    go();\n  });\n  function setup() {\n    if (a) go();\n  }\n});\n",
        [("setup", 5, 3, 2)],
        id="a named function inside a callback is its own entry",
    ),
    pytest.param(
        "const handlers = new Map<string, (frame: never) => void>();\n",
        [],
        id="a function type as a type argument is no entry",
    ),
]

CALLBACK_BRANCHES = [
    pytest.param(
        "function attach(items) {\n  items.forEach((item) => {\n    if (item.a && item.b) go(item);\n  });\n}\n",
        [("attach", 1, 5, 3)],
        id="a callback's branches count in its named holder",
    ),
    pytest.param(
        "function attach(items) {\n  items.forEach((a) => {\n    if (a.x || a.y) go();\n  });\n  items.map((b) => b.p ? b.q : b.r);\n}\n",
        [("attach", 1, 6, 4)],
        id="every callback of the holder adds its branches",
    ),
    pytest.param(
        "function attach(items) {\n  items.forEach((a) => {\n    if (a.x) go();\n  });\n  function inner() {\n    if (z) y();\n  }\n}\n",
        [("attach", 1, 8, 2), ("inner", 5, 3, 2)],
        id="a named function inside another adds nothing to the outer one and takes its own callbacks",
    ),
    pytest.param(
        "function outer() {\n  function inner() {\n    run(() => {\n      if (z) y();\n    });\n  }\n}\n",
        [("outer", 1, 7, 1), ("inner", 2, 5, 2)],
        id="a callback counts in the smallest named function holding it",
    ),
    pytest.param(
        "const speakerFrom = (from: number) => (frame: number) => (frame >= from ? 1 : null);\n",
        [("speakerFrom", 1, 1, 2)],
        id="a curried arrow carries the inner function's branches in the outer name",
    ),
]

KEYS = [
    pytest.param(
        "class A {\n  get v() {\n    return 1;\n  }\n  set v(x) {\n    this.x = x;\n  }\n}\n",
        [("get v", 2, 3, 1), ("set v", 5, 3, 1)],
        id="an accessor pair keeps lizard's names",
    ),
    pytest.param("window.onload = () => {\n  go();\n};\n", [("window.onload", 1, 3, 1)], id="an assignment target stands in full"),
]

MARKUP_AND_SCRIPT = (
    '<script lang="ts">\n  function pick(index: number): string {\n    return items[index] ?? "";\n  }\n</script>\n\n'
    "<ul>\n  {#each items as item}<li on:click={() => { if (a && b) go(); }}>{item}</li>{/each}\n</ul>\n\n"
    '<script context="module" lang="ts">\n  export function later(): void {\n    go();\n  }\n</script>\n'
)


@pytest.mark.parametrize("code, expected", [*FIXED_DEFECTS, *OPEN_MISREADINGS, *NAMED_ONLY, *CALLBACK_BRANCHES, *KEYS])
def test_a_typescript_file_yields_its_named_functions_with_span_ccn_including_callback_branches(code, expected):
    assert reading(".ts", code) == expected


@pytest.mark.parametrize("suffix", [".js", ".mjs"])
def test_javascript_files_are_read_by_the_javascript_reader(suffix):
    assert reading(suffix, "function a() {\n  if (x) y();\n}\nexport const b = () => {\n  go();\n};\n") == [("a", 1, 3, 2), ("b", 4, 3, 1)]


@pytest.mark.parametrize(
    ("suffix", "code", "first_line"),
    [
        pytest.param(".js", KEY_NAMED_CALL, 1, id="js"),
        pytest.param(".mjs", KEY_NAMED_CALL, 1, id="mjs"),
        pytest.param(".svelte", f"<script>\n{KEY_NAMED_CALL}</script>\n", 2, id="svelte without lang"),
        pytest.param(".vue", f"<script>\n{KEY_NAMED_CALL}</script>\n", 2, id="vue without lang"),
    ],
)
def test_javascript_reads_a_call_named_like_its_object_key_as_a_function_of_its_own(suffix, code, first_line):
    assert reading(suffix, code) == [("table", first_line, 5, 2), ("playing", first_line + 2, 2, 3)]


@pytest.mark.parametrize("suffix", [".svelte", ".vue"])
def test_every_script_block_of_a_component_is_read_at_the_lines_of_the_file_and_markup_is_not_read(suffix):
    assert reading(suffix, MARKUP_AND_SCRIPT) == [("pick", 2, 3, 2), ("later", 12, 3, 1)]
