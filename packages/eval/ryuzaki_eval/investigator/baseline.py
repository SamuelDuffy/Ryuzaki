"""Deterministic search-and-rules baseline (agent kind `rules_baseline`, no model).

It reads only the agent tree's snapshot index and briefing: metadata, never message text,
never the evaluator tree. Rules:

- Q1 (derived_copy): exhibit Y copies exhibit X when every row of some account label in Y
  lines up, in order, with the first rows of the same label in X at one constant time offset.
  The lead cites the first aligned pair by account; when the offset is not zero, the copy's
  time is cited as contrary evidence (the times disagree as read).
- Q2 (handle_role) and Q3 (same_person): it abstains. Metadata cannot tie a handle to a role
  or a person, so the baseline never makes an attribution.
- Any other claim kind the briefing asks about: one abstention with every subject `*`.

Each rule runs only when the briefing asks a question of that kind.
"""

from __future__ import annotations

import json
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from ryuzaki_core.schemas.artifacts import ArtifactRef, MessageLocator

from .drafts import CostCounts, LocalCitation, LocalClaim, LocalLeadDraft, RunRecord
from .snapshot import SnapshotArtifact, SnapshotIndex

AGENT_KIND = "rules_baseline"
_HARBOUR_KINDS = frozenset({"derived_copy", "handle_role", "same_person"})


def _ref(snap: SnapshotIndex, a: SnapshotArtifact) -> ArtifactRef:
    ex = next(x for x in snap.exhibits if x.file_id == a.file_id)
    return ArtifactRef(
        case_id=snap.case_id,
        file_id=a.file_id,
        file_sha256=ex.file_sha256,
        parse_revision=ex.parse_revision,
        locator=MessageLocator(row_index=int(a.locator_key[1:])),
    )


def _copy_leads(snap: SnapshotIndex, clock: float) -> list[LocalLeadDraft]:
    rows: dict[str, dict[str, list[SnapshotArtifact]]] = defaultdict(lambda: defaultdict(list))
    for a in snap.artifacts:
        if a.locator_key.startswith("m") and "time_utc" in a.fields:
            rows[a.file_id][a.fields["account"]].append(a)
    for by_label in rows.values():
        for v in by_label.values():
            v.sort(key=lambda a: int(a.locator_key[1:]))
    out: list[LocalLeadDraft] = []
    for y, y_labels in sorted(rows.items()):
        for x, x_labels in sorted(rows.items()):
            if x == y:
                continue
            for label, ys in sorted(y_labels.items()):
                xs = x_labels.get(label, [])
                if not ys or len(ys) >= len(xs):
                    continue
                deltas = {
                    datetime.fromisoformat(b.fields["time_utc"])
                    - datetime.fromisoformat(a.fields["time_utc"])
                    for a, b in zip(xs, ys, strict=False)
                }
                if len(deltas) != 1:
                    continue
                a, b = xs[0], ys[0]
                contrary: tuple[LocalCitation, ...] = ()
                if deltas.pop().total_seconds() != 0:
                    contrary = (
                        LocalCitation(
                            ref=_ref(snap, b),
                            observed_field="time_utc",
                            observed_value=b.fields["time_utc"],
                        ),
                    )
                out.append(
                    LocalLeadDraft(
                        draft_id=f"copy-{y}-{x}-{len(out) + 1}",
                        claim=LocalClaim(kind="derived_copy", subjects=(y, x)),
                        disposition="supported",
                        supporting=(
                            LocalCitation(
                                ref=_ref(snap, b), observed_field="account", observed_value=label
                            ),
                            LocalCitation(
                                ref=_ref(snap, a), observed_field="account", observed_value=label
                            ),
                        ),
                        contrary=contrary,
                        rank=len(out) + 1,
                        elapsed_s=time.perf_counter() - clock,
                    )
                )
    return out


def run_baseline(agent_dir: Path, job_id: str) -> RunRecord:
    start = time.perf_counter()
    snap_bytes = (agent_dir / "snapshot.json").read_bytes()
    brief_bytes = (agent_dir / "briefing.json").read_bytes()
    snap = SnapshotIndex.model_validate_json(snap_bytes)
    questions = json.loads(brief_bytes)["questions"]
    kinds = {q["claim_kind"] for q in questions}
    drafts = _copy_leads(snap, start) if "derived_copy" in kinds else []
    labels = sorted({a.fields["account"] for a in snap.artifacts if "account" in a.fields})
    for label in labels if "handle_role" in kinds else []:
        drafts.append(
            LocalLeadDraft(
                draft_id=f"role-{len(drafts) + 1}",
                claim=LocalClaim(kind="handle_role", subjects=(label, "*")),
                disposition="unresolved",
                rank=len(drafts) + 1,
                elapsed_s=time.perf_counter() - start,
            )
        )
    for q in questions:
        if q["claim_kind"] in _HARBOUR_KINDS:
            continue
        drafts.append(
            LocalLeadDraft(
                draft_id=f"abstain-{len(drafts) + 1}",
                claim=LocalClaim(kind=q["claim_kind"], subjects=("*",) * len(q["subjects"])),
                disposition="unresolved",
                rank=len(drafts) + 1,
                elapsed_s=time.perf_counter() - start,
            )
        )
    drafts.append(
        LocalLeadDraft(
            draft_id=f"identity-{len(drafts) + 1}",
            claim=LocalClaim(kind="same_person", subjects=("*", "*")),
            disposition="unresolved",
            rank=len(drafts) + 1,
            elapsed_s=time.perf_counter() - start,
        )
    )
    return RunRecord(
        job_id=job_id,
        agent_kind=AGENT_KIND,
        access_mode="typed_api",
        variant_id=agent_dir.name,
        case_id=snap.case_id,
        drafts=tuple(drafts),
        costs=CostCounts(
            tool_calls=2,
            records_returned=len(snap.artifacts),
            bytes_returned=len(snap_bytes) + len(brief_bytes),
            tokens_in=0,
            tokens_out=0,
            wall_s=time.perf_counter() - start,
        ),
    )
