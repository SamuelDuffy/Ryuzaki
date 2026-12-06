"""W3-B: LLM zero-shot judge on the CC0 Riddell-Juola pairs of X8 (docs/notes/W3-B.md).

    uv run python scripts/w3b_llm_judge.py prepare                 # no network, no cost
    uv run --with anthropic python scripts/w3b_llm_judge.py submit --budget-usd 10
    uv run --with anthropic python scripts/w3b_llm_judge.py collect

`submit` refuses when the worst-case cost of the batch exceeds the budget. Request bodies (which
hold corpus text) stay in data/derived/w3b/ (gitignored); only scores and counts are committed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import sys
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from textstyle_eval.artifacts.compute import PREDICTION_COLUMNS, compute_all
from textstyle_eval.artifacts.io import sha256_file, write_checksums, write_json
from textstyle_eval.artifacts.verify import verify_run
from textstyle_eval.llm_comparator import (
    MODEL,
    PRICE_PER_MTOK,
    batch_params,
    cost_usd,
    parse_reply,
    worst_case_usd,
)
from textstyle_eval.runner.run import _build_dataset

ROOT = Path(__file__).resolve().parents[1]
X8 = ROOT / "artifacts/runs/x8_rj_adversarial-392e7e97-ef5ba6b8"
DATASET = ROOT / "packages/eval/textstyle_eval/datasets/configs/rj_adversarial.yaml"
WORK = ROOT / "data/derived/w3b"
K, Q, NEG_PER_AUTHOR, SEED = 25, 20, 6, 0
COMPARATOR = "L1"


def select(pred: pd.DataFrame) -> list[str]:
    """All positives of the k25/q20 setting, and up to 6 negatives per known author spread
    round-robin over the three essay tasks (seed 0)."""
    cell = pred[
        (pred.comparator == "E2") & (pred.messages_per_side == K) & (pred.questioned_size == Q)
    ]
    ids = cell[cell.label == 1].pair_id.tolist()
    rng = np.random.default_rng(SEED)
    for _, grp in cell[cell.label == 0].groupby("author_a", sort=True):
        by_task = [
            list(rng.permutation(g.pair_id.to_numpy()))
            for _, g in grp.groupby("stratum", sort=True)
        ]
        picked: list[str] = []
        while len(picked) < NEG_PER_AUTHOR and any(by_task):
            for lst in by_task:
                if lst and len(picked) < NEG_PER_AUTHOR:
                    picked.append(str(lst.pop()))
        ids += picked
    return ids


def prepare() -> None:
    pred = pd.read_parquet(X8 / "predictions.parquet")
    manifest = json.loads((X8 / "manifest.json").read_text())
    _, built = _build_dataset(DATASET, ROOT)
    if built.pair_manifest.manifest_hash != manifest["pair_manifest_hash"]:
        sys.exit("pair manifest differs from the X8 run: stop")
    ids = select(pred)
    recs = {p.pair_id: p for p in built.pair_manifest.pairs}
    text = {m.message_id: m.text for m in built.messages}
    WORK.mkdir(parents=True, exist_ok=True)
    n_chars = 0
    custom = {}
    with (WORK / "requests.jsonl").open("w", encoding="utf-8") as f:
        for i, pid in enumerate(ids):
            r = recs[pid]
            a = [text[m] for m in r.message_ids_a]
            b = [text[m] for m in r.message_ids_b]
            n_chars += sum(map(len, a)) + sum(map(len, b))
            cid = f"p{i:04d}"
            custom[cid] = pid
            f.write(json.dumps({"custom_id": cid, "params": batch_params(a, b)}) + "\n")
    sel = {
        "x8_run": X8.name,
        "pair_manifest_hash": manifest["pair_manifest_hash"],
        "custom_ids": custom,
        "n_chars": n_chars,
        "worst_case_usd": round(worst_case_usd(n_chars, len(ids)), 2),
    }
    (WORK / "selection.json").write_text(json.dumps(sel, indent=1))
    labels = pred[(pred.comparator == "E2") & pred.pair_id.isin(ids)].label
    print(
        f"{len(ids)} pairs ({int(labels.sum())} positives), {n_chars} characters; "
        f"worst-case ${sel['worst_case_usd']}"
    )


def submit(budget: float) -> None:
    import anthropic  # type: ignore[import-not-found, unused-ignore]

    sel = json.loads((WORK / "selection.json").read_text())
    if sel["worst_case_usd"] > budget:
        sys.exit(f"worst case ${sel['worst_case_usd']} exceeds the budget ${budget}: not sent")
    if (WORK / "batch.json").exists():
        sys.exit("a batch was already submitted (data/derived/w3b/batch.json): not sent again")
    reqs = [json.loads(line) for line in (WORK / "requests.jsonl").open(encoding="utf-8")]
    batch = anthropic.Anthropic().messages.batches.create(requests=reqs)
    (WORK / "batch.json").write_text(
        json.dumps({"batch_id": batch.id, "submitted_at": datetime.now(UTC).isoformat()})
    )
    print(f"submitted {len(reqs)} requests as {batch.id}; worst case ${sel['worst_case_usd']}")


def collect() -> None:
    import anthropic  # type: ignore[import-not-found, unused-ignore]

    client = anthropic.Anthropic()
    sel = json.loads((WORK / "selection.json").read_text())
    info = json.loads((WORK / "batch.json").read_text())
    batch = client.messages.batches.retrieve(info["batch_id"])
    if batch.processing_status != "ended":
        sys.exit(f"batch {batch.id} is {batch.processing_status}; try later")
    score: dict[str, float | None] = {}
    status: dict[str, int] = defaultdict(int)
    tok_in = tok_out = 0
    for res in client.messages.batches.results(batch.id):
        pid = sel["custom_ids"][res.custom_id]
        if res.result.type != "succeeded":
            score[pid] = None
            status[res.result.type] += 1
            continue
        msg = res.result.message
        tok_in += msg.usage.input_tokens
        tok_out += msg.usage.output_tokens
        txt = next((b.text for b in msg.content if b.type == "text"), None)
        s, st = parse_reply(msg.stop_reason, txt)
        score[pid] = s
        status[st] += 1
    write_run(score, dict(status), tok_in, tok_out, batch, info)


def write_run(
    score: dict[str, float | None],
    status: dict[str, int],
    tok_in: int,
    tok_out: int,
    batch: Any,
    info: dict[str, Any],
) -> None:
    x8 = json.loads((X8 / "manifest.json").read_text())
    base = pd.read_parquet(X8 / "predictions.parquet")
    rows = base[(base.comparator == "E2") & base.pair_id.isin(score)].copy()
    rows["comparator"] = COMPARATOR
    rows["raw_score"] = rows.pair_id.map(score)
    rows["score"] = rows["raw_score"]
    rows["score_semantics"] = "uncalibrated_similarity"
    rows = rows[list(PREDICTION_COLUMNS)].sort_values("pair_id").reset_index(drop=True)
    tag = hashlib.sha256(json.dumps(sorted(score)).encode()).hexdigest()[:8]
    run_id = f"w3b_llm_rj-{tag}-{x8['pair_manifest_hash'][:8]}"
    run_dir = ROOT / "artifacts/runs" / run_id
    run_dir.mkdir(parents=True)
    rows.to_parquet(run_dir / "predictions.parquet", index=False)
    metrics, curves, slices = compute_all(
        rows,
        max_fprs=[0.05, 0.01],
        n_resamples=1000,
        seed=0,
        ci_level=0.95,
        source_hash=sha256_file(run_dir / "predictions.parquet"),
    )
    header = {"artifact_schema_version": "1", "run_id": run_id}
    primary = json.loads((X8 / "metrics.json").read_text())["primary"]
    write_json(run_dir / "metrics.json", {**header, "primary": primary, "records": metrics})
    write_json(run_dir / "curves.json", {**header, "curves": curves})
    write_json(run_dir / "slices.json", {**header, "slices": slices})
    usd = cost_usd(tok_in, tok_out)
    ended = getattr(batch, "ended_at", None)
    write_json(
        run_dir / "timings.json",
        {
            **header,
            "timings": {
                COMPARATOR: {
                    "n_pairs": len(score),
                    "submitted_at": info["submitted_at"],
                    "ended_at": ended.isoformat() if ended else None,
                    "procedure": "Message Batches API turnaround for the whole batch",
                }
            },
            "llm": {
                "model": MODEL,
                "price_per_mtok_usd": PRICE_PER_MTOK,
                "input_tokens": tok_in,
                "output_tokens": tok_out,
                "cost_usd": round(usd, 4),
                "status_counts": status,
                "batch_id": batch.id,
            },
        },
    )
    write_json(
        run_dir / "config.json",
        {
            "run_name": "w3b_llm_rj",
            "run_category": "EXPLORE",
            "eval_split": "val",
            "comparators": [{"id": COMPARATOR, "kind": "llm_judge", "params": {"model": MODEL}}],
            "selection": {"k": K, "q": Q, "neg_per_author": NEG_PER_AUTHOR, "seed": SEED},
        },
    )
    manifest = {
        **x8,
        "run_id": run_id,
        "experiment_id": "w3b_llm_rj",
        "hypothesis_id": "W3-B",
        "run_category": "EXPLORE",
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "python_version": platform.python_version(),
        "encoder_revision_and_weight_hash": {COMPARATOR: MODEL},
        "positive_prevalence": float(rows.label.mean()),
        "inference_timing_procedure": "Message Batches API turnaround",
    }
    write_json(run_dir / "manifest.json", manifest)
    authors = set(rows.author_a) | set(rows.author_b)
    write_json(
        run_dir / "eval_population.json",
        {**header, "split": "val", "n_pairs": len(rows), "n_distinct_authors": len(authors)},
    )
    write_checksums(run_dir)
    for p in verify_run(run_dir):
        print("VERIFY:", p)
    print(f"{run_id}: {status}; {tok_in} in / {tok_out} out tokens; ${usd:.2f}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("step", choices=["prepare", "submit", "collect"])
    ap.add_argument("--budget-usd", type=float, default=10.0)
    a = ap.parse_args()
    {"prepare": prepare, "collect": collect}.get(a.step, lambda: submit(a.budget_usd))()


if __name__ == "__main__":
    main()
