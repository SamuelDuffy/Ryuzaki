"""Grammar view (I4): LambdaG's token table for one pair, on demand, technical email only.

LambdaG (Nini et al., `lambdag` 0.2.0, the authors' package, read and hashed in R6) compares
grammar-model likelihoods of the questioned text under the KNOWN account's model and under
models of a reference population, on POSNoise text (content words replaced by part-of-speech
placeholders, function words kept). R6/I4 validated it as an EXPLANATION for technical email
only (docs/notes/R6.md); it is not part of the comparison result, and its number is an
uncalibrated score, never a probability.

Reference population: TRAIN-split authors of the ASF technical-email dataset, POSNoise'd and
sentence-split once by `scripts/i4_build_lambdag_reference.py` into a gitignored model file
under data/models/ (it holds text-derived token sequences: never commit it). Its SHA-256 is
returned with every answer.

Text handling is that of /v1/account-messages: the questioned skeleton's tokens go to the
caller only (`Cache-Control: no-store`), are never logged or kept, and when the file belongs to a
saved case the viewing is recorded (`content_viewed`, kind `grammar_view`: file, upload hash,
hashed account, sentences shown; never text) before anything is returned.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal

import numpy as np
from fastapi import APIRouter, File, Form, Response, UploadFile
from pydantic import BaseModel, ConfigDict
from starlette.concurrency import run_in_threadpool

from .cases import Store
from .errors import ApiError, error_responses
from .parsing import eligible_texts
from .routes import Svc, _parse, _read_upload, mapping_form
from .settings import _REPO_ROOT
from .transport import CASE_FILE_ID_PATTERN, CASE_ID_PATTERN

REFERENCE_ENV = "TEXTSTYLE_LAMBDAG_REFERENCE"
REFERENCE_FORMAT = "ryuzaki-lambdag-reference-1"
SUPPORTED_REGISTER = "email_technical"
ORDER = 10
REPLICATIONS = 30
KNOWN_MIN = 10
KNOWN_MAX = 50
QUESTIONED_MAX = 25
SCORE_SEMANTICS = (
    "uncalibrated lambdaG: sum over questioned tokens of log10 P(known grammar model) / "
    "P(reference grammar model), mean of reference replications; explanation only, not the "
    "comparison result and not a probability"
)

# ---------------------------------------------------------------- POSNoise
# Halvani's POSNoise (github.com/Halvani/POSNoise @4b0d982, posnoise/core.py), the same
# re-implementation as scripts/r6_lambdag_score.py: safe-pattern tokens, English contractions,
# punctuation and non-digit numerals are kept; every other token becomes its POS placeholder.
PLACEHOLDERS: dict[str, str] = {
    "NOUN": "#", "PROPN": "§", "VERB": "Ø", "AUX": "Ø", "ADJ": "@",
    "ADV": "©", "NUM": "µ", "SYM": "$", "X": "¥",
}  # fmt: skip
_PLACEHOLDER_CHARS = set("".join(PLACEHOLDERS.values()))
_CONTRACTIONS = {"'m", "'d", "'s", "'t", "'ve", "'ll", "'re", "'ts", "'em", "'Tis"}


class PosNoise:
    def __init__(self, patterns: list[str]) -> None:
        import spacy

        self.nlp = spacy.load("en_core_web_sm", disable=["parser", "ner"])
        self.by_first: dict[str, list[tuple[str, ...]]] = defaultdict(list)
        for p in patterns:
            toks = tuple(t.text.lower() for t in self.nlp(p))
            if toks:
                self.by_first[toks[0]].append(toks)

    def _mask(self, doc: Any, text: str) -> str:
        toks = list(doc)
        low = [t.text.lower() for t in toks]
        keep = np.zeros(len(toks), dtype=bool)
        for i, w in enumerate(low):
            for p in self.by_first.get(w, ()):
                if tuple(low[i : i + len(p)]) == p:
                    keep[i : i + len(p)] = True
        for i, t in enumerate(toks):
            if t.text in _CONTRACTIONS or (t.pos_ == "NUM" and not re.fullmatch(r"\d+", t.text)):
                keep[i] = True
        for kept, t in reversed(list(zip(keep, toks, strict=True))):
            if not kept:
                rep = PLACEHOLDERS.get(t.pos_, t.text)
                text = text[: t.idx] + rep + text[t.idx + len(t.text) :]
        return text

    def mask_many(self, texts: list[str]) -> list[str]:
        docs = self.nlp.pipe(texts, batch_size=256)
        return [self._mask(d, t) for d, t in zip(docs, texts, strict=True)]


def sentences(masked: str) -> list[list[str]]:
    """lambdag 0.2.0 `LambdaGMethod._preprocess_text` (tokens basis, sentenize, no lowercasing)."""
    # re.VERBOSE as in the package: the pattern's literal spaces are ignored.
    found = re.findall(r"(.+? ([.?!\n]+ |$))", masked, re.VERBOSE)
    sents = [s[0] for s in found if s[0].strip()]
    return [[t for t in re.split(r"\s+", s) if t] for s in sents]


def token_kind(tok: str) -> Literal["end", "placeholder", "word", "punctuation"]:
    if tok == "</s>":
        return "end"
    core = re.sub(rf"[^\w{''.join(_PLACEHOLDER_CHARS)}]", "", tok)
    if not core:
        return "punctuation"
    if all(ch in _PLACEHOLDER_CHARS for ch in core):
        return "placeholder"
    return "word"


# ---------------------------------------------------------------- reference model file
@dataclass(frozen=True)
class Reference:
    sha256: str
    population: str
    n_authors: int
    sentences: list[list[str]]
    masker: PosNoise


def write_reference(
    path: Path,
    sents: list[list[str]],
    patterns: list[str],
    *,
    population: str,
    n_authors: int,
    provenance: dict[str, Any],
) -> str:
    """Write a reference file (gzip JSON) and return its SHA-256. The file holds text-derived
    token sequences: write it under data/ only (gitignored)."""
    body = {
        "format": REFERENCE_FORMAT,
        "register": SUPPORTED_REGISTER,
        "population": population,
        "n_authors": n_authors,
        "order": ORDER,
        "posnoise_patterns": patterns,
        "provenance": provenance,
        "sentences": sents,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress(json.dumps(body, ensure_ascii=False).encode(), mtime=0))
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _reference_path() -> Path | None:
    env = os.environ.get(REFERENCE_ENV)
    if env:
        return Path(env)
    found = sorted((_REPO_ROOT / "data" / "models").glob("lambdag_ref-*.json.gz"))
    return found[-1] if found else None


@lru_cache(maxsize=2)
def _load(path: str, _mtime_ns: int) -> Reference:
    raw = Path(path).read_bytes()
    body = json.loads(gzip.decompress(raw))
    if body.get("format") != REFERENCE_FORMAT or body.get("register") != SUPPORTED_REGISTER:
        raise ValueError("not a grammar-view reference file")
    return Reference(
        sha256=hashlib.sha256(raw).hexdigest(),
        population=str(body["population"]),
        n_authors=int(body["n_authors"]),
        sentences=[list(s) for s in body["sentences"]],
        masker=PosNoise(list(body["posnoise_patterns"])),
    )


def load_reference() -> Reference:
    path = _reference_path()
    if path is None or not path.is_file():
        raise ApiError(
            503, "grammar_view_unavailable", "The grammar view's reference model is not installed."
        )
    try:
        return _load(str(path), path.stat().st_mtime_ns)
    except (OSError, ValueError, KeyError):
        raise ApiError(
            503, "grammar_view_unavailable", "The grammar view's reference model is unreadable."
        ) from None


# ---------------------------------------------------------------- response
class _Out(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class GrammarToken(_Out):
    text: str
    """POSNoise token: a kept function word, a placeholder, punctuation, or '</s>'."""
    kind: Literal["word", "placeholder", "punctuation", "end"]
    lambdag: float
    """Mean log10 likelihood ratio of this token (known vs reference). > 0 leans known."""
    contribution_pct: float
    """The package's token_contribution: share of the positive (or, signed, negative) total."""


