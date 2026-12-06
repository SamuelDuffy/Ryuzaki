"""Build the deployable "luar" model profile for the API (W3-F).

    uv run python scripts/build_profile.py [--out data/models] [--with-candidate email_technical]

For each register with a validated W3-A run it refits, through the SAME code path as the
validation runs (textstyle_eval.fusion_run.fit_policy), the LUAR-only size-conditioned fusion,
Platt calibration and thresholds (slice_max + conformal_authors, >= 5 questioned messages;
author-counted rule adopted by the owner 2026-11-26):

  forum  Reddit train -> Reddit val calibration half        (W3-A run 5 LUAR-only)
  email  Enron v2 train -> Enron v2 val calibration half    (W3-A run 6 LUAR-only)
  sms    Reddit train -> NUS SMS val calibration half       (W3-A run 5 LUAR-only)
  irc    Ubuntu train -> Ubuntu val (X11) calibration half (W3-A chat run, 2026-11-25)

Declared-only variants (VARIANTS; W6 candidate, OPT-IN with --with-candidate <name>; the
default build leaves them out and reproduces the deployed profile): email_technical = ASF
train -> ASF val calibration half, reachable only when the examiner declares writing_register
"email_technical"; it uses the email AI-gate thresholds and carries its own report labels.

Each register also carries case-condition validation tables (textstyle_eval.case_validation:
decision and misleading-LR rates per known x questioned size, from the reference run's eval
half under these thresholds; report schema 1.2), and the profile bundles the register gate
(threshold 0.7: <=1% same-register false alarms in X13) and the
AI-assisted-text gate with per-genre, per-size thresholds (pair-level false flags <= 5%).
Registers without a calibrated policy (essay, wiki_*) are listed as unsupported, so
the API answers INCONCLUSIVE for them instead of borrowing another genre's calibration.

Writes data/models/profile-luar-<hash8>.pkl (gitignored: the gates' vocabularies are text
fragments) and artifacts/models/profile-luar-<hash8>.json (metadata only: sources, thresholds,
versions; no text).
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import pickle
from dataclasses import replace
from pathlib import Path
from typing import Any

import pandas as pd
from textstyle_eval.artifacts.compute import by_unit
from textstyle_eval.artifacts.io import sha256_file, write_json
from textstyle_eval.case_validation import condition_tables
from textstyle_eval.fusion_run import fit_policy

RUNS = Path("artifacts/runs")
LUAR_PARAMS = {"window_tokens": 1000000, "min_window_fraction": 0.0}
POLICY_KW: dict[str, Any] = {
    "min_questioned": 5,
    "size_features": True,
    "threshold_mode": "slice_max",
    "threshold_rank": "conformal_authors",
}
REGISTERS = {
    "forum": (
        "w3a_reddit_train-833970de-728df6a3",
        "w3a_reddit_val-6999bac0-728df6a3",
        "convokit_subreddit val calibration-half authors",
        "w3a_reddit_luar_q5_slicemax_auth-621179ac",
    ),
    "email": (
        "w3a_enron_v2_train-aa4c3c59-375f9185",
        "w3a_enron_v2_val-c8a1a926-375f9185",
        "enron_email val calibration-half authors (adaptation split, quote rules v2)",
        "w3a_enron_v2_luar_q5_slicemax_auth-c9166aee",
    ),
    "irc": (
        "w3a_ubuntu_train-96c3d34c-cb31e9ca",
        "x11_ubuntu_val-d2804431-cb31e9ca",
        "ubuntu_irc val calibration-half nicks",
        "w3a_ubuntu_luar_q5_slicemax_auth-2c2ccc16",
    ),
    "sms": (
        "w3a_reddit_train-833970de-728df6a3",
        "w3a_nus_val-cb82e57b-e8c5ee64",
        "nus_sms_corpus val calibration-half authors",
        "w3a_nus_luar_q5_slicemax_auth-c4c80bad",
    ),
}

# Size bands with their own calibration (W5, owner-approved 2026-11-27): used only when a case
# has at least min_known known AND min_questioned questioned messages; otherwise the register's
# default route above applies (known text subsampled to its calibrated maximum).
BANDS: dict[str, list[dict[str, Any]]] = {
    "irc": [
        {
            "train": "w5_ubuntu_big_train-15213ce8-f54d1e29",
            "val": "w5_ubuntu_big_val-ce3e9099-f54d1e29",
            "population": "ubuntu_irc val calibration-half nicks (100 known messages)",
            "reference": "w5_ubuntu_k100_luar_q5_slicemax_auth-b9d7a51d",
            "known_sizes": [100],
            "min_known": 100,
            # 100 known x 5 questioned failed the 5% false-SUPPORTS rule on validation (W5)
            "min_questioned": 10,
        }
    ],
}


# Registers reachable ONLY when the examiner declares them (W6, candidate, not frozen): a
# separate calibration population for a variant of a register-gate class. The register gate
# cannot tell the variant from its parent, so automatic detection never selects it; the
# variant also uses its parent's AI-gate thresholds (none were fitted on the variant).
VARIANTS: dict[str, dict[str, Any]] = {
    "email_technical": {
        "variant_of": "email",
        # re-run after the 2026-12-01 audit (unit-aware pairs and halves); the earlier
        # fda8d9ec runs / fb143e7b reference are superseded (docs/notes/W6.md)
        "train": "w6_asf_train-0e65b5ee-6a18eaf7",
        "val": "w6_asf_val-6e34fec6-6a18eaf7",
        # ", <n> authors" is appended from the reference run's fusion.json (and checked)
        "population": "ASF technical mailing lists, val calibration half",
        "reference": "w6_asf_luar_q5_slicemax_auth-423c2dd4",
        # the build refuses the candidate unless this per-cell validation passes on the cells
        # the route serves (_validation_passes)
        "validation": "artifacts/analyses/w6_cells-d5791eae/report.json",
        # OWNER DECISION 2026-12-02 (docs/notes/W6.md, "Second route"): require >= 10
        # questioned messages on this route. Chosen AFTER the validation showed 10x5 failing,
        # so it is post hoc there; the sealed test on the unused ASF test authors, judged on
        # 10x10 and 25x25 only, is the evidence. Fewer questioned messages -> INCONCLUSIVE
        # insufficient_questioned_text.
        "require_min_questioned": 10,
        # predeclared in docs/notes/W6.md; carried on every report this route produces
        "labels": [
            "Possible pretraining overlap: the technical-email calibration population (ASF "
            "mailing lists) is public web text that the LUAR encoder may have seen in "
            "pretraining, so its validation rates may be optimistic.",
            "Technical-email calibration (declared by the examiner): fitted on software-project "
            "mailing lists; for business email declare 'email' instead.",
            "The AI-text gate on this route uses the business-email thresholds; they were not "
            "measured on technical email.",
        ],
    },
}


def _size_range(fp: Any) -> dict[str, list[int]]:
    k = pd.concat([fp.cal_half, fp.eval_half])
    q = k.questioned_size.fillna(k.messages_per_side)
    return {
        "known": [int(k.messages_per_side.min()), int(k.messages_per_side.max())],
        "questioned": [int(q.min()), int(q.max())],
    }


def _check_reference(name: str, fp: Any, reference: str) -> None:
    ref = json.loads((RUNS / reference / "fusion.json").read_text())["thresholds"]
    if abs(ref["support_log10_lr"] - fp.policy.support_log10_lr) > 1e-9 or (
        abs(ref["inconsistent_log10_lr"] - fp.policy.inconsistent_log10_lr) > 1e-9
    ):
        raise SystemExit(f"{name}: refit thresholds differ from validated run {reference}")


def _variant_population(name: str, v: dict[str, Any]) -> str:
    """The population label with its calibration author count, read from the validated run."""
    n = json.loads((RUNS / v["reference"] / "fusion.json").read_text())["calibration"][
        "n_cal_authors"
    ]
    return f"{v['population']}, {int(n)} authors"


def _check_variant_authors(name: str, fp: Any, population: str) -> None:
    cal = by_unit(fp.cal_half)  # people (split units), not addresses
    n = len(set(cal.author_a) | set(cal.author_b))
    if not population.endswith(f", {n} authors"):
        raise SystemExit(f"{name}: refit calibration half has {n} authors, label says otherwise")


def _tables(fp: Any, reg: str, population: str, reference: str, min_q: int) -> Any:
    return condition_tables(
        by_unit(pd.read_parquet(RUNS / reference / "predictions.parquet")),
        support_log10_lr=fp.policy.support_log10_lr,
        inconsistent_log10_lr=fp.policy.inconsistent_log10_lr,
        min_questioned_messages=min_q,
        register=reg,
        population=population,
        run_id=reference,
    )


def _strip(fp: Any) -> Any:
    return replace(fp, cal_half=fp.cal_half.iloc[:0], eval_half=fp.eval_half.iloc[:0])


# Inputs are PINNED, never "newest by mtime": a git checkout resets mtimes, and choosing the
# latest file then picked an old-format AI-gate report for profile db84891f (found 2026-11-29).
ANALYSES = Path("artifacts/analyses")
STYLE_REPORT = ANALYSES / "x16_feature_explain-04604277/report.json"
TOPIC_REPORTS = {
    "forum": ANALYSES / "x18_topic_warning-forum-3c6312c2/report.json",
    "email": ANALYSES / "x18_topic_warning-email-17776c55/report.json",
    "irc": ANALYSES / "x18_topic_warning-irc-01425c0c/report.json",
    "sms": ANALYSES / "x18_topic_warning-sms-a03df5ac/report.json",
}
REGISTER_GATE_REPORT = ANALYSES / "register_gate-a058bfd7/report.json"
AI_GATE_THRESHOLDS = ANALYSES / "ai_gate_thresholds-aac7075f/report.json"  # per genre x window
AI_WINDOWS = {"5", "10"}  # the window sizes scoring_wiring looks up


def check_ai_thresholds(taus: dict[str, Any]) -> None:
    """Every genre needs a threshold per AI-gate window size, as the API reads them."""
    for genre, t in taus.items():
        if not isinstance(t, dict) or set(t) != AI_WINDOWS:
            raise SystemExit(f"AI-gate thresholds for {genre!r} must be keyed {sorted(AI_WINDOWS)}")


def style_feature_tables(report_path: Path) -> dict[str, dict[str, Any]]:
    """Per register, the readable features to show (X16): chosen on the select half of the
    validation authors AND confirmed on the held-out report half (AUC CI lower bound > 0.5)."""
    body = json.loads(report_path.read_text())
    out: dict[str, dict[str, Any]] = {}
    for reg, r in body["registers"].items():
        feats = []
        for name, v in r["features"].items():
            rep = v["report_half"]
            ci = rep["ci"] or [None, None]
            if not (v["selected"] and ci[0] is not None and ci[0] > 0.5):
                continue
            feats.append(
                {
                    "name": name,
                    "statistic": v["statistic"],
                    "auc": rep["auc"],
                    "auc_ci": ci,
                    "n_authors": rep["n_authors"],
                    "population_quantiles": v["population_quantiles"],
                    "within_q50": v["within_author_abs_diff_q50"],
                    "within_q90": v["within_author_abs_diff_q90"],
                }
            )
        feats.sort(key=lambda f: -f["auc"])
        out[reg] = {
            "source_analysis": str(report_path.parent),
            "population_quantile_levels": r["population_quantile_levels"],
            "features": feats,
        }
    return out


def topic_warning_tables(paths: list[Path]) -> dict[str, dict[str, Any]]:
    """Per register, the X18 topic-overlap table (cut-off from the calibration half, rates
    measured on the evaluation half). measurable = at least one false SUPPORTS observed."""
    out: dict[str, dict[str, Any]] = {}
    for p in paths:
        r = json.loads(p.read_text())
        e = r["eval"]
        out[r["register"]] = {
            "source_analysis": str(p.parent),
            "cutoff": r["cutoff"],
            "warned": e["false_supports_warned"],
            "not_warned": e["false_supports_not_warned"],
            "measurable": e["n_false_supports"] > 0,
        }
    return out


def _validation_passes(v: dict[str, Any]) -> bool:
    """The candidate's per-cell validation, judged on the cells its route can serve. With no
    questioned minimum this is the report's own verdict. With ``require_min_questioned`` the
    report's rows are re-judged on the cells with at least that many questioned messages
    (scripts/w6_cell_validation.verdict). That restriction is chosen after seeing the
    validation, so it is a precondition only; the sealed test is the evidence (docs/notes/W6.md)."""
    report = json.loads(Path(v["validation"]).read_text())
    if v["require_min_questioned"] is None:
        return report.get("passes") is True
    spec = importlib.util.spec_from_file_location(
        "w6_cell_validation", Path(__file__).with_name("w6_cell_validation.py")
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return bool(mod.verdict(report["cells"], int(v["require_min_questioned"]))["passes"])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("data/models"))
    ap.add_argument(
        "--with-candidate",
        action="append",
        default=[],
        choices=sorted(VARIANTS),
        help="include a declared-only candidate route (not frozen); default: none, which "
        "reproduces the deployed profile byte for byte",
    )
    a = ap.parse_args()
    policies: dict[str, Any] = {}
    meta_regs: dict[str, Any] = {}
    style = style_feature_tables(STYLE_REPORT)
    topic = topic_warning_tables([TOPIC_REPORTS[r] for r in REGISTERS])
    for reg, (train, val, population, reference) in REGISTERS.items():
        fp = fit_policy(RUNS / train, RUNS / val, ["E2"], population=population, **POLICY_KW)
        _check_reference(reg, fp, reference)
        size_range = _size_range(fp)
        tables = _tables(fp, reg, population, reference, fp.policy.min_questioned_messages)
        bands, meta_bands = [], []
        for b in BANDS.get(reg, []):
            bfp = fit_policy(
                RUNS / b["train"],
                RUNS / b["val"],
                ["E2"],
                population=b["population"],
                known_sizes=b["known_sizes"],
                **POLICY_KW,
            )
            _check_reference(f"{reg} band", bfp, b["reference"])
            btables = _tables(bfp, reg, b["population"], b["reference"], b["min_questioned"])
            common = {
                "min_known": b["min_known"],
                "min_questioned": b["min_questioned"],
                "size_range": _size_range(bfp),
                "case_validation": btables,
            }
            bands.append({"fitted": _strip(bfp), **common})
            meta_bands.append(
                {
                    "train_run": b["train"],
                    "val_run": b["val"],
                    "validated_reference_run": b["reference"],
                    "population": b["population"],
                    "support_log10_lr": bfp.policy.support_log10_lr,
                    "inconsistent_log10_lr": bfp.policy.inconsistent_log10_lr,
                    **common,
                }
            )
        policies[reg] = {
            "fitted": _strip(fp),
            "size_range": size_range,
            "case_validation": tables,
            "style_features": style.get(reg),
            "topic_warning": topic.get(reg),
            "bands": bands,
        }
        meta_regs[reg] = {
            "train_run": train,
            "val_run": val,
            "validated_reference_run": reference,
            "population": population,
            "support_log10_lr": fp.policy.support_log10_lr,
            "inconsistent_log10_lr": fp.policy.inconsistent_log10_lr,
            "min_questioned_messages": fp.policy.min_questioned_messages,
            "size_range": size_range,
            "case_validation": tables,
            "style_features": style.get(reg),
            "topic_warning": topic.get(reg),
            "bands": meta_bands,
        }
    for reg in sorted(set(a.with_candidate)):
        v = VARIANTS[reg]
        if not _validation_passes(v):
            raise SystemExit(f"{reg}: per-cell validation {v['validation']} does not pass")
        population = _variant_population(reg, v)
        fp = fit_policy(
            RUNS / v["train"], RUNS / v["val"], ["E2"], population=population, **POLICY_KW
        )
        _check_reference(reg, fp, v["reference"])
        _check_variant_authors(reg, fp, population)
        if v["require_min_questioned"] is not None:
            fp = replace(
                fp, policy=replace(fp.policy, min_questioned_messages=v["require_min_questioned"])
            )
        size_range = _size_range(fp)
        tables = _tables(fp, reg, population, v["reference"], fp.policy.min_questioned_messages)
        policies[reg] = {
            "fitted": _strip(fp),
            "size_range": size_range,
            "case_validation": tables,
            "style_features": None,  # no X16 table for this population
            "topic_warning": None,  # no X18 table for this population
            "bands": [],
            "variant_of": v["variant_of"],
            "labels": list(v["labels"]),
        }
        meta_regs[reg] = {
            "train_run": v["train"],
            "val_run": v["val"],
            "validated_reference_run": v["reference"],
            "population": population,
            "support_log10_lr": fp.policy.support_log10_lr,
            "inconsistent_log10_lr": fp.policy.inconsistent_log10_lr,
            "min_questioned_messages": fp.policy.min_questioned_messages,
            "require_min_questioned": v["require_min_questioned"],
            "size_range": size_range,
            "case_validation": tables,
            "style_features": None,
            "topic_warning": None,
            "bands": [],
            "variant_of": v["variant_of"],
            "declared_only": True,
            "labels": list(v["labels"]),
        }
    rg_report = REGISTER_GATE_REPORT
    ai_thr = AI_GATE_THRESHOLDS
    ai_thr_body = json.loads(ai_thr.read_text())
    rg_pkl = Path(f"data/models/{rg_report.parent.name}.pkl")
    ai_pkl = Path(ai_thr_body["gate"])
    with rg_pkl.open("rb") as f:
        register_gate = pickle.load(f)
    with ai_pkl.open("rb") as f:
        ai_gate = pickle.load(f)
    bundle = {
        "profile": "luar",
        "comparator": {"id": "E2", "kind": "luar", "params": LUAR_PARAMS},
        "policies": policies,
        "register_gate": register_gate,
        "register_gate_threshold": 0.7,
        "ai_gate": ai_gate,
        "ai_gate_thresholds": {r: v["tau"] for r, v in ai_thr_body["genres"].items()},
    }
    check_ai_thresholds(bundle["ai_gate_thresholds"])
    meta = {
        "profile": "luar",
        "comparator": bundle["comparator"],
        "registers": meta_regs,
        "unsupported_registers": sorted(set(ai_thr_body["genres"]) - set(REGISTERS)),
        "register_gate": {
            "report": str(rg_report),
            "model_sha256": sha256_file(rg_pkl),
            "threshold": 0.7,
        },
        "ai_gate": {
            "thresholds_report": str(ai_thr),
            "model_sha256": sha256_file(ai_pkl),
            "per_genre_tau": bundle["ai_gate_thresholds"],
        },
        "sides": "file A = known writing, file B = questioned writing",
    }
    h = hashlib.sha256(json.dumps(meta, sort_keys=True).encode()).hexdigest()[:8]
    a.out.mkdir(parents=True, exist_ok=True)
    pkl = a.out / f"profile-luar-{h}.pkl"
    with pkl.open("wb") as f:
        pickle.dump(bundle, f)
    meta["bundle_sha256"] = sha256_file(pkl)
    meta_path = Path("artifacts/models") / f"profile-luar-{h}.json"
    meta_path.parent.mkdir(parents=True, exist_ok=True)
    write_json(meta_path, meta)
    print(pkl)
    print(meta_path)


if __name__ == "__main__":
    main()
