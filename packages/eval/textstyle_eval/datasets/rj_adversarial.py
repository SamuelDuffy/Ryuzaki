"""Adapter for the Riddell-Juola adversarial stylometry corpus (CC0). See
docs/dataset_cards/adversarial_stylometry.md.

Layout under <root> (the `defending-against-authorship-attribution-corpus` folder):
  metadata.csv                    id, ..., plagiarism_detected, notes
  corpus/<id>/<id>_NN.txt         the author's pre-existing writing (~500-word blocks)
  corpus/attacks_<task>/<id>.txt  one elicited essay per participant; each participant did
                                  exactly one of control / obfuscation / imitation /
                                  special_english (backtranslation_* are machine translations
                                  of the control essays)

By default only the three human tasks control, obfuscation and imitation (imitate Cormac
McCarthy) are read; config `tasks` can add the machine back-translations (OPTIONAL_TASKS).
Authors flagged `plagiarism_detected` are dropped whole. A participant whose writing
samples were discarded by the corpus authors (essay only) keeps the essay as a
different-author questioned text.

LUAR reads each message as one 32-token document, so every text is cut into
sentence-aligned chunks of at most CHUNK_WORDS words ("messages"). topic = "known" for known
writing and "essay:<task>" for an essay; conversation_id = source file.

Pairs (forensic, asymmetric, all in ONE split): side A = k chunks of author A's known writing
(one fixed sample per author and k), side B = q chunks of one essay (one fixed sample per
essay and q). Positives: A's own essay, stratum positive_<task of A>. Negatives: every other
author's essay, stratum negative_<task of the essay>. Text is never logged.
"""

from __future__ import annotations

import csv
import re
from collections import defaultdict
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
from textstyle_core.schemas import CorporaIndex, Corpus, Message, Split

from textstyle_eval.datasets.audit import AuditConfig
from textstyle_eval.datasets.base import BaseAdapter, BuildResult
from textstyle_eval.pairs import (
    SAMPLER_VERSION,
    STRATUM_DIFFICULTY,
    PairManifest,
    PairRecord,
    PairSamplerConfig,
    materialize_pair,
)
from textstyle_eval.pairs.sampler import (
    Stratum,
    _dump_config,
    _dump_record,
    check_pairs_within_splits,
)
from textstyle_eval.splits import (
    SPLITS,
    apply_split,
    assign_authors,
    canonical_hash,
    check_no_cross_split_duplicates,
    messages_fingerprint,
)

TASKS = ("control", "obfuscation", "imitation")
# Opt-in essay types (config key `tasks`): machine back-translations of the control essays
# (English -> German / Japanese / German -> Japanese -> English), used by X10a.
OPTIONAL_TASKS = ("backtranslation_de", "backtranslation_ja", "backtranslation_de_ja")
CHUNK_WORDS = 24  # ~32 RoBERTa tokens, LUAR's per-document length
RJ_PAIRING_VERSION = "rj-1"
_SENT = re.compile(r"(?<=[.!?])[\"')\]]*\s+")


