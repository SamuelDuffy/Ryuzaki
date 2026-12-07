"""X23 learned set encoder: message projection + mean/spread aggregation.

Fits only development authors, with same-genre in-batch negatives, disjoint
positive message sets, variable set sizes and a fixed training schedule.
No checkpoint selection on confirmation authors.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
from collections import defaultdict
from pathlib import Path

import numpy as np
import torch
from torch import nn

ROOT = Path("data/derived/x23")


def half(genre, author):
    return int(hashlib.sha256(f"X23-v1/{genre}/{author}".encode()).hexdigest(), 16) % 2


class SetEncoder(nn.Module):
    def __init__(self, dim=768):
        super().__init__()
        self.message = nn.Sequential(nn.Linear(dim, 256), nn.GELU(), nn.Linear(256, 128))
        self.collection = nn.Sequential(nn.Linear(256, 128), nn.GELU(), nn.Linear(128, 128))

    def forward(self, x):
        h = self.message(x)
        mean = h.mean(-2)
        spread = (h.var(-2, unbiased=False) + 1e-6).sqrt()
        return nn.functional.normalize(self.collection(torch.cat([mean, spread], -1)), dim=-1)


def load(genres):
    authors = defaultdict(dict)
    caches, data = {}, {}
    for genre in genres:
        with gzip.open(ROOT / f"{genre}.json.gz", "rt") as f:
            d = json.load(f)
        with np.load(ROOT / f"{genre}-style-b7df5f0b-128.npz") as z:
            c = {k: z[k] for k in z.files}
        data[genre], caches[genre] = d, c
        for p in d["pairs"]:
            for s in ("a", "b"):
                author = p[f"author_{s}"]
                if half(genre, author) == 0:
                    ids = authors[genre].setdefault(author, set())
                    ids.update(p[f"ids_{s}"])
        authors[genre] = {
            a: np.stack(
                [c[hashlib.sha256(d["messages"][i].encode()).hexdigest()] for i in sorted(ids)]
            )
            for a, ids in authors[genre].items()
            if len(ids) >= 40
        }
    return authors, data, caches


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--genres", nargs="+", default=["sms", "irc", "email"])
    ap.add_argument("--steps", type=int, default=800)
    args = ap.parse_args()
    torch.set_num_threads(4)
    torch.manual_seed(2305)
    rng = np.random.default_rng(2305)
    authors, data, caches = load(args.genres)
    model = SetEncoder()
    opt = torch.optim.AdamW(model.parameters(), lr=3e-4, weight_decay=0.01)
    eligible = [g for g in args.genres if len(authors[g]) >= 8]
    losses = []
    for step in range(args.steps):
        genre = eligible[step % len(eligible)]
        aa = sorted(authors[genre])
        chosen = rng.choice(len(aa), min(32, len(aa)), replace=False)
        k, q = int(rng.choice([10, 25])), int(rng.choice([5, 10]))
        xs, ys = [], []
        for i in chosen:
            messages = authors[genre][aa[i]]
            ids = rng.choice(len(messages), k + q, replace=False)
            xs.append(messages[ids[:k]])
            ys.append(messages[ids[k:]])
        z = model(torch.tensor(np.stack(xs)))
        w = model(torch.tensor(np.stack(ys)))
        logits = z @ w.T / 0.1
        target = torch.arange(len(chosen))
        loss = (
            nn.functional.cross_entropy(logits, target)
            + nn.functional.cross_entropy(logits.T, target)
        ) / 2
        opt.zero_grad()
        loss.backward()
        nn.utils.clip_grad_norm_(model.parameters(), 1)
        opt.step()
        if step % 100 == 0:
            losses.append({"step": step, "genre": genre, "loss": float(loss.detach())})
            print(losses[-1], flush=True)
    model.eval()
    torch.save(model.state_dict(), ROOT / "setencoder-v1.pt")
    # Corpus embeddings are cached by message sequence, only vectors leave this function.
    for genre, d in data.items():
        c = caches[genre]
        out = {}
        with torch.inference_mode():
            for p in d["pairs"]:
                for s in ("a", "b"):
                    ids = p[f"ids_{s}"]
                    ck = hashlib.sha256("\x1f".join(ids).encode()).hexdigest()
                    if ck not in out:
                        v = np.stack(
                            [c[hashlib.sha256(d["messages"][i].encode()).hexdigest()] for i in ids]
                        )
                        out[ck] = model(torch.tensor(v)).numpy()
        np.savez(ROOT / f"{genre}-setencoder-v1.npz", **out)
    (ROOT / "setencoder-v1.json").write_text(
        json.dumps(
            {
                "seed": 2305,
                "steps": args.steps,
                "training_authors": {g: len(a) for g, a in authors.items()},
                "training": "development authors only; no confirmation checkpoint selection",
                "loss_trace": losses,
                "code_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            },
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    main()
