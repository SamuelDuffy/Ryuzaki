"""Phase 04 style change: seeded SYNTHETIC smoke run of the scan mechanics and the offline
protocol (no dataset, no message text written anywhere).

    uv run python scripts/style_change_smoke.py --seed 4 --writers 100
    # -> artifacts/runs/style_change_smoke-<hash8>/report.json

Synthetic writers draw 16-token messages from one of two deterministic profiles
(scripts/make_harbour_stream.py). Writers are split dev/calibration/evaluation BEFORE any
history is built (dev is reserved: family weights and coverage minimums are set a priori).
Stable histories keep one writer's profile (some change topic or schedule: measured confound
strata). Switch histories splice two writers with different profiles at a seeded window,
length- and topic-matched by construction. The null and the localization margin are fitted on
calibration histories only and applied unchanged to evaluation histories.

What this run can show: that the mechanics work (deterministic replay, the reference fit is
unchanged by scan controls, time changes that keep the order leave the text scores unchanged,
a stale snapshot blocks replay, nothing enters a comparison report) and how recoverable a
synthetic profile switch is. It cannot support a case-facing claim: the positives are synthetic
and the writers share two profiles, so the case-facing claim stays off whatever the numbers.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import random
import subprocess
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any

from textstyle_core.features import REGISTRY_VERSION
from textstyle_core.schemas import AccountRef, EvidenceEvent, MessageRef, TextEligibility, Timestamp
from textstyle_core.schemas.style_change import (
    StyleChangeConfig,
    StyleChangeNull,
    StyleChangePayload,
    StyleChangeSelection,
)
from textstyle_core.style_change import STYLE_CHANGE_REVISION, config_sha256, scan
from textstyle_core.windows import TOKENIZER_NAME
from textstyle_eval.style_change import ScannedHistory, evaluate, fit_margin, fit_null

ROOT = Path(__file__).resolve().parents[1]
N_MESSAGES = 192
REF_MESSAGES = 64
PER_WINDOW = 8  # 16-token messages, 128-token windows
T0 = datetime(2026, 1, 5, 6, 0, tzinfo=UTC)
STEP = timedelta(minutes=47)
CASE, SHA, REV = "c" * 32, "f" * 64, "e" * 32


def _generator() -> ModuleType:
    script = ROOT / "scripts" / "make_harbour_stream.py"
    spec = importlib.util.spec_from_file_location("make_harbour_stream", script)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


GEN = _generator()


def _acct(hid: str) -> str:
    return hashlib.sha256(hid.encode()).hexdigest()[:32]


def _items(hid: str, texts: list[str], times: list[datetime]) -> list[tuple[EvidenceEvent, str]]:
    acct = AccountRef(account_ref=_acct(hid), namespace_kind="exhibit", namespace="exhibit:E1")
    return [
        (
            EvidenceEvent(
                ref=MessageRef(
                    case_id=CASE, file_id="E1", file_sha256=SHA, parse_revision=REV, row_index=i
                ),
                importer="synthetic",
                evidence_kind="chat_message",
                account=acct,
                account_label="synthetic",
                timestamp=Timestamp(utc=t, status="explicit"),
                text=TextEligibility(eligible=True),
            ),
            text,
        )
        for i, (text, t) in enumerate(zip(texts, times, strict=True))
    ]


def _selection(hid: str, times: list[datetime]) -> StyleChangeSelection:
    return StyleChangeSelection(
        account_ref=_acct(hid),
        file_id="E1",
        start_utc=times[0],
        reference_end_utc=times[REF_MESSAGES],
        end_utc=times[-1] + timedelta(hours=1),
    )


def _scan(
    hid: str, texts: list[str], times: list[datetime], null: StyleChangeNull | None
) -> StyleChangePayload:
    return scan(
        _items(hid, texts, times),
        _selection(hid, times),
        importer="synthetic",
        file_sha256=SHA,
        parse_revision=REV,
        config=StyleChangeConfig(),
        null=null,
    )


def _texts(profile: str, base: int, topic_at: int | None = None) -> list[str]:
    return [
        GEN.profile_message(
            profile, base + i, "office" if topic_at is not None and i >= topic_at else "harbour"
        )
        for i in range(N_MESSAGES)
    ]


def _times(offset_h: int, schedule_at: int | None = None) -> list[datetime]:
    return [
        T0
        + timedelta(hours=offset_h)
        + i * STEP
        + (timedelta(hours=11) if schedule_at is not None and i >= schedule_at else timedelta(0))
        for i in range(N_MESSAGES)
    ]


Spec = dict[str, Any]


def _cohort(writers: list[tuple[str, str, int]], rng: random.Random, split: str) -> list[Spec]:
    """Stable histories (one per writer) and switch histories (A writer -> B writer)."""
    specs: list[Spec] = []
    for wid, profile, base in writers:
        r = rng.random()
        topic_at = rng.randrange(80, 170) if r < 0.4 else None
        schedule_at = rng.randrange(80, 170) if 0.4 <= r < 0.6 else None
        strata = ("topic_change",) if topic_at else ("schedule_change",) if schedule_at else ()
        specs.append(
            {
                "id": f"{split}-stable-{wid}",
                "authors": (wid,),
                "texts": _texts(profile, base, topic_at),
                "times": _times(rng.randrange(0, 24), schedule_at),
                "true": None,
                "strata": strata,
            }
        )
    a = [w for w in writers if w[1] == "A"]
    b = [w for w in writers if w[1] == "B"]
    for (wa, _, ba), (wb, _, bb) in zip(a, b, strict=False):
        first, second = (ba, "A"), (bb, "B")
        if rng.random() < 0.5:
            first, second = (bb, "B"), (ba, "A")
        boundary = rng.randrange(10, 21)
        cut = boundary * PER_WINDOW
        t1 = _texts(first[1], first[0] + 50_000)
        t2 = _texts(second[1], second[0] + 50_000)
        specs.append(
            {
                "id": f"{split}-switch-{wa}-{wb}",
                "authors": (wa, wb),
                "texts": t1[:cut] + t2[cut:],
                "times": _times(rng.randrange(0, 24)),
                "true": boundary,
                "strata": ("length_matched", "topic_matched"),
            }
        )
    return specs


def _scanned(specs: list[Spec], null: StyleChangeNull | None) -> list[ScannedHistory]:
    return [
        ScannedHistory(
            history_id=s["id"],
            authors=s["authors"],
            true_boundary=s["true"],
            strata=s["strata"],
            payload=_scan(s["id"], s["texts"], s["times"], null),
        )
        for s in specs
    ]


def _digest(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def _mechanics(eval_specs: list[Spec], null: StyleChangeNull | None) -> dict[str, Any]:
    """Executed checks: replay determinism, reference fit unchanged by scan controls, and text
    scores unchanged under order-preserving time changes."""
    replay_same = 0
    ref_same = 0
    times_same = 0
    rng = random.Random(1)
    for s in eval_specs:
        a = _scan(s["id"], s["texts"], s["times"], null)
        b = _scan(s["id"], s["texts"], s["times"], null)
        replay_same += a.model_dump(mode="json") == b.model_dump(mode="json")
        other = s["texts"][:REF_MESSAGES] + _texts("B", 900_000)[REF_MESSAGES:]
        c = _scan(s["id"], other, s["times"], null)
        ref_same += [w for w in a.windows if w.role == "reference"] == [
            w for w in c.windows if w.role == "reference"
        ]
        steps = [timedelta(minutes=rng.randint(1, 600)) for _ in range(N_MESSAGES)]
        moved = [T0 + sum(steps[: i + 1], timedelta(0)) for i in range(N_MESSAGES)]
        d = _scan(s["id"], s["texts"], moved, null)
        times_same += [x.statistic for x in a.boundaries] == [x.statistic for x in d.boundaries]
    n = len(eval_specs)
    return {
        "n_histories": n,
        "replay_identical": replay_same,
        "reference_fit_unchanged_by_scan_controls": ref_same,
        "text_scores_unchanged_by_order_preserving_times": times_same,
        "all_passed": replay_same == ref_same == times_same == n,
        **_api_checks(),
    }


def _api_checks() -> dict[str, Any]:
    """Through the case route on the Harbour stream fixture: replay, stale snapshot, report."""
    from fastapi.testclient import TestClient
    from textstyle_api.app import create_app
    from textstyle_api.settings import Settings

    fixture = ROOT / "tests" / "fixtures" / "synthetic_only" / "harbour_stream"
    exp = json.loads((fixture / "expected.json").read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory() as d:
        c = TestClient(create_app(settings=Settings(cases_dir=Path(d))))
        case_id = c.post("/v1/cases", json={"name": "smoke"}).json()["case_id"]
        name = exp["exhibit"]["filename"]
        files = {"file": (name, (fixture / name).read_bytes(), "application/json")}
        c.post(f"/v1/cases/{case_id}/files", files=files, data={"file_id": "E3"})
        events = c.get(f"/v1/cases/{case_id}/evidence/events", params={"limit": 200}).json()
        acct = next(
            e["account"]["account_ref"]
            for e in events["events"]
            if e["account_label"] == exp["account_label"]
        )
        q = {
            "account_ref": acct,
            "start": exp["start"],
            "reference_end": exp["reference_end"],
            "end": exp["end"],
        }
        url = f"/v1/cases/{case_id}/style-change"
        first = c.get(url, params=q).json()["result"]
        second = c.get(url, params=q | {"snapshot_id": first["snapshot_id"]}).json()["result"]
        files2 = {"file": ("again.json", (fixture / name).read_bytes(), "application/json")}
        c.post(f"/v1/cases/{case_id}/files", files=files2, data={"file_id": "E4"})
        stale = c.get(url, params=q | {"snapshot_id": first["snapshot_id"]})
        loc = first["payload"]["localization"]
        shift = exp["shift_boundary"]
    return {
        "api_replay_same_result_id": first["result_id"] == second["result_id"],
        "api_stale_snapshot_blocked": stale.status_code == 409
        and stale.json()["code"] == "snapshot_changed",
        "fixture_shift_boundary": shift,
        "fixture_peak_boundary": loc["peak_boundary"] if loc else None,
        "fixture_region": [loc["region_first"], loc["region_last"]] if loc else None,
        "fixture_claim_enabled": first["payload"]["claim_enabled"],
        "fixture_outcome": first["payload"]["outcome"],
        "fixture_abstentions": first["payload"]["abstentions"],
    }


def _git(*args: str) -> str | None:
    try:
        out = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=4)
    ap.add_argument("--writers", type=int, default=100)
    ap.add_argument("--bootstrap", type=int, default=1000)
    ap.add_argument("--out", type=Path, default=ROOT / "artifacts" / "runs")
    args = ap.parse_args()

    cfg = StyleChangeConfig()
    rng = random.Random(args.seed)
    writers = [
        (f"synthetic_writer_{i:03d}", "A" if i % 2 == 0 else "B", i * 10_000)
        for i in range(args.writers)
    ]
    order = writers[:]
    rng.shuffle(order)
    n_dev = args.writers // 5
    n_cal = (args.writers - n_dev) // 2
    split = {
        "dev": sorted(order[:n_dev]),
        "calibration": sorted(order[n_dev : n_dev + n_cal]),
        "evaluation": sorted(order[n_dev + n_cal :]),
    }
    authors = {k: [w[0] for w in v] for k, v in split.items()}
    assert not (set(authors["calibration"]) & set(authors["evaluation"]))
    split_hashes = {k: _digest(v) for k, v in authors.items()}
    cal_specs = _cohort(split["calibration"], random.Random(args.seed + 1), "cal")
    eval_specs = _cohort(split["evaluation"], random.Random(args.seed + 2), "eval")

    gen_sha = hashlib.sha256((ROOT / "scripts" / "make_harbour_stream.py").read_bytes()).hexdigest()
    run_key = _digest([args.seed, args.writers, args.bootstrap, config_sha256(cfg), gen_sha])[:8]
    run_id = f"style_change_smoke-{run_key}"

    cal_scanned = _scanned(cal_specs, None)
    stable_cal = [h for h in cal_scanned if h.true_boundary is None]
    switch_cal = [h for h in cal_scanned if h.true_boundary is not None]
    margin = fit_margin(switch_cal)
    population = (
        f"synthetic stable profile histories, calibration split of {run_id} "
        f"({len(stable_cal)} histories)"
    )
    null = fit_null(
        stable_cal, run_id=run_id, population=population, config=cfg, margin_windows=margin
    )
    eval_scanned = _scanned(eval_specs, null)
    metrics = evaluate(
        [h for h in eval_scanned if h.true_boundary is None],
        [h for h in eval_scanned if h.true_boundary is not None],
        n_resamples=args.bootstrap,
        seed=args.seed,
    )
    mechanics = _mechanics(eval_specs, null)

    report = {
        "artifact_schema_version": "1",
        "kind": "style_change_smoke",
        "run_id": run_id,
        "synthetic_only": True,
        "generated_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "command": f"uv run python scripts/style_change_smoke.py --seed {args.seed} "
        f"--writers {args.writers} --bootstrap {args.bootstrap}",
        "rights": "synthetic deterministic profiles (scripts/make_harbour_stream.py); "
        "no dataset or case material",
        "protocol": {
            "splits": "writers split dev/calibration/evaluation before any history is built; "
            "dev reserved (family weights and coverage minimums set a priori, not fitted)",
            "stable_histories": "one per writer, one profile; strata topic_change (40%), "
            "schedule_change (20%), none",
            "switch_histories": "calibration/evaluation A-profile writer paired with a "
            "B-profile writer of the same split; switch at a seeded boundary in [10, 20]; "
            "length- and topic-matched by construction",
            "null": "nearest-rank 95th percentile of stable calibration whole-series maxima "
            "per length band",
            "margin": "smallest margin holding >= 90% of localized calibration switches",
            "messages_per_history": N_MESSAGES,
            "reference_messages": REF_MESSAGES,
        },
        "versions": {
            "style_change_revision": STYLE_CHANGE_REVISION,
            "config_sha256": config_sha256(cfg),
            "feature_registry": REGISTRY_VERSION,
            "tokenizer": TOKENIZER_NAME,
            "generator_sha256": gen_sha,
            "git_sha": _git("rev-parse", "HEAD"),
            "dirty_tree": bool(_git("status", "--porcelain", "--", ".", ":(exclude)artifacts")),
            "python": sys.version.split()[0],
        },
        "seed": args.seed,
        "split_hashes": split_hashes,
        "counts": {
            "n_writers": {k: len(v) for k, v in authors.items()},
            "calibration": {
                "n_stable_histories": len(stable_cal),
                "n_switch_histories": len(switch_cal),
                "n_authors": len(authors["calibration"]),
            },
            "evaluation": {
                "n_stable_histories": sum(h.true_boundary is None for h in eval_scanned),
                "n_switch_histories": sum(h.true_boundary is not None for h in eval_scanned),
                "n_authors": len(authors["evaluation"]),
            },
        },
        "calibration": None
        if null is None
        else {
            "strata": [
                {
                    "length_band": s.length_band,
                    "n_histories": s.n_histories,
                    "n_authors": s.n_authors,
                    "cutoff": s.cutoff,
                    "eligible_boundaries": [s.min_eligible_boundaries, s.max_eligible_boundaries],
                }
                for s in null.strata
            ],
            "localization_margin_windows": null.localization_margin_windows,
        },
        "evaluation_metrics": metrics,
        "mechanics": mechanics,
        "case_facing_claim": False,
        "case_facing_claim_reason": "synthetic recoverability only: positives are synthetic "
        "profile switches between two shared profiles, with no independently sourced "
        "case-like positives; the release gate cannot be met by this run",
    }
    out = args.out / run_id
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.json").write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    print(out / "report.json")


if __name__ == "__main__":
    main()
