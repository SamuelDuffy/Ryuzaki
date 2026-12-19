"""The case-search query language: a hand-written, bounded parser.

    or    := and ("OR" and)*
    and   := unary ("AND"? unary)*
    unary := "NOT" atom | atom
    atom  := term | "\"phrase\"" | "(" or ")" | field ":" atom | "~" glob

- Operators are the upper-case words AND, OR, NOT; anything else is a term. A term is split
  into words the way the index splits them, so `gate-c` is the phrase `gate c`.
- Limits: at most `MAX_QUERY_CHARS` characters, `MAX_LEAVES` terms, phrases and globs,
  parentheses `MAX_DEPTH` deep, `MAX_PHRASE_TOKENS` words in a phrase. A group of only NOT
  terms (a pure-negative query) is refused: it would list everything else.
- Fields come from an allowlist the caller passes (the fields the case's index holds).
- Globs (`~skerr*`) are bounded (`glob.py`); `*` or `?` outside a glob, and regular-expression
  syntax, are refused.

User text never reaches MATCH as syntax: every term and phrase is compiled to one double-quoted
FTS5 string (quotes doubled) passed as a bound parameter, and every glob to quoted literal runs.
Errors carry a fixed reason and a character position, never the query text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from .glob import GlobPattern, GlobRefused, compile_glob
from .text import Token, tokenize

MAX_QUERY_CHARS = 500
MAX_LEAVES = 32
MAX_DEPTH = 4
MAX_PHRASE_TOKENS = 12

_FIELD = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,39}")
_OPS = ("AND", "OR", "NOT")
_OR = ("op", "OR")
_RUN_END = set('()"')


class QueryError(ValueError):
    """`kind` is the HTTP code (`invalid_query` or `pattern_refused`), `reason` a fixed code and
    `position` the 0-based character in the query where reading stopped."""

    def __init__(
        self, kind: Literal["invalid_query", "pattern_refused"], reason: str, position: int
    ) -> None:
        super().__init__(reason)
        self.kind = kind
        self.reason = reason
        self.position = position


# -- AST --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Phrase:
    """A term (one or more words) or a quoted phrase: consecutive words, case-folded."""

    words: tuple[str, ...]
    position: int


@dataclass(frozen=True)
class Glob:
    glob: GlobPattern
    position: int


@dataclass(frozen=True)
class Field:
    name: str
    child: Node
    position: int


@dataclass(frozen=True)
class And:
    """Every positive item matches and no negated one does (at least one is positive)."""

    items: tuple[tuple[bool, Node], ...]
    """(negated, node)."""


@dataclass(frozen=True)
class Or:
    children: tuple[Node, ...]


Node = Phrase | Glob | Field | And | Or


# -- lexer ------------------------------------------------------------------------------------

_Kind = Literal["term", "phrase", "glob", "field", "op", "lp", "rp"]


@dataclass(frozen=True)
class _Lex:
    kind: _Kind
    text: str
    position: int


def _lex(q: str) -> list[_Lex]:
    out: list[_Lex] = []
    i, n = 0, len(q)
    while i < n:
        c = q[i]
        if c.isspace():
            i += 1
        elif c == "(":
            out.append(_Lex("lp", c, i))
            i += 1
        elif c == ")":
            out.append(_Lex("rp", c, i))
            i += 1
        elif c == '"':
            j = q.find('"', i + 1)
            if j < 0:
                raise QueryError("invalid_query", "unterminated_phrase", i)
            out.append(_Lex("phrase", q[i + 1 : j], i))
            i = j + 1
        else:
            j = i
            while j < n and not q[j].isspace() and q[j] not in _RUN_END:
                j += 1
            if q[i:j] == "~" and j < n and q[j] in _RUN_END:
                raise QueryError("pattern_refused", "glob_invalid_character", j)
            tok, j = _run(q[i:j], i, j)
            out.append(tok)
            i = j
    return out


def _run(run: str, i: int, j: int) -> tuple[_Lex, int]:
    """One bare run of characters at `i`: an operator, a glob, a field prefix (the atom after
    its colon is read next) or a term; and where reading goes on."""
    colon = run.find(":")
    if run in _OPS:
        return _Lex("op", run, i), j
    if run.startswith("~"):
        return _Lex("glob", run[1:], i), j
    if colon > 0 and _FIELD.fullmatch(run[:colon]):
        return _Lex("field", run[:colon], i), i + colon + 1
    if run.startswith("/"):
        raise QueryError("pattern_refused", "regex_not_supported", i)
    if any(x in "*?" for x in run):
        k = next(p for p, x in enumerate(run) if x in "*?")
        raise QueryError("pattern_refused", "wildcard_needs_tilde", i + k)
    return _Lex("term", run, i), j


# -- parser -----------------------------------------------------------------------------------


class _Parser:
    def __init__(self, toks: list[_Lex], fields: frozenset[str], end: int) -> None:
        self.toks = toks
        self.i = 0
        self.fields = fields
        self.end = end
        self.leaves = 0

    def peek(self) -> _Lex | None:
        return self.toks[self.i] if self.i < len(self.toks) else None

    def where(self) -> int:
        t = self.peek()
        return t.position if t is not None else self.end

    def take(self) -> _Lex:
        t = self.toks[self.i]
        self.i += 1
        return t

    def leaf(self, position: int) -> None:
        self.leaves += 1
        if self.leaves > MAX_LEAVES:
            raise QueryError("invalid_query", "too_many_terms", position)

    def parse_or(self, depth: int) -> Node:
        items = [self.parse_and(depth)]
        while (t := self.peek()) is not None and t.kind == "op" and t.text == "OR":
            self.take()
            items.append(self.parse_and(depth))
        return items[0] if len(items) == 1 else Or(tuple(items))

    def parse_and(self, depth: int) -> Node:
        start = self.where()
        items = [self.parse_unary(depth)]
        while (t := self.peek()) is not None and t.kind != "rp" and (t.kind, t.text) != _OR:
            if t.kind == "op" and t.text == "AND":
                self.take()
            items.append(self.parse_unary(depth))
        if all(neg for neg, _ in items):
            raise QueryError("invalid_query", "only_negative", start)
        if len(items) == 1:
            return items[0][1]
        return And(tuple(items))

    def parse_unary(self, depth: int) -> tuple[bool, Node]:
        t = self.peek()
        if t is not None and t.kind == "op" and t.text == "NOT":
            self.take()
            return True, self.parse_atom(depth)
        return False, self.parse_atom(depth)

    def parse_atom(self, depth: int) -> Node:
        t = self.peek()
        if t is None or t.kind == "op":
            raise QueryError("invalid_query", "expected_term", self.where())
        if t.kind == "rp":
            raise QueryError("invalid_query", "unbalanced_parenthesis", t.position)
        self.take()
        if t.kind == "lp":
            if depth + 1 > MAX_DEPTH:
                raise QueryError("invalid_query", "too_deep", t.position)
            node = self.parse_or(depth + 1)
            close = self.peek()
            if close is None or close.kind != "rp":
                raise QueryError("invalid_query", "unbalanced_parenthesis", t.position)
            self.take()
            return node
        if t.kind == "field":
            if t.text.lower() not in self.fields:
                raise QueryError("invalid_query", "unknown_field", t.position)
            return Field(t.text.lower(), self.parse_atom(depth), t.position)
        self.leaf(t.position)
        if t.kind == "glob":
            try:
                return Glob(compile_glob(t.text), t.position)
            except GlobRefused as e:
                raise QueryError("pattern_refused", e.reason, t.position + 1 + e.offset) from None
        words = tuple(w.text for w in tokenize(t.text))
        if not words:
            reason = "empty_phrase" if t.kind == "phrase" else "empty_term"
            raise QueryError("invalid_query", reason, t.position)
        if len(words) > MAX_PHRASE_TOKENS:
            raise QueryError("invalid_query", "phrase_too_long", t.position)
        return Phrase(words, t.position)


def parse_query(q: str, fields: frozenset[str]) -> Node:
    """The query's tree, or QueryError (fixed reason and position, never the text)."""
    if len(q) > MAX_QUERY_CHARS:
        raise QueryError("invalid_query", "query_too_long", MAX_QUERY_CHARS)
    toks = _lex(q)
    if not toks:
        raise QueryError("invalid_query", "empty_query", 0)
    p = _Parser(toks, fields, len(q))
    node = p.parse_or(0)
    rest = p.peek()
    if rest is not None:
        raise QueryError("invalid_query", "unbalanced_parenthesis", rest.position)
    return node


