"""Shared adapter pipeline: audit -> author split -> within-split pairs -> manifests.

Concrete adapters only implement `_read_raw()`; everything that guards against
leakage lives here so every dataset goes through the same checks.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from textstyle_core.schemas import (
    AuthorSummary,
    CorporaIndex,
    Corpus,
    DatasetAudit,
    DatasetManifest,
    Message,
    Split,
)

from textstyle_eval.datasets.audit import AuditConfig, AuditResult, audit_messages, n_tokens
from textstyle_eval.pairs import PairManifest, PairSamplerConfig, materialize_pair, sample_pairs
from textstyle_eval.splits import (
    SPLITS,
    SplitManifest,
    apply_split,
    assign_authors,
    check_no_cross_split_duplicates,
    messages_fingerprint,
)


@dataclass(frozen=True)
class BuildResult:
    audit: AuditResult
    split_manifest: SplitManifest
    pair_manifest: PairManifest
    messages: tuple[Message, ...]  # cleaned, with split set


class BaseAdapter:
    dataset_id: str
    author_id_semantics: str

    def __init__(
        self,
        *,
        audit_config: AuditConfig | None = None,
        dataset_version: str | None = None,
        source_rights_decision_id: str | None = None,
    ) -> None:
        self.audit_config = audit_config or AuditConfig()
        self.dataset_version = dataset_version
        self.source_rights_decision_id = source_rights_decision_id
        self._read_warnings: list[str] = []
        self._audit: AuditResult | None = None
        self._built: BuildResult | None = None

    # -- implemented by each adapter ------------------------------------------------
    def _read_raw(self) -> Iterator[Message]:
        raise NotImplementedError

    def split_units(self, eligible: Sequence[str]) -> tuple[dict[str, str], dict[str, str]] | None:  # noqa: ARG002 (default for subclasses)
        """Optional (units, strata) for the splitter: author -> unit (authors that must share a
        split) and author -> stratum. None (the default) keeps the plain author split."""
        return None

    # -- DatasetAdapter protocol -----------------------------------------------------
    def inspect_source(self) -> DatasetAudit:
        return self._run_audit().audit

    def iter_messages(self, split: Split | None = None) -> Iterator[Message]:
        """split=None streams raw source records; a split yields cleaned, assigned messages."""
        if split is None:
            yield from self._read_raw()
            return
        built = self._require_built()
        yield from (m for m in built.messages if m.split == split)

    def enumerate_authors(self) -> list[AuthorSummary]:
        by_author: dict[str, list[Message]] = defaultdict(list)
        for m in self._run_audit().clean_messages:
            by_author[m.author_id].append(m)
        return [
            AuthorSummary(
                author_id=a,
                n_messages=len(ms),
                n_tokens=sum(n_tokens(m.text) for m in ms),
                topics=tuple(sorted({m.topic for m in ms if m.topic is not None})),
                n_conversations=len({m.conversation_id for m in ms if m.conversation_id}),
            )
            for a, ms in sorted(by_author.items())
        ]

    def build_corpora(self, config: Mapping[str, Any], seed: int) -> CorporaIndex:
        """Split authors, check leakage, sample pairs. Corpora are the A/B sides of each pair.

        config keys: `split_fractions` ({train,val,test} -> share) and `pairs`
        (PairSamplerConfig fields).
        """
        audit = self._run_audit()
        grouping = self.split_units(audit.eligible_authors)
        split_manifest = assign_authors(
            audit.eligible_authors,
            dataset_id=self.dataset_id,
            seed=seed,
            fractions=config.get("split_fractions"),
            input_fingerprint=messages_fingerprint(audit.clean_messages),
            units=grouping[0] if grouping else None,
            strata=grouping[1] if grouping else None,
        )
        messages = apply_split(audit.clean_messages, split_manifest)
        check_no_cross_split_duplicates(messages, self.audit_config)
        pair_cfg = PairSamplerConfig.model_validate(config.get("pairs", {}))
        pair_manifest = sample_pairs(messages, split_manifest, pair_cfg, seed)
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

    def emit_manifest(self) -> DatasetManifest:
        built = self._require_built()
        authors: dict[Split, int] = {s: len(a) for s, a in built.split_manifest.authors.items()}
        msgs: dict[Split, int] = dict.fromkeys(SPLITS, 0)
        for m in built.messages:
            assert m.split is not None
            msgs[m.split] += 1
        return DatasetManifest(
            dataset_id=self.dataset_id,
            dataset_version=self.dataset_version,
            source_rights_decision_id=self.source_rights_decision_id,
            seed=built.split_manifest.seed,
            split_manifest_hash=built.split_manifest.manifest_hash,
            pair_manifest_hash=built.pair_manifest.manifest_hash,
            authors_per_split=authors,
            messages_per_split=msgs,
            pairs_per_split=built.pair_manifest.pairs_per_split(),
        )

    # -- helpers ---------------------------------------------------------------------
    @property
    def build_result(self) -> BuildResult:
        return self._require_built()

    def write_manifests(self, out_dir: Path) -> dict[str, Path]:
        """Write audit, split, pair and dataset manifests (IDs and counts, no text)."""
        built = self._require_built()
        out_dir.mkdir(parents=True, exist_ok=True)
        paths = {
            "audit": out_dir / "audit.json",
            "split_manifest": out_dir / "split_manifest.json",
            "pair_manifest": out_dir / "pair_manifest.json",
            "dataset_manifest": out_dir / "dataset_manifest.json",
        }
        audit_body = {
            **built.audit.audit.model_dump(mode="json"),
            "low_text_authors": built.audit.low_text_authors,
            "excluded_authors": built.audit.excluded_authors,
        }
        paths["audit"].write_text(json.dumps(audit_body, indent=1, sort_keys=True) + "\n")
        built.split_manifest.save(paths["split_manifest"])
        built.pair_manifest.save(paths["pair_manifest"])
        paths["dataset_manifest"].write_text(
            json.dumps(self.emit_manifest().model_dump(mode="json"), indent=1, sort_keys=True)
            + "\n"
        )
        return paths

    def _run_audit(self) -> AuditResult:
        if self._audit is None:
            self._read_warnings = []
            raw = list(self._read_raw())
            self._audit = audit_messages(
                raw,
                dataset_id=self.dataset_id,
                author_id_semantics=self.author_id_semantics,
                config=self.audit_config,
                extra_warnings=self._read_warnings,
            )
        return self._audit

    def _require_built(self) -> BuildResult:
        if self._built is None:
            raise RuntimeError("call build_corpora() before reading split messages or manifests")
        return self._built
