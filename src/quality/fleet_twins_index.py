"""Pure extraction, TF-IDF scoring, search, diff matching and connected-component clustering for `quality twins`.

This module performs no filesystem, subprocess or network I/O: every entry point works on in-memory bytes and immutable
records. Python functions come from `clones.functions` with docstring stripping and AST structure bigrams; script
functions (`.ts`, `.js`, `.mjs`, `.svelte`, `.vue`) come from `ratchet_scripts.script_functions`. The records, orders
and steps that function and data-shape twins share live here too.
"""

import ast
import hashlib
import math
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from operator import attrgetter
from pathlib import PurePosixPath

from quality import clones, layout, ratchet, ratchet_scripts

EXTRACTOR_SPEC = "twins-index-v2:py-ast-lex+body-hash+lizard-script:min-loc=12:min-tok=20"

MIN_BODY_LINES = 12
MIN_TOKENS = 20
LEX_WEIGHT = 0.73
STRUCT_WEIGHT = 0.27
PAIR_THRESHOLD = 0.52
MIN_LEX_FOR_PAIR = 0.35
MIN_SHARED_UNIGRAMS = 3
MAX_LOC_RATIO = 2.5
MAX_DF_FRACTION = 0.25
STRUCT_MAX_DF_FRACTION = 0.45
SMALL_CORPUS_THRESHOLD = 8
TOP_UNIGRAMS_FOR_POSTING = 20
MAX_POSTING_LENGTH = 250
MIN_PREFIX_LENGTH = 4
EXACT_MATCH_WEIGHT = 1.0
CONTAINS_PREFIX_WEIGHT = 0.85
SHARED_PREFIX_WEIGHT = 0.7
TOP_SHARED_TERMS = 5
DEFAULT_LIMIT = 20
CLUSTER_ID_LENGTH = 12

CAMEL_LOWER_RE = re.compile(r"([a-z])([A-Z])")
CAMEL_ACRONYM_RE = re.compile(r"([A-Z])([A-Z][a-z])")
TOKEN_RUN_RE = re.compile(r"[A-Za-z]+|\d+")
TS_STRUCT_RE = re.compile(
    r"\b(?:if|else|for|while|switch|case|return|throw|try|catch|finally|await|async|new|typeof|null|undefined)\b"
    r"|=>|===|!==|\?\?|\?\."
)
STOP_WORDS = frozenset(
    {
        "self", "cls", "return", "none", "true", "false", "str", "int", "bool", "def", "async", "await",
        "if", "else", "for", "in", "not", "and", "or", "is", "of", "to", "the", "a", "an",
        "const", "let", "function", "export",
    }
)


class Scope(StrEnum):
    """The two pools indexed for twins, kept apart during `scan`."""

    PROD = "prod"
    SUPPORT = "support"


class LanguageFamily(StrEnum):
    """The two structural vocabularies: Python AST versus JS/TS/Svelte/Vue control flow."""

    PYTHON = "py"
    SCRIPT = "ts"


class ShapeKind(StrEnum):
    """The five data-shape categories indexed across Python and TypeScript."""

    DATACLASS = "dataclass"
    RECORD = "record"
    ENUM = "enum"
    INTERFACE = "interface"
    UNION = "union"


type TermBag = tuple[tuple[str, int], ...]
type SparseVector = dict[str, float]
type UnitIdentity = tuple[str, str, str]


@dataclass(frozen=True)
class ExtractedFunction:
    """Path-independent features of one extracted function, safe to cache per `(suffix, blob_sha)`."""

    symbol: str
    start_line: int
    end_line: int
    loc: int
    lang: LanguageFamily
    lex: TermBag
    struct: TermBag
    body_hash: str


@dataclass(frozen=True)
class ExtractedFile:
    """What extracting one source file produced; `unread` is True when decoding or parsing failed."""

    functions: tuple[ExtractedFunction, ...]
    unread: bool = False


