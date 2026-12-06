"""Pure data-shape extraction, member-name Jaccard matching and clustering for `quality twins`.

This module performs no filesystem, subprocess or network I/O: every entry point operates on in-memory bytes and
immutable records. Python shapes (`@dataclass`, `BaseModel`/`TypedDict`/`NamedTuple`, `Enum` family) are extracted via
`ast.parse`; TypeScript/Svelte/Vue shapes (`interface`, object `type` aliases, string literal unions) are extracted via
`typescript_tokens.tokenize` paired with stdlib `HTMLParser` for `<script>` blocks.
"""

import ast
import hashlib
import re
from collections import Counter, defaultdict
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from enum import StrEnum
from html.parser import HTMLParser

from quality import ratchet, typescript_tokens
from quality.fleet_twins_index import (
    CAMEL_ACRONYM_RE,
    CAMEL_LOWER_RE,
    CLUSTER_ID_LENGTH,
    DEFAULT_LIMIT,
    TOP_SHARED_TERMS,
    Edge,
    LanguageFamily,
    Scope,
    TermBag,
    UnitIdentity,
    bag_with_bigrams,
    connected_components,
    rank_word_bags,
    subtokens,
)
from quality.typescript_tokens import Kind, ScriptSyntaxError, Token

SHAPE_EXTRACTOR_SPEC = "twins-shapes-v1:py-ast+ts-tokens:min-members=4"

MIN_SHAPE_MEMBERS = 4
SHAPE_PAIR_THRESHOLD = 0.75
MIN_SHARED_MEMBERS = 3

SEP_RE = re.compile(r"[-\s]+")
RECORD_BASES = frozenset({"BaseModel", "TypedDict", "NamedTuple"})
ENUM_BASES = frozenset({"Enum", "StrEnum", "IntEnum", "Flag", "IntFlag"})
DECL_PREFIX_KEYWORDS = frozenset({"export", "declare", "default"})
DECL_PREFIX_PUNCT = frozenset({";", "}"})
MEMBER_NEXT_PUNCT = frozenset({":", "?", "(", "<"})
CONTINUATION_PUNCT = frozenset({":", "|", "&", "?", "=", "<", "+", "-"})
CONTINUATION_KEYWORDS = frozenset({"extends"})


class ShapeKind(StrEnum):
    """The five data-shape categories indexed across Python and TypeScript."""

    DATACLASS = "dataclass"
    RECORD = "record"
    ENUM = "enum"
    INTERFACE = "interface"
    UNION = "union"


@dataclass(frozen=True)
class ExtractedShape:
    """Path-independent features of one extracted data shape, safe to cache per `(suffix, blob_sha)`."""

    symbol: str
    start_line: int
    end_line: int
    lang: LanguageFamily
    shape_kind: ShapeKind
    members: tuple[str, ...]
    body_hash: str


@dataclass(frozen=True)
class ExtractedShapes:
    """What extracting data shapes from one source file produced; `unread` is True when decoding or parsing failed."""

    shapes: tuple[ExtractedShape, ...]
    unread: bool = False


@dataclass(frozen=True)
class ShapeUnit:
    """One indexed data shape tied to its repository, package label, file path, scope and lexical search bag."""

    repo: str
    package: str
    path: str
    symbol: str
    start_line: int
    end_line: int
    lang: LanguageFamily
    scope: Scope
    shape_kind: ShapeKind
    members: tuple[str, ...]
    lex: TermBag

    @property
    def identity(self) -> UnitIdentity:
        return (self.repo.lower(), self.path, self.symbol)


@dataclass(frozen=True)
class ShapeWordHit:
    """A ranked data-shape hit returned by `find_shape_words`."""

    shape: ShapeUnit
    score: float
    shared: tuple[str, ...]


@dataclass(frozen=True)
class ShapePairHit:
    """A ranked data-shape twin match returned by `find_like_shape` or `diff_shapes`."""

    shape: ShapeUnit
    score: float
    shared: tuple[str, ...]


