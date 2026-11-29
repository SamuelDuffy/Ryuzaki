"""X20 generation stage: style-imitation rewrites with a LOCAL open model (no network, no cost).

Runs in the separate mlx environment, NOT the project venv:

    ~/.local/mlx-venv/bin/python -I scripts/x20_generate.py data/derived/x20 <round>

Reads <dir>/jobs_r<round>.jsonl ({"job", "examples", "text", "n", "greedy"} per line, written
by `x20_forgery.py`) and appends {"job", "i", "text"} lines to <dir>/cands_r<round>.jsonl.
Resumable: (job, i) pairs already present are skipped. Sampled candidates use a fixed seed per
(job, i), so a rerun reproduces them. Text stays under data/ (gitignored) and is never printed.
Internal red-team evaluation only (experiments/notes/X20.md).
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
    "Rewrite the comment below so that it reads as if this same person wrote it. Keep its "
    "meaning, but use their typical length, capitalisation, punctuation, vocabulary and "
    "quirks. Reply with only the rewritten comment, nothing else.\n\nComment:\n{text}"
)


def _clip(text: str, n: int) -> str:
    return " ".join(text.split()[:n])


def main() -> None:
    import mlx.core as mx  # type: ignore[import-not-found]  # mlx env only
    from mlx_lm import generate, load  # type: ignore[import-not-found]
    from mlx_lm.sample_utils import make_sampler  # type: ignore[import-not-found]

    d, rnd = Path(sys.argv[1]), int(sys.argv[2])
    jobs = [json.loads(line) for line in (d / f"jobs_r{rnd}.jsonl").open(encoding="utf-8")]
    out_path = d / f"cands_r{rnd}.jsonl"
    done: set[tuple[str, int]] = set()
    if out_path.exists():
        for line in out_path.open(encoding="utf-8"):
            r = json.loads(line)
            done.add((r["job"], r["i"]))
    todo = [(j, i) for j in jobs for i in range(j["n"]) if (j["job"], i) not in done]
    print(f"round {rnd}: {len(done)} done, {len(todo)} to go", flush=True)
    if not todo:
        return
    model, tok = load(MODEL, revision=REVISION)
    sampler = make_sampler(temp=TEMP, top_p=TOP_P)
    t0 = time.time()
    with out_path.open("a", encoding="utf-8") as f:
        for k, (j, i) in enumerate(todo, 1):
            examples = "\n\n".join(f"- {_clip(e, MAX_EXAMPLE_WORDS)}" for e in j["examples"])
            text = _clip(j["text"], MAX_INPUT_WORDS)
            prompt = tok.apply_chat_template(
                [{"role": "user", "content": PROMPT.format(examples=examples, text=text)}],
                add_generation_prompt=True,
                tokenize=False,
            )
            max_tokens = min(2 * len(tok.encode(text)) + 60, 500)
            if j["greedy"]:
                out = generate(model, tok, prompt=prompt, max_tokens=max_tokens)
            else:
                mx.random.seed(int(hashlib.sha256(f"{j['job']}:{i}".encode()).hexdigest()[:8], 16))
                out = generate(model, tok, prompt=prompt, max_tokens=max_tokens, sampler=sampler)
            f.write(json.dumps({"job": j["job"], "i": i, "text": out.strip()}) + "\n")
            f.flush()
            if k % 100 == 0 or k == len(todo):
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
        "max_example_words": MAX_EXAMPLE_WORDS,
        "max_input_words": MAX_INPUT_WORDS,
    }
    (d / f"generate_meta_r{rnd}.json").write_text(json.dumps(meta, indent=1))


if __name__ == "__main__":
    main()
