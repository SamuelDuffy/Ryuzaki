"""X10b stage 2: rewrite messages with a LOCAL open model (no network, no cost).

Runs in the separate mlx environment, NOT the project venv:

    ~/.local/mlx-venv/bin/python -I scripts/x10b_rewrite.py data/derived/x10b/<dataset>

Reads <dir>/to_rewrite.jsonl ({"id", "kind", "text"} per line, written by
`x10b_aiwriting.py prepare`) and appends {"id", "mode", "text"} lines to <dir>/rewrites.jsonl.
Resumable: (id, mode) pairs already present are skipped. Greedy decoding (deterministic).
Message text stays under data/ (gitignored) and is never printed.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

MODEL = "mlx-community/Qwen2.5-7B-Instruct-4bit"
REVISION = "c26a38f6a37d0a51b4e9a1eb3026530fa35d9fed"
MAX_INPUT_WORDS = 300

PROMPTS = {
    # Light assistance: the person's own words, cleaned up.
    "polish": (
        "Polish this {kind}. Fix grammar, spelling and phrasing so it reads well, but keep "
        "the meaning, the content and roughly the same length. Reply with only the rewritten "
        "{kind}, nothing else.\n\n{text}"
    ),
    # Heavy assistance: same content, the model's own words.
    "regenerate": (
        "Here is a {kind}. Write it again from scratch in your own words as a clear, "
        "well-written {kind} with the same content and roughly the same length. Reply with "
        "only the new {kind}, nothing else.\n\n{text}"
    ),
}


def main() -> None:
    from mlx_lm import generate, load  # type: ignore[import-not-found]  # mlx env only

    d = Path(sys.argv[1])
    src = [json.loads(line) for line in (d / "to_rewrite.jsonl").open(encoding="utf-8")]
    out_path = d / "rewrites.jsonl"
    done: set[tuple[str, str]] = set()
    if out_path.exists():
        for line in out_path.open(encoding="utf-8"):
            r = json.loads(line)
            done.add((r["id"], r["mode"]))
    todo = [(r, m) for r in src for m in PROMPTS if (r["id"], m) not in done]
    print(f"{len(done)} done, {len(todo)} to go", flush=True)
    if not todo:
        return
    model, tok = load(MODEL, revision=REVISION)
    t0 = time.time()
    with out_path.open("a", encoding="utf-8") as f:
        for i, (r, mode) in enumerate(todo, 1):
            words = r["text"].split()
            text = " ".join(words[:MAX_INPUT_WORDS])
            prompt = tok.apply_chat_template(
                [{"role": "user", "content": PROMPTS[mode].format(kind=r["kind"], text=text)}],
                add_generation_prompt=True,
                tokenize=False,
            )
            n_in = len(tok.encode(text))
            out = generate(model, tok, prompt=prompt, max_tokens=min(2 * n_in + 60, 600))
            f.write(json.dumps({"id": r["id"], "mode": mode, "text": out.strip()}) + "\n")
            f.flush()
            if i % 50 == 0 or i == len(todo):
                rate = (time.time() - t0) / i
                print(
                    f"{i}/{len(todo)}  {rate:.2f}s each  eta {rate * (len(todo) - i) / 60:.0f} min",
                    flush=True,
                )
    meta = {
        "model": MODEL,
        "revision": REVISION,
        "prompts": PROMPTS,
        "decoding": "greedy",
        "max_input_words": MAX_INPUT_WORDS,
    }
    (d / "rewrite_meta.json").write_text(json.dumps(meta, indent=1))


if __name__ == "__main__":
    main()