@dataclass(frozen=True)
class CodeUnit:
    """One indexed function tied to its repository, package label, file path and scope."""

    repo: str
    package: str
    path: str
    symbol: str
    start_line: int
    end_line: int
    loc: int
    lang: LanguageFamily
    scope: Scope
    lex: TermBag
    struct: TermBag

    @property
    def identity(self) -> UnitIdentity:
        return (self.repo.lower(), self.path, self.symbol)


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
class Hit[U: (CodeUnit, ShapeUnit)]:
    """A ranked match of one indexed unit, with the terms or members it shares with the query."""

    unit: U
    score: float
    shared: tuple[str, ...]


@dataclass(frozen=True)
class DiffMatch[U: (CodeUnit, ShapeUnit)]:
    """One changed unit and the fleet units that match it."""

    changed: U
    hits: tuple[Hit[U], ...]


@dataclass(frozen=True)
class EditedTwinNotice[U: (CodeUnit, ShapeUnit)]:
    """An edited unit that already has sibling twins in other repositories."""

    changed: U
    siblings: tuple[Hit[U], ...]


@dataclass(frozen=True)
class DiffResult[U: (CodeUnit, ShapeUnit)]:
    """One kind's diff: matches for changed units and notices for edited twins."""

    matches: tuple[DiffMatch[U], ...]
    edited_twins: tuple[EditedTwinNotice[U], ...]


@dataclass(frozen=True)
class FileRollup:
    """File-level summary inside a twin cluster."""

    repo: str
    package: str
    path: str
    units: int


@dataclass(frozen=True)
class Cluster[U: (CodeUnit, ShapeUnit)]:
    """One connected component of cross-repo twin units; `lang` is `py`, `ts` or, across both, `py+ts`."""

    id: str
    scope: Scope
    lang: str
    repos: tuple[str, ...]
    files: tuple[FileRollup, ...]
    units: tuple[U, ...]
    closest: float
    loosest: float
    shared: tuple[str, ...]


@dataclass(frozen=True)
class Edge:
    """One weighted similarity edge between two indexed items in a clustering pool."""

    left: int
    right: int
    score: float
    shared: tuple[str, ...]


def materialize(extracted: ExtractedFunction, repo: str, package: str, path: str, scope: Scope) -> CodeUnit:
    """Bind a cached `ExtractedFunction` to its repository, package label, file path and scope."""
    return CodeUnit(
        repo=repo,
        package=package,
        path=path,
        symbol=extracted.symbol,
        start_line=extracted.start_line,
        end_line=extracted.end_line,
        loc=extracted.loc,
        lang=extracted.lang,
        scope=scope,
        lex=extracted.lex,
        struct=extracted.struct,
    )


def scope_of(path: str) -> Scope | None:
    """Classify a tracked path into `prod`, `support`, or `None` (unsupported language or regular test)."""
    if ratchet.function_source(path) is None:
        return None
    if ratchet.area_of(path) is ratchet.Area.PRODUCTION:
        return Scope.PROD
    posix = PurePosixPath(path)
    if layout.SUPPORT_DIRECTORY in posix.parts or posix.name == layout.CONFTEST_FILE:
        return Scope.SUPPORT
    return None


def subtokens(text: str) -> list[str]:
    """Split camelCase, snake_case and digits into lowercase tokens of length >= 2, excluding stop words."""
    separated = CAMEL_ACRONYM_RE.sub(r"\1 \2", CAMEL_LOWER_RE.sub(r"\1 \2", text))
    return [token for raw in TOKEN_RUN_RE.findall(separated) if len(token := raw.lower()) >= 2 and token not in STOP_WORDS]


def bigrams(tokens: Sequence[str]) -> list[str]:
    """Adjacent token bigrams joined with `_`."""
    return [f"{tokens[index]}_{tokens[index + 1]}" for index in range(len(tokens) - 1)]


def bag_with_bigrams(tokens: Sequence[str]) -> TermBag:
    """Count unigrams and adjacent bigrams from `tokens` into a sorted `TermBag`."""
    counts: Counter[str] = Counter(tokens)
    counts.update(bigrams(tokens))
    return tuple(sorted(counts.items()))


def _docstring_node(body: Sequence[ast.stmt]) -> ast.Expr | None:
    if (
        body
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
        and isinstance(body[0].value.value, str)
    ):
        return body[0]
    return None


