"""T08: multiple-candidate screening on fresh held-out authors (experiments/notes/T08-plan.md).

One questioned collection (a "query") is compared with K candidate known collections. Every
candidate comes from the query's topic (topic-matched impostors). With the truth PRESENT one
candidate is the query author's own known writing; with the truth ABSENT all K are impostors.
Decisions use FROZEN thresholds read from a profile metadata JSON: nothing here fits a
threshold, calibrator or scaler, and nothing here writes to artifacts/models or the product.

Pipeline (all functions are pure over metadata and scores; no message text is read here):
  select_cohort  -> one known and one questioned window per eligible author (message IDs only)
  build_design   -> nested candidate sets per (query author, K, condition)
  run            -> hashes author IDs, decides with frozen thresholds, writes a verified artifact
  verify_run     -> checksums + every number recomputed from the stored tables

Uncertainty: per-query rates use a query-author cluster bootstrap (each query author has exactly
one query per stratum, so the cluster is the query); 0/n and n/n use the exact Clopper-Pearson
bound with authors as n, as in case_validation. Pair-level rates use the existing two-way
author-grouped vertex bootstrap (case_validation._rate). Denominators are distinct authors.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml

from textstyle_eval.artifacts.io import (
    canonical_json,
    check_checksums,
    sha256_file,
    write_checksums,
)
from textstyle_eval.case_validation import _rate
from textstyle_eval.metrics import PairSet

K_VALUES = (5, 10, 25, 50, 100)
CONDITIONS = ("present", "absent")
MIN_QUERY_AUTHORS = 30  # per (cell, condition, K) stratum; below it rates are null (plan)
CEILING = 0.10  # descriptive safety reading only (R7 ceiling); never a product gate
N_RESAMPLES = 1000
SEED = 0
CI_LEVEL = 0.95
DECISION_CODE = {"SUPPORTS": 1.0, "INCONCLUSIVE": 0.0, "INCONSISTENT": -1.0}
META_COLUMNS = ("author_id", "topic", "conversation_id", "message_id", "timestamp_utc")
FORBIDDEN_COLUMNS = ("text", "content", "message", "message_text", "body")
# Config-recorded frozen values that the referenced profile JSON must carry (load_frozen_thresholds)
FROZEN_THRESHOLD_KEYS = (
    "support_log10_lr",
    "inconsistent_log10_lr",
    "min_questioned_messages",
    "population",
    "bundle_sha256",
    "profile_json_sha256",
)
OUTCOME_COLUMNS = (
    "cell",
    "query_author",
    "topic",
    "k",
    "condition",
    "n_candidates",
    "n_false_supports",
    "any_false_supports",
    "all_impostors_inconsistent",
    "truth_supports",
    "top1",
    "top1_tie",
)
# The frozen config (relative to the repository root); verify_run binds every run to it.
FROZEN_CONFIG = "experiments/configs/t08_screening_forum.yaml"
RESEARCH_FLAGS = {
    "research_only": True,
    "activates_product_screening": False,
    "writes_threshold": False,
}


# ---------------------------------------------------------------- frozen thresholds


@dataclass(frozen=True)
class FrozenThresholds:
    register: str
    support_log10_lr: float
    inconsistent_log10_lr: float
    min_questioned_messages: int
    population: str
    profile_json: str
    profile_json_sha256: str
    bundle_sha256: str


def load_frozen_thresholds(
    profile_json: Path, register: str, expected: Mapping[str, Any] | None = None
) -> FrozenThresholds:
    """Read one route's thresholds from a profile metadata JSON (artifacts/models/). If
    ``expected`` (the frozen values from the plan/config) differs in any field, refuse."""
    meta = json.loads(profile_json.read_text(encoding="utf-8"))
    route = meta["registers"][register]
    th = FrozenThresholds(
        register=register,
        support_log10_lr=float(route["support_log10_lr"]),
        inconsistent_log10_lr=float(route["inconsistent_log10_lr"]),
        min_questioned_messages=int(route["min_questioned_messages"]),
        population=str(route["population"]),
        profile_json=profile_json.as_posix(),
        profile_json_sha256=sha256_file(profile_json),
        bundle_sha256=str(meta["bundle_sha256"]),
    )
    for key, want in (expected or {}).items():
        got = getattr(th, key)
        if got != want:
            raise ValueError(
                f"frozen threshold mismatch for {key}: profile has {got!r}, plan {want!r}"
            )
    return th


def decide(log10_lr: float, n_questioned: int, th: FrozenThresholds) -> str:
    """Same rule as textstyle_core.decision.DecisionPolicy.decide with the gates off."""
    if n_questioned < th.min_questioned_messages or not np.isfinite(log10_lr):
        return "INCONCLUSIVE"
    if log10_lr >= th.support_log10_lr:
        return "SUPPORTS"
    if log10_lr <= th.inconsistent_log10_lr:
        return "INCONSISTENT"
    return "INCONCLUSIVE"


# ---------------------------------------------------------------- cohort and design


def select_cohort(
    meta: pd.DataFrame,
    *,
    known_messages: int,
    questioned_messages: int,
    min_messages: int,
    excluded_authors: Collection[str],
) -> tuple[pd.DataFrame, dict[str, int]]:
    """One known and one questioned window per eligible author, from metadata only.

    Rules (plan section "Cohort"): drop excluded authors; keep each author's main topic (most
    messages; ties alphabetical); order by (timestamp, message_id); require >= min_messages
    there; known = the earliest ``known_messages``; questioned = the latest
    ``questioned_messages`` among later messages whose conversation is not in the known window.
    """
    missing = [c for c in META_COLUMNS if c not in meta.columns]
    if missing:
        raise ValueError(f"metadata lacks columns {missing}")
    if any(c in meta.columns for c in FORBIDDEN_COLUMNS):
        raise ValueError("select_cohort takes metadata only; drop the text column first")
    excluded = set(excluded_authors)
    counts = {
        "authors_in_input": int(meta.author_id.nunique()),
        "authors_excluded_prior_use": int(
            meta.author_id.isin(excluded).groupby(meta.author_id).any().sum()
        ),
        "authors_below_min_messages": 0,
        "authors_without_thread_disjoint_questioned": 0,
    }
    df = meta[~meta.author_id.isin(excluded)].astype({"conversation_id": str})
    rows = []
    for author, g in df.groupby("author_id", sort=True):
        by_topic = g.groupby("topic").size()
        topic = sorted(by_topic[by_topic == by_topic.max()].index)[0]
        g = g[g.topic == topic].sort_values(["timestamp_utc", "message_id"])
        if len(g) < max(min_messages, known_messages + questioned_messages):
            counts["authors_below_min_messages"] += 1
            continue
        known = g.iloc[:known_messages]
        known_conv = set(known.conversation_id)
        rest = g.iloc[known_messages:]
        rest = rest[~rest.conversation_id.isin(known_conv)]
        if len(rest) < questioned_messages:
            counts["authors_without_thread_disjoint_questioned"] += 1
            continue
        q = rest.iloc[-questioned_messages:]
        rows.append(
            {
                "author_id": str(author),
                "topic": str(topic),
                "known_ids": tuple(known.message_id),
                "questioned_ids": tuple(q.message_id),
                "known_conversations": tuple(sorted(known_conv)),
                "questioned_conversations": tuple(sorted(set(q.conversation_id))),
            }
        )
    cohort = pd.DataFrame(
        rows,
        columns=[
            "author_id",
            "topic",
            "known_ids",
            "questioned_ids",
            "known_conversations",
            "questioned_conversations",
        ],
    )
    counts["eligible_authors"] = len(cohort)
    return cohort, counts


def _order_key(seed: int, query: str, candidate: str) -> str:
    return hashlib.sha256(f"t08|{seed}|{query}|{candidate}".encode()).hexdigest()


def build_design(
    cohort: pd.DataFrame, *, k_values: Sequence[int] = K_VALUES, seed: int
) -> tuple[pd.DataFrame, dict[str, int]]:
    """Nested candidate sets. For query author Q in topic T, impostors are the other cohort
    authors in T whose known window shares no conversation with Q's questioned window, in
    sha256(seed, Q, C) order. Absent(K) = first K impostors; present(K) = Q + first K-1. A query
    enters K only if it has >= K impostors (so present and absent hold the same queries)."""
    if cohort.author_id.duplicated().any():
        raise ValueError("cohort has duplicate authors")
    rows: list[tuple[str, str, int, str, str, bool, int]] = []
    short = {f"queries_short_of_impostors_k{k}": 0 for k in k_values}
    records: list[dict[str, Any]] = [
        {str(key): v for key, v in r.items()} for r in cohort.to_dict("records")
    ]
    records.sort(key=lambda r: (str(r["topic"]), str(r["author_id"])))
    known_conv = {str(r["author_id"]): set(r["known_conversations"]) for r in records}
    by_topic: dict[str, list[dict[str, Any]]] = {}
    for r in records:
        by_topic.setdefault(str(r["topic"]), []).append(r)
    for topic, members in by_topic.items():
        authors = [str(m["author_id"]) for m in members]
        for r in members:
            q = str(r["author_id"])
            qc = set(r["questioned_conversations"])
            eligible = [a for a in authors if a != q and not (known_conv[a] & qc)]
            pool = sorted(eligible, key=lambda c: _order_key(seed, q, c))
            for k in k_values:
                if len(pool) < k:
                    short[f"queries_short_of_impostors_k{k}"] += 1
                    continue
                rows.extend((q, topic, k, "absent", c, False, i) for i, c in enumerate(pool[:k]))
                rows.append((q, topic, k, "present", q, True, -1))
                rows.extend(
                    (q, topic, k, "present", c, False, i) for i, c in enumerate(pool[: k - 1])
                )
    design = pd.DataFrame(
        rows,
        columns=[
            "query_author",
            "topic",
            "k",
            "condition",
            "candidate_author",
            "is_truth",
            "order",
        ],
    )
    problems = _design_problems(design)
    if problems:
        raise ValueError("; ".join(problems))
    return design, short


def _design_problems(design: pd.DataFrame) -> list[str]:
    """Each candidate set ((cell,) query, K, condition) holds K distinct candidates; a present
    set holds exactly one truth (the query author), an absent set none."""
    if design.empty:
        return []
    keys = [c for c in ("cell", "query_author", "k", "condition") if c in design.columns]
    out = []
    if design.duplicated([*keys, "candidate_author"]).any():
        out.append("design has duplicate candidates in a candidate set")
    size = design.groupby(keys, sort=False).size()
    if (size.to_numpy() != size.index.get_level_values("k").to_numpy()).any():
        out.append("design has a candidate set whose size is not K")
    truth = design.is_truth.astype(bool)
    n_truth = truth.groupby([design[c] for c in keys], sort=False).sum()
    want = (n_truth.index.get_level_values("condition") == "present").astype(int)
    if (n_truth.to_numpy() != want).any():
        out.append("design has a candidate set with a wrong number of truth candidates")
    if (design.candidate_author[truth] != design.query_author[truth]).any():
        out.append("design has a truth candidate that is not the query author")
    return out


# ---------------------------------------------------------------- outcomes and summary


def query_outcomes(design: pd.DataFrame, pair_scores: pd.DataFrame) -> pd.DataFrame:
    """One row per (cell, query author, K, condition). design: build_design output plus a
    ``cell`` column. pair_scores: cell, query_author, candidate_author, log10_lr (NaN = no
    score), decision. Ranking uses log10 LR; a missing score ranks below every
    scored candidate; the truth is top-1 only if STRICTLY above every impostor (ties fail)."""
    problems = _design_problems(design)
    if problems:
        raise ValueError("; ".join(problems))
    keys = ["cell", "query_author", "candidate_author"]
    d = design.merge(pair_scores, on=keys, how="left", validate="m:1")
    if d.decision.isna().any():
        raise ValueError("design contains a (query, candidate) pair without a score row")
    d = d.assign(
        rank_score=d.log10_lr.fillna(-np.inf),
        false_supports=(~d.is_truth) & (d.decision == "SUPPORTS"),
        imp_inconsistent=(~d.is_truth) & (d.decision == "INCONSISTENT"),
    )
    out = []
    for (cell, q, k, cond, topic), g in d.groupby(
        ["cell", "query_author", "k", "condition", "topic"], sort=True
    ):
        imp, truth = g[~g.is_truth], g[g.is_truth]
        n_fs = int(g.false_supports.sum())
        row: dict[str, Any] = {
            "cell": cell,
            "query_author": q,
            "topic": topic,
            "k": int(str(k)),
            "condition": cond,
            "n_candidates": len(g),
            "n_false_supports": n_fs,
            "any_false_supports": n_fs > 0,
            "all_impostors_inconsistent": bool(g.imp_inconsistent.sum() == len(imp)),
            "truth_supports": None,
            "top1": None,
            "top1_tie": None,
        }
        if cond == "present":
            t = float(truth.rank_score.iloc[0])
            best_imp = float(imp.rank_score.max())
            row["truth_supports"] = bool(truth.decision.iloc[0] == "SUPPORTS")
            row["top1"] = bool(np.isfinite(t) and t > best_imp)
            row["top1_tie"] = bool(np.isfinite(t) and t == best_imp)
        out.append(row)
    return pd.DataFrame(out, columns=list(OUTCOME_COLUMNS))


def _cluster_rate(hits: np.ndarray, n_authors: int) -> dict[str, Any]:
    n, k = len(hits), int(hits.sum())
    rng = np.random.default_rng(SEED)
    boot = hits[rng.integers(0, n, (N_RESAMPLES, n))].mean(axis=1)
    a = (1 - CI_LEVEL) / 2
    lo, hi = (float(x) for x in np.quantile(boot, [a, 1 - a]))
    if k == 0:
        lo, hi = 0.0, 1.0 - a ** (1.0 / n_authors)
    elif k == n:
        lo, hi = a ** (1.0 / n_authors), 1.0
    return {
        "value": k / n,
        "ci_lower": lo,
        "ci_upper": hi,
        "numerator": k,
        "denominator": n,
        "denominator_unit": "distinct query authors",
        "ci_method": f"query-author cluster bootstrap, percentile {CI_LEVEL:g}, B={N_RESAMPLES}, "
        f"seed={SEED}; exact Clopper-Pearson (authors as n) at 0/n and n/n",
    }


def _cluster_mean(x: np.ndarray) -> dict[str, Any]:
    rng = np.random.default_rng(SEED)
    boot = x[rng.integers(0, len(x), (N_RESAMPLES, len(x)))].mean(axis=1)
    a = (1 - CI_LEVEL) / 2
    lo, hi = (float(v) for v in np.quantile(boot, [a, 1 - a]))
    return {"value": float(x.mean()), "ci_lower": lo, "ci_upper": hi, "n_queries": len(x)}


def _stratum(
    g: pd.DataFrame, design_g: pd.DataFrame, min_authors: int, *, present: bool
) -> dict[str, Any]:
    """One stratum. An empty ``g`` (no query can field it) is an explicit insufficient-authors
    row: zero denominators and null rates."""
    if g.query_author.duplicated().any():
        raise ValueError("a query author has more than one query in a stratum")
    n_q = int(g.query_author.nunique())
    cand = design_g[~design_g.is_truth.astype(bool)].candidate_author
    base: dict[str, Any] = {
        "n_queries": len(g),
        "n_query_authors": n_q,
        "n_impostor_authors": int(cand.nunique()),
        "n_distinct_authors": int(pd.concat([g.query_author, cand]).nunique()),
        "n_topics": int(g.topic.nunique()),
    }
    names = ["any_false_supports", "all_impostors_inconsistent"]
    if present:
        names += ["top1", "truth_supports", "truth_supports_and_no_false_supports"]
        g = g.assign(
            truth_supports_and_no_false_supports=g.truth_supports.astype(bool)
            & ~g.any_false_supports
        )
    if n_q == 0 or n_q < min_authors:
        base["status"] = "insufficient authors"
        base["metrics"] = {
            m: {"value": None, "numerator": int(g[m].astype(bool).sum()), "denominator": len(g)}
            for m in names
        }
        base["mean_false_supports_per_query"] = None
        return base
    base["status"] = "estimated"
    base["metrics"] = {m: _cluster_rate(g[m].astype(bool).to_numpy(), n_q) for m in names}
    base["mean_false_supports_per_query"] = _cluster_mean(g.n_false_supports.to_numpy(float))
    if "top1" in names:
        base["top1_ties"] = int(g.top1_tie.astype(bool).sum())
    return base


def _pair_level(pair_scores: pd.DataFrame, design: pd.DataFrame, cell: str) -> dict[str, Any]:
    """Per-comparison rates over the DISTINCT pairs of a cell (two-way vertex bootstrap)."""
    keys = ["cell", "query_author", "candidate_author"]
    used = design[design.cell == cell][[*keys, "is_truth"]].drop_duplicates(keys)
    p = used.merge(pair_scores, on=keys, how="left", validate="1:1")
    out: dict[str, Any] = {}
    for label, sub in (("impostor_pairs", p[~p.is_truth]), ("truth_pairs", p[p.is_truth])):
        if sub.empty:
            out[label] = None
            continue
        ps = PairSet.from_arrays(
            sub.decision.map(DECISION_CODE).to_numpy(),
            sub.is_truth.to_numpy(),
            sub.candidate_author.to_numpy(),
            sub.query_author.to_numpy(),
            score_semantics="frozen_decision_code",
            slice=label,
        )
        out[label] = {
            "n_pairs": ps.n_pairs,
            "n_authors": ps.n_authors,
            "supports": _rate(ps, lambda s: s > 0.5, "supports"),
            "inconsistent": _rate(ps, lambda s: s < -0.5, "inconsistent"),
        }
    return out


def summarize(
    outcomes: pd.DataFrame,
    design: pd.DataFrame,
    pair_scores: pd.DataFrame,
    *,
    cells: Sequence[str],
    k_values: Sequence[int] = K_VALUES,
    conditions: Sequence[str] = CONDITIONS,
    min_query_authors: int = MIN_QUERY_AUTHORS,
) -> dict[str, Any]:
    """Every configured (cell, K, condition) stratum gets a row, also when no query can field
    it (explicit "insufficient authors" with zero denominators). Per-topic rows cover the topics
    that field the stratum."""
    plan = [(k, c) for k in sorted(int(x) for x in k_values) for c in sorted(conditions)]
    k_max = plan[-1][0]
    cell_out: dict[str, Any] = {}
    for cell in sorted(str(c) for c in cells):
        oc = outcomes[outcomes.cell == cell]
        dc = design[design.cell == cell]
        pair_level = _pair_level(pair_scores, design, cell)
        strata = []
        for k, cond in plan:
            g = oc[(oc.k == k) & (oc.condition == cond)]
            dg = dc[(dc.k == k) & (dc.condition == cond)]
            present = cond == "present"
            s = {"k": k, "condition": cond, **_stratum(g, dg, min_query_authors, present=present)}
            imp = pair_level["impostor_pairs"]
            if s["status"] == "estimated" and imp is not None:
                p = imp["supports"]["value"]
                n_imp = k if cond == "absent" else k - 1
                s["independence_reference_any_false_supports"] = 1.0 - (1.0 - p) ** n_imp
            by_topic = {}
            for topic, gt in g.groupby("topic", sort=True):
                dt = dg[dg.topic == topic]
                by_topic[str(topic)] = _stratum(gt, dt, min_query_authors, present=present)
            s["by_topic"] = by_topic
            strata.append(s)
        # Sensitivity: the same queries at every K (those that can field the configured largest
        # K), so the K trend is not confounded by which topics can field large candidate sets.
        common = set(oc[oc.k == k_max].query_author)
        oc_common = oc[oc.query_author.isin(common)]
        dcc = dc[dc.query_author.isin(common)]
        common_strata = [
            {
                "k": k,
                "condition": cond,
                **_stratum(
                    oc_common[(oc_common.k == k) & (oc_common.condition == cond)],
                    dcc[(dcc.k == k) & (dcc.condition == cond)],
                    min_query_authors,
                    present=cond == "present",
                ),
            }
            for k, cond in plan
        ]
        cell_out[cell] = {
            "pair_level": pair_level,
            "strata": strata,
            "common_query_strata": {"k_defining_set": k_max, "strata": common_strata},
        }
    return {"cells": cell_out}


# ---------------------------------------------------------------- run, artifact, verify


def _hash_id(x: str) -> str:
    return hashlib.sha256(f"t08-author|{x}".encode()).hexdigest()[:16]


def _hashed(df: pd.DataFrame, cols: Sequence[str]) -> pd.DataFrame:
    return df.assign(**{c: df[c].map(_hash_id) for c in cols})


def _decide_all(
    pair_scores: pd.DataFrame, n_questioned: Mapping[str, int], th: FrozenThresholds
) -> pd.Series:
    return pd.Series(
        [
            decide(float(v), n_questioned[c], th)
            for v, c in zip(pair_scores.log10_lr, pair_scores.cell, strict=True)
        ],
        index=pair_scores.index,
        dtype=object,
    )


def _score_semantics(th: FrozenThresholds) -> str:
    return "calibrated log10 LR from the frozen profile; calibration population: " + th.population


def _threshold_problems(
    label: str, recorded: Mapping[str, Any], frozen: FrozenThresholds, profile_root: Path
) -> list[str]:
    """``recorded`` (a provenance or report thresholds block) must equal the thresholds read
    from the profile JSON; the profile path may be spelled differently but must be the file."""
    want = asdict(frozen)
    if set(recorded) != set(want):
        return [f"{label} thresholds have fields {sorted(recorded)}, expected {sorted(want)}"]
    out = [
        f"{label} threshold {key} differs from the frozen profile"
        for key in sorted(want)
        if key != "profile_json" and recorded[key] != want[key]
    ]
    rec_path = (profile_root / str(recorded["profile_json"])).resolve()
    if rec_path != (profile_root / frozen.profile_json).resolve():
        out.append(f"{label} threshold profile_json is not the configured profile")
    return out


def _compute(
    design: pd.DataFrame, pair_scores: pd.DataFrame, cfg: Mapping[str, Any]
) -> tuple[pd.DataFrame, dict[str, Any]]:
    outcomes = query_outcomes(design, pair_scores)
    report = summarize(
        outcomes,
        design,
        pair_scores,
        cells=[str(c["name"]) for c in cfg["cells"]],
        k_values=[int(k) for k in cfg["k_values"]],
        conditions=[str(c) for c in cfg["conditions"]],
        min_query_authors=int(cfg["min_query_authors"]),
    )
    return outcomes, report


def run(
    out_root: Path,
    *,
    config: Mapping[str, Any],
    design: pd.DataFrame,
    pair_scores: pd.DataFrame,
    thresholds: FrozenThresholds,
    provenance: Mapping[str, Any],
) -> Path:
    """design: build_design output plus a ``cell`` column. pair_scores: cell, query_author,
    candidate_author, log10_lr (calibrated by the frozen profile; NaN = no score). Decisions are
    made HERE from the frozen thresholds; any ``decision`` column passed in must agree."""
    cells = {c["name"]: c for c in config["cells"]}
    n_q = {name: int(c["questioned_messages"]) for name, c in cells.items()}
    ps = pair_scores.copy()
    decisions = _decide_all(ps, n_q, thresholds)
    if "decision" in ps.columns and not (ps.decision == decisions).all():
        raise ValueError("supplied decisions disagree with the frozen thresholds")
    ps["decision"] = decisions
    d = (
        _hashed(design, ["query_author", "candidate_author"])
        .sort_values(["cell", "query_author", "k", "condition", "order"], kind="stable")
        .reset_index(drop=True)
    )
    ps = (
        _hashed(ps, ["query_author", "candidate_author"])
        .sort_values(["cell", "query_author", "candidate_author"], kind="stable")
        .reset_index(drop=True)
    )
    ps = ps[["cell", "query_author", "candidate_author", "log10_lr", "decision"]]
    if ps.duplicated(["cell", "query_author", "candidate_author"]).any():
        raise ValueError("duplicate (cell, query, candidate) score rows")
    raw = pd.unique(pd.concat([design.query_author, design.candidate_author]))
    if len({_hash_id(str(a)) for a in raw}) != len(raw):
        raise ValueError("author hashing collided")
    cfg = dict(config)
    cfg.setdefault("min_query_authors", MIN_QUERY_AUTHORS)
    outcomes, report = _compute(d, ps, cfg)
    report = {
        "task": "T08",
        **RESEARCH_FLAGS,
        "score_semantics": _score_semantics(thresholds),
        "thresholds": asdict(thresholds),
        **report,
    }
    tag = hashlib.sha256(
        (canonical_json(cfg) + canonical_json(asdict(thresholds))).encode()
        + pd.util.hash_pandas_object(ps, index=False).to_numpy().tobytes()
    ).hexdigest()[:8]
    run_dir = out_root / f"{config['run_name']}-{tag}"
    if run_dir.exists():
        raise FileExistsError(f"completed run {run_dir.name} already exists")
    # Write into a sibling partial directory and publish it with one rename, so a crash never
    # leaves a partial run at the final path. A retry (plan section 11) replaces the leftover
    # partial directory of an earlier crashed attempt.
    tmp = out_root / f".{run_dir.name}.partial"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    try:
        (tmp / "config.json").write_text(canonical_json(cfg), encoding="utf-8")
        (tmp / "provenance.json").write_text(
            canonical_json({**RESEARCH_FLAGS, **provenance, "thresholds": asdict(thresholds)}),
            encoding="utf-8",
        )
        d.to_parquet(tmp / "design.parquet", index=False)
        ps.to_parquet(tmp / "pair_scores.parquet", index=False)
        outcomes.to_parquet(tmp / "per_query.parquet", index=False)
        (tmp / "report.json").write_text(canonical_json(report), encoding="utf-8")
        write_checksums(tmp)
        tmp.rename(run_dir)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return run_dir


def _config_problems(cfg: Mapping[str, Any], frozen: Mapping[str, Any]) -> list[str]:
    """A run's config.json must equal the frozen config in every top-level field."""
    return [
        f"config.json {key} differs from the frozen config"
        for key in sorted(set(cfg) | set(frozen))
        if canonical_json(cfg.get(key)) != canonical_json(frozen.get(key))
    ]


