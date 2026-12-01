"""Community slices: are same-community different-author pairs harder? (backlog
community-homogeneity step 1; plan: experiments/notes/community-slices.md).

Analysis of EXISTING validation-split predictions only. Nothing is fitted: the 5%-FPR threshold
is the run's own oracle threshold on its val pairs. Runs whose eval_split is not "val" are
refused. Message text is never read into the report: ASF message lists come from the adapter's
parse cache (only the Message-ID, index and thread fields are used).

    uv run python scripts/community_slices.py \
        --runs-root /path/to/artifacts/runs --data-root /path/to/data
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from textstyle_core.schemas.provenance import MetricRecord
from textstyle_eval.artifacts.io import write_json
from textstyle_eval.metrics import (
    PairSet,
    author_grouped_bootstrap,
    roc_auc,
    select_threshold_at_fpr,
    tpr_at_fpr,
)
from textstyle_eval.metrics._pairs import make_record

MAX_FPR = 0.05
MIN_NEG_AUTHORS = 20
MIN_NEG_PAIRS = 20
N_RESAMPLES = 1000
SEED = 0
SAME = "same_community"
OTHER_SAME_TOPIC = "other_community_same_topic"
OTHER_OTHER_TOPIC = "other_community_other_topic"
MIXED = "mixed"
CELLS = (SAME, OTHER_SAME_TOPIC, OTHER_OTHER_TOPIC, MIXED)
CONTRASTS = ((SAME, OTHER_SAME_TOPIC), (SAME, OTHER_OTHER_TOPIC))
SEMANTICS = "uncalibrated similarity (raw score, distances negated)"


class RefusedRunError(RuntimeError):
    """The run is not a validation-split run (test/sealed data must not be analysed here)."""


@dataclass(frozen=True)
class DatasetSpec:
    name: str
    runs: tuple[str, ...]
    pair_manifest: str  # relative to data root
    community_unit: str
    topic_unit: str
    conflated: bool


SPECS = (
    DatasetSpec(
        "asf_mailing_lists",
        ("w6_asf_val-6e34fec6-fda8d9ec",),
        "derived/asf_mailing_lists/seed-13/pair_manifest.json",
        "mailing list (dev@P vs user@P)",
        "project P",
        conflated=False,
    ),
    DatasetSpec(
        "convokit_subreddit",
        ("r0_val_neural-1c1fdcc1-a64970ba", "r0_val_baselines-9408a591-a64970ba"),
        "derived/convokit_subreddit/seed-13/pair_manifest.json",
        "subreddit",
        "subreddit",
        conflated=True,
    ),
)
NOT_SEPARABLE = {
    "ubuntu_irc": "single channel (#ubuntu): every pair is same-community, nothing to contrast",
    "enron_email": "single organisation; the adapter carries no sub-community label",
    "nus_sms_corpus": "no community or topic metadata in the adapter",
}


# ---------- run guard ----------
def check_validation_run(run_dir: Path, predictions: pd.DataFrame | None = None) -> dict[str, Any]:
    """Return the run config; raise RefusedRunError unless it evaluates the val split only."""
    cfg_path = run_dir / "config.json"
    if not cfg_path.exists():
        raise RefusedRunError(f"{run_dir.name}: no config.json, eval split unknown")
    cfg: dict[str, Any] = json.loads(cfg_path.read_text())
    if cfg.get("eval_split") != "val":
        raise RefusedRunError(f"{run_dir.name}: eval_split={cfg.get('eval_split')!r}, not 'val'")
    if predictions is not None and set(predictions["split"].unique()) != {"val"}:
        raise RefusedRunError(f"{run_dir.name}: predictions contain non-val pairs")
    return cfg


# ---------- community / topic per side ----------
def asf_message_lists(parsed_dir: Path) -> dict[str, tuple[str, str | None]]:
    """message_id -> (list name, hashed thread id), re-derived the way the ASF adapter hashes.

    Only the Message-ID, index and thread fields of the parse cache are read; texts are not kept.
    """
    out: dict[str, tuple[str, str | None]] = {}
    for f in sorted(parsed_dir.glob("*@*.jsonl.gz")):
        lst = f.name.rsplit("-", 1)[0]  # <list@domain>-<cache key>.jsonl.gz
        with gzip.open(f, "rt", encoding="utf-8") as fh:
            fh.readline()  # header
            for line in fh:
                r = json.loads(line)
                key = f"{lst}:{r['mid'] or r['index']}"
                mid = "asf:" + hashlib.sha256(key.encode()).hexdigest()[:16]
                conv = (
                    None
                    if r["conv"] is None
                    else "asf:" + hashlib.sha256(r["conv"].encode()).hexdigest()[:16]
                )
                out[mid] = (lst, conv)
    return out


def asf_project(list_name: str) -> str:
    return list_name.split("@", 1)[1].split(".")[0]


def classify(
    comm_a: frozenset[str], comm_b: frozenset[str], topic_a: frozenset[str], topic_b: frozenset[str]
) -> str:
    """Negative-pair cell from the communities and topics of each side's messages."""
    if len(comm_a) == 1 and comm_a == comm_b:
        return SAME
    if comm_a and comm_b and comm_a.isdisjoint(comm_b):
        if len(topic_a) == 1 and topic_a == topic_b:
            return OTHER_SAME_TOPIC
        if topic_a and topic_b and topic_a.isdisjoint(topic_b):
            return OTHER_OTHER_TOPIC
    return MIXED