def _is_stub_body(body: Sequence[ast.stmt]) -> bool:
    if not body:
        return True
    if len(body) > 1:
        return False
    only = body[0]
    if isinstance(only, ast.Pass):
        return True
    return isinstance(only, ast.Expr) and isinstance(only.value, ast.Constant) and only.value.value is Ellipsis


def _utf8_slice(line: str, start: int | None, end: int | None) -> str:
    return line.encode("utf-8")[start:end].decode("utf-8")


def _body_hash(code_lines: Sequence[str]) -> str:
    return hashlib.sha256("\n".join(line.rstrip() for line in code_lines).encode("utf-8")).hexdigest()


def _strip_docstring_lines(lines: Sequence[str], start_line: int, end_line: int, docstring: ast.Expr | None) -> list[str]:
    segment = list(lines[start_line - 1 : end_line])
    if docstring is None:
        return segment
    doc_start = docstring.lineno - start_line
    doc_end = (docstring.end_lineno or docstring.lineno) - start_line
    if doc_start == doc_end:
        line = segment[doc_start]
        segment[doc_start] = _utf8_slice(line, None, docstring.col_offset) + _utf8_slice(line, docstring.end_col_offset, None)
        return segment
    segment[doc_start] = _utf8_slice(segment[doc_start], None, docstring.col_offset)
    segment[doc_end] = _utf8_slice(segment[doc_end], docstring.end_col_offset, None)
    del segment[doc_start + 1 : doc_end]
    return segment


def _py_lex_tokens(function: clones.FUNCTION_NODES, body: Sequence[ast.stmt]) -> list[str]:
    tokens: list[str] = []
    for root in (function.args, *body):
        for child in ast.walk(root):
            field = clones.WRITTEN_NAME_FIELD.get(type(child))
            if field is not None:
                raw = getattr(child, field)
            elif isinstance(child, clones.FUNCTION_NODES | ast.ClassDef):
                raw = child.name
            else:
                raw = None
            if isinstance(raw, str):
                tokens.extend(subtokens(raw))
    return tokens


def _py_struct_tokens(function: clones.FUNCTION_NODES, body: Sequence[ast.stmt]) -> list[str]:
    types: list[str] = [type(function).__name__]
    for root in (function.args, *body):
        for child in ast.walk(root):
            if isinstance(child, ast.expr_context):
                continue
            types.append(f"A:{child.attr.lower()}" if isinstance(child, ast.Attribute) else type(child).__name__)
    return [f"{types[index]}|{types[index + 1]}" for index in range(len(types) - 1)]


def _extract_python(path: str, source: bytes) -> ExtractedFile:
    if (tree := clones.parsed(path, source)) is None:
        return ExtractedFile((), unread=True)
    lines = ratchet.python_text(source).splitlines()
    extracted: list[ExtractedFunction] = []
    for place, node in clones.functions(path, tree):
        docstring = _docstring_node(node.body)
        body_stmts = node.body[1:] if docstring is not None else node.body
        if _is_stub_body(body_stmts):
            continue
        end_line = node.end_lineno or node.lineno
        stripped = _strip_docstring_lines(lines, node.lineno, end_line, docstring)
        code_lines = [line for line in stripped if (trimmed := line.strip()) and not trimmed.startswith("#")]
        if len(code_lines) < MIN_BODY_LINES:
            continue
        lex_body = _py_lex_tokens(node, body_stmts)
        if len(lex_body) < MIN_TOKENS:
            continue
        lex_bag = bag_with_bigrams(subtokens(node.name) * 2 + lex_body)
        struct_bag = tuple(sorted(Counter(_py_struct_tokens(node, body_stmts)).items()))
        extracted.append(
            ExtractedFunction(
                place.symbol, node.lineno, end_line, len(code_lines), LanguageFamily.PYTHON, lex_bag, struct_bag, _body_hash(code_lines)
            )
        )
    return ExtractedFile(tuple(extracted))


