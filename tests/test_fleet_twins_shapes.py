"""Pure extraction, normalization, Jaccard matching and clustering tests for `quality.fleet_twins_shapes`."""

import pytest

from quality import fleet_twins_shapes as shp
from quality.fleet_twins_index import DiffResult, LanguageFamily, Scope, ShapeKind, ShapeUnit
from quality.fleet_twins_shapes import ExtractedShape, ExtractedShapes

pytestmark = pytest.mark.integration

PY_ACCOUNT = (
    b"from dataclasses import dataclass\n"
    b"from typing import ClassVar\n\n"
    b"@dataclass(frozen=True)\n"
    b"class AccountRecord:\n"
    b"    schema_version: ClassVar[int] = 1\n"
    b'    label_kind: "ClassVar[str]" = "account"\n'
    b"    _internal: str = ''\n"
    b"    id: str = ''\n"
    b"    kind: str = ''\n"
    b"    role: str = ''\n"
    b"    username: str = ''\n"
    b"    def helper(self) -> str:\n"
    b"        local_only: str = 'x'\n"
    b"        return local_only\n"
)

TS_ACCOUNT = (
    b"export interface StoredAccount {\n"
    b"  readonly id: string;\n"
    b"  kind: string;\n"
    b"  role?: string;\n"
    b"  username: string;\n"
    b"  _secret: string;\n"
    b"}\n"
)

PY_OUTCOME_ENUM = (
    b"from enum import StrEnum\n\n"
    b"class StopOutcome(StrEnum):\n"
    b"    BUDGET_SPENT = 'budget_spent'\n"
    b"    BUSY = 'busy'\n"
    b"    NOT_ENABLED = 'not_enabled'\n"
    b"    UNAVAILABLE = 'unavailable'\n"
    b"    _IGNORED = 'x'\n"
)

TS_OUTCOME_UNION = (
    b"export type AgentProblem =\n"
    b"  | 'budget_spent'\n"
    b"  | 'busy'\n"
    b"  | 'not-enabled'\n"
    b"  | 'unavailable';\n"
)


def shape_from(repo: str, path: str, source: bytes, *, package: str = "app", scope: Scope = Scope.PROD) -> ShapeUnit:
    extracted = shp.extract_shapes(path, source)
    assert not extracted.unread
    assert len(extracted.shapes) == 1
    return shp.materialize_shape(extracted.shapes[0], repo, package, path, scope)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        pytest.param("displayName", "display_name", id="camelCase"),
        pytest.param("HTTPStatus", "http_status", id="acronym"),
        pytest.param("not-enabled", "not_enabled", id="kebab"),
        pytest.param("not enabled", "not_enabled", id="spaces"),
        pytest.param("BUDGET_SPENT", "budget_spent", id="upper snake"),
        pytest.param("  _edge_  ", "edge", id="strip underscores"),
        pytest.param("---", "", id="punctuation only"),
    ],
)
def test_normalize_member_folds_conventions_to_snake_case(raw, expected):
    assert shp.normalize_member(raw) == expected


