"""Print, for chosen X15 cases, the 7B extraction and the resolved call (synthetic sets only).

    ~/.local/mlx-venv/bin/python -I scripts/agent_eval_diag.py agent/eval_cases.jsonl [ids...]

Debugging aid for agent_eval.py failures: no ids = every case whose resolved call does not
match. Never use it on agent/eval/ (held-out A8/A8b sets).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import agent_eval as ae  # noqa: E402


def main() -> None:
    path, ids = sys.argv[1], set(sys.argv[2:])
    if "agent/eval/" in path.replace("\\", "/"):
        sys.exit("held-out A8/A8b sets are not for diagnosis")
    from mlx_lm import generate, load  # type: ignore[import-not-found]

    repo, rev, _ = ae.MODELS["7b"]
    model, tok = load(repo, revision=rev)
    for line in (ROOT / path).open():
        case = json.loads(line)
        if ids and case["id"] not in ids:
            continue
        out = generate(model, tok, prompt=ae.prompt(tok, case, None, None, "v2"), max_tokens=300)
        try:
            ext = ae.tools.parse(out)
            call = ae.tools.resolve(ext, case["request"], case["files"])
        except ValueError:
            ext, call = {"raw": out}, {}
        ok = ae.tools.matches(call, case["expected"])
        if ids or not ok:
            print(case["id"], "OK" if ok else "FAIL", "|", case["request"])
            print("   ext:", json.dumps(ext, ensure_ascii=False))
            print("   got:", json.dumps(call, ensure_ascii=False))
            print("   exp:", json.dumps(case["expected"], ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