@dataclass(frozen=True)
class ShapeDiffMatch:
    """One changed data shape and the fleet shapes that match it."""

    changed: ShapeUnit
    hits: tuple[ShapePairHit, ...]


@dataclass(frozen=True)
class ShapeEditedTwinNotice:
    """An edited data shape that already has sibling twins in other repositories."""

    changed: ShapeUnit
    siblings: tuple[ShapePairHit, ...]


@dataclass(frozen=True)
class ShapeDiffResult:
    """The combined output of `diff_shapes`: matches for changed shapes and notices for edited twins."""

    matches: tuple[ShapeDiffMatch, ...]
    edited_twins: tuple[ShapeEditedTwinNotice, ...]


@dataclass(frozen=True)
class ShapeFileRollup:
    """File-level summary inside a data-shape twin cluster."""

    repo: str
    package: str
    path: str
    shapes: int


@dataclass(frozen=True)
class ShapeCluster:
    """One connected component of cross-repo twin data shapes within a single `Scope` pool."""

    id: str
    scope: Scope
    lang: str
    repos: tuple[str, ...]
    files: tuple[ShapeFileRollup, ...]
    shapes: tuple[ShapeUnit, ...]
    closest: float
    loosest: float
    shared: tuple[str, ...]


@dataclass(frozen=True)
class _ParsedShape:
    name: str
    start_line: int
    end_line: int
    shape_kind: ShapeKind
    raw_members: list[str]
    next_index: int


@dataclass
class _BraceCursor:
    depth: int = 1
    paren: int = 0
    bracket: int = 0
    angle: int = 0
    at_start: bool = True
    prev_is_arrow: bool = False

    def at_top_level(self) -> bool:
        return self.depth == 1 and self.paren == 0 and self.bracket == 0 and self.angle == 0


def normalize_member(name: str) -> str:
    """Normalize camelCase, kebab-case, spaces and UPPER_CASE member names to lowercase snake_case."""
    separated = CAMEL_ACRONYM_RE.sub(r"\1_\2", CAMEL_LOWER_RE.sub(r"\1_\2", name))
    return SEP_RE.sub("_", separated).lower().strip("_")


def _normalized_members(raw_members: Sequence[str]) -> tuple[str, ...]:
    return tuple(sorted({norm for raw in raw_members if (norm := normalize_member(raw))}))


def _shape_body_hash(kind: ShapeKind, raw_members: Sequence[str]) -> str:
    return hashlib.sha256("\n".join((str(kind), *raw_members)).encode("utf-8")).hexdigest()


def materialize_shape(extracted: ExtractedShape, repo: str, package: str, path: str, scope: Scope) -> ShapeUnit:
    """Bind a cached `ExtractedShape` to its repository, package label, file path, scope and word-search bag."""
    tokens = subtokens(extracted.symbol) * 2 + [tok for member in extracted.members for tok in subtokens(member)]
    return ShapeUnit(
        repo=repo,
        package=package,
        path=path,
        symbol=extracted.symbol,
        start_line=extracted.start_line,
        end_line=extracted.end_line,
        lang=extracted.lang,
        scope=scope,
        shape_kind=extracted.shape_kind,
        members=extracted.members,
        lex=bag_with_bigrams(tokens),
    )


