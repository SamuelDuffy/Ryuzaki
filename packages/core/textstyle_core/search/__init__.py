"""Case search, pure parts (review platform RP04): the bounded query grammar, its compilation
to FTS5 statements with bound parameters, the word tokenizer the index and the verifier share,
and a linear-time glob matcher. No I/O, no case data: `apps/api/textstyle_api/search_index.py`
owns the SQLite index and `search.py` the routes."""

from .glob import GlobPattern, compile_glob
from .query import (
    MAX_DEPTH,
    MAX_LEAVES,
    MAX_PHRASE_TOKENS,
    MAX_QUERY_CHARS,
    And,
    Field,
    Glob,
    Node,
    Or,
    Phrase,
    QueryError,
    compile_sql,
    evaluate,
    field_names,
    parse_query,
)
from .text import Token, tokenize, utf16_offsets

__all__ = [
    "MAX_DEPTH",
    "MAX_LEAVES",
    "MAX_PHRASE_TOKENS",
    "MAX_QUERY_CHARS",
    "And",
    "Field",
    "Glob",
    "GlobPattern",
    "Node",
    "Or",
    "Phrase",
    "QueryError",
    "Token",
    "compile_glob",
    "compile_sql",
    "evaluate",
    "field_names",
    "parse_query",
    "tokenize",
    "utf16_offsets",
]
