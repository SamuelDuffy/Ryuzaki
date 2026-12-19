"""Deterministic synthetic mechanism checks. Outputs aggregate statistics only."""

import json
from dataclasses import dataclass
from random import Random
from statistics import mean

from textstyle_core.features.registry import extract_message


@dataclass(frozen=True)
class Row:
    text: str
    chat: str
    quoted: bool = False

    @property
    def length(self):
        return len(self.text.split())


def rate(rows):
    pairs = [extract_message(row.text)["terminal_exclaim"] for row in rows]
    denominator = sum(d for _, d in pairs)
    if not denominator:
        raise ValueError("No applicable messages")
    return sum(n for n, _ in pairs) / denominator


def similarity(a, b):
    return 1 - abs(rate(a) - rate(b))


def without(rows, indices):
    return [row for i, row in enumerate(rows) if i not in indices]


def assess(score, baseline, truth):
    return {
        "score": score,
        "shift": score - baseline,
        "crossing": (score >= 0.8) != (baseline >= 0.8),
        "error": (score >= 0.8) != truth,
    }


def fragility(known, question, truth):
    rng = Random(42)
    baseline = similarity(known, question)
    known_text = {row.text for row in known}
    copied = {i for i, row in enumerate(question) if row.text in known_text}
    budget = len(copied) or 2
    influence = sorted(
        range(len(question)),
        key=lambda i: (-abs(similarity(known, without(question, {i})) - baseline), i),
    )
    removals = {"copied": copied, "influence": set(influence[:budget])}
    for chat in sorted({row.chat for row in question}):
        removals[f"leave_chat_out_{chat}"] = {
            i for i, row in enumerate(question) if row.chat == chat
        }
    output = {"baseline": assess(baseline, baseline, truth), "scenarios": {}}
    for kind, removed in removals.items():
        if len(removed) >= len(question):
            continue
        lengths = sorted(question[i].length for i in removed)
        controls = []
        for _ in range(32):
            pool = list(range(len(question)))
            rng.shuffle(pool)
            selected = set()
            for length in lengths:
                index = next(i for i in pool if question[i].length == length)
                selected.add(index)
                pool.remove(index)
            controls.append(assess(similarity(known, without(question, selected)), baseline, truth))
        target = assess(similarity(known, without(question, removed)), baseline, truth)
        output["scenarios"][kind] = {
            "removed": len(removed),
            "target": target,
            "matched_random": {
                "n": len(controls),
                "mean_absolute_shift": mean(abs(c["shift"]) for c in controls),
                "crossing_rate": mean(c["crossing"] for c in controls),
                "error_rate": mean(c["error"] for c in controls),
            },
        }
    return output


def accommodation(pre, post, partner, nonpartner):
    antecedents = {row.text for row in partner + nonpartner}
    before = [row for row in pre if not row.quoted and row.text not in antecedents]
    after = [row for row in post if not row.quoted and row.text not in antecedents]

    def gain(a, b, reference):
        return similarity(b, reference) - similarity(a, reference)

    def contrast(a, b):
        return gain(a, b, partner) - gain(a, b, nonpartner)

    combined = before + after
    rng = Random(61)
    observed = contrast(before, after)
    null = []
    for _ in range(255):
        shuffled = rng.sample(combined, len(combined))
        null.append(contrast(shuffled[: len(before)], shuffled[len(before) :]))
    return {
        "n_pre": len(before),
        "n_post": len(after),
        "excluded": len(pre) + len(post) - len(combined),
        "contrast": observed,
        "shuffle_upper_tail": (1 + sum(x >= observed for x in null)) / (1 + len(null)),
        "partner_pre": assess(similarity(before, partner), similarity(before, partner), False),
        "partner_post": assess(similarity(after, partner), similarity(before, partner), False),
        "nonpartner_pre": assess(
            similarity(before, nonpartner), similarity(before, nonpartner), False
        ),
        "nonpartner_post": assess(
            similarity(after, nonpartner), similarity(before, nonpartner), False
        ),
    }


def fixture_rows(phase, endings, chat):
    return [Row(f"Harbour dispatch {phase}{i}{mark}", chat) for i, mark in enumerate(endings)]


def run():
    known = fixture_rows("known", "!!!!!!!!", "reference")
    copied = [Row(row.text, "one") for row in known[:8]]
    fake = copied + fixture_rows("other", "..", "two")
    clean = fixture_rows("same", "!!!!", "one") + fixture_rows("sameb", "!!!!", "two")
    partner = fixture_rows("partner", "!!!!!!!!", "reference")
    nonpartner = fixture_rows("nonpartner", "........", "reference")
    pre = fixture_rows("pre", "!!......", "one")
    post = fixture_rows("post", "!!!!!!!.", "one")
    drift = fixture_rows("drift", "........", "one")
    placebo = fixture_rows("placebo", "!!......", "one") + [
        Row(row.text, "one", quoted=True) for row in partner
    ]
    return {
        "score_kind": "synthetic terminal-exclamation similarity",
        "fragility_false_support": fragility(known, fake, False),
        "fragility_same_author": fragility(known, clean, True),
        "accommodation_uptake": accommodation(pre, post, partner, nonpartner),
        "accommodation_nonpartner": accommodation(pre, drift, partner, nonpartner),
        "accommodation_quote_only": accommodation(pre, placebo, partner, nonpartner),
    }


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
