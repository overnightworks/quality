"""Pure text and JSON formatting tests for `quality.fleet_twins_format`."""

import pytest

from quality import fleet_twins_format as fmt
from quality.fleet_twins_format import BehindClone, DiffPayload, FleetSummary, NotSearched, TwinsKind
from quality.fleet_twins_index import (
    CodeUnit,
    DiffMatch,
    EditedTwinNotice,
    FileRollup,
    LanguageFamily,
    PairHit,
    Scope,
    TwinCluster,
    WordHit,
)
from quality.fleet_twins_shapes import (
    ShapeCluster,
    ShapeDiffMatch,
    ShapeEditedTwinNotice,
    ShapeFileRollup,
    ShapeKind,
    ShapePairHit,
    ShapeUnit,
    ShapeWordHit,
)

pytestmark = pytest.mark.integration


def _sample_unit(repo: str = "org/alpha", symbol: str = "build_cert") -> CodeUnit:
    return CodeUnit(repo, "app", "src/tls.py", symbol, 1, 18, 15, LanguageFamily.PYTHON, Scope.PROD, (("cert", 2),), ())


def _sample_shape(repo: str = "org/beta", symbol: str = "AccountRecord") -> ShapeUnit:
    return ShapeUnit(
        repo, "overnightworks-beta", "src/account.py", symbol, 10, 16, LanguageFamily.PYTHON, Scope.PROD,
        ShapeKind.DATACLASS, ("id", "kind", "role", "username"), (("account", 2),),
    )


def _summary(*, kind: TwinsKind = TwinsKind.ALL, behind: tuple[BehindClone, ...] = ()) -> FleetSummary:
    return FleetSummary(
        checked="online",
        repos_searched=2,
        functions_indexed=5,
        shapes_indexed=3,
        unread_files=1,
        not_searched=(NotSearched("org/missing", "missing local clone", "gh repo clone org/missing"),),
        behind=behind,
        kind=kind,
    )


def test_find_text_and_json_cover_functions_shapes_for_symbol_and_empty():
    summary = _summary(behind=(BehindClone("org/beta", "git -C /beta fetch origin main"),))
    fn_hit = WordHit(_sample_unit(), 0.85, ("cert",))
    shape_hit = ShapeWordHit(_sample_shape(), 0.92, ("account", "username"))

    empty_text = fmt.format_find_text(summary, [])
    assert empty_text[-1] == "no matches"
    assert any("behind:" in line for line in empty_text)
    assert "3 shapes" in empty_text[0]

    mixed = [("RefSym", shape_hit), (None, fn_hit)]
    text = "\n".join(fmt.format_find_text(summary, mixed))
    assert "[RefSym] 0.920" in text
    assert "(prod, dataclass)" in text
    assert "(prod)" in text

    payload = fmt.find_json(summary, {"words": ["account"]}, mixed)
    assert (payload["kind"], payload["shapes_indexed"], payload["functions_indexed"]) == ("all", 3, 5)
    assert payload["hits"][0]["kind"] == "shape"
    assert payload["hits"][0]["shape_kind"] == "dataclass"
    assert payload["hits"][0]["members"] == ["id", "kind", "role", "username"]
    assert payload["hits"][0]["for_symbol"] == "RefSym"
    assert payload["hits"][1]["kind"] == "function"
    assert "for_symbol" not in payload["hits"][1]


def test_diff_text_and_json_cover_both_function_and_shape_matches_and_notices():
    summary = _summary(kind=TwinsKind.SHAPES)
    fn = _sample_unit()
    fn_sib = PairHit(_sample_unit("org/beta", "make_cert"), 0.88, 0.9, 0.8, ("cert",))
    shape = _sample_shape("org/alpha", "Account")
    shape_sib = ShapePairHit(_sample_shape("org/beta", "AccountRecord"), 1.0, ("id", "kind", "role", "username"))

    empty_diff = DiffPayload("origin/main", 0, 0, (), ())
    assert fmt.format_diff_text(summary, empty_diff)[-1] == "no matches"

    populated = DiffPayload(
        base="origin/main",
        changed_functions=1,
        changed_shapes=1,
        matches=(DiffMatch(fn, (fn_sib,)), ShapeDiffMatch(shape, (shape_sib,))),
        edited_twins=(EditedTwinNotice(fn, (fn_sib,)), ShapeEditedTwinNotice(shape, (shape_sib,))),
    )
    text = "\n".join(fmt.format_diff_text(summary, populated))
    assert "Account  (dataclass)" in text
    assert "edited twins:" in text

    no_notices = DiffPayload("origin/main", 0, 1, (ShapeDiffMatch(shape, (shape_sib,)),), ())
    assert "edited twins:" not in "\n".join(fmt.format_diff_text(summary, no_notices))

    payload = fmt.diff_json(summary, populated)
    assert (payload["changed_functions"], payload["changed_shapes"], payload["kind"]) == (1, 1, "shapes")
    assert payload["matches"][0]["changed"]["kind"] == "function"
    assert payload["matches"][1]["changed"]["kind"] == "shape"
    assert payload["matches"][1]["changed"]["shape_kind"] == "dataclass"
    assert payload["matches"][1]["changed"]["members"] == ["id", "kind", "role", "username"]


def test_scan_text_and_json_cover_function_clusters_shape_clusters_sorting_and_empty():
    summary = _summary()
    assert fmt.format_scan_text(summary, [])[-1] == "no clusters"

    fn_cluster = TwinCluster(
        "aaaa11112222", Scope.PROD, LanguageFamily.PYTHON, ("org/alpha", "org/beta"),
        (FileRollup("org/alpha", "app", "src/tls.py", 1),), (_sample_unit(),), 0.91, 0.91, ("cert",),
    )
    shape_cluster = ShapeCluster(
        "bbbb33334444", Scope.PROD, "py+ts", ("org/alpha", "org/beta", "org/gamma"),
        (ShapeFileRollup("org/beta", "overnightworks-beta", "src/account.py", 1),),
        (_sample_shape(),), 1.0, 0.75, ("id", "kind", "role", "username"),
    )
    ordered = sorted([fn_cluster, shape_cluster], key=fmt.cluster_sort_key)
    assert ordered == [shape_cluster, fn_cluster]

    text = "\n".join(fmt.format_scan_text(summary, ordered))
    assert "[bbbb33334444]  prod  py+ts  shape" in text
    assert "  shapes:" in text
    assert "  functions:" in text

    payload = fmt.scan_json(summary, ordered)
    assert [c["kind"] for c in payload["clusters"]] == ["shape", "function"]
    assert payload["clusters"][0]["shapes"][0]["shape_kind"] == "dataclass"
    assert payload["clusters"][0]["shapes"][0]["members"] == ["id", "kind", "role", "username"]
    assert payload["clusters"][1]["functions"][0]["loc"] == 15
