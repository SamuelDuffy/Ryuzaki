"""R6 step 1: LambdaG scores (POSNoise + Kneser-Ney grammar models) on the SAME validation pairs
as an existing LUAR val run. Plan: docs/notes/R6-plan.md. Validation split only; refuses test.

Run with the extra deps in an ephemeral overlay (pyproject.toml is not touched):

    OMP_NUM_THREADS=2 uv run --with spacy==3.8.7 --with lambdag==0.2.0 \
      --with "en_core_web_sm @ https://github.com/explosion/spacy-models/releases/download/\
en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl" \
      python scripts/r6_lambdag_score.py --population asf --posnoise-dir <POSNoise checkout>

What it does
- Rebuilds the dataset with the project adapter (same pair manifest as the LUAR run; the hash is
  checked) and keeps only val pairs whose two authors are in the same fusion_run author half
  (cross-half pairs are never used, so they are not scored).
- POSNoise (Halvani, reference code; safe-pattern list read from the checkout) on every needed
  message, cached in the scratch dir given by --cache (never under artifacts/).
- Reference population: TRAIN-split authors of the same dataset only (at most
  --ref-per-author messages each, seeded).
- LambdaG exactly as lambdag 0.2.0 `LambdaGMethod._lambdag_score` (same LM class, preprocessing,
  reference sampling of len(known sentences) sentences without replacement per replication),
  except that the log-ratio is kept PER QUESTIONED MESSAGE. Pairs that share a known side (the
  q-subset pairs derived from one base pair) are scored from one set of replications: a pair's
  lambdaG is the sum of its questioned messages' contributions (the score is additive over
  sentences, so this equals running the library on that pair with those reference draws).

Output (no text): artifacts/analyses/r6_lambdag-<population>-<hash8>/{scores.parquet,
groups.parquet, meta.json, checksums.sha256}. score_semantics: "uncalibrated lambdaG
(log10 grammar-model likelihood ratio sum)", never a probability.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import multiprocessing as mp
import pickle
import re
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from textstyle_eval.artifacts.compute import by_unit
from textstyle_eval.artifacts.io import sha256_file, write_checksums, write_json
from textstyle_eval.fusion_run import _author_half
from textstyle_eval.runner.run import _build_dataset

POPULATIONS: dict[str, dict[str, Any]] = {
    "asf": {
        "dataset_config": "packages/eval/textstyle_eval/datasets/configs/asf_mailing_lists.yaml",
        "val_run": "artifacts/runs/w6_asf_val-6e34fec6-6a18eaf7",
        "known_sizes": (10, 25),
    },
    "ubuntu": {
        "dataset_config": "packages/eval/textstyle_eval/datasets/configs/ubuntu_irc_big.yaml",
        "val_run": "artifacts/runs/w5_ubuntu_big_val-ce3e9099-f54d1e29",
        "known_sizes": (10, 25),
    },
}
ORDER = 10
R_DEFAULT = 30
SEED = 13

# ---------------------------------------------------------------- POSNoise (reference algorithm)
ABBREV = {
    "NOUN": "#", "PROPN": "§", "VERB": "Ø", "AUX": "Ø", "ADJ": "@",
    "ADV": "©", "NUM": "µ", "SYM": "$", "X": "¥",
}  # fmt: skip
CONTRACTIONS = {"'m", "'d", "'s", "'t", "'ve", "'ll", "'re", "'ts", "'em", "'Tis"}


class PosNoise:
    """Halvani's POSNoise (posnoise/core.py @4b0d982): tokens in the safe-pattern list,
    English contractions, punctuation and non-digit numerals are kept; other tokens are replaced
    by their POS placeholder, by character offset, in the original string. Difference: safe
    patterns are matched with a first-token index (all occurrences) instead of one linear scan
    per pattern (non-overlapping), which only differs for self-overlapping patterns."""

    def __init__(self, pattern_file: Path) -> None:
        import spacy

        self.nlp = spacy.load("en_core_web_sm", disable=["parser", "ner"])
        pats = [
            tuple(t.text.lower() for t in self.nlp(p))
            for p in pattern_file.read_text(encoding="utf-8").splitlines()
            if p.strip()
        ]
        self.by_first: dict[str, list[tuple[str, ...]]] = defaultdict(list)
        for p in pats:
            if p:
                self.by_first[p[0]].append(p)

    def mask_doc(self, doc: Any, text: str) -> str:
        toks = list(doc)
        low = [t.text.lower() for t in toks]
        keep = np.zeros(len(toks), dtype=bool)
        for i, w in enumerate(low):
            for p in self.by_first.get(w, ()):
                if tuple(low[i : i + len(p)]) == p:
                    keep[i : i + len(p)] = True
        for i, t in enumerate(toks):
            if t.text in CONTRACTIONS or (t.pos_ == "NUM" and not re.fullmatch(r"\d+", t.text)):
                keep[i] = True
        for m, t in reversed(list(zip(keep, toks, strict=True))):
            if not m:
                rep = ABBREV.get(t.pos_, t.text)
                text = text[: t.idx] + rep + text[t.idx + len(t.text) :]
        return text

    def mask_many(self, texts: list[str]) -> list[str]:
        return [
            self.mask_doc(d, t)
            for d, t in zip(self.nlp.pipe(texts, batch_size=256), texts, strict=True)
        ]


# ---------------------------------------------------------------- LambdaG per message
_W: dict[str, Any] = {}


def _init_worker(ref: list[tuple[str, ...]], r: int) -> None:
    from lambdag import LambdaGMethod

    _W["m"] = LambdaGMethod(
        basis="tokens", order=ORDER, smoothing="kneser_ney", lowercasing=False,
        sentenize=True, num_references=r, calibration="logistic_regression",
    )  # fmt: skip
    _W["ref"] = ref
    _W["r"] = r


def _score_group(job: tuple[str, list[list[tuple[str, ...]]], list[list[tuple[str, ...]]]]) -> Any:
    """job = (group key, known messages' sentences, questioned messages' sentences).
    -> (key, per-questioned-message mean log10 ratio, seconds)."""
    key, known_msgs, q_msgs = job
    m, ref, r = _W["m"], _W["ref"], _W["r"]
    t0 = time.perf_counter()
    known = [s for msg in known_msgs for s in msg]
    if not known:
        return key, [float("nan")] * len(q_msgs), time.perf_counter() - t0
    rng = np.random.default_rng(int(hashlib.sha256(key.encode()).hexdigest()[:12], 16) + SEED)
    known_lm = m._fit_new_language_model(known)
    known_lp = [[float(np.sum(np.log10(known_lm.probabilities(s)))) for s in msg] for msg in q_msgs]
    acc = np.zeros(len(q_msgs))
    for _ in range(r):
        idx = rng.choice(len(ref), size=len(known), replace=False)
        ref_lm = m._fit_new_language_model([ref[i] for i in idx])
        for j, msg in enumerate(q_msgs):
            acc[j] += sum(
                kl - float(np.sum(np.log10(ref_lm.probabilities(s))))
                for kl, s in zip(known_lp[j], msg, strict=True)
            )
    return key, list(acc / r), time.perf_counter() - t0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--population", choices=sorted(POPULATIONS), required=True)
    ap.add_argument("--posnoise-dir", type=Path, required=True)
    ap.add_argument("--cache", type=Path, required=True, help="scratch dir for masked text")
    ap.add_argument("--r", type=int, default=R_DEFAULT)
    ap.add_argument("--ref-per-author", type=int, default=50)
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--max-groups", type=int, default=0, help="0 = all (timing probes only)")
    ap.add_argument("--artifacts", type=Path, default=Path("artifacts"))
    args = ap.parse_args()
    pop = POPULATIONS[args.population]
    base = Path(".")

    val_run = Path(pop["val_run"])
    luar = pd.read_parquet(val_run / "predictions.parquet")
    luar = luar[luar.comparator == "E2"]
    if set(luar.split) != {"val"}:
        raise SystemExit("R6 uses validation pairs only")
    luar = luar[luar.messages_per_side.isin(pop["known_sizes"])]
    salt = sha256_file(val_run / "predictions.parquet")  # fusion_run's author-half salt
    u = by_unit(luar)
    ha = u.author_a.map(lambda a: _author_half(a, salt))
    hb = u.author_b.map(lambda a: _author_half(a, salt))
    keep = luar[(ha == hb).to_numpy()]
    half = ha[(ha == hb)].to_numpy()
    want = dict(zip(keep.pair_id, half, strict=True))

    run_manifest = json.loads((val_run / "manifest.json").read_text())
    args.cache.mkdir(parents=True, exist_ok=True)
    # The adapter build takes 15+ min on a shared machine: cache what is needed (pair records,
    # train author -> message IDs, and the texts of messages that will be masked) in scratch.
    bpath = args.cache / f"build-{args.population}-{run_manifest['pair_manifest_hash'][:12]}.pkl"
    if bpath.exists():
        recs, train_by_author, text_of = pickle.loads(bpath.read_bytes())
    else:
        _, built = _build_dataset(base / pop["dataset_config"], base)
        if built.pair_manifest.manifest_hash != run_manifest["pair_manifest_hash"]:
            raise SystemExit("pair manifest differs from the LUAR run's; pairs would not match")
        recs = [p for p in built.pair_manifest.pairs if p.pair_id in want]
        train_by_author = defaultdict(list)
        for msg in built.messages:
            if msg.split == "train":
                train_by_author[msg.author_id].append(msg.message_id)
        train_by_author = dict(train_by_author)
        need = {i for p in recs for i in (*p.message_ids_a, *p.message_ids_b)}
        need |= {i for ids in train_by_author.values() for i in ids}
        text_of = {m.message_id: m.text for m in built.messages if m.message_id in need}
        bpath.write_bytes(pickle.dumps((recs, train_by_author, text_of)))
    if len(recs) != len(want) or any(p.split != "val" for p in recs):
        raise SystemExit("pair mismatch with LUAR run or non-val pair")

    # reference pool: train authors only, seeded cap per author
    rng = np.random.default_rng(SEED)
    ref_ids: list[str] = []
    for a in sorted(train_by_author):
        ids = sorted(train_by_author[a])
        take = rng.choice(len(ids), size=min(len(ids), args.ref_per_author), replace=False)
        ref_ids += [ids[i] for i in sorted(take)]
    val_ids = sorted({i for p in recs for i in (*p.message_ids_a, *p.message_ids_b)})

    # POSNoise with cache (scratch only)
    cpath = args.cache / f"posnoise-{args.population}.pkl"
    masked: dict[str, str] = pickle.loads(cpath.read_bytes()) if cpath.exists() else {}
    todo = [i for i in (*ref_ids, *val_ids) if i not in masked]
    t0 = time.perf_counter()
    if todo:
        pn = PosNoise(args.posnoise_dir / "posnoise/pattern_list/POSNoise_PatternList_En_v2.1.txt")
        masked.update(zip(todo, pn.mask_many([text_of[i] for i in todo]), strict=True))
        cpath.write_bytes(pickle.dumps(masked))
    posnoise_s = time.perf_counter() - t0
    from lambdag import LambdaGMethod

    pre = LambdaGMethod(
        basis="tokens", order=ORDER, smoothing="kneser_ney", lowercasing=False,
        sentenize=True, num_references=1,
    )._preprocess_text  # fmt: skip
    sents = {i: pre(masked[i]) for i in (*ref_ids, *val_ids)}
    ref = [s for i in ref_ids for s in sents[i]]

    # group pairs by known side; questioned union
    groups: dict[str, dict[str, Any]] = {}
    for p in recs:
        key = hashlib.sha256("\x1f".join(p.message_ids_a).encode()).hexdigest()[:16]
        g = groups.setdefault(key, {"known": p.message_ids_a, "q": set(), "pairs": []})
        g["q"].update(p.message_ids_b)
        g["pairs"].append(p)
    keys = sorted(groups)
    if args.max_groups:
        keys = keys[: args.max_groups]
    jobs = []
    for k in keys:
        g = groups[k]
        g["qlist"] = sorted(g["q"])
        jobs.append((k, [sents[i] for i in g["known"]], [sents[i] for i in g["qlist"]]))
    print(
        f"{len(recs)} pairs, {len(groups)} known sides, scoring {len(jobs)}; ref sents {len(ref)}"
    )
    contrib: dict[str, dict[str, float]] = {}
    secs: dict[str, float] = {}
    t1 = time.perf_counter()
    with mp.get_context("fork").Pool(args.workers, _init_worker, (ref, args.r)) as pool:
        for n, (k, vals, s) in enumerate(pool.imap_unordered(_score_group, jobs, chunksize=1)):
            contrib[k] = dict(zip(groups[k]["qlist"], vals, strict=True))
            secs[k] = s
            if n % 100 == 0:
                print(f"{n}/{len(jobs)} groups, {time.perf_counter() - t1:.0f}s", flush=True)
    wall = time.perf_counter() - t1

    rows, grows = [], []
    for k in keys:
        g = groups[k]
        for p in g["pairs"]:
            qtok = sum(len(s) for i in p.message_ids_b for s in sents[i])
            ktok = sum(len(s) for i in p.message_ids_a for s in sents[i])
            lg = float(sum(contrib[k][i] for i in p.message_ids_b))
            rows.append(
                {
                    "pair_id": p.pair_id,
                    "half": int(want[p.pair_id]),
                    "group": k,
                    "lambdag": lg,
                    "lambdag_sqrt": lg / np.sqrt(qtok) if qtok else float("nan"),
                    "questioned_tokens": qtok,
                    "known_tokens": ktok,
                    "known_sentences": sum(len(sents[i]) for i in p.message_ids_a),
                }
            )
        grows.append(
            {"group": k, "seconds": secs[k], "n_pairs": len(g["pairs"]),
             "n_questioned_messages": len(g["qlist"])}
        )  # fmt: skip
    scores = pd.DataFrame(rows)
    spec = {
        "population": args.population,
        "val_run": val_run.name,
        "val_predictions_sha256": salt,
        "pair_manifest_hash": run_manifest["pair_manifest_hash"],
        "known_sizes": list(pop["known_sizes"]),
        "order": ORDER,
        "r": args.r,
        "ref_per_author": args.ref_per_author,
        "seed": SEED,
        "max_groups": args.max_groups,
    }
    h = hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()[:8]
    out = args.artifacts / "analyses" / f"r6_lambdag-{args.population}-{h}"
    out.mkdir(parents=True, exist_ok=True)
    scores.to_parquet(out / "scores.parquet", index=False)
    pd.DataFrame(grows).to_parquet(out / "groups.parquet", index=False)
    import lambdag
    import spacy

    write_json(
        out / "meta.json",
        {
            "spec": spec,
            "score_semantics": "uncalibrated lambdaG (log10 grammar-model likelihood ratio sum)",
            "software": {
                "lambdag": "0.2.0 (PyPI wheel sha256 a42988ec5a30860c5f4edfc4556d12cb83710657"
                "142ab93d526bd19ad0d1465f; code read before use)",
                "lambdag_file": lambdag.__file__,
                "spacy": spacy.about.__version__,
                "spacy_model": "en_core_web_sm 3.8.0 (wheel sha256 1932429db727d4bff3deed6b34c"
                "fc05df17794f4a52eeb26cf8928f7c1a0fb85)",
                "posnoise": "github.com/Halvani/POSNoise @4b0d982272dc3d521f90cf86397553f42c7b207f;"
                " pattern list En v2.1 sha256 fcdc7babf5ad8c3ac4f8942cd6b63829f1a57afb17a84b75874"
                "021ef11293934; algorithm re-implemented in this script (core.py read)",
            },
            "counts": {
                "pairs_scored": len(scores),
                "known_sides": len(keys),
                "reference_messages": len(ref_ids),
                "reference_sentences": len(ref),
                "reference_train_authors": len(train_by_author),
                "val_messages_masked": len(val_ids),
            },
            "timing": {
                "posnoise_seconds_this_call": posnoise_s,
                "posnoise_messages_this_call": len(todo),
                "lambdag_wall_seconds": wall,
                "workers": args.workers,
                "group_seconds_p50": float(np.median(list(secs.values()))),
                "group_seconds_p95": float(np.quantile(list(secs.values()), 0.95)),
            },
        },
    )
    write_checksums(out)
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
