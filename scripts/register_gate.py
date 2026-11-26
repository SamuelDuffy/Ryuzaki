"""Fit and validate the register/genre gate (textstyle_core.quality.register).

    uv run python scripts/register_gate.py [--out artifacts/analyses]

Registers and sources (sealed test splits are never read):
  forum         Reddit (convokit_subreddit)           fit: train authors   eval: val authors
  email         Enron, quote rules v2                  fit: train           eval: val
  irc           Ubuntu IRC                             fit: train           eval: val
  wiki_article  Wikipedia MAC, article namespace       fit: train           eval: val
  wiki_talk     Wikipedia MAC, talk namespaces         fit: train           eval: val
  sms           NUS SMS (no train split)               fit: val half A      eval: val half B
  essay         Riddell-Juola known writing (val only) fit: val half A      eval: val half B
A "window" is w consecutive messages of one author in one register.

Reports, on EVAL authors only:
  1. per-window register accuracy and confusion matrix (w = 5 and 10);
  2. pair-level flag rates at several thresholds:
     - same author, same register (should NOT flag: a false alarm costs an answer),
     - different authors, same register (should NOT flag),
     - same author, wiki article vs wiki talk (SHOULD flag: the X7 failure),
     - different registers across corpora (SHOULD flag).
Writes counts/rates only to <out>/register_gate-<hash8>/report.json; the fitted gate goes to
data/models/ (gitignored: its vocabulary is made of text fragments).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pickle
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
from textstyle_core.quality.register import REGISTER_GATE_VERSION, RegisterGate
from textstyle_core.schemas import Message
from textstyle_eval.artifacts.io import write_json
from textstyle_eval.runner.run import _build_dataset

CFG = "packages/eval/textstyle_eval/datasets/configs/"
SOURCES: list[tuple[str, str, Callable[[Message], str | None], bool]] = [
    # (name, config, register-of-message, has_train_split)
    ("reddit", CFG + "convokit_subreddit.yaml", lambda m: "forum", True),
    ("enron", CFG + "enron_email_adapt_q_v2.yaml", lambda m: "email", True),
    ("ubuntu", CFG + "ubuntu_irc.yaml", lambda m: "irc", True),
    (
        "mac",
        CFG + "mac_en_local23.yaml",
        lambda m: {"article": "wiki_article", "talk": "wiki_talk"}.get(m.topic or ""),
        True,
    ),
    ("sms", CFG + "nus_sms.yaml", lambda m: "sms", False),
    ("rj", CFG + "rj_adversarial.yaml", lambda m: "essay" if m.topic == "known" else None, False),
]
SEED = 13
FIT_WINDOWS_PER_AUTHOR = 4
FIT_WINDOWS_PER_REGISTER = 1500
THRESHOLDS = (0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9)


def _half(author: str) -> str:
    return "A" if int(hashlib.sha256(f"rg:{author}".encode()).hexdigest(), 16) % 2 == 0 else "B"


def _windows(msgs: list[Message], w: int, cap: int | None) -> list[list[str]]:
    msgs = sorted(msgs, key=lambda m: m.message_id)
    out = [[m.text for m in msgs[i : i + w]] for i in range(0, len(msgs) - w + 1, w)]
    return out[:cap] if cap else out


def collect() -> tuple[dict[str, dict[tuple[str, str], list[Message]]], dict[str, Any]]:
    """{'fit'|'eval': {(register, author): [messages]}} plus per-source counts."""
    parts: dict[str, dict[tuple[str, str], list[Message]]] = {
        "fit": defaultdict(list),
        "eval": defaultdict(list),
    }
    counts: dict[str, Any] = {}
    for name, cfg, reg_of, has_train in SOURCES:
        _, built = _build_dataset(Path(cfg), Path("."))
        n: defaultdict[str, int] = defaultdict(int)
        for m in built.messages:
            if m.split == "test":
                continue  # sealed
            reg = reg_of(m)
            if reg is None or not m.text.strip():
                continue
            if has_train:
                part = "fit" if m.split == "train" else "eval" if m.split == "val" else None
            else:
                part = (
                    None if m.split != "val" else ("fit" if _half(m.author_id) == "A" else "eval")
                )
            if part is None:
                continue
            parts[part][(reg, f"{name}:{m.author_id}")].append(m)
            n[part] += 1
        counts[name] = dict(n)
        print(f"{name}: {dict(n)}", flush=True)
    return parts, counts


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("artifacts/analyses"))
    args = ap.parse_args()
    rng = np.random.default_rng(SEED)
    parts, counts = collect()

    # ---- fit (w = 5: the smallest questioned size the policy accepts)
    by_reg: dict[str, list[list[str]]] = defaultdict(list)
    for (reg, _), msgs in sorted(parts["fit"].items()):
        by_reg[reg].extend(_windows(msgs, 5, FIT_WINDOWS_PER_AUTHOR))
    fit_x, fit_y = [], []
    for reg, ws in sorted(by_reg.items()):
        idx = rng.permutation(len(ws))[:FIT_WINDOWS_PER_REGISTER]
        fit_x += [ws[i] for i in idx]
        fit_y += [reg] * len(idx)
    gate = RegisterGate().fit(fit_x, fit_y)
    classes = gate.classes

    report: dict[str, Any] = {
        "version": REGISTER_GATE_VERSION,
        "source_counts": counts,
        "fit_windows_per_register": {r: fit_y.count(r) for r in classes},
        "window_accuracy": {},
        "pair_flag_rates": {},
    }
    # ---- 1. per-window accuracy on eval authors
    for w in (5, 10):
        xs, ys, authors = [], [], []
        for (reg, a), msgs in sorted(parts["eval"].items()):
            for win in _windows(msgs, w, 3):
                xs.append(win)
                ys.append(reg)
                authors.append(a)
        proba = gate.predict_proba(xs)
        pred = [classes[i] for i in proba.argmax(axis=1)]
        conf: dict[str, dict[str, int]] = {r: dict.fromkeys(classes, 0) for r in classes}
        for y, p in zip(ys, pred, strict=True):
            conf[y][p] += 1
        report["window_accuracy"][f"w{w}"] = {
            "n_windows": len(ys),
            "n_authors": len(set(authors)),
            "accuracy": float(np.mean([y == p for y, p in zip(ys, pred, strict=True)])),
            "per_register_recall": {r: conf[r][r] / max(1, sum(conf[r].values())) for r in classes},
            "confusion_true_by_pred": conf,
        }

    # ---- 2. pair-level flag rates (two disjoint windows of w messages)
    for w in (5, 10):
        groups: dict[str, list[tuple[list[str], list[str]]]] = defaultdict(list)
        eval_items = sorted(parts["eval"].items())
        wins = {key: _windows(msgs, w, 4) for key, msgs in eval_items}
        by_author_reg: dict[str, dict[str, list[list[str]]]] = defaultdict(dict)
        for (reg, a), ws in wins.items():
            by_author_reg[a][reg] = ws
        same_reg_lists: dict[str, list[tuple[str, list[list[str]]]]] = defaultdict(list)
        for (reg, a), ws in wins.items():
            if len(ws) >= 2:
                groups["same_author_same_register"].append((ws[0], ws[1]))
            if ws:
                same_reg_lists[reg].append((a, ws))
        for regs in by_author_reg.values():
            if regs.get("wiki_article") and regs.get("wiki_talk"):
                groups["same_author_article_vs_talk"].append(
                    (regs["wiki_article"][0], regs["wiki_talk"][0])
                )
        for reg, lst in same_reg_lists.items():
            for i in range(min(len(lst) - 1, 300)):
                groups[f"diff_author_same_register:{reg}"].append((lst[i][1][0], lst[i + 1][1][0]))
        regs_sorted = sorted(same_reg_lists)
        for i, r1 in enumerate(regs_sorted):
            for r2 in regs_sorted[i + 1 :]:
                l1, l2 = same_reg_lists[r1], same_reg_lists[r2]
                for j in range(min(len(l1), len(l2), 100)):
                    groups["different_register"].append((l1[j][1][0], l2[j][1][0]))
        res: dict[str, Any] = {}
        for gname, pairs in sorted(groups.items()):
            pk = gate.predict_proba([p[0] for p in pairs])
            pq = gate.predict_proba([p[1] for p in pairs])
            dist = 0.5 * np.abs(pk - pq).sum(axis=1)
            res[gname] = {
                "n_pairs": len(pairs),
                "flag_rate": {str(t): float((dist >= t).mean()) for t in THRESHOLDS},
                "median_distance": float(np.median(dist)),
            }
        dsr = [v for k, v in res.items() if k.startswith("diff_author_same_register")]
        res["diff_author_same_register:ALL"] = {
            "n_pairs": sum(v["n_pairs"] for v in dsr),
            "flag_rate": {
                str(t): float(
                    sum(v["flag_rate"][str(t)] * v["n_pairs"] for v in dsr)
                    / max(1, sum(v["n_pairs"] for v in dsr))
                )
                for t in THRESHOLDS
            },
        }
        report["pair_flag_rates"][f"w{w}"] = res

    h = hashlib.sha256(json.dumps(report, sort_keys=True).encode()).hexdigest()[:8]
    out = args.out / f"register_gate-{h}"
    out.mkdir(parents=True, exist_ok=True)
    write_json(out / "report.json", report)
    model_dir = Path("data/models")
    model_dir.mkdir(parents=True, exist_ok=True)
    with (model_dir / f"register_gate-{h}.pkl").open("wb") as f:
        pickle.dump(gate, f)
    print(out)
    for wk in ("w5", "w10"):
        acc = report["window_accuracy"][wk]
        print(
            w,
            "window accuracy",
            round(acc["accuracy"], 3),
            {k: round(v, 2) for k, v in acc["per_register_recall"].items()},
        )
        for g, v in report["pair_flag_rates"][wk].items():
            if not g.startswith("diff_author_same_register:") or g.endswith("ALL"):
                print("  ", g, v["n_pairs"], {t: round(r, 3) for t, r in v["flag_rate"].items()})


if __name__ == "__main__":
    main()
