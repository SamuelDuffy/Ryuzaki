"""CDK entry point. `uv run python infrastructure/cdk/app.py` synthesizes to cdk.out/.

Deploying is gated on explicit human approval (TASKS.md W1-I). Synthesis makes no AWS calls.
"""

from __future__ import annotations

import sys
from pathlib import Path

import aws_cdk as cdk

sys.path.insert(0, str(Path(__file__).resolve().parent))

from textstyle_cdk.stack import TextStyleStack


def main() -> None:
    app = cdk.App()
    TextStyleStack(app, app.node.try_get_context("stack_name") or "TextStyle")
    app.synth()


if __name__ == "__main__":
    main()
