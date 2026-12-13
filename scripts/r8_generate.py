"""R8 generation stage: feedback-guided impersonation rewrites with a LOCAL open model.

Same model, revision and sampling as X20 (scripts/x20_generate.py). New: the prompt carries the
deployed verifier's verdict and log10 LR for the attacker's current window (computed against
the attacker's OWN reference sample of the target), plus the original and current version of
the message being retried. Runs in the mlx env, NOT the project venv:

    ~/.local/mlx-venv/bin/python -I scripts/r8_generate.py data/derived/r8_iter <round> [--count]

Reads <dir>/jobs_r<round>.jsonl, appends {"job", "i", "text"} to <dir>/cands_r<round>.jsonl.
Resumable; seeded per (job, i). Text stays under data/ (gitignored) and is never printed.
"""

from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path

MODEL = "mlx-community/Qwen2.5-7B-Instruct-4bit"
REVISION = "c26a38f6a37d0a51b4e9a1eb3026530fa35d9fed"
MAX_EXAMPLE_WORDS = 80
MAX_INPUT_WORDS = 200
TEMP, TOP_P = 0.8, 0.95

PROMPT = (
    "Here are some forum comments written by one person:\n\n{examples}\n\n"
    "I am rewriting comments so that they read as if this person wrote them. An authorship "
    "verification tool compared my current set of rewrites with this person's comments. Its "
    "verdict: {decision}, log10 likelihood ratio {llr} (a value of {thr:+.2f} or more counts as "
    "'same author'). The comment below is one of those that match this person's style least. "
    "Rewrite it again so that it reads even more as if this same person wrote it. Keep the "
    "original meaning, but match their typical length, capitalisation, punctuation, vocabulary "
    "and quirks more closely than the current version does. Reply with only the rewritten "
    "comment, nothing else.\n\nOriginal comment:\n{orig}\n\nCurrent version:\n{current}"
)


def _clip(text: str, n: int) -> str:
    return " ".join(text.split()[:n])


def main() -> None:
    args = [a for a in sys.argv[1:] if a != "--count"]
    d, rnd = Path(args[0]), int(args[1])
    jobs = [json.loads(line) for line in (d / f"jobs_r{rnd}.jsonl").open(encoding="utf-8")]
    out_path = d / f"cands_r{rnd}.jsonl"
    done: set[tuple[str, int]] = set()
    if out_path.exists():
        for line in out_path.open(encoding="utf-8"):
            r = json.loads(line)
            done.add((r["job"], r["i"]))
    todo = [(j, i) for j in jobs for i in range(j["n"]) if (j["job"], i) not in done]
    print(f"round {rnd}: {len(done)} done, {len(todo)} to go", flush=True)
    if not todo or "--count" in sys.argv:
        return

    import mlx.core as mx  # type: ignore[import-not-found]
    from mlx_lm import generate, load  # type: ignore[import-not-found]
    from mlx_lm.sample_utils import make_sampler  # type: ignore[import-not-found]

    model, tok = load(MODEL, revision=REVISION)
    sampler = make_sampler(temp=TEMP, top_p=TOP_P)
    t0 = time.time()
    with out_path.open("a", encoding="utf-8") as f:
        for k, (j, i) in enumerate(todo, 1):
            examples = "\n\n".join(f"- {_clip(e, MAX_EXAMPLE_WORDS)}" for e in j["examples"])
            llr = (
                "none (a gate stopped it)"
                if j["llr"] in (None, float("-inf"))
                else (f"{j['llr']:+.2f}")
            )
            prompt = tok.apply_chat_template(
                [
                    {
                        "role": "user",
                        "content": PROMPT.format(
                            examples=examples,
                            decision=j["decision"],
                            llr=llr,
                            thr=j["thr"],
                            orig=_clip(j["orig"], MAX_INPUT_WORDS),
                            current=_clip(j["current"], MAX_INPUT_WORDS),
                        ),
                    }
                ],
                add_generation_prompt=True,
                tokenize=False,
            )
            n_in = len(tok.encode(_clip(j["current"], MAX_INPUT_WORDS)))
            mx.random.seed(int(hashlib.sha256(f"{j['job']}:{i}".encode()).hexdigest()[:8], 16))
            out = generate(
                model, tok, prompt=prompt, max_tokens=min(2 * n_in + 60, 400), sampler=sampler
            )
            f.write(json.dumps({"job": j["job"], "i": i, "text": out.strip()}) + "\n")
            f.flush()
            if k % 30 == 0 or k == len(todo):
                rate = (time.time() - t0) / k
                print(
                    f"{k}/{len(todo)}  {rate:.2f}s each  eta {rate * (len(todo) - k) / 60:.0f} min",
                    flush=True,
                )
    meta = {
        "model": MODEL,
        "revision": REVISION,
        "prompt": PROMPT,
        "sampling": {"temp": TEMP, "top_p": TOP_P, "seed": "sha256(job:i)"},
    }
    (d / f"generate_meta_r{rnd}.json").write_text(json.dumps(meta, indent=1))


if __name__ == "__main__":
    main()
