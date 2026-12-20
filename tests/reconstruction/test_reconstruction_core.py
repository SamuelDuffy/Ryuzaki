"""Phase 08 core: reconciliation rules on the frozen synthetic thread exports, and the held-out
acceptance invariants (zero false merges, zero fabricated events). Synthetic data only."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime

import pytest
from ryuzaki_core.ingest.importers import import_discord, import_telegram
from ryuzaki_core.ingest.projection import project_events
from ryuzaki_core.reconstruction import (
    ObservedMessage,
    Reconstruction,
    grounded_namespace,
    observed_messages,
    reconstruct,
)
from ryuzaki_core.schemas.reconstruction import ReconstructionDecision
from ryuzaki_eval.simulator.reconstruction import (
    CORRUPTION,
    FILES,
    ThreadTruth,
    build_thread,
    development_threads,
    evaluate,
    held_out_threads,
    reconstruct_thread,
    run,
)

CASE = "0" * 32
REV = "1" * 32


def observe(exports: Mapping[str, bytes], importer: str = "discord") -> list[ObservedMessage]:
    out: list[ObservedMessage] = []
    for fid, data in exports.items():
        parse = import_discord if importer == "discord" else import_telegram
        parsed = parse(data.decode(), source_id=fid)
        events = project_events(
            parsed,
            case_id=CASE,
            file_id=fid,
            file_sha256=hashlib.sha256(data).hexdigest(),
            importer=importer,
            revision=REV,
        )
        _, ns = grounded_namespace(importer, parsed)
        out += observed_messages(parsed, events, ns)
    return out


def run_thread(
    t: int, decisions: Sequence[ReconstructionDecision] = ()
) -> tuple[Reconstruction, dict[str, str], ThreadTruth]:
    rec, truth = reconstruct_thread(t, decisions)
    return rec, FILES, truth


def test_build_is_deterministic_and_held_out_is_disjoint() -> None:
    assert build_thread(3).exports == build_thread(3).exports
    dev, held = set(development_threads()), set(held_out_threads())
    assert dev and held and not dev & held
    for t in (0, 1):
        for data in build_thread(t).exports.values():
            text = data.decode()
            for token in ("altered", "truth", "source_index", "decoy"):
                assert token not in text


def test_rules_on_a_development_thread() -> None:
    rec, files, truth = run_thread(1)
    kinds = {r.kind for r in rec.records}
    assert {"single", "combined", "conflict"} <= kinds
    # A conflict keeps its occurrences, names the check that differs, and is never "combined".
    conflicts = [r for r in rec.records if r.kind == "conflict"]
    assert len(conflicts) == CORRUPTION.n_altered + CORRUPTION.n_time_shifted
    for r in conflicts:
        assert {o.ref.file_id for o in r.occurrences} == {"E1", "E2"}
        assert any(c.result == "differ" and c.name in ("payload", "time") for c in r.checks)
    # Reused id strings in E3 (another channel) never join E1/E2.
    assert all("E3" not in r.exhibits or r.exhibits == ("E3",) for r in rec.records)
    # The repeated content in E3 is an unresolved possible duplicate.
    assert any(
        "E3" in {x.file_id for x in p.refs} and p.status == "unresolved"
        for p in rec.possible_duplicates
    )
    # Every observation is in exactly one record; nothing else is.
    refs = [(o.ref.file_id, o.ref.row_index) for r in rec.records for o in r.occurrences]
    assert len(refs) == len(set(refs)) == rec.counts.n_observations
    assert [r.position for r in rec.records] == list(range(len(rec.records)))
    m = evaluate(rec.records, truth, files)
    assert m["false_merges"] == 0 and m["fabricated_events"] == 0


def test_shuffled_rows_give_order_conflicts_and_source_order_state() -> None:
    found = False
    for t in development_threads(12):
        rec, _, _ = run_thread(t)
        assert rec.source_order["E1"] == "chronological"
        found |= bool(rec.order_conflicts)
    assert found


def _dc(rows: list[dict[str, object]], channel: str | None = "c1") -> bytes:
    doc: dict[str, object] = {"messages": rows}
    if channel is not None:
        doc["channel"] = {"id": channel, "type": "GuildTextChat"}
    return json.dumps(doc).encode()


def _m(i: str, t: str | None, text: str, reply: str | None = None) -> dict[str, object]:
    row: dict[str, object] = {
        "id": i,
        "timestamp": t or "",
        "content": text,
        "author": {"id": "u1", "name": "acct", "isBot": False},
    }
    if reply:
        row["reference"] = {"messageId": reply}
    return row


def test_reply_across_exhibits_missing_target_and_bounds() -> None:
    e1 = _dc(
        [
            _m("1", "2026-01-01T10:00:00+00:00", "alpha"),
            _m("2", None, "beta"),
            _m("3", "2026-01-01T10:10:00+00:00", "gamma"),
        ]
    )
    e2 = _dc(
        [
            _m("3", "2026-01-01T10:10:00+00:00", "gamma"),
            _m("4", "2026-01-01T10:20:00+00:00", "delta", reply="1"),
            _m("5", "2026-01-01T10:30:00+00:00", "eps", reply="99"),
        ]
    )
    rec = reconstruct(observe({"E1": e1, "E2": e2}), (), {"E1": ("E1",), "E2": ("E1",)})
    by_id = {r.native_message_id: r for r in rec.records}
    assert by_id["3"].kind == "combined" and by_id["3"].exhibits == ("E1", "E2")
    assert by_id["3"].sources == ("E1",)  # ER09: E2 derives from E1, one source
    across = by_id["4"].reply
    assert across is not None and across.status == "resolved_across_exhibits"
    assert across.observation_class == "derived_measurement"
    assert across.target_record_id == by_id["1"].record_id and across.after_target is True
    assert {r.file_id for r in across.cited} == {"E1", "E2"}
    missing = by_id["5"].reply
    assert missing is not None and missing.status == "target_missing"
    assert missing.target_record_id is None and [r.file_id for r in missing.cited] == ["E2"]
    # No record is invented for the absent target "99".
    assert "99" not in by_id and rec.counts.n_records == 5
    beta = by_id["2"].time
    assert beta.status == "bounded" and beta.basis == "source_order"
    assert beta.earliest == datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    assert beta.latest == datetime(2026, 1, 1, 10, 10, tzinfo=UTC)
    assert [r.row_index for r in beta.cited] == [0, 2]
    assert [r.native_message_id for r in rec.records] == ["1", "2", "3", "4", "5"]
    assert rec.records[1].order_after_previous == "overlaps"
    assert rec.records[3].order_after_previous == "determined"


def test_bounds_withheld_when_the_export_is_not_in_time_order() -> None:
    e1 = _dc(
        [
            _m("1", "2026-01-01T10:20:00+00:00", "a"),
            _m("2", None, "b"),
            _m("3", "2026-01-01T10:00:00+00:00", "c"),
        ]
    )
    rec = reconstruct(observe({"E1": e1}), (), {})
    assert rec.source_order["E1"] == "not_chronological"
    t = next(r for r in rec.records if r.native_message_id == "2").time
    assert t.status == "unknown" and t.withheld == "no_chronological_source"


def test_same_id_twice_in_one_exhibit_is_a_conflict() -> None:
    e1 = _dc([_m("1", "2026-01-01T10:00:00+00:00", "a"), _m("1", "2026-01-01T10:00:00+00:00", "a")])
    (r,) = reconstruct(observe({"E1": e1}), (), {}).records
    assert r.kind == "conflict"
    assert {c.name: c.result for c in r.checks}["one_per_exhibit"] == "differ"


def test_no_channel_id_and_other_formats_join_nothing() -> None:
    rows = [_m("1", "2026-01-01T10:00:00+00:00", "a")]
    rec = reconstruct(observe({"E1": _dc(rows, None), "E2": _dc(rows, None)}), (), {})
    assert [r.kind for r in rec.records] == ["single", "single"]
    assert len(rec.possible_duplicates) == 1
    tg = json.dumps(
        {
            "id": 5,
            "type": "personal_chat",
            "messages": [
                {
                    "id": 1,
                    "type": "message",
                    "date": "2026-01-01T10:00:00",
                    "from": "a",
                    "from_id": "u",
                    "text": "x",
                }
            ],
        }
    ).encode()
    state = grounded_namespace("telegram", import_telegram(tg.decode(), source_id="E1"))
    assert state == ("format_not_supported", None)


def _decision(kind: str, refs: list[object], seq: int) -> ReconstructionDecision:
    return ReconstructionDecision.model_validate(
        {
            "decision_id": hashlib.sha256(str(seq).encode()).hexdigest()[:32],
            "kind": kind,
            "refs": refs,
            "basis": "examiner_knowledge",
            "declared_seq": seq,
            "state": "active",
        }
    )


def test_examiner_decisions_join_split_and_settle_duplicates() -> None:
    rec, _, _ = run_thread(1)
    conflict = next(r for r in rec.records if r.kind == "conflict")
    dup = next(p for p in rec.possible_duplicates if p.status == "unresolved")
    split = _decision("distinct_records", [o.ref.model_dump() for o in conflict.occurrences], 1)
    join = _decision("same_record", [r.model_dump() for r in dup.refs], 2)
    rec2, _, _ = run_thread(1, [split, join])
    parts = [
        r
        for r in rec2.records
        if {o.ref for o in r.occurrences} <= {o.ref for o in conflict.occurrences}
    ]
    assert len(parts) == 2 and all(r.kind == "examiner_split" for r in parts)
    assert all(r.observation_class == "examiner_assertion" and r.decision_ids for r in parts)
    joined = next(r for r in rec2.records if set(dup.refs) <= {o.ref for o in r.occurrences})
    assert joined.kind == "examiner_combined" and joined.decision_ids == (join.decision_id,)
    assert not any(set(p.refs) == set(dup.refs) for p in rec2.possible_duplicates)
    stale = join.model_copy(update={"state": "stale", "stale_reason": "source_deleted"})
    rec3, _, _ = run_thread(1, [stale])
    assert not any(r.kind.startswith("examiner") for r in rec3.records)
    dismiss = _decision("distinct_records", [r.model_dump() for r in dup.refs], 3)
    rec4, _, _ = run_thread(1, [dismiss])
    assert any(p.status == "examiner_distinct" for p in rec4.possible_duplicates)


@pytest.mark.parametrize("split", ["development", "held_out"])
def test_acceptance_invariants(split: str) -> None:
    threads = development_threads() if split == "development" else held_out_threads()
    pooled = run(threads)["pooled"]
    # Required by the predeclared rules: no false merge, no fabricated event, every
    # incompatible shared id exposed, every absent reply target left unresolved. The other
    # ratios are measured and reported by scripts/reconstruction_eval.py, not required here
    # (a bound assumes an export whose dated rows are in time order keeps its undated rows in
    # place, which a shuffled undated row breaks).
    assert pooled["false_merges"] == 0
    assert pooled["fabricated_events"] == 0
    for rule in ("conflicts_exposed", "unresolved_coverage"):
        assert pooled[rule]["denominator"] > 0
        assert pooled[rule]["numerator"] == pooled[rule]["denominator"]
