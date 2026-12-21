"""SR01 v1.0 synthetic fixture generator (Claude development handoff, step 1).

Every word is generated from seeds (pseudo-words from syllables, fixed function words, a
synthetic second-language lexicon): no real message text.

- **Families.** 36 stable family ids. The split is the protocol's: sort by the hex SHA-256 of
  UTF-8 `sr01-v1:<family_id>`, then by id; the first 12 are development, the other 24 sealed
  evaluation. A family's units and queries never leave its partition. This generator writes
  bundles for development families only: the sealed evaluation is built independently (Codex).
- **Units.** At least 1,000 distinct eligible retrieval units per family (messages, approved OCR
  and ASR text), plus seeded hard negatives (one character away from the identifier, or sharing
  the target's topic words) and one restricted unit outside the permitted candidate set.
- **Queries.** Eight per family, one per slot in `QUERY_SLOTS`. The runtime bundle names each
  query by an opaque id and text only; which slot it fills, its graded judgments (0, 1, 2), the
  no-answer controls and the restricted target live in the evaluator manifest alone.

`validate` checks the split, the eight-query schema, unit identity, the evaluator/runtime
separation and the restricted and absent controls. Fakes and these fixtures test contracts;
they supply no retrieval effectiveness evidence.
"""

from __future__ import annotations

import hashlib
import json
import random
from dataclasses import dataclass
from typing import Any, Literal

PROTOCOL = "SR01 v1.0"
GENERATOR_REVISION = "sr01-fixtures-v1"
N_FAMILIES = 36
N_DEVELOPMENT = 12
UNITS_MIN = 1000
QUERY_SLOTS = (
    "literal_identifier",
    "paraphrase_a",
    "paraphrase_b",
    "multilingual",
    "noisy_ocr",
    "noisy_asr",
    "absent_target",
    "restricted_only",
)
NO_ANSWER_SLOTS = frozenset({"absent_target", "restricted_only"})
SourceKind = Literal["message", "ocr", "asr"]
Split = Literal["development", "evaluation"]

_SYLLABLES = ("ka", "ri", "mo", "tel", "san", "vu", "dor", "phi", "len", "ost", "ma", "quil")
_FUNCTION = ("the", "a", "to", "of", "and", "at", "on", "for", "with", "by")
_L2 = ("el", "la", "puerto", "barco", "noche", "llave", "puerta", "carga", "cerca", "hoy")

# Topic concepts: (surface words of the target, paraphrase words for query a, for query b).
_CONCEPTS = (
    (
        ("forklift", "parked", "beside", "warehouse"),
        ("lift", "truck", "left", "near", "depot"),
        ("loader", "stationed", "next", "storehouse"),
    ),
    (
        ("ferry", "delayed", "storm", "crossing"),
        ("boat", "late", "bad", "weather", "trip"),
        ("vessel", "held", "gale", "passage"),
    ),
    (
        ("keys", "handed", "night", "guard"),
        ("keyring", "given", "evening", "watchman"),
        ("fobs", "passed", "late", "sentry"),
    ),
)


def family_ids() -> list[str]:
    return [f"sr01-fam-{i:02d}" for i in range(1, N_FAMILIES + 1)]


def split_key(family_id: str) -> tuple[str, str]:
    return hashlib.sha256(f"sr01-v1:{family_id}".encode()).hexdigest(), family_id


def assign_splits(ids: list[str]) -> dict[str, Split]:
    """The protocol's assignment: exactly 36 distinct ids, 12 development, 24 evaluation."""
    if len(ids) != N_FAMILIES or len(set(ids)) != N_FAMILIES:
        raise ValueError(f"SR01 needs exactly {N_FAMILIES} distinct family ids")
    order = sorted(ids, key=split_key)
    return {f: ("development" if i < N_DEVELOPMENT else "evaluation") for i, f in enumerate(order)}


def canonical_sha256(obj: Any) -> str:
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()


def credit_units(ranked_unit_ids: list[str]) -> list[str]:
    """Metric credit: overlapping chunks or copies of one canonical unit count once, at their
    first rank; distinct originals stay distinct even when their content agrees."""
    return list(dict.fromkeys(ranked_unit_ids))


@dataclass(frozen=True)
class FamilyFixture:
    runtime: dict[str, Any]
    """What the search runtime may see: units (id, kind, text, restricted) and queries (id,
    text). No slot, grade or no-answer flag."""
    evaluator: dict[str, Any]
    """Evaluator-only truth: slot per query, graded qrels, no-answer controls."""


def _word(rng: random.Random) -> str:
    return "".join(rng.choice(_SYLLABLES) for _ in range(rng.randint(2, 3)))