def _frozen_policy(
    cfg: Mapping[str, Any], profile_root: Path
) -> tuple[FrozenThresholds | None, list[str]]:
    """The thresholds of the profile JSON that FROZEN_CONFIG names, plus the problems of a run
    config that departs from the frozen config or whose thresholds differ from that profile.
    None when the frozen config or the profile JSON is missing."""
    frozen_path = profile_root / FROZEN_CONFIG
    if not frozen_path.exists():
        return None, [f"frozen config {FROZEN_CONFIG} not found"]
    frozen = load_config(frozen_path)
    problems = _config_problems(cfg, frozen)
    tcfg = cfg["thresholds"]
    tfrozen = frozen["thresholds"]
    f = profile_root / str(tfrozen["profile_json"])
    if not f.exists():
        return None, [*problems, f"profile JSON {tfrozen['profile_json']} not found"]
    th = load_frozen_thresholds(f, str(tfrozen["register"]))
    th = FrozenThresholds(**{**asdict(th), "profile_json": str(tfrozen["profile_json"])})
    try:
        load_frozen_thresholds(
            f, str(tcfg["register"]), {k: tcfg[k] for k in FROZEN_THRESHOLD_KEYS}
        )
    except ValueError as exc:
        problems.append(f"config.json thresholds differ from the frozen profile: {exc}")
    return th, problems


