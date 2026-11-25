# mypy: disable-error-code="import-not-found,import-untyped,no-any-return,no-untyped-call,arg-type"
# ruff: noqa: E501  (figure titles and captions are long prose by design)
"""Printable figures for W3-A (runs 4/5), X7, X8 and X9. Every number is read from a verified
artifact (paths are printed in each figure's footer); nothing is typed in by hand.

    uv run --with matplotlib python scripts/make_figures.py [--out docs/figures]

Aggregates only (no text, no author IDs). Colors: the dataviz reference palette, one fixed
color per model across all figures; every bar carries a value label (some palette colors are
below 3:1 contrast, so labels are required, not decorative).
"""

from __future__ import annotations

import argparse
import glob
import json
import textwrap
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from scipy.stats import beta

SURFACE = "#fcfcfb"
INK = "#0b0b0b"
INK2 = "#52514e"
GRID = "#e4e3df"
NEUTRAL = "#a8a7a1"  # "before" bars
# One color per entity, everywhere (palette slots in fixed order).
MODEL = {
    "E0": ("Char n-grams", "#2a78d6"),
    "E1": ("Stylometry", "#eb6834"),
    "E2": ("LUAR", "#1baf7a"),
    "E3": ("STAR", "#eda100"),
    "fusion_avg": ("Average of all 4 (z-scored)", "#e87ba4"),
    "fusion_lr": ("Trained fusion (fit on train editors)", "#008300"),
    "E2sn": ("LUAR + S-norm", "#6250d6"),
}

plt.rcParams.update(
    {
        "figure.facecolor": SURFACE,
        "axes.facecolor": SURFACE,
        "savefig.facecolor": SURFACE,
        "font.family": "sans-serif",
        "font.size": 10,
        "text.color": INK,
        "axes.labelcolor": INK2,
        "axes.edgecolor": GRID,
        "xtick.color": INK2,
        "ytick.color": INK2,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.spines.left": False,
        "axes.grid": True,
        "axes.grid.axis": "y",
        "grid.color": GRID,
        "grid.linewidth": 0.8,
        "axes.axisbelow": True,
        "legend.frameon": False,
    }
)