def test_python_extraction_handles_dataclass_record_enum_classvar_nesting_and_duplicates():
    source = (
        b"import dataclasses\n"
        b"from enum import Enum\n"
        b"from typing import ClassVar, Generic, NamedTuple, TypedDict, TypeVar\n"
        b"T = TypeVar('T')\n\n"
        b"class PlainHelper:\n"
        b"    a: int\n    b: int\n    c: int\n    d: int\n\n"
        b"@dataclasses.dataclass\n"
        b"class _SessionRow:\n"
        b"    table_name: ClassVar = 'sessions'\n"
        b"    tag: 'typing.ClassVar[str]' = 'row'\n"
        b"    model_config = {'frozen': True}\n"
        b"    session_id: 'str'\n"
        b"    account_id: str\n"
        b"    expires_at: int\n"
        b"    created_at: int\n"
        b"    _hidden: str\n\n"
        b"class Outer:\n"
        b"    class Inner(Generic[T], BaseModel):\n"
        b"        alpha: int\n        beta: int\n        gamma: int\n        delta: int\n\n"
        b"class SmallRecord(TypedDict):\n"
        b"    only_one: str\n    only_two: str\n\n"
        b"class PairMode(Enum):\n"
        b"    note: str\n"
        b"    skip_me: ClassVar[int] = 1\n"
        b"    _PRIVATE = 'p'\n"
        b"    ALPHA = BETA = 'a'\n"
        b"    GAMMA: str = 'g'\n"
        b"    DELTA = 'd'\n\n"
        b"if True:\n"
        b"    class Dup(NamedTuple):\n"
        b"        one: int\n        two: int\n        three: int\n        four: int\n"
        b"else:\n"
        b"    class Dup(NamedTuple):\n"
        b"        one: int\n        two: int\n        three: int\n        four: int\n"
    )
    extracted = shp.extract_shapes("src/models.py", source)
    assert not extracted.unread
    by_sym = {s.symbol: s for s in extracted.shapes}
    assert list(by_sym) == ["_SessionRow", "Outer.Inner", "PairMode", "Dup", "Dup#2"]
    assert by_sym["_SessionRow"].shape_kind is ShapeKind.DATACLASS
    assert by_sym["_SessionRow"].members == ("account_id", "created_at", "expires_at", "session_id")
    assert by_sym["Outer.Inner"].shape_kind is ShapeKind.RECORD
    assert by_sym["PairMode"].shape_kind is ShapeKind.ENUM
    assert by_sym["PairMode"].members == ("alpha", "beta", "delta", "gamma")
    assert shp.extract_shapes("src/bad.py", b"class Broken(:\n").unread is True


TS_COMPLEX_SHAPES = (
    b"const type = 'not a declaration';\n"
    b"const obj = { interface: 1 };\n"
    b"obj.interface = 2;\n"
    b"export interface GenericBox<T extends Record<string, unknown>> extends Base<T> {\n"
    b"  readonly id: string;\n"
    b"  readonly?: boolean;\n"
    b"  'content-type': string;\n"
    b"  [index: string]: unknown;\n"
    b"  (callArg: string): void;\n"
    b"  <U>(genericCall: U): U;\n"
    b"  nested: {\n"
    b"    innerOne: string\n"
    b"    innerTwo: number\n"
    b"  }\n"
    b"  multiline:\n"
    b"    | 'fast'\n"
    b"    | 'slow'\n"
    b"  handler: (\n"
    b"    event: MouseEvent,\n"
    b"  ) =>\n"
    b"    Promise<Array<() => number>>\n"
    b"  tags: [\n"
    b"    string,\n"
    b"    number,\n"
    b"  ]\n"
    b"  listen(cb: () => void): void;\n"
    b"  map<V>(fn: (v: V) => V): V;;\n"
    b"  _privateField: string,\n"
    b"  trailingProp: number,\n"
    b"}\n"
    b"declare type ObjectAlias<T = { a: 1 }> = {\n"
    b"  firstField: T\n"
    b"  secondField: string\n"
    b"  thirdField: number\n"
    b"  fourthField: boolean\n"
    b"};\n"
    b"type DupShape = 'alpha' | 'beta' | 'gamma' | 'delta'\n"
    b"export default interface DupShape { one: 1; two: 2; three: 3; four: 4 }\n"
    b"type Tiny = 'a' | 'b';\n"
    b"type NotPureUnion = 'a' | 'b' | number | 'c';\n"
    b"type Conditional = 'a' extends string ? 'b' : 'c';\n"
    b"type AliasToPrim = number;\n"
    b"type BadSyntax;\n"
    b"type ;\n"
    b"interface ;\n"
    b"interface ForwardExtends extends Foo;\n"
    b"interface MissingBody extends Foo\n"
    b"type TrailingEq =\n"
)