def verify_run(run_dir: Path, *, profile_root: Path) -> list[str]:
    """Problems (empty = verifies): checksums, research flags, config.json equal to the frozen
    config, no text columns, a valid candidate design, the frozen thresholds bound to the profile
    JSON, decisions re-derived from those thresholds, and per-query/report recomputed.

    ``profile_root`` is the repository root. config.json must equal FROZEN_CONFIG (loaded and
    checked by load_config) field by field: design, cells, K values, conditions, bootstrap,
    category, thresholds and profile. The thresholds are read from the profile JSON that the
    FROZEN config names (never the one config.json names) with load_frozen_thresholds, so a run
    whose config, provenance or report records a different policy or profile fails even if it is
    internally consistent. Decisions are re-derived from the profile's values."""
    problems = check_checksums(run_dir)
    cfg = json.loads((run_dir / "config.json").read_text(encoding="utf-8"))
    prov = json.loads((run_dir / "provenance.json").read_text(encoding="utf-8"))
    stored = json.loads((run_dir / "report.json").read_text(encoding="utf-8"))
    for key, want in RESEARCH_FLAGS.items():
        if stored.get(key) != want or prov.get(key) != want:
            problems.append(f"research flag {key} is not {want}")
    th, frozen_problems = _frozen_policy(cfg, profile_root)
    problems += frozen_problems
    if th is None:
        return problems
    problems += _threshold_problems("provenance.json", prov.get("thresholds", {}), th, profile_root)
    problems += _threshold_problems("report.json", stored.get("thresholds", {}), th, profile_root)
    if stored.get("score_semantics") != _score_semantics(th):
        problems.append(
            "report.json score_semantics does not name the frozen calibration population"
        )
    d = pd.read_parquet(run_dir / "design.parquet")
    ps = pd.read_parquet(run_dir / "pair_scores.parquet")
    for name, df in (("design", d), ("pair_scores", ps)):
        if any(c in df.columns for c in FORBIDDEN_COLUMNS):
            problems.append(f"{name} contains a text-like column")
    design_problems = _design_problems(d)
    if design_problems:
        return [*problems, *(f"design.parquet: {p}" for p in design_problems)]
    n_q = {c["name"]: int(c["questioned_messages"]) for c in cfg["cells"]}
    if not (_decide_all(ps, n_q, th) == ps.decision).all():
        problems.append("stored decisions differ from the frozen thresholds")
    outcomes, report = _compute(d, ps, cfg)
    on_disk = pd.read_parquet(run_dir / "per_query.parquet")
    if not outcomes.reset_index(drop=True).astype(str).equals(on_disk.astype(str)):
        problems.append("per_query.parquet does not match values recomputed from scores")
    body = {k: v for k, v in stored.items() if k == "cells"}
    if canonical_json(body) != canonical_json(json.loads(canonical_json(report))):
        problems.append("report.json does not match values recomputed from scores")
    return problems