def _extract_script(suffix: str, source: bytes) -> ExtractedFile:
    try:
        text = source.decode("utf-8")
        found = ratchet_scripts.script_functions(suffix, text)
    except (UnicodeDecodeError, RecursionError):
        return ExtractedFile((), unread=True)
    lines = text.splitlines()
    occurrences: Counter[str] = Counter()
    extracted: list[ExtractedFunction] = []
    for func in found:
        occurrences[func.name] += 1
        symbol = ratchet.nth(func.name, occurrences[func.name])
        segment = lines[func.line - 1 : func.end_line]
        code_lines = [line for line in segment if (trimmed := line.strip()) and not trimmed.startswith("//")]
        if len(code_lines) < MIN_BODY_LINES:
            continue
        snippet = "\n".join(code_lines)
        lex_body = subtokens(snippet)
        if len(lex_body) < MIN_TOKENS:
            continue
        lex_bag = bag_with_bigrams(subtokens(func.name) * 2 + lex_body)
        struct_bag = tuple(sorted(Counter(bigrams(TS_STRUCT_RE.findall(snippet))).items()))
        extracted.append(
            ExtractedFunction(
                symbol, func.line, func.end_line, len(code_lines), LanguageFamily.SCRIPT, lex_bag, struct_bag, _body_hash(code_lines)
            )
        )
    return ExtractedFile(tuple(extracted))


def extract_file(path: str, source: bytes) -> ExtractedFile:
    """Extract all qualifying functions from one source file's raw bytes."""
    match ratchet.function_source(path):
        case ratchet.FunctionSource.PYTHON:
            return _extract_python(path, source)
        case ratchet.FunctionSource.SCRIPT:
            return _extract_script(PurePosixPath(path).suffix, source)
        case _:
            return ExtractedFile(())


def _build_tfidf(bags: Sequence[TermBag], max_df_fraction: float, *, min_df: int) -> tuple[list[SparseVector], dict[str, float]]:
    count_units = len(bags)
    document_frequency: Counter[str] = Counter()
    for bag in bags:
        for term, _ in bag:
            document_frequency[term] += 1
    max_df = count_units if count_units < SMALL_CORPUS_THRESHOLD else max(2, int(count_units * max_df_fraction))
    idf = {
        term: math.log((count_units + 1) / (df + 1)) + 1.0
        for term, df in document_frequency.items()
        if min_df <= df <= max_df
    }
    vectors: list[SparseVector] = []
    for bag in bags:
        weights = {term: (1.0 + math.log(freq)) * idf[term] for term, freq in bag if term in idf}
        norm = math.sqrt(sum(weight * weight for weight in weights.values()))
        vectors.append({term: weight / norm for term, weight in weights.items()} if norm > 0 else {})
    return vectors, idf


def _sparse_dot(left: SparseVector, right: SparseVector) -> float:
    if len(left) > len(right):
        left, right = right, left
    return sum(weight * right[term] for term, weight in left.items() if term in right)


def _common_prefix_length(first: str, second: str) -> int:
    limit = min(len(first), len(second))
    index = 0
    while index < limit and first[index] == second[index]:
        index += 1
    return index


def _prefix_weight(query_token: str, vocab_term: str) -> float:
    if vocab_term.startswith(query_token) or query_token.startswith(vocab_term):
        return CONTAINS_PREFIX_WEIGHT
    common = _common_prefix_length(query_token, vocab_term)
    return SHARED_PREFIX_WEIGHT * (common / max(len(query_token), len(vocab_term)))


def _match_query_token(token: str, idf: Mapping[str, float], by_prefix: Mapping[str, list[str]]) -> dict[str, float]:
    matched = {token: EXACT_MATCH_WEIGHT * idf[token]} if token in idf else {}
    if len(token) >= MIN_PREFIX_LENGTH:
        for vocab_term in by_prefix.get(token[:MIN_PREFIX_LENGTH], ()):
            if vocab_term != token:
                matched[vocab_term] = _prefix_weight(token, vocab_term) * idf[vocab_term]
    return matched


def _query_candidates(
    query_tokens: Sequence[str], idf: dict[str, float], by_prefix: dict[str, list[str]]
) -> list[tuple[str, dict[str, float]]]:
    groups = [
        (token, matched)
        for token in dict.fromkeys(query_tokens)
        if (matched := _match_query_token(token, idf, by_prefix))
    ]
    groups.extend((pair, {pair: EXACT_MATCH_WEIGHT * idf[pair]}) for pair in dict.fromkeys(bigrams(query_tokens)) if pair in idf)
    return groups


