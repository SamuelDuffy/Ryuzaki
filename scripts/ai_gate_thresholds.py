"""Per-genre thresholds for the AI-assisted-text gate (X13 follow-up).

    uv run python scripts/ai_gate_thresholds.py data/models/ai_text_gate-<hash>.pkl

The X13 AI gate's single threshold did not transfer across genres (21% false flags on Enron
human text at 0.5, 2% on SMS). Here each genre gets its own threshold: the smallest tau with
at most 5% of HUMAN 10-message windows flagged, using CALIBRATION authors of that genre (the
register gate's "fit" part: train authors, or val half A for SMS/essays). The false-flag rate
is then re-measured on EVALUATION authors, and, where AI rewrites exist (Enron, SMS), the
detection rate of polish/regenerate windows at that genre's threshold is reported.
Test splits are never read. Counts/rates only -> <out>/ai_gate_thresholds-<hash8>/report.json.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import pickle
from pathlib import Path
from typing import Any

import numpy as np
from textstyle_eval.artifacts.io import write_json

HERE = Path(__file__).parent


def _load(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, HERE / f"{name}.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


rg = _load("register_gate")
aig = _load("ai_text_gate")
TARGET_FPR = 0.05  # per PAIR: the pipeline flags a pair if EITHER side is flagged
SIDE_FPR = 1 - (1 - TARGET_FPR) ** 0.5  # ~0.0253 per side
SIZES = (5, 10)  # side score = mean P(ai) over its 10-message windows (5 if the side is shorter)


def side_score(gate: Any, texts: list[str], ai_col: int) -> float:
    """The deployed side score (scoring_wiring uses the same rule)."""
    w = 10 if len(texts) >= 10 else 5
    wins = [texts[i : i + w] for i in range(0, len(texts) - w + 1, w)] or [texts]
    return float(gate.predict_proba(wins)[:, ai_col].mean())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("gate", type=Path)
    ap.add_argument("--out", type=Path, default=Path("artifacts/analyses"))
    a = ap.parse_args()
    with a.gate.open("rb") as f:
        gate = pickle.load(f)
    ai_col = gate.classes.index("ai")
    parts, _ = rg.collect()

    def p_ai(part: str, w: int) -> dict[str, np.ndarray]:
        out: dict[str, list[list[str]]] = {}
        for (reg, _), msgs in sorted(parts[part].items()):
            out.setdefault(reg, []).extend(rg._windows(msgs, w, 3))
        return {r: gate.predict_proba(ws)[:, ai_col] for r, ws in out.items() if ws}

    report: dict[str, Any] = {
        "gate": str(a.gate),
        "window_sizes": list(SIZES),
        "target_pair_fpr": TARGET_FPR,
        "side_fpr": SIDE_FPR,
        "genres": {},
    }
    for w in SIZES:
        cal, ev = p_ai("fit", w), p_ai("eval", w)
        for reg in sorted(cal):
            c = np.sort(cal[reg])
            tau = float(np.quantile(c, 1 - SIDE_FPR, method="higher"))
            e = ev.get(reg, np.array([]))
            g = report["genres"].setdefault(reg, {"tau": {}, "by_size": {}})
            g["tau"][str(w)] = tau
            g["by_size"][str(w)] = {
                "n_cal_windows": len(c),
                "cal_side_false_flag_rate": float((c > tau).mean()),
                "n_eval_windows": len(e),
                "eval_side_false_flag_rate": float((e > tau).mean()) if len(e) else None,
            }
    # Detection, with the deployed side-score rule, on X10b sides (eval authors of the AI gate).
    for ds, reg in (("enron", "email"), ("sms", "sms")):
        data = aig.load(ds)
        authors = sorted(x for x in data if x != "__salt__")
        if ds == "enron":
            authors = [x for x in authors if aig._half(x) == "B"]  # not used to fit the gate
        rates: dict[str, Any] = {}
        for mode in ("orig", "polish", "regenerate"):
            flags = []
            for x in authors:
                for side in ("known", "questioned"):
                    texts = data[x][side][mode]
                    tau = report["genres"][reg]["tau"]["10" if len(texts) >= 10 else "5"]
                    flags.append(side_score(gate, texts, ai_col) > tau)
            rates[mode] = {"n_sides": len(flags), "side_flag_rate": float(np.mean(flags))}
        report["genres"][reg][f"x10b_{ds}_detection"] = rates
    h = hashlib.sha256(json.dumps(report, sort_keys=True).encode()).hexdigest()[:8]
    out = a.out / f"ai_gate_thresholds-{h}"
    out.mkdir(parents=True, exist_ok=True)
    write_json(out / "report.json", report)
    print(out)
    print(json.dumps(report["genres"], indent=1)[:4000])


if __name__ == "__main__":
    main()