def load_config(path: Path) -> dict[str, Any]:
    """Load and check the frozen T08 config (experiments/configs/t08_*.yaml)."""
    # json round trip: YAML dates become ISO strings, so the config is canonical-JSON safe
    cfg: dict[str, Any] = json.loads(
        json.dumps(yaml.safe_load(path.read_text(encoding="utf-8")), default=str)
    )
    bs = cfg["bootstrap"]
    if (bs["n_resamples"], bs["seed"], bs["ci_level"]) != (N_RESAMPLES, SEED, CI_LEVEL):
        raise ValueError("bootstrap settings differ from the frozen plan")
    if tuple(cfg["k_values"]) != K_VALUES:
        raise ValueError(f"k_values must be {K_VALUES} (frozen plan)")
    if tuple(cfg["conditions"]) != CONDITIONS:
        raise ValueError(f"conditions must be {CONDITIONS}")
    if int(cfg["min_query_authors"]) != MIN_QUERY_AUTHORS:
        raise ValueError("min_query_authors differs from the frozen plan")
    if cfg.get("run_category") != "RESEARCH":
        raise ValueError("T08 runs are RESEARCH only")
    names = [c["name"] for c in cfg["cells"]]
    if len(set(names)) != len(names) or sum(c.get("primary", False) for c in cfg["cells"]) != 1:
        raise ValueError("cells need distinct names and exactly one primary cell")
    return cfg