def field_names(node: Node) -> set[str]:
    if isinstance(node, Field):
        return {node.name} | field_names(node.child)
    if isinstance(node, And):
        return set().union(*(field_names(n) for _, n in node.items))
    if isinstance(node, Or):
        return set().union(*(field_names(n) for n in node.children))
    return set()


# -- compilation to the index -----------------------------------------------------------------


def _fts_string(text: str) -> str:
    return '"' + text.replace('"', '""') + '"'


def compile_sql(node: Node) -> tuple[str, list[str]]:
    """One SELECT of candidate `id`s (doc rowids) over the index tables `w` (words), `g`
    (trigrams) and `docs`, with every user-derived value as a bound parameter."""
    if isinstance(node, Phrase):
        return "SELECT rowid AS id FROM w WHERE w MATCH ?", [_fts_string(" ".join(node.words))]
    if isinstance(node, Glob):
        runs = " AND ".join(_fts_string(r) for r in node.glob.runs)
        return "SELECT rowid AS id FROM g WHERE g MATCH ?", [runs]
    if isinstance(node, Field):
        sql, params = compile_sql(node.child)
        return f"SELECT rowid AS id FROM docs WHERE field = ? AND rowid IN ({sql})", [
            node.name,
            *params,
        ]
    if isinstance(node, Or):
        parts = [compile_sql(c) for c in node.children]
        return (
            " UNION ".join(f"SELECT id FROM ({s})" for s, _ in parts),
            [p for _, ps in parts for p in ps],
        )
    pos = [compile_sql(n) for neg, n in node.items if not neg]
    negs = [compile_sql(n) for neg, n in node.items if neg]
    sql = " INTERSECT ".join(f"SELECT id FROM ({s})" for s, _ in pos)
    params = [p for _, ps in pos for p in ps]
    if negs:
        sql += (
            " EXCEPT SELECT id FROM ("
            + " UNION ".join(f"SELECT id FROM ({s})" for s, _ in negs)
            + ")"
        )
        params += [p for _, ps in negs for p in ps]
    return sql, params


# -- verification and spans -------------------------------------------------------------------

Span = tuple[int, int]


def evaluate(node: Node, field: str, words: list[Token]) -> list[Span] | None:
    """Whether one searched unit (its field and words) matches, and the code-point spans of the
    positive terms that matched (None: no match). This is the authority: the index only
    narrows the candidates."""
    if isinstance(node, Phrase):
        k = len(node.words)
        spans = [
            (words[i].start, words[i + k - 1].end)
            for i in range(len(words) - k + 1)
            if all(words[i + j].text == node.words[j] for j in range(k))
        ]
        return spans or None
    if isinstance(node, Glob):
        spans = [(w.start, w.end) for w in words if node.glob.matches(w.text)]
        return spans or None
    if isinstance(node, Field):
        return evaluate(node.child, field, words) if field == node.name else None
    if isinstance(node, Or):
        got = [s for c in node.children if (s := evaluate(c, field, words)) is not None]
        return sorted({x for s in got for x in s}) if got else None
    out: set[Span] = set()
    for neg, n in node.items:
        r = evaluate(n, field, words)
        if neg and r is not None:
            return None
        if not neg:
            if r is None:
                return None
            out.update(r)
    return sorted(out)