def _prefix_index(idf: Mapping[str, float]) -> dict[str, list[str]]:
    by_prefix: dict[str, list[str]] = defaultdict(list)
    for term in idf:
        if "_" not in term and len(term) >= MIN_PREFIX_LENGTH:
            by_prefix[term[:MIN_PREFIX_LENGTH]].append(term)
    return by_prefix


def _matching_candidate_ids(lex_vecs: Sequence[SparseVector], wanted_terms: set[str]) -> set[int]:
    return {index for index, vector in enumerate(lex_vecs) if not wanted_terms.isdisjoint(vector)}


def hit_order[U: (CodeUnit, ShapeUnit)](hit: Hit[U]) -> tuple[float, str, str, int, str]:
    """Best score first, then the unit's place."""
    return (-hit.score, hit.unit.repo, hit.unit.path, hit.unit.start_line, hit.unit.symbol)


def changed_order[U: (CodeUnit, ShapeUnit)](item: DiffMatch[U] | EditedTwinNotice[U]) -> tuple[str, int, str]:
    """The place of the changed unit."""
    return (item.changed.path, item.changed.start_line, item.changed.symbol)


def cluster_order[U: (CodeUnit, ShapeUnit)](cluster: Cluster[U]) -> tuple[int, int, float, str]:
    """Widest first, then largest, then closest."""
    return (-len(cluster.repos), -len(cluster.units), -cluster.closest, cluster.id)


def rank_word_bags[U: (CodeUnit, ShapeUnit)](
    items: Sequence[U],
    words: Sequence[str],
    *,
    bag_of: Callable[[U], TermBag] = attrgetter("lex"),
    tie_key: Callable[[U], tuple[str, str, int, str]] = attrgetter("repo", "path", "start_line", "symbol"),
    limit: int = DEFAULT_LIMIT,
) -> list[Hit[U]]:
    """Score, rank and limit `items` matching `words` via lexical TF-IDF with >= 4-char common-prefix matching."""
    query_tokens = subtokens(" ".join(words))
    if not query_tokens or not items:
        return []
    lex_vecs, idf = _build_tfidf([bag_of(item) for item in items], MAX_DF_FRACTION, min_df=1)
    groups = _query_candidates(query_tokens, idf, _prefix_index(idf))
    if not groups:
        return []
    wanted_terms = {term for _, matched in groups for term in matched}
    query_norm = math.sqrt(sum(max(matched.values()) ** 2 for _, matched in groups))
    ranked = [
        (items[index], round(score, 3), shared)
        for index in _matching_candidate_ids(lex_vecs, wanted_terms)
        for score, shared in (_score_word_candidate(lex_vecs[index], groups, query_norm),)
    ]
    ranked.sort(key=lambda entry: (-entry[1], *tie_key(entry[0])))
    return [Hit(item, score, shared) for item, score, shared in ranked[:limit]]


def find_words(units: Sequence[CodeUnit], words: Sequence[str], *, limit: int = DEFAULT_LIMIT) -> list[Hit[CodeUnit]]:
    """Rank functions matching `words` via lexical TF-IDF with >= 4-char common-prefix matching."""
    return rank_word_bags(units, words, limit=limit)


def _score_word_candidate(
    vector: SparseVector, groups: Sequence[tuple[str, dict[str, float]]], query_norm: float
) -> tuple[float, tuple[str, ...]]:
    total = 0.0
    contributions: dict[str, float] = {}
    for _, matched in groups:
        best_term, best_contribution = "", 0.0
        for term, query_weight in matched.items():
            if term in vector and (contribution := query_weight * vector[term]) > best_contribution:
                best_term, best_contribution = term, contribution
        if best_contribution > 0:
            total += best_contribution
            if "_" not in best_term:
                contributions[best_term] = max(contributions.get(best_term, 0.0), best_contribution)
    shared = tuple(sorted(contributions, key=lambda term: (-contributions[term], term))[:TOP_SHARED_TERMS])
    return total / query_norm, shared