def _base_name(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id
    return node.attr if isinstance(node, ast.Attribute) else ""


def _is_dataclass_decorator(decorator: ast.expr) -> bool:
    target = decorator.func if isinstance(decorator, ast.Call) else decorator
    return _base_name(target) == "dataclass"


def _py_shape_kind(node: ast.ClassDef) -> ShapeKind | None:
    if any(_is_dataclass_decorator(dec) for dec in node.decorator_list):
        return ShapeKind.DATACLASS
    bases = {_base_name(base) for base in node.bases}
    if bases & ENUM_BASES:
        return ShapeKind.ENUM
    if bases & RECORD_BASES:
        return ShapeKind.RECORD
    return None


def _is_classvar(annotation: ast.expr) -> bool:
    target = annotation.value if isinstance(annotation, ast.Subscript) else annotation
    if isinstance(target, ast.Constant) and isinstance(target.value, str):
        head = target.value.partition("[")[0].strip()
        return head == "ClassVar" or head.endswith(".ClassVar")
    return _base_name(target) == "ClassVar"


def _py_raw_members(node: ast.ClassDef, kind: ShapeKind) -> list[str]:
    members: list[str] = []
    for stmt in node.body:
        if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
            if (
                (kind is not ShapeKind.ENUM or stmt.value is not None)
                and not _is_classvar(stmt.annotation)
                and not stmt.target.id.startswith("_")
            ):
                members.append(stmt.target.id)
        elif kind is ShapeKind.ENUM and isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                if isinstance(target, ast.Name) and not target.id.startswith("_"):
                    members.append(target.id)
    return members


def _extract_python_shapes(path: str, source: bytes) -> ExtractedShapes:
    try:
        text = ratchet.python_text(source)
        tree = ast.parse(text, filename=path)
    except ratchet.PARSE_ERRORS:
        return ExtractedShapes((), unread=True)
    symbols = ratchet.qualified_symbols(tree)
    occurrences: Counter[str] = Counter()
    extracted: list[ExtractedShape] = []
    for node in sorted((n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)), key=lambda n: n.lineno):
        kind = _py_shape_kind(node)
        if kind is None:
            continue
        raw_members = _py_raw_members(node, kind)
        members = _normalized_members(raw_members)
        if len(members) < MIN_SHAPE_MEMBERS:
            continue
        qualified = symbols[node.lineno]
        occurrences[qualified] += 1
        symbol = ratchet.nth(qualified, occurrences[qualified])
        end_line = node.end_lineno or node.lineno
        extracted.append(
            ExtractedShape(symbol, node.lineno, end_line, LanguageFamily.PYTHON, kind, members, _shape_body_hash(kind, raw_members))
        )
    return ExtractedShapes(tuple(extracted))


