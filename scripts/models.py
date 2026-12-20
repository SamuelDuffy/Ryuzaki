"""Install and check registered local models (administrator tool; the service never downloads).

    uv run python scripts/models.py list
    uv run python scripts/models.py fetch ggml-org/Qwen3.5-4B-GGUF --revision <40-hex>
    uv run python scripts/models.py import /media/approved-bundle
    uv run python scripts/models.py verify ggml-org/Qwen3.5-4B-GGUF --revision <40-hex>

`fetch` is the only step that uses the network: it downloads each registry file of that model
at the pinned revision (needs `huggingface_hub`, e.g. `uv sync --all-extras`), checks size and
SHA-256 in staging, and installs into RYUZAKI_MODELS_DIR (default data/models, gitignored).
`import` installs from an offline bundle laid out as `<org>--<name>/<revision>/<file>`, hashing
every copied file before it is used. `verify` re-hashes an installed model in full.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ryuzaki_api.model_runtime.install import (
    IntegrityError,
    fetch,
    hf_downloader,
    import_bundle,
    verify,
)
from ryuzaki_api.model_runtime.registry import (
    default_models_dir,
    default_registry_path,
    install_state,
    load_registry,
)
from ryuzaki_core.schemas.local_model import ModelRegistry, ModelRegistryEntry


def _entry(reg: ModelRegistry, model_id: str, revision: str) -> ModelRegistryEntry:
    entry = reg.get(model_id, revision)
    if entry is None:
        sys.exit(f"{model_id}@{revision} is not in the registry; add it there first")
    return entry


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--registry", type=Path, default=default_registry_path())
    ap.add_argument("--models-dir", type=Path, default=default_models_dir())
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    for name in ("fetch", "verify"):
        p = sub.add_parser(name)
        p.add_argument("model_id")
        p.add_argument("--revision", required=True)
    p = sub.add_parser("import")
    p.add_argument("bundle", type=Path)
    a = ap.parse_args(argv)
    reg = load_registry(a.registry)
    try:
        if a.cmd == "list":
            for m in reg.models:
                st = install_state(a.models_dir, m).state
                print(f"{m.model_id}@{m.revision}  {m.served_name}  {st}  {m.evaluation_status}")
        elif a.cmd == "fetch":
            dest = fetch(_entry(reg, a.model_id, a.revision), a.models_dir, hf_downloader)
            print(f"installed and verified: {dest}")
        elif a.cmd == "verify":
            verify(_entry(reg, a.model_id, a.revision), a.models_dir)
            print("verified")
        else:
            res = import_bundle(a.bundle, reg, a.models_dir)
            for m in res.installed:
                print(f"installed and verified: {m.model_id}@{m.revision}")
            for key in res.ignored:
                print(f"ignored (not in the registry): {key}")
    except IntegrityError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
