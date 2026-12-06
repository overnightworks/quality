"""Pure text and JSON formatting for `quality twins` (`find`, `diff`, `scan`) across functions and data shapes."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

from quality.fleet_twins_index import (
    CodeUnit,
    DiffMatch,
    EditedTwinNotice,
    PairHit,
    TwinCluster,
    WordHit,
)
from quality.fleet_twins_shapes import (
    ShapeCluster,
    ShapeDiffMatch,
    ShapeEditedTwinNotice,
    ShapePairHit,
    ShapeUnit,
    ShapeWordHit,
)
from quality.output import SEPARATOR, counted

type AnyHit = WordHit | PairHit | ShapeWordHit | ShapePairHit
type AnyDiffMatch = DiffMatch | ShapeDiffMatch
type AnyEditedNotice = EditedTwinNotice | ShapeEditedTwinNotice
type AnyCluster = TwinCluster | ShapeCluster


class TwinsKind(StrEnum):
    """Which twin kinds `quality twins` searches, compares or clusters."""

    ALL = "all"
    FUNCTIONS = "functions"
    SHAPES = "shapes"

    @property
    def includes_functions(self) -> bool:
        return self is not TwinsKind.SHAPES

    @property
    def includes_shapes(self) -> bool:
        return self is not TwinsKind.FUNCTIONS


@dataclass(frozen=True)
class NotSearched:
    """A fleet repository that could not be searched locally."""

    repo: str
    reason: str
    hint: str


@dataclass(frozen=True)
class BehindClone:
    """A local clone whose remote tracking ref lags GitHub's default-branch tip."""

    repo: str
    hint: str


@dataclass(frozen=True)
class FleetSummary:
    """Header and envelope metadata shared by text and JSON formatters."""

    checked: str
    repos_searched: int
    functions_indexed: int
    shapes_indexed: int
    unread_files: int
    not_searched: tuple[NotSearched, ...]
    behind: tuple[BehindClone, ...]
    kind: TwinsKind = TwinsKind.ALL


@dataclass(frozen=True)
class DiffPayload:
    """Combined function and shape diff results ready for text or JSON output."""

    base: str
    changed_functions: int
    changed_shapes: int
    matches: tuple[AnyDiffMatch, ...]
    edited_twins: tuple[AnyEditedNotice, ...]


def hit_item(hit: AnyHit) -> CodeUnit | ShapeUnit:
    """Return the underlying `CodeUnit` or `ShapeUnit` for any hit."""
    return hit.shape if isinstance(hit, ShapeWordHit | ShapePairHit) else hit.unit


def hit_sort_key(hit: AnyHit) -> tuple[float, str, str, int, str]:
    """Deterministic descending-score sort key shared across function and shape hits."""
    item = hit_item(hit)
    return (-hit.score, item.repo, item.path, item.start_line, item.symbol)


def cluster_sort_key(cluster: AnyCluster) -> tuple[int, int, float, str]:
    """Deterministic sort key shared across function and shape clusters."""
    size = len(cluster.shapes) if isinstance(cluster, ShapeCluster) else len(cluster.units)
    return (-len(cluster.repos), -size, -cluster.closest, cluster.id)


def header_lines(summary: FleetSummary) -> list[str]:
    """Build the `checked:`, `not searched:`, `unread:` and optional `behind:` header lines."""
    not_searched = ", ".join(f"{item.repo} ({item.reason})" for item in summary.not_searched) or "none"
    counts = ", ".join(
        (
            counted(summary.repos_searched, "repo"),
            counted(summary.functions_indexed, "function"),
            counted(summary.shapes_indexed, "shape"),
        )
    )
    lines = [
        f"checked: {summary.checked} ({counts})",
        f"not searched: {not_searched}",
        f"unread: {summary.unread_files}",
    ]
    if summary.behind:
        lines.append(f"behind: {', '.join(f'{item.repo} ({item.hint})' for item in summary.behind)}")
    return lines


def _format_hit(hit: AnyHit, *, prefix: str = "") -> list[str]:
    item = hit_item(hit)
    tag = f"{item.scope}, {item.shape_kind}" if isinstance(item, ShapeUnit) else str(item.scope)
    return [
        f"{prefix}{hit.score:.3f}  {item.repo}  [{item.package}]  {item.path}:{item.start_line}  {item.symbol}  ({tag})",
        f"{prefix}       shared: {', '.join(hit.shared)}",
    ]


