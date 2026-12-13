"""T08 stage 2: score the frozen screening plan (experiments/notes/T08-plan.md) once.

    OMP_NUM_THREADS=4 uv run python scripts/t08_score.py --data-repo /path/to/main/checkout

`--data-repo` is the checkout whose gitignored `data/` holds the ConvoKit corpora, the split
manifest, the profile bundle and the Hugging Face cache. It is read only. Run from the
repository root (the frozen profile JSON is read from `artifacts/models/`).

Steps, exactly as the plan's section 11:
1. Fresh-pool exclusions and pool counts (`convokit_prior_use`, metadata only).
2. ConvoKit adapter over the six 2017 subreddits with the forum audit rule
   (min 40 messages, 400 tokens) and the adapter's own cleaning and duplicate audit.
   Thread IDs come from ConvoKit `root` where the adapter has none (plan Amendment 1).
3. `select_cohort` and `build_design` per cell.
4. Encode every known and questioned collection ONCE with LUAR-MUD at the pinned revision
   (native port; the checkpoint's remote code is hashed here and never executed), through the
   deployed comparator path: the bundle's window parameters, mean pooling, cosine (E2).
5. The profile's own forum `fitted.log10_lr`, after the bundle's sha256 is checked against the
   plan and the profile JSON. Decisions are cross-checked against `fitted.policy.decide`.
6. `t08_screening.run(...)` writes the artifact; `verify_run` checks it.

No text, no raw author ID and no absolute local path is written to the artifact.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pickle
import platform
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from textstyle_core.encoders import LuarEncoder
from textstyle_core.encoders.luar import REPO_ID, REVISION, WEIGHTS_SHA256
from textstyle_core.encoders.pooling import cosine, pool
from textstyle_core.schemas import Message
from textstyle_core.windows import WindowConfig, build_windows
from textstyle_eval.artifacts.io import sha256_file
from textstyle_eval.datasets.audit import AuditConfig
from textstyle_eval.datasets.convokit_subreddit import ConvoKitSubredditAdapter
from textstyle_eval.t08_screening import (
    build_design,
    convokit_prior_use,
    load_config,
    load_frozen_thresholds,
    run,
    select_cohort,
    verify_run,
)

CONFIG = Path("experiments/configs/t08_screening_forum.yaml")
# The checkpoint's trust_remote_code files, read and hashed in W1-D (docs/notes/W1-D.md). The
# native port in textstyle_core.encoders.luar never executes them; their hashes are checked
# and recorded so the snapshot is the one that was reviewed.
REMOTE_CODE_SHA256 = {
    "model.py": "02a9778526e9119c4a083e0f440c419cf793f2cffa97b0041e556b9488a259fd",
    "config.py": "3488d731d381aeef5b61e8590d67b9cfbcabd59413bfc8d8cb18b3480146ed84",
}


def _day(s: str) -> datetime:
    return datetime.fromisoformat(s).replace(tzinfo=UTC)


def check_bundle(cfg: dict[str, Any], th: Any, data_repo: Path) -> tuple[dict[str, Any], str]:
    """Hash the bundle BEFORE unpickling it; refuse unless it equals the plan and the JSON."""
    tcfg = cfg["thresholds"]
    path = data_repo / tcfg["profile_bundle"]
    got = sha256_file(path)
    if not got == tcfg["bundle_sha256"] == th.bundle_sha256:
        raise SystemExit(f"bundle sha256 {got} differs from the frozen plan")
    with path.open("rb") as f:
        bundle: dict[str, Any] = pickle.load(f)  # our own artifact, hash-checked above
    comp = bundle["comparator"]
    if comp["id"] != "E2" or comp["kind"] != "luar":
        raise SystemExit(f"unexpected comparator {comp['id']}/{comp['kind']}")
    pol = bundle["policies"][th.register]
    if pol.get("bands"):
        raise SystemExit("forum route has size bands; the plan assumes the single route")
    p = pol["fitted"].policy
    frozen = (th.support_log10_lr, th.inconsistent_log10_lr, th.min_questioned_messages)
    if (p.support_log10_lr, p.inconsistent_log10_lr, p.min_questioned_messages) != frozen:
        raise SystemExit("bundle policy thresholds differ from the frozen profile JSON")
    if p.population != th.population:
        raise SystemExit("bundle calibration population differs from the frozen plan")
    k_lo, k_hi = pol["size_range"]["known"]
    q_lo, q_hi = pol["size_range"]["questioned"]
    for c in cfg["cells"]:
        if not (k_lo <= c["known_messages"] <= k_hi and q_lo <= c["questioned_messages"] <= q_hi):
            raise SystemExit(f"cell {c['name']} lies outside the forum route's size range")
    return bundle, got


def check_remote_code(snapshot: Path) -> dict[str, str]:
    out = {}
    for name, want in REMOTE_CODE_SHA256.items():
        f = snapshot / name
        got = sha256_file(f) if f.exists() else "absent"
        if f.exists() and got != want:
            raise SystemExit(f"{name} in the LUAR snapshot differs from the reviewed file")
        out[name] = got
    weights = snapshot / "model.safetensors"
    if sha256_file(weights) != WEIGHTS_SHA256:
        raise SystemExit("LUAR weights differ from the pinned sha256")
    out["model.safetensors"] = WEIGHTS_SHA256
    return out


def load_messages(cfg: dict[str, Any], data_repo: Path) -> tuple[list[Message], dict[str, Any]]:
    ds = cfg["dataset"]
    adapter = ConvoKitSubredditAdapter(
        data_repo / ds["source"],
        ds["subreddits"],
        audit_config=AuditConfig(
            min_messages=int(ds["audit"]["min_messages"]),
            min_tokens=int(ds["audit"]["min_tokens"]),
        ),
        source_rights_decision_id=ds["source_rights_decision_id"],
        date_from=_day(ds["date_range"]["from"]),
        date_to=_day(ds["date_range"]["to"]),
    )
    audit = adapter.inspect_source()
    res = adapter._run_audit()  # cached: the same audit inspect_source just ran
    counts = {
        "n_messages_read": audit.n_messages,
        "n_authors_read": audit.n_authors,
        "n_exact_duplicates": audit.n_exact_duplicates,
        "n_near_duplicates": audit.n_near_duplicates,
        "n_bot_or_deleted_authors": audit.n_bot_or_deleted_authors,
        "n_low_text_authors": audit.n_low_text_authors,
        "n_eligible_authors": len(res.eligible_authors),
        "n_clean_messages_of_eligible_authors": len(res.clean_messages),
        "warnings": list(audit.warnings),  # counts only (adapter and audit messages)
    }
    return res.clean_messages, counts


def thread_roots(cfg: dict[str, Any], data_repo: Path, wanted: set[str]) -> dict[str, str]:
    """Plan Amendment 1: the local ConvoKit release names the thread ``root``, not
    ``conversation_id``. Reads ``id`` and ``root`` only (no text) for the wanted messages."""
    ds = cfg["dataset"]
    out: dict[str, str] = {}
    for sub in ds["subreddits"]:
        path = data_repo / ds["source"] / f"subreddit-{sub}" / "utterances.jsonl"
        with path.open(encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                rec = json.loads(line)
                uid = str(rec.get("id"))
                if uid in wanted and rec.get("root") and uid not in out:
                    out[uid] = str(rec["root"])
    return out


def metadata(messages: list[Message], roots: dict[str, str]) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "author_id": [m.author_id for m in messages],
            "topic": [m.topic for m in messages],
            "conversation_id": [m.conversation_id or roots.get(m.message_id) for m in messages],
            "message_id": [m.message_id for m in messages],
            "timestamp_utc": [m.timestamp_utc for m in messages],
        }
    )


class Embedder:
    """The deployed comparator path (LuarPipeline.from_bundle + EmbeddingCosineScorer): the
    bundle's window parameters, LUAR window embeddings, mean pooling. One collection at a time,
    as the API encodes, and each distinct collection once."""

    def __init__(self, bundle: dict[str, Any], by_id: dict[str, Message], hf_cache: Path) -> None:
        params = bundle["comparator"]["params"]
        self.wcfg = WindowConfig(
            target_tokens=int(params["window_tokens"]),
            min_window_fraction=float(params["min_window_fraction"]),
        )
        self.enc = LuarEncoder(cache_dir=hf_cache, device="cpu", local_files_only=True)
        self.by_id = by_id
        self.cache: dict[tuple[str, ...], np.ndarray | None] = {}
        self.n_windows: list[int] = []

    def __call__(self, ids: tuple[str, ...]) -> np.ndarray | None:
        if ids not in self.cache:
            msgs = [self.by_id[i] for i in ids]
            cid = hashlib.sha256("|".join(ids).encode()).hexdigest()[:16]
            windows = build_windows(msgs, corpus_id=cid, config=self.wcfg).windows
            self.n_windows.append(len(windows))
            if not windows:
                self.cache[ids] = None
            else:
                emb = self.enc.encode(windows, {m.message_id: m for m in msgs})
                self.cache[ids] = pool(emb, "mean")
        return self.cache[ids]


def score_cell(
    cell: dict[str, Any], cohort: pd.DataFrame, design: pd.DataFrame, emb: Embedder, fitted: Any
) -> pd.DataFrame:
    authors = [str(a) for a in cohort.author_id]
    known = {a: tuple(map(str, ids)) for a, ids in zip(authors, cohort.known_ids, strict=True)}
    quest = {a: tuple(map(str, ids)) for a, ids in zip(authors, cohort.questioned_ids, strict=True)}
    pairs = design[["query_author", "candidate_author"]].drop_duplicates()
    n_k, n_q = int(cell["known_messages"]), int(cell["questioned_messages"])
    rows = []
    for q, c in zip(pairs.query_author, pairs.candidate_author, strict=True):
        ek, eq = emb(known[c]), emb(quest[q])
        cos = None if ek is None or eq is None else cosine(ek, eq)
        llr = float("nan") if cos is None else float(fitted.log10_lr({"E2": cos}, n_k, n_q))
        decision = fitted.policy.decide(None if cos is None else llr, n_q, n_k)[0]
        rows.append((cell["name"], q, c, llr, decision))
    return pd.DataFrame(
        rows, columns=["cell", "query_author", "candidate_author", "log10_lr", "decision"]
    )


def git_head() -> str:
    out = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True)
    return out.stdout.strip()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-repo", type=Path, required=True)
    ap.add_argument("--config", type=Path, default=CONFIG)
    ap.add_argument("--out-root", type=Path, default=Path("artifacts/analyses"))
    a = ap.parse_args()
    t0 = time.perf_counter()
    started = datetime.now(UTC).isoformat(timespec="seconds")
    cfg = load_config(a.config)
    tcfg = cfg["thresholds"]
    th = load_frozen_thresholds(
        Path(tcfg["profile_json"]),
        tcfg["register"],
        expected={
            k: tcfg[k]
            for k in (
                "support_log10_lr",
                "inconsistent_log10_lr",
                "min_questioned_messages",
                "population",
                "profile_json_sha256",
                "bundle_sha256",
            )
        },
    )
    bundle, bundle_sha = check_bundle(cfg, th, a.data_repo)
    fitted = bundle["policies"][th.register]["fitted"]
    if (tcfg["encoder"]["model"], tcfg["encoder"]["revision"]) != (REPO_ID, REVISION):
        raise SystemExit("encoder pin differs from the frozen plan")
    hf_cache = a.data_repo / "data" / "hf_cache"
    snapshot = hf_cache / f"models--{REPO_ID.replace('/', '--')}" / "snapshots" / REVISION
    remote_code = check_remote_code(snapshot)

    print("exclusions and pool counts", flush=True)
    excluded, pool_counts = convokit_prior_use(cfg, repo=a.data_repo)
    print(pool_counts["upper_bound_accounts_per_subreddit"], flush=True)
    print("adapter and audit", flush=True)
    messages, audit_counts = load_messages(cfg, a.data_repo)
    need_root = {m.message_id for m in messages if not m.conversation_id}
    roots = thread_roots(cfg, a.data_repo, need_root)
    meta = metadata(messages, roots)
    thread_counts = {
        "messages_with_adapter_conversation_id": len(messages) - len(need_root),
        "messages_thread_from_root_field": len(need_root),
        "rule": "plan Amendment 1: ConvoKit `root` used as conversation_id when absent",
    }
    print(thread_counts, flush=True)
    n_no_conv = int(meta.conversation_id.isna().sum())
    if n_no_conv:
        raise SystemExit(f"{n_no_conv} messages lack a conversation_id; thread rule undefined")
    by_id = {m.message_id: m for m in messages}
    t_data = time.perf_counter() - t0
    print(audit_counts, flush=True)

    emb = Embedder(bundle, by_id, hf_cache)
    designs, scores, cell_counts = [], [], {}
    t_enc = 0.0
    for cell in cfg["cells"]:
        cohort, counts = select_cohort(
            meta,
            known_messages=int(cell["known_messages"]),
            questioned_messages=int(cell["questioned_messages"]),
            min_messages=int(cfg["dataset"]["audit"]["min_messages"]),
            excluded_authors=excluded,
        )
        design, short = build_design(cohort, k_values=cfg["k_values"], seed=int(cfg["design_seed"]))
        cell_counts[cell["name"]] = {
            **counts,
            **short,
            "eligible_authors_per_topic": {
                str(k): int(v) for k, v in cohort.groupby("topic").size().items()
            },
        }
        print(cell["name"], cell_counts[cell["name"]], flush=True)
        te = time.perf_counter()
        scores.append(score_cell(cell, cohort, design, emb, fitted))
        t_enc += time.perf_counter() - te
        designs.append(design.assign(cell=cell["name"]))
    design_all = pd.concat(designs, ignore_index=True)
    scores_all = pd.concat(scores, ignore_index=True)

    import torch
    import transformers

    provenance = {
        "plan": "experiments/notes/T08-plan.md",
        "driver": "scripts/t08_score.py",
        "code_commit": git_head(),
        "started_utc": started,
        "data": {
            "source": cfg["dataset"]["source"],
            "subreddits": cfg["dataset"]["subreddits"],
            "date_range": cfg["dataset"]["date_range"],
            "source_rights_decision_id": cfg["dataset"]["source_rights_decision_id"],
            "labels": [
                cfg["dataset"]["label"],
                "accounts stand in for people; one person may run several accounts",
            ],
        },
        "pool_counts_before_audit": pool_counts,
        "adapter_audit": audit_counts,
        "thread_ids": thread_counts,
        "cells": cell_counts,
        "encoder": {
            "model": REPO_ID,
            "revision": REVISION,
            "name": emb.enc.name,
            "weights_sha256": WEIGHTS_SHA256,
            "remote_code_sha256_not_executed": remote_code,
            "device": "cpu",
            "collections_encoded": len(emb.cache),
            "windows_per_collection": sorted(set(emb.n_windows)),
            "torch": torch.__version__,
            "transformers": transformers.__version__,
            "python": platform.python_version(),
        },
        "comparator": bundle["comparator"],
        "profile_bundle": {"path": tcfg["profile_bundle"], "sha256": bundle_sha},
        "decision_check": "every pair decision equals fitted.policy.decide (gates off) and "
        "t08_screening.decide from the frozen profile JSON (checked in run())",
        "gates": "register gate and AI gate off (plan section 6)",
        "n_pairs_scored": len(scores_all),
        "n_pairs_without_score": int(scores_all.log10_lr.isna().sum()),
        "runtime_seconds": {
            "data_and_audit": round(t_data, 1),
            "encode_and_score": round(t_enc, 1),
            "total_before_write": round(time.perf_counter() - t0, 1),
        },
    }
    run_dir = run(
        a.out_root,
        config=cfg,
        design=design_all,
        pair_scores=scores_all,
        thresholds=th,
        provenance=provenance,
    )
    problems = verify_run(run_dir, profile_root=Path.cwd())
    print(run_dir)
    print("\n".join(problems) if problems else "verify_run: OK")
    if problems:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
