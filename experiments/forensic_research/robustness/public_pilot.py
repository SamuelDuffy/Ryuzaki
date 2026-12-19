"""Aggregate-only pilot for the Cornell Wiki Talk archive."""

import argparse
import json
from collections import defaultdict
from dataclasses import dataclass
from functools import cached_property
from math import log
from random import Random
from statistics import mean
from zipfile import ZipFile

from textstyle_core.features.registry import extract_message

FEATURES = ("fw_pronoun", "initial_capital_message", "terminal_exclaim", "token_count")
VIEWS = {"all": (0, 1, 2, 3), "without_length": (0, 1, 2), "punctuation": (2,)}


@dataclass
class Post:
    user: str
    time: float
    text: str
    reply: str | None

    @property
    def length(self):
        return len(self.text.split())

    @cached_property
    def pairs(self):
        return extract_message(self.text)


def read(path):
    threads = defaultdict(dict)
    total = 0
    with ZipFile(path) as archive, archive.open("wiki-corpus/utterances.jsonl") as stream:
        for line in stream:
            total += 1
            row = json.loads(line)
            body = row["text"].strip()
            if any(x.lstrip().startswith((">", ":")) for x in body.splitlines()):
                continue
            try:
                stamp = float(row["timestamp"])
            except (TypeError, ValueError):
                continue
            if 8 <= len(body.split()) <= 150 and row["user"] and row["root"]:
                threads[row["root"]][row["id"]] = Post(row["user"], stamp, body, row["reply-to"])
    return threads, total


def profile(posts):
    values = []
    for name in FEATURES:
        pairs = [post.pairs[name] for post in posts]
        total = sum(d for _, d in pairs)
        value = sum(n for n, _ in pairs) / total if total else None
        if value is not None and name == "token_count":
            value = log(min(150, max(8, value)) / 8) / log(150 / 8)
        values.append(value)
    return values


def scores(left, right):
    pairs = list(zip(profile(left), profile(right), strict=True))
    return {
        label: 1 - mean(abs(pairs[i][0] - pairs[i][1]) for i in indices)
        for label, indices in VIEWS.items()
        if all(None not in pairs[i] for i in indices)
    }


def quartet(thread, seen):
    posts = sorted(thread.values(), key=lambda p: p.time)
    for focal in posts:
        parent = thread.get(focal.reply)
        if parent is None or not parent.time < focal.time or parent.user == focal.user:
            continue
        users = {focal.user, parent.user}
        if users & seen:
            continue
        for control in reversed(posts):
            if (
                control.time >= parent.time
                or control.user in (users | seen)
                or not 0.5 <= control.length / parent.length <= 2
            ):
                continue
            eligible = [
                pre
                for pre in posts
                if pre.user == focal.user and pre.time < min(parent.time, control.time)
            ]
            if eligible:
                pre = eligible[-1]
                rows = (pre, focal, parent, control)
                if len({p.text for p in rows}) == 4 and all(
                    len(scores([p], [p])) == 3 for p in rows
                ):
                    seen.update(users | {control.user})
                    return rows
    return None


def accommodation(threads):
    seen = set()
    effects = defaultdict(list)
    for thread in threads.values():
        rows = quartet(thread, seen)
        if rows:
            pre, post, parent, control = rows
            start_a, end_a = scores([pre], [parent]), scores([post], [parent])
            start_b, end_b = scores([pre], [control]), scores([post], [control])
            for view in VIEWS:
                effects[view].append(end_a[view] - start_a[view] - end_b[view] + start_b[view])
    rng = Random(47)
    return {
        label: {
            "n_disjoint_quartets": len(values),
            "mean_contrast": mean(values),
            "two_sided_sign_flip": (
                1
                + sum(
                    abs(mean(x * rng.choice((-1, 1)) for x in values)) >= abs(mean(values))
                    for _ in range(499)
                )
            )
            / 500,
        }
        for label, values in effects.items()
    }


def fragility(threads):
    changes = defaultdict(list)
    rng = Random(44)
    seen = set()
    for thread in threads.values():
        users = defaultdict(list)
        for row in thread.values():
            users[row.user].append(row)
        if len(users) != 2 or seen.intersection(users):
            continue
        left, right = [sorted(posts, key=lambda p: p.time) for posts in users.values()]
        left_text = {p.text for p in left}
        kept = [p for p in right if p.text not in left_text]
        copied = [p for p in right if p.text in left_text]
        if len({p.text for p in left}) < 2 or len({p.text for p in kept}) < 2 or not copied:
            continue
        baseline = scores(left, right)
        target = scores(left, kept)
        deletion_scores = [scores(left, right[:i] + right[i + 1 :]) for i in range(len(right))]
        if any(len(x) != 3 for x in [baseline, target, *deletion_scores]):
            continue
        seen.update(users)
        for view in VIEWS:
            most = sorted(
                range(len(right)),
                key=lambda i: (-abs(deletion_scores[i][view] - baseline[view]), i),
            )[: len(copied)]
            influential = [p for i, p in enumerate(right) if i not in most]
            influence = scores(left, influential)
            controls = []
            for _ in range(32):
                selected = []
                remaining = rng.sample(range(len(right)), len(right))
                for row in copied:
                    index = next(i for i in remaining if right[i].length == row.length)
                    selected.append(index)
                    remaining.remove(index)
                candidate = scores(left, [p for i, p in enumerate(right) if i not in selected])
                if view in candidate:
                    controls.append(abs(candidate[view] - baseline[view]))
            if controls and view in influence:
                changes[view].append(
                    (
                        abs(target[view] - baseline[view]),
                        abs(influence[view] - baseline[view]),
                        mean(controls),
                    )
                )
    return {
        label: {
            "n_disjoint_dyads": len(values),
            "mean_absolute_shift": dict(
                zip(
                    ("copied", "influence", "length_matched_random"),
                    (mean(column) for column in zip(*values, strict=True)),
                    strict=True,
                )
            ),
        }
        for label, values in changes.items()
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("archive")
    args = parser.parse_args()
    threads, total = read(args.archive)
    print(
        json.dumps(
            {
                "archive_rows": total,
                "eligible_posts": sum(map(len, threads.values())),
                "eligible_threads": len(threads),
                "accommodation": accommodation(threads),
                "fragility": fragility(threads),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
