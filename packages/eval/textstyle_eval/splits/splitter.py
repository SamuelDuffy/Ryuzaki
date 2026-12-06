"""Author-disjoint train/val/test assignment (CLAUDE.md rule 1, outline 05A.11).

Authors are assigned to splits first; windows and pairs are built later inside
each split. The manifest is hashed so downstream runs can pin the exact split.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
from pydantic import BaseModel, ConfigDict, model_validator
from textstyle_core.schemas import Message, Split

from textstyle_eval.datasets.audit import AuditConfig, find_near_duplicate_pairs

SPLITS: tuple[Split, ...] = ("train", "val", "test")
SPLITTER_VERSION = "1"


class LeakageError(ValueError):
    """Raised when an author, message or near-duplicate text crosses splits."""


def canonical_hash(payload: Any) -> str:
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(blob.encode("ascii")).hexdigest()


def messages_fingerprint(messages: Iterable[Message]) -> str:
    """Hash of (message_id, author_id, text sha256) for every message. No text stored."""
    h = hashlib.sha256()
    for m in sorted(messages, key=lambda x: x.message_id):
        text_h = hashlib.sha256(m.text.encode("utf-8")).hexdigest()
        h.update(f"{m.message_id}\x1f{m.author_id}\x1f{text_h}\n".encode())
    return h.hexdigest()


def check_author_disjoint(authors: Mapping[Split, Sequence[str]]) -> None:
    seen: dict[str, Split] = {}
    for split in SPLITS:
        for a in authors.get(split, ()):
            if a in seen:
                raise LeakageError(
                    f"author {a!r} assigned more than once ({seen[a]} and {split}); "
                    "every author must be in exactly one split"
                )
            seen[a] = split


class SplitManifest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    dataset_id: str
    splitter_version: str
    seed: int
    fractions: dict[Split, float]
    input_fingerprint: str
    authors: dict[Split, tuple[str, ...]]
    split_units: dict[str, str] | None = None
    """author -> split unit, only for authors grouped with others (e.g. one person's several
    email addresses). Units are never split across train/val/test. None: no grouping (and the
    field is left out of the hash, so older manifests keep their hashes)."""
    manifest_hash: str

    @model_validator(mode="after")
    def _check(self) -> SplitManifest:
        check_author_disjoint(self.authors)
        if self.split_units:
            where = self.author_to_split()
            unit_split: dict[str, Split] = {}
            for a, u in self.split_units.items():
                s = where.get(a)
                if s is None:
                    raise ValueError(f"split unit lists unknown author {a!r}")
                if unit_split.setdefault(u, s) != s:
                    raise LeakageError(f"split unit {u!r} spans {unit_split[u]} and {s}")
        if self.manifest_hash != _manifest_hash(self.model_dump(exclude={"manifest_hash"})):
            raise ValueError("split manifest hash does not match its contents")
        return self

    def author_to_split(self) -> dict[str, Split]:
        return {a: s for s, authors in self.authors.items() for a in authors}

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.model_dump(mode="json"), indent=1, sort_keys=True) + "\n")

    @classmethod
    def load(cls, path: Path) -> SplitManifest:
        return cls.model_validate(json.loads(path.read_text()))


def _manifest_hash(body: dict[str, Any]) -> str:
    if body.get("split_units") is None:
        body = {k: v for k, v in body.items() if k != "split_units"}
    return canonical_hash(
        {
            **body,
            "authors": {s: sorted(a) for s, a in body["authors"].items()},
        }
    )


def assign_authors(
    author_ids: Sequence[str],
    *,
    dataset_id: str,
    seed: int,
    fractions: dict[Split, float] | None = None,
    input_fingerprint: str = "",
    units: Mapping[str, str] | None = None,
    strata: Mapping[str, str] | None = None,
) -> SplitManifest:
    """Shuffle authors with `seed` and cut them into train/val/test.

    With `units` (author -> unit id) and/or `strata` (author -> stratum), units are shuffled and
    cut within each stratum instead, so a unit never crosses splits and every stratum is spread
    over the splits. Without either, the original author-level split is used unchanged."""
    if units is not None or strata is not None:
        return _assign_units(
            author_ids,
            dataset_id=dataset_id,
            seed=seed,
            fractions=fractions,
            input_fingerprint=input_fingerprint,
            units=units or {},
            strata=strata or {},
        )
    fr = fractions or {"train": 0.7, "val": 0.15, "test": 0.15}
    if set(fr) != set(SPLITS) or abs(sum(fr.values()) - 1.0) > 1e-9 or min(fr.values()) < 0:
        raise ValueError("fractions must give train/val/test shares that sum to 1")
    if len(author_ids) != len(set(author_ids)):
        raise LeakageError("splitter input lists an author more than once")
    ordered = sorted(author_ids)
    rng = np.random.default_rng(seed)
    perm = rng.permutation(len(ordered))
    shuffled = [ordered[i] for i in perm]
    n = len(shuffled)
    n_val = round(n * fr["val"])
    n_test = round(n * fr["test"])
    n_train = n - n_val - n_test
    if n_train < 0:
        # Independent rounding of val and test can overshoot n (e.g. 0/0.5/0.5 with an odd
        # count). Take the excess from test. This only triggers on overflow, so every split
        # that was valid before keeps exactly the same assignment.
        n_test += n_train
        n_train = 0
    authors: dict[Split, tuple[str, ...]] = {
        "train": tuple(sorted(shuffled[:n_train])),
        "val": tuple(sorted(shuffled[n_train : n_train + n_val])),
        "test": tuple(sorted(shuffled[n_train + n_val :])),
    }
    body: dict[str, Any] = {
        "dataset_id": dataset_id,
        "splitter_version": SPLITTER_VERSION,
        "seed": seed,
        "fractions": dict(fr),
        "input_fingerprint": input_fingerprint,
        "authors": authors,
    }
    return SplitManifest(**body, manifest_hash=_manifest_hash(body))


def _cut(n: int, fr: Mapping[Split, float]) -> tuple[int, int, int]:
    n_val, n_test = round(n * fr["val"]), round(n * fr["test"])
    n_train = n - n_val - n_test
    if n_train < 0:
        n_test += n_train
        n_train = 0
    return n_train, n_val, n_test


def _assign_units(
    author_ids: Sequence[str],
    *,
    dataset_id: str,
    seed: int,
    fractions: dict[Split, float] | None,
    input_fingerprint: str,
    units: Mapping[str, str],
    strata: Mapping[str, str],
) -> SplitManifest:
    fr = fractions or {"train": 0.7, "val": 0.15, "test": 0.15}
    if set(fr) != set(SPLITS) or abs(sum(fr.values()) - 1.0) > 1e-9 or min(fr.values()) < 0:
        raise ValueError("fractions must give train/val/test shares that sum to 1")
    if len(author_ids) != len(set(author_ids)):
        raise LeakageError("splitter input lists an author more than once")
    members: dict[str, list[str]] = {}
    for a in sorted(author_ids):
        members.setdefault(units.get(a, a), []).append(a)
    # A unit's stratum: its members' most common stratum (ties: alphabetical).
    by_stratum: dict[str, list[str]] = {}
    for u, ms in members.items():
        counts: dict[str, int] = {}
        for a in ms:
            s = strata.get(a, "")
            counts[s] = counts.get(s, 0) + 1
        best = min(counts, key=lambda s: (-counts[s], s))
        by_stratum.setdefault(best, []).append(u)
    rng = np.random.default_rng(seed)
    out: dict[Split, list[str]] = {s: [] for s in SPLITS}
    for stratum in sorted(by_stratum):
        us = sorted(by_stratum[stratum])
        shuffled = [us[i] for i in rng.permutation(len(us))]
        n_train, n_val, _ = _cut(len(shuffled), fr)
        for i, u in enumerate(shuffled):
            split: Split = "train" if i < n_train else "val" if i < n_train + n_val else "test"
            out[split].extend(members[u])
    grouped = {a: u for u, ms in members.items() if len(ms) > 1 for a in ms}
    body: dict[str, Any] = {
        "dataset_id": dataset_id,
        "splitter_version": SPLITTER_VERSION,
        "seed": seed,
        "fractions": dict(fr),
        "input_fingerprint": input_fingerprint,
        "authors": {s: tuple(sorted(a)) for s, a in out.items()},
        "split_units": grouped,
    }
    return SplitManifest(**body, manifest_hash=_manifest_hash(body))


def apply_split(messages: Iterable[Message], manifest: SplitManifest) -> list[Message]:
    """Return copies of `messages` with `split` set from the author assignment."""
    a2s = manifest.author_to_split()
    out: list[Message] = []
    for m in messages:
        split = a2s.get(m.author_id)
        if split is None:
            raise LeakageError(f"message {m.message_id!r} has an author with no split")
        if m.split is not None and m.split != split:
            raise LeakageError(f"message {m.message_id!r} already carries a different split")
        out.append(m.model_copy(update={"split": split}))
    return out


def check_no_cross_split_duplicates(
    messages: Sequence[Message], config: AuditConfig | None = None
) -> None:
    """Fail if any exact or near-duplicate text pair spans two splits."""
    by_id = {m.message_id: m for m in messages}
    if any(m.split is None for m in messages):
        raise ValueError("every message needs a split before the cross-split check")
    for a, b in find_near_duplicate_pairs(messages, config):
        sa, sb = by_id[a].split, by_id[b].split
        if sa != sb:
            raise LeakageError(
                f"near-duplicate messages {a!r} ({sa}) and {b!r} ({sb}) cross splits"
            )
