"""Pinned, local-only batched challengers. Text/cache files stay under data/."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import time
from pathlib import Path

import numpy as np
import torch
from transformers import AutoModel, AutoTokenizer

MODELS = {
    "multi": (
        "Blablablab/multilingual-style-representation",
        "b0147bbf450424fe72c8525fcc02e2e39e3a4024",
        128,
    ),
    "modern": (
        "peterkirby/modernbert-large-pan2020-authorship-verification",
        "171ec8a0285f8ae6b49ccfe1501920315458f3fa",
        512,
    ),
    "style": ("StyleDistance/styledistance", "b7df5f0b0480773c097ba3121d83ca32b71015ca", 128),
}


def key(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("model", choices=MODELS)
    ap.add_argument("--genres", nargs="+", default=["sms", "irc", "email"])
    ap.add_argument("--device", default="cpu", choices=["cpu", "mps"])
    ap.add_argument("--batch", type=int, default=16)
    args = ap.parse_args()
    repo, rev, length = MODELS[args.model]
    path = Path("data/hf_cache") / ("models--" + repo.replace("/", "--")) / "snapshots" / rev
    torch.set_num_threads(4)
    tokenizer = AutoTokenizer.from_pretrained(path, local_files_only=True, trust_remote_code=False)
    model = (
        AutoModel.from_pretrained(
            path,
            local_files_only=True,
            trust_remote_code=False,
            attn_implementation="sdpa",
            dtype=torch.float32,
        )
        .to(args.device)
        .eval()
    )
    for genre in args.genres:
        root = Path("data/derived/x23")
        with gzip.open(root / f"{genre}.json.gz", "rt") as f:
            data = json.load(f)
        messages = data["messages"]
        if args.model in ("style", "multi"):
            texts = {key(t): t for t in messages.values()}
        else:
            texts = {}
            for p in data["pairs"]:
                for side in ("a", "b"):
                    t = "\n\n\n".join(messages[i] for i in p[f"ids_{side}"])
                    texts[key(t)] = t
        dest = root / f"{genre}-{args.model}-{rev[:8]}-{length}.npz"
        cached = {}
        if dest.exists():
            with np.load(dest) as z:
                cached = {k: z[k] for k in z.files}
        todo = sorted(set(texts) - set(cached), key=lambda k: len(texts[k]))
        start = time.monotonic()
        print(genre, args.model, "pending", len(todo), "cached", len(cached), flush=True)
        for offset in range(0, len(todo), args.batch):
            ks = todo[offset : offset + args.batch]
            tok = tokenizer(
                [texts[k] for k in ks],
                padding=True,
                truncation=True,
                max_length=length,
                return_tensors="pt",
            ).to(args.device)
            with torch.inference_mode():
                h = model(**tok).last_hidden_state.float()
                mask = tok.attention_mask.unsqueeze(-1).float()
                v = (h * mask).sum(1) / mask.sum(1).clamp(min=1)
                v = torch.nn.functional.normalize(v, dim=-1).cpu().numpy()
            if not np.isfinite(v).all():
                raise ValueError("Non-finite embeddings")
            cached.update(zip(ks, v, strict=True))
            if offset % (args.batch * 50) == 0:
                print(
                    genre,
                    offset + len(ks),
                    "/",
                    len(todo),
                    "seconds",
                    round(time.monotonic() - start),
                    flush=True,
                )
                np.savez(dest, **cached)
        np.savez(dest, **cached)
        (dest.with_suffix(".json")).write_text(
            json.dumps(
                {
                    "model": repo,
                    "revision": rev,
                    "max_tokens": length,
                    "device": args.device,
                    "dtype": "float32",
                    "pooling": "masked_mean_including_special_tokens_l2",
                    "joiner": "triple_newline" if args.model == "modern" else "per_message",
                    "torch": torch.__version__,
                    "n_vectors": len(cached),
                    "elapsed_seconds_this_invocation": time.monotonic() - start,
                    "code_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                },
                indent=2,
            )
            + "\n"
        )


if __name__ == "__main__":
    main()