def test_typescript_extraction_covers_interfaces_type_objects_unions_and_edge_cases():
    extracted = shp.extract_shapes("src/types.ts", TS_COMPLEX_SHAPES)
    assert not extracted.unread
    by_sym = {s.symbol: s for s in extracted.shapes}
    assert list(by_sym) == ["GenericBox", "ObjectAlias", "DupShape", "DupShape#2"]
    assert by_sym["GenericBox"].members == (
        "content_type", "handler", "id", "listen", "map", "multiline", "nested", "readonly", "tags", "trailing_prop",
    )
    assert by_sym["ObjectAlias"].shape_kind is ShapeKind.INTERFACE
    assert by_sym["DupShape"].shape_kind is ShapeKind.UNION
    assert by_sym["DupShape#2"].shape_kind is ShapeKind.INTERFACE

    for edge_ts in (
        b"interface Unclosed { a: 1; b: 2; c: 3; d: 4",
        b"type UnclosedObj = { a: 1; b: 2; c: 3; d: 4",
        b"type TrailingPipe = 'a' |",
        b"type UnionAtEof = 'a' | 'b' | 'c' | 'd'",
    ):
        assert not shp.extract_shapes("src/edge.ts", edge_ts).unread
    assert len(shp.extract_shapes("src/eof.ts", b"type EofUnion = 'a' | 'b' | 'c' | 'd'").shapes) == 1
    assert shp.extract_shapes("src/eof_ext.ts", b"interface X extends A<B>").shapes == ()
    assert shp.extract_shapes("src/end_token.ts", b"interface X { lone").shapes == ()
    assert shp.extract_shapes("src/plain.js", TS_ACCOUNT) == ExtractedShapes(())
    assert shp.extract_shapes("src/plain.mjs", TS_ACCOUNT) == ExtractedShapes(())
    assert shp.extract_shapes("styles/main.css", b"body {}").shapes == ()
    assert shp.extract_shapes("src/bad.ts", b"\xff\xfe").unread is True
    assert shp.extract_shapes("src/unclosed.ts", b"/* unclosed comment").unread is True


def test_svelte_and_vue_extract_script_blocks_with_exact_line_numbers():
    svelte = (
        b"<!-- <script lang='ts'>interface Ignored { a: 1; b: 2; c: 3; d: 4 }</script> -->\n"
        b"<script />\n"
        b"<script></script>\n"
        b"<script\n"
        b'  lang="ts"\n'
        b">\n"
        b"export interface FigureHandle {\n"
        b"  frame: () => void;\n"
        b"  gesture: (name: string) => void;\n"
        b"  listen: () => void;\n"
        b"  speak: (text: string) => void;\n"
        b"}\n"
        b"const check = 1 < 2 && 3 > 1;\n"
        b"</script>\n"
        b"<div>hello</div>\n"
    )
    extracted = shp.extract_shapes("src/Figure.svelte", svelte)
    assert not extracted.unread
    assert len(extracted.shapes) == 1
    assert extracted.shapes[0].symbol == "FigureHandle"
    assert extracted.shapes[0].start_line == 7
    assert extracted.shapes[0].end_line == 12

    vue = b"<template><div/></template>\n<script lang='ts'>\n" + TS_OUTCOME_UNION + b"</script>\n"
    vue_res = shp.extract_shapes("src/Panel.vue", vue)
    assert not vue_res.unread
    assert [(s.symbol, s.start_line, s.shape_kind) for s in vue_res.shapes] == [("AgentProblem", 3, ShapeKind.UNION)]