def cells_from_manifest(
    pairs: Iterable[Mapping[str, Any]],
    community_of: Callable[[str], str | None],
    topic_of: Callable[[str], str | None],
    thread_of: Callable[[str], str | None] | None = None,
) -> pd.DataFrame:
    """One row per val negative pair: pair_id, cell, shared_thread. Unknown messages -> mixed."""
    rows = []
    for p in pairs:
        if p["split"] != "val" or p["label"] != 0:
            continue
        sides = []
        for ids in (p["message_ids_a"], p["message_ids_b"]):
            comms = [community_of(m) for m in ids]
            topics = [topic_of(m) for m in ids]
            known = None not in comms and None not in topics
            sides.append(
                (
                    frozenset(c for c in comms if c is not None) if known else frozenset(),
                    frozenset(t for t in topics if t is not None) if known else frozenset(),
                )
            )
        (ca, ta), (cb, tb) = sides
        shared = False
        if thread_of is not None:
            th_a = {thread_of(m) for m in p["message_ids_a"]} - {None}
            th_b = {thread_of(m) for m in p["message_ids_b"]} - {None}
            shared = bool(th_a & th_b)
        rows.append(
            {"pair_id": p["pair_id"], "cell": classify(ca, cb, ta, tb), "shared_thread": shared}
        )
    return pd.DataFrame(rows, columns=["pair_id", "cell", "shared_thread"])


# ---------- metrics ----------
def oriented_scores(df: pd.DataFrame) -> pd.Series:
    """Raw score with higher = more similar; distances are negated."""
    dist = df["score_semantics"].astype(str).str.contains("distance")
    return df["raw_score"].where(~dist, -df["raw_score"])


def _pairset(df: pd.DataFrame, slice_name: str) -> PairSet:
    return PairSet.from_arrays(
        df["s"].to_numpy(),
        df["label"].to_numpy(),
        df["author_a"].to_numpy(),
        df["author_b"].to_numpy(),
        score_semantics=SEMANTICS,
        slice=slice_name,
        pair_ids=df["group"].to_numpy(),
    )


def _rec(rec: MetricRecord) -> dict[str, Any]:
    return {
        "value": rec.value,
        "ci95": None if rec.ci_lower is None else [rec.ci_lower, rec.ci_upper],
        "status": rec.result_status,
        "n_pairs": rec.n_pairs,
        "n_authors": rec.n_authors,
        "warnings": rec.warnings,
    }


def _sub(ps: PairSet, groups: tuple[str, ...]) -> PairSet:
    assert ps.pair_ids is not None
    return ps.take(np.flatnonzero(np.isin(ps.pair_ids, groups)))


def _fpr(ps: PairSet, threshold: float) -> float | None:
    neg = ps.scores[~ps.labels]
    return float(np.mean(neg >= threshold)) if neg.size else None


def _metric_fns(threshold: float) -> dict[str, Callable[[PairSet], MetricRecord]]:
    def auc(ps: PairSet) -> MetricRecord:
        return roc_auc(ps)

    def tpr(ps: PairSet) -> MetricRecord:
        return tpr_at_fpr(ps, MAX_FPR)

    def fpr(ps: PairSet) -> MetricRecord:
        n_neg = ps.n_neg
        return make_record(
            ps,
            metric_id="fpr_at_val_threshold",
            human_title=f"FPR at the validation {MAX_FPR:g}-FPR threshold",
            direction="lower_is_better",
            defined_at="community_slices.fpr",
            value=_fpr(ps, threshold),
            problems=[] if n_neg else ["no negatives"],
            threshold_source="val oracle threshold over all negatives of the setting",
        )

    return {"auc": auc, "tpr_at_fpr_0p05": tpr, "fpr_at_val_threshold": fpr}