def chunk_text(text: str, max_words: int = CHUNK_WORDS) -> list[str]:
    """Paragraphs -> sentences -> greedy sentence-aligned chunks of <= max_words words.

    A sentence longer than max_words is cut into balanced pieces."""
    out: list[str] = []
    for para in re.split(r"\n\s*\n", text):
        cur: list[str] = []
        for sent in _SENT.split(" ".join(para.split())):
            words = sent.split()
            if not words:
                continue
            if len(words) > max_words:
                if cur:
                    out.append(" ".join(cur))
                    cur = []
                n = -(-len(words) // max_words)
                for idx in np.array_split(np.arange(len(words)), n):
                    out.append(" ".join(words[int(idx[0]) : int(idx[-1]) + 1]))
                continue
            if cur and len(cur) + len(words) > max_words:
                out.append(" ".join(cur))
                cur = []
            cur.extend(words)
        if cur:
            out.append(" ".join(cur))
    return out


class RjAdversarialAdapter(BaseAdapter):
    dataset_id = "rj_adversarial"
    author_id_semantics = (
        "corpus participant id (salted hash of an MTurk code); one person per id; known "
        "writing self-reported as their own"
    )

    def __init__(
        self,
        root: Path,
        *,
        audit_config: AuditConfig | None = None,
        dataset_version: str | None = None,
        source_rights_decision_id: str | None = None,
        tasks: Sequence[str] | None = None,
    ) -> None:
        super().__init__(
            audit_config=audit_config,
            dataset_version=dataset_version,
            source_rights_decision_id=source_rights_decision_id,
        )
        self.root = root
        self.tasks = tuple(tasks) if tasks is not None else TASKS
        unknown = set(self.tasks) - set(TASKS) - set(OPTIONAL_TASKS)
        if unknown:
            raise ValueError(f"unknown rj_adversarial task(s): {sorted(unknown)}")

    def _flagged(self) -> set[str]:
        path = self.root / "metadata.csv"
        if not path.is_file():
            raise FileNotFoundError("missing metadata.csv under the configured source")
        with path.open(encoding="utf-8", newline="") as f:
            return {
                r["id"].strip()
                for r in csv.DictReader(f)
                if (r.get("plagiarism_detected") or "").strip() not in ("", "0")
            }

    def _read_raw(self) -> Iterator[Message]:
        corpus = self.root / "corpus"
        if not corpus.is_dir():
            raise FileNotFoundError("missing corpus/ under the configured source")
        flagged = self._flagged()
        skipped: set[str] = set()
        for d in sorted(p for p in corpus.iterdir() if p.is_dir()):
            if d.name.startswith("attacks_"):
                continue
            if d.name in flagged:
                skipped.add(d.name)
                continue
            for f in sorted(d.glob("*.txt")):
                yield from _emit(d.name, f"known:{f.stem}", "known", f.read_text(encoding="utf-8"))
        for task in self.tasks:
            yield from self._essays(corpus / f"attacks_{task}", task, flagged, skipped)
        if skipped:
            self._read_warnings.append(
                f"dropped {len(skipped)} author(s) flagged plagiarism_detected"
            )

    def _essays(
        self, folder: Path, task: str, flagged: set[str], skipped: set[str]
    ) -> Iterator[Message]:
        """One task's essays; authors flagged for plagiarism are skipped (and noted)."""
        if not folder.is_dir():
            self._read_warnings.append(f"task folder missing: attacks_{task}")
            return
        for f in sorted(folder.glob("*.txt")):
            if f.stem in flagged:
                skipped.add(f.stem)
                continue
            text = f.read_text(encoding="utf-8")
            yield from _emit(f.stem, f"{task}:{f.stem}", f"essay:{task}", text)

    def build_corpora(self, config: Mapping[str, Any], seed: int) -> CorporaIndex:
        audit = self._run_audit()
        split_manifest = assign_authors(
            audit.eligible_authors,
            dataset_id=self.dataset_id,
            seed=seed,
            fractions=config.get("split_fractions"),
            input_fingerprint=messages_fingerprint(audit.clean_messages),
        )
        messages = apply_split(audit.clean_messages, split_manifest)
        check_no_cross_split_duplicates(messages, self.audit_config)
        pair_cfg = PairSamplerConfig.model_validate(config.get("pairs", {}))
        pair_manifest = sample_rj_pairs(messages, split_manifest, pair_cfg, seed)
        self._built = BuildResult(audit, split_manifest, pair_manifest, tuple(messages))
        by_id = {m.message_id: m for m in messages}
        corpora: dict[Split, list[Corpus]] = {s: [] for s in SPLITS}
        for rec in pair_manifest.pairs:
            pair = materialize_pair(rec, by_id, self.dataset_id)
            corpora[rec.split].extend((pair.corpus_a, pair.corpus_b))
        return CorporaIndex(
            dataset_id=self.dataset_id,
            seed=seed,
            corpora={s: tuple(c) for s, c in corpora.items()},
        )


def _emit(author: str, doc: str, topic: str, text: str) -> Iterator[Message]:
    for i, chunk in enumerate(chunk_text(text)):
        yield Message(
            message_id=f"rj:{doc}:{i:04d}",
            author_id=author,
            conversation_id=f"rj:{doc}",
            platform="essay",
            text=chunk,
            topic=topic,
        )


def _sample(
    pool: Sequence[Message], n: int, rng_key: Sequence[int | str]
) -> tuple[str, ...] | None:
    if len(pool) < n:
        return None
    key = [int(x) if isinstance(x, int) else int.from_bytes(x.encode()[:8], "big") for x in rng_key]
    idx = np.random.default_rng(key).choice(len(pool), size=n, replace=False)
    return tuple(pool[i].message_id for i in sorted(idx))


# Names to strata, so a stratum built from a task name is typed (only known strata are wanted).
_STRATUM_BY_NAME: dict[str, Stratum] = {s: s for s in STRATUM_DIFFICULTY}


def _split_sides(
    messages: Sequence[Message], split: Split
) -> tuple[dict[str, list[Message]], dict[tuple[str, str], list[Message]]]:
    """A split's known writing by author, and its essays by (author, task), in message-id order."""
    known: dict[str, list[Message]] = defaultdict(list)
    essays: dict[tuple[str, str], list[Message]] = defaultdict(list)
    for m in sorted(messages, key=lambda x: x.message_id):
        if m.split != split:
            continue
        if m.topic == "known":
            known[m.author_id].append(m)
        elif m.topic and m.topic.startswith("essay:"):
            essays[(m.author_id, m.topic.removeprefix("essay:"))].append(m)
    return known, essays


def _rj_records(
    known_ids: dict[str, tuple[str, ...] | None],
    ess_ids: dict[tuple[str, str], tuple[str, ...] | None],
    wanted: set[Stratum],
    where: tuple[str, Split, int, int],
    shortfalls: dict[str, int],
) -> list[PairRecord]:
    """Every known author against every essay, for one split, k and q. A side too small to
    sample counts as a shortfall. `where`: (dataset id, split, k, q)."""
    dataset_id, split, k, q = where
    records: list[PairRecord] = []
    made: dict[str, int] = defaultdict(int)
    for a in sorted(known_ids):
        for (b, task), ids_b in sorted(ess_ids.items()):
            same = a == b
            stratum = _STRATUM_BY_NAME.get(f"{'positive' if same else 'negative'}_{task}")
            if stratum is None or stratum not in wanted:
                continue
            ids_a = known_ids[a]
            if ids_a is None or ids_b is None:
                shortfalls[f"{split}:k{k}:q{q}:{stratum}"] += 1
                continue
            n = made[stratum]
            made[stratum] += 1
            records.append(
                PairRecord(
                    pair_id=f"{dataset_id}:{split}:k{k}:q{q}:{stratum}:{n:05d}",
                    split=split,
                    messages_per_side=k,
                    stratum=stratum,
                    difficulty=STRATUM_DIFFICULTY[stratum],
                    label=1 if same else 0,
                    author_a=a,
                    author_b=b,
                    message_ids_a=ids_a,
                    message_ids_b=ids_b,
                    topics_a=("known",),
                    topics_b=(f"essay:{task}",),
                    questioned_size=q,
                )
            )
    return records


def sample_rj_pairs(
    messages: Sequence[Message],
    split_manifest: Any,
    config: PairSamplerConfig,
    seed: int,
) -> PairManifest:
    """Known-sample x essay-sample pairs inside each split (see module docstring).

    Uses config.messages_per_side (known chunks k), config.questioned_sizes (essay chunks q,
    required) and config.strata (which positive_/negative_<task> strata to emit)."""
    if not config.questioned_sizes:
        raise ValueError("rj_adversarial needs pairs.questioned_sizes (essay chunks)")
    records: list[PairRecord] = []
    shortfalls: dict[str, int] = defaultdict(int)
    for split in SPLITS:
        known, essays = _split_sides(messages, split)
        for k in config.messages_per_side:
            known_ids = {a: _sample(ms, k, [seed, "known", a, k]) for a, ms in known.items()}
            for q in sorted(x for x in set(config.questioned_sizes) if x < k):
                ess_ids = {e: _sample(ms, q, [seed, "essay", *e, q]) for e, ms in essays.items()}
                records += _rj_records(
                    known_ids,
                    ess_ids,
                    set(config.strata),
                    (split_manifest.dataset_id, split, k, q),
                    shortfalls,
                )
    body: dict[str, Any] = {
        "dataset_id": split_manifest.dataset_id,
        "sampler_version": f"{SAMPLER_VERSION}+{RJ_PAIRING_VERSION}",
        "seed": seed,
        "split_manifest_hash": split_manifest.manifest_hash,
        "config": _dump_config(config),
        "pairs": [_dump_record(r) for r in records],
        "shortfalls": dict(shortfalls),
    }
    manifest = PairManifest.model_validate({**body, "manifest_hash": canonical_hash(body)})
    check_pairs_within_splits(manifest, split_manifest)
    return manifest
