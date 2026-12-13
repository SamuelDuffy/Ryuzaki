"""R2: compare score-to-LR calibrators for the deployed LUAR scores (plan: docs/notes/R2-plan.md).

Validation data only (val runs of the deployed registers; the sealed test split is never read).
Fused score s = deployed fusion (fit_policy with build_profile's frozen recipe). Calibrators are
fit on one salted author half of val and applied to the other (2-fold author cross-fit; the
deployed direction H0 -> H1 is also reported). Output: artifacts/analyses/r2_calibration-<hash>/.
No message text is read or written; author IDs are not written (counts only).

OMP_NUM_THREADS=2 uv run python scripts/r2_calibration_compare.py
"""

from __future__ import annotations

import hashlib
import math
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression  # type: ignore[import-untyped]
from textstyle_core.calibration import ScoreCalibrator, cllr, cllr_min
from textstyle_eval.artifacts.compute import by_unit
from textstyle_eval.artifacts.io import canonical_json, sha256_file, write_checksums, write_json
from textstyle_eval.fusion_run import _features, _sizes, _wide, fit_policy
from textstyle_eval.metrics import PairSet, tpr_at_fpr

sys.path.insert(0, str(Path(__file__).parent))
from build_profile import POLICY_KW, REGISTERS

RUNS = Path("artifacts/runs")
OUT = Path("artifacts/analyses")
LN10 = math.log(10.0)
B, SEED, MIN_Q = 1000, 0, 5
SNORM_RUN = {"forum": "x5_reddit_questioned-bb711d98-a18dab61"}  # same val pairs, E2 identical


class BiGauss:
    """Equal-variance two-Gaussian score model: log LR is linear in s."""

    def fit(self, s: np.ndarray, y: np.ndarray) -> BiGauss:
        s1, s0 = s[y == 1], s[y == 0]
        self.m1, self.m0 = float(s1.mean()), float(s0.mean())
        n1, n0 = s1.size, s0.size
        self.v = float((((s1 - self.m1) ** 2).sum() + ((s0 - self.m0) ** 2).sum()) / (n1 + n0 - 2))
        return self

    def log10_lr(self, s: np.ndarray) -> np.ndarray:
        nat = (self.m1 - self.m0) / self.v * (s - 0.5 * (self.m1 + self.m0))
        return np.asarray(nat / LN10)


class DirectLogistic:
    """Logistic regression with the deployed size terms, fit directly on calibration pairs
    (used for S-norm (c) and its raw-E2 control (a2)); prior log-odds removed to give an LR."""

    def __init__(self, comp: str) -> None:
        self.comp = comp

    def fit(self, df: pd.DataFrame, y: np.ndarray) -> DirectLogistic:
        x, _ = _features(df, [self.comp], True)
        self.mu, self.sd = x.mean(0), x.std(0)
        self.m = LogisticRegression(C=1e6, max_iter=5000).fit((x - self.mu) / self.sd, y)
        self.prior = math.log((y == 1).sum() / (y == 0).sum())
        return self

    def log10_lr(self, df: pd.DataFrame) -> np.ndarray:
        x, _ = _features(df, [self.comp], True)
        return np.asarray((self.m.decision_function((x - self.mu) / self.sd) - self.prior) / LN10)


def _fit_apply(
    fit_df: pd.DataFrame, fit_s: np.ndarray, app_df: pd.DataFrame, app_s: np.ndarray, snorm: bool
) -> dict[str, np.ndarray]:
    y = fit_df["label"].to_numpy(int)
    out = {
        "a_platt": ScoreCalibrator("platt", population="r2").fit(fit_s, y).log10_lr(app_s),
        "b_isotonic": ScoreCalibrator("isotonic", population="r2").fit(fit_s, y).log10_lr(app_s),
        "d_bigauss": BiGauss().fit(fit_s, y).log10_lr(app_s),
    }
    if snorm:
        out["a2_direct_logistic_E2"] = DirectLogistic("E2").fit(fit_df, y).log10_lr(app_df)
        out["c_snorm_logistic"] = DirectLogistic("E2sn").fit(fit_df, y).log10_lr(app_df)
    return out