def cell_sufficiency(neg: pd.DataFrame) -> list[str]:
    problems = []
    n_auth = len(set(neg["author_a"]) | set(neg["author_b"]))
    if n_auth < MIN_NEG_AUTHORS:
        problems.append(f"negative authors {n_auth} < {MIN_NEG_AUTHORS}")
    if len(neg) < MIN_NEG_PAIRS:
        problems.append(f"negative pairs {len(neg)} < {MIN_NEG_PAIRS}")
    return problems


def analyse_setting(
    df: pd.DataFrame, *, n_resamples: int = N_RESAMPLES, seed: int = SEED
) -> dict[str, Any]:
    """df: one comparator x window setting; columns s, label, author_a, author_b, cell
    (negatives; NaN for positives). Returns per-cell metrics and contrasts."""
    df = df.assign(group=np.where(df["label"] == 1, "pos", df["cell"].fillna(MIXED)))
    pos = df[df["label"] == 1]
    full = _pairset(df, "all")
    sel = select_threshold_at_fpr(full, MAX_FPR)
    out: dict[str, Any] = {
        "n_pairs": len(df),
        "n_distinct_authors": full.n_authors,
        "n_positive_pairs": len(pos),
        "n_positive_authors": len(set(pos["author_a"])),
        "val_threshold": None,
        "cells": {},
        "contrasts": {},
    }
    if sel is None:
        out["val_threshold_status"] = "insufficient"
        return out
    out["val_threshold"] = {
        "threshold": sel.threshold,
        "achieved_fpr_all_negatives": sel.achieved_fpr,
        "achieved_tpr": sel.achieved_tpr,
        "selection": "most permissive threshold with FPR <= 0.05 over all val negatives of this "
        "setting (the run's oracle threshold; nothing new fitted)",
    }
    fns = _metric_fns(sel.threshold)
    suff: dict[str, list[str]] = {}
    for cell in CELLS:
        neg = df[df["group"] == cell]
        problems = cell_sufficiency(neg)
        suff[cell] = problems
        entry: dict[str, Any] = {
            "n_negative_pairs": len(neg),
            "n_negative_authors": len(set(neg["author_a"]) | set(neg["author_b"])),
            "n_negative_pairs_sharing_a_thread": None
            if neg["shared_thread"].isna().all()
            else int(neg["shared_thread"].fillna(False).astype(bool).sum()),
        }
        if problems or cell == MIXED:
            entry["status"] = "insufficient" if problems else "not_contrasted"
            entry["why"] = problems or ["mixed windows are counted, not analysed"]
            out["cells"][cell] = entry
            continue
        ps = _sub(full, ("pos", cell))
        for name, fn in fns.items():
            entry[name] = _rec(author_grouped_bootstrap(ps, fn, n_resamples=n_resamples, seed=seed))
        entry["status"] = "ok"
        out["cells"][cell] = entry
    for a, b in CONTRASTS:
        key = f"{a}_minus_{b}"
        problems = [f"{a}: {p}" for p in suff[a]] + [f"{b}: {p}" for p in suff[b]]
        if problems:
            out["contrasts"][key] = {"status": "insufficient", "why": problems}
            continue
        ps = _sub(full, ("pos", a, b))
        res: dict[str, Any] = {"status": "ok"}
        for name in ("auc", "fpr_at_val_threshold"):
            res[f"delta_{name}"] = _rec(
                author_grouped_bootstrap(
                    ps, _diff_fn(fns[name], a, b, name), n_resamples=n_resamples, seed=seed
                )
            )
        out["contrasts"][key] = res
    return out


def _diff_fn(
    fn: Callable[[PairSet], MetricRecord], a: str, b: str, name: str
) -> Callable[[PairSet], MetricRecord]:
    def diff(ps: PairSet) -> MetricRecord:
        ra, rb = fn(_sub(ps, ("pos", a))), fn(_sub(ps, ("pos", b)))
        ok = ra.result_status == "ok" and rb.result_status == "ok"
        return make_record(
            ps,
            metric_id=f"delta_{name}",
            human_title=f"{name}({a}) - {name}({b})",
            direction="higher_is_better",
            defined_at="community_slices.diff",
            value=(ra.value - rb.value)
            if ok and ra.value is not None and rb.value is not None
            else None,
            problems=[] if ok else ["a cell metric was not estimable"],
        )

    return diff


def setting_key(k: Any, q: Any) -> str:
    return f"k{int(k)}" if q is None or pd.isna(q) else f"k{int(k)}_q{int(q)}"


