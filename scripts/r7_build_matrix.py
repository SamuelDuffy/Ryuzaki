"""R7: merge the cell files into one mismatch matrix (plan: docs/notes/R7-plan.md).

    uv run python scripts/r7_build_matrix.py <r7_existing dir> <r7_time_gap_irc dir> \
        <r7_cross_platform dir>

Adds the axes with no local data as "insufficient authors" with the reason, cites the prior
register-gate evidence by path, and prints a compact table. Every number is read from the
input files; nothing is typed in.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from textstyle_eval.artifacts.io import write_json
from textstyle_eval.r7_cells import CEILING, MIN_AUTHORS, unavailable

GATE_REPORT = Path("artifacts/analyses/register_gate-a058bfd7/report.json")


def _fmt(r: dict[str, Any] | None) -> str:
    if r is None or r.get("value") is None:
        return "-"

    def pc(v: float | None) -> str:
        return "?" if v is None else f"{100 * v:.1f}"

    return (
        f"{r['numerator']}/{r['denominator']} {pc(r['value'])}% "
        f"[{pc(r['ci_lower'])}, {pc(r['ci_upper'])}]"
    )


BY_DESIGN = {("short_questioned", "q<5"), ("short_questioned", "q=5", "email_technical")}


def _restatus(c: dict[str, Any]) -> None:
    """r7_cells labels any all-abstaining cell "abstains by design". Keep that label only where
    the policy minimum makes abstention certain (q < 5 everywhere; q = 5 for email_technical,
    which needs >= 10). An all-abstaining cell elsewhere is judged by the plan's rule like any
    other (in practice: too few authors)."""
    if c["status"] != "abstains by design":
        return
    if (c["axis"], c["cell"]) in BY_DESIGN or (c["axis"], c["cell"], c["register"]) in BY_DESIGN:
        return
    s, d = c["same_author"], c["different_author"]
    enough = (s and s["n_authors"] >= MIN_AUTHORS) and (d and d["n_authors"] >= MIN_AUTHORS)
    if not enough:
        c["status"] = "insufficient authors"
    elif c["supports_validated"] and c["eliminations_validated"]:
        c["status"] = "validated"
    else:
        c["status"] = "not validated"


def main() -> None:
    cells: list[dict[str, Any]] = []
    sources = []
    for d in sys.argv[1:]:
        body = json.loads((Path(d) / "cells.json").read_text())
        sources.append(str(Path(d) / "cells.json"))
        for c in body["cells"]:
            c["file"] = str(Path(d) / "cells.json")
            _restatus(c)
            cells.append(c)
    gate = json.loads(GATE_REPORT.read_text())["pair_flag_rates"]["w10"]
    prior = {
        "register_gate_tau_0.7_w10": {
            "file": str(GATE_REPORT),
            "different_register_flag_rate": gate["different_register"]["flag_rate"]["0.7"],
            "different_register_pairs": gate["different_register"]["n_pairs"],
            "same_author_article_vs_talk_flag_rate": gate["same_author_article_vs_talk"][
                "flag_rate"
            ]["0.7"],
            "same_author_article_vs_talk_pairs": gate["same_author_article_vs_talk"]["n_pairs"],
        }
    }
    cells.append(
        unavailable(
            "cross_platform",
            "same author on two platforms (e.g. chat vs email)",
            "any",
            "No local corpus has the same people on two platforms in deployed registers. Only "
            "wiki article vs talk (MAC; both unsupported registers) exists; the register gate "
            "abstains on it (see prior.register_gate_tau_0.7_w10).",
        )
    )
    cells.append(
        unavailable(
            "non_english",
            "questioned or known writing not in English",
            "any",
            "Every local corpus is an English release (NUS SMS en 2015.03.09, MAC English shards, "
            "Enron, ASF, Ubuntu, Reddit). Non-English data needs an owner-approved dataset "
            "(e.g. MAC non-English shards, NUS SMS Chinese release).",
        )
    )
    body = {
        "plan": "docs/notes/R7-plan.md",
        "profile": "profile-luar-1668bbdc",
        "decision_rule": {
            "min_distinct_authors_per_class": MIN_AUTHORS,
            "false_supports_upper_ci_max": CEILING,
            "false_inconsistent_upper_ci_max": CEILING,
            "ci": "author-grouped bootstrap 95% (B=1000, seed 0); exact Clopper-Pearson with "
            "authors as n for 0/n and n/n",
        },
        "sources": sources,
        "prior": prior,
        "cells": cells,
    }
    h = hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()[:8]
    dest = Path("artifacts/analyses") / f"r7_mismatch_matrix-{h}"
    dest.mkdir(parents=True, exist_ok=True)
    write_json(dest / "matrix.json", body)
    print(dest)
    print(
        "| axis | cell | register | authors same/diff | false SUPPORTS | false INCONSISTENT | "
        "true SUPPORTS | abstain same / diff | Cllr | status |"
    )
    print("|---|---|---|---|---|---|---|---|---|---|")
    for c in cells:
        s, d = c["same_author"], c["different_author"]
        ab = (
            (f"{100 * s['inconclusive']['value']:.0f}%" if s else "-")
            + " / "
            + (f"{100 * d['inconclusive']['value']:.0f}%" if d else "-")
        )
        print(
            f"| {c['axis']} | {c['cell']} | {c['register']} | "
            f"{s['n_authors'] if s else 0}/{d['n_authors'] if d else 0} | "
            f"{_fmt(d['supports'] if d else None)} | "
            f"{_fmt(s['inconsistent'] if s else None)} | "
            f"{_fmt(s['supports'] if s else None)} | {ab} | "
            f"{'-' if c['cllr'] is None else round(c['cllr'], 3)} | {c['status']} |"
        )


if __name__ == "__main__":
    main()
