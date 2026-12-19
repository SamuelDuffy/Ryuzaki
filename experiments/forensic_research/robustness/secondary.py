"""Secondary real-data pilot for influence and leave-chat-out diagnostics."""

import argparse
import json
from collections import defaultdict
from itertools import combinations
from statistics import mean

from public_pilot import VIEWS, read, scores


def summarize(known, question):
    baseline = scores(known, question)
    subsets = list(combinations(range(4), 2))
    held_out = {
        removal: scores(known, [row for i, row in enumerate(question) if i not in removal])
        for removal in subsets
    }
    single = [scores(known, question[:i] + question[i + 1 :]) for i in range(4)]
    if any(len(view) != len(VIEWS) for view in [baseline, *held_out.values(), *single]):
        return None

    def compatible(a, b):
        first = sorted(question[i].length for i in a)
        second = sorted(question[i].length for i in b)
        return all(1 / 1.5 <= x / y <= 1.5 for x, y in zip(first, second, strict=True))

    out = {}
    for view in VIEWS:
        influence = sorted(range(4), key=lambda i: (-abs(single[i][view] - baseline[view]), i))
        targets = [tuple(sorted(influence[:2])), (0, 1), (2, 3)]
        for index, target in enumerate(targets):
            controls = [x for x in subsets if x != target and compatible(x, target)]
            if not controls:
                return None
            out[view, index] = (
                abs(held_out[target][view] - baseline[view]),
                mean(abs(held_out[x][view] - baseline[view]) for x in controls),
            )
    return out


def run(threads):
    by_user = defaultdict(dict)
    for root, thread in threads.items():
        for row in thread.values():
            by_user[row.user].setdefault(root, []).append(row)
    for posts in by_user.values():
        for rows in posts.values():
            rows.sort(key=lambda row: row.time)

    seen = set()
    output = {}
    for same in (True, False):
        counts = defaultdict(list)
        used = 0
        for user in sorted(by_user):
            if user in seen or used >= 100:
                continue
            for root, known in by_user[user].items():
                if len(known) < 4:
                    continue
                candidates = {user} if same else {x.user for x in threads[root].values()} - {user}
                accepted = False
                for candidate in sorted(candidates - seen):
                    chats = [
                        rows[:2]
                        for chat, rows in by_user[candidate].items()
                        if chat != root and len(rows) >= 2
                    ]
                    if len(chats) < 2:
                        continue
                    effects = summarize(known[:4], chats[0] + chats[1])
                    if effects is None:
                        continue
                    used += 1
                    seen.update((user, candidate))
                    for key, value in effects.items():
                        counts[key].append(value)
                    accepted = True
                    break
                if accepted:
                    break
        output["same" if same else "different"] = {
            "n": used,
            "mean_absolute_shift": {
                view: {
                    label: {
                        "target": mean(x[0] for x in counts[view, i]),
                        "length_matched": mean(x[1] for x in counts[view, i]),
                    }
                    for i, label in enumerate(("influence", "first_chat", "second_chat"))
                }
                for view in VIEWS
                if used
            },
        }
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("archive")
    args = parser.parse_args()
    threads, _ = read(args.archive)
    print(json.dumps(run(threads), indent=2))