def analyse_predictions(
    preds: pd.DataFrame, cells: pd.DataFrame, *, n_resamples: int = N_RESAMPLES, seed: int = SEED
) -> dict[str, Any]:
    """All comparators and window settings of one run's predictions."""
    df = preds.merge(cells, on="pair_id", how="left")
    if "questioned_size" not in df:
        df["questioned_size"] = np.nan
    df["s"] = oriented_scores(df)
    out: dict[str, Any] = {}
    for comp, g in df.groupby("comparator", sort=True):
        n_unscored = int(g["s"].isna().sum())
        g = g[g["s"].notna()]
        res: dict[str, Any] = {"n_unscored_pairs_dropped": n_unscored, "settings": {}}
        for (k, q), gs in g.groupby(["messages_per_side", "questioned_size"], dropna=False):
            res["settings"][setting_key(k, q)] = analyse_setting(
                gs, n_resamples=n_resamples, seed=seed
            )
        out[str(comp)] = res
    return out


# ---------- main ----------
def _dataset_cells(spec: DatasetSpec, data_root: Path) -> tuple[pd.DataFrame, dict[str, Any]]:
    pm = json.loads((data_root / spec.pair_manifest).read_text())
    val = [p for p in pm["pairs"] if p["split"] == "val"]
    info: dict[str, Any] = {"pair_manifest_hash": pm["manifest_hash"]}
    if spec.name == "asf_mailing_lists":
        lists = asf_message_lists(data_root / "derived" / "asf_parsed")
        needed = {m for p in val for m in (*p["message_ids_a"], *p["message_ids_b"])}
        info["val_messages_without_list"] = len(needed - lists.keys())
        cells = cells_from_manifest(
            val,
            lambda m: lists[m][0] if m in lists else None,
            lambda m: asf_project(lists[m][0]) if m in lists else None,
            lambda m: lists[m][1] if m in lists else None,
        )
    else:
        topic = {}
        for p in val:
            for ids, ts in (
                (p["message_ids_a"], p["topics_a"]),
                (p["message_ids_b"], p["topics_b"]),
            ):
                if len(ts) == 1:  # one subreddit for the whole side: every message has it
                    topic.update(dict.fromkeys(ids, ts[0]))
        cells = cells_from_manifest(val, topic.get, topic.get)
        cells["shared_thread"] = None  # thread ids are not in the pair manifest
    info["negative_cells"] = dict(Counter(cells["cell"]))
    return cells, info


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs-root", type=Path, default=Path("artifacts/runs"))
    ap.add_argument("--data-root", type=Path, default=Path("data"))
    ap.add_argument("--out-root", type=Path, default=Path("artifacts/analyses"))
    args = ap.parse_args()

    report: dict[str, Any] = {
        "plan": "experiments/notes/community-slices.md",
        "question": "are same-community different-author pairs harder than different-community "
        "ones (topic held as constant as metadata allows)?",
        "score_semantics": SEMANTICS,
        "bootstrap": {
            "method": "author-grouped vertex bootstrap (textstyle_eval.metrics)",
            "n_resamples": N_RESAMPLES,
            "seed": SEED,
            "ci_level": 0.95,
            "contrasts": "joint: one author draw per replicate for both cells",
        },
        "insufficient_rule": {
            "min_negative_authors": MIN_NEG_AUTHORS,
            "min_negative_pairs": MIN_NEG_PAIRS,
        },
        "cells": {
            SAME: "both sides from exactly one and the same community",
            OTHER_SAME_TOPIC: "disjoint communities, both sides from one and the same topic",
            OTHER_OTHER_TOPIC: "disjoint communities and disjoint topics",
            MIXED: "anything else (counted only)",
        },
        "datasets": {},
        "not_separable": NOT_SEPARABLE,
    }
    for spec in SPECS:
        cells, info = _dataset_cells(spec, args.data_root)
        entry: dict[str, Any] = {
            "community_unit": spec.community_unit,
            "topic_unit": spec.topic_unit,
            "community_topic_conflated": spec.conflated,
            **info,
            "runs": {},
        }
        for run in spec.runs:
            run_dir = args.runs_root / run
            preds = pd.read_parquet(run_dir / "predictions.parquet")
            cfg = check_validation_run(run_dir, preds)
            man = json.loads((run_dir / "manifest.json").read_text())
            if man["pair_manifest_hash"] != info["pair_manifest_hash"]:
                raise RuntimeError(f"{run}: pair manifest hash differs from {spec.pair_manifest}")
            entry["runs"][run] = {
                "eval_split": cfg["eval_split"],
                "run_category": man.get("run_category"),
                "comparators": analyse_predictions(preds, cells),
            }
            print(f"done {run}", flush=True)
        report["datasets"][spec.name] = entry

    h = hashlib.sha256(json.dumps(report, sort_keys=True).encode()).hexdigest()[:8]
    dest = args.out_root / f"community_slices-{h}"
    dest.mkdir(parents=True, exist_ok=True)
    write_json(dest / "report.json", report)
    print(dest)


if __name__ == "__main__":
    main()