class GrammarSentence(_Out):
    message: int
    """1-based position of its message among the questioned messages used."""
    lambdag: float
    tokens: list[GrammarToken]


class GrammarReference(_Out):
    population: str
    n_authors: int
    n_sentences: int
    sha256: str
    replications: int
    order: int


class GrammarViewResponse(_Out):
    status: Literal["ok", "inconclusive"]
    reason: Literal["too_few_known_messages", "no_questioned_text", "reference_too_small"] | None
    writing_register: Literal["email_technical"]
    score_semantics: str
    lambdag: float | None
    """Sum of token lambdaG over the questioned skeleton (uncalibrated)."""
    n_known_messages: int
    n_known_used: int
    n_questioned_messages: int
    n_questioned_used: int
    n_questioned_tokens: int
    reference: GrammarReference
    sentences: list[GrammarSentence]
    """Questioned sentences in reading order."""


def _table(
    q_msgs: list[list[list[str]]], known: list[list[str]], ref: list[list[str]]
) -> list[GrammarSentence]:
    from lambdag.visualize.llr_computation import (
        loglikelihood_table_avgllrs,
    )

    q_sents = [s for m in q_msgs for s in m]
    msg_of = [i + 1 for i, m in enumerate(q_msgs) for _ in m]
    tab = loglikelihood_table_avgllrs(
        q_sents, known, ref, r=REPLICATIONS, order=ORDER, order_by="none",
        rng=np.random.default_rng(0),
    )  # fmt: skip
    tab = tab.sort_values(["sentence_id", "token_id"])
    out: list[GrammarSentence] = []
    for sid, g in tab.groupby("sentence_id", sort=True):
        out.append(
            GrammarSentence(
                message=msg_of[int(sid) - 1],
                lambdag=float(g["sentence_lambdaG"].iloc[0]),
                tokens=[
                    GrammarToken(
                        text=str(t),
                        kind=token_kind(str(t)),
                        lambdag=float(lg),
                        contribution_pct=float(c),
                    )
                    for t, lg, c in zip(g["t"], g["lambdaG"], g["token_contribution"], strict=True)
                ],
            )
        )
    return out