# ---------------------------------------------------------------- fresh-pool exclusions


def _unix(day: str) -> float:
    return datetime.fromisoformat(day).replace(tzinfo=UTC).timestamp()


def convokit_prior_use(cfg: Mapping[str, Any], *, repo: Path) -> tuple[set[str], dict[str, Any]]:
    """Accounts barred from the fresh pool (plan section "Exclusions"), from raw ConvoKit
    metadata (speaker and timestamp only; nothing from the text is kept): any utterance on/after
    ``any_activity_from`` in any scanned subreddit, any utterance in an all-years subreddit, the
    seed-13 split manifest authors, and listed accounts or suffixes. Also counts, per subreddit,
    the surviving accounts with >= audit.min_messages utterances in the date range: an UPPER
    bound on the pool before the adapter's token and duplicate audit."""
    ds = cfg["dataset"]
    ex = ds["exclusions"]
    lo, hi = _unix(ds["date_range"]["from"]), _unix(ds["date_range"]["to"])
    cut = _unix(ex["any_activity_from"])
    excluded: set[str] = set(ex["accounts"])
    for m in ex["split_manifests"]:
        split = json.loads((repo / m).read_text(encoding="utf-8"))
        for ids in split["authors"].values():
            excluded.update(str(a) for a in ids)
    in_range: dict[str, Counter[str]] = {s: Counter() for s in ds["subreddits"]}
    for sub in [*ds["subreddits"], *ex["all_years_subreddits"]]:
        path = repo / ds["source"] / f"subreddit-{sub}" / "utterances.jsonl"
        with path.open(encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                rec = json.loads(line)
                spk, ts = rec.get("speaker", rec.get("user")), rec.get("timestamp")
                if not spk or ts is None:
                    continue
                spk, t = str(spk), float(ts)
                if sub in ex["all_years_subreddits"] or t >= cut:
                    excluded.add(spk)
                elif lo <= t < hi:
                    in_range[sub][spk] += 1
    suffixes = tuple(ex["account_suffixes"])
    excluded.update(a for c in in_range.values() for a in c if a.endswith(suffixes))
    n_min = int(ds["audit"]["min_messages"])
    counts = {
        "accounts_excluded_prior_use": len(excluded),
        "upper_bound_accounts_per_subreddit": {
            sub: sum(1 for a, n in c.items() if n >= n_min and a not in excluded)
            for sub, c in in_range.items()
        },
        "min_messages": n_min,
        "note": "before the adapter's token/duplicate audit and the thread-disjoint rule",
    }
    return excluded, counts


def main(argv: Sequence[str] | None = None) -> int:
    """``pool-counts CONFIG`` prints pool counts (no IDs, no text); ``verify RUN_DIR`` checks a
    run. Run from the repository root."""
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 2 or args[0] not in ("pool-counts", "verify"):
        print("usage: python -m textstyle_eval.t08_screening pool-counts CONFIG | verify RUN_DIR")
        return 2
    if args[0] == "pool-counts":
        _, counts = convokit_prior_use(load_config(Path(args[1])), repo=Path.cwd())
        print(canonical_json(counts), end="")
        return 0
    problems = verify_run(Path(args[1]), profile_root=Path.cwd())
    print("\n".join(problems) if problems else "OK")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