def _score_pair(
    left: CodeUnit,
    right: CodeUnit,
    left_lex: SparseVector,
    right_lex: SparseVector,
    left_struct: SparseVector,
    right_struct: SparseVector,
) -> Hit[CodeUnit] | None:
    if max(left.loc, right.loc) / max(1, min(left.loc, right.loc)) > MAX_LOC_RATIO:
        return None
    lex_score = _sparse_dot(left_lex, right_lex)
    if lex_score < MIN_LEX_FOR_PAIR:
        return None
    shared_unigrams = [term for term in left_lex if term in right_lex and "_" not in term]
    if len(shared_unigrams) < MIN_SHARED_UNIGRAMS:
        return None
    struct_score = _sparse_dot(left_struct, right_struct)
    score = LEX_WEIGHT * lex_score + STRUCT_WEIGHT * struct_score
    if score < PAIR_THRESHOLD:
        return None
    top_terms = tuple(
        sorted(shared_unigrams, key=lambda term: (-left_lex[term] * right_lex[term], term))[:TOP_SHARED_TERMS]
    )
    return Hit(right, round(score, 3), top_terms)


def find_like(units: Sequence[CodeUnit], target: CodeUnit, *, limit: int = DEFAULT_LIMIT) -> list[Hit[CodeUnit]]:
    """Find fleet functions similar to `target` within the same language family."""
    corpus = [unit for unit in units if unit.lang is target.lang and unit.identity != target.identity]
    if not corpus:
        return []
    pooled = [*corpus, target]
    lex_vecs, _ = _build_tfidf([unit.lex for unit in pooled], MAX_DF_FRACTION, min_df=2)
    struct_vecs, _ = _build_tfidf([unit.struct for unit in pooled], STRUCT_MAX_DF_FRACTION, min_df=2)
    target_idx = len(corpus)
    hits = [
        hit
        for index, candidate in enumerate(corpus)
        if (hit := _score_pair(target, candidate, lex_vecs[target_idx], lex_vecs[index], struct_vecs[target_idx], struct_vecs[index]))
        is not None
    ]
    hits.sort(key=hit_order)
    return hits[:limit]


def collect_diff[U: (CodeUnit, ShapeUnit)](
    fleet_units: Sequence[U],
    changed_units: Sequence[U],
    scored: Callable[[Sequence[U]], Iterable[tuple[U, list[Hit[U]]]]],
    *,
    edited_identities: Collection[UnitIdentity],
    limit: int,
) -> DiffResult[U]:
    """Collect the matches and edited-twin notices for the hits `scored(remaining)` yields per changed unit.

    `remaining` is the fleet without any changed unit's own earlier version; a unit counts as edited when it is named
    in `edited_identities` or the fleet already holds it.
    """
    changed_ids = {unit.identity for unit in changed_units}
    edited_set = set(edited_identities) | (changed_ids & {unit.identity for unit in fleet_units})
    remaining = [unit for unit in fleet_units if unit.identity not in changed_ids]
    matches: list[DiffMatch[U]] = []
    notices: list[EditedTwinNotice[U]] = []
    for changed, hits in scored(remaining):
        if not hits:
            continue
        hits.sort(key=hit_order)
        matches.append(DiffMatch(changed, tuple(hits[:limit])))
        siblings = tuple(hit for hit in hits if hit.unit.repo.lower() != changed.repo.lower())[:limit]
        if changed.identity in edited_set and siblings:
            notices.append(EditedTwinNotice(changed, siblings))
    matches.sort(key=changed_order)
    notices.sort(key=changed_order)
    return DiffResult(tuple(matches), tuple(notices))