def _cond(df: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    k, q = _sizes(df)
    return np.array([str(a) if a == b else f"{a}vs{b}" for a, b in zip(k, q, strict=True)]), q


def _sampler(a: np.ndarray, b: np.ndarray):  # type: ignore[no-untyped-def]
    authors, inv = np.unique(np.concatenate([a, b]), return_inverse=True)
    n = a.size
    ia, ib = inv[:n], inv[n:]
    same = ia == ib

    def sample(rng: np.random.Generator) -> np.ndarray:
        m = np.bincount(rng.integers(0, authors.size, authors.size), minlength=authors.size)
        return np.repeat(np.arange(n), np.where(same, m[ia], m[ia] * m[ib]))

    return sample


def _safe_cllr(llr: np.ndarray, y: np.ndarray) -> float | None:
    if (y == 1).sum() < 2 or (y == 0).sum() < 2:
        return None
    return float(cllr(llr, y))


def _analyse(df: pd.DataFrame, lrs: dict[str, np.ndarray], tag: str) -> dict[str, Any]:
    """df: evaluated pairs (gated q >= MIN_Q) with label, authors, stratum; lrs aligned."""
    y = df["label"].to_numpy(int)
    u = by_unit(df)
    a, b = u["author_a"].to_numpy(str), u["author_b"].to_numpy(str)
    cond, _ = _cond(df)
    conds = ["pooled", *sorted(set(cond), key=lambda c: (len(c), c))]
    masks = {c: np.ones(len(df), bool) if c == "pooled" else cond == c for c in conds}
    methods = list(lrs)
    res: dict[str, Any] = {"conditions": {}}
    for c in conds:
        m = masks[c]
        row: dict[str, Any] = {
            "n_pairs": int(m.sum()),
            "n_pos": int(y[m].sum()),
            "n_neg": int((y[m] == 0).sum()),
            "n_authors": len(set(a[m]) | set(b[m])),
            "methods": {},
        }
        for meth in methods:
            llr = lrs[meth][m]
            cl = _safe_cllr(llr, y[m])
            cm = float(cllr_min(llr, y[m])) if cl is not None else None
            row["methods"][meth] = {
                "cllr": cl,
                "cllr_min": cm,
                "cllr_cal": None if cl is None or cm is None else cl - cm,
                "log10_lr_min": float(llr.min()),
                "log10_lr_p01": float(np.quantile(llr, 0.01)),
                "log10_lr_p99": float(np.quantile(llr, 0.99)),
                "log10_lr_max": float(llr.max()),
            }
        res["conditions"][c] = row
    # paired author-grouped bootstrap of Cllr(method) - Cllr(a_platt), same replicates for all
    sample = _sampler(a, b)
    rng = np.random.default_rng(SEED)
    reps: dict[tuple[str, str], list[float]] = {}
    for _ in range(B):
        idx = sample(rng)
        yi = y[idx]
        for c in conds:
            mi = masks[c][idx]
            if (yi[mi] == 1).sum() < 2 or (yi[mi] == 0).sum() < 2:
                continue
            base = cllr(lrs["a_platt"][idx][mi], yi[mi])
            for meth in methods:
                if meth != "a_platt":
                    d = cllr(lrs[meth][idx][mi], yi[mi]) - base
                    reps.setdefault((c, meth), []).append(d)
    for c in conds:
        for meth in methods:
            if meth == "a_platt":
                continue
            v = np.asarray(reps.get((c, meth), []))
            pt_m = res["conditions"][c]["methods"][meth]["cllr"]
            pt_a = res["conditions"][c]["methods"]["a_platt"]["cllr"]
            ok = v.size >= 0.95 * B and pt_m is not None and pt_a is not None
            res["conditions"][c]["methods"][meth]["diff_vs_a"] = {
                "value": None if pt_m is None or pt_a is None else pt_m - pt_a,
                "ci_lower": float(np.quantile(v, 0.025)) if ok else None,
                "ci_upper": float(np.quantile(v, 0.975)) if ok else None,
                "valid_replicates": int(v.size),
                "status": "ok" if ok else "unavailable",
            }
    # project primary: TPR at FPR <= 5%, positives vs same-topic different-author negatives
    st = df["stratum"].to_numpy(str)
    keep = (y == 1) | (st == "negative_same_topic")
    res["tpr_at_fpr05_same_topic"] = {}
    for meth in methods:
        ps = PairSet.from_arrays(
            lrs[meth][keep],
            y[keep],
            a[keep],
            b[keep],
            score_semantics="calibrated_log10_likelihood_ratio",
            slice=f"{tag}:pos_vs_same_topic_neg",
        )
        rec = tpr_at_fpr(ps, 0.05)
        res["tpr_at_fpr05_same_topic"][meth] = {
            "value": rec.value,
            "status": rec.result_status,
            "n_authors": ps.n_authors,
            "n_pos": ps.n_pos,
            "n_neg": ps.n_neg,
        }
    return res


def main() -> int:
    spec: dict[str, Any] = {
        "version": "1",
        "B": B,
        "seed": SEED,
        "min_questioned": MIN_Q,
        "policy_kw": POLICY_KW,
        "registers": {},
    }
    report: dict[str, Any] = {"registers": {}}
    for reg, (train, val, population, reference) in REGISTERS.items():
        fp = fit_policy(RUNS / train, RUNS / val, ["E2"], population=population, **POLICY_KW)
        halves = [fp.cal_half.copy(), fp.eval_half.copy()]
        snorm = reg in SNORM_RUN
        spec["registers"][reg] = {
            "train": train,
            "val": val,
            "reference": reference,
            "val_predictions_sha256": sha256_file(RUNS / val / "predictions.parquet"),
            "snorm_run": SNORM_RUN.get(reg),
        }
        if snorm:
            sn = _wide(
                pd.read_parquet(RUNS / SNORM_RUN[reg] / "predictions.parquet"), ["E2", "E2sn"]
            )
            for h in halves:
                if not h.index.isin(sn.index).all():
                    raise ValueError("S-norm run lacks some val pairs")
                if not np.allclose(h["E2"].to_numpy(), sn.loc[h.index, "E2"].to_numpy()):
                    raise ValueError("S-norm run E2 scores differ from the val run")
                h["E2sn"] = sn.loc[h.index, "E2sn"].to_numpy()
        s = [fp.fusion.score(_features(h, ["E2"], True)[0]) for h in halves]
        # sanity: deployed calibrator equals our (a) fit on H0
        chk = fp.calibrator.log10_lr(s[1])
        scored = []
        for fit_i, app_i in ((0, 1), (1, 0)):
            lrs = _fit_apply(halves[fit_i], s[fit_i], halves[app_i], s[app_i], snorm)
            scored.append((halves[app_i], lrs))
        if not np.allclose(scored[0][1]["a_platt"], chk, atol=1e-6):
            raise ValueError(f"{reg}: (a) does not reproduce the deployed calibrator")
        reg_out: dict[str, Any] = {
            f"{name}_half_authors": len(set(by_unit(h).author_a) | set(by_unit(h).author_b))
            for name, h in (("calibration", halves[0]), ("evaluation", halves[1]))
        }
        # deployed direction, all conditions (for the reference-run sanity check), and gated
        h1, l1 = scored[0]
        ref = __import__("json").loads((RUNS / reference / "fusion.json").read_text())
        c1, _ = _cond(h1)
        y1 = h1["label"].to_numpy(int)
        reg_out["reference_check"] = {
            c: {
                "reference_cllr": ref["evaluation_half"][c]["cllr"],
                "r2_a_platt_cllr": _safe_cllr(l1["a_platt"][c1 == c], y1[c1 == c]),
            }
            for c in sorted(set(c1))
            if c in ref["evaluation_half"]
        }
        for tag, parts in (("deployed_direction", [scored[0]]), ("crossfit", scored)):
            df = pd.concat([p[0] for p in parts])
            lrs = {m: np.concatenate([p[1][m] for p in parts]) for m in parts[0][1]}
            _, q = _cond(df)
            g = q >= MIN_Q
            reg_out[tag] = _analyse(df[g], {m: v[g] for m, v in lrs.items()}, f"{reg}:{tag}")
        report["registers"][reg] = reg_out
        pc = reg_out["crossfit"]["conditions"]["pooled"]
        print(
            reg,
            "crossfit pooled authors",
            pc["n_authors"],
            {
                m: (
                    round(v["cllr"], 4),
                    v.get("diff_vs_a", {}).get("ci_lower"),
                    v.get("diff_vs_a", {}).get("ci_upper"),
                )
                for m, v in pc["methods"].items()
            },
        )
    aid = "r2_calibration-" + hashlib.sha256(canonical_json(spec).encode()).hexdigest()[:8]
    out = OUT / aid
    out.mkdir(parents=True, exist_ok=False)
    write_json(out / "report.json", {"analysis_id": aid, "spec": spec, **report})
    write_checksums(out)
    print("analysis:", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