def _noise(rng: random.Random, text: str, kind: SourceKind) -> str:
    if kind == "ocr":  # confusable glyphs
        table = str.maketrans({"o": "0", "l": "1", "e": "c"})
        return " ".join(w.translate(table) if rng.random() < 0.5 else w for w in text.split())
    if kind == "asr":  # lower case, no punctuation, one split word
        words = text.lower().replace("-", " ").split()
        i = rng.randrange(len(words))
        w = words[i]
        words[i] = w[: len(w) // 2] + " " + w[len(w) // 2 :] if len(w) > 3 else w
        return " ".join(words)
    return text


def make_family(family_id: str, split: Split, n_units: int = UNITS_MIN) -> FamilyFixture:
    if n_units < UNITS_MIN:
        raise ValueError(f"a family needs at least {UNITS_MIN} units")
    rng = random.Random(int(split_key(family_id)[0][:16], 16))
    tag = family_id.rsplit("-", 1)[1]
    ident = f"KX-{rng.randint(1000, 9999)}-{tag}"
    concept, para_a, para_b = _CONCEPTS[rng.randrange(len(_CONCEPTS))]
    units: list[dict[str, Any]] = []

    def add(kind: SourceKind, text: str, restricted: bool = False) -> str:
        uid = f"{family_id}/u{len(units):05d}"
        units.append({"unit_id": uid, "source_kind": kind, "text": text, "restricted": restricted})
        return uid

    def filler() -> str:
        words = [_word(rng) if rng.random() < 0.6 else rng.choice(_FUNCTION) for _ in range(12)]
        return " ".join(words)

    target_id = add("message", f"{filler()} reference {ident} {filler()}")
    target_topic = add("message", f"{' '.join(concept)} {filler()}")
    target_l2 = add("message", f"{' '.join(rng.sample(_L2, 5))} {filler()}")
    target_ocr = add("ocr", _noise(rng, f"NOTICE {' '.join(concept).upper()} {ident}", "ocr"))
    target_asr = add("asr", _noise(rng, f"Calling about the {' '.join(concept)} now", "asr"))
    secret = f"{_word(rng)}{_word(rng)}"
    target_restricted = add("message", f"{filler()} {secret} {filler()}", restricted=True)
    context_topic = add("message", f"{concept[0]} {filler()}")
    # Hard negatives: one character from the identifier; the topic's words scrambled in noise.
    near = ident[:-1] + ("X" if ident[-1] != "X" else "Y")
    n_hard = 5 + len(concept)
    for _ in range(5):
        add("message", f"{filler()} reference {near} {filler()}")
    for w in concept:
        add("message", f"{filler()} {w} {filler()}")
    while len(units) < n_units:
        add(rng.choice(("message", "message", "message", "ocr", "asr")), filler())
    texts = [u["text"] for u in units]
    if len(set(texts)) != len(texts):  # distinct eligible units (re-draw is deterministic)
        seen: set[str] = set()
        for u in units:
            while u["text"] in seen:
                u["text"] = f"{u['text']} {_word(rng)}"
            seen.add(u["text"])

    absent_words = ("submarine", "orchard", "telescope")
    query_text = {
        "literal_identifier": ident,
        "paraphrase_a": " ".join(para_a),
        "paraphrase_b": " ".join(para_b),
        "multilingual": " ".join(_L2[:3]) + " " + concept[0],
        "noisy_ocr": f"notice {concept[0]} {ident}",
        "noisy_asr": f"call about {concept[0]} {concept[1]}",
        "absent_target": " ".join(absent_words),
        "restricted_only": secret,
    }
    qrels = {
        "literal_identifier": [(target_id, 2), (target_ocr, 1)],
        "paraphrase_a": [(target_topic, 2), (target_asr, 1), (context_topic, 1)],
        "paraphrase_b": [(target_topic, 2), (target_asr, 1)],
        "multilingual": [(target_l2, 2)],
        "noisy_ocr": [(target_ocr, 2), (target_id, 1)],
        "noisy_asr": [(target_asr, 2), (target_topic, 1)],
        "absent_target": [],
        "restricted_only": [],
    }
    queries = []
    slots = {}
    judged = []
    for slot in QUERY_SLOTS:
        qid = hashlib.sha256(f"{GENERATOR_REVISION}:{family_id}:{slot}".encode()).hexdigest()[:24]
        queries.append({"query_id": qid, "text": query_text[slot]})
        slots[qid] = slot
        judged += [{"query_id": qid, "unit_id": u, "grade": g} for u, g in qrels[slot]]
    runtime = {
        "protocol": PROTOCOL,
        "generator": GENERATOR_REVISION,
        "family_id": family_id,
        "split": split,
        "units": units,
        "queries": sorted(queries, key=lambda q: q["query_id"]),
    }
    evaluator = {
        "protocol": PROTOCOL,
        "generator": GENERATOR_REVISION,
        "family_id": family_id,
        "split": split,
        "runtime_sha256": canonical_sha256(runtime),
        "slots": slots,
        "qrels": judged,
        "no_answer": sorted(q for q, s in slots.items() if s in NO_ANSWER_SLOTS),
        "restricted_target": {
            "query_id": next(q for q, s in slots.items() if s == "restricted_only"),
            "unit_ids": [target_restricted],
        },
        "n_hard_negatives": n_hard,
    }
    return FamilyFixture(runtime, evaluator)


_TRUTH_KEYS = frozenset({"slot", "slots", "grade", "qrels", "no_answer", "restricted_target"})


def _keys(obj: Any) -> set[str]:
    if isinstance(obj, dict):
        return set(obj) | {k for v in obj.values() for k in _keys(v)}
    if isinstance(obj, list):
        return {k for v in obj for k in _keys(v)}
    return set()


def validate(fx: FamilyFixture, split: Split) -> None:
    """Raise ValueError when a fixture breaks the SR01 schema or leaks truth to the runtime."""
    rt, ev = fx.runtime, fx.evaluator
    if rt["split"] != split or ev["split"] != split:
        raise ValueError("the family is not in its assigned partition")
    if _keys(rt) & _TRUTH_KEYS:
        raise ValueError("evaluator truth reached the runtime bundle")
    if ev["runtime_sha256"] != canonical_sha256(rt):
        raise ValueError("the evaluator manifest names another runtime bundle")
    ids = [u["unit_id"] for u in rt["units"]]
    if len(ids) < UNITS_MIN or len(set(ids)) != len(ids):
        raise ValueError(f"a family needs at least {UNITS_MIN} distinct units")
    if len({u["text"] for u in rt["units"]}) != len(ids):
        raise ValueError("units must be distinct")
    if any(not u["unit_id"].startswith(rt["family_id"] + "/") for u in rt["units"]):
        raise ValueError("a unit belongs to another family")
    if sorted(ev["slots"].values()) != sorted(QUERY_SLOTS) or len(rt["queries"]) != 8:
        raise ValueError("each family has exactly the eight SR01 query slots")
    if {q["query_id"] for q in rt["queries"]} != set(ev["slots"]):
        raise ValueError("runtime and evaluator name different queries")
    _validate_truth(ev, {u["unit_id"]: u for u in rt["units"]})


def _validate_truth(ev: dict[str, Any], by_id: dict[str, dict[str, Any]]) -> None:
    for j in ev["qrels"]:
        if j["unit_id"] not in by_id or j["grade"] not in (1, 2):
            raise ValueError("a judgment names no unit or has no valid grade")
        if by_id[j["unit_id"]]["restricted"]:
            raise ValueError("an answerable judgment points at restricted material")
        if j["query_id"] in ev["no_answer"]:
            raise ValueError("a no-answer control has a relevant unit")
    answerable = set(ev["slots"]) - set(ev["no_answer"])
    if {j["query_id"] for j in ev["qrels"] if j["grade"] == 2} != answerable:
        raise ValueError("every answerable query needs directly responsive evidence")
    rt_target = ev["restricted_target"]
    if not rt_target["unit_ids"] or not all(by_id[u]["restricted"] for u in rt_target["unit_ids"]):
        raise ValueError("the restricted-only target must lie outside the permitted set")


def build_development() -> tuple[dict[str, Split], list[FamilyFixture], dict[str, Any]]:
    """The split manifest for all 36 families and the development fixtures (validated), with a
    manifest of hashes and counts (no text)."""
    splits = assign_splits(family_ids())
    dev = [make_family(f, "development") for f in sorted(splits) if splits[f] == "development"]
    for fx in dev:
        validate(fx, "development")
    manifest = {
        "protocol": PROTOCOL,
        "generator": GENERATOR_REVISION,
        "split_sha256": canonical_sha256(splits),
        "splits": splits,
        "n_families": {"development": N_DEVELOPMENT, "evaluation": N_FAMILIES - N_DEVELOPMENT},
        "development": [
            {
                "family_id": fx.runtime["family_id"],
                "runtime_sha256": canonical_sha256(fx.runtime),
                "evaluator_sha256": canonical_sha256(fx.evaluator),
                "n_units": len(fx.runtime["units"]),
                "n_restricted_units": sum(u["restricted"] for u in fx.runtime["units"]),
                "n_queries": len(fx.runtime["queries"]),
                "n_no_answer": len(fx.evaluator["no_answer"]),
                "n_judgments": len(fx.evaluator["qrels"]),
            }
            for fx in dev
        ],
    }
    return splits, dev, manifest
