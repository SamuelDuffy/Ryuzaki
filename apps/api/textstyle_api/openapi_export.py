"""Write the OpenAPI spec the web client is generated from.

Run: `uv run python -m textstyle_api.openapi_export` (writes apps/api/openapi.json).
A test fails if the committed file is stale.
"""

from __future__ import annotations

import json
from pathlib import Path

from .app import create_app

SPEC_PATH = Path(__file__).resolve().parent.parent / "openapi.json"


def render_spec() -> str:
    return json.dumps(create_app().openapi(), indent=2, ensure_ascii=False) + "\n"


def main() -> None:
    SPEC_PATH.write_text(render_spec(), encoding="utf-8")
    print(f"wrote {SPEC_PATH}")


if __name__ == "__main__":
    main()