class _ScriptExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.blocks: list[tuple[int, str]] = []
        self._in_script = False
        self._parts: list[tuple[int, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "script":
            self._in_script = True
            self._parts = []

    def handle_data(self, data: str) -> None:
        if self._in_script:
            self._parts.append((self.getpos()[0], data))

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "script" and self._in_script:
            self._in_script = False
            if self._parts:
                self.blocks.append((self._parts[0][0], "".join(chunk for _, chunk in self._parts)))


def _script_blocks(text: str) -> list[tuple[int, str]]:
    parser = _ScriptExtractor()
    parser.feed(text)
    parser.close()
    return parser.blocks


def _is_punct(token: Token, value: str) -> bool:
    return token.kind is Kind.PUNCTUATION and token.value == value


def _at_declaration_start(tokens: Sequence[Token], index: int) -> bool:
    if index == 0:
        return True
    prev = tokens[index - 1]
    if prev.line != tokens[index].line:
        return True
    if prev.kind is Kind.IDENTIFIER:
        return prev.value in DECL_PREFIX_KEYWORDS
    return prev.kind is Kind.PUNCTUATION and prev.value in DECL_PREFIX_PUNCT


def _skip_angles(tokens: Sequence[Token], index: int) -> int:
    if index >= len(tokens) or not _is_punct(tokens[index], "<"):
        return index
    depth = 1
    cursor = index + 1
    while cursor < len(tokens) and depth > 0:
        tok = tokens[cursor]
        if _is_punct(tok, "<"):
            depth += 1
        elif _is_punct(tok, ">") and not _is_punct(tokens[cursor - 1], "="):
            depth -= 1
        cursor += 1
    return cursor


def _is_continuation(prev: Token, prev_is_arrow: bool) -> bool:
    if prev_is_arrow:
        return True
    if prev.kind is Kind.PUNCTUATION:
        return prev.value in CONTINUATION_PUNCT
    return prev.kind is Kind.IDENTIFIER and prev.value in CONTINUATION_KEYWORDS


def _next_is_member_punct(tokens: Sequence[Token], index: int) -> bool:
    if index + 1 >= len(tokens):
        return False
    nxt = tokens[index + 1]
    return nxt.kind is Kind.PUNCTUATION and nxt.value in MEMBER_NEXT_PUNCT


def _consume_member_start(tokens: Sequence[Token], index: int, cursor: _BraceCursor, members: list[str]) -> bool:
    tok = tokens[index]
    if tok.kind is Kind.PUNCTUATION and tok.value in {";", ","}:
        return True
    if tok.kind is Kind.IDENTIFIER and tok.value == "readonly" and not _next_is_member_punct(tokens, index):
        return True
    if tok.kind in {Kind.IDENTIFIER, Kind.STRING} and _next_is_member_punct(tokens, index):
        if not tok.value.startswith("_"):
            members.append(tok.value)
        cursor.at_start = False
        return True
    cursor.at_start = False
    return False


def _step_delimiters(cursor: _BraceCursor, token: Token, prev: Token) -> None:
    if token.kind is not Kind.PUNCTUATION:
        return
    match token.value:
        case "{":
            cursor.depth += 1
        case "}":
            cursor.depth -= 1
        case "(":
            cursor.paren += 1
        case ")":
            cursor.paren = max(0, cursor.paren - 1)
        case "[":
            cursor.bracket += 1
        case "]":
            cursor.bracket = max(0, cursor.bracket - 1)
        case "<":
            cursor.angle += 1
        case ">":
            if not _is_punct(prev, "="):
                cursor.angle = max(0, cursor.angle - 1)
        case ";" | ",":
            if cursor.at_top_level():
                cursor.at_start = True


def _parse_brace_members(tokens: Sequence[Token], open_brace: int) -> tuple[list[str], int] | None:
    members: list[str] = []
    cursor = _BraceCursor()
    prev = tokens[open_brace]
    index = open_brace + 1
    while index < len(tokens):
        tok = tokens[index]
        if cursor.at_top_level() and tok.line != prev.line and not _is_continuation(prev, cursor.prev_is_arrow):
            cursor.at_start = True
        if _is_punct(tok, "}") and cursor.depth == 1:
            return members, index
        consumed = _consume_member_start(tokens, index, cursor, members) if cursor.at_top_level() and cursor.at_start else False
        if not consumed:
            _step_delimiters(cursor, tok, prev)
        cursor.prev_is_arrow = _is_punct(tok, ">") and _is_punct(prev, "=")
        prev = tok
        index += 1
    return None


def _skip_extends(tokens: Sequence[Token], cursor: int) -> int:
    angle = 0
    while cursor < len(tokens):
        tok = tokens[cursor]
        if _is_punct(tok, "<"):
            angle += 1
        elif _is_punct(tok, ">") and not _is_punct(tokens[cursor - 1], "="):
            angle = max(0, angle - 1)
        elif angle == 0 and tok.kind is Kind.PUNCTUATION and tok.value in {"{", ";"}:
            return cursor
        cursor += 1
    return cursor


def _parse_interface(tokens: Sequence[Token], index: int) -> _ParsedShape | None:
    if index + 1 >= len(tokens) or tokens[index + 1].kind is not Kind.IDENTIFIER:
        return None
    name = tokens[index + 1].value
    cursor = _skip_angles(tokens, index + 2)
    if cursor < len(tokens) and tokens[cursor].kind is Kind.IDENTIFIER and tokens[cursor].value == "extends":
        cursor = _skip_extends(tokens, cursor + 1)
    if cursor >= len(tokens) or not _is_punct(tokens[cursor], "{"):
        return None
    parsed = _parse_brace_members(tokens, cursor)
    if parsed is None:
        return None
    raw_members, end_index = parsed
    return _ParsedShape(name, tokens[index].line, tokens[end_index].line, ShapeKind.INTERFACE, raw_members, end_index + 1)


def _parse_string_union(tokens: Sequence[Token], start_line: int, name: str, cursor: int) -> _ParsedShape | None:
    if _is_punct(tokens[cursor], "|"):
        cursor += 1
    if cursor >= len(tokens) or tokens[cursor].kind is not Kind.STRING:
        return None
    raw_members = [tokens[cursor].value]
    last_line = tokens[cursor].line
    cursor += 1
    while cursor < len(tokens) and _is_punct(tokens[cursor], "|"):
        cursor += 1
        if cursor >= len(tokens) or tokens[cursor].kind is not Kind.STRING:
            return None
        raw_members.append(tokens[cursor].value)
        last_line = tokens[cursor].line
        cursor += 1
    if cursor < len(tokens) and tokens[cursor].line == last_line and not (
        tokens[cursor].kind is Kind.PUNCTUATION and tokens[cursor].value in {";", "}"}
    ):
        return None
    return _ParsedShape(name, start_line, last_line, ShapeKind.UNION, raw_members, cursor)


def _parse_type_alias(tokens: Sequence[Token], index: int) -> _ParsedShape | None:
    if index + 1 >= len(tokens) or tokens[index + 1].kind is not Kind.IDENTIFIER:
        return None
    name = tokens[index + 1].value
    cursor = _skip_angles(tokens, index + 2)
    if cursor >= len(tokens) or not _is_punct(tokens[cursor], "="):
        return None
    cursor += 1
    if cursor >= len(tokens):
        return None
    if _is_punct(tokens[cursor], "{"):
        parsed = _parse_brace_members(tokens, cursor)
        if parsed is None:
            return None
        raw_members, end_index = parsed
        return _ParsedShape(name, tokens[index].line, tokens[end_index].line, ShapeKind.INTERFACE, raw_members, end_index + 1)
    return _parse_string_union(tokens, tokens[index].line, name, cursor)


def _extract_ts_tokens(tokens: Sequence[Token], line_offset: int, occurrences: Counter[str]) -> list[ExtractedShape]:
    extracted: list[ExtractedShape] = []
    index = 0
    while index < len(tokens):
        tok = tokens[index]
        parsed: _ParsedShape | None = None
        if tok.kind is Kind.IDENTIFIER and _at_declaration_start(tokens, index):
            if tok.value == "interface":
                parsed = _parse_interface(tokens, index)
            elif tok.value == "type":
                parsed = _parse_type_alias(tokens, index)
        if parsed is None:
            index += 1
            continue
        members = _normalized_members(parsed.raw_members)
        if len(members) >= MIN_SHAPE_MEMBERS:
            occurrences[parsed.name] += 1
            symbol = ratchet.nth(parsed.name, occurrences[parsed.name])
            extracted.append(
                ExtractedShape(
                    symbol,
                    parsed.start_line + line_offset,
                    parsed.end_line + line_offset,
                    LanguageFamily.SCRIPT,
                    parsed.shape_kind,
                    members,
                    _shape_body_hash(parsed.shape_kind, parsed.raw_members),
                )
            )
        index = parsed.next_index
    return extracted


def _extract_ts_shapes(source: bytes, *, markup: bool) -> ExtractedShapes:
    try:
        text = source.decode("utf-8")
        blocks = _script_blocks(text) if markup else [(1, text)]
        occurrences: Counter[str] = Counter()
        extracted: list[ExtractedShape] = []
        for start_line, body in blocks:
            extracted.extend(_extract_ts_tokens(typescript_tokens.tokenize(body), start_line - 1, occurrences))
    except (UnicodeDecodeError, ScriptSyntaxError):
        return ExtractedShapes((), unread=True)
    return ExtractedShapes(tuple(extracted))


def extract_shapes(path: str, source: bytes) -> ExtractedShapes:
    """Extract all qualifying data shapes from one source file's raw bytes."""
    match ratchet.language_of(path):
        case ratchet.Language.PYTHON:
            return _extract_python_shapes(path, source)
        case ratchet.Language.TYPESCRIPT:
            return _extract_ts_shapes(source, markup=False)
        case ratchet.Language.SVELTE | ratchet.Language.VUE:
            return _extract_ts_shapes(source, markup=True)
        case _:
            return ExtractedShapes(())


def _score_shape_pair(left: ShapeUnit, right: ShapeUnit) -> ShapePairHit | None:
    left_set = frozenset(left.members)
    right_set = frozenset(right.members)
    shared = left_set & right_set
    if len(shared) < MIN_SHARED_MEMBERS:
        return None
    score = len(shared) / len(left_set | right_set)
    if score < SHAPE_PAIR_THRESHOLD:
        return None
    return ShapePairHit(right, round(score, 3), tuple(sorted(shared))[:TOP_SHARED_TERMS])


def find_shape_words(shapes: Sequence[ShapeUnit], words: Sequence[str], *, limit: int = DEFAULT_LIMIT) -> list[ShapeWordHit]:
    """Rank data shapes matching `words` via shared lexical TF-IDF with >= 4-char common-prefix matching."""
    return rank_word_bags(shapes, words, ShapeWordHit, limit=limit)


def find_like_shape(shapes: Sequence[ShapeUnit], target: ShapeUnit, *, limit: int = DEFAULT_LIMIT) -> list[ShapePairHit]:
    """Find fleet data shapes similar to `target` across both Python and TypeScript."""
    hits = [
        hit
        for candidate in shapes
        if candidate.identity != target.identity and (hit := _score_shape_pair(target, candidate)) is not None
    ]
    hits.sort(key=lambda hit: (-hit.score, hit.shape.repo, hit.shape.path, hit.shape.start_line, hit.shape.symbol))
    return hits[:limit]


def diff_shapes(
    fleet_shapes: Sequence[ShapeUnit],
    changed_shapes: Sequence[ShapeUnit],
    *,
    edited_identities: Collection[UnitIdentity] = (),
    limit: int = DEFAULT_LIMIT,
) -> ShapeDiffResult:
    """Match `changed_shapes` against the fleet (excluding each shape's own earlier version) and flag edited twins."""
    if not changed_shapes:
        return ShapeDiffResult((), ())
    changed_ids = {shape.identity for shape in changed_shapes}
    edited_set = set(edited_identities) | (changed_ids & {shape.identity for shape in fleet_shapes})
    remaining = [shape for shape in fleet_shapes if shape.identity not in changed_ids]
    matches: list[ShapeDiffMatch] = []
    notices: list[ShapeEditedTwinNotice] = []
    for changed in changed_shapes:
        hits = [hit for candidate in remaining if (hit := _score_shape_pair(changed, candidate)) is not None]
        hits.sort(key=lambda hit: (-hit.score, hit.shape.repo, hit.shape.path, hit.shape.start_line, hit.shape.symbol))
        if hits:
            matches.append(ShapeDiffMatch(changed, tuple(hits[:limit])))
            siblings = tuple(hit for hit in hits if hit.shape.repo.lower() != changed.repo.lower())[:limit]
            if changed.identity in edited_set and siblings:
                notices.append(ShapeEditedTwinNotice(changed, siblings))
    matches.sort(key=lambda item: (item.changed.path, item.changed.start_line, item.changed.symbol))
    notices.sort(key=lambda item: (item.changed.path, item.changed.start_line, item.changed.symbol))
    return ShapeDiffResult(tuple(matches), tuple(notices))


def _candidate_shape_pairs(shapes: Sequence[ShapeUnit]) -> Counter[tuple[int, int]]:
    postings: dict[str, list[int]] = defaultdict(list)
    for index, shape in enumerate(shapes):
        for member in shape.members:
            postings[member].append(index)
    counts: Counter[tuple[int, int]] = Counter()
    for ids in postings.values():
        for pos, left in enumerate(ids):
            left_repo = shapes[left].repo.lower()
            for right in ids[pos + 1 :]:
                if shapes[right].repo.lower() != left_repo:
                    counts[(left, right)] += 1
    return counts


def _build_shape_cluster(shapes: Sequence[ShapeUnit], node_ids: Sequence[int], edges: Sequence[Edge], scope: Scope) -> ShapeCluster:
    members = tuple(sorted((shapes[index] for index in node_ids), key=lambda s: (s.repo, s.path, s.start_line, s.symbol)))
    repos = tuple(sorted({shape.repo for shape in members}))
    langs = {shape.lang for shape in members}
    cluster_lang = "py+ts" if len(langs) > 1 else str(next(iter(langs)))
    file_counts: Counter[tuple[str, str, str]] = Counter((shape.repo, shape.package, shape.path) for shape in members)
    files = tuple(
        ShapeFileRollup(repo, package, path, count)
        for (repo, package, path), count in sorted(file_counts.items(), key=lambda item: (item[0][0], item[0][2]))
    )
    term_counts: Counter[str] = Counter(term for edge in edges for term in edge.shared)
    shared = tuple(sorted(term_counts, key=lambda term: (-term_counts[term], term))[:TOP_SHARED_TERMS])
    canonical = "shape\n" + "\n".join(f"{shape.repo}:{shape.path}:{shape.symbol}" for shape in members)
    cluster_id = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:CLUSTER_ID_LENGTH]
    scores = [edge.score for edge in edges]
    return ShapeCluster(cluster_id, scope, cluster_lang, repos, files, members, max(scores), min(scores), shared)


def _cluster_shape_pool(shapes: Sequence[ShapeUnit], scope: Scope) -> list[ShapeCluster]:
    if len(shapes) < 2:
        return []
    edges: list[Edge] = []
    for (left, right), shared_count in _candidate_shape_pairs(shapes).items():
        if shared_count < MIN_SHARED_MEMBERS:
            continue
        union_size = len(shapes[left].members) + len(shapes[right].members) - shared_count
        score = shared_count / union_size
        if score >= SHAPE_PAIR_THRESHOLD:
            shared = tuple(sorted(set(shapes[left].members) & set(shapes[right].members)))[:TOP_SHARED_TERMS]
            edges.append(Edge(left, right, round(score, 3), shared))
    return [_build_shape_cluster(shapes, nodes, component_edges, scope) for nodes, component_edges in connected_components(edges)]


def scan_shape_clusters(shapes: Sequence[ShapeUnit]) -> list[ShapeCluster]:
    """Build cross-repo twin data-shape clusters across Python and TypeScript, keeping `prod` and `support` separate."""
    pools: dict[Scope, list[ShapeUnit]] = defaultdict(list)
    for shape in shapes:
        pools[shape.scope].append(shape)
    clusters: list[ShapeCluster] = []
    for scope in Scope:
        clusters.extend(_cluster_shape_pool(pools.get(scope, ()), scope))
    clusters.sort(key=lambda cluster: (-len(cluster.repos), -len(cluster.shapes), -cluster.closest, cluster.id))
    return clusters


def encode_shapes(entry: ExtractedShapes) -> dict[str, object]:
    """Serialize an `ExtractedShapes` record to JSON-compatible primitives for the blob-SHA cache."""
    return {
        "shapes_unread": entry.unread,
        "shapes": [
            {
                "symbol": s.symbol,
                "start_line": s.start_line,
                "end_line": s.end_line,
                "lang": str(s.lang),
                "shape_kind": str(s.shape_kind),
                "members": list(s.members),
                "body_hash": s.body_hash,
            }
            for s in entry.shapes
        ],
    }


def decode_shapes(raw: object) -> ExtractedShapes | None:
    """Deserialize an `ExtractedShapes` record from cached JSON primitives; returns `None` on malformed input."""
    if not isinstance(raw, dict) or not isinstance(raw.get("shapes_unread"), bool) or not isinstance(raw.get("shapes"), list):
        return None
    shapes: list[ExtractedShape] = []
    for item in raw["shapes"]:
        if not isinstance(item, dict) or not isinstance(item.get("members"), list):
            return None
        try:
            shapes.append(
                ExtractedShape(
                    str(item["symbol"]),
                    int(item["start_line"]),
                    int(item["end_line"]),
                    LanguageFamily(item["lang"]),
                    ShapeKind(item["shape_kind"]),
                    tuple(str(member) for member in item["members"]),
                    str(item["body_hash"]),
                )
            )
        except (KeyError, TypeError, ValueError):
            return None
    return ExtractedShapes(tuple(shapes), unread=raw["shapes_unread"])