def diff_units(
    fleet_units: Sequence[CodeUnit],
    changed_units: Sequence[CodeUnit],
    *,
    edited_identities: Collection[UnitIdentity] = (),
    limit: int = DEFAULT_LIMIT,
) -> DiffResult[CodeUnit]:
    """Match `changed_units` against the fleet (excluding each unit's own earlier version) and flag edited twins."""

    def scored(remaining: Sequence[CodeUnit]) -> Iterator[tuple[CodeUnit, list[Hit[CodeUnit]]]]:
        for lang in LanguageFamily:
            lang_changed = [unit for unit in changed_units if unit.lang is lang]
            lang_fleet = [unit for unit in remaining if unit.lang is lang]
            if not lang_changed or not lang_fleet:
                continue
            pooled = [*lang_fleet, *lang_changed]
            lex_vecs, _ = _build_tfidf([unit.lex for unit in pooled], MAX_DF_FRACTION, min_df=2)
            struct_vecs, _ = _build_tfidf([unit.struct for unit in pooled], STRUCT_MAX_DF_FRACTION, min_df=2)
            for changed_idx, changed in enumerate(lang_changed, len(lang_fleet)):
                yield changed, [
                    hit
                    for index, candidate in enumerate(lang_fleet)
                    if (
                        hit := _score_pair(
                            changed, candidate, lex_vecs[changed_idx], lex_vecs[index], struct_vecs[changed_idx], struct_vecs[index]
                        )
                    )
                    is not None
                ]

    return collect_diff(fleet_units, changed_units, scored, edited_identities=edited_identities, limit=limit)


def cross_repo_pairs[U: (CodeUnit, ShapeUnit)](units: Sequence[U], postings: Iterable[Sequence[int]]) -> Counter[tuple[int, int]]:
    """Count, for each pair of units from different repositories, the posting lists holding both."""
    counts: Counter[tuple[int, int]] = Counter()
    for ids in postings:
        for pos, left in enumerate(ids):
            left_repo = units[left].repo.lower()
            for right in ids[pos + 1 :]:
                if units[right].repo.lower() != left_repo:
                    counts[(left, right)] += 1
    return counts


def _candidate_unit_pairs(units: Sequence[CodeUnit], lex_vecs: Sequence[SparseVector]) -> Counter[tuple[int, int]]:
    postings: dict[str, list[int]] = defaultdict(list)
    for index, vector in enumerate(lex_vecs):
        unigrams = ((term, weight) for term, weight in vector.items() if "_" not in term)
        for term, _ in sorted(unigrams, key=lambda item: (-item[1], item[0]))[:TOP_UNIGRAMS_FOR_POSTING]:
            postings[term].append(index)
    return cross_repo_pairs(units, (ids for ids in postings.values() if len(ids) <= MAX_POSTING_LENGTH))


def _cluster_pool(units: Sequence[CodeUnit], scope: Scope, lang: LanguageFamily) -> list[Cluster[CodeUnit]]:
    if len(units) < 2:
        return []
    lex_vecs, _ = _build_tfidf([unit.lex for unit in units], MAX_DF_FRACTION, min_df=2)
    struct_vecs, _ = _build_tfidf([unit.struct for unit in units], STRUCT_MAX_DF_FRACTION, min_df=2)
    edges: list[Edge] = []
    for (left, right), shared_top in _candidate_unit_pairs(units, lex_vecs).items():
        if shared_top < 2:
            continue
        hit = _score_pair(units[left], units[right], lex_vecs[left], lex_vecs[right], struct_vecs[left], struct_vecs[right])
        if hit is not None:
            edges.append(Edge(left, right, hit.score, hit.shared))
    return [
        build_cluster(units, nodes, component_edges, scope, lang=lang, id_prefix="")
        for nodes, component_edges in connected_components(edges)
    ]


def connected_components(edges: Sequence[Edge]) -> list[tuple[list[int], list[Edge]]]:
    """Partition `edges` into deterministic connected components of `(node_ids, component_edges)`."""
    adjacency: dict[int, list[Edge]] = defaultdict(list)
    for edge in edges:
        adjacency[edge.left].append(edge)
        adjacency[edge.right].append(edge)
    visited: set[int] = set()
    components: list[tuple[list[int], list[Edge]]] = []
    for start in sorted(adjacency):
        if start in visited:
            continue
        components.append(_traverse_component(start, adjacency, visited))
    return components