def _changed_label(item: CodeUnit | ShapeUnit) -> str:
    suffix = f"  ({item.shape_kind})" if isinstance(item, ShapeUnit) else ""
    return f"{item.path}:{item.start_line}  {item.symbol}{suffix}"


def format_find_text(summary: FleetSummary, hits: Sequence[tuple[str | None, AnyHit]]) -> list[str]:
    """Format `quality twins find` results for human output."""
    lines = header_lines(summary)
    if not hits:
        return [*lines, "no matches"]
    for for_symbol, hit in hits:
        lines.extend(_format_hit(hit, prefix=f"[{for_symbol}] " if for_symbol is not None else ""))
    return lines


def format_diff_text(summary: FleetSummary, diff: DiffPayload) -> list[str]:
    """Format `quality twins diff` results for human output."""
    lines = [*header_lines(summary), f"base: {diff.base}"]
    if not diff.matches:
        return [*lines, "no matches"]
    lines.append("matches:")
    for match in diff.matches:
        lines.append(f"  {_changed_label(match.changed)}")
        for hit in match.hits:
            lines.extend(_format_hit(hit, prefix="    "))
    if diff.edited_twins:
        lines.append("edited twins:")
        for notice in diff.edited_twins:
            lines.append(f"  {_changed_label(notice.changed)} has sibling twins in:")
            for sibling in notice.siblings:
                lines.extend(_format_hit(sibling, prefix="    "))
    return lines


def _format_function_cluster(cluster: TwinCluster) -> list[str]:
    summary = SEPARATOR.join(
        (
            counted(len(cluster.repos), "repo"),
            counted(len(cluster.files), "file"),
            counted(len(cluster.units), "function"),
            f"{cluster.loosest:.3f}..{cluster.closest:.3f}",
        )
    )
    lines = [f"[{cluster.id}]  {cluster.scope}  {summary}", f"  shared: {', '.join(cluster.shared)}", "  files:"]
    lines.extend(f"    {f.repo}  [{f.package}]  {f.path}  ({counted(f.functions, 'function')})" for f in cluster.files)
    lines.append("  functions:")
    lines.extend(f"    {u.repo}  [{u.package}]  {u.path}:{u.start_line}  {u.symbol}" for u in cluster.units)
    return lines


def _format_shape_cluster(cluster: ShapeCluster) -> list[str]:
    summary = SEPARATOR.join(
        (
            counted(len(cluster.repos), "repo"),
            counted(len(cluster.files), "file"),
            counted(len(cluster.shapes), "shape"),
            f"{cluster.loosest:.3f}..{cluster.closest:.3f}",
        )
    )
    lines = [
        f"[{cluster.id}]  {cluster.scope}  {cluster.lang}  shape  {summary}",
        f"  shared: {', '.join(cluster.shared)}",
        "  files:",
    ]
    lines.extend(f"    {f.repo}  [{f.package}]  {f.path}  ({counted(f.shapes, 'shape')})" for f in cluster.files)
    lines.append("  shapes:")
    lines.extend(
        f"    {s.repo}  [{s.package}]  {s.path}:{s.start_line}  {s.symbol}  ({s.shape_kind})" for s in cluster.shapes
    )
    return lines


def format_scan_text(summary: FleetSummary, clusters: Sequence[AnyCluster]) -> list[str]:
    """Format `quality twins scan` clusters for human output."""
    lines = header_lines(summary)
    if not clusters:
        return [*lines, "no clusters"]
    for cluster in clusters:
        if isinstance(cluster, ShapeCluster):
            lines.extend(_format_shape_cluster(cluster))
        else:
            lines.extend(_format_function_cluster(cluster))
    return lines


def json_envelope(command: str, summary: FleetSummary) -> dict[str, object]:
    """Build the common JSON envelope shared by `find`, `diff` and `scan`."""
    return {
        "ok": True,
        "command": command,
        "kind": str(summary.kind),
        "checked": summary.checked,
        "repos_searched": summary.repos_searched,
        "functions_indexed": summary.functions_indexed,
        "shapes_indexed": summary.shapes_indexed,
        "unread_files": summary.unread_files,
        "not_searched": [{"repo": i.repo, "reason": i.reason, "hint": i.hint} for i in summary.not_searched],
        "behind": [{"repo": i.repo, "hint": i.hint} for i in summary.behind],
    }