def explain(known_texts: list[str], questioned_texts: list[str], ref: Reference) -> dict[str, Any]:
    """The grammar view of one pair (blocking; run it off the event loop)."""
    known = known_texts[:KNOWN_MAX]
    questioned = questioned_texts[:QUESTIONED_MAX]
    base: dict[str, Any] = {
        "writing_register": SUPPORTED_REGISTER,
        "score_semantics": SCORE_SEMANTICS,
        "n_known_messages": len(known_texts),
        "n_known_used": len(known),
        "n_questioned_messages": len(questioned_texts),
        "n_questioned_used": len(questioned),
        "reference": GrammarReference(
            population=ref.population,
            n_authors=ref.n_authors,
            n_sentences=len(ref.sentences),
            sha256=ref.sha256,
            replications=REPLICATIONS,
            order=ORDER,
        ),
    }

    def inconclusive(reason: str) -> dict[str, Any]:
        return {**base, "status": "inconclusive", "reason": reason, "lambdag": None,
                "n_questioned_tokens": 0, "sentences": []}  # fmt: skip

    if len(known) < KNOWN_MIN:
        return inconclusive("too_few_known_messages")
    masked = ref.masker.mask_many([*known, *questioned])
    k_sents = [s for m in masked[: len(known)] for s in sentences(m)]
    q_msgs = [sentences(m) for m in masked[len(known) :]]
    if not any(q_msgs):
        return inconclusive("no_questioned_text")
    if len(k_sents) > len(ref.sentences):
        return inconclusive("reference_too_small")
    sents = _table(q_msgs, k_sents, ref.sentences)
    return {
        **base,
        "status": "ok",
        "reason": None,
        "lambdag": float(sum(t.lambdag for s in sents for t in s.tokens)),
        "n_questioned_tokens": sum(len(s.tokens) for s in sents),
        "sentences": sents,
    }


# ---------------------------------------------------------------- route
grammar_router = APIRouter(prefix="/v1", tags=["comparisons"])

Register = Literal[
    "sms", "email", "email_technical", "forum", "irc", "essay", "wiki_article", "wiki_talk"
]


def _texts(svc: Svc, data: bytes, fmt: Any, field: str, mapping: Any, speaker: str) -> list[str]:
    texts = eligible_texts(_parse(svc, data, fmt, field, mapping)).get(speaker)
    if texts is None:
        # Exact name match only. Do not echo the requested name back.
        raise ApiError(422, "speaker_not_found", f"{field}: speaker has no usable messages.")
    return texts


@grammar_router.post(
    "/explain/grammar",
    response_model=GrammarViewResponse,
    responses=error_responses(400, 404, 413, 415, 422, 500, 503),
    summary="Grammar view (technical email only): LambdaG token table for one pair, never kept",
)
async def grammar_view(
    response: Response,
    svc: Svc,
    store: Store,
    file_a: Annotated[UploadFile, File(description="File holding the KNOWN account.")],
    file_b: Annotated[UploadFile, File(description="File holding the QUESTIONED account.")],
    speaker_a: Annotated[str, Form(min_length=1, max_length=200)],
    speaker_b: Annotated[str, Form(min_length=1, max_length=200)],
    writing_register: Annotated[
        Register,
        Form(description="Must be 'email_technical': the only register this view is validated on."),
    ],
    mapping_a: Annotated[str | None, Form(max_length=2000)] = None,
    mapping_b: Annotated[str | None, Form(max_length=2000)] = None,
    case_id: Annotated[
        str | None,
        Form(
            pattern=CASE_ID_PATTERN,
            description="Saved case: the viewing of the questioned file is then recorded "
            "(file, hashed account, sentences shown; never the text).",
        ),
    ] = None,
    file_id: Annotated[
        str | None,
        Form(pattern=CASE_FILE_ID_PATTERN, description="The QUESTIONED file's exhibit id."),
    ] = None,
) -> GrammarViewResponse:
    response.headers["Cache-Control"] = "no-store"
    if writing_register != SUPPORTED_REGISTER:
        raise ApiError(
            422,
            "grammar_view_email_only",
            "The grammar view is validated for technical email only (writing_register "
            "'email_technical').",
        )
    store.check_view(case_id, file_id)
    ref = load_reference()
    fm_a, fm_b = mapping_form(mapping_a, "mapping_a"), mapping_form(mapping_b, "mapping_b")
    data_a, fmt_a = await _read_upload(file_a, "file_a", svc, fm_a)
    data_b, fmt_b = await _read_upload(file_b, "file_b", svc, fm_b)
    known = _texts(svc, data_a, fmt_a, "file_a", fm_a, speaker_a)
    questioned = _texts(svc, data_b, fmt_b, "file_b", fm_b, speaker_b)
    out = GrammarViewResponse.model_validate(
        await run_in_threadpool(explain, known, questioned, ref)
    )
    if case_id is not None and file_id is not None and out.sentences:
        # Recorded before the tokens are returned: no unrecorded viewing of a case file.
        store.record_view(
            case_id, file_id, data_b, "grammar_view", len(out.sentences), account=speaker_b
        )
    return out