def _traverse_component(
    start: int, adjacency: dict[int, list[Edge]], visited: set[int]
) -> tuple[list[int], list[Edge]]:
    stack = [start]
    visited.add(start)
    nodes: list[int] = []
    seen_edges: set[tuple[int, int]] = set()
    component_edges: list[Edge] = []
    while stack:
        current = stack.pop()
        nodes.append(current)
        for edge in adjacency[current]:
            key = (edge.left, edge.right)
            if key not in seen_edges:
                seen_edges.add(key)
                component_edges.append(edge)
            neighbour = edge.right if edge.left == current else edge.left
            if neighbour not in visited:
                visited.add(neighbour)
                stack.append(neighbour)
    return nodes, component_edges


def build_cluster[U: (CodeUnit, ShapeUnit)](
    units: Sequence[U],
    node_ids: Sequence[int],
    edges: Sequence[Edge],
    scope: Scope,
    *,
    lang: str,
    id_prefix: str,
) -> Cluster[U]:
    """Summarize one component of `units`; `id_prefix` keeps the id spaces of different unit kinds apart."""
    members = tuple(sorted((units[index] for index in node_ids), key=lambda u: (u.repo, u.path, u.start_line, u.symbol)))
    repos = tuple(sorted({unit.repo for unit in members}))
    file_counts: Counter[tuple[str, str, str]] = Counter((unit.repo, unit.package, unit.path) for unit in members)
    files = tuple(
        FileRollup(repo, package, path, count)
        for (repo, package, path), count in sorted(file_counts.items(), key=lambda item: (item[0][0], item[0][2]))
    )
    term_counts: Counter[str] = Counter(term for edge in edges for term in edge.shared)
    shared = tuple(sorted(term_counts, key=lambda term: (-term_counts[term], term))[:TOP_SHARED_TERMS])
    canonical = id_prefix + "\n".join(f"{unit.repo}:{unit.path}:{unit.symbol}" for unit in members)
    cluster_id = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:CLUSTER_ID_LENGTH]
    scores = [edge.score for edge in edges]
    return Cluster(cluster_id, scope, lang, repos, files, members, max(scores), min(scores), shared)


def scan_clusters(units: Sequence[CodeUnit]) -> list[Cluster[CodeUnit]]:
    """Build cross-repo twin clusters, keeping `prod` and `support` (and language families) strictly separate."""
    pools: dict[tuple[Scope, LanguageFamily], list[CodeUnit]] = defaultdict(list)
    for unit in units:
        pools[(unit.scope, unit.lang)].append(unit)
    clusters: list[Cluster[CodeUnit]] = []
    for scope in Scope:
        for lang in LanguageFamily:
            clusters.extend(_cluster_pool(pools.get((scope, lang), ()), scope, lang))
    clusters.sort(key=cluster_order)
    return clusters


def encode_extracted(entry: ExtractedFile) -> dict[str, object]:
    """Serialize an `ExtractedFile` to JSON-compatible primitives for the blob-SHA cache."""
    return {
        "unread": entry.unread,
        "units": [
            {
                "symbol": f.symbol, "start_line": f.start_line, "end_line": f.end_line, "loc": f.loc,
                "lang": str(f.lang), "lex": [list(p) for p in f.lex], "struct": [list(p) for p in f.struct],
                "body_hash": f.body_hash,
            }
            for f in entry.functions
        ],
    }


def decode_extracted(raw: object) -> ExtractedFile | None:
    """Deserialize an `ExtractedFile` from cached JSON primitives; returns `None` on malformed input."""
    if not isinstance(raw, dict) or not isinstance(raw.get("unread"), bool) or not isinstance(raw.get("units"), list):
        return None
    functions: list[ExtractedFunction] = []
    for item in raw["units"]:
        if not isinstance(item, dict):
            return None
        try:
            functions.append(
                ExtractedFunction(
                    str(item["symbol"]), int(item["start_line"]), int(item["end_line"]), int(item["loc"]),
                    LanguageFamily(item["lang"]),
                    tuple((str(term), int(count)) for term, count in item["lex"]),
                    tuple((str(term), int(count)) for term, count in item["struct"]),
                    str(item["body_hash"]),
                )
            )
        except (KeyError, TypeError, ValueError):
            return None
    return ExtractedFile(tuple(functions), unread=raw["unread"])
