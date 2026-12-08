"""Measure what a 'find closest matches' search over many accounts would cost on this host.

Two parts, both timed here (nothing estimated):
  1. LUAR encoding throughput: messages per second for one-off account embedding, on CPU and
     (if present) Apple MPS. Inputs are synthetic generated strings, never real text.
  2. Search: one questioned 512-d vector against N stored account vectors (cosine top-k), for
     several N. Vectors are random unit vectors; only the arithmetic cost is measured.

Writes artifacts/runs/search_cost-<hash8>/timings.json. The web demo reads these numbers and
does its sizing arithmetic from them (linear in accounts x messages).

    uv run python scripts/bench_search_cost.py
"""

from __future__ import annotations

import hashlib
import json
import platform
import random
import statistics
import subprocess
import time
from pathlib import Path

import numpy as np
from textstyle_core.encoders.luar import REVISION, LuarEncoder
from textstyle_core.schemas import Message, Window

WORDS = [
    "ok",
    "yeah",
    "lol",
    "the",
    "a",
    "to",
    "and",
    "you",
    "i",
    "it",
    "is",
    "was",
    "that",
    "for",
    "on",
    "with",
    "see",
    "later",
    "maybe",
]
N_ACCOUNTS_ENCODE = 64  # synthetic accounts per encode trial
MSGS_PER_ACCOUNT = 32  # two 16-message LUAR sub-episodes each
SEARCH_SIZES = [1_000, 10_000, 100_000, 1_000_000]


def synthetic_accounts(seed: int) -> tuple[list[Window], dict[str, Message]]:
    rng = random.Random(seed)
    msgs: dict[str, Message] = {}
    windows: list[Window] = []
    for a in range(N_ACCOUNTS_ENCODE):
        ids = []
        for m in range(MSGS_PER_ACCOUNT):
            mid = f"a{a}m{m}"
            text = " ".join(rng.choice(WORDS) for _ in range(rng.randint(4, 18)))
            msgs[mid] = Message(message_id=mid, author_id=f"a{a}", platform="synthetic", text=text)
            ids.append(mid)
        windows.append(
            Window(window_id=f"w{a}", corpus_id=f"a{a}", message_ids=tuple(ids), n_tokens=0)
        )
    return windows, msgs


def time_encode(device: str) -> dict[str, float | int | str]:
    enc = LuarEncoder(device=device, local_files_only=True, max_episodes_per_batch=32)
    windows, msgs = synthetic_accounts(0)
    enc.encode(windows[:4], msgs)  # load + warm up
    secs = []
    for trial in range(3):
        w, m = synthetic_accounts(trial + 1)
        t0 = time.perf_counter()
        enc.encode(w, m)
        secs.append(time.perf_counter() - t0)
    n_msgs = N_ACCOUNTS_ENCODE * MSGS_PER_ACCOUNT
    best = statistics.median(secs)
    return {
        "device": device,
        "trials": len(secs),
        "messages_per_trial": n_msgs,
        "median_seconds": best,
        "messages_per_second": n_msgs / best,
        "procedure": (
            "median wall-clock of LuarEncoder.encode over 64 synthetic accounts"
            " x 32 messages (32 tokens each)"
        ),
    }


def time_search() -> list[dict[str, float | int | str]]:
    rng = np.random.default_rng(0)
    out: list[dict[str, float | int | str]] = []
    for n in SEARCH_SIZES:
        bank = rng.standard_normal((n, 512), dtype=np.float32)
        bank /= np.linalg.norm(bank, axis=1, keepdims=True)
        q = bank[0].copy()
        reps = []
        for _ in range(7):
            t0 = time.perf_counter()
            sims = bank @ q
            top = np.argpartition(-sims, 25)[:25]
            top = top[np.argsort(-sims[top])]
            reps.append(time.perf_counter() - t0)
        out.append(
            {
                "n_accounts": n,
                "median_ms": statistics.median(reps) * 1000,
                "bank_megabytes": bank.nbytes / 1e6,
                "procedure": (
                    "numpy float32 matrix-vector cosine + top-25 partial sort, median of 7"
                ),
            }
        )
    return out


def main() -> None:
    import torch

    devices = ["cpu"] + (["mps"] if torch.backends.mps.is_available() else [])
    result = {
        "artifact_schema_version": "1",
        "kind": "search_cost",
        "host": {
            "machine": platform.machine(),
            "processor": subprocess.run(
                ["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True
            ).stdout.strip(),
        },
        "encoder": {"name": LuarEncoder.name, "revision": REVISION},
        "encode": [time_encode(d) for d in devices],
        "search": time_search(),
        "input": "synthetic generated strings and random vectors only",
    }
    h = hashlib.sha256(
        json.dumps(result["host"], sort_keys=True).encode() + str(time.time()).encode()
    ).hexdigest()[:8]
    run = Path("artifacts/runs") / f"search_cost-{h}"
    run.mkdir(parents=True)
    (run / "timings.json").write_text(json.dumps(result, indent=1) + "\n")
    print(run)
    print(json.dumps({"encode": result["encode"], "search": result["search"]}, indent=1))


if __name__ == "__main__":
    main()