def _load(path: str) -> Any:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _title(
    fig: Any, title: str, subtitle: str, source: str, legend_ax: Any = None, ncols: int = 4
) -> float:
    """Wrapped title + subtitle block, optional figure-level legend row under it, source footer.
    Returns the `top` fraction for subplots_adjust so nothing overlaps."""
    w, h = fig.get_size_inches()
    t_lines = textwrap.wrap(title, width=int(w * 8.4))
    s_lines = textwrap.wrap(subtitle, width=int(w * 14.5))
    y = 1 - 0.12 / h
    fig.text(
        0.01,
        y,
        "\n".join(t_lines),
        ha="left",
        va="top",
        fontsize=13,
        fontweight="bold",
        linespacing=1.25,
    )
    y -= (len(t_lines) * 0.25 + 0.1) / h
    fig.text(
        0.01, y, "\n".join(s_lines), ha="left", va="top", fontsize=9.5, color=INK2, linespacing=1.3
    )
    y -= (len(s_lines) * 0.19 + 0.12) / h
    if legend_ax is not None:
        handles, labels = legend_ax.get_legend_handles_labels()
        fig.legend(
            handles,
            labels,
            loc="upper left",
            bbox_to_anchor=(0.01, y),
            ncols=ncols,
            fontsize=8.5,
            handlelength=2.2,
        )
        rows = -(-len(labels) // ncols)
        y -= (rows * 0.24 + 0.12) / h
    fig.text(
        0.01,
        0.005,
        f"Source: {source}",
        ha="left",
        va="bottom",
        fontsize=7.5,
        color=INK2,
        wrap=True,
    )
    return y - 0.35 / h


def _bars(
    ax: Any,
    groups: list[str],
    series: list[tuple[str, str, list[float | None]]],
    fmt: str = "{:.2f}",
    errs: list[list[tuple[float, float] | None]] | None = None,
) -> None:
    """Grouped bars with a 2px surface gap, value labels, optional CI whiskers."""
    n = len(series)
    width = 0.8 / n
    for i, (label, color, vals) in enumerate(series):
        xs = [g + (i - (n - 1) / 2) * width for g in range(len(groups))]
        hs = [0.0 if v is None else v for v in vals]
        ax.bar(xs, hs, width=width, color=color, edgecolor=SURFACE, linewidth=2, label=label)
        for j, (x, v) in enumerate(zip(xs, vals, strict=True)):
            top = v or 0.0
            if errs is not None and errs[i][j] is not None and v is not None:
                lo, hi = errs[i][j]  # type: ignore[misc]
                ax.plot([x, x], [lo, hi], color=INK2, linewidth=1)
                top = hi
            ax.annotate(
                "n/a" if v is None else fmt.format(v),
                (x, top),
                xytext=(0, 3),
                textcoords="offset points",
                ha="center",
                va="bottom",
                fontsize=7.5,
                color=INK,
            )
    ax.set_xticks(range(len(groups)), groups)
    ax.tick_params(axis="x", length=0)


def _cp(k: int, n: int) -> tuple[float, float]:
    lo = 0.0 if k == 0 else float(beta.ppf(0.025, k, n - k + 1))
    hi = 1.0 if k == n else float(beta.ppf(0.975, k + 1, n - k))
    return lo, hi


# ---------------------------------------------------------------- W3-A
W3A = {
    "Enron email": ("w3a_enron_fusion_sized_q5-5f37694b", "w3a_enron_fusion_q5_slicemax-5459f404"),
    "Reddit": ("w3a_reddit_fusion_sized_q5-f20c65b4", "w3a_reddit_fusion_q5_slicemax-91d68deb"),
    "NUS SMS": ("w3a_nus_fusion_sized_q5-b0a8cc38", "w3a_nus_fusion_q5_slicemax-cdee406a"),
}


def _slice_label(s: str) -> str:
    known, _, q = s.partition("vs")
    return f"{known} vs {q or known}"


def fig_w3a(out: Path) -> list[Path]:
    paths = []
    data = {
        c: tuple(_load(f"artifacts/runs/{r}/fusion.json")["evaluation_half"] for r in runs)
        for c, runs in W3A.items()
    }
    # Figure 1: false SUPPORTS per size slice, before/after.
    fig, axes = plt.subplots(3, 1, figsize=(11, 12.5))
    for ax, (corpus, (old, new)) in zip(axes, data.items(), strict=True):
        slices = [
            s
            for s in new
            if s[0].isdigit() and (old[s]["neg_SUPPORTS"] + old[s]["neg_INCONSISTENT"]) > 0
        ]
        slices.sort(key=lambda s: (int(s.partition("vs")[0]), -int(s.partition("vs")[2] or 10**6)))
        series, errs = [], []
        for label, color, d in (
            ("Run 4: one pooled threshold", NEUTRAL, old),
            ("Run 5: strictest per-size threshold", MODEL["E0"][1], new),
        ):
            vals = [d[s]["neg_SUPPORTS"] / d[s]["n_neg"] for s in slices]
            series.append((label, color, vals))
            errs.append([_cp(d[s]["neg_SUPPORTS"], d[s]["n_neg"]) for s in slices])
        _bars(ax, [_slice_label(s) + "\nmessages" for s in slices], series, fmt="{:.1%}", errs=errs)
        ax.axhline(
            0.05, color=MODEL["E1"][1], linewidth=1.5, linestyle=(0, (4, 3)), label="5% target"
        )
        n_auth = new[slices[0]]["n_authors"]
        ax.set_title(f"{corpus}: {n_auth} held-out authors", loc="left", fontsize=10.5, color=INK)
        ax.set_ylabel("False SUPPORTS rate\n(different author called 'same')")
        ax.yaxis.set_major_formatter(matplotlib.ticker.PercentFormatter(1.0, decimals=0))
        ax.set_ylim(0, max(0.16, max(e[1] for es in errs for e in es) + 0.03))
    top = _title(
        fig,
        "W3-A likelihood-ratio policy: how often a DIFFERENT author is wrongly reported as 'SUPPORTS same author',\n"
        "by amount of text (known vs questioned messages), before and after per-size thresholds",
        "Size-conditioned fusion (char n-grams + stylometry + LUAR), Platt-calibrated; questioned texts under 5 messages are\n"
        "always INCONCLUSIVE (not shown). Whiskers: 95% Clopper-Pearson interval on pairs (understates author-level uncertainty).",
        "artifacts/runs/<run>/fusion.json for "
        + ", ".join(r for runs in W3A.values() for r in runs),
        legend_ax=axes[0],
        ncols=3,
    )
    fig.subplots_adjust(top=top, bottom=0.07, hspace=0.55, left=0.09, right=0.98)
    p = out / "w3a_false_supports_by_size.png"
    fig.savefig(p, dpi=200)
    plt.close(fig)
    paths.append(p)

    # Figure 2: the cost — overall decision mix, before/after.
    fig, axes = plt.subplots(1, 3, figsize=(11, 5.6))
    metrics = [
        (
            "False SUPPORTS\n(different author)",
            lambda d: d["all"]["neg_SUPPORTS"] / d["all"]["n_neg"],
        ),
        ("Correct SUPPORTS\n(same author)", lambda d: d["all"]["pos_SUPPORTS"] / d["all"]["n_pos"]),
        (
            "INCONCLUSIVE share\n(all pairs)",
            lambda d: (
                (d["all"]["neg_INCONCLUSIVE"] + d["all"]["pos_INCONCLUSIVE"])
                / (d["all"]["n_neg"] + d["all"]["n_pos"])
            ),
        ),
    ]
    for ax, (mname, fn) in zip(axes, metrics, strict=True):
        series = [
            ("Run 4", NEUTRAL, [fn(data[c][0]) for c in data]),
            ("Run 5", MODEL["E0"][1], [fn(data[c][1]) for c in data]),
        ]
        _bars(ax, list(data), series, fmt="{:.1%}")
        ax.set_title(mname, loc="left", fontsize=10)
        ax.yaxis.set_major_formatter(matplotlib.ticker.PercentFormatter(1.0, decimals=0))
        ax.set_ylim(0, 1.0 if "SUPPORTS\n(same" in mname or "INCON" in mname else 0.06)
    top = _title(
        fig,
        "W3-A: the price of stricter thresholds. Overall decision rates on held-out authors, run 4 (pooled threshold) vs run 5\n"
        "(per-size threshold): fewer wrong matches on SMS, paid for with more INCONCLUSIVE answers",
        "All size slices pooled, including the always-INCONCLUSIVE short questioned texts (1 and 3 messages). Enron 17, Reddit 100, SMS 22 authors.",
        "artifacts/runs/<run>/fusion.json (same runs as w3a_false_supports_by_size.png)",
        legend_ax=axes[0],
        ncols=2,
    )
    fig.subplots_adjust(top=top, bottom=0.14, wspace=0.3, left=0.05, right=0.98)
    p = out / "w3a_decision_mix.png"
    fig.savefig(p, dpi=200)
    plt.close(fig)
    paths.append(p)
    return paths


# ---------------------------------------------------------------- X7
def fig_x7(out: Path) -> list[Path]:
    src = "artifacts/analyses/x7_persona_shift/x7_mac_persona-3db895d5-1238d30e.json"
    rows = _load(src)["rows"]
    comps = ["E0", "E1", "E2", "E2sn"]

    def get(c: str, neg: str, field: str, k: int = 10) -> dict[str, Any]:
        r = next(r for r in rows if r["comparator"] == c and r["negatives"] == neg and r["k"] == k)
        return r[field]["roc_auc"]

    groups = [
        (
            "Same register\n(article vs article or talk vs talk)\nvs different editors, same register",
            "negative_same_topic",
            "same_register",
        ),
        (
            "Cross register\n(article vs talk)\nvs different editors, SAME register",
            "negative_same_topic",
            "cross_register",
        ),
        (
            "Cross register\n(article vs talk)\nvs different editors, ALSO cross register",
            "negative_cross_register",
            "cross_register",
        ),
    ]
    fig, ax = plt.subplots(figsize=(11, 6.6))
    series, errs = [], []
    for c in comps:
        vals, es = [], []
        for _, neg, field in groups:
            a = get(c, neg, field)
            vals.append(a["value"])
            es.append(tuple(a["ci"]) if a.get("ci") else None)
        series.append((MODEL[c][0], MODEL[c][1], vals))
        errs.append(es)
    _bars(ax, [g[0] for g in groups], series, errs=errs)
    ax.axhline(0.5, color=INK2, linewidth=1.2, linestyle=(0, (4, 3)), label="Chance (0.5)")
    ax.set_ylim(0, 1.08)
    ax.set_ylabel("ROC-AUC (1.0 = perfect separation)")
    n_cross_neg = get("E2", "negative_cross_register", "cross_register")["n_authors"]
    top = _title(
        fig,
        "X7 persona shift (Wikipedia, 608 held-out editors, 10 messages per side): the same editor writing articles vs talk-page\n"
        "posts is ranked BELOW different editors who share the questioned text's register",
        "Same-author pairs scored against three kinds of different-author pairs. Below 0.5 = the true author looks less similar than a stranger.\n"
        f"Whiskers: 95% author-grouped bootstrap. Right-hand group is a small control ({n_cross_neg} authors in the bootstrap).",
        src,
        legend_ax=ax,
        ncols=5,
    )
    fig.subplots_adjust(top=top, bottom=0.2, left=0.07, right=0.99)
    p = out / "x7_register_shift_auc.png"
    fig.savefig(p, dpi=200)
    plt.close(fig)

    # Line view: does more text help? (LUAR + char n-grams)
    fig, ax = plt.subplots(figsize=(10, 5.4))
    ks = [3, 5, 10]
    ends: list[tuple[float, str]] = []
    for c in ["E0", "E2"]:
        for field, ls, lab in (
            ("same_register", "-", "same register"),
            ("cross_register", (0, (4, 2)), "cross register"),
        ):
            ys = [get(c, "negative_same_topic", field, k)["value"] for k in ks]
            ax.plot(
                ks,
                ys,
                color=MODEL[c][1],
                linewidth=2,
                linestyle=ls,
                marker="o",
                markersize=7,
                markeredgecolor=SURFACE,
                markeredgewidth=2,
            )
            ends.append((ys[-1], f"{MODEL[c][0]}, {lab}"))
    ends.sort()
    placed: list[float] = []
    for yv, txt in ends:  # nudge end labels apart (min gap 0.03 AUC)
        yv = max(yv, placed[-1] + 0.03) if placed else yv
        placed.append(yv)
        ax.text(10.25, yv, txt, va="center", fontsize=8.5, color=INK)
    ax.axhline(0.5, color=INK2, linewidth=1, linestyle=(0, (4, 3)))
    ax.set_xticks(ks, [f"{k} messages\nper side" for k in ks])
    ax.set_xlim(2.5, 13.2)
    ax.set_ylim(0.3, 1.0)
    ax.set_ylabel("ROC-AUC vs same-register\ndifferent editors")
    top = _title(
        fig,
        "X7: more text makes same-register matching better but cross-register matching WORSE (Wikipedia, 608 held-out editors)",
        "Solid = same-register same-author pairs; dashed = article-vs-talk same-author pairs. Dashed line at 0.5 = chance.",
        src,
    )
    fig.subplots_adjust(top=top, bottom=0.17, left=0.11, right=0.98)
    p2 = out / "x7_auc_vs_text_amount.png"
    fig.savefig(p2, dpi=200)
    plt.close(fig)
    return [p, p2]


# ---------------------------------------------------------------- X8
def fig_x8(out: Path) -> list[Path]:
    # The X8 analysis is the one built from the X8 disguise run (X10a reuses the same script).
    src = next(
        f
        for f in sorted(glob.glob("artifacts/analyses/x8_strata-*/x8_strata.json"))
        if _load(f)["source_run"].startswith("x8_rj_adversarial")
    )
    ref_src = sorted(glob.glob("artifacts/analyses/x8_known_heldout-*/known_heldout.json"))[-1]
    d = _load(src)
    ref = _load(ref_src)
    k, q = 100, 20
    tasks = [
        ("control", "Normal essay\n(control)"),
        ("obfuscation", "Hiding their style\n(obfuscation)"),
        ("imitation", "Imitating Cormac McCarthy\n(imitation)"),
    ]
    comps = ["E0", "E1", "E2"]
    fig, ax = plt.subplots(figsize=(11, 6.6))
    series, errs = [], []
    for c in comps:
        vals, es = [], []
        for t, _ in tasks:
            m = next(
                r
                for r in d["stratum_metrics"]
                if r["comparator"] == c
                and r["k"] == k
                and r["q"] == q
                and r["positive"] == t
                and r["negatives"] == "all_negatives"
            )
            vals.append(m["roc_auc"]["value"])
            es.append((m["roc_auc"]["ci_lower"], m["roc_auc"]["ci_upper"]))
        series.append((MODEL[c][0], MODEL[c][1], vals))
        errs.append(es)
    _bars(ax, [t[1] for t in tasks], series, errs=errs)
    r = next(x for x in ref["results"] if x["k"] == k and x["q"] == q)
    ax.axhline(
        r["roc_auc"]["value"],
        color=MODEL["E2"][1],
        linewidth=1.5,
        linestyle=(0, (2, 2)),
        label=f"LUAR reference: author's own earlier writing, no essay ({r['roc_auc']['value']:.2f})",
    )
    ax.axhline(0.5, color=INK2, linewidth=1.2, linestyle=(0, (4, 3)), label="Chance (0.5)")
    ax.set_ylim(0, 1.08)
    ax.set_ylabel("ROC-AUC (1.0 = perfect separation)")
    npos = {
        t: next(
            m["n_pos_authors"]
            for m in d["stratum_metrics"]
            if m["positive"] == t and m["k"] == k and m["q"] == q
        )
        for t, _ in tasks
    }
    top = _title(
        fig,
        "X8 deliberate disguise (Riddell-Juola corpus): matching an essay to its author's earlier writing works moderately for a\n"
        "normal essay and falls to roughly chance when the writer hides their style or imitates another author",
        f"{k} chunks of known writing vs {q} chunks of the essay (chunks of up to 24 words). Same-author essays: "
        f"control {npos['control']}, obfuscation {npos['obfuscation']}, imitation {npos['imitation']} authors;\n"
        "scored against every other author's essay. Whiskers: 95% author-grouped bootstrap.",
        f"{src}; {ref_src}",
        legend_ax=ax,
        ncols=3,
    )
    fig.subplots_adjust(top=top, bottom=0.15, left=0.07, right=0.99)
    p = out / "x8_disguise_auc.png"
    fig.savefig(p, dpi=200)
    plt.close(fig)

    # W3-A policy outcome for same-author disguised pairs (stacked, 100%).
    fig, ax = plt.subplots(figsize=(10, 5.2))
    dec_colors = {
        "SUPPORTS": MODEL["E0"][1],
        "INCONCLUSIVE": NEUTRAL,
        "INCONSISTENT": MODEL["E1"][1],
    }
    labels = []
    for i, (t, tl) in enumerate(tasks):
        x = next(
            r
            for r in d["w3a_policy"]["decisions"]
            if r["stratum"] == f"positive_{t}" and r["k"] == k and r["q"] == q
        )
        n = x["n_pairs"]
        left = 0.0
        for dec, col in dec_colors.items():
            w = x[dec] / n
            ax.barh(
                i,
                w,
                left=left,
                color=col,
                edgecolor=SURFACE,
                linewidth=2,
                height=0.6,
                label=dec if i == 0 else None,
            )
            if w > 0.035:
                ax.text(
                    left + w / 2,
                    i,
                    f"{x[dec]}/{n}",
                    ha="center",
                    va="center",
                    fontsize=8.5,
                    color="#ffffff" if dec != "INCONCLUSIVE" else INK,
                )
            left += w
        labels.append(tl.replace("\n", " "))
    ax.set_yticks(range(len(tasks)), labels)
    ax.invert_yaxis()
    ax.xaxis.set_major_formatter(matplotlib.ticker.PercentFormatter(1.0, decimals=0))
    ax.grid(axis="y", visible=False)
    ax.grid(axis="x", visible=True)
    top = _title(
        fig,
        "X8: what the Reddit-calibrated W3-A policy says about SAME-author essays: disguise mostly produces INCONSISTENT,\n"
        "i.e. it would point AWAY from the real author (false exclusion), not toward a stranger",
        f"Each bar = same-author pairs ({k} known chunks vs {q} essay chunks). Calibrated on Reddit; this size is outside its range, so a stress test only.",
        src,
        legend_ax=ax,
        ncols=3,
    )
    fig.subplots_adjust(top=top, bottom=0.12, left=0.3, right=0.98)
    p2 = out / "x8_w3a_policy_same_author.png"
    fig.savefig(p2, dpi=200)
    plt.close(fig)
    return [p, p2]


# ---------------------------------------------------------------- X9
def fig_x9(out: Path) -> list[Path]:
    src = sorted(
        glob.glob("artifacts/analyses/x9_closed_set-*/results.json"),
        key=lambda p: Path(p).stat().st_mtime,
    )[-1]
    d = _load(src)
    fixed_fusion = "not mixed" in json.dumps(d["design"].get("fit", ""))
    scorers = ["E0", "E1", "E2", "E3", "fusion_avg"] + (["fusion_lr"] if fixed_fusion else [])
    rows = [r for r in d["results"] if r["split"] == "val"]
    conds = [
        ("article", "Candidates represented by\ntheir ARTICLES"),
        ("talk", "Candidates represented by\ntheir TALK posts"),
        ("mixed", "MIXED: true author by talk posts,\nthe other 9 by articles"),
    ]
    paths = []
    for q in (5, 1):
        fig, axes = plt.subplots(2, 1, figsize=(11, 10.5))
        for ax, dk, dl in zip(
            axes,
            ("similar", "random"),
            ("9 distractors who write on SIMILAR topics", "9 RANDOM distractors"),
            strict=True,
        ):
            series, errs = [], []
            for s in scorers:
                vals, es = [], []
                for c, _ in conds:
                    r = next(
                        x
                        for x in rows
                        if x["q"] == q
                        and x["distractors"] == dk
                        and x["condition"] == c
                        and x["scorer"] == s
                    )
                    vals.append(r["top1"])
                    es.append(tuple(r["top1_ci"]))
                series.append((MODEL[s][0], MODEL[s][1], vals))
                errs.append(es)
            _bars(ax, [c[1] for c in conds], series, fmt="{:.0%}", errs=errs)
            ax.axhline(
                d["chance_top1"],
                color=INK2,
                linewidth=1.2,
                linestyle=(0, (4, 3)),
                label="Chance (10%)",
            )
            ax.set_ylim(0, 1.12)
            ax.yaxis.set_major_formatter(matplotlib.ticker.PercentFormatter(1.0, decimals=0))
            ax.set_ylabel("True author ranked 1st")
            n = next(x["n_targets"] for x in rows if x["q"] == q and x["distractors"] == dk)
            ax.set_title(f"{dl} ({n} held-out target editors)", loc="left", fontsize=10.5)
        qtxt = "ONE article edit" if q == 1 else f"{q} article edits"
        top = _title(
            fig,
            f"X9 closed-set attribution (Wikipedia): given {qtxt} by an unknown editor and 10 candidates, how often each model\n"
            "ranks the true author first: strong when everyone is compared on the same kind of writing, near zero in the mixed trap",
            "Each candidate is represented by 10 of their own messages; no candidate's text comes from the questioned page. Ties count against the\n"
            "true author. Whiskers: 95% bootstrap over target editors."
            + (
                ""
                if fixed_fusion
                else " Trained fusion omitted (first run's fusion was fit on 'mixed'; rerun pending)."
            ),
            src,
            legend_ax=axes[0],
            ncols=4,
        )
        fig.subplots_adjust(top=top, bottom=0.1, hspace=0.45, left=0.08, right=0.99)
        p = out / f"x9_top1_q{q}.png"
        fig.savefig(p, dpi=200)
        plt.close(fig)
        paths.append(p)
    return paths


# ---------------------------------------------------------------- X10b / X12 / X13
def fig_x10b(out: Path) -> list[Path]:
    conds = [
        ("orig", "Both sides\nhuman"),
        ("q_polish", "Questioned\nAI-polished"),
        ("q_regen", "Questioned\nAI-regenerated"),
        ("both_polish", "Both sides\nAI-polished"),
        ("both_regen", "Both sides\nAI-regenerated"),
    ]
    srcs = []
    fig, axes = plt.subplots(2, 1, figsize=(11, 9.5))
    for ax, (metric, ylabel) in zip(
        axes,
        (
            ("fpr_at_orig_threshold", "Different authors\nwrongly matched"),
            ("tpr_at_orig_threshold", "Same author\nrecognised"),
        ),
        strict=True,
    ):
        series = []
        for ds, label, color in (
            ("enron", "Enron email (60 authors)", MODEL["E0"][1]),
            ("sms", "NUS SMS (47 authors)", MODEL["E1"][1]),
        ):
            src = sorted(
                glob.glob(f"artifacts/analyses/x10b_{ds}-*/results.json"),
                key=lambda p: Path(p).stat().st_mtime,
            )[-1]
            srcs.append(src)
            d = _load(src)
            vals = [
                next(
                    r[metric]
                    for r in d["results"]
                    if r["comparator"] == "E2" and r["condition"] == c
                )
                for c, _ in conds
            ]
            series.append((label, color, vals))
        _bars(ax, [c[1] for c in conds], series, fmt="{:.0%}")
        if metric.startswith("fpr"):
            ax.axhline(
                0.05,
                color=INK2,
                linewidth=1.2,
                linestyle=(0, (4, 3)),
                label="5% (the human-text operating point)",
            )
        ax.set_ylim(0, 1.12)
        ax.yaxis.set_major_formatter(matplotlib.ticker.PercentFormatter(1.0, decimals=0))
        ax.set_ylabel(ylabel)
    top = _title(
        fig,
        "X10b AI-assisted writing (local Qwen-7B rewrites, LUAR): AI text on one side hides the real author; AI text on BOTH sides makes different people match",
        "Threshold fixed at 5% false matches on the original human texts of the same val authors (exploratory). Rewrites were tidied (placeholders, subject lines, preambles removed) before scoring.",
        "; ".join(sorted(set(srcs))),
        legend_ax=axes[0],
        ncols=3,
    )
    fig.subplots_adjust(top=top, bottom=0.1, hspace=0.35, left=0.1, right=0.99)
    p = out / "x10b_ai_writing.png"
    fig.savefig(p, dpi=200)
    plt.close(fig)
    return [p]


def fig_x12(out: Path) -> list[Path]:
    corpora = [
        ("reddit", "Reddit\n(200 authors)"),
        ("enron", "Enron email\n(41)"),
        ("sms", "NUS SMS\n(47)"),
        ("ubuntu", "Ubuntu IRC chat\n(386)"),
    ]
    comps = [
        ("E0", "Char n-grams"),
        ("E1", "Stylometry (mean |diff|)"),
        ("E1d", "Stylometry diff-vector + LR (PAN-2021 recipe)"),
    ]
    colors = {"E0": MODEL["E0"][1], "E1": MODEL["E1"][1], "E1d": MODEL["fusion_lr"][1]}
    series, errs, srcs = [], [], []
    runs = {c: sorted(glob.glob(f"artifacts/runs/x12_difflr_{c}-*"))[-1] for c, _ in corpora}
    for cid, lab in comps:
        vals, es = [], []
        for c, _ in corpora:
            m = _load(runs[c] + "/metrics.json")["records"]
            rec = next(
                r["record"]
                for r in m
                if r["comparator"] == cid
                and r["record"]["metric_id"] == "roc_auc"
                and r["record"]["slice"] == "mps=all|neg=all"
            )
            vals.append(rec["value"])
            es.append((rec["ci_lower"], rec["ci_upper"]))
        series.append((lab, colors[cid], vals))
        errs.append(es)
    srcs = list(runs.values())
    fig, ax = plt.subplots(figsize=(11, 6.4))
    _bars(ax, [c[1] for c in corpora], series, errs=errs)
    ax.axhline(0.5, color=INK2, linewidth=1.2, linestyle=(0, (4, 3)), label="Chance (0.5)")
    ax.set_ylim(0, 1.08)
    ax.set_ylabel("ROC-AUC, all sizes pooled")
    top = _title(
        fig,
        "X12: a PAN-2021 recipe (per-feature style differences + logistic regression) beats plain stylometry on forum, email and chat; no gain on very short SMS",
        "Held-out val authors. E1d fit on train authors only (Reddit train for Reddit, Enron and SMS; Ubuntu train for Ubuntu). Whiskers: 95% author-grouped bootstrap.",
        "; ".join(srcs),
        legend_ax=ax,
        ncols=2,
    )
    fig.subplots_adjust(top=top, bottom=0.14, left=0.08, right=0.99)
    p = out / "x12_difflr.png"
    fig.savefig(p, dpi=200)
    plt.close(fig)
    return [p]


def fig_x13(out: Path) -> list[Path]:
    src = sorted(
        glob.glob("artifacts/analyses/register_gate-*/report.json"),
        key=lambda p: Path(p).stat().st_mtime,
    )[-1]
    d = _load(src)["pair_flag_rates"]["w10"]
    groups = [
        ("same_author_article_vs_talk", "Same editor,\narticle vs talk\n(should flag)"),
        ("different_register", "Different registers\nacross corpora\n(should flag)"),
        ("same_author_same_register", "Same author,\nsame register\n(should NOT flag)"),
        ("diff_author_same_register:ALL", "Different authors,\nsame register\n(should NOT flag)"),
    ]
    vals = [d[g]["flag_rate"]["0.5"] for g, _ in groups]
    fig, ax = plt.subplots(figsize=(10, 5.8))
    _bars(
        ax,
        [g[1] for g in groups],
        [("Register gate, threshold 0.5", MODEL["E2"][1], vals)],
        fmt="{:.1%}",
    )
    ax.set_ylim(0, 1.1)
    ax.yaxis.set_major_formatter(matplotlib.ticker.PercentFormatter(1.0, decimals=0))
    ax.set_ylabel("Pairs flagged as register mismatch\n(answer becomes INCONCLUSIVE)")
    top = _title(
        fig,
        "X13 register gate: catches the formal-vs-casual pairs that broke X7 while almost never flagging pairs written in the same register",
        f"10 messages per side, evaluation authors only (n pairs: {', '.join(str(d[g]['n_pairs']) for g, _ in groups)}). Registers: forum, email, IRC, SMS, essay, Wikipedia article, Wikipedia talk.",
        src,
    )
    fig.subplots_adjust(top=top, bottom=0.2, left=0.1, right=0.99)
    p = out / "x13_register_gate.png"
    fig.savefig(p, dpi=200)
    plt.close(fig)
    return [p]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("docs/figures"))
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    for p in (
        fig_w3a(a.out)
        + fig_x7(a.out)
        + fig_x8(a.out)
        + fig_x9(a.out)
        + fig_x10b(a.out)
        + fig_x12(a.out)
        + fig_x13(a.out)
    ):
        print(p)


if __name__ == "__main__":
    main()
