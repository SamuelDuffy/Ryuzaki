"""R1: Tippett PNGs (one per route, one panel per condition) from an r1_lr_defensible analysis.

uv run --with matplotlib python scripts/r1_tippett_plots.py <analysis dir>
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import matplotlib  # type: ignore[import-not-found]

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # type: ignore[import-not-found]

SAME, DIFF, INK, MUTED = "#257de0", "#f47230", "#191919", "#666666"


def main() -> int:
    root = Path(sys.argv[1])
    tipp = json.loads((root / "tippett.json").read_text())["routes"]
    rep = json.loads((root / "report.json").read_text())["routes"]
    for route, conds in tipp.items():
        th = rep[route]["thresholds_log10"]
        n = len(conds)
        cols = min(3, n)
        rows = -(-n // cols)
        fig, axes = plt.subplots(rows, cols, figsize=(4.2 * cols, 3.4 * rows), squeeze=False)
        for ax, (name, c) in zip(axes.flat, conds.items(), strict=False):
            for key, ls, lab in (("raw", "-", "uncapped"), ("elub", "--", "ELUB-capped")):
                t = c[key]
                ax.plot(
                    t["log10_lr"],
                    t["same_author_ge"],
                    ls,
                    color=SAME,
                    lw=2,
                    label=f"same author, {lab}",
                )
                ax.plot(
                    t["log10_lr"],
                    t["different_author_ge"],
                    ls,
                    color=DIFF,
                    lw=2,
                    label=f"different author, {lab}",
                )
            lo, hi = c["bounds"]
            for x in (lo, hi):
                ax.axvline(x, color=MUTED, lw=1, ls=":")
            ax.axvline(th["support"], color=INK, lw=0.8, alpha=0.5)
            ax.axvline(th["inconsistent"], color=INK, lw=0.8, alpha=0.5)
            ax.set_title(
                f"{name}  (same {c['n_same']}, diff {c['n_diff']} pairs; {c['n_authors']} authors)",
                fontsize=8,
                color=INK,
            )
            ax.set_xlim(-6, 6)
            ax.set_ylim(0, 1)
            ax.set_xlabel("log10 LR (x)", fontsize=8, color=MUTED)
            ax.set_ylabel("proportion with LR >= x", fontsize=8, color=MUTED)
            ax.tick_params(labelsize=7, colors=MUTED)
            ax.grid(alpha=0.2)
            for s in ("top", "right"):
                ax.spines[s].set_visible(False)
        for ax in list(axes.flat)[n:]:
            ax.axis("off")
        h, lab = axes.flat[0].get_legend_handles_labels()
        fig.legend(h, lab, loc="lower center", ncol=4, fontsize=7, frameon=False)
        fig.suptitle(
            f"Tippett, evaluation half, route {route} (dotted: ELUB bounds from "
            "calibration half; thin solid: decision thresholds)",
            fontsize=9,
        )
        fig.tight_layout(rect=(0, 0.05, 1, 0.96))
        fig.savefig(root / f"tippett_{route}.png", dpi=130)
        plt.close(fig)
        print(root / f"tippett_{route}.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
