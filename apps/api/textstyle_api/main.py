"""ASGI entry point: `uv run uvicorn textstyle_api.main:app`."""

from .app import create_app

app = create_app()