def test_cross_language_search_like_diff_and_clustering_respect_scope_and_thresholds():
    py_acc = shape_from("org/alpha", "src/account.py", PY_ACCOUNT, package="overnightworks-alpha")
    ts_acc = shape_from("org/beta", "frontend/src/account.ts", TS_ACCOUNT)
    py_out = shape_from("org/agents", "src/outcome.py", PY_OUTCOME_ENUM)
    ts_out = shape_from("org/design", "src/outcome.ts", TS_OUTCOME_UNION)
    sup_a = shape_from("org/alpha", "tests/support/account.py", PY_ACCOUNT, scope=Scope.SUPPORT)
    sup_b = shape_from("org/beta", "tests/support/account.py", PY_ACCOUNT, scope=Scope.SUPPORT)
    ts_only_a = shape_from("org/gamma", "src/a.ts", TS_OUTCOME_UNION)
    low_overlap = ShapeUnit(
        "org/delta", "app", "src/low.py", "Partial", 1, 8, LanguageFamily.PYTHON, Scope.PROD,
        ShapeKind.DATACLASS, ("alpha", "beta", "gamma", "id", "kind", "role"), (),
    )
    two_shared = ShapeUnit(
        "org/delta", "app", "src/two.py", "Two", 1, 8, LanguageFamily.PYTHON, Scope.PROD,
        ShapeKind.DATACLASS, ("id", "kind", "other_one", "other_two"), (),
    )

    corpus = [py_acc, ts_acc, py_out, ts_out, sup_a, sup_b, low_overlap, two_shared]
    word_hits = shp.find_shape_words(corpus, ["stop", "outcome"])
    assert word_hits[0].unit == py_out
    assert shp.find_shape_words(corpus, ["zzzzunknown"]) == []

    like_hits = shp.find_like_shape(corpus, py_acc)
    assert [h.unit for h in like_hits] == [sup_a, ts_acc, sup_b]
    assert all(h.score == 1.0 for h in like_hits)

    assert shp.diff_shapes(corpus, []) == DiffResult((), ())
    edited_acc = shape_from("Org/Alpha", "src/account.py", PY_ACCOUNT.replace(b"    username: str = ''\n", b"    username: str = ''\n    email: str = ''\n"))
    diff = shp.diff_shapes([py_acc, ts_acc], [edited_acc, two_shared])
    assert len(diff.matches) == 1
    assert len(diff.edited_twins) == 1
    assert diff.edited_twins[0].siblings[0].unit == ts_acc

    # Same-repo only edit produces match with same-repo sibling, no cross-repo edited twin notice
    same_copy = shape_from("org/alpha", "src/copy.py", PY_ACCOUNT)
    same_diff = shp.diff_shapes([py_acc, same_copy], [edited_acc])
    assert len(same_diff.matches) == 1
    assert same_diff.edited_twins == ()

    pool = [py_acc, same_copy, ts_acc, py_out, ts_out, sup_a, sup_b, ts_only_a, low_overlap, two_shared]
    clusters = shp.scan_shape_clusters(pool)
    assert clusters == shp.scan_shape_clusters(list(reversed(pool)))
    by_scope_lang = {(c.scope, c.lang) for c in clusters}
    assert by_scope_lang == {(Scope.PROD, "py+ts"), (Scope.SUPPORT, "py")}
    assert len(clusters) == 3

    ts_pair = shp.scan_shape_clusters([ts_out, ts_only_a])
    assert [(c.lang, c.repos) for c in ts_pair] == [("ts", ("org/design", "org/gamma"))]
    assert shp.scan_shape_clusters([py_acc]) == []


def test_shape_cache_encoding_roundtrips_and_rejects_malformed_payloads():
    shape = ExtractedShape("AccountRecord", 4, 12, LanguageFamily.PYTHON, ShapeKind.DATACLASS, ("id", "kind", "role", "username"), "b" * 64)
    entry = ExtractedShapes((shape,), unread=False)
    assert shp.decode_shapes(shp.encode_shapes(entry)) == entry
    for bad in [
        "not a dict",
        {"shapes_unread": "no", "shapes": []},
        {"shapes_unread": False, "shapes": ["not a dict"]},
        {"shapes_unread": False, "shapes": [{"symbol": "A", "members": "not-list"}]},
        {"shapes_unread": False, "shapes": [{"symbol": "A", "members": []}]},
        {
            "shapes_unread": False,
            "shapes": [{"symbol": "A", "start_line": 1, "end_line": 5, "lang": "py", "shape_kind": "bogus", "members": [], "body_hash": "x"}],
        },
    ]:
        assert shp.decode_shapes(bad) is None