def hit_to_json(hit: AnyHit, for_symbol: str | None = None) -> dict[str, object]:
    """Serialize any function or shape hit to JSON-compatible primitives."""
    item = hit_item(hit)
    if isinstance(item, ShapeUnit):
        base: dict[str, object] = {
            "kind": "shape",
            "shape_kind": str(item.shape_kind),
            "score": hit.score,
            "repo": item.repo,
            "package": item.package,
            "path": item.path,
            "symbol": item.symbol,
            "line": item.start_line,
            "end_line": item.end_line,
            "scope": str(item.scope),
            "members": list(item.members),
            "shared": list(hit.shared),
        }
    else:
        base = {
            "kind": "function",
            "score": hit.score,
            "repo": item.repo,
            "package": item.package,
            "path": item.path,
            "symbol": item.symbol,
            "line": item.start_line,
            "end_line": item.end_line,
            "loc": item.loc,
            "scope": str(item.scope),
            "shared": list(hit.shared),
        }
    return {**base, "for_symbol": for_symbol} if for_symbol is not None else base


def ref_to_json(item: CodeUnit | ShapeUnit) -> dict[str, object]:
    """Serialize a changed function or shape reference for `diff` output."""
    if isinstance(item, ShapeUnit):
        return {
            "kind": "shape",
            "shape_kind": str(item.shape_kind),
            "path": item.path,
            "symbol": item.symbol,
            "line": item.start_line,
            "scope": str(item.scope),
            "members": list(item.members),
        }
    return {"kind": "function", "path": item.path, "symbol": item.symbol, "line": item.start_line, "scope": str(item.scope)}


def cluster_to_json(cluster: AnyCluster) -> dict[str, object]:
    """Serialize a function or shape cluster to JSON-compatible primitives."""
    if isinstance(cluster, ShapeCluster):
        return {
            "id": cluster.id,
            "kind": "shape",
            "scope": str(cluster.scope),
            "lang": cluster.lang,
            "repos": list(cluster.repos),
            "files": [{"repo": f.repo, "package": f.package, "path": f.path, "shapes": f.shapes} for f in cluster.files],
            "shapes": [
                {
                    "repo": s.repo,
                    "package": s.package,
                    "path": s.path,
                    "symbol": s.symbol,
                    "line": s.start_line,
                    "end_line": s.end_line,
                    "shape_kind": str(s.shape_kind),
                    "members": list(s.members),
                }
                for s in cluster.shapes
            ],
            "closest": cluster.closest,
            "loosest": cluster.loosest,
            "shared": list(cluster.shared),
        }
    return {
        "id": cluster.id,
        "kind": "function",
        "scope": str(cluster.scope),
        "lang": str(cluster.lang),
        "repos": list(cluster.repos),
        "files": [{"repo": f.repo, "package": f.package, "path": f.path, "functions": f.functions} for f in cluster.files],
        "functions": [
            {
                "repo": u.repo,
                "package": u.package,
                "path": u.path,
                "symbol": u.symbol,
                "line": u.start_line,
                "end_line": u.end_line,
                "loc": u.loc,
            }
            for u in cluster.units
        ],
        "closest": cluster.closest,
        "loosest": cluster.loosest,
        "shared": list(cluster.shared),
    }


def find_json(summary: FleetSummary, query: Mapping[str, object], hits: Sequence[tuple[str | None, AnyHit]]) -> dict[str, object]:
    """Build the JSON response for `quality twins find`."""
    return {
        **json_envelope("find", summary),
        "query": dict(query),
        "hits": [hit_to_json(hit, for_symbol) for for_symbol, hit in hits],
    }


def diff_json(summary: FleetSummary, diff: DiffPayload) -> dict[str, object]:
    """Build the JSON response for `quality twins diff`."""
    return {
        **json_envelope("diff", summary),
        "base": diff.base,
        "changed_functions": diff.changed_functions,
        "changed_shapes": diff.changed_shapes,
        "matches": [
            {"changed": ref_to_json(match.changed), "hits": [hit_to_json(hit) for hit in match.hits]}
            for match in diff.matches
        ],
        "edited_twins": [
            {"changed": ref_to_json(notice.changed), "siblings": [hit_to_json(sibling) for sibling in notice.siblings]}
            for notice in diff.edited_twins
        ],
    }


def scan_json(summary: FleetSummary, clusters: Sequence[AnyCluster]) -> dict[str, object]:
    """Build the JSON response for `quality twins scan`."""
    return {
        **json_envelope("scan", summary),
        "clusters": [cluster_to_json(cluster) for cluster in clusters],
    }
